#!/usr/bin/env python3
"""Reference for repository-owned task coordination. Python 3.10+ and Git."""
import argparse
import copy
import datetime as dt
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
import uuid

VERSION = 2
LEASE = 900
GRACE = 120
ACTIVE = {"claimed", "running"}


class CoordinationError(Exception):
    pass


class StateConflict(CoordinationError):
    """A different writer advanced state; re-read and validate the operation again."""
    pass


def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def board(state):
    lines = ["# Repository work board", "", "Generated from state.json by this repository's coordinator.", "",
             "| Task | Status | Owner | Lease expires (UTC) | Work / evidence |",
             "| --- | --- | --- | --- | --- |"]
    for key, task in sorted(state["tasks"].items()):
        def clean(value):
            return str(value or "—").replace("|", "/").replace("\n", " ")
        expiry = task.get("lease_until")
        expiry = dt.datetime.fromtimestamp(expiry, dt.timezone.utc).isoformat() if expiry else "—"
        status = task["status"]
        if status in ACTIVE:
            status += " (check expiry)"
        detail = task.get("evidence") or task.get("work_branch") or task.get("note")
        lines.append("| " + " | ".join(map(clean, [key + ": " + task["title"], status,
                    task.get("owner"), expiry, detail])) + " |")
    if not state["tasks"]:
        lines.append("| — | No tasks queued | — | — | Add queues work only |")
    return "\n".join(lines) + "\n"


