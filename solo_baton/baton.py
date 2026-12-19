"""solo-baton: Claude Code conducts, the Codex CLI does whole jobs, you accept the result.

  baton init                          create the home folder: config.env, an empty blocklist
  baton new <dir> [--level complex]   new task folder: prompt.md and task.env from the templates
  baton check <dir>                   run the outbound filter and the template check; sends nothing
  baton run <dir>                     run one task now: waits for a free slot and for quota
  baton add <dir>...                  put tasks on the shared queue
  baton queue [--parallel N]          process pending jobs in the shared queue
  baton remove <dir>...                remove paths from the shared queue
  baton status                        quota, pacing advice, shared wait, running jobs, queue
  baton accept <dir>                  check a successful answer and a filled verdict
  baton board init <file>             new task board
  baton board claim <file> <id> <who> write "Claimed: who, time" under the task, unless someone has it
  baton board watch <file> [--follow] wait until the board changes, then print one line

A task folder holds prompt.md (required) and task.env (optional, KEY=VALUE):
  LEVEL=simple|complex   EFFORT=low|medium|high|xhigh|max   SEARCH=1|0   URGENT=1
  SANDBOX=read-only|workspace-write   CWD=<a copy of the repo, directory name contains the copy mark>
  LINE=<area of work>   OWNER=<the session that accepts the result>
Successful jobs publish answer.md. Completed attempts update done.json and the ledger.

Settings live in $BATON_HOME/config.env (default ~/.solo-baton). Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import glob
import hashlib
import json
import math
import os
import re
import shlex
import stat
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .storage import atomic_write, file_lock, input_file, private_file

WEEK = 7 * 24 * 3600
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
OUTPUTS = {'answer.md', 'run.log', 'done.json', '.running', '.failed', 'verdict.md'}
BAD_EXT = {'.mp4', '.mov', '.avi', '.mkv', '.wav', '.npy', '.npz', '.pt', '.pth', '.ckpt', '.safetensors',
           '.onnx', '.tif', '.tiff', '.h5', '.hdf5', '.parquet', '.arrow', '.zarr', '.bag', '.mcap', '.db',
           '.sqlite', '.zip', '.tar', '.gz', '.7z', '.pem', '.p12', '.key'}
KEY_PAT = re.compile(r'(sk-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}'
                     r'|ghp_[A-Za-z0-9]{20,}|github_[p]at_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}'   # [p]: keeps secret scanners quiet
                     r'|AIza[0-9A-Za-z_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)')
PLACEHOLDER = re.compile(r'<<[^<>]*>>')
TRY_AGAIN = re.compile(r'try again at ([A-Za-z]+) (\d{1,2})(?:st|nd|rd|th)?,? (\d{4}),? (\d{1,2}:\d{2}) ?([AP]M)', re.I)
TEMPLATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates')

# Default CLI overrides. Their effect depends on the CLI version and configuration.
DEFAULT_OFF = ','.join([f'plugins.{n}@openai-bundled.enabled=false' for n in
                        ('chrome', 'browser', 'computer-use', 'unified-computer-use', 'codex-app-tools')]
                       + ['mcp_servers.node_repl.enabled=false'])

DEFAULTS = {
    'CODEX': 'codex',                    # command that runs the Codex CLI
    'CODEX_SESSIONS': '~/.codex/sessions',
    'CODEX_OFF': DEFAULT_OFF,            # comma-separated -c overrides added to every job
    'MODEL_SIMPLE': '',                  # empty: the Codex default model
    'MODEL_COMPLEX': '',
    'EFFORT_SIMPLE': 'low',
    'EFFORT_COMPLEX': 'high',
    'MAX_PARALLEL': '2',                 # jobs at once per BATON_HOME
    'PACE_GAP': '15',                    # weekly use this many points ahead of the week: urgent jobs only
    'WINDOW_STOP': '85',                 # wait at or above this share of the 5-hour window
    'WEEK_STOP': '98',                   # stop at or above this share of the week
    'MAX_FILE_MB': '3',
    'COPY_MARK': 'gpt_',
    'COPY_ROOT': '',
}


# ---------- settings ----------
def home():
    return os.path.expanduser(os.environ.get('BATON_HOME', '~/.solo-baton'))


def ensure_home():
    folder = Path(home())
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink():
        raise ValueError('BATON_HOME must not be a symbolic link')
    if stat.S_IMODE(folder.stat().st_mode) != 0o700:
        folder.chmod(0o700)


def shared_lock(name, blocking=True):
    ensure_home()
    return file_lock(path(name), blocking)


def parse_env(lines):
    out = {}
    for line in lines:
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            k, v = line.split('=', 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'' and v[0] not in v[1:-1]:
                v = v[1:-1]
            out[k.strip()] = os.path.expanduser(v)
    return out


def read_env(filename):
    try:
        with open(filename, encoding='utf-8-sig') as lines:
            return parse_env(lines)
    except FileNotFoundError:
        return {}


def positive_int(value):
    if not re.fullmatch(r'[0-9]+', str(value)) or int(value) < 1:
        raise ValueError('expected an integer >= 1')
    return int(value)


def positive_interval(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError('expected an interval > 0')
    return number


def conf():
    c = dict(DEFAULTS)
    c.update(read_env(os.path.join(home(), 'config.env')))
    for key in ('WINDOW_STOP', 'WEEK_STOP', 'PACE_GAP', 'MAX_FILE_MB', 'MAX_PARALLEL'):
        try:
            if key == 'MAX_PARALLEL':
                positive_int(c[key])
            elif key == 'MAX_FILE_MB':
                if not 0 < float(c[key]) * 1_000_000 < sys.maxsize:
                    raise ValueError
            elif not 0 <= float(c[key]) <= 100:
                raise ValueError
        except ValueError:
            raise ValueError(f'invalid {key}') from None
    return c


def task_env(d):
    return read_env(os.path.join(d, 'task.env'))


def path(name):
    return os.path.join(home(), name)


def now():
    return time.time()


def ts(t=None):
    return datetime.datetime.fromtimestamp(now() if t is None else t, datetime.timezone.utc).strftime('%m-%d %H:%M UTC')


def tilde(p):
    h = os.path.expanduser('~')
    return '~' + p[len(h):] if p == h or p.startswith(h + os.sep) else p


# ---------- quota: read what Codex itself records ----------
def latest_limits(sessions=None):
    """Return {'primary': {...}, 'secondary': {...}} from the newest Codex session logs, or None.

    primary is the 5-hour window, secondary the week. For each, the window with the latest reset time wins
    (an early reset can leave an old window at 100% in older logs); within one window, the highest use wins.
    """
    sessions = os.path.expanduser(sessions or conf()['CODEX_SESSIONS'])
    files = []
    for filename in glob.iglob(os.path.join(sessions, '**', '*.jsonl'), recursive=True):
        try:
            files.append((os.path.getmtime(filename), filename))
        except OSError:
            continue
    best = {'primary': None, 'secondary': None}
    t = now()
    for modified, filename in sorted(files, reverse=True)[:80]:
        if t - modified > WEEK:
            break
        try:
            with open(filename, 'rb') as lines:
                for line in lines:
                    if b'"rate_limits"' not in line:
                        continue
                    try:
                        event = json.loads(line)
                        payload = event['payload']
                        if event.get('type', 'event_msg') != 'event_msg' or payload.get('type', 'token_count') != 'token_count':
                            continue
                        limits = payload['rate_limits']
                    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                        continue
                    if isinstance(limits, dict):
                        for key, minutes in (('primary', 300), ('secondary', 10080)):
                            update_window(best, key, limits.get(key), minutes, t)
        except OSError:
            continue
    return best if any(best.values()) else None


def update_window(best, key, window, minutes, current):
    if not isinstance(window, dict) or window.get('window_minutes', minutes) != minutes:
        return
    try:
        if isinstance(window['used_percent'], bool) or isinstance(window['resets_at'], bool):
            return
        reset = int(window['resets_at'])
        used = float(window['used_percent'])
        if reset <= current or not 0 <= used <= 100:
            return
        ts(reset)  # Reject timestamps that cannot be displayed on this platform.
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return
    old = best[key]
    if (old is None or reset > old['resets_at'] + 600
            or (abs(reset - old['resets_at']) <= 600 and used > old['used_percent'])):
        best[key] = {'used_percent': used, 'resets_at': reset}


def budget():
    rl = latest_limits()
    if not rl:
        return None
    out = {k: {'used': w['used_percent'], 'resets_at': w['resets_at']} if w else None
           for k, w in rl.items()}
    if not out['secondary']:
        out.update(week_elapsed=None, gap=None, advice='unknown')
        return out
    ra = out['secondary']['resets_at']
    out['week_elapsed'] = min(max((now() - (ra - WEEK)) / WEEK, 0.0), 1.0) * 100
    out['gap'] = out['week_elapsed'] - out['secondary']['used']
    g, pace = out['gap'], float(conf()['PACE_GAP'])
    if g > 10:
        out['advice'] = 'well behind: send more work; the hardest questions may use xhigh'
    elif g > 3:
        out['advice'] = 'a little behind: send more work'
    elif g >= -pace:
        out['advice'] = 'on pace'
    else:
        out['advice'] = 'too fast: urgent jobs only (URGENT=1 in task.env), effort high at most'
    return out


def hold_until():
    try:
        value = float(Path(path('hold_until')).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return 0.0
    if not math.isfinite(value) or value < 0:
        raise ValueError('invalid hold_until')
    ts(value)
    return value


MONTHS = 'january february march april may june july august september october november december'.split()


def parse_try_again(text):
    """Parse the last valid English retry time in the CLI's local time zone."""
    result = None
    for match in TRY_AGAIN.finditer(text):
        mon, day, year, hm, ampm = match.groups()
        try:
            month = next(i for i, name in enumerate(MONTHS, 1) if mon.lower() in (name, name[:3]))
            hour, minute = map(int, hm.split(':'))
            if not 1 <= hour <= 12:
                continue
            hour = hour % 12 + (12 if ampm.upper() == 'PM' else 0)
            dt = datetime.datetime(int(year), month, int(day), hour, minute)
            stamp = time.mktime(dt.timetuple())
            if datetime.datetime.fromtimestamp(stamp) == dt:
                result = stamp
        except (ValueError, OverflowError, OSError, StopIteration):
            continue
    return result


