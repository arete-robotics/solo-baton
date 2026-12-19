import csv
import datetime
import json
import stat
import subprocess
from pathlib import Path
import os
import shlex
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from solo_baton import baton  # noqa: E402

FAKE = os.path.join(os.path.dirname(__file__), 'fake_codex.py')
H = 3600


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    sessions = tmp_path / 'sessions'
    home.mkdir()
    sessions.mkdir()
    copies = tmp_path / 'copies'
    copies.mkdir()
    monkeypatch.setenv('FAKE_CODEX', 'ok')
    monkeypatch.setenv('BATON_HOME', str(home))
    (home / 'config.env').write_text(f'CODEX={shlex.join([sys.executable, FAKE])}\nCODEX_SESSIONS={sessions}\nMAX_PARALLEL=2\nCOPY_ROOT={copies}\n')
    return tmp_path


def session(env, name, primary, secondary, age=0):
    """Write a Codex-style session log with one token_count event."""
    p = env / 'sessions' / '2026' / '12' / '19' / name
    p.parent.mkdir(parents=True, exist_ok=True)
    ev = {'type': 'event_msg', 'payload': {'type': 'token_count', 'rate_limits': {
        'primary': {'used_percent': primary[0], 'window_minutes': 300, 'resets_at': int(primary[1])},
        'secondary': {'used_percent': secondary[0], 'window_minutes': 10080, 'resets_at': int(secondary[1])}}}}
    p.write_text('{"type":"session_meta"}\n' + json.dumps(ev) + '\n')
    t = time.time() - age
    os.utime(p, (t, t))


def task(env, name='t', prompt='# Task: say hello\nPlease say hello.\n', **cfg):
    d = env / name
    d.mkdir()
    (d / 'prompt.md').write_text(prompt)
    (d / 'task.env').write_text(''.join(f'{k}={v}\n' for k, v in cfg.items()))
    return str(d)


# ---------- quota ----------
def test_no_sessions_means_no_budget(env):
    assert baton.latest_limits() is None
    assert baton.budget() is None


def test_reads_latest_window(env):
    t = time.time()
    session(env, 'a.jsonl', (40, t + 2 * H), (30, t + 5 * 24 * H))
    b = baton.budget()
    assert b['primary']['used'] == 40
    assert b['secondary']['used'] == 30
    assert abs(b['week_elapsed'] - 100 * 2 / 7) < 1


def test_early_reset_newer_window_wins_over_old_100(env):
    t = time.time()
    # an older log still shows the previous week at 100%, resetting soon
    session(env, 'old.jsonl', (100, t + 1 * H), (100, t + 1 * H), age=600)
    # the provider reset early: the new week resets much later and is at 45%
    session(env, 'new.jsonl', (10, t + 4 * H), (45, t + 6 * 24 * H))
    lim = baton.latest_limits()
    assert lim['secondary']['used_percent'] == 45
    assert lim['primary']['used_percent'] == 10


def test_same_window_takes_highest_use(env):
    t = time.time()
    session(env, 'a.jsonl', (20, t + 2 * H), (30, t + 5 * 24 * H), age=300)
    session(env, 'b.jsonl', (35, t + 2 * H + 60), (31, t + 5 * 24 * H))
    lim = baton.latest_limits()
    assert lim['primary']['used_percent'] == 35
    assert lim['secondary']['used_percent'] == 31


def test_expired_windows_and_null_limits_ignored(env):
    t = time.time()
    session(env, 'a.jsonl', (99, t - 60), (99, t - 60))
    p = env / 'sessions' / 'b.jsonl'
    p.write_text(json.dumps({'payload': {'type': 'token_count', 'rate_limits': None}}) + '\n')
    assert baton.latest_limits() is None


def test_pacing_advice(env):
    t = time.time()
    # week is 2/7 gone (28.6%); 60% used is about 31 points ahead
    session(env, 'a.jsonl', (10, t + 2 * H), (60, t + 5 * 24 * H))
    b = baton.budget()
    assert b['gap'] < -15
    assert 'urgent' in b['advice']


# ---------- "try again at" ----------
@pytest.mark.parametrize('text', [
    "You've hit your usage limit. Try again at Dec 20th, 2026 4:57 PM.",
    'try again at Dec 20, 2026 4:57 PM',
    'try again at December 20th, 2026 4:57 pm',
])
def test_parse_try_again(text):
    t = baton.parse_try_again(text)
    got = time.localtime(t)
    assert (got.tm_year, got.tm_mon, got.tm_mday, got.tm_hour, got.tm_min) == (2026, 12, 20, 16, 57)


def test_parse_try_again_absent():
    assert baton.parse_try_again('all good') is None


def test_set_hold_only_moves_forward(env, monkeypatch):
    monkeypatch.setattr(baton, 'now', lambda: 1700000000)
    far = baton.set_hold('try again at Dec 20th, 2099 4:57 PM')
    baton.set_hold('try again at Dec 20th, 2026 1:00 AM')
    assert baton.hold_until() == far


def test_set_hold_without_time_waits_30_min(env):
    until = baton.set_hold('rate limit')
    assert 1700 < until - time.time() < 1900


# ---------- shared wait ----------
def test_room_respects_shared_wait(env):
    (env / 'home' / 'hold_until').write_text(str(time.time() + 600))
    wait, why = baton.room()
    assert 500 < wait < 700 and 'shared wait' in why


