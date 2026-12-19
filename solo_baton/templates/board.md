# Task board

Without an installation, replace `baton` with `python3 scripts/baton.py` from the repository root.

One board, one claimant per task, one acceptor. The conductor session writes tasks under "To do".
Before starting a task, a session claims it (`baton board claim <this file> <id> <who>`). A claimed
task is not started by anyone else. When it is done, move it under "Done" with one line of result and
where the files are. Idle sessions watch this file (`baton board watch <this file>`) and read it
when it changes.

## Rules
1. Outside actions (sending, publishing, paying, signing in) wait for the person who owns the company.
2. Jobs for Codex go through `baton run` or the shared queue, never `codex exec` directly (`baton status` shows both).
3. Each delegated job has one acceptor, named as OWNER in its task.env. No verdict.md, no use.

## To do

### T1. <<title>>
1. <<what done looks like>>

## Done
