---
description: Initialize and run a durable autonomous goal loop with the goal-loop skill
---

Use the `goal-loop` skill to set up an autonomous goal loop in the current workspace for this goal:

$ARGUMENTS

Steps:
1. Load the `goal-loop` skill and follow its protocol.
2. If `.loop/GOAL.md` does not exist, initialize `.loop/` with the goal, concrete acceptance criteria, verification commands, and constraints. If it exists, update it only if the user's goal clearly changed it.
3. Show the exact runner command for the terminal:
   `python "<skill-dir>/scripts/goal_loop.py" run --workspace "<workspace>" --agent goal-loop --max-iterations 20 --max-hours 4`
4. If the environment supports background shells, start the runner in the background and tell the user how to check status (`goal_loop.py status`) and stop it (`goal_loop.py stop`). Otherwise, do not block the session: tell the user to run the command in a terminal.
5. Do not push, open PRs, or touch secrets from inside this session unless the user explicitly asked for it.
