# Goal Loop Protocol

## Files

### `.loop/GOAL.md`

User-authored objective. Required sections:

- **Objective** — one concrete outcome.
- **Definition of done** — checkbox list of verifiable criteria.
- **Verification** — commands that prove the criteria, with expected results.
- **Constraints** — what must not change, what must not be touched, whether commits/pushes are allowed.
- **Context** — issue links, repository notes, relevant background.

The runner does not parse `GOAL.md`; it is read by each fresh agent session.

### `.loop/STATE.md`

The agent updates this file every iteration. The runner reads the **last** line matching:

```text
Status: ACTIVE | DONE | BLOCKED | PAUSED
```

Status semantics:

| Status | Meaning | Runner action | Exit code |
| --- | --- | --- | --- |
| `ACTIVE` | Work remains; continue next iteration | Continue | — |
| `DONE` | Every acceptance criterion is verified with evidence | Stop | 0 |
| `BLOCKED` | A human is required (credentials, decision, hardware) | Stop | 3 |
| `PAUSED` | Agent intentionally paused the loop | Stop | 0 |

Keep the status line at the top level (no backticks around it). If no valid status line exists, the runner treats the state as `ACTIVE`.

Recommended structure:

```markdown
# Loop State

Status: ACTIVE
Iteration: 3
Focus: fix failing regression test
Last verified: `pytest -q` → 1 failed, 2 passed
Next step: adjust parser in src/parser.py and rerun pytest

## Evidence

- `pytest tests/test_parser.py -q` → `FAILED test_rejects_empty_input`

## Blockers

- None.

## Notes

- Assumption: empty input should raise ValueError.
```

### `.loop/JOURNAL.md`

Append-only history written by the agent. One entry per iteration:

```markdown
### Iteration 3 - 2026-12-23

- Did: added failing regression test for empty input
- Verified: `pytest tests/test_parser.py -q` → 1 failed, 2 passed
- Failed / open questions: fix not implemented yet
- Next step: reject empty input in parser and rerun suite
```

### `.loop/STOP`

Optional sentinel. If present, the runner stops before the next iteration with status `stopped` and exit code 0. Create it with `goal_loop.py stop` or manually. Remove with `goal_loop.py clear-stop`.

### `.loop/run.json`

Runner-owned. Example:

```json
{
  "status": "running",
  "reason": null,
  "run_started_at": "2026-12-23T10:00:00+00:00",
  "finished_at": null,
  "total_iterations": 4,
  "run_iterations": 2,
  "consecutive_failures": 0,
  "history": [
    {
      "iteration": 4,
      "started_at": "2026-12-23T10:03:00+00:00",
      "duration_sec": 42.7,
      "exit_code": 0,
      "timed_out": false,
      "status_after": "ACTIVE",
      "workspace_changed": true,
      "log": ".loop/logs/iteration-0004-20261223-100300.log"
    }
  ]
}
```

`total_iterations` is cumulative across resumes. `run_iterations` counts only the current invocation and is compared with `--max-iterations`.

### `.loop/run.lock`

Prevents two runner processes from driving the same workspace. Created exclusively at start and removed in `finally`. If the process is killed hard (e.g. power loss), delete the stale lock manually.

## Runner loop

For each iteration:

1. Check stop file, `STATE.md`, iteration cap, and time cap.
2. Snapshot the workspace fingerprint (content hash of files, excluding `.loop/`, VCS directories, dependencies, caches, and build output).
3. Run `opencode run --auto [--model M] [--agent A] --format default "<prompt>"` with `--iteration-timeout`.
4. On timeout, kill the process tree (POSIX process group or Windows `taskkill /T /F`).
5. Save output to `.loop/logs/iteration-NNNN-*.log`.
6. Re-read `STATE.md` and the workspace fingerprint; append a history entry; update `run.json`.
7. Stop if `DONE`/`BLOCKED`/`PAUSED`, stop file, consecutive failure limit, or stall limit. Otherwise sleep and repeat.

## Exit codes

| Code | Status | Meaning |
| --- | --- | --- |
| 0 | `done` / `stopped` / `paused` | Goal done, stop file found, or agent paused |
| 2 | `limit` | `--max-iterations` or `--max-hours` reached |
| 3 | `blocked` | Agent reported `BLOCKED` |
| 4 | `failed` / `stalled` | Consecutive failed/timed-out iterations, or no workspace change for `--stall-limit` iterations |
| 1 / other | — | Configuration error (missing `.loop/GOAL.md`, lock held, missing `opencode`, etc.) |

## Fresh-session contract

The runner does not keep conversation history between iterations. The prompt template tells the agent to read the three state files. Keep `STATE.md` and `JOURNAL.md` short and factual so a fresh model can resume quickly; put long logs in the workspace or `.loop/logs/`.