def test_room_window_and_week(env):
    t = time.time()
    session(env, 'a.jsonl', (90, t + H), (20, t + 6 * 24 * H))
    wait, why = baton.room()
    assert '5-hour' in why
    session(env, 'b.jsonl', (10, t + 2 * H), (99, t + 6 * 24 * H + 3 * H))
    assert baton.room() is False


def test_room_pacing_lets_urgent_through(env):
    t = time.time()
    session(env, 'a.jsonl', (10, t + 2 * H), (60, t + 5 * 24 * H))
    assert baton.room(urgent=False)[0] == 1800
    assert baton.room(urgent=True) is None


def test_wait_for_room_sleeps_until_hold_passes(env):
    hold = env / 'home' / 'hold_until'
    hold.write_text(str(time.time() + 100))
    slept = []

    def fake_sleep(s):
        slept.append(s)
        hold.write_text('0')

    assert baton.wait_for_room(sleep=fake_sleep) is True
    assert len(slept) == 1


# ---------- slots ----------
def test_slots_cap_and_release(env):
    a, b = baton.try_slot(), baton.try_slot()
    assert a and b
    assert baton.try_slot() is None
    baton.release_slot(a)
    assert baton.try_slot() is not None


def test_stale_slot_is_freed(env):
    d = env / 'home' / 'slots'
    d.mkdir()
    for i in range(2):
        (d / f'{i}.lock').write_text('999999 0')   # no such process
    assert baton.try_slot() is not None


# ---------- outbound filter ----------
def test_clean_task_passes(env):
    assert baton.check(task(env)) == []


def test_blocked_word(env):
    (env / 'home' / 'blocklist.txt').write_text('# customers\nAcme Widgets\n')
    d = task(env, prompt='# Task\nSummarise the acme widgets contract.\n')
    probs = baton.check(d)
    assert any('blocked word' in p for p in probs)
    assert not any('acme' in p.lower() for p in probs)   # the word itself is not echoed


def test_data_and_big_files(env):
    d = task(env)
    open(os.path.join(d, 'clip.mp4'), 'wb').write(b'0')
    open(os.path.join(d, 'notes.txt'), 'w').write('x' * 3_100_000)
    probs = baton.check(d)
    assert any('clip.mp4' in p for p in probs)
    assert any('notes.txt' in p for p in probs)


@pytest.mark.parametrize('secret', ['sk-' + 'a' * 24, 'hf_' + 'b' * 24, 'AKIA' + 'C' * 16, 'ghp_' + 'd' * 24,
                                    '-----BEGIN RSA ' + 'PRIVATE KEY-----', 'github_' + 'pat_' + 'e' * 24])
def test_keys_refused(env, secret):
    d = task(env, prompt=f'# Task\nuse {secret}\n')
    assert any('key or token' in p for p in baton.check(d))


def test_unfilled_template_refused(env):
    d = env / 'n'
    baton.new(str(d), 'complex', 'research', 'me')
    probs = baton.check(str(d))
    assert any('placeholder' in p for p in probs)


def test_write_mode_needs_copy(env):
    root = env / 'copies'
    (root / 'repo').mkdir()
    (root / 'repo_gpt_1219').mkdir()
    d = task(env, SANDBOX='workspace-write', CWD=str(root / 'repo'))
    assert any('copy' in p for p in baton.check(d))
    d2 = task(env, 'u', SANDBOX='workspace-write', CWD=str(root / 'repo_gpt_1219'))
    assert baton.check(d2) == []


def test_bad_level_and_effort(env):
    assert any('LEVEL' in p for p in baton.check(task(env, 'a', LEVEL='huge')))
    assert any('EFFORT' in p for p in baton.check(task(env, 'b', EFFORT='ultra')))


def test_outputs_not_scanned(env):
    d = task(env)
    open(os.path.join(d, 'answer.md'), 'w').write('sk-' + 'a' * 30)
    assert baton.check(d) == []


# ---------- running a job ----------
def test_command_turns_off_browser_tools(env):
    d = task(env, SEARCH='0', LEVEL='simple')
    cmd = baton.command(d)
    assert 'plugins.chrome@openai-bundled.enabled=false' in cmd
    assert '--search' not in cmd
    assert cmd[cmd.index('-s') + 1] == 'read-only'
    assert 'model_reasoning_effort=low' in cmd


def test_run_ok_writes_answer_done_and_ledger(env, monkeypatch):
    monkeypatch.setenv('FAKE_CODEX', 'ok')
    d = task(env, LINE='research', OWNER='conductor')
    assert baton.run_one(d, sleep=lambda s: None) == 0
    assert open(os.path.join(d, 'answer.md')).read().startswith('answer to: # Task')
    info = json.load(open(os.path.join(d, 'done.json')))
    assert info['ok'] and info['tokens'] == '12345' and info['thread'].startswith('0199')
    rows = open(env / 'home' / 'ledger.tsv').read().splitlines()
    assert rows[0].startswith('finished\ttask') and '\tok\t' in rows[1] and 'conductor' in rows[1]
    assert baton.busy_slots() == 0
    assert baton.accept(d) == 1          # no verdict yet
    open(os.path.join(d, 'verdict.md'), 'w').write('# Verdict\nChecked three claims; all match.\n')
    assert baton.accept(d) == 0