class Repo:
    def __init__(self, root, config=None):
        self.root = Path(root).resolve()
        self.config = config or json.loads((self.root / ".botmaster.json").read_text())
        self.remote = self.config.get("remote", "origin")
        self.source = self.config.get("source_branch", "main")
        self.branch = self.config.get("coordination_branch", "botmaster/coordination")
        for ref in [self.source, self.branch]:
            self.git("check-ref-format", "refs/heads/" + ref)
        if self.source == self.branch:
            raise CoordinationError("Source and coordination branches must be different")
        # A local override is intentional (e.g. integration tests or another Git transport).
        url = self.git("remote", "get-url", self.remote).strip()
        expected = self.config.get("repository")
        if expected and not (url.rstrip("/").removesuffix(".git").endswith("/" + expected)
                             or url.removesuffix(".git").endswith(":" + expected)):
            raise CoordinationError("origin does not match configured repository " + expected)

    def git(self, *args, input=None, env=None, check=True):
        result = subprocess.run(["git", "-C", str(self.root), *args], input=input,
                                text=True, capture_output=True, timeout=45, env=env)
        if check and result.returncode:
            raise CoordinationError(result.stderr.strip() or result.stdout.strip() or "Git failed")
        return result.stdout if check else result

    def fetch(self, branch):
        ref = "refs/botmaster/fetch/" + uuid.uuid4().hex
        try:
            self.git("fetch", "--quiet", "--no-tags", self.remote,
                     "refs/heads/" + branch + ":" + ref)
            return self.git("rev-parse", ref).strip()
        finally:
            self.git("update-ref", "-d", ref, check=False)

    def startup(self, sync=False):
        """Fetch before work; only fast-forward a clean canonical checkout."""
        source = self.fetch(self.source)
        branch = self.git("branch", "--show-current").strip()
        if sync and branch == self.source:
            if self.git("status", "--porcelain", "--untracked-files=no").strip():
                raise CoordinationError("Tracked changes preserved; checkpoint them before startup sync")
            self.git("merge", "--ff-only", source)
        stale = []
        for name in [".botmaster.json", "scripts/botmaster.py", "coordination/botmaster.py"]:
            expected = self.git("show", source + ":" + name, check=False)
            local = self.root / name
            if expected.returncode or not local.is_file() or local.read_text() != expected.stdout:
                stale.append(name)
        if stale:
            raise CoordinationError("Local workflow is stale or modified: " + ", ".join(stale) +
                "; run startup from a clean canonical checkout, then rerun the command")
        head, _ = self.snapshot()
        return {"source_commit": source, "coordination_commit": head,
                "checkout_branch": branch, "workflow_current": True}

    def worker_guard(self):
        values = [os.environ.get(name) for name in
                  ["BOTMASTER_TASK_ID", "BOTMASTER_CLAIM_TOKEN", "BOTMASTER_GENERATION"]]
        if not all(values):
            raise CoordinationError("Start authorized work through local claim and run --execute")
        key, token, generation = values
        self.startup()
        task = self.guard(key, token)["task"]
        if (str(task["generation"]) != generation or not task.get("active_run") or
                self.git("branch", "--show-current").strip() != task["work_branch"]):
            raise CoordinationError("Worker must run in the active claim's supervised worktree")
        return {"id": key, "generation": task["generation"], "supervised": True}

    def pending_work(self, key, task, token):
        common = Path(self.git("rev-parse", "--git-common-dir").strip())
        if not common.is_absolute():
            common = self.root / common
        path = common.resolve() / "botmaster/worktrees" / (key + "-" + token[:8])
        if not path.exists():
            return False
        if self.git("-C", str(path), "status", "--porcelain").strip():
            return True
        commit = self.git("-C", str(path), "rev-parse", "HEAD").strip()
        checkpoint = task.get("checkpoint")
        return commit != task["base_commit"] and (not checkpoint or commit != checkpoint["commit"])

    def snapshot(self):
        head = self.fetch(self.branch)
        state = json.loads(self.git("show", head + ":state.json"))
        if state.get("schema") != VERSION or not isinstance(state.get("tasks"), dict):
            raise CoordinationError("Unsupported coordination schema")
        return head, state

    def commit(self, state, parent, message):
        entries = []
        for name, data in [("state.json", json.dumps(state, indent=2, sort_keys=True) + "\n"),
                           ("BOARD.md", board(state))]:
            blob = self.git("hash-object", "-w", "--stdin", input=data).strip()
            entries.append("100644 blob " + blob + "\t" + name + "\n")
        tree = self.git("mktree", input="".join(entries)).strip()
        args = ["commit-tree", tree, "-p", parent, "-m", message]
        signing = self.git("config", "--get", "commit.gpgsign", check=False)
        if signing.stdout.strip() == "true":
            args.append("-S")
        return self.git(*args).strip()

    def publish(self, state, expected, message):
        state["updated_at"] = stamp()
        commit = self.commit(state, expected, message)
        try:
            result = self.git("push", "--porcelain", "--force-with-lease=refs/heads/" +
                              self.branch + ":" + expected, self.remote,
                              commit + ":refs/heads/" + self.branch, check=False)
            error = (result.stderr.strip() or result.stdout.strip() or "Git push rejected") if result.returncode else ""
        except (subprocess.TimeoutExpired, OSError) as exc:
            error = str(exc)
        if error:
            # Ambiguous transport errors may follow a successful push. Reconcile once.
            try:
                actual = self.fetch(self.branch)
                if self.git("merge-base", "--is-ancestor", commit, actual, check=False).returncode == 0:
                    return commit
                if actual != expected:
                    raise StateConflict("Coordination changed; re-read before retrying")
            except StateConflict:
                raise
            except (CoordinationError, subprocess.SubprocessError, OSError):
                pass
            raise CoordinationError("Remote update not confirmed. Fetch and retry; do not start work. " +
                                    error)
        return commit

    def mutate(self, operation, message):
        for attempt in range(5):
            expected, state = self.snapshot()
            result = operation(state)
            try:
                commit = self.publish(state, expected, message)
                return {"commit": commit, **(result or {})}
            except StateConflict:
                if attempt == 4:
                    raise
                time.sleep(0.05 * 2 ** attempt)

    def init(self):
        exists = self.git("ls-remote", "--exit-code", self.remote,
                          "refs/heads/" + self.branch, check=False)
        if exists.returncode == 0:
            return {"already_initialized": True}
        if exists.returncode != 2:
            raise CoordinationError(exists.stderr or "Cannot reach repository")
        base = self.fetch(self.source)
        state = {"schema": VERSION, "repository": self.config.get("repository"),
                 "updated_at": stamp(), "tasks": {}}
        commit = self.commit(state, base, "chore: initialize shared task coordination")
        self.git("push", "--force-with-lease=refs/heads/" + self.branch + ":", self.remote,
                 commit + ":refs/heads/" + self.branch)
        return {"initialized": True, "commit": commit}

    def migrate(self):
        head = self.fetch(self.branch)
        state = json.loads(self.git("show", head + ":state.json"))
        if state.get("schema") == VERSION:
            return {"already_migrated": True}
        if state.get("schema") != 1:
            raise CoordinationError("Unknown old schema; preserve state and inspect it")
        if any(task["status"] in ACTIVE for task in state["tasks"].values()):
            raise CoordinationError("Active workers must checkpoint and release before migration")
        state["schema"] = VERSION
        return {"commit": self.publish(state, head, "chore: migrate repository-owned coordination"),
                "tasks_preserved": len(state["tasks"])}

    def add(self, title, description="", dependencies=None, resource=None):
        key = "T-" + uuid.uuid4().hex[:12]
        def change(state):
            deps = dependencies or []
            if any(dep not in state["tasks"] for dep in deps):
                raise CoordinationError("Unknown dependency")
            state["tasks"][key] = {"title": title, "description": description, "status": "todo",
                "dependencies": deps, "resource": resource, "generation": 0,
                "created_at": stamp(), "events": [{"at": stamp(), "action": "queued"}]}
            return {"id": key, "status": "todo"}
        return self.mutate(change, "task: queue " + key)

    @staticmethod
    def task(state, key):
        if key not in state["tasks"]:
            raise CoordinationError("Unknown task " + key)
        return state["tasks"][key]

    @staticmethod
    def owned(task, token):
        if task["status"] not in ACTIVE or task.get("token") != token:
            raise CoordinationError("Ownership lost or task is not active")
        if time.time() >= task.get("lease_until", 0) - GRACE:
            raise CoordinationError("Lease too close to expiry; stop and recover explicitly")

    def claim(self, key, owner, recover=False, now=None):
        base = self.fetch(self.source)
        now = time.time() if now is None else now
        token = uuid.uuid4().hex
        def change(state):
            task = self.task(state, key)
            available = task["status"] == "todo"
            stale = task["status"] in ACTIVE and now > task.get("lease_until", 0) + GRACE
            if not available and not (recover and stale):
                raise CoordinationError("Task is owned, blocked, in review, or complete")
            if any(self.task(state, dep)["status"] != "done" for dep in task["dependencies"]):
                raise CoordinationError("Dependencies are incomplete")
            resource = task.get("resource")
            if resource:
                for other_key, other in state["tasks"].items():
                    if other_key != key and other.get("resource") == resource and other["status"] in ACTIVE:
                        # Expired resource holders must be recovered/released explicitly.
                        raise CoordinationError("Resource owned by " + other_key)
            task["generation"] += 1
            task.update(status="claimed", owner=owner, token=token, base_commit=base,
                        lease_until=now + LEASE, heartbeat_at=stamp(),
                        work_branch="work/" + key + "/" + token[:8], active_run=None)
            task["events"].append({"at": stamp(), "action": "recovered" if stale else "claimed",
                                   "owner": owner, "generation": task["generation"]})
            return {"id": key, "token": token, "task": copy.deepcopy(task)}
        return self.mutate(change, "task: claim " + key)

    def update(self, key, token, action, note="", evidence="", result_commit=""):
        if action in {"release", "review"}:
            task = self.guard(key, token)["task"]
            if task.get("active_run"):
                raise CoordinationError("Stop the active command before handoff")
            if self.pending_work(key, task, token):
                raise CoordinationError("Checkpoint and push all task changes/findings before handoff")
        # Verify the result is actually published, not merely in a local worktree.
        if action == "review":
            if not evidence or not re.fullmatch(r"[0-9a-f]{40,64}", result_commit):
                raise CoordinationError("Review requires evidence and a full result commit")
            _, read = self.snapshot()
            task = self.task(read, key)
            self.owned(task, token)
            published = self.fetch(task["work_branch"])
            if self.git("merge-base", "--is-ancestor", result_commit, published, check=False).returncode:
                raise CoordinationError("Result commit is not on the published work branch")
        def change(state):
            task = self.task(state, key)
            self.owned(task, token)
            task["heartbeat_at"] = stamp()
            task["lease_until"] = time.time() + LEASE
            if action == "start":
                if task["status"] != "claimed":
                    raise CoordinationError("Task already started")
                task["status"] = "running"
            elif action in {"release", "blocked", "review"}:
                if task.get("active_run"):
                    raise CoordinationError("Stop the active command before handoff")
                task["status"] = {"release": "todo", "blocked": "blocked", "review": "review"}[action]
                task["lease_until"] = None
                task["token"] = None
            if action == "review":
                if task.get("active_run"):
                    raise CoordinationError("Stop the active command before submitting review")
                task.update(evidence=evidence, result_commit=result_commit)
            if note:
                task["note"] = note
            if action != "heartbeat":
                task["events"].append({"at": stamp(), "action": action, "note": note,
                                       "generation": task["generation"]})
            return {"id": key, "status": task["status"], "lease_until": task["lease_until"]}
        return self.mutate(change, "task: " + action + " " + key)

    def reopen(self, key, note):
        if not note:
            raise CoordinationError("Reopening requires a reason")
        def change(state):
            task = self.task(state, key)
            if task["status"] not in {"blocked", "review"}:
                raise CoordinationError("Only blocked or reviewed tasks can be reopened")
            task["status"] = "todo"
            task["note"] = note
            task["events"].append({"at": stamp(), "action": "reopened", "note": note})
            return {"id": key, "status": "todo"}
        return self.mutate(change, "task: reopen " + key)

    def done(self, key, evidence):
        source = self.fetch(self.source)
        def change(state):
            task = self.task(state, key)
            if task["status"] != "review" or not evidence:
                raise CoordinationError("Completion requires reviewed work and completion evidence")
            if self.git("merge-base", "--is-ancestor", task["result_commit"], source, check=False).returncode:
                raise CoordinationError("Result commit has not merged to the source branch; keep in review")
            task.update(status="done", completion_evidence=evidence)
            task["events"].append({"at": stamp(), "action": "done", "evidence": evidence})
            return {"id": key, "status": "done"}
        return self.mutate(change, "task: complete " + key)

    def worktree(self, key, token):
        _, state = self.snapshot()
        task = self.task(state, key)
        self.owned(task, token)
        if task.get("active_run"):
            raise CoordinationError("A command is already running for this claim")
        # Refresh source before beginning; never pull/reset the caller's dirty worktree.
        base = self.fetch(self.source)
        common = Path(self.git("rev-parse", "--git-common-dir").strip())
        if not common.is_absolute():
            common = self.root / common
        path = common.resolve() / "botmaster" / "worktrees" / (key + "-" + token[:8])
        if path.exists():
            if self.git("-C", str(path), "branch", "--show-current").strip() != task["work_branch"]:
                raise CoordinationError("Existing worktree does not match this claim")
            return path
        checkpoint = task.get("checkpoint")
        if checkpoint:
            published = self.fetch(checkpoint["branch"])
            if self.git("merge-base", "--is-ancestor", checkpoint["commit"], published, check=False).returncode:
                raise CoordinationError("Recorded checkpoint is not recoverable from its remote branch")
            if self.git("merge-base", "--is-ancestor", checkpoint["commit"], base, check=False).returncode:
                base = checkpoint["commit"]
        path.parent.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", "-b", task["work_branch"], str(path), base)
        def change(state):
            current = self.task(state, key)
            self.owned(current, token)
            if current.get("active_run"):
                raise CoordinationError("A command is already running for this claim")
            current.update(status="running", base_commit=base, heartbeat_at=stamp(),
                           lease_until=time.time() + LEASE)
            current["events"].append({"at": stamp(), "action": "started", "base_commit": base})
        self.mutate(change, "task: start " + key)
        return path

    def guard(self, key, token, resource=None):
        head, state = self.snapshot()
        task = self.task(state, key)
        self.owned(task, token)
        if resource and task.get("resource") != resource:
            raise CoordinationError("Task does not own resource " + resource)
        return {"coordination_commit": head, "task": task}

    def run_state(self, key, token, run_id, finish=False, code=None):
        def change(state):
            task = self.task(state, key)
            self.owned(task, token)
            if finish:
                if task.get("active_run") != run_id:
                    raise CoordinationError("Command ownership changed")
                task.update(active_run=None, last_exit_code=code)
            else:
                if task.get("active_run"):
                    raise CoordinationError("A command is already running for this claim")
                task["active_run"] = run_id
            task["events"].append({"at": stamp(), "action": "command-finished" if finish else "command-started",
                                   "run_id": run_id, "exit_code": code})
        return self.mutate(change, "task: command " + key)

    def checkpoint(self, key, token, message, paths=None):
        task = self.guard(key, token)["task"]
        common = Path(self.git("rev-parse", "--git-common-dir").strip())
        if not common.is_absolute():
            common = self.root / common
        path = common.resolve() / "botmaster/worktrees" / (key + "-" + token[:8])
        if not path.is_dir() or self.git("-C", str(path), "branch", "--show-current").strip() != task["work_branch"]:
            raise CoordinationError("Checkpoint must use this claim's existing worktree")
        if paths:
            for name in paths:
                candidate = (path / name).resolve()
                if candidate != path and path not in candidate.parents:
                    raise CoordinationError("Checkpoint paths must stay inside the worktree")
                if Path(name).name.startswith(".env"):
                    raise CoordinationError("Credentials must stay outside commits")
            self.git("-C", str(path), "add", "--", *paths)
        staged = self.git("-C", str(path), "diff", "--cached", "--name-only").splitlines()
        if any(Path(name).name.startswith(".env") for name in staged):
            raise CoordinationError("Refusing a staged environment/credential file")
        if staged:
            self.guard(key, token)
            self.git("-C", str(path), "commit", "-m", message)
        commit = self.git("-C", str(path), "rev-parse", "HEAD").strip()
        self.guard(key, token)
        # Push only this generation's branch; source and other workers are untouched.
        self.git("push", self.remote, commit + ":refs/heads/" + task["work_branch"])
        published = self.fetch(task["work_branch"])
        if self.git("merge-base", "--is-ancestor", commit, published, check=False).returncode:
            raise CoordinationError("Checkpoint publication not confirmed")
        checkpoint = {"commit": commit, "branch": task["work_branch"], "at": stamp(), "summary": message}
        def change(state):
            current = self.task(state, key)
            self.owned(current, token)
            current["checkpoint"] = checkpoint
            current.setdefault("checkpoints", []).append(checkpoint)
            current["events"].append({"at": stamp(), "action": "checkpoint", "commit": commit})
            return {"id": key, "checkpoint": checkpoint}
        return self.mutate(change, "task: checkpoint " + key)

    def publish_result(self, key, token, result_commit, expected_source, evidence):
        if not evidence:
            raise CoordinationError("Publication requires the game's acceptance evidence")
        for value in [result_commit, expected_source]:
            if not re.fullmatch(r"[0-9a-f]{40,64}", value):
                raise CoordinationError("Publication requires full commit identities")
        for attempt in range(5):
            source = self.fetch(self.source)
            if source != expected_source:
                raise CoordinationError("Source/champion changed; revalidate the result")
            head, state = self.snapshot()
            task = self.task(state, key)
            self.owned(task, token)
            published = self.fetch(task["work_branch"])
            if self.git("merge-base", "--is-ancestor", source, result_commit, check=False).returncode:
                raise CoordinationError("Result must include current source; merge/revalidate explicitly")
            if self.git("merge-base", "--is-ancestor", result_commit, published, check=False).returncode:
                raise CoordinationError("Checkpoint the result before publishing")
            task.update(result_commit=result_commit, evidence=evidence)
            task["events"].append({"at": stamp(), "action": "source-published", "commit": result_commit})
            state["updated_at"] = stamp()
            state_commit = self.commit(state, head, "task: publish result " + key)
            try:
                result = self.git("push", "--atomic", "--porcelain",
                    "--force-with-lease=refs/heads/" + self.source + ":" + source,
                    "--force-with-lease=refs/heads/" + self.branch + ":" + head,
                    self.remote, result_commit + ":refs/heads/" + self.source,
                    state_commit + ":refs/heads/" + self.branch, check=False)
                if not result.returncode:
                    return {"id": key, "source_commit": result_commit, "coordination_commit": state_commit}
                error = result.stderr.strip()
            except (subprocess.TimeoutExpired, OSError) as exc:
                error = str(exc)
            actual = self.fetch(self.branch)
            if self.git("merge-base", "--is-ancestor", state_commit, actual, check=False).returncode == 0:
                return {"id": key, "source_commit": result_commit, "coordination_commit": state_commit}
            if actual == head or attempt == 4:
                raise CoordinationError("Atomic publication not confirmed: " + error)
            time.sleep(0.05 * 2 ** attempt)

    def publish_prepared(self, key, token, result_commit, expected_source, evidence, object_repo):
        task = self.guard(key, token, resource="qualification")["task"]
        if not re.fullmatch(r"[0-9a-f]{40,64}", result_commit):
            raise CoordinationError("Prepared publication requires a full result commit")
        # Native game publishers may prepare objects in another local worktree/clone.
        native = Repo(object_repo, self.config)
        if native.config.get("repository") != self.config.get("repository"):
            raise CoordinationError("Prepared object repository identity mismatch")
        self.git("fetch", "--quiet", "--no-tags", str(native.root), result_commit)
        self.guard(key, token, resource="qualification")
        self.git("push", self.remote, result_commit + ":refs/heads/" + task["work_branch"])
        return self.publish_result(key, token, result_commit, expected_source, evidence)

    def watch(self, interval=15):
        if interval < 5:
            raise CoordinationError("Watch interval must be at least five seconds")
        previous = None
        while True:
            head, state = self.snapshot()
            source = self.fetch(self.source)
            if previous != (head, source):
                print(json.dumps({"coordination_commit": head, "source_commit": source, **state}), flush=True)
                previous = (head, source)
            time.sleep(interval)


