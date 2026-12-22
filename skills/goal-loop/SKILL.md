---
name: Goal Loop
description: Use when the user wants OpenCode to work autonomously and continuously toward a goal until done or stopped (Ralph-style / goal loop), especially across fresh headless sessions. Covers initializing `.loop/GOAL.md`, running the bounded `opencode run --auto` runner, updating `STATE.md`/`JOURNAL.md`, resuming, monitoring, and stopping safely.
---

# Goal Loop

A durable, bounded autonomous loop for OpenCode. Each iteration starts a **fresh** `opencode run --auto` session, reads the goal and state from disk, advances the work, verifies it with real commands, and writes the result back. Because memory lives in files, the loop survives context limits, crashes, restarts, and model swaps.

OpenCode V2 also has a built-in `/goal` command for same-session loops. Use `/goal` for interactive single-session work. Use this skill when the loop must be headless, cross-session, restart-safe, or externally budgeted.

## When to use

- The user gives a concrete goal and wants it pursued continuously without step-by-step prompts.
- The work should survive context exhaustion or restarts (Ralph-style external loop).
- The user asks to check, resume, or stop a `.loop/` run.
- A long-running task needs explicit iteration, time, stall, and failure budgets.

## When not to use

- A normal single-session task: just do it directly.
- Interactive work where the user wants to answer questions between steps: use `/goal` or a normal session.
- Destructive or production operations without explicit, narrow, user-approved scope. Do not use this loop to bypass permissions or safety rules.

## How it works

```text
.loop/
├── GOAL.md              # objective, acceptance criteria, verification commands, constraints
├── STATE.md             # Status: ACTIVE | DONE | BLOCKED | PAUSED; focus, evidence, next step
├── JOURNAL.md           # append-only iteration log
├── STOP                 # optional sentinel: runner stops before the next iteration
├── iteration-prompt.md  # per-workspace prompt template (copied by init, editable)
├── run.json             # runner-owned status, counters, history
├── run.lock             # runner lock (removed on exit)
└── logs/
    └── iteration-0001-*.log
```

The runner (`scripts/goal_loop.py`) does:

1. Checks `.loop/STOP`, `STATE.md`, iteration/time budgets, and workspace fingerprint.
2. Runs `opencode run --auto [--model ...] [--agent goal-loop] --format default "<iteration prompt>"` in the workspace with a timeout.
3. Logs the full output to `.loop/logs/`, updates `run.json`, and re-reads `STATE.md`.
4. Stops on `DONE`, `BLOCKED`, `PAUSED`, stop file, budget, repeated failures, or repeated stalls (no workspace changes).

The runner is standard-library Python 3.10+ and works on Windows, macOS, and Linux.

## Setup

Run from the workspace root (or pass `--workspace PATH`). `scripts/` below is relative to this skill's directory.

```bash
python scripts/goal_loop.py init --workspace . \
  --goal "Fix the bug described in issue #123 and add a regression test" \
  --done "The regression test fails before the fix and passes after it" \
  --done "The project's relevant test suite passes" \
  --verify "pytest -q" \
  --context "Issue: https://github.com/owner/repo/issues/123" \
  --context "Commit locally when green; do not push."
```

Then edit `.loop/GOAL.md` so the definition of done is concrete and verifiable. Vague goals produce vague loops.

Install globally (optional, recommended) so OpenCode can load the skill and the `goal-loop` agent in every project:

```bash
python install.py
```

This copies the skill to `~/.config/opencode/skills/goal-loop/`, the `/goal-loop` command to `~/.config/opencode/commands/goal-loop.md`, and the `goal-loop` agent to `~/.config/opencode/agents/goal-loop.md`. The agent adds explicit deny rules for secrets, force-pushes, and destructive shell commands.

## Run

```bash
python scripts/goal_loop.py run --workspace . --agent goal-loop \
  --max-iterations 20 --max-hours 4 --iteration-timeout 1200
```