def test_run_limit_sets_shared_wait(env, monkeypatch):
    monkeypatch.setenv('FAKE_CODEX', 'limit')
    d = task(env)
    calls = []

    def fake_sleep(s):
        calls.append(s)
        if len(calls) > 2:
            raise KeyboardInterrupt   # stop after it starts waiting

    with pytest.raises(KeyboardInterrupt):
        baton.run_one(d, sleep=fake_sleep)
    assert 7100 < baton.hold_until() - time.time() < 7300
    assert not os.path.exists(os.path.join(d, 'answer.md'))   # empty answer removed, task stays pending
    assert baton.state(d) == 'pending'
    assert '\tlimit\t' in open(env / 'home' / 'ledger.tsv').read()


def test_run_failure_marks_failed(env, monkeypatch):
    monkeypatch.setenv('FAKE_CODEX', 'fail')
    d = task(env)
    assert baton.run_one(d, sleep=lambda s: None) == 1
    assert baton.state(d) == 'failed'


def test_run_refuses_blocked(env):
    d = task(env, prompt='# Task\nkey sk-' + 'z' * 30 + '\n')
    assert baton.run_one(d) == 2
    assert not os.path.exists(os.path.join(d, 'run.log'))


def test_queue_runs_everything(env, monkeypatch, capsys):
    monkeypatch.setenv('FAKE_CODEX', 'ok')
    ds = [task(env, f'q{i}') for i in range(3)]
    baton.add(ds + ds[:1])
    assert baton.read_queue() == [os.path.abspath(x) for x in ds]
    assert baton.run_queue(2, sleep=lambda s: None) == 0
    assert all(baton.state(x) == 'done' for x in ds)
    assert baton.busy_slots() == 0
    baton.status()
    assert 'done' in capsys.readouterr().out


# ---------- board ----------
def test_board_claim(env):
    f = env / 'board.md'
    baton.main(['board', 'init', str(f)])
    assert baton.board_claim(str(f), 'T1', 'tech') == 0
    assert 'Claimed: tech,' in f.read_text()
    assert baton.board_claim(str(f), 'T1', 'research') == 1
    assert baton.board_claim(str(f), 'T1', 'tech') == 0       # same claimant: fine
    assert baton.board_claim(str(f), 'T9', 'tech') == 1


def test_board_watch_sees_change(env, capsys):
    f = env / 'board.md'
    f.write_text('# board\n')
    os.utime(f, (1, 1))

    def touch(_):
        os.utime(f, None)

    assert baton.board_watch(str(f), interval=1, sleep=touch) == 0
    assert 'board changed' in capsys.readouterr().out


def test_init_does_not_overwrite(env):
    (env / 'home' / 'blocklist.txt').write_text('mine\n')
    baton.main(['init'])
    assert (env / 'home' / 'blocklist.txt').read_text() == 'mine\n'


def configure(env, **options):
    with (env / 'home/config.env').open('a') as out:
        for key, value in options.items():
            out.write(f'{key}={value}\n')


@pytest.mark.parametrize('bad', ['repo', 'gpt_missing', 'gpt_link', 'gpt_ok/../repo', '../gpt_other', 'gpt_file'])
def test_workspace_escape(env, bad):
    root = env / 'copies'
    (root / 'repo').mkdir()
    (root / 'gpt_ok').mkdir()
    (env / 'gpt_other').mkdir()
    (root / 'gpt_link').symlink_to(env / 'gpt_other')
    (root / 'gpt_file').touch()
    assert baton.check(task(env, SANDBOX='workspace-write', CWD=root / bad))


def test_copy_mark_and_root(env):
    root = env / 'gpt_root'
    root.mkdir()
    d = task(env, SANDBOX='workspace-write', CWD=root)
    configure(env, COPY_ROOT=root)
    assert baton.check(d)
    configure(env, COPY_ROOT='', COPY_MARK='')
    assert baton.check(d)
    configure(env, COPY_MARK='gpt_')
    assert not baton.check(d)
    configure(env, COPY_ROOT=env / 'missing')
    assert baton.check(d)


def test_relative_cwd_and_argv(env, monkeypatch):
    monkeypatch.chdir(env)
    cwd = env / 'copies/gpt_hello world'
    cwd.mkdir()
    (env / 'alias').symlink_to(cwd)
    configure(env, MODEL_COMPLEX='test-model', CODEX_OFF='a=false, b=false')
    d = task(env, SANDBOX='workspace-write', CWD='alias')
    assert baton.main(['run', d]) == 0
    run_id = json.loads((Path(d) / 'done.json').read_text())['run_id']
    assert (Path(d) / 'argv.txt').read_text().splitlines() == [
        str(cwd.resolve()), '-c', 'a=false', '-c', 'b=false', '--search', 'exec', '-m', 'test-model',
        '-c', 'model_reasoning_effort=high', '-s', 'workspace-write', '--skip-git-repo-check',
        '-C', str(cwd.resolve()), '-o', str(Path(d) / f'answer.{run_id}.tmp'), '-']