def stop_group(child, grace=2):
    try:
        os.killpg(child.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        child.poll()  # Reap the leader, but still check for surviving descendants.
        try:
            os.killpg(child.pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    child.wait()


def run_owned(repo, key, token, command, interval=60):
    path = repo.worktree(key, token)
    # Confirm remotely immediately before spawning even if preparation was slow.
    repo.update(key, token, "heartbeat")
    _, state = repo.snapshot()
    task = repo.task(state, key)
    repo.owned(task, token)
    run_id = uuid.uuid4().hex
    repo.run_state(key, token, run_id)
    env = os.environ.copy()
    env.update(BOTMASTER_TASK_ID=key, BOTMASTER_CLAIM_TOKEN=token,
               BOTMASTER_GENERATION=str(task["generation"]),
               BOTMASTER_BASE_COMMIT=task["base_commit"], BOTMASTER_COORD_REPO=str(repo.root),
               BOTMASTER_PYTHON=sys.executable)
    child = None
    try:
        child = subprocess.Popen(command, cwd=path, env=env, start_new_session=True)
        while True:
            try:
                code = child.wait(timeout=interval)
                break
            except subprocess.TimeoutExpired:
                repo.update(key, token, "heartbeat")
        stop_group(child, grace=0.2)  # A finished leader must not leave background workers running.
        repo.run_state(key, token, run_id, finish=True, code=code)
        repo.update(key, token, "progress", note="Command exited " + str(code) +
                    "; worktree " + str(path) + "; commit/push evidence before review")
        pending = repo.pending_work(key, repo.guard(key, token)["task"], token)
        return {"id": key, "exit_code": 75 if pending and code == 0 else code,
                "command_exit_code": code, "checkpoint_required": pending, "worktree": str(path),
                "status": "running", "next": "Review requires committed, pushed evidence; otherwise release/block"}
    except BaseException:
        if child is not None:
            stop_group(child)
        try:
            repo.run_state(key, token, run_id, finish=True, code=child.returncode if child else 127)
        except (CoordinationError, subprocess.SubprocessError, OSError):
            pass  # Lost ownership is recovered explicitly, never renewed locally.
        raise



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    subs = parser.add_subparsers(dest="action", required=True)
    for name in ["init", "migrate", "list", "startup", "worker-guard"]:
        subs.add_parser(name)
    add = subs.add_parser("add", help="Queue only; never executes")
    add.add_argument("title")
    add.add_argument("--description", default="")
    add.add_argument("--depends", action="append", default=[])
    add.add_argument("--resource")
    show = subs.add_parser("show")
    show.add_argument("id")
    watch = subs.add_parser("watch")
    watch.add_argument("--interval", type=int, default=15)
    guard = subs.add_parser("guard")
    guard.add_argument("id")
    guard.add_argument("--token", required=True)
    guard.add_argument("--resource")
    checkpoint = subs.add_parser("checkpoint")
    checkpoint.add_argument("id")
    checkpoint.add_argument("--token", required=True)
    checkpoint.add_argument("--message", required=True)
    checkpoint.add_argument("--path", action="append", default=[])
    publish = subs.add_parser("publish")
    publish.add_argument("id")
    publish.add_argument("--token", required=True)
    publish.add_argument("--result-commit", required=True)
    publish.add_argument("--expected-source", required=True)
    publish.add_argument("--evidence", required=True)
    prepared = subs.add_parser("publish-prepared", help="Game publisher integration; requires qualification ownership")
    prepared.add_argument("id")
    prepared.add_argument("--token", required=True)
    prepared.add_argument("--result-commit", required=True)
    prepared.add_argument("--expected-source", required=True)
    prepared.add_argument("--evidence", required=True)
    prepared.add_argument("--object-repo", required=True)
    claim = subs.add_parser("claim")
    claim.add_argument("id")
    claim.add_argument("--owner", default=socket.gethostname() + ":" + str(os.getpid()))
    claim.add_argument("--recover", action="store_true")
    for name in ["heartbeat", "progress", "release", "blocked", "review"]:
        sub = subs.add_parser(name)
        sub.add_argument("id")
        sub.add_argument("--token", required=True)
        sub.add_argument("--note", default="")
        if name == "review":
            sub.add_argument("--evidence", required=True)
            sub.add_argument("--result-commit", required=True)
    reopen = subs.add_parser("reopen")
    reopen.add_argument("id")
    reopen.add_argument("--note", required=True)
    done = subs.add_parser("done")
    done.add_argument("id")
    done.add_argument("--evidence", required=True)
    run = subs.add_parser("run", help="Explicitly execute in a fresh worktree with heartbeats")
    run.add_argument("id")
    run.add_argument("--token", required=True)
    run.add_argument("--execute", required=True, action="store_true")
    run.add_argument("--command", nargs=argparse.REMAINDER, required=True)
    args = parser.parse_args()
    repo = Repo(args.repo)
    if args.action in {"claim", "run"}:
        repo.startup()
    if args.action == "worker-guard":
        result = repo.worker_guard()
    elif args.action == "startup":
        result = repo.startup(sync=True)
    elif args.action == "init":
        result = repo.init()
    elif args.action == "migrate":
        result = repo.migrate()
    elif args.action == "watch":
        repo.watch(args.interval)
        return 0
    elif args.action == "guard":
        result = repo.guard(args.id, args.token, args.resource)
    elif args.action == "checkpoint":
        result = repo.checkpoint(args.id, args.token, args.message, args.path)
    elif args.action == "publish":
        result = repo.publish_result(args.id, args.token, args.result_commit, args.expected_source, args.evidence)
    elif args.action == "publish-prepared":
        result = repo.publish_prepared(args.id, args.token, args.result_commit, args.expected_source,
                                      args.evidence, args.object_repo)
    elif args.action in {"list", "show"}:
        head, state = repo.snapshot()
        if args.action == "list":
            for task in state["tasks"].values():
                if task["status"] in ACTIVE and time.time() >= task.get("lease_until", 0):
                    task["status"] = "stale"
            result = {"commit": head, **state}
        else:
            result = repo.task(state, args.id)
    elif args.action == "add":
        result = repo.add(args.title, args.description, args.depends, args.resource)
    elif args.action == "claim":
        result = repo.claim(args.id, args.owner, args.recover)
    elif args.action == "run":
        if not args.command:
            raise CoordinationError("run requires a command")
        result = run_owned(repo, args.id, args.token, args.command)
    elif args.action == "reopen":
        result = repo.reopen(args.id, args.note)
    elif args.action == "done":
        result = repo.done(args.id, args.evidence)
    else:
        result = repo.update(args.id, args.token, args.action, args.note,
                             getattr(args, "evidence", ""), getattr(args, "result_commit", ""))
    print(json.dumps(result, indent=2))
    if args.action == "run":
        code = result["exit_code"]
        return code if code >= 0 else 128 - code
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (CoordinationError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print("botmaster: " + str(exc), file=sys.stderr)
        sys.exit(1)
