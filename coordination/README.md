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
