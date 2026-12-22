"""End-to-end and unit tests for goal_loop.py (standard library only)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNNER = ROOT / "skills" / "goal-loop" / "scripts" / "goal_loop.py"

FAKE_OPENCODE = r'''
import os
import pathlib
import re
import sys
import time

mode = os.environ.get("FAKE_MODE", "done")
counter = pathlib.Path(os.environ["FAKE_COUNTER"])
workspace = pathlib.Path(os.environ["FAKE_WORKSPACE"])
output = pathlib.Path(os.environ["FAKE_OUTPUT"])
ld = workspace / ".loop"

n = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
n += 1
counter.write_text(str(n), encoding="utf-8")
output.parent.mkdir(parents=True, exist_ok=True)
with output.open("a", encoding="utf-8") as handle:
    handle.write("ARGS=" + repr(sys.argv[1:]) + "\n")

sleep_for = float(os.environ.get("FAKE_SLEEP", "0") or "0")
if sleep_for:
    time.sleep(sleep_for)

if mode == "fail":
    print("fake opencode failure")
    sys.exit(1)


def set_status(status: str) -> None:
    state = ld / "STATE.md"
    text = state.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^Status:.*$", f"Status: {status}", text, count=1)
    state.write_text(text, encoding="utf-8")


if mode == "blocked":
    set_status("BLOCKED")
elif mode == "stop":
    (ld / "STOP").write_text("stop\n", encoding="utf-8")
elif mode == "done":
    set_status("DONE")
elif mode == "done_after":
    if n >= int(os.environ.get("FAKE_DONE_AFTER", "2")):
        set_status("DONE")
elif mode == "active":
    pass
elif mode == "noop":
    pass
else:
    raise SystemExit(f"unknown FAKE_MODE {mode}")

if mode != "noop":
    (workspace / "work.txt").write_text(f"iteration {n}\n", encoding="utf-8")

print(f"fake opencode iteration {n} mode={mode}")
'''


def make_fake_opencode(directory: Path) -> Path:
    script = directory / "fake_opencode.py"
    script.write_text(FAKE_OPENCODE, encoding="utf-8")
    if os.name == "nt":
        wrapper = directory / "fake_opencode.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{sys.executable}" "%~dp0fake_opencode.py" %*\r\n',
            encoding="ascii",
        )
        return wrapper
    wrapper = directory / "fake_opencode"
    wrapper.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/fake_opencode.py" "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return wrapper


class GoalLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="goal-loop-test-"))
        self.ws = self.tmp / "workspace"
        self.ws.mkdir()
        self.fake = make_fake_opencode(self.tmp)
        self.counter = self.tmp / "counter.txt"
        self.output = self.tmp / "output.txt"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env.update(
            {
                "FAKE_COUNTER": str(self.counter),
                "FAKE_WORKSPACE": str(self.ws),
                "FAKE_OUTPUT": str(self.output),
            }
        )
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, str(RUNNER), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=60,
        )

    def init_loop(self) -> None:
        result = self.run_cli(
            "init",
            "--workspace", str(self.ws),
            "--goal", "Fix the parser and add a regression test",
            "--done", "Regression test passes",
            "--done", "Existing tests pass",
            "--verify", "pytest -q",
            "--context", "Issue: https://example.invalid/1",
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def run_loop(self, *extra: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
        return self.run_cli(
            "run",
            "--workspace", str(self.ws),
            "--opencode", str(self.fake),
            "--agent", "goal-loop",
            "--sleep", "0",
            "--iteration-timeout", "10",
            *extra,
            env_extra=env_extra,
        )

    def read_json(self) -> dict:
        return json.loads((self.ws / ".loop" / "run.json").read_text(encoding="utf-8"))

    def test_init_creates_loop_files(self) -> None:
        self.init_loop()
        ld = self.ws / ".loop"
        for name in ("GOAL.md", "STATE.md", "JOURNAL.md", "iteration-prompt.md"):
            self.assertTrue((ld / name).exists(), name)
        goal = (ld / "GOAL.md").read_text(encoding="utf-8")
        self.assertIn("Fix the parser", goal)
        self.assertIn("Regression test passes", goal)
        self.assertIn("pytest -q", goal)
        self.assertIn("Status: ACTIVE", (ld / "STATE.md").read_text(encoding="utf-8"))

    def test_done_after_two_iterations(self) -> None:
        self.init_loop()
        result = self.run_loop(
            "--max-iterations", "5",
            "--stall-limit", "0",
            env_extra={"FAKE_MODE": "done_after", "FAKE_DONE_AFTER": "2"},
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.counter.read_text(encoding="utf-8"), "2")
        state = self.read_json()
        self.assertEqual(state["status"], "done")
        self.assertEqual(state["total_iterations"], 2)
        self.assertEqual(len(state["history"]), 2)
        self.assertTrue(state["history"][0]["workspace_changed"])
        logs = list((self.ws / ".loop" / "logs").glob("iteration-*.log"))
        self.assertEqual(len(logs), 2)
        args_text = self.output.read_text(encoding="utf-8")
        self.assertIn("'run', '--auto'", args_text)
        self.assertIn("'--agent', 'goal-loop'", args_text)
        log_text = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in logs)
        self.assertIn(".loop", log_text)
        self.assertIn("GOAL.md", log_text)
        self.assertIn("iteration 1", log_text)
        self.assertIn("Status: DONE", (self.ws / ".loop" / "STATE.md").read_text(encoding="utf-8"))

    def test_blocked_exit_code_three(self) -> None:
        self.init_loop()
        result = self.run_loop("--stall-limit", "0", env_extra={"FAKE_MODE": "blocked"})
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.read_json()["status"], "blocked")
        self.assertEqual(self.counter.read_text(encoding="utf-8"), "1")

    def test_max_iterations_limit(self) -> None:
        self.init_loop()
        result = self.run_loop("--max-iterations", "2", "--stall-limit", "0", env_extra={"FAKE_MODE": "active"})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        state = self.read_json()
        self.assertEqual(state["status"], "limit")
        self.assertEqual(state["run_iterations"], 2)
        self.assertEqual(state["total_iterations"], 2)
        self.assertEqual(self.counter.read_text(encoding="utf-8"), "2")

    def test_stop_file_before_start(self) -> None:
        self.init_loop()
        (self.ws / ".loop" / "STOP").write_text("stop\n", encoding="utf-8")
        result = self.run_loop(env_extra={"FAKE_MODE": "done"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.read_json()["status"], "stopped")
        self.assertFalse(self.counter.exists())

    def test_stop_file_after_iteration(self) -> None:
        self.init_loop()
        result = self.run_loop("--stall-limit", "0", env_extra={"FAKE_MODE": "stop"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.read_json()["status"], "stopped")
        self.assertEqual(self.counter.read_text(encoding="utf-8"), "1")

    def test_stall_detection(self) -> None:
        self.init_loop()
        result = self.run_loop(
            "--stall-limit", "2",
            "--max-iterations", "10",
            env_extra={"FAKE_MODE": "noop"},
        )
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        state = self.read_json()
        self.assertEqual(state["status"], "stalled")
        self.assertEqual(self.counter.read_text(encoding="utf-8"), "2")

    def test_failure_limit(self) -> None:
        self.init_loop()
        result = self.run_loop(
            "--max-failures", "2",
            "--max-iterations", "10",
            "--stall-limit", "0",
            env_extra={"FAKE_MODE": "fail"},
        )
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        state = self.read_json()
        self.assertEqual(state["status"], "failed")
        self.assertEqual(self.counter.read_text(encoding="utf-8"), "2")

    def test_iteration_timeout_kills_child(self) -> None:
        self.init_loop()
        result = self.run_loop(
            "--iteration-timeout", "1",
            "--max-failures", "1",
            "--max-iterations", "3",
            "--stall-limit", "0",
            env_extra={"FAKE_MODE": "active", "FAKE_SLEEP": "8"},
        )
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        state = self.read_json()
        self.assertEqual(state["status"], "failed")
        self.assertTrue(state["history"][0]["timed_out"])
        self.assertEqual(state["history"][0]["exit_code"], -9)

    def test_dry_run_does_not_invoke_opencode(self) -> None:
        self.init_loop()
        result = self.run_loop("--dry-run", env_extra={"FAKE_MODE": "done"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("dry run", result.stdout)
        self.assertIn("GOAL.md", result.stdout)
        self.assertFalse(self.counter.exists())

    def test_status_stop_and_clear_stop(self) -> None:
        self.init_loop()
        status = self.run_cli("status", "--workspace", str(self.ws))
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("state status:   ACTIVE", status.stdout)
        self.assertIn("runner status:  not started", status.stdout)

        stop = self.run_cli("stop", "--workspace", str(self.ws))
        self.assertEqual(stop.returncode, 0, stop.stderr)
        self.assertTrue((self.ws / ".loop" / "STOP").exists())

        cleared = self.run_cli("clear-stop", "--workspace", str(self.ws))
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        self.assertFalse((self.ws / ".loop" / "STOP").exists())

    def test_lock_prevents_second_runner(self) -> None:
        self.init_loop()
        (self.ws / ".loop" / "run.lock").write_text("{}", encoding="utf-8")
        result = self.run_loop(env_extra={"FAKE_MODE": "done"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("another loop appears to be running", result.stderr + result.stdout)
        self.assertFalse(self.counter.exists())

    def test_resume_continues_iteration_counter(self) -> None:
        self.init_loop()
        first = self.run_loop("--max-iterations", "1", "--stall-limit", "0", env_extra={"FAKE_MODE": "active"})
        self.assertEqual(first.returncode, 2, first.stdout + first.stderr)
        self.assertEqual(self.read_json()["total_iterations"], 1)

        second = self.run_loop("--max-iterations", "1", "--stall-limit", "0", env_extra={"FAKE_MODE": "done"})
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        state = self.read_json()
        self.assertEqual(state["status"], "done")
        self.assertEqual(state["total_iterations"], 2)
        self.assertEqual(len(state["history"]), 2)
        self.assertEqual(state["history"][1]["iteration"], 2)

    def test_missing_goal_is_an_error(self) -> None:
        result = self.run_cli("run", "--workspace", str(self.ws), "--opencode", str(self.fake))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GOAL.md", result.stderr + result.stdout)

    def test_fingerprint_ignores_loop_dir_and_detects_changes(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("goal_loop_module", RUNNER)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)

        (self.ws / "src.txt").write_text("one", encoding="utf-8")
        first = module.workspace_fingerprint(self.ws)
        (self.ws / ".loop").mkdir(exist_ok=True)
        (self.ws / ".loop" / "JOURNAL.md").write_text("loop state changed", encoding="utf-8")
        second = module.workspace_fingerprint(self.ws)
        self.assertEqual(first, second)
        (self.ws / "src.txt").write_text("two", encoding="utf-8")
        third = module.workspace_fingerprint(self.ws)
        self.assertNotEqual(second, third)


if __name__ == "__main__":
    unittest.main(verbosity=2)
