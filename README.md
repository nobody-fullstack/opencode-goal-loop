# opencode-goal-loop

A durable, bounded autonomous goal loop for [OpenCode](https://opencode.ai) — a quality-of-life skill and runner for long-running, goal-driven work.

> Community project, not an official OpenCode plugin. OpenCode maintainers steer Ralph-style loops to community projects; this skill works alongside the built-in `/goal` command.

Give it a goal and a definition of done, and it keeps launching fresh `opencode run --auto` sessions until the goal is verified complete, blocked on a human, stopped with `.loop/STOP`, or a budget is reached.

OpenCode V2 already ships a built-in `/goal` command for same-session loops. `goal-loop` complements it for headless, cross-session work: every iteration is a fresh session, so context limits, crashes, and restarts do not erase progress.

## What is in the box

```text
skills/goal-loop/
├── SKILL.md                    # OpenCode skill (ID: goal-loop)
├── scripts/goal_loop.py        # runner: init, run, status, stop, clear-stop
├── references/
│   ├── protocol.md             # file formats, statuses, exit codes
│   ├── safety.md               # guardrails and threat model
│   └── troubleshooting.md
└── templates/
    ├── GOAL.md
    ├── STATE.md
    ├── JOURNAL.md
    └── iteration-prompt.md
agents/goal-loop.md             # primary agent with explicit deny rules
commands/goal-loop.md           # /goal-loop slash command prompt
install.py                      # installs skill + agent + command into ~/.config/opencode
tests/test_goal_loop.py         # end-to-end runner tests with a fake opencode
```

## Quick start

Requirements: OpenCode V2 (`opencode --version`), Python 3.10+, and a model/provider already configured in OpenCode.

```bash
# 1. Install the skill, agent, and command globally (optional but recommended)
python install.py

# 2. Initialize a loop in your project
python ~/.config/opencode/skills/goal-loop/scripts/goal_loop.py init --workspace . \
  --goal "Fix issue #123 and add a regression test" \
  --done "The regression test fails before the fix and passes after it" \
  --done "The relevant test suite passes" \
  --verify "pytest -q" \
  --context "Issue: https://github.com/owner/repo/issues/123" \
  --context "Commit locally when green; do not push."

# 3. Run it with explicit budgets
python ~/.config/opencode/skills/goal-loop/scripts/goal_loop.py run --workspace . \
  --agent goal-loop --max-iterations 20 --max-hours 4 --iteration-timeout 1200
```

On Windows, use the paths under `%USERPROFILE%\.config\opencode\...` (the installer prints them). The runner is a single standard-library Python file and works on Windows, macOS, and Linux.

Monitor or stop from another terminal:

```bash
python .../goal_loop.py status --workspace .
python .../goal_loop.py stop --workspace .
python .../goal_loop.py clear-stop --workspace .
```

## How it works

1. `init` creates `.loop/GOAL.md`, `STATE.md`, `JOURNAL.md`, and `iteration-prompt.md`.
2. `run` checks `.loop/STOP`, reads `STATE.md`, and enforces budgets.
3. Each iteration launches a fresh session:

   ```bash
   opencode run --auto --agent goal-loop --format default "<iteration prompt>"
   ```

4. The prompt tells the agent to read `GOAL.md`/`STATE.md`/`JOURNAL.md`, pick one highest-value next step, do it, verify with real commands, then update `STATE.md` (`Status: ACTIVE | DONE | BLOCKED | PAUSED`) and append to `JOURNAL.md`.
5. The runner logs output to `.loop/logs/`, updates `run.json`, and stops on `DONE`/`BLOCKED`/`PAUSED`, stop file, iteration/time limits, consecutive failures, or repeated stalls (no workspace changes).
6. Because each iteration starts fresh and reads from disk, the loop is resumable and does not depend on one long context.

## Guardrails

- **Budgets enforced by the runner**: `--max-iterations`, `--max-hours`, `--iteration-timeout`, `--max-failures`, `--stall-limit`.
- **Kill switch**: `goal_loop.py stop` writes `.loop/STOP`; checked before and after each iteration.
- **Guardrailed agent**: `agents/goal-loop.md` denies reads/edits of `.env`, `.secrets`, keys, SSH/AWS config, and denies shell patterns for `rm -rf`, `git push`, `git reset --hard`, `git clean -f`, `git rebase`, `sudo`, `shutdown`, `format`, and similar commands. `--auto` auto-approves only what is not explicitly denied.
- **No silent remote side effects**: the agent is instructed not to push, open PRs, or comment on issues unless `GOAL.md` explicitly allows it. For GitHub work, let the loop produce a tested local commit, review it, then push deliberately.
- **Stall protection**: if the workspace fingerprint does not change for N iterations, the runner stops instead of burning tokens.

See `skills/goal-loop/references/safety.md` for what the runner does **not** protect against.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Goal done, stop file found, or agent paused |
| `2` | Iteration or time budget reached |
| `3` | Agent reported `BLOCKED` |
| `4` | Consecutive failures/timeouts or stall limit |
| other | Configuration error |

## Tests

```bash
python -m unittest discover -s tests -v
```

The tests use a fake `opencode` executable and cover: init, done/blocked, max iterations, stop file before/after an iteration, stall detection, failure limit, timeout kill, dry run, status/stop/clear-stop, lock, resume counters, and fingerprint behavior.

## Relation to OpenCode `/goal`

OpenCode V2's built-in `/goal` keeps one session working across turns with an LLM reviewer, and stops on server restart or after its built-in round limit. `goal-loop` is an external, cross-session loop:

- fresh session per iteration (no dependence on one long context),
- durable state in files, resumable after restarts,
- explicit wall-clock/iteration/failure/stall budgets,
- works headless via `opencode run --auto`,
- guardrailed agent and stop sentinel.

Use `/goal` for interactive single-session work; use `goal-loop` for unattended, restart-safe runs.

## License

MIT
