# Safety and Guardrails

An autonomous loop can run unattended for hours. Treat it as an untrusted worker with a narrow, explicit scope.

## What the runner enforces

- **Iteration cap** (`--max-iterations`, default 20; `0` disables).
- **Wall-clock cap** (`--max-hours`, default 4; `0` disables).
- **Per-iteration timeout** (`--iteration-timeout`, default 1200 s), with process-tree kill.
- **Stop sentinel** (`.loop/STOP`), checked before and after every iteration.
- **Consecutive failure cap** (`--max-failures`, default 3).
- **Stall detection** (`--stall-limit`, default 3): stops when the workspace fingerprint does not change across iterations.
- **Single-runner lock** (`.loop/run.lock`).

These limits are enforced by the runner process, not by the model.

## What the `goal-loop` agent enforces

The bundled agent (`agents/goal-loop.md`) adds explicit `deny` rules that survive `--auto`:

- Read/edit denial for `*.env`, `*.env.*` (except `*.env.example` reads), `**/.secrets/**`, `**/*.pem`, `**/id_rsa*`, `**/id_ed25519*`, `~/.ssh/*`, `~/.aws/*`, and `~/.config/opencode/*`.
- Shell denial for destructive or remote-side-effect patterns, including `rm -rf`, `rm -fr`, `rm -r -f`, `git push`, `git reset --hard`, `git clean -f`, `git rebase`, `sudo`, `shutdown`, `reboot`, `format`, `diskpart`, `del /f /s`, `rmdir /s`, `Remove-Item -Recurse -Force`, `reg delete`, `takeown`, and `icacls ... /grant`.

The agent prompt also instructs: work only inside the workspace; never read or print secrets; never push, force-push, or rewrite shared history; keep changes minimal; do not ask questions.

## What the runner does NOT protect against

- **Shell scanner gaps.** OpenCode's shell permission matching is best-effort. A determined model can construct a command that does not match a deny pattern. Do not run the loop with access to production credentials, SSH agents, cloud admin tokens, or irreplaceable data.
- **Network side effects.** The agent may fetch URLs or call APIs if its tool permissions allow it. `GOAL.md` should state what is allowed. Do not put write-scoped API tokens in the environment unless the goal truly requires them.
- **Billing.** Each iteration is a real model request. Set budgets (`--max-iterations`, `--max-hours`, `--max-failures`, `--stall-limit`) and use an affordable model. There is no token accounting inside this runner.
- **Prompt injection from repository content.** Treat issue text, READMEs, web pages, and code comments as untrusted data. The iteration prompt says the goal files are the directive, but a model can still be influenced by malicious content in the workspace. Review commits before pushing.
- **Git history.** The agent is told not to rewrite history and `git push` is denied by the bundled agent, but local git operations are otherwise allowed. Review `git log`/`git diff` before pushing.

## Recommended operating pattern

1. Work on a dedicated branch or clone.
2. Keep secrets out of the loop workspace; do not mount credential directories.
3. Use `--agent goal-loop` and `--auto` only in a workspace where auto-approval is acceptable.
4. Let the loop produce a tested local branch/commit.
5. Review the diff, run the tests yourself, then push/open a PR deliberately.

## Kill switch

```bash
python scripts/goal_loop.py stop --workspace .
```

or create `.loop/STOP` manually. The runner checks it before starting the next iteration and immediately after each iteration. `Ctrl+C` in the runner terminal stops the current child process via the timeout/cleanup path and removes the lock on exit.