def set_hold(text):
    retry = parse_try_again(text)
    current = now()
    until = retry + 60 if retry is not None and retry > current else current + 1800
    with shared_lock('hold.lock'):
        until = max(hold_until(), until)
        atomic_write(path('hold_until'), str(until))
    print(f'[{ts()}] limit reached: no session starts a job before {ts(until)}', flush=True)
    return until


def try_slot():
    count = positive_int(conf()['MAX_PARALLEL'])
    ensure_home()
    folder = Path(path('slots'))
    folder.mkdir(mode=0o700, exist_ok=True)
    for i in range(count):
        handle = file_lock(folder / f'{i}.lock', blocking=False)
        if handle:
            return handle
    return None


def release_slot(handle):
    handle.close()


def busy_slots():
    count = 0
    for filename in Path(path('slots')).glob('*.lock'):
        handle = file_lock(filename, blocking=False)
        if handle:
            handle.close()
        else:
            count += 1
    return count


# ---------- outbound filter ----------
def blocklist():
    try:
        with open(path('blocklist.txt'), encoding='utf-8-sig') as lines:
            return [w.strip().casefold() for w in lines if w.strip() and not w.lstrip().startswith('#')]
    except FileNotFoundError:
        return []


def sensitive(name, words):
    folded = name.casefold()
    return KEY_PAT.search(name) or any(word in folded for word in words)


