---
name: solo-baton
description: Claude conducts a one-person company's work. It plans, writes the prompt, hands whole self-contained jobs to the Codex CLI, signed in with a ChatGPT subscription, and accepts the result only after checking it. Gemini gives a manual final review of important work. Jobs are paced to the subscription's 5-hour and weekly limits, wait together after a limit hit, pass an outbound filter before they leave the machine, and leave a ledger row and a verdict. Several sessions or accounts share one task board. Use when a job takes more than about 10 minutes and needs no private material, when the user says "delegate", "hand this to Codex", "second opinion", "cross-review", or "ask GPT", at a gate (choosing the main idea, freezing a plan, before spending money on compute), or when several sessions need to share work without doing it twice.
argument-hint: "[ask|review|adversarial|delegate|consensus] [task]"
allowed-tools: Bash(*), Read, Write, Edit, Grep, Glob
---

# solo-baton

The expensive model does three things: plan, write the prompt, accept the result. Whole jobs go out.

`B` below means `baton` if you installed with pip, otherwise `python3 ~/.claude/skills/solo-baton/scripts/baton.py`.
Run `B init` once; it writes `~/.solo-baton/config.env` and an empty `~/.solo-baton/blocklist.txt`.

## 1. Who does what

| Who | Does | Why |
|---|---|---|
| Claude (this session, the conductor) | Plans, writes prompts, accepts results, runs experiments, works in the browser, handles anything private, drafts outside messages | Only it sees the private material and the tools |
| Codex, `LEVEL=simple` | Extraction, formatting, tidy-ups of public text | Cheap, on the ChatGPT subscription |
| Codex, `LEVEL=complex` | Literature and prior-art searches, comparison tables, hard problems, gate reviews, finding counter-examples, implementing a module from a paper in a copy of the repo, code review, first drafts of public documents | Long reasoning, code and web search, on its own weekly quota |
| Gemini, by hand | Final review of important outward work, very long PDFs, the third vote at a gate | A different model family; no command line is assumed |
| The person | Decides, approves anything outward, signs in, pays | Their company |

A job that needs no browser, no server, no private material and no decision right now is a candidate to send out.

## 2. When not to send

1. You can finish it in ten minutes.
2. It needs a browser, a sign-in, or customer or supplier material.
3. You cannot say what done looks like. Think first.
4. It came back wrong twice. Do it yourself.

## 3. Five steps