@pytest.mark.parametrize('name', ['file', 'dir', 'broken', 'fifo', 'task.env', 'root', *sorted(baton.OUTPUTS)])
def test_special_files(env, name):
    d = Path(task(env))
    target = env / 'target'
    target.write_text('safe')
    if name == 'root':
        (env / 'alias').symlink_to(d)
        d = env / 'alias'
    elif name == 'fifo':
        os.mkfifo(d / name)
    else:
        (d / name).unlink(missing_ok=True)
        (d / name).symlink_to(env if name == 'dir' else env / 'missing' if name == 'broken' else target)
    assert baton.main(['run', str(d)]) == 2
    assert target.read_text() == 'safe'


def test_walk_error(env, monkeypatch):
    d = Path(task(env))
    (d / 'private').mkdir()
    original = os.scandir

    def inaccessible(path):
        if str(path).endswith('private'):
            raise PermissionError
        return original(path)

    monkeypatch.setattr(os, 'scandir', inaccessible)
    assert baton.check(d)


@pytest.mark.parametrize('name', sorted(baton.OUTPUTS))
def test_nested_outputs(env, name):
    d = Path(task(env))
    (d / 'notes').mkdir()
    (d / 'notes' / name).write_text('sk-' + 'A' * 24)
    assert baton.check(d)


@pytest.mark.parametrize('where', ['task', 'file', 'dir'])
@pytest.mark.parametrize('secret', ['ACME', 'sk-' + 'A' * 24])
def test_redacted_names(env, capsys, secret, where):
    (env / 'home/blocklist.txt').write_text('Acme')
    d = Path(task(env, secret if where == 'task' else 't'))
    if where == 'dir':
        (d / secret).mkdir()
    if where == 'file':
        (d / (secret + '.key')).touch()
    for cmd in ('check', 'add', 'run'):
        assert baton.main([cmd, str(d)]) == 2
    captured = capsys.readouterr()
    assert secret not in captured.out + captured.err


@pytest.mark.parametrize('name,data,problem', [
    ('exact', b'x' * 3000000, ''), ('over', b'x' * 3000001, 'data'),
    ('clip.mP4', b'hi', 'data'), ('binary', b'a\0b', 'data'),
    ('utf16', 'secret'.encode('utf-16'), 'data'), ('wrong', b'\xff', 'unsupported encoding'),
    ('bom', 'hello'.encode('utf-8-sig'), '')], ids=['exact', 'over', 'suffix', 'nul', 'utf16', 'bad', 'bom'])
def test_data_boundaries(env, name, data, problem):
    d = Path(task(env))
    (d / name).write_bytes(data)
    problems = baton.check(d)
    if problem:
        assert problem in str(problems)
    else:
        assert not problems


@pytest.mark.parametrize('name,text', [('prompt.md', ''), ('prompt.md', ' \t\n'),
                                       ('prompt.md', '<<a>><<b>>'), ('gemini_prompt.md', '<<todo>>')])
def test_prompts(env, name, text):
    d = Path(task(env))
    (d / name).write_text(text)
    assert name in str(baton.check(d))


@pytest.mark.parametrize('opts', [{'SANDBOX': 'all'}, {'SEARCH': 2}, {'URGENT': 'yes'}])
def test_task_config(env, opts):
    assert baton.check(task(env, **opts))


@pytest.mark.parametrize('key,value', [('WINDOW_STOP', 'nan'), ('WINDOW_STOP', 101), ('WEEK_STOP', -1),
                                       ('PACE_GAP', 'oops'), ('MAX_FILE_MB', 0), ('MAX_FILE_MB', 'inf'),
                                       ('MAX_PARALLEL', 0), ('MAX_PARALLEL', -1), ('MAX_PARALLEL', '1.5')])
def test_config(env, key, value):
    configure(env, **{key: value})
    assert key in str(baton.check(task(env)))
    if key == 'MAX_PARALLEL':
        assert baton.main(['queue', '--parallel', '1']) == 2


@pytest.mark.parametrize('ch', ['\r', '\n', '\t'])
def test_control_chars(env, ch):
    for option in ('--line', '--owner'):
        assert baton.main(['new', str(env / 'n'), option, 'abc' + ch + 'SEARCH=0']) == 2
    assert not (env / 'n').exists()
    assert baton.main(['add', task(env, 'name' + ch)]) == 2
    assert not baton.read_queue()


@pytest.mark.parametrize('args', [['queue', '--parallel'], ['board', 'watch', 'file', '--interval']])
@pytest.mark.parametrize('invalid', ['0', '-1', 'nan', 'inf', 'bad'])
def test_cli_bounds(args, invalid):
    with pytest.raises(SystemExit) as exc:
        baton.main(args + [invalid])
    assert exc.value.code == 2


@pytest.mark.parametrize('queued', [True, False])
@pytest.mark.parametrize('change', ['prompt', 'cfg', 'hold'])
def test_slot_recheck(env, monkeypatch, queued, change):
    d = task(env)
    assert baton.add([d]) == 0
    slot = baton.try_slot
    checks = []

    def modify():
        held = slot()
        checks.append(True)
        if change == 'prompt':
            (Path(d) / 'prompt.md').write_text('<<unfinished>>')
        elif change == 'cfg':
            (Path(d) / 'task.env').write_text('SEARCH=no')
        elif len(checks) <= 5:
            baton.set_hold('limit')
        return held

    def clear(_):
        if len(checks) <= 5:
            assert not (Path(d) / 'run.log').exists()
            assert baton.busy_slots() == 0
            (env / 'home/hold_until').write_text('0')

    monkeypatch.setattr(baton, 'try_slot', modify)
    result = baton.run_queue(1, clear) if queued else baton.run_one(d, clear)
    assert result == (0 if change == 'hold' else 2)
    assert baton.busy_slots() == 0