def route(cfg, settings=None):
    c = settings or conf()
    level = cfg.get('LEVEL', 'complex')
    if level not in ('simple', 'complex'):
        raise ValueError('LEVEL must be simple or complex')
    effort = cfg.get('EFFORT', c['EFFORT_SIMPLE' if level == 'simple' else 'EFFORT_COMPLEX'])
    if effort not in EFFORTS:
        raise ValueError('invalid EFFORT')
    return c['MODEL_SIMPLE' if level == 'simple' else 'MODEL_COMPLEX'], effort


def workspace(d, cfg, settings):
    write = cfg.get('SANDBOX') == 'workspace-write'
    if write and not cfg.get('CWD'):
        raise ValueError('write mode needs CWD set to a copy')
    try:
        cwd = Path(cfg.get('CWD') or d).expanduser().resolve(strict=True)
        if not cwd.is_dir():
            raise ValueError('CWD must be a directory')
        if write:
            mark = settings['COPY_MARK'].strip()
            if not mark or mark not in cwd.name:
                raise ValueError('invalid workspace copy name (COPY_MARK)')
            if settings['COPY_ROOT']:
                root = Path(settings['COPY_ROOT']).expanduser().resolve(strict=True)
                if cwd == root or not cwd.is_relative_to(root):
                    raise ValueError('workspace copy must be below COPY_ROOT')
    except (OSError, RuntimeError):
        raise ValueError('cannot resolve CWD or copy root') from None
    return str(cwd)


def walk_error(error):
    raise error


