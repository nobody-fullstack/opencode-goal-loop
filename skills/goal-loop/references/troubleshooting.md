# Troubleshooting

## `error: another loop appears to be running`

`.loop/run.lock` exists. If no runner process is alive, delete `.loop/run.lock` and retry. The lock is removed automatically on normal exit, including budget/stall/failure stops.

## `error: opencode executable not found`

Pass `--opencode "C:\path\to\opencode.exe"` or ensure `opencode` is on `PATH` (`opencode --version` works).

## Loop stops immediately with `limit`

`--max-iterations 0` means unlimited; a positive value caps the current invocation. `--max-hours 0` disables the wall-clock cap. Check `goal_loop.py status` for counters.

## Loop stops with `stalled`

The workspace fingerprint did not change for `--stall-limit` iterations. Either the agent is stuck (read `STATE.md`, `JOURNAL.md`, and the latest log), or it is only writing inside `.loop/` (which is excluded from the fingerprint). Instruct the agent in `GOAL.md` to write deliverables outside `.loop/`. Increase or disable with `--stall-limit 0` if investigation-only iterations are expected.

## Loop stops with `failed`

`--max-failures` consecutive iterations exited non-zero or timed out. Inspect the newest `.loop/logs/iteration-*.log`. Common causes: invalid model/agent name, provider outage, missing `--auto`, or a command that hangs past `--iteration-timeout`.

## `STATE.md` stays `ACTIVE` even though the work is done

The agent did not update `STATE.md`. Check the latest log and `JOURNAL.md`. The prompt requires the status update, but a model may forget; add a line to `GOAL.md` reminding it to set `Status: DONE` with evidence.

## Skill is not discovered

Confirm the file is at `~/.config/opencode/skills/goal-loop/SKILL.md` (or `.opencode/skills/goal-loop/SKILL.md` in the project) and has a `description` in frontmatter. In OpenCode, the skill ID is `goal-loop`. Run `opencode` with logs if needed.

## `goal-loop` agent is rejected

Confirm `~/.config/opencode/agents/goal-loop.md` exists and frontmatter YAML is valid. Try `opencode run --auto --agent goal-loop "Reply OK"` in a scratch directory.

## Windows timeout leaves a child process

The runner uses `taskkill /PID <pid> /T /F` on timeout. If a grandchild escapes (rare), terminate it manually. Keep `--iteration-timeout` generous enough for real test suites but below your patience limit.

## Custom prompt placeholders

The runner replaces `{workspace}`, `{iteration}`, `{goal_file}`, `{state_file}`, and `{journal_file}` once, left to right. Unknown placeholders are left as-is.