@pytest.mark.parametrize('queued', [False, True])
def test_launch_failure(env, queued):
    configure(env, CODEX=str(env / 'missing'))
    d = task(env)
    baton.add([d])
    assert baton.main(['queue'] if queued else ['run', d]) == 1
    assert baton.state(d) == 'failed'
    assert baton.busy_slots() == 0
    assert not (Path(d) / '.running').exists()
    assert (Path(d) / '.failed').stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize('queued', [False, True])
def test_interrupt_cleanup(env, monkeypatch, queued):
    d = task(env)
    baton.add([d])
    events = []

    def interrupt(*args):
        raise KeyboardInterrupt

    class Process:
        def __init__(self, cmd, **kwargs):
            self.terminated = False
            self.stdin, self.log = kwargs['stdin'], kwargs['stdout']

        def poll(self):
            return None

        def terminate(self):
            assert self.stdin.closed and self.log.closed
            self.terminated = True
            events.append('terminate')

        def kill(self):
            events.append('kill')

        def wait(self, timeout=None):
            assert baton.busy_slots() == 1
            if not self.terminated:
                interrupt()
            if timeout is not None:
                events.append('timeout')
                raise subprocess.TimeoutExpired('fake', timeout)
            events.append('reaped')

    monkeypatch.setattr(subprocess, 'Popen', Process)
    with pytest.raises(KeyboardInterrupt):
        if queued:
            baton.run_queue(1, interrupt)
        else:
            baton.run_one(d)
    assert events == ['terminate', 'timeout', 'kill', 'reaped']
    assert baton.state(d) == 'failed' and baton.busy_slots() == 0


@pytest.mark.parametrize('queued', [False, True])
def test_partial_then_success(env, monkeypatch, queued):
    d = task(env)
    baton.add([d])
    monkeypatch.setenv('FAKE_CODEX', 'partial')
    ids = set()

    def retry(_):
        if baton.hold_until():
            assert baton.state(d) == 'pending'
            assert not (Path(d) / 'answer.md').exists()
            assert not list(Path(d).glob('answer.*.tmp'))
            ids.add(baton.result_info(Path(d))['run_id'])
            (env / 'home/hold_until').write_text('0')
            if len(ids) == 3:
                monkeypatch.setenv('FAKE_CODEX', 'ok')

    assert (baton.run_queue(1, retry) if queued else baton.run_one(d, retry)) == 0
    assert len(ids) == 3 and baton.state(d) == 'done'
    assert len((env / 'home/ledger.tsv').read_text().splitlines()) == 5


def test_rerun(env, monkeypatch):
    d = Path(task(env))
    assert baton.run_one(d) == 0
    (d / 'verdict.md').write_text('yes')
    assert baton.accept(d) == 0
    assert baton.run_one(d) == 0
    assert baton.accept(d) == 1
    old = (d / 'answer.md').read_bytes()
    monkeypatch.setenv('FAKE_CODEX', 'no-output')
    assert baton.run_one(d) == 1
    assert (d / 'answer.md').read_bytes() == old
    assert baton.result_info(d)['ok'] is False
    monkeypatch.setenv('FAKE_CODEX', 'partial')

    def stop(_):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        baton.run_one(d, stop)
    assert baton.state(d) == 'pending' and baton.accept(d) == 1


@pytest.mark.parametrize('name', ['.running', '.failed', 'answer.md', 'verdict.md', 'done.json', 'template', 'false'])
def test_accept_guards(env, name):
    d = Path(task(env))
    (d / 'answer.md').write_text('Y')
    (d / 'verdict.md').write_text('Y')
    (d / 'done.json').write_text('{"ok":true}')
    assert baton.accept(d) == 0
    if name == 'template':
        (d / 'verdict.md').write_bytes((Path(baton.TEMPLATES) / 'verdict.md').read_bytes())
    elif name == 'false':
        (d / 'done.json').write_text('{"ok":false}')
    elif name.startswith('.'):
        (d / name).touch()
    else:
        (d / name).rename(env / 'file')
        (d / name).symlink_to(env / 'file')
        assert baton.accept(d) == 1
        (d / name).unlink()
        (d / name).mkdir()
    assert baton.accept(d) == 1


def test_queue_results(env, monkeypatch):
    d = task(env)
    assert baton.add([d, d, task(env, 'bad', prompt='')]) == 2
    assert (env / 'home/queue.txt').read_text() == d + '\n'
    (Path(d) / 'prompt.md').write_text('<<bad>>')
    assert baton.main(['queue']) == 2
    (Path(d) / 'prompt.md').write_text('ok')
    t = time.time() + H
    session(env, 'full.jsonl', (1, t), (98, t))
    assert baton.main(['queue']) == baton.main(['run', d]) == 3
    (env / 'sessions/2026/12/19/full.jsonl').unlink()
    monkeypatch.setenv('FAKE_CODEX', 'fail')
    assert baton.run_queue(1, lambda _: None) == 1
    assert baton.main(['remove', d]) == 0 and not baton.read_queue()