1. **Plan.** Write the goal and what done looks like. Split it into jobs that each do one thing. Only independent jobs run in parallel.
2. **Write the prompt.** `B new <folder> --level simple|complex --line <area> --owner <you>`, then set `EFFORT` in `task.env` from the mode table in section 4 (`B` does not do this for you) and fill every `<<...>>` in `prompt.md`. Ask: could someone who has never seen this project do it right from this prompt alone? Give full background, numbered steps with outputs, the output format with an example line, what not to do, checkable done conditions, and "write not found rather than invent".
3. **Send.** `B check <folder>`, then either `B run <folder>` as a background command when it blocks your next step (it waits for a slot and for quota, you are woken when it ends, and it exits with 3 if the week's quota is used up), or `B add <folder>` to put it on the shared queue that one session runs with `B queue`.
4. **Accept.** Open `answer.md`. Check each done condition. Spot-check at least three claims against the original source: open the paper page and compare title, venue, year and number; compare numbers with your logs or the original table; run code on small inputs before anything bigger. Mark what you could not verify as "not verified" and keep it out of the work.
5. **Record.** Write `verdict.md` from `solo_baton/templates/verdict.md`: what was checked, what is used, what is not and why. Then `B accept <folder>`. No verdict, no use.

To follow up, write a new task folder with the question and the context you have already checked, and send it like any other job. Never run `codex exec` yourself, so the cap, the wait and the filter still apply. At most two rounds on one question: ask, then ask again with what your checks found.

## 4. Modes

| Mode | When | Effort |
|---|---|---|
| ask | Stuck on a hard problem: why it fails, which way to go | xhigh |
| review | A gate: choosing the main idea, freezing a plan or a results table | high; xhigh for the main idea |
| adversarial | Before spending money or making a claim: look only for reasons it will fail | xhigh |
| delegate | A whole job: a search, a table, a module from a paper, a code review, a first draft | high |
| consensus | A big decision: Codex and Gemini answer the same question separately, and you compare them side by side | xhigh; Gemini's strongest model by hand |

For a code job set `SANDBOX=workspace-write` and `CWD=` a copy of the repo whose folder name contains `gpt_` (`COPY_MARK` in config.env; `COPY_ROOT` can also require every copy to sit under one folder). `B check` resolves the real path and refuses write mode unless the copy folder's own name has the mark, so the job writes in the copy. `B` cannot prove a folder is a copy: you make the copy, read the diff and merge it yourself.

## 5. Pacing

1. The 5-hour window is what usually stops you, not the week. `B status` reads both from Codex's own session logs and says whether you are on pace; a window it cannot read shows as `unknown`. At 85% of the 5-hour window every job waits; at 98% of the week `B` stops and exits with 3.
2. Jobs at once across every session that uses the same `BATON_HOME`: `MAX_PARALLEL` (default 2). Nobody runs `codex exec` directly; everything goes through `B run` or `B queue`, so the cap holds.
3. After a limit hit, `B` reads the "try again at" time, or waits 30 minutes if it cannot read one, and writes a shared wait. No session starts a job before then; after it, `B run` launches the job again, up to four launches.
4. When weekly use runs more than `PACE_GAP` points ahead of the share of the week gone, only jobs with `URGENT=1` start; urgent jobs still wait and stop at the limits in point 1. Use it for jobs that block a deadline or a purchase of compute.
5. Default effort is high for complex jobs and low for simple ones. Use xhigh at gates; max only when `B status` says you are well behind. The mode table is yours to apply: `B` runs whatever `EFFORT` says. Use limits are a reason to wait, never to buy more.

## 6. What never leaves the machine

1. Customer and supplier material: videos, names, prices, contracts, emails. Outward email drafts too, since they carry names.
2. Raw datasets and model files, and anything under a confidentiality agreement.
3. Passwords, keys, tokens, personal data.

`B check` refuses a folder if a file or a file name holds a word from your blocklist or something that looks like a key, or if it holds a data or model file type on the list, a file over `MAX_FILE_MB`, a binary or non-UTF-8 file or a link, and refuses a prompt with unfilled placeholders. Add every new customer or supplier name to the blocklist the day you learn it. The filter is a backstop: it cannot recognise every data file, model or piece of personal data, it scans the task folder only, not the repo copy a code job works in, and you still decide what goes into the folder. Every job is started with settings that switch off Codex's bundled browser and computer-use tools (whether they take effect depends on the Codex CLI version), and the prompt template says not to open sign-in pages. `B` does not check which account or billing the Codex CLI uses.

## 7. Several sessions, one board

When more than one session or account works for the company, coordinate through one file, not through the person. The board is an agreement between sessions: `B run` does not read it, and `B board watch` only reports that the file changed.

1. `B board init <file>` writes a board with To do and Done sections. The conductor session writes tasks; the others never invent their own.
2. Before starting a task: `B board claim <file> <id> <who>`. The claim is made under a lock, so two sessions cannot claim the same task. A claimed task is not started by anyone else.
3. When idle, watch the board instead of polling the person: run `B board watch <file>` as a background command (or `--follow` under a monitor) and read the board when it changes.
4. When done, move the task under Done with one line of result and where the files are.
5. One acceptor per delegated job: the `OWNER` in its task.env writes the verdict.

## 8. Gemini, by hand

No Gemini command line is assumed. In the task folder, next to `prompt.md`, write `gemini_prompt.md` with only what may leave the machine, and run `B check <folder>` on it. Paste it into the Gemini web app (the strongest model, thinking at its highest), and save the answer next to it as `gemini_review.md`. For a consensus vote, Gemini answers the same question without seeing Codex's answer. Keep each prompt under about 10,000 words, and use it for important things only.
