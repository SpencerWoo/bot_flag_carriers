# Agent instructions

## Repository-owned collaboration

Consult [Bot Master](https://github.com/SpencerWoo/bot_master) for [research guidance](https://github.com/SpencerWoo/bot_master/blob/main/guidelines/research.md), [leaderboard principles](https://github.com/SpencerWoo/bot_master/blob/main/guidelines/leaderboards.md) and the [collaboration contract](https://github.com/SpencerWoo/bot_master/blob/main/guidelines/coordination.md). This repository owns its implementation and tests; workers never import/download Bot Master code.

- Read [the local workflow](coordination/README.md). Fetch `python3 scripts/botmaster.py list` before choosing work. Adding/listing tasks is queue-only; explicit work authorization precedes claiming/running.
- Claim remotely and start only after confirmation. Use one task branch/worktree and one active command per claim. `run ID --token TOKEN --execute --command COMMAND ...` maintains the lease and stops the process group if ownership is lost.
- Use `checkpoint` after meaningful changes and before handoff: commit explicit/already-staged files, push the task branch, and record its remote checkpoint. Use `progress` for notes and `watch` for remote updates. A new owner resumes from the pushed checkpoint; preserve old branches and unrelated dirty work.
- Qualification/promotion tasks claim the exclusive `qualification` resource. Keep this game's acceptance rules; use the local guarded publisher for allowed direct publication, or the required PR/review workflow. Ownership and source/champion identity must still match at publication. Old uncoordinated loops must be deliberately transitioned.
- Publish evidence before review; mark completion only after accepted work merges. Record transferable findings in Bot Master with links to original evidence here. Preserve existing signing, host, baseline and privacy requirements.

Python 3.10+, Git, synchronized clocks and this game's Git access are sufficient for collaboration on Mac, codex-host and spencers-dev. Game dependencies/approved compute hosts remain project-specific. Run `python3 -m unittest discover -s tests -p test_repository_coordination.py -v`. The local workflow documents setup, checkpoints, branch management, migration and recovery.

Before any work on any computer, run `python3 scripts/botmaster.py startup`, then follow this repository’s local claim/run/checkpoint workflow in `coordination/README.md`. Checkpoint and verify pushed findings/code at each milestone and before handoff. Preserve dirty/active work during sync.

Before developing or qualifying a candidate, follow the existing leaderboard research loop in [local coordination](coordination/README.md#existing-leaderboard-research-loop). Keep game-specific promotion rules authoritative, refresh the accepted incumbent between experiments, checkpoint findings, and treat different coding-agent types as optional.
