#!/usr/bin/env python3
"""goal_loop.py - durable, bounded autonomous loop runner for OpenCode.

The runner keeps a fresh OpenCode session per iteration. All memory lives in
`.loop/GOAL.md`, `.loop/STATE.md`, and `.loop/JOURNAL.md`, so a loop survives
context limits, crashes, restarts, and new sessions.

Standard library only. Tested on Python 3.10+ (Windows, macOS, Linux).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

VERSION = "1.0.0"
SKILL_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = SKILL_ROOT / "templates"

DEFAULT_MAX_ITERATIONS = 20
DEFAULT_MAX_HOURS = 4.0
DEFAULT_ITERATION_TIMEOUT = 1200.0
DEFAULT_SLEEP = 3.0
DEFAULT_STALL_LIMIT = 3
DEFAULT_MAX_FAILURES = 3

EXCLUDED_DIRS = {
    ".loop",
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "coverage",
    ".cache",
    ".idea",
    ".vscode",
}
EXCLUDED_FILES = {".DS_Store", "Thumbs.db"}

STATUS_RE = re.compile(
    r"^\s*Status:\s*(ACTIVE|DONE|BLOCKED|PAUSED)\s*$",
    re.IGNORECASE | re.MULTILINE,
)

DEFAULT_PROMPT = """You are running one iteration of an autonomous goal loop (iteration {iteration}).

Workspace: {workspace}

FIRST: load the `goal-loop` skill if it is available (skill tool, id `goal-loop`). Then read these files in full:
- {goal_file} - the objective, acceptance criteria, constraints, and verification commands.
- {state_file} - the current status and next step.
- {journal_file} - what previous iterations already tried (if it exists).

Your job in this iteration:
1. Pick the single highest-value next step toward the goal that is not already done. Do not repeat completed work.
2. Do the work in the workspace: inspect, reproduce, implement, and verify with real commands. Use tests or concrete evidence; never claim success without showing command output.
3. Keep changes minimal and focused. Do not refactor unrelated code. Do not touch secrets or credentials. Do not push to remotes, force-push, rewrite history, or delete files outside the workspace unless GOAL.md explicitly requires it and the action is safe.
4. Update {state_file} before you finish:
   - `Status: DONE` only when every acceptance criterion in GOAL.md is verified by evidence you include in the file.
   - `Status: BLOCKED` only if you truly cannot proceed without a human (missing credentials, decision, hardware). Explain exactly what is needed.
   - `Status: ACTIVE` otherwise, with a concrete `Next step:` for the next iteration.
   Include an `Evidence:` section with the exact commands run and their key results.
5. Append a short entry to {journal_file}: iteration, what you did, what you verified, what failed, next step.
6. If the goal is a code change, leave the workspace in a clean, tested state and commit coherent changes on the current branch only if GOAL.md or project instructions say to commit (do not push).

