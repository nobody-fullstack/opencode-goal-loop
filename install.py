#!/usr/bin/env python3
"""Install the goal-loop skill, command, and agent into an OpenCode config directory.

Default target: ~/.config/opencode (or $XDG_CONFIG_HOME/opencode).

Usage:
    python install.py
    python install.py --config-dir /path/to/opencode-config
    python install.py --dry-run
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def default_config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg).expanduser() / "opencode"
    return Path.home() / ".config" / "opencode"


def copy_tree(src: Path, dst: Path, dry_run: bool) -> None:
    print(f"{'would copy' if dry_run else 'copy'} {src} -> {dst}")
    if dry_run:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store", "Thumbs.db"),
    )


def copy_file(src: Path, dst: Path, dry_run: bool) -> None:
    print(f"{'would copy' if dry_run else 'copy'} {src} -> {dst}")
    if dry_run:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install goal-loop into OpenCode config")
    parser.add_argument("--config-dir", default=str(default_config_dir()),
                        help="OpenCode config directory (default: ~/.config/opencode)")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be installed")
    args = parser.parse_args(argv)

    config_dir = Path(args.config_dir).expanduser().resolve()
    print(f"Installing goal-loop into {config_dir}")

    copy_tree(ROOT / "skills" / "goal-loop", config_dir / "skills" / "goal-loop", args.dry_run)
    copy_file(ROOT / "commands" / "goal-loop.md", config_dir / "commands" / "goal-loop.md", args.dry_run)
    copy_file(ROOT / "agents" / "goal-loop.md", config_dir / "agents" / "goal-loop.md", args.dry_run)

    if not args.dry_run:
        print("")
        print("Installed:")
        print(f"  skill:   {config_dir / 'skills' / 'goal-loop' / 'SKILL.md'}")
        print(f"  command: {config_dir / 'commands' / 'goal-loop.md'}")
        print(f"  agent:   {config_dir / 'agents' / 'goal-loop.md'}")
        print("")
        print("Try:")
        print(f'  python "{config_dir / "skills" / "goal-loop" / "scripts" / "goal_loop.py"}" --version')
        print("  opencode run --auto --agent goal-loop \"Reply with exactly: OK\"")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