def scan(d, settings, problems):
    words = blocklist()
    limit = int(float(settings['MAX_FILE_MB']) * 1_000_000)
    if sensitive(d.name, words):
        raise ValueError('sensitive task directory name')
    if d.is_symlink() or not d.is_dir():
        raise ValueError('task must be a directory, symbolic links refused')
    cfg = {}
    found_prompt = False
    for root, dirs, files in os.walk(d, onerror=walk_error):
        for name in sorted(dirs + files):
            fp = Path(root) / name
            rel = str(fp.relative_to(d))
            if sensitive(rel, words):
                raise ValueError('sensitive file or directory name')
            mode = fp.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise ValueError('symbolic link refused')
            top = fp.parent == d
            if stat.S_ISDIR(mode):
                if top and name in OUTPUTS | {'task.env', '.baton.lock'}:
                    raise ValueError('expected a regular task file')
                continue
            if not stat.S_ISREG(mode):
                raise ValueError('special file refused')
            if top and name in OUTPUTS:
                continue
            if os.path.splitext(name)[1].lower() in BAD_EXT:
                problems.append(f'data, model or key file: {rel}')
                continue
            with input_file(fp) as src:
                raw = src.read(limit + 1)
            if len(raw) > limit or b'\0' in raw:
                problems.append(f'oversized or binary data file: {rel}')
                continue
            try:
                txt = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                problems.append(f'unsupported encoding: {rel}')
                continue
            folded = txt.casefold()
            for index, word in enumerate(words, 1):
                if word in folded:
                    problems.append(f'{rel} contains a blocked word (entry {index} in blocklist.txt)')
            if KEY_PAT.search(txt):
                problems.append(f'{rel} contains something that looks like a key or token')
            if name in ('prompt.md', 'gemini_prompt.md'):
                left = PLACEHOLDER.findall(txt)
                if left:
                    problems.append(f'{rel} still has {len(left)} unfilled <<...>> placeholder(s)')
                if not txt.strip():
                    problems.append(f'{rel} is empty')
            if top and name == 'prompt.md':
                found_prompt = True
            if top and name == 'task.env':
                cfg = parse_env(txt.splitlines())
    if not found_prompt:
        problems.append('no prompt.md')
    return cfg


@dataclass
class Task:
    folder: Path
    settings: dict
    cfg: dict
    model: str
    effort: str


def inspect_task(d):
    problems = []
    try:
        folder = Path(d).absolute()
        settings = conf()
        cfg = scan(folder, settings, problems)
        for key in ('SEARCH', 'URGENT'):
            if cfg.get(key, '0') not in ('0', '1'):
                problems.append(f'{key} must be 0 or 1')
        if cfg.get('SANDBOX', 'read-only') not in ('read-only', 'workspace-write'):
            problems.append('SANDBOX must be read-only or workspace-write')
        cfg['CWD'] = workspace(folder, cfg, settings)
        model, effort = route(cfg, settings)
        if not problems:
            return Task(folder, settings, cfg, model, effort), []
    except (OSError, UnicodeError):
        problems.append('unable to read task or settings')
    except ValueError as exc:
        problems.append(str(exc))
    return None, problems


def check(d):
    return inspect_task(d)[1]


def checked(d, message):
    task, problems = inspect_task(d)
    if problems:
        print(message + ':\n  ' + '\n  '.join(problems))
    return task


# ---------- one job ----------
def regular(fp):
    try:
        return stat.S_ISREG(fp.lstat().st_mode)
    except FileNotFoundError:
        return False