def test_bad_quota_rows(env, capsys, monkeypatch):
    reset = int(time.time()) + H
    good = dict(used_percent=90, resets_at=reset)

    def row(window, kind='token_count'):
        return json.dumps({'payload': {'type': kind, 'rate_limits': {'primary': window}}})

    invalid = [[], None, {}, 'bad', dict(good, resets_at='later'), dict(good, resets_at=10**100),
               dict(good, window_minutes=60), dict(good, window_minutes=10080)]
    invalid += [dict(good, used_percent=u) for u in (-1, 101, True, None, 'nan', 'inf', 'bad')]
    src = env / 'sessions/src.jsonl'
    src.write_text('\n'.join(['{', '[]', row(good, 'other')] + [row(w) for w in invalid]) + '\n')
    assert baton.latest_limits() is None
    with src.open('a') as out:
        out.write(row(good) + '\n')
    assert baton.room()[0] > 0
    baton.status()
    assert 'week: unknown' in capsys.readouterr().out
    original = os.path.getmtime

    def vanish(filename):
        t = original(filename)
        os.unlink(filename)
        return t

    monkeypatch.setattr(os.path, 'getmtime', vanish)
    assert baton.latest_limits() is None


def test_newest_logs_and_missing_primary(env, capsys):
    t = time.time()
    session(env, 'old.jsonl', (99, t + H), (99, t + H), age=500)
    for n in range(80):
        session(env, str(n) + '.jsonl', (99, t - H), (1, t + H))
    assert baton.room() is None
    baton.status()
    assert '5-hour window: unknown' in capsys.readouterr().out


@pytest.mark.parametrize('primary,week,normal,urgent', [(85, 10, 'wait', 'wait'), (0, 98, 'stop', 'stop'),
                                                      (0, 65, 'go', 'go'), (0, 65.04, 'wait', 'go')])
def test_thresholds(env, monkeypatch, primary, week, normal, urgent):
    t = int(time.time())
    monkeypatch.setattr(baton, 'now', lambda: t)
    session(env, 'q.jsonl', (primary, t + H), (week, t + baton.WEEK / 2))
    for flag, expected in ((False, normal), (True, urgent)):
        r = baton.room(flag)
        assert ('go' if r is None else 'stop' if r is False else 'wait') == expected


def test_retry_times(env, monkeypatch):
    original = os.environ.get('TZ')
    monkeypatch.setenv('TZ', 'UTC')
    time.tzset()
    try:
        midnight = 'try again at December 1, 2026 12:00 AM'
        noon = 'try again at Dec 1, 2026 12:00 PM'
        t = baton.parse_try_again(midnight)
        assert time.localtime(t).tm_hour == 0
        assert baton.parse_try_again(midnight + ' ' + noon + ' try again at Dec 32, 2026 2:30 PM') == t + 12 * H
        monkeypatch.setattr(baton, 'now', lambda: t + 1)
        assert baton.set_hold(midnight) == t + 1801
        assert baton.set_hold(noon) == t + 12 * H + 60
        assert baton.set_hold('bad') == t + 12 * H + 60
    finally:
        if original is None:
            monkeypatch.delenv('TZ')
        else:
            monkeypatch.setenv('TZ', original)
        time.tzset()


def test_hold_corrupt(env):
    for text in ('', 'nan', 'broken', '-1'):
        (env / 'home/hold_until').write_text(text)
        with pytest.raises(ValueError):
            baton.set_hold('rate limit')


def test_permissions_and_time(env):
    home = env / 'home'
    d = Path(task(env))
    assert baton.run_one(d) == 0
    baton.set_hold('limit')
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    for fp in [d / 'run.log', d / '.baton.lock', home / 'hold_until', home / 'ledger.tsv', *home.rglob('*.lock')]:
        assert stat.S_IMODE(fp.stat().st_mode) == 0o600
    finished = baton.result_info(d)['finished']
    assert datetime.datetime.fromisoformat(finished).isoformat(timespec='seconds') == finished
    assert finished.endswith('+00:00') and finished in (home / 'ledger.tsv').read_text()
    assert baton.ts().endswith(' UTC')


def test_windows_error(env, monkeypatch, capsys):
    from solo_baton import storage
    monkeypatch.setattr(storage, 'fcntl', None)
    assert baton.main(['queue']) == 1
    assert 'Windows is not supported yet' in capsys.readouterr().err


def test_board_inputs(env, monkeypatch):
    monkeypatch.setenv('HOME', str(env))
    assert baton.main(['board', 'init', '~/work/b.md']) == 0
    f = env / 'work/b.md'
    f.write_text('### T1-2 first\n## T1. second\n')
    for who in (' ', 'x,y', 'a\nb', 'a\rb'):
        assert baton.board_claim(f, 'T1', who) == 2
    assert baton.board_claim('~/work/b.md', 'T1', 'bob') == 0
    assert f.read_text().splitlines()[2].startswith('Claimed: bob')
    f.write_text('## T1\n### T1. duplicate')
    assert baton.board_claim(f, 'T1', 'bob') == 1
    assert baton.tilde(str(env)) == '~'
    assert baton.tilde(str(f)) == '~/work/b.md'
    assert baton.tilde(str(env) + 'x') == str(env) + 'x'


