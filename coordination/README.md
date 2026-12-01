# bot_flag_carriers: local collaboration

This repository owns its collaboration code, tests and state. [Bot Master](https://github.com/SpencerWoo/bot_master/blob/main/guidelines/coordination.md) is a design/research reference, not a runtime dependency.

Each project owns its config, implementation, tests, state migration and integration with qualification/promotion. The filenames retain the original CLI for compatibility; they do not imply a shared runtime.

Example `.botmaster.json`:

```json
{"schema":2,"repository":"SpencerWoo/bot_flag_carriers","remote":"origin","source_branch":"main","coordination_branch":"botmaster/coordination","implementation":"coordination/botmaster.py"}
```

On Mac or Linux: install Python 3.10+ and Git; configure that repository's own Git access, author identity and signing. Keep clocks synchronized. Follow the game's approved host and toolchain restrictions. Set up runtime dependencies inside each worktree using the game's own setup commands; the collaboration layer does not install game dependencies.

```sh
python3 scripts/botmaster.py list
python3 scripts/botmaster.py watch --interval 15
python3 scripts/botmaster.py add 'Bounded task' --description 'Acceptance and evidence'
# Only after explicit execution authorization:
python3 scripts/botmaster.py claim T-ID --owner HOST:SESSION
python3 scripts/botmaster.py run T-ID --token TOKEN --execute --command COMMAND ARGUMENTS
python3 scripts/botmaster.py checkpoint T-ID --token TOKEN --message 'Milestone' --path FILE
python3 scripts/botmaster.py progress T-ID --token TOKEN --note 'Status and evidence'
```

`checkpoint` commits explicitly named or already-staged files, pushes only the task branch, verifies it remotely and records a portable checkpoint. It refuses environment files and does not stage arbitrary untracked files. Keep other credentials ignored. Checkpoint artifacts using the project's own LFS/artifact store. Send heartbeats during manual work; `run` does so automatically every 60 seconds. Leases last 15 minutes with a two-minute renewal/recovery grace. A command retains its real exit code. Workers in its process group stop together, including after the parent exits.

Use `release`/`blocked` with a note, `reopen` with a reason, and `claim --recover` only after expiry plus grace. A new owner gets a new generation/branch and resumes the last pushed checkpoint. Old local branches/worktrees are preserved; unpublished files cannot migrate automatically. A second command cannot start under the same active claim. After a normal command exit, the owner can run another command in the same worktree.

```sh
python3 scripts/botmaster.py review T-ID --token TOKEN --result-commit FULL_SHA --evidence 'PR and report'
python3 scripts/botmaster.py done T-ID --evidence 'Accepted merged work'
```

Review requires pushed evidence and no active command. Completion verifies the result is merged. Preserve commit identities with merge/fast-forward; squash/rebase acceptance needs explicit review of the accepted replacement commit. Existing PR and game acceptance rules remain required.

Where the game allows direct publication after its acceptance gate, its local publisher calls:

```sh
python3 scripts/botmaster.py guard T-ID --token TOKEN --resource qualification
python3 scripts/botmaster.py publish T-ID --token TOKEN --result-commit FULL_SHA --expected-source SOURCE_SHA --evidence 'Qualification receipt'
```

`publish` atomically checks/updates both source and coordination refs. A stale owner or changed source cannot overwrite the current source through this interface. It does not evaluate game strength, bypass PR requirements or make raw Git pushes safe. Game adapters own the gate/receipt validation and must use this interface for coordinated publication. Test the actual game entry point independently.

`init` creates a new empty queue. `migrate` explicitly upgrades v1 state, preserving queued tasks and refusing any active worker. Stop/checkpoint/release old workers before migration; old v1 clients then fail closed on schema v2. No jobs or tasks are automatically adopted.

Run this repository's conformance tests:

```sh
python3 -m unittest discover -s tests -p test_repository_coordination.py -v
```

Tests use disposable local bare remotes and two clones. Keep these behavioral checks and add project-specific dependency, artifact and publication integration checks as the game evolves. Its normal source history controls updates; there is no pin to a remote toolkit or release service.

## Project integration

The native `publishTree` path delegates coordinated promotions to local `publish-prepared` after the game's existing lineage/tree/qualification checks. It requires current `qualification` ownership and atomically advances Master plus task state; ownership failure cannot fall back to the connected publisher. Explicit uncoordinated/manual publication retains the existing behavior.

For a coordinated native publisher, the local runner supplies `BOTMASTER_TASK_ID`, `BOTMASTER_CLAIM_TOKEN`, `BOTMASTER_COORD_REPO` and `BOTMASTER_PYTHON`. Project publication adapters call `publish-prepared` with the prepared result commit, frozen expected source, object-repository path and acceptance evidence. That command first requires qualification ownership, then uses an atomic source/state push; it never grades the game result itself.

Native publication adapter checks: `node --test tests/coordination_publication.test.mjs` (no game/network credentials required).

## Before work and at handoff

On every computer, run `python3 scripts/botmaster.py startup` before selecting work. It fetches source and the remote board, and fast-forwards only a clean checkout on the configured source branch. Dirty or diverged checkouts require an explicit checkpoint/merge; preserve them. On a feature branch, update the local workflow deliberately from the source branch or use a current canonical checkout. `claim` and `run` fetch again and refuse stale or modified coordination files. Run the command again after startup updates the implementation.

Use `claim` followed by `run --execute` for authorized work; a queued task does not authorize execution. Keep the heartbeat supervisor running. Fetch board/source changes at each new task and validation/promotion boundary; use `watch` while monitoring other workers. Existing worktrees stay pinned to their base; merge and revalidate upstream changes explicitly before promotion.

Write findings to a tracked research file, including negative results, evidence and next steps. At each meaningful finding, completed experiment, code milestone, before switching computers, and before stopping, run `checkpoint ID --token TOKEN --message SUMMARY --path FILE` (repeat `--path` for each intended file). Inspect staged changes first; keep credentials and bulk artifacts outside Git. Confirm the remote checkpoint before handoff. Never claim local-only work is recoverable. A successful command with uncheckpointed tracked or untracked files returns 75; `release` and `review` refuse pending changes. Command exit/progress is pushed to the coordination branch even when no source files change. Ignored experiment outputs must be summarized in tracked findings and stored through the game's artifact policy.

A stale, offline or read-only computer must stop before claiming new work. No script can force an offline machine to pull or prevent arbitrary commands that bypass the workflow; machine launchers and agent instructions must invoke the local coordinator. Preserve active work while updating those launchers.

## Existing leaderboard research loop

The existing loop is `./bot research` / `./bot learn` → `./bot master submit` → `./bot master qualify` → guarded native publication. The [README](../README.md), [Master](../league/master.json), [history](../league/history.json) and [leaderboard](../league/leaderboard.md) remain authoritative. Preserve the independent referee, board/seat pairing, historical anchors, repeated-attempt accounting and current-Master recheck. Keep the existing single-researcher default; this change does not add provider launchers.

For each authorized experiment, use local startup, claim and supervised run. In the existing task description record the source/incumbent identity, a distinct hypothesis, compute budget and evidence paths. Independent development tasks may run concurrently within host limits; official qualification/publication holds the local `qualification` resource. Use the existing evaluator and promotion path, then checkpoint/push code, receipts and positive or negative findings. Before another experiment, fetch the accepted leader; a changed leader requires explicit candidate rebase/revalidation. A pushed checkpoint is not itself a promotion.

One coding worker is sufficient. Different model/provider types or specialist roles are optional, use the same evaluation bar, and may be recorded in task notes. Preserve existing supported launch methods/defaults. This integration adds no second research queue, leaderboard, promotion threshold, worker fleet or schedule.