def result_info(folder):
    fp = folder / 'done.json'
    if regular(fp):
        try:
            data = json.loads(fp.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
        except (ValueError, RecursionError):
            pass
    return {}


def state(d):
    folder = Path(d)
    if (folder / '.running').exists():
        return 'running'
    if (folder / '.failed').exists():
        return 'failed'
    answer = folder / 'answer.md'
    if regular(answer) and answer.stat().st_size and result_info(folder).get('ok') is True:
        return 'done'
    return 'pending'


def command(d, task=None, output=None):
    if task is None:
        task, problems = inspect_task(d)
        if not task:
            raise ValueError(', '.join(problems))
    c, cfg = task.settings, task.cfg
    cmd = shlex.split(c['CODEX'])
    if not cmd:
        raise ValueError('empty CODEX command')
    if output is None:
        output = task.folder / f'answer.{uuid.uuid4().hex}.tmp'
    for override in filter(None, (x.strip() for x in c['CODEX_OFF'].split(','))):
        cmd += ['-c', override]
    if cfg.get('SEARCH', '1') == '1':
        cmd.append('--search')
    cmd += ['exec'] + (['-m', task.model] if task.model else [])
    cmd += ['-c', f'model_reasoning_effort={task.effort}', '-s', cfg.get('SANDBOX', 'read-only'),
            '--skip-git-repo-check', '-C', cfg['CWD'], '-o', str(output), '-']
    return cmd


def ledger_row(d, info, cfg=None):
    if cfg is None:
        cfg = task_env(d)
    with shared_lock('ledger.lock'), private_file(path('ledger.tsv'), append=True) as fh:
        writer = csv.writer(fh, delimiter='\t')
        if os.fstat(fh.fileno()).st_size == 0:
            writer.writerow('finished task line owner model effort result minutes tokens week_used_pct window_used_pct'.split())
        writer.writerow((info['finished'], tilde(str(d)), cfg.get('LINE', ''), cfg.get('OWNER', ''),
                         info['model'], info['effort'], 'ok' if info['ok'] else ('limit' if info['limit_hit'] else 'failed'),
                         info['minutes'], info['tokens'], info['week_used_after'], info['window_used_after']))


def failed(folder, message):
    with private_file(folder / '.failed') as out:
        out.write(message + '\n')


def reap(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@dataclass
class Job:
    task: Task
    run_id: str
    output: Path
    started: float
    process: subprocess.Popen


@contextmanager
def launch(task):
    folder = task.folder
    marker = folder / '.running'
    run_id = uuid.uuid4().hex
    output = folder / f'answer.{run_id}.tmp'
    process = None
    try:
        with private_file(marker) as out:
            out.write(str(os.getpid()))
        (folder / '.failed').unlink(missing_ok=True)
        cmd = command(folder, task, output)
        if os.path.lexists(output):
            raise ValueError('answer path already exists')
        with private_file(folder / 'run.log') as log, input_file(folder / 'prompt.md') as prompt:
            process = subprocess.Popen(cmd, stdin=prompt, stdout=log, stderr=subprocess.STDOUT, cwd=task.cfg['CWD'])
        print(f'[{ts()}] start {folder.name} ({task.model or "default model"}, {task.effort})', flush=True)
        yield Job(task, run_id, output, now(), process)
        if process.poll() is None:
            reap(process)
            failed(folder, 'interrupted')
    except BaseException as exc:
        if process is not None:
            reap(process)
        failed(folder, f'{"interrupted" if process is not None else "launch failed"}: {type(exc).__name__}')
        raise
    finally:
        marker.unlink(missing_ok=True)
        if process is not None:
            output.unlink(missing_ok=True)


LIMIT = re.compile(r'usage limit|rate limit|too many requests|\b429\b', re.I)


def finish(job):
    task = job.task
    folder = task.folder
    rc = job.process.returncode
    logtxt = (folder / 'run.log').read_text(encoding='utf-8', errors='replace')
    tok = re.findall(r'tokens used\s*([\d,]+)', logtxt)
    th = re.search(r'session id:\s*([0-9a-f-]{20,})', logtxt)
    ok = rc == 0 and regular(job.output) and job.output.stat().st_size > 0
    lines = logtxt.splitlines()
    # Prefer CLI diagnostics over examples echoed from a prompt.
    diagnostics = [line for line in lines if re.search(r'\bERROR\b', line, re.I)]
    errors = [line for line in (diagnostics or lines) if LIMIT.search(line)]
    limit_hit = not ok and bool(errors)
    if limit_hit:
        first = lines.index(errors[0])
        set_hold('\n'.join(lines[first:]))
    elif not ok:
        failed(folder, f'rc={rc}, see run.log')
    b = budget() or {}
    finished = datetime.datetime.fromtimestamp(now(), datetime.timezone.utc).isoformat(timespec='seconds')
    info = {'run_id': job.run_id, 'ok': ok, 'limit_hit': limit_hit, 'rc': rc,
            'model': task.model or 'default', 'effort': task.effort,
            'minutes': round((now() - job.started) / 60, 1), 'tokens': tok[-1].replace(',', '') if tok else '',
            'thread': th.group(1) if th else '', 'week_used_after': (b.get('secondary') or {}).get('used', ''),
            'window_used_after': (b.get('primary') or {}).get('used', ''), 'finished': finished}
    if ok:
        verdict = folder / 'verdict.md'
        if regular(verdict):
            info['previous_verdict'] = hashlib.sha256(verdict.read_bytes()).hexdigest()
        os.replace(job.output, folder / 'answer.md')
    atomic_write(folder / 'done.json', json.dumps(info, indent=1))
    ledger_row(folder, info, task.cfg)
    print(f"[{ts()}] end {folder.name}: {'ok' if ok else ('limit reached' if limit_hit else 'failed')}, "
          f"{info['minutes']} min, {info['tokens'] or '?'} tokens", flush=True)
    return info


def room(urgent=False):
    """None if ready, False if stopped for the week, otherwise a delay and reason."""
    c = conf()
    b = budget()
    if b and b['secondary'] and b['secondary']['used'] >= float(c['WEEK_STOP']):
        return False
    h = hold_until()
    if h > now():
        return min(h - now() + 5, 1800), f'shared wait until {ts(h)}'
    if not b:
        return None
    if b['primary'] and b['primary']['used'] >= float(c['WINDOW_STOP']):
        return max(60, min(b['primary']['resets_at'] - now() + 60, 1800)), f"5-hour window at {b['primary']['used']:.0f}%"
    if b['gap'] is not None and b['gap'] < -float(c['PACE_GAP']) and not urgent:
        return 1800, f"week at {b['secondary']['used']:.0f}%, {-b['gap']:.0f} points ahead of the week: urgent jobs only"
    return None


def wait_for_room(urgent=False, sleep=time.sleep):
    while True:
        r = room(urgent)
        if r is None:
            return True
        if r is False:
            print(f'[{ts()}] the weekly limit is used up; stopping', flush=True)
            return False
        wait, why = r
        print(f'[{ts()}] {why}; waiting {wait / 60:.0f} min', flush=True)
        sleep(wait)


@contextmanager
def attempt(d, queued=False):
    """Hold both locks through finish. Yield a Job, an exit code, or None to wait."""
    folder = Path(d)
    if folder.is_symlink() or not folder.is_dir():
        print('not sent: invalid task directory')
        yield 2
        return
    lock = file_lock(folder / '.baton.lock', blocking=False)
    if not lock:
        print('this task is already running')
        yield 1
        return
    with lock:
        slot = try_slot()
        if not slot:
            yield None
            return
        try:
            task = checked(d, 'not sent')
            if not task:
                yield 2
                return
            # The task lock, not a leftover marker, establishes ownership.
            (folder / '.running').unlink(missing_ok=True)
            current = state(d)
            if queued and current != 'pending':
                yield 0 if current == 'done' else 1
                return
            allowed = room(task.cfg.get('URGENT') == '1')
            if allowed is not None:
                yield 3 if allowed is False else None
                return
            with launch(task) as job:
                yield job
        finally:
            release_slot(slot)


def run_one(d, sleep=time.sleep):
    d = os.path.abspath(d)
    attempts = 0
    while attempts < 4:
        task = checked(d, 'not sent')
        if not task:
            return 2
        if not wait_for_room(task.cfg.get('URGENT') == '1', sleep):
            return 3
        try:
            with attempt(d) as job:
                if isinstance(job, int):
                    return job
                if job:
                    attempts += 1
                    job.process.wait()
                    info = finish(job)
                    if not info['limit_hit']:
                        return 0 if info['ok'] else 1
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f'task failed: {type(exc).__name__}', file=sys.stderr)
            return 1
        if job is None and hold_until() <= now():
            sleep(60)
    return 1


# ---------- the shared queue ----------
def read_queue():
    try:
        with open(path('queue.txt'), encoding='utf-8') as lines:
            return list(dict.fromkeys(os.path.expanduser(s.rstrip('\n')) for s in lines if s.rstrip('\n')))
    except FileNotFoundError:
        return []


def controls(value):
    return any(ch in str(value) for ch in '\r\n\t')


def edit_queue(dirs, remove=False):
    rejected = False
    with shared_lock('queue.lock'):
        entries = dict.fromkeys(read_queue())
        for name in dirs:
            d = os.path.abspath(name)
            if controls(name) or controls(d):
                print('control characters are not allowed in queue paths')
                rejected = True
            elif remove:
                entries.pop(d, None)
            elif not checked(d, 'not queued'):
                rejected = True
            elif d not in entries:
                entries[d] = None
                print(f'queued {Path(d).name}')
        atomic_write(path('queue.txt'), ''.join(d + '\n' for d in entries))
    return 2 if rejected else 0


def add(dirs):
    return edit_queue(dirs)


def run_queue(parallel, sleep=time.sleep):
    parallel = positive_int(parallel)
    lock = shared_lock('runner.pid', blocking=False)
    if not lock:
        print('the queue is already being run')
        return 1
    with lock:
        lock.truncate(0)
        lock.write(str(os.getpid()))
        lock.flush()
        return run_locked_queue(parallel, sleep)


def run_locked_queue(parallel, sleep):
    active = {}
    finished = set()
    codes = set()
    try:
        while True:
            for d, (job, stack) in list(active.items()):
                if job.process.poll() is not None:
                    with stack:
                        del active[d]
                        info = finish(job)
                        if not info['limit_hit']:
                            finished.add(d)
                            if not info['ok']:
                                codes.add(1)
            waiting = False
            for d in read_queue():
                if d in finished or d in active:
                    continue
                if len(active) >= parallel:
                    break
                task = checked(d, 'not queued')
                if not task:
                    codes.add(2)
                    finished.add(d)
                    continue
                current = state(d)
                if current in ('done', 'failed'):
                    finished.add(d)
                    if current == 'failed':
                        print(f'previously failed: {task.folder.name}')
                        codes.add(1)
                    continue
                allowed = room(task.cfg.get('URGENT') == '1')
                if allowed is False:
                    codes.add(3)
                    finished.add(d)
                    continue
                if allowed is not None:
                    waiting = True
                    continue
                with ExitStack() as stack:
                    try:
                        job = stack.enter_context(attempt(d, queued=True))
                    except (OSError, ValueError, subprocess.SubprocessError) as exc:
                        print(f'cannot start task: {type(exc).__name__}', file=sys.stderr)
                        codes.add(1)
                        finished.add(d)
                        continue
                    if job is None:
                        waiting = True
                    elif isinstance(job, int):
                        codes.add(job)
                        finished.add(d)
                    else:
                        active[d] = (job, stack.pop_all())
            if not active and not waiting:
                break
            sleep(20 if active else 30)
    except BaseException:
        # Propagate the interruption through every active job's context manager.
        with ExitStack() as cleanup:
            for _, stack in active.values():
                cleanup.push(stack)
            raise
    if 3 in codes:
        print('the weekly limit is used up; stopping')
    return next((rc for rc in (2, 3, 1) if rc in codes), 0)


def status():
    b = budget() or {}
    for key, name in (('primary', '5-hour window'), ('secondary', 'week')):
        window = b.get(key)
        if not window:
            print(f'{name}: unknown')
            continue
        elapsed = f"{b['week_elapsed']:.0f}% of the week gone, " if key == 'secondary' else ''
        print(f"{name}: {window['used']:.0f}% used, {elapsed}resets {ts(window['resets_at'])}")
    print(f"pace: {b.get('advice', 'unknown')}")
    h = hold_until()
    if h > now():
        print(f'shared wait: no new jobs before {ts(h)}')
    print(f"running: {busy_slots()} of {conf()['MAX_PARALLEL']} slots")
    q = read_queue()
    if q:
        print('queue:')
        words = blocklist()
        for d in q:
            label = '[redacted]' if sensitive(d, words) else tilde(d)
            print(f'  {state(d):8s} {label}')
    return 0


def accept(d):
    folder = Path(d)
    if folder.is_symlink() or not folder.is_dir():
        print('not accepted: invalid task folder')
        return 1
    lock = file_lock(folder / '.baton.lock', blocking=False)
    if not lock:
        print('not accepted: task in progress')
        return 1
    with lock:
        if state(folder) != 'done':
            print('not accepted: no successful answer')
            return 1
        verdict = folder / 'verdict.md'
        text = verdict.read_bytes() if regular(verdict) else b''
        template = (Path(TEMPLATES) / 'verdict.md').read_bytes()
        if not text.strip() or text.replace(b'\r\n', b'\n').strip() == template.strip():
            print('not accepted: fill in verdict.md')
            return 1
        if hashlib.sha256(text).hexdigest() == result_info(folder).get('previous_verdict'):
            print('not accepted: update verdict.md for this run')
            return 1
        print(f'accepted: {folder.name}')
        return 0


# ---------- set-up ----------
def copy_template(name, dest):
    try:
        with open(dest, 'x', encoding='utf-8') as out:
            out.write((Path(TEMPLATES) / name).read_text(encoding='utf-8'))
    except FileExistsError:
        print(f'kept {dest} (already there)')
        return False
    print(f'wrote {dest}')
    return True


def init():
    ensure_home()
    copy_template('config.env', path('config.env'))
    copy_template('blocklist.txt', path('blocklist.txt'))
    print('create a task with baton new <dir>')
    return 0


def new(d, level, line, owner):
    if controls(line) or controls(owner):
        print('control characters are not allowed in --line or --owner')
        return 2
    folder = Path(d)
    if folder.is_symlink() or sensitive(folder.name, blocklist()):
        print('invalid task folder')
        return 2
    effort = conf()['EFFORT_SIMPLE' if level == 'simple' else 'EFFORT_COMPLEX']
    folder.mkdir(parents=True, exist_ok=True)
    for name in ('prompt.md', 'task.env'):
        if os.path.lexists(folder / name):
            print(f'{name} already exists')
            return 1
    if not copy_template('prompt.md', folder / 'prompt.md'):
        return 1
    try:
        with (folder / 'task.env').open('x', encoding='utf-8') as out:
            out.write(f'LEVEL={level}\nEFFORT={effort}\nSEARCH=1\nLINE={line}\nOWNER={owner}\n'
                      '# URGENT=1\n# SANDBOX=workspace-write\n# CWD=~/scratch/myrepo_gpt_copy\n')
    except FileExistsError:
        print('task.env already exists')
        return 1
    print('fill every <<...>> in prompt.md, then: baton check', d)
    return 0


# ---------- task board ----------
def board_claim(f, task_id, who):
    board = Path(f).expanduser()
    if not who.strip() or ',' in who or controls(who) or not task_id.strip() or controls(task_id):
        print('invalid task id or claimant')
        return 2
    who = who.strip()
    head = re.compile(r'^#{2,4}\s+' + re.escape(task_id) + r'(?=\.?\s|\.?$)')
    with file_lock(str(board) + '.lock'):
        if not regular(board):
            print('invalid board')
            return 2
        lines = board.read_text(encoding='utf-8').split('\n')
        matches = [i for i, line in enumerate(lines) if head.match(line)]
        if len(matches) != 1:
            print('missing or duplicate task id')
            return 1
        i = matches[0]
        for line in lines[i + 1:]:
            if line.startswith('#'):
                break
            claim = re.match(r'^Claimed:\s*(.+?),', line)
            if claim:
                print(f'{task_id} is already claimed by {claim.group(1)}')
                return 1 if claim.group(1) != who else 0
        lines.insert(i + 1, f'Claimed: {who}, {ts()}')
        atomic_write(board, '\n'.join(lines), board.stat().st_mode & 0o777)
        print(f'claimed {task_id} for {who}')
        return 0


def stamp(f):
    try:
        st = os.stat(f)
        return st.st_ino, st.st_mtime_ns, st.st_size
    except FileNotFoundError:
        return None


def board_watch(f, interval=60, follow=False, sleep=time.sleep):
    f = os.path.expanduser(f)
    interval = positive_interval(interval)
    previous = stamp(f)
    while True:
        sleep(interval)
        current = stamp(f)
        if current != previous:
            print(f'board changed {ts()}: {f}', flush=True)
            if not follow:
                return 0
            previous = current


def main(argv=None):
    try:
        return dispatch(argv)
    except ValueError as exc:
        print(f'invalid input: {exc}', file=sys.stderr)
        return 2
    except (OSError, RuntimeError, OverflowError) as exc:
        print(str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('interrupted', file=sys.stderr)
        return 1


def dispatch(argv):
    ap = argparse.ArgumentParser(prog='baton', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('init')
    p = sub.add_parser('new')
    p.add_argument('dir')
    p.add_argument('--level', choices=['simple', 'complex'], default='complex')
    p.add_argument('--line', default='')
    p.add_argument('--owner', default='')
    for name in ('check', 'run', 'accept'):
        sub.add_parser(name).add_argument('dir')
    for name in ('add', 'remove'):
        sub.add_parser(name).add_argument('dirs', nargs='+')
    sub.add_parser('queue').add_argument('--parallel', type=positive_int)
    sub.add_parser('status')
    bp = sub.add_parser('board').add_subparsers(dest='bcmd', required=True)
    bp.add_parser('init').add_argument('file')
    c = bp.add_parser('claim')
    c.add_argument('file')
    c.add_argument('task_id')
    c.add_argument('who')
    w = bp.add_parser('watch')
    w.add_argument('file')
    w.add_argument('--interval', type=positive_interval, default=60)
    w.add_argument('--follow', action='store_true')
    a = ap.parse_args(argv)
    if a.cmd == 'init':
        return init()
    if a.cmd == 'new':
        return new(os.path.abspath(os.path.expanduser(a.dir)), a.level, a.line, a.owner)
    if a.cmd == 'check':
        task = checked(os.path.abspath(os.path.expanduser(a.dir)), 'not ready')
        if not task:
            return 2
        print(f'ready to send ({task.model or "default model"}, {task.effort})')
        return 0
    if a.cmd == 'run':
        return run_one(os.path.expanduser(a.dir))
    if a.cmd in ('add', 'remove'):
        return edit_queue([os.path.expanduser(x) for x in a.dirs], remove=a.cmd == 'remove')
    if a.cmd == 'queue':
        maximum = positive_int(conf()['MAX_PARALLEL'])
        return run_queue(a.parallel or maximum)
    if a.cmd == 'status':
        return status()
    if a.cmd == 'accept':
        return accept(os.path.abspath(os.path.expanduser(a.dir)))
    if a.cmd == 'board':
        board = Path(a.file).expanduser()
        if a.bcmd == 'init':
            board.parent.mkdir(parents=True, exist_ok=True)
            return 0 if copy_template('board.md', board) else 1
        if a.bcmd == 'claim':
            return board_claim(board, a.task_id, a.who)
        return board_watch(board, a.interval, a.follow)


if __name__ == '__main__':
    sys.exit(main() or 0)
