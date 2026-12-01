# Agent instructions

## Bot Master research and shared work

For research inspiration, experiment organization, leaderboard design or work across computers, first read [Bot Master](https://github.com/SpencerWoo/bot_master), its [research guide](https://github.com/SpencerWoo/bot_master/blob/main/guidelines/research.md), [leaderboard guide](https://github.com/SpencerWoo/bot_master/blob/main/guidelines/leaderboards.md) and [coordination workflow](https://github.com/SpencerWoo/bot_master/blob/main/guidelines/coordination.md).

- Fetch live tasks with `python3 scripts/botmaster.py list`. The authoritative queue is this repository's `botmaster/coordination` branch. Adding/listing tasks is queue-only; claim or execute only after explicit work authorization.
- Before authorized work, claim the task remotely. Start only after the claim succeeds. Use `run ID --token TOKEN --execute --command COMMAND ...` for an isolated worktree and automatic heartbeats. Inspect the returned task, dependencies, owner and work branch. Stop if ownership or remote confirmation fails.
- Preserve checkpoints and progress in the repository. Publish the work branch and evidence before `review`; mark `done` only after the reviewed commit merges and the game's acceptance checks pass. Use explicit lease recovery after an interrupted owner expires.
- Official qualification/promotion tasks use the exclusive `qualification` resource. Fetch and freeze the current champion, record attempt/seed reservations and retain the local game's promotion rules. Requalify stale comparisons as required; shared coordination never substitutes for qualification.
- Record meaningful findings and rejected hypotheses in Bot Master's breakthrough log with immutable evidence links. Original game records remain here. Follow this repository's existing signing, host, baseline and privacy rules.

The launcher pins the shared implementation by commit and SHA-256 in `.botmaster.json`. Mac, codex-host and spencers-dev need Python 3.10+, Git and configured read/push access; game-specific setup and approved compute hosts remain as documented here. Shared setup, tool-cache repair, lease recovery and handoff instructions are in the coordination workflow.
