<h1 align="center">solo-baton</h1>

<p align="center">
A conductor's baton for a one-person company, as a Claude Code skill.<br>
Claude plans and accepts. The Codex CLI does whole jobs on your ChatGPT subscription.
</p>

<p align="center">
<a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/license-Apache%202.0-1F5C88"></a>
<a href="CHANGELOG.md"><img alt="Version 0.1.0" src="https://img.shields.io/badge/version-0.1.0-1F5C88"></a>
<br>
<a href="README.zh-CN.md">中文说明</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/flow-dark.svg">
  <img alt="How a job moves: Claude plans and writes a task folder; baton check refuses blocked words, keys, data files and links; the Codex CLI does the job on your ChatGPT plan, paced to its limits; Claude checks the claims against the sources and writes verdict.md. Gemini reviews important work by hand. Sessions on one BATON_HOME share a cap of two jobs, one wait after a limit hit and one ledger." src="assets/flow-light.svg">
</picture>

Claude plans the work, writes the prompt and hands whole jobs to the Codex CLI, signed in with your ChatGPT subscription. Important work gets a final review from Gemini, by hand. Jobs are paced to the subscription's own limits and filtered before they leave your machine. A result counts only after Claude has checked it and written a verdict.

It is for people who pay for both Claude and ChatGPT and do the research, grant writing, code and business of a company on their own.

## Install
Needs Python 3.9 or newer on macOS or Linux, Claude Code, and the Codex CLI signed in with your ChatGPT account. No other packages.
```bash
codex login   # once, with your ChatGPT account
git clone https://github.com/arete-robotics/solo-baton ~/.claude/skills/solo-baton
python3 ~/.claude/skills/solo-baton/scripts/baton.py init
```
`init` writes `~/.solo-baton/config.env` (models, jobs at once, pacing thresholds) and an empty `~/.solo-baton/blocklist.txt`. Put the names of your customers, suppliers and confidential projects in the blocklist before the first job.

To have a `baton` command on your PATH as well:
```bash
pip install -e ~/.claude/skills/solo-baton
```

## Quick start
In Claude Code:
```text
/solo-baton delegate: list this year's open-source hand-pose models with licence and link
```
Claude writes the task folder, checks it, runs it in the background and, when it ends, checks at least three claims against the original pages before it writes `verdict.md`.

The same steps by hand:
```bash
baton new ~/work/lit-search --level complex --line research --owner me
# fill every <<...>> in ~/work/lit-search/prompt.md
baton check ~/work/lit-search
baton run ~/work/lit-search      # waits for a free slot and for quota
# check answer.md against the sources, then fill in ~/work/lit-search/verdict.md
baton accept ~/work/lit-search   # refuses until the run succeeded and verdict.md is filled in
```

What `baton status` and `baton check` print:

![Terminal output: baton status shows the 5-hour and weekly use and the pace; baton check refuses a folder with a blocked word, a key and a video file](assets/status.svg)

Several sessions or accounts working for one company share a task board:
```bash
baton board init ~/work/board.md
baton board claim ~/work/board.md T1 research-session
baton board watch ~/work/board.md   # checks every 60 seconds, returns on a change
```

Settings and the shared state live in `~/.solo-baton`; set `BATON_HOME` to keep them somewhere else. Sessions that use the same `BATON_HOME` share the job cap and the wait.

## Output
Each task folder ends up with:

| File | What it holds |
|:---|:---|
| `prompt.md` | The prompt, from the template: background, materials, steps, output, done conditions, what not to do |
| `task.env` | `LEVEL`, `EFFORT`, `SEARCH`, `URGENT`, `SANDBOX`, `CWD`, `LINE`, `OWNER` |
| `answer.md` | Codex's final answer from the last successful run |
| `run.log` | Everything the Codex CLI printed in the last run; it can hold text from your prompt |
| `done.json` | Result, run id, minutes, tokens, the Codex thread id, and the 5-hour and weekly use afterwards |
| `verdict.md` | Written by the acceptor: what was checked against which source, what is used, what is not |

Every run that ends also adds one row to `~/.solo-baton/ledger.tsv`: finish time (UTC, to the second), task, area, owner (the acceptor), model, effort, result (`ok`, `limit` or `failed`), minutes, tokens, and weekly and 5-hour use afterwards. A retry adds another row. A field baton cannot read from the log is left blank.

## What it adds
solo-baton adds five things to ideas it builds on:

- **Pacing to your subscription.** It reads the 5-hour and weekly use that Codex itself records. When weekly use runs more than 15 points ahead of the share of the week gone (`PACE_GAP`), only jobs marked urgent start, so the week lasts the week. Every job, urgent or not, waits at 85% of the 5-hour window and stops at 98% of the week.
- **A cap and a shared wait across sessions.** By default, at most two baton jobs at once across the sessions that share one `BATON_HOME`, whichever session sends them. After a limit hit it reads the "try again at" time, or waits 30 minutes if there is none, and every one of those sessions waits until then before it tries again.
- **A filter before anything leaves.** It is a backstop. A task folder is refused if a file or a file name holds a word from your blocklist or something that looks like a key, or if it holds a data or model file type on the list, a file over 3 MB, a binary or non-UTF-8 file, a link, or a prompt with unfilled placeholders. Jobs are started with settings that switch off Codex's bundled browser and computer-use tools.
- **Evidence for every job.** A `done.json` and a ledger row for every run that ends, and an answer when it succeeds; `baton accept` refuses a job until the run succeeded and `verdict.md` is filled in.
- **One board for several sessions and accounts.** Tasks are claimed before anyone starts them, under a lock so two sessions cannot claim the same one. Idle sessions are told when the board file changes, and each job has one acceptor. The board is an agreement between sessions: `baton run` does not read it.

The ideas come from [codex-plugin-cc](https://github.com/openai/codex-plugin-cc) (handing over a whole job, background jobs) and the clink and consensus tools of [PAL MCP](https://github.com/BeehiveInnovations/pal-mcp-server) (command-line subagents, votes across models). Routing by what each model is good at comes from [ccg-workflow](https://github.com/fengshao1227/ccg-workflow), and review by a different model family from [ARIS](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep).

Gemini is a manual step: Claude writes `gemini_prompt.md` next to `prompt.md`, `baton check` checks it, you paste it into the Gemini app and save the answer as `gemini_review.md`. No Gemini command line is assumed.

## One person's numbers
From the author's ledger, 13 to 15 December 2026: one person, Codex on a ChatGPT subscription, three days. One six-second self-test of the tool is left out.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/runs-dark.svg">
  <img alt="Dot chart of 59 Codex runs in order. On the first morning of 13 December, 40 runs in 31 minutes, 38 of them stopped by the usage limit. After the job cap and shared wait were added, 2 more runs hit the limit that day and 1 that evening; after the last limit hit, all 9 runs finished." src="assets/runs-light.svg">
</picture>

- 59 runs of 24 jobs; 18 jobs finished.
- On the first morning several sessions sent jobs at once: 40 runs in 31 minutes, 38 of them stopped by the usage limit. The cap and the shared wait were added after that morning.
- After the last limit hit, on the evening of 13 December, all 9 runs finished.
- Finished runs: median 8.7 minutes, median 160,246 tokens.

These are one person's three days, not a benchmark.

## Limits
- Codex only through your own ChatGPT subscription. There is no API billing path, and baton does not check which account or billing the Codex CLI uses. Codex runs with your current environment variables.
- The filter matches words and patterns, not meaning. It cannot recognise every data file, model, password or piece of personal data, and it scans only the task folder, not the repo copy a code job works in. You still decide what goes in.
- Quota is read from Codex's session logs. Bad entries are skipped, and a window baton cannot read shows as `unknown`. If the format changes, pacing stops until baton is updated; the cap and the shared wait still work.
- Tested on macOS with Python 3.12 and 3.14. Linux should work. Windows is not supported yet.

## Code jobs and exit codes
A code job sets `SANDBOX=workspace-write` and `CWD` to a copy of the repo. baton resolves the real path, and the copy folder's own name must contain `COPY_MARK` (`gpt_` by default). To also require that every copy sits under one folder, set `COPY_ROOT` in `config.env`. baton cannot prove a folder is a copy, so make the copy yourself.

`baton check`, `run`, `queue`, `add` and `accept` exit with 0 when it worked; 1 when a job failed, the task or the queue is already running, or acceptance was refused; 2 when a check failed or the input was refused; and 3 when the week's quota stopped new jobs.

## Citation
```bibtex
@software{liu2026solobaton,
  author = {Liu, Zhao},
  title  = {solo-baton: a conductor's baton for a one-person company},
  year   = {2026},
  url    = {https://github.com/arete-robotics/solo-baton}
}
```

## License
Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). Claude, ChatGPT, Codex and Gemini are trademarks of their owners; this project is not affiliated with any of them.