def test_watch_replace_and_delete(env, capsys):
    board = env / 'board'
    board.write_text('old')
    stamp = board.stat().st_mtime_ns
    changes = iter(['new', None, 'back', 'end'])

    def change(_):
        text = next(changes)
        if text == 'end':
            raise KeyboardInterrupt
        if text is None:
            board.unlink()
            return
        tmp = env / 'temp'
        tmp.write_text(text)
        os.utime(tmp, ns=(stamp, stamp))
        os.replace(tmp, board)

    with pytest.raises(KeyboardInterrupt):
        baton.board_watch(board, follow=True, sleep=change)
    assert capsys.readouterr().out.count('board changed') == 3


@pytest.mark.parametrize('name', ['task.env', 'prompt.md'])
def test_new_keeps_existing(env, name):
    (env / name).write_text('keep')
    assert baton.main(['new', str(env)]) == 1
    assert (env / name).read_text() == 'keep'


# Each child announces readiness, then waits for the parent to start both contenders.
# A second pipe barrier keeps the winning lock live until both results are observed.
WORKER = """
import contextlib, json, os, sys
from solo_baton import baton as b
print('ready', flush=True)
input()
i = int(sys.argv[1])
with contextlib.redirect_stdout(sys.stderr):
    exec(sys.argv[2])
print(json.dumps(result), flush=True)
input()
"""


def race(code):
    import selectors
    from contextlib import ExitStack

    with ExitStack() as stack:
        children = [stack.enter_context(subprocess.Popen(
            [sys.executable, '-c', WORKER, str(i), code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True)) for i in range(2)]
        try:
            def read(child):
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout, selectors.EVENT_READ)
                    assert selector.select(15), 'worker timed out'
                return child.stdout.readline().strip()

            assert all(read(child) == 'ready' for child in children)
            for child in children:
                child.stdin.write('start\n')
                child.stdin.flush()
            results = [json.loads(read(child)) for child in children]
            for child in children:
                child.stdin.write('finish\n')
                child.stdin.flush()
            assert all(child.wait(timeout=15) == 0 for child in children)
            return results
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()


def test_slot_race(env):
    configure(env, MAX_PARALLEL=1)
    slots = env / 'home/slots'
    slots.mkdir()
    lock = slots / '0.lock'
    for pid in ('', 'garbage', str(os.getpid()), '999999'):
        lock.write_text(pid)
        inode = lock.stat().st_ino
        assert sorted(race('slot = b.try_slot(); result = bool(slot)')) == [False, True]
        assert baton.busy_slots() == 0 and lock.stat().st_ino == inode


def test_hold_race(env):
    results = race("""b.now = lambda: 1700000000 + i * 60
result = b.set_hold('rate limit')""")
    assert baton.hold_until() == max(results) == 1700001860


def test_ledger_race(env):
    race("""info = dict(finished='utc', model='m', effort='high', ok=True, minutes=1, tokens=0,
            week_used_after='', window_used_after='')
result = b.ledger_row('task', info, dict(OWNER='a\\tb"c', LINE=str(i)))""")
    with (env / 'home/ledger.tsv').open(newline='') as src:
        header, first, second = csv.reader(src, delimiter='\t')
    assert header[0] == 'finished' and first[3] == second[3] == 'a\tb"c'
    assert {first[2], second[2]} == {'0', '1'}