Useful flags:

- `--max-iterations N` — per-run cap; `0` means unlimited (default 20).
- `--max-hours H` — wall-clock cap; `0` means unlimited (default 4).
- `--iteration-timeout SECONDS` — kill a hung iteration (default 1200).
- `--stall-limit N` — stop after N iterations with no workspace change; `0` disables (default 3).
- `--max-failures N` — stop after N consecutive failed/timed-out iterations (default 3).
- `--model provider/model#variant` — pin a model.
- `--agent goal-loop` — use the guardrailed agent from this skill.
- `--dry-run` — print the first command and prompt without running.
- `--prompt-file PATH` — use a custom iteration prompt.

Exit codes: `0` done/stopped/paused, `2` iteration or time budget reached, `3` blocked, `4` stalled or repeated failures, `1`/other configuration error.

Monitor and control from another terminal:

```bash
python scripts/goal_loop.py status --workspace .
python scripts/goal_loop.py stop --workspace .        # creates .loop/STOP
python scripts/goal_loop.py clear-stop --workspace .  # resume after a stop
```

The agent can also stop the loop by writing `Status: BLOCKED` (needs a human) or `Status: DONE` (goal verified) in `.loop/STATE.md`.

## Iteration protocol

Each fresh session must follow this order:

1. Read `.loop/GOAL.md`, `.loop/STATE.md`, and `.loop/JOURNAL.md` in full.
2. Pick the **single highest-value next step** that is not already done. Do not repeat finished work.
3. Inspect, reproduce, implement, and verify with real commands. Show command output; claims without evidence do not count.
4. Update `.loop/STATE.md` before finishing:
   - `Status: DONE` only when every acceptance criterion is verified with evidence in the file.
   - `Status: BLOCKED` only when a human is required (credentials, decision, hardware). State exactly what is needed.
   - `Status: ACTIVE` otherwise, with a concrete `Next step:`.
5. Append a short entry to `.loop/JOURNAL.md` (what was done, what was verified, what failed, next step).
6. Commit coherent changes on the current branch only if `GOAL.md` or project instructions say to; never push unless explicitly allowed.

Rules: never ask the user questions (record assumptions instead); never read or print secrets, tokens, `.env` files, or private keys; never force-push, rewrite shared history, or delete files outside the workspace; keep changes minimal and focused.

## Safety guardrails

- **Explicit budgets**: iterations, wall-clock hours, per-iteration timeout, consecutive failures, and stall detection are enforced by the runner, not by the model.
- **Kill switch**: `goal_loop.py stop` or creating `.loop/STOP` stops the loop before the next iteration. `Ctrl+C` also stops the runner.
- **Guardrailed agent**: the bundled `goal-loop` agent denies reads/edits of `.env`, `.secrets`, keys, and SSH/AWS config, and denies shell patterns for `rm -rf`, `git push`, `git reset --hard`, `git clean -f`, `sudo`, `shutdown`, `format`, and similar destructive commands. `--auto` auto-approves only what is not explicitly denied.
- **No silent restarts**: a fresh session reads state from disk, so nothing depends on a single long context. A server restart does not lose the goal.
- **Stall protection**: if the workspace does not change for N iterations, the runner stops instead of burning tokens. Agents should write deliverables outside `.loop/`; `.loop/` itself is excluded from the fingerprint.
- **No remote side effects by default**: the agent must not push, open PRs, or comment on issues unless `GOAL.md` explicitly allows it. For GitHub work, let the loop produce a tested local branch/commit, then review and push deliberately.

## References

- `references/protocol.md` — exact file formats, statuses, exit codes, and runner behavior.
- `references/safety.md` — threat model, guardrail details, and what the runner does not protect against.
- `references/troubleshooting.md` — common failure modes and fixes.
- `templates/` — starter `GOAL.md`, `STATE.md`, `JOURNAL.md`, and iteration prompt.