Rules:
- Work only inside the workspace. Never read or print secrets, tokens, .env files, or private keys.
- Do not ask the user questions; make reasonable assumptions and record them in STATE.md.
- If the goal is already DONE, do not make changes; just confirm and exit.
- Finish with a concise summary of what changed and the evidence.
"""


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def loop_dir(workspace: Path) -> Path:
    return workspace / ".loop"


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def parse_state_status(state_path: Path) -> str:
    matches = STATUS_RE.findall(read_text(state_path))
    return matches[-1].upper() if matches else "ACTIVE"


def template_text(name: str) -> str:
    path = TEMPLATES / name
    if not path.exists():
        raise SystemExit(f"error: missing template {path}")
    return read_text(path)


def load_prompt_template(workspace: Path, override: str | None) -> str:
    if override:
        path = Path(override)
        if not path.is_absolute():
            path = workspace / path
        if not path.exists():
            raise SystemExit(f"error: prompt file not found: {path}")
        return read_text(path)
    workspace_prompt = loop_dir(workspace) / "iteration-prompt.md"
    if workspace_prompt.exists():
        return read_text(workspace_prompt)
    bundled = TEMPLATES / "iteration-prompt.md"
    if bundled.exists():
        return read_text(bundled)
    return DEFAULT_PROMPT


def render_prompt(template: str, workspace: Path, iteration: int) -> str:
    ld = loop_dir(workspace)
    values = {
        "{workspace}": str(workspace),
        "{iteration}": str(iteration),
        "{goal_file}": str(ld / "GOAL.md"),
        "{state_file}": str(ld / "STATE.md"),
        "{journal_file}": str(ld / "JOURNAL.md"),
    }
    rendered = template
    for key, value in values.items():
        rendered = rendered.replace(key, value)
    return rendered


def workspace_fingerprint(workspace: Path) -> str:
    """Hash workspace files, excluding loop state, VCS, dependencies, and caches."""
    digest = hashlib.sha256()
    for root, dirs, files in os.walk(workspace):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith(".git"))
        for name in sorted(files):
            if name in EXCLUDED_FILES:
                continue
            path = Path(root) / name
            if path.is_symlink():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            rel = path.relative_to(workspace).as_posix()
            digest.update(rel.encode("utf-8", "replace"))
            digest.update(b"\0")
            digest.update(str(stat.st_size).encode("ascii"))
            digest.update(b"\0")
            try:
                if stat.st_size <= 2_000_000:
                    digest.update(path.read_bytes())
                else:
                    with path.open("rb") as handle:
                        digest.update(handle.read(65536))
                        handle.seek(max(0, stat.st_size - 65536))
                        digest.update(handle.read(65536))
            except OSError:
                pass
            digest.update(b"\0")
    return digest.hexdigest()


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_run_state(ld: Path) -> dict:
    path = ld / "run.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(read_text(path))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def save_run_state(ld: Path, state: dict) -> None:
    state["updated_at"] = now_iso()
    atomic_write_json(ld / "run.json", state)


def acquire_lock(ld: Path) -> Path:
    lock = ld / "run.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise SystemExit(
            f"error: another loop appears to be running ({lock}). "
            "Remove the lock file if this is stale."
        )
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"pid": os.getpid(), "started_at": now_iso()}))
    return lock


def kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_opencode(
    cmd: list[str],
    cwd: Path,
    timeout: float,
    log_path: Path,
) -> tuple[int, bool, float, str]:
    start = time.monotonic()
    timed_out = False
    popen_kwargs: dict = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8", errors="replace", newline="\n") as log:
        command_line = subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)
        log.write(f"# command: {command_line}\n# started: {now_iso()}\n\n")
        log.flush()
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **popen_kwargs,
        )
        try:
            output, _ = proc.communicate(timeout=timeout)
            return_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_process_tree(proc)
            try:
                output, _ = proc.communicate(timeout=10)
            except Exception:
                output = ""
            return_code = -9
        if output:
            log.write(output)
        duration = time.monotonic() - start
        log.write(
            f"\n# exit_code: {return_code} timed_out: {timed_out} "
            f"duration_sec: {duration:.1f}\n"
        )
    return return_code, timed_out, duration, output or ""


def build_command(args: argparse.Namespace, prompt: str) -> list[str]:
    cmd = [args.opencode, "run", "--auto"]
    if args.model:
        cmd.extend(["--model", args.model])
    if args.agent:
        cmd.extend(["--agent", args.agent])
    cmd.extend(["--format", "default", prompt])
    return cmd


def ensure_state_file(ld: Path) -> None:
    state_path = ld / "STATE.md"
    if not state_path.exists():
        write_text(state_path, template_text("STATE.md"))
    journal_path = ld / "JOURNAL.md"
    if not journal_path.exists():
        write_text(journal_path, template_text("JOURNAL.md"))


def render_goal(args: argparse.Namespace) -> str:
    objective = (args.goal or "").strip()
    if not objective:
        return template_text("GOAL.md")

    done_items = [item.strip() for item in (args.done or []) if item.strip()]
    verify_items = [item.strip() for item in (args.verify or []) if item.strip()]
    constraints = [item.strip() for item in (args.constraint or []) if item.strip()]
    context = [item.strip() for item in (args.context or []) if item.strip()]

    lines = ["# Goal", "", objective, "", "## Definition of done", ""]
    if done_items:
        lines.extend(f"- [ ] {item}" for item in done_items)
    else:
        lines.append("- [ ] Define concrete, verifiable acceptance criteria.")
    lines.extend(["", "## Verification", ""])
    lines.append("Run these commands and record the exact output in `.loop/STATE.md`:")
    lines.append("")
    lines.append("```bash")
    if verify_items:
        lines.extend(verify_items)
    else:
        lines.append("# e.g. pytest -q")
    lines.append("```")
    lines.extend(["", "## Constraints", ""])
    base_constraints = [
        "Work only inside this workspace.",
        "Keep changes minimal and focused; do not refactor unrelated code.",
        "Never read or print secrets, tokens, `.env` files, or private keys.",
        "Never force-push, rewrite shared history, or delete files outside the workspace.",
        "Do not push to a remote unless this file explicitly allows it.",
    ]
    for item in base_constraints + constraints:
        lines.append(f"- {item}")
    lines.extend(["", "## Context", ""])
    if context:
        lines.extend(f"- {item}" for item in context)
    else:
        lines.append("- Issue: ")
        lines.append("- Repository: ")
        lines.append("- Notes: ")
    lines.append("")
    return "\n".join(lines)


def cmd_init(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    ld = loop_dir(workspace)
    ld.mkdir(parents=True, exist_ok=True)

    goal_path = ld / "GOAL.md"
    if args.force or not goal_path.exists():
        write_text(goal_path, render_goal(args))
    state_path = ld / "STATE.md"
    if args.force or not state_path.exists():
        write_text(state_path, template_text("STATE.md"))
    journal_path = ld / "JOURNAL.md"
    if args.force or not journal_path.exists():
        write_text(journal_path, template_text("JOURNAL.md"))
    prompt_path = ld / "iteration-prompt.md"
    if args.force or not prompt_path.exists():
        write_text(prompt_path, template_text("iteration-prompt.md"))

    print(f"Initialized goal loop in {ld}")
    print(f"  {goal_path}")
    print(f"  {state_path}")
    print(f"  {journal_path}")
    print(f"  {prompt_path}")
    print("")
    print("Next: edit .loop/GOAL.md, then run:")
    print(f'  python "{Path(__file__).resolve()}" run --workspace "{workspace}" --agent goal-loop')
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    if not workspace.is_dir():
        raise SystemExit(f"error: workspace is not a directory: {workspace}")
    ld = loop_dir(workspace)
    if not (ld / "GOAL.md").exists():
        raise SystemExit(
            f"error: {ld / 'GOAL.md'} not found. Run `goal_loop.py init --workspace {workspace}` first."
        )
    ensure_state_file(ld)
    if not args.agent:
        print(
            "[goal-loop] warning: no --agent given; safety guardrails from the "
            "bundled `goal-loop` agent are not applied. Use `--agent goal-loop`."
        )
    lock = acquire_lock(ld)
    try:
        run_state = load_run_state(ld)
        history = run_state.get("history")
        if not isinstance(history, list):
            history = []
        run_state["history"] = history
        run_state["status"] = "running"
        run_state["reason"] = None
        run_state["run_started_at"] = now_iso()
        run_state["run_iterations"] = 0
        run_state["consecutive_failures"] = 0
        save_run_state(ld, run_state)

        run_start = time.monotonic()
        last_fingerprint = workspace_fingerprint(workspace)
        consecutive_stalls = 0
        stop_path = ld / "STOP"

        def finish(status: str, reason: str, exit_code: int) -> int:
            run_state["status"] = status
            run_state["reason"] = reason
            run_state["finished_at"] = now_iso()
            save_run_state(ld, run_state)
            print(f"[goal-loop] {status}: {reason}")
            return exit_code

        while True:
            if stop_path.exists():
                return finish("stopped", f"stop file found: {stop_path}", 0)

            state_status = parse_state_status(ld / "STATE.md")
            if state_status == "DONE":
                return finish("done", "STATE.md reports Status: DONE", 0)
            if state_status == "BLOCKED":
                return finish("blocked", "STATE.md reports Status: BLOCKED", 3)
            if state_status == "PAUSED":
                return finish("paused", "STATE.md reports Status: PAUSED", 0)

            if args.max_iterations > 0 and run_state["run_iterations"] >= args.max_iterations:
                return finish("limit", f"reached max iterations ({args.max_iterations})", 2)
            if args.max_hours > 0 and (time.monotonic() - run_start) >= args.max_hours * 3600:
                return finish("limit", f"reached max hours ({args.max_hours})", 2)

            iteration = int(run_state.get("total_iterations", 0)) + 1
            prompt = render_prompt(load_prompt_template(workspace, args.prompt_file), workspace, iteration)
            command = build_command(args, prompt)

            if args.dry_run:
                print(f"[goal-loop] dry run: iteration {iteration}")
                print(f"  cwd: {workspace}")
                print(f"  command: {subprocess.list2cmdline(command) if os.name == 'nt' else shlex.join(command)}")
                print("")
                print(prompt)
                return 0

            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            log_path = ld / "logs" / f"iteration-{iteration:04d}-{stamp}.log"
            print(
                f"[goal-loop] iteration {iteration} starting "
                f"(timeout {args.iteration_timeout:.0f}s, log {log_path.name})",
                flush=True,
            )
            return_code, timed_out, duration, _ = run_opencode(
                command, workspace, args.iteration_timeout, log_path
            )

            new_status = parse_state_status(ld / "STATE.md")
            new_fingerprint = workspace_fingerprint(workspace)
            changed = new_fingerprint != last_fingerprint
            last_fingerprint = new_fingerprint
            failed = timed_out or return_code != 0

            run_state["run_iterations"] += 1
            run_state["total_iterations"] = iteration
            if failed:
                run_state["consecutive_failures"] = int(run_state.get("consecutive_failures", 0)) + 1
            else:
                run_state["consecutive_failures"] = 0

            entry = {
                "iteration": iteration,
                "started_at": now_iso(),
                "duration_sec": round(duration, 1),
                "exit_code": return_code,
                "timed_out": timed_out,
                "status_after": new_status,
                "workspace_changed": changed,
                "log": log_path.relative_to(workspace).as_posix(),
            }
            history.append(entry)
            save_run_state(ld, run_state)
            print(
                f"[goal-loop] iteration {iteration} finished: exit={return_code} "
                f"timed_out={timed_out} duration={duration:.1f}s status={new_status} "
                f"workspace_changed={changed}",
                flush=True,
            )

            if new_status == "DONE":
                return finish("done", "STATE.md reports Status: DONE", 0)
            if new_status == "BLOCKED":
                return finish("blocked", "STATE.md reports Status: BLOCKED", 3)
            if new_status == "PAUSED":
                return finish("paused", "STATE.md reports Status: PAUSED", 0)
            if stop_path.exists():
                return finish("stopped", f"stop file found: {stop_path}", 0)

            if failed and run_state["consecutive_failures"] >= args.max_failures:
                return finish(
                    "failed",
                    f"{run_state['consecutive_failures']} consecutive failed iterations",
                    4,
                )

            if args.stall_limit > 0:
                if changed:
                    consecutive_stalls = 0
                elif not failed:
                    consecutive_stalls += 1
                if consecutive_stalls >= args.stall_limit:
                    return finish(
                        "stalled",
                        f"no workspace changes for {consecutive_stalls} consecutive iterations",
                        4,
                    )

            if args.sleep > 0:
                time.sleep(args.sleep)
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def cmd_status(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    ld = loop_dir(workspace)
    state = load_run_state(ld)
    state_status = parse_state_status(ld / "STATE.md") if (ld / "STATE.md").exists() else "MISSING"
    print(f"workspace:      {workspace}")
    print(f"goal file:      {ld / 'GOAL.md'} ({'present' if (ld / 'GOAL.md').exists() else 'missing'})")
    print(f"state status:   {state_status}")
    print(f"runner status:  {state.get('status', 'not started')}")
    if state.get("reason"):
        print(f"reason:         {state['reason']}")
    print(f"iterations:     total={state.get('total_iterations', 0)} last_run={state.get('run_iterations', 0)}")
    print(f"stop file:      {'present' if (ld / 'STOP').exists() else 'absent'}")
    if state.get("finished_at"):
        print(f"finished at:    {state['finished_at']}")
    if state.get("history"):
        last = state["history"][-1]
        print(
            f"last iteration: #{last.get('iteration')} exit={last.get('exit_code')} "
            f"timed_out={last.get('timed_out')} status={last.get('status_after')} "
            f"changed={last.get('workspace_changed')} log={last.get('log')}"
        )
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    ld = loop_dir(workspace)
    ld.mkdir(parents=True, exist_ok=True)
    stop_path = ld / "STOP"
    write_text(stop_path, f"stop requested at {now_iso()}\n")
    print(f"Stop requested: {stop_path}")
    return 0


def cmd_clear_stop(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace).resolve()
    stop_path = loop_dir(workspace) / "STOP"
    try:
        stop_path.unlink()
        print(f"Removed {stop_path}")
    except FileNotFoundError:
        print("No stop file present.")
    return 0


def add_workspace(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--workspace",
        default=".",
        help="Workspace directory containing .loop/ (default: current directory)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="goal_loop.py",
        description="Durable, bounded autonomous goal loop runner for OpenCode.",
    )
    parser.add_argument("--version", action="version", version=f"goal-loop {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="Create .loop/ goal, state, journal, and prompt files")
    add_workspace(init)
    init.add_argument("--goal", help="One-line objective")
    init.add_argument("--done", action="append", help="Acceptance criterion (repeatable)")
    init.add_argument("--verify", action="append", help="Verification command (repeatable)")
    init.add_argument("--constraint", action="append", help="Extra constraint (repeatable)")
    init.add_argument("--context", action="append", help="Context line (repeatable)")
    init.add_argument("--force", action="store_true", help="Overwrite existing .loop files")
    init.set_defaults(func=cmd_init)

    run = sub.add_parser("run", help="Run the loop until done, stopped, or budget reached")
    add_workspace(run)
    run.add_argument("--max-iterations", type=int, default=DEFAULT_MAX_ITERATIONS,
                     help=f"Max iterations this run; 0 = unlimited (default: {DEFAULT_MAX_ITERATIONS})")
    run.add_argument("--max-hours", type=float, default=DEFAULT_MAX_HOURS,
                     help=f"Max wall-clock hours this run; 0 = unlimited (default: {DEFAULT_MAX_HOURS})")
    run.add_argument("--iteration-timeout", type=float, default=DEFAULT_ITERATION_TIMEOUT,
                     help=f"Per-iteration timeout seconds (default: {DEFAULT_ITERATION_TIMEOUT:.0f})")
    run.add_argument("--sleep", type=float, default=DEFAULT_SLEEP,
                     help=f"Seconds to sleep between iterations (default: {DEFAULT_SLEEP})")
    run.add_argument("--stall-limit", type=int, default=DEFAULT_STALL_LIMIT,
                     help=f"Stop after N iterations with no workspace change; 0 = disable (default: {DEFAULT_STALL_LIMIT})")
    run.add_argument("--max-failures", type=int, default=DEFAULT_MAX_FAILURES,
                     help=f"Stop after N consecutive failed/timed-out iterations (default: {DEFAULT_MAX_FAILURES})")
    run.add_argument("--model", help="Model for opencode run (provider/model#variant)")
    run.add_argument("--agent", help="Agent for opencode run (e.g. goal-loop)")
    run.add_argument("--opencode", default="opencode", help="Path to the opencode executable")
    run.add_argument("--prompt-file", help="Custom iteration prompt template")
    run.add_argument("--dry-run", action="store_true", help="Print the first command and prompt without running")
    run.set_defaults(func=cmd_run)

    status = sub.add_parser("status", help="Show loop state and last run details")
    add_workspace(status)
    status.set_defaults(func=cmd_status)

    stop = sub.add_parser("stop", help="Create .loop/STOP to stop the loop gracefully")
    add_workspace(stop)
    stop.set_defaults(func=cmd_stop)

    clear = sub.add_parser("clear-stop", help="Remove .loop/STOP")
    add_workspace(clear)
    clear.set_defaults(func=cmd_clear_stop)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        resolved = shutil.which(args.opencode)
        if resolved:
            args.opencode = resolved
        elif Path(args.opencode).exists():
            args.opencode = str(Path(args.opencode).resolve())
        else:
            raise SystemExit(f"error: opencode executable not found: {args.opencode}")
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