@pytest.mark.parametrize('commands', [('queue', 'queue'), ('queue', 'run'), ('run', 'run')])
def test_runner_race(env, commands):
    d = task(env)
    baton.add([d])
    # Stop the winner inside Popen while the other process tries to acquire its lock.
    code = f"""
import sys
from solo_baton import baton as b
def pause(*args, **kwargs):
    print('locked', flush=True)
    input()
    raise OSError()
b.subprocess.Popen = pause
sys.exit(b.main({['queue'] if commands[0] == 'queue' else ['run', d]!r}))
"""
    with subprocess.Popen([sys.executable, '-c', code], text=True, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as child:
        try:
            assert child.stdout.readline().strip() == 'locked'
            assert baton.main(['queue'] if commands[1] == 'queue' else ['run', d]) == 1
            assert baton.busy_slots() == 1
        finally:
            child.communicate('\n', timeout=15)
    assert child.returncode == 1 and not baton.busy_slots()


def test_claim_race(env):
    board = env / 'board'
    board.write_text('## T1\n## T2\n')
    assert sorted(race(f"result = b.board_claim({str(board)!r}, 'T1', str(i))")) == [0, 1]
    board.write_text('## T1\n## T2\n')
    assert race(f"result = b.board_claim({str(board)!r}, 'T' + str(i+1), str(i))") == [0, 0]
    assert board.read_text().count('Claimed:') == 2


def test_new_race(env):
    d = env / 'new'
    assert sorted(race(f"result = b.new({str(d)!r}, 'simple', '', str(i))")) == [0, 1]
    assert (d / 'prompt.md').exists() and baton.task_env(d)['OWNER'] in ('0', '1')


def test_swapped_task_root(env, monkeypatch):
    folder = Path(task(env))
    other = Path(task(env, 'other'))

    def swap(*args):
        folder.rename(env / 'saved')
        folder.symlink_to(other)
        return True

    monkeypatch.setattr(baton, 'wait_for_room', swap)
    assert baton.run_one(folder) == 2
    assert not (other / '.baton.lock').exists()


def test_checked_config_reused(env, monkeypatch):
    d = Path(task(env, SEARCH=0, OWNER='before'))
    original = baton.launch

    def change(task):
        (d / 'task.env').write_text('OWNER=after\nSEARCH=1\nCWD=missing')
        return original(task)

    monkeypatch.setattr(baton, 'launch', change)
    assert baton.run_one(d) == 0
    assert '--search' not in (d / 'argv.txt').read_text()
    assert 'before' in (env / 'home/ledger.tsv').read_text()


def test_real_child_reaped_before_unlock(env, monkeypatch):
    # The child blocks on stdin until terminated, independent of scheduler speed.
    d = task(env)
    children = []
    popen = subprocess.Popen
    release = baton.release_slot

    def start(*args, **kwargs):
        child = popen([sys.executable, '-c', 'input()'], stdin=subprocess.PIPE)
        children.append(child)
        return child

    def interrupt(_):
        raise KeyboardInterrupt

    def verify(slot):
        assert children[0].returncode is not None
        release(slot)

    monkeypatch.setattr(subprocess, 'Popen', start)
    monkeypatch.setattr(baton, 'release_slot', verify)
    baton.add([d])
    with pytest.raises(KeyboardInterrupt):
        baton.run_queue(1, interrupt)
    children[0].stdin.close()
    assert baton.busy_slots() == 0


def test_board_and_help_commands(env, capsys):
    with pytest.raises(SystemExit) as exc:
        baton.main(['--help'])
    assert exc.value.code == 0
    baton.main(['init'])
    baton.main(['new', str(env / 'new')])
    output = capsys.readouterr().out
    assert 'baton check' in output and 'baton.py' not in output
    board = (Path(baton.TEMPLATES) / 'board.md').read_text()
    assert board.count('baton.py') == 1 and 'python3 scripts/baton.py' in board


def test_docs_aligned():
    root = Path(__file__).resolve().parents[1]
    en, zh = [(root / name).read_text().splitlines() for name in ('README.md', 'README.zh-CN.md')]
    assert len(en) == len(zh)
    for left, right in zip(en, zh):
        assert bool(left) == bool(right)
        for prefix in ('#', '|', '- ', '```', 'baton '):
            assert left.startswith(prefix) == right.startswith(prefix)
        if left.startswith('baton '):
            assert left.split('#')[0].strip() == right.split('#')[0].strip()
    for doc in (en, zh):
        assert any('COPY_ROOT' in line for line in doc)
        run = next(i for i, line in enumerate(doc) if line.startswith('baton run '))
        assert doc[run + 1].startswith('#') and 'verdict.md' in doc[run + 1]
        assert doc[run + 2].startswith('baton accept ')


def test_retry_parser_without_locale(env, monkeypatch):
    class DateTime(datetime.datetime):
        @classmethod
        def strptime(cls, *args):
            raise AssertionError('locale-dependent parser used')

    monkeypatch.setattr(datetime, 'datetime', DateTime)
    text = 'try again at Feb 28, 2027 1:15 PM'
    assert time.localtime(baton.parse_try_again(text)).tm_hour == 13

    def broken(_):
        raise OverflowError

    monkeypatch.setattr(time, 'mktime', broken)
    assert baton.parse_try_again(text) is None


def test_four_failed_attempts(env, monkeypatch):
    monkeypatch.setenv('FAKE_CODEX', 'limit')
    d = task(env)
    assert baton.run_one(d, lambda _: (env / 'home/hold_until').write_text('0')) == 1
    assert (env / 'home/ledger.tsv').read_text().count('\tlimit\t') == 4
    assert baton.state(d) == 'pending'


def test_hold_atomic_read(env, monkeypatch):
    hold = env / 'home/hold_until'
    hold.write_text('100')
    original = os.replace

    def inspect(src, dest):
        assert baton.hold_until() == 100
        assert float(Path(src).read_text()) > 100
        original(src, dest)

    monkeypatch.setattr(os, 'replace', inspect)
    assert baton.set_hold('limit') == baton.hold_until()


def test_cli_from_checkout(env):
    script = Path(__file__).resolve().parents[1] / 'scripts/baton.py'
    d = env / 'job'

    def cli(*args):
        return subprocess.run([sys.executable, script, *args], cwd=env, capture_output=True, timeout=15)

    assert cli('init').returncode == 0
    assert cli('new', d, '--level', 'complex', '--line', 'research', '--owner', 'me').returncode == 0
    assert cli('check', d).returncode == 2
    (d / 'prompt.md').write_text('Hello')
    assert cli('check', d).returncode == 0
    assert cli('run', d).returncode == 0
    assert cli('accept', d).returncode == 1
    (d / 'verdict.md').write_text('OK')
    assert cli('accept', d).returncode == 0
    assert cli('status').returncode == 0
    assert cli('board', 'init', 'work/board.md').returncode == 0
    assert cli('board', 'claim', 'work/board.md', 'T1', 'research-session').returncode == 0
