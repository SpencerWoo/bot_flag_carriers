import concurrent.futures
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1] / "coordination/botmaster.py"
LAUNCHER = MODULE.parent / "launcher.py"
if not LAUNCHER.exists():
    LAUNCHER = Path(__file__).resolve().parents[1] / "scripts/botmaster.py"
spec = importlib.util.spec_from_file_location("bm", MODULE)
bm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bm)


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE, text=True).strip()


class CoordinationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.origin = self.root / "origin.git"
        self.a = self.root / "a"
        self.b = self.root / "b"
        subprocess.run(["git", "init", "--bare", "--quiet", str(self.origin)], check=True)
        subprocess.run(["git", "init", "--quiet", "-b", "main", str(self.a)], check=True)
        self.identity(self.a)
        (self.a / "source.txt").write_text("baseline")
        git(self.a, "add", ".")
        git(self.a, "commit", "-qm", "baseline")
        git(self.a, "remote", "add", "origin", str(self.origin))
        git(self.a, "push", "-u", "origin", "main")
        git(self.origin, "symbolic-ref", "HEAD", "refs/heads/main")
        subprocess.run(["git", "clone", "--quiet", str(self.origin), str(self.b)], check=True)
        self.identity(self.b)
        self.config = {"remote": "origin", "source_branch": "main"}
        self.ra = bm.Repo(self.a, self.config)
        self.rb = bm.Repo(self.b, self.config)
        self.ra.init()

    def identity(self, root):
        git(root, "config", "user.name", "Coordination Test")
        git(root, "config", "user.email", "test@example.invalid")
        git(root, "config", "commit.gpgsign", "false")

    def task(self, title="test", **kwargs):
        return self.ra.add(title, **kwargs)["id"]

    def test_queue_does_not_claim_and_dependencies_block(self):
        key = self.task()
        _, state = self.rb.snapshot()
        self.assertEqual(state["tasks"][key]["status"], "todo")
        self.assertNotIn("token", state["tasks"][key])
        dep = self.task("dependent", dependencies=[key])
        with self.assertRaisesRegex(bm.CoordinationError, "Dependencies"):
            self.rb.claim(dep, "host-b")

    def test_simultaneous_claim_only_one_wins(self):
        key = self.task()
        barrier = threading.Barrier(2)
        for repo in [self.ra, self.rb]:
            original = repo.snapshot
            entered = [False]
            def snapshot(original=original, entered=entered):
                result = original()
                if not entered[0]:
                    entered[0] = True
                    barrier.wait(timeout=10)
                return result
            repo.snapshot = snapshot
        def claim(repo, owner):
            try:
                return repo.claim(key, owner)
            except bm.CoordinationError:
                return None
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda args: claim(*args), [(self.ra, "host-a"), (self.rb, "host-b")]))
        self.assertEqual(sum(x is not None for x in results), 1)
        # No changes to either caller's source checkout.
        self.assertEqual((self.a / "source.txt").read_text(), "baseline")
        self.assertEqual(git(self.b, "branch", "--show-current"), "main")

    def test_recovery_fences_old_owner_and_does_not_reuse_branch(self):
        key = self.task()
        old = self.ra.claim(key, "host-a")
        with self.assertRaises(bm.CoordinationError):
            self.rb.claim(key, "host-b", recover=True)
        def expire(state):
            state["tasks"][key]["lease_until"] = time.time() - bm.GRACE - 1
        self.ra.mutate(expire, "test: simulate expired worker")
        new = self.rb.claim(key, "host-b", recover=True)
        self.assertNotEqual(old["token"], new["token"])
        self.assertNotEqual(old["task"]["work_branch"], new["task"]["work_branch"])
        with self.assertRaises(bm.CoordinationError):
            self.ra.update(key, old["token"], "progress", note="late result")
        self.rb.update(key, new["token"], "heartbeat")

    def test_qualification_resource_exclusive(self):
        one = self.task("qualification one", resource="qualification")
        two = self.task("qualification two", resource="qualification")
        claim = self.ra.claim(one, "host-a")
        with self.assertRaisesRegex(bm.CoordinationError, "Resource"):
            self.rb.claim(two, "host-b")
        self.ra.update(one, claim["token"], "release")
        self.rb.claim(two, "host-b")

    def test_dirty_checkout_preserved_and_remote_source_refreshed(self):
        key = self.task()
        claim = self.ra.claim(key, "host-a")
        (self.b / "source.txt").write_text("new upstream")
        git(self.b, "commit", "-qam", "new upstream")
        git(self.b, "push", "origin", "main")
        (self.a / "source.txt").write_text("uncommitted local")
        path = self.ra.worktree(key, claim["token"])
        self.assertEqual((path / "source.txt").read_text(), "new upstream")
        self.assertEqual((self.a / "source.txt").read_text(), "uncommitted local")

    def test_review_requires_pushed_commit_and_done_requires_merge(self):
        key = self.task()
        claim = self.ra.claim(key, "host-a")
        path = self.ra.worktree(key, claim["token"])
        (path / "result.txt").write_text("reviewable result")
        git(path, "add", "result.txt")
        git(path, "commit", "-qm", "work result")
        result = git(path, "rev-parse", "HEAD")
        with self.assertRaises(bm.CoordinationError):
            self.ra.update(key, claim["token"], "review", evidence="test report", result_commit=result)
        self.ra.checkpoint(key, claim["token"], "record pushed result")
        self.ra.update(key, claim["token"], "review", evidence="test report", result_commit=result)
        with self.assertRaisesRegex(bm.CoordinationError, "not merged"):
            self.ra.done(key, "merge evidence")
        git(self.b, "fetch", "origin", claim["task"]["work_branch"])
        git(self.b, "merge", "--ff-only", "FETCH_HEAD")
        git(self.b, "push", "origin", "main")
        self.ra.done(key, "merge evidence")
        self.assertEqual(self.rb.snapshot()[1]["tasks"][key]["status"], "done")

    def test_remote_failure_stops_child_process(self):
        key = self.task()
        claim = self.ra.claim(key, "host-a")
        marker = self.root / "should-not-exist"
        real = self.ra.update
        calls = 0
        def fail_heartbeat(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls > 1:
                raise bm.CoordinationError("network failure")
            return real(*args, **kwargs)
        self.ra.update = fail_heartbeat
        command = [sys.executable, "-c", "import time,pathlib;time.sleep(2);pathlib.Path(" +
                   repr(str(marker)) + ").write_text('bad')"]
        with self.assertRaisesRegex(bm.CoordinationError, "network failure"):
            bm.run_owned(self.ra, key, claim["token"], command, interval=0.1)
        self.assertFalse(marker.exists())

    def test_unreachable_origin_never_grants_offline_claim(self):
        key = self.task()
        git(self.b, "remote", "set-url", "origin", str(self.root / "missing.git"))
        with self.assertRaises(bm.CoordinationError):
            self.rb.claim(key, "offline-host")
        self.assertEqual(self.ra.snapshot()[1]["tasks"][key]["status"], "todo")

    def test_expired_owner_cannot_renew(self):
        key = self.task()
        claim = self.ra.claim(key, "host-a")
        def expire(state):
            state["tasks"][key]["lease_until"] = time.time() + bm.GRACE - 1
        self.ra.mutate(expire, "test: near expiry")
        with self.assertRaisesRegex(bm.CoordinationError, "expiry"):
            self.ra.update(key, claim["token"], "heartbeat")

    def test_run_records_output_and_never_completes_or_promotes(self):
        key = self.task()
        claim = self.ra.claim(key, "host-a")
        result = bm.run_owned(self.ra, key, claim["token"], [sys.executable, "-c",
            "import os,pathlib;pathlib.Path('output.txt').write_text(os.environ['BOTMASTER_TASK_ID'])"])
        self.assertEqual(result["exit_code"], 75)
        self.assertTrue(result["checkpoint_required"])
        self.assertEqual((Path(result["worktree"]) / "output.txt").read_text(), key)
        self.assertEqual(self.rb.snapshot()[1]["tasks"][key]["status"], "running")
        self.assertEqual(git(self.a, "rev-parse", "main"), git(self.b, "rev-parse", "main"))

    def test_successful_push_with_lost_ack_is_reconciled(self):
        key = self.task()
        real = self.ra.git
        lost = False
        def lose_ack(*args, **kwargs):
            nonlocal lost
            result = real(*args, **kwargs)
            if args[0] == "push" and not lost:
                lost = True
                return subprocess.CompletedProcess(args, 1, stdout="", stderr="lost acknowledgement")
            return result
        self.ra.git = lose_ack
        claim = self.ra.claim(key, "host-a")
        self.assertTrue(lost)
        self.assertEqual(self.rb.snapshot()[1]["tasks"][key]["token"], claim["token"])

    def test_launcher_runs_local_code_without_bot_master_access(self):
        (self.a / ".botmaster.json").write_text(json.dumps(self.config))
        (self.a / "scripts").mkdir()
        (self.a / "coordination").mkdir()
        (self.a / "coordination/botmaster.py").write_bytes(MODULE.read_bytes())
        launcher = self.a / "scripts/botmaster.py"
        launcher.write_bytes(LAUNCHER.read_bytes())
        output = subprocess.check_output([sys.executable, str(launcher), "list"], text=True)
        self.assertEqual(json.loads(output)["tasks"], {})
        self.assertFalse((self.a / ".git/botmaster/tool-cache").exists())

    def install_workflow(self, root):
        (root / ".botmaster.json").write_text(json.dumps(self.config))
        (root / "scripts").mkdir(exist_ok=True)
        (root / "coordination").mkdir(exist_ok=True)
        (root / "scripts/botmaster.py").write_bytes(LAUNCHER.read_bytes())
        (root / "coordination/botmaster.py").write_bytes(MODULE.read_bytes())
        git(root, "add", ".botmaster.json", "scripts/botmaster.py", "coordination/botmaster.py")
        git(root, "commit", "-qm", "install workflow")
        git(root, "push", "origin", "main")

    def test_startup_syncs_clean_source_and_rejects_stale_feature_workflow(self):
        self.install_workflow(self.a)
        with self.assertRaisesRegex(bm.CoordinationError, "stale"):
            self.rb.startup()
        result = self.rb.startup(sync=True)
        self.assertTrue(result["workflow_current"])
        self.assertEqual(git(self.a, "rev-parse", "HEAD"), git(self.b, "rev-parse", "HEAD"))
        (self.b / "source.txt").write_text("local work")
        with self.assertRaisesRegex(bm.CoordinationError, "preserved"):
            self.rb.startup(sync=True)
        self.assertEqual((self.b / "source.txt").read_text(), "local work")

    def test_success_with_uncheckpointed_findings_fails_and_blocks_handoff(self):
        key = self.task(); claim = self.ra.claim(key, "a")
        result = bm.run_owned(self.ra, key, claim["token"], [sys.executable, "-c",
            "open('findings.md','w').write('new finding')"])
        self.assertEqual(result["exit_code"], 75)
        self.assertTrue(result["checkpoint_required"])
        with self.assertRaisesRegex(bm.CoordinationError, "Checkpoint"):
            self.ra.update(key, claim["token"], "release")
        self.ra.checkpoint(key, claim["token"], "research finding", ["findings.md"])
        self.ra.update(key, claim["token"], "release")
        resumed = self.rb.claim(key, "b")
        path = self.rb.worktree(key, resumed["token"])
        self.assertEqual((path / "findings.md").read_text(), "new finding")

    def test_native_worker_requires_supervised_current_claim_worktree(self):
        self.install_workflow(self.a)
        key = self.task(); claim = self.ra.claim(key, "a")
        path = self.ra.worktree(key, claim["token"])
        worker = bm.Repo(path, self.config)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(bm.CoordinationError, "claim"):
                worker.worker_guard()
        env = {"BOTMASTER_TASK_ID": key, "BOTMASTER_CLAIM_TOKEN": claim["token"],
               "BOTMASTER_GENERATION": str(claim["task"]["generation"])}
        with patch.dict(os.environ, env):
            with self.assertRaisesRegex(bm.CoordinationError, "supervised"):
                worker.worker_guard()
            self.ra.run_state(key, claim["token"], "test-run")
            self.assertTrue(worker.worker_guard()["supervised"])
            with self.assertRaisesRegex(bm.CoordinationError, "supervised"):
                self.ra.worker_guard()
            with patch.dict(os.environ, {"BOTMASTER_GENERATION": "999"}):
                with self.assertRaisesRegex(bm.CoordinationError, "supervised"):
                    worker.worker_guard()

    def test_failed_command_exit_code_is_propagated(self):
        key = self.task(); claim = self.ra.claim(key, "a")
        self.install_workflow(self.a)
        result = subprocess.run([sys.executable, str(MODULE), "--repo", str(self.a), "run", key,
            "--token", claim["token"], "--execute", "--command", sys.executable, "-c",
            "raise SystemExit(7)"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 7)
        self.assertEqual(json.loads(result.stdout)["exit_code"], 7)

    def test_unrelated_progress_does_not_abort_heartbeat(self):
        one, two = self.task("one"), self.task("two")
        a, b = self.ra.claim(one, "a"), self.rb.claim(two, "b")
        real = self.ra.publish; injected = False
        def interleave(state, expected, message):
            nonlocal injected
            if message.startswith("task: heartbeat") and not injected:
                injected = True
                self.rb.update(two, b["token"], "progress", note="unrelated progress")
            return real(state, expected, message)
        self.ra.publish = interleave
        self.ra.update(one, a["token"], "heartbeat")
        state = self.rb.snapshot()[1]
        self.assertTrue(injected)
        self.assertEqual(state["tasks"][one]["token"], a["token"])
        self.assertEqual(state["tasks"][two]["note"], "unrelated progress")

    def test_descendant_ignoring_term_is_killed_with_group(self):
        ready, marker = self.root / "ready", self.root / "survivor"
        child_code = "import signal,time;from pathlib import Path;signal.signal(signal.SIGTERM,signal.SIG_IGN);Path(" + repr(str(ready)) + ").write_text('ready');time.sleep(3);Path(" + repr(str(marker)) + ").write_text('bad')"
        parent_code = "import subprocess,sys,time;subprocess.Popen([sys.executable,'-c'," + repr(child_code) + "]);time.sleep(10)"
        child = subprocess.Popen([sys.executable, "-c", parent_code], start_new_session=True)
        try:
            deadline = time.monotonic() + 3
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(ready.exists())
            bm.stop_group(child, grace=0.15)
            time.sleep(3.1)
            self.assertFalse(marker.exists())
        finally:
            if child.poll() is None:
                bm.stop_group(child, grace=0)

    def test_checkpoint_recovers_on_another_computer(self):
        key = self.task(); old = self.ra.claim(key, "a")
        path = self.ra.worktree(key, old["token"])
        (path / "result.txt").write_text("portable checkpoint")
        cp = self.ra.checkpoint(key, old["token"], "save progress", ["result.txt"])
        self.ra.update(key, old["token"], "release", note="handoff")
        fresh = self.rb.claim(key, "b")
        resumed = self.rb.worktree(key, fresh["token"])
        self.assertEqual((resumed / "result.txt").read_text(), "portable checkpoint")
        self.assertNotEqual(old["task"]["work_branch"], fresh["task"]["work_branch"])
        self.assertEqual(git(resumed, "rev-parse", "HEAD"), cp["checkpoint"]["commit"])

    def test_same_claim_cannot_start_two_commands(self):
        key = self.task(); claim = self.ra.claim(key, "a")
        self.ra.worktree(key, claim["token"])
        self.ra.run_state(key, claim["token"], "run-one")
        with self.assertRaisesRegex(bm.CoordinationError, "already running"):
            self.ra.run_state(key, claim["token"], "run-two")
        self.ra.run_state(key, claim["token"], "run-one", finish=True, code=0)
        self.ra.run_state(key, claim["token"], "run-two")

    def test_atomic_publication_rejects_stale_owner(self):
        key = self.task(); claim = self.ra.claim(key, "a")
        path = self.ra.worktree(key, claim["token"]); base = git(path, "rev-parse", "HEAD")
        (path / "result.txt").write_text("accepted result")
        cp = self.ra.checkpoint(key, claim["token"], "result", ["result.txt"])
        self.ra.update(key, claim["token"], "release")
        self.rb.claim(key, "b")
        with self.assertRaises(bm.CoordinationError):
            self.ra.publish_result(key, claim["token"], cp["checkpoint"]["commit"], base, "receipt")
        self.assertEqual(git(self.origin, "rev-parse", "main"), base)

    def test_atomic_publication_updates_both_refs_and_rejects_changed_source(self):
        key = self.task(); claim = self.ra.claim(key, "a")
        path = self.ra.worktree(key, claim["token"]); base = git(path, "rev-parse", "HEAD")
        (path / "result.txt").write_text("accepted result")
        cp = self.ra.checkpoint(key, claim["token"], "result", ["result.txt"])
        result = self.ra.publish_result(key, claim["token"], cp["checkpoint"]["commit"], base, "receipt")
        self.assertEqual(git(self.origin, "rev-parse", "main"), result["source_commit"])
        self.assertEqual(self.rb.snapshot()[1]["tasks"][key]["result_commit"], result["source_commit"])
        with self.assertRaisesRegex(bm.CoordinationError, "changed"):
            self.ra.publish_result(key, claim["token"], result["source_commit"], base, "stale receipt")

    def test_push_timeout_after_success_is_reconciled(self):
        key = self.task(); real = self.ra.git; lost = False
        def lose_ack(*args, **kwargs):
            nonlocal lost
            result = real(*args, **kwargs)
            if args[0] == "push" and not lost:
                lost = True
                raise subprocess.TimeoutExpired("git push", 45)
            return result
        self.ra.git = lose_ack
        claim = self.ra.claim(key, "a")
        self.assertEqual(self.rb.snapshot()[1]["tasks"][key]["token"], claim["token"])

    def test_migration_preserves_queue_and_refuses_active_workers(self):
        key = self.task(); claim = self.ra.claim(key, "a")
        head, state = self.ra.snapshot(); state["schema"] = 1
        self.ra.publish(state, head, "test: old schema")
        with self.assertRaisesRegex(bm.CoordinationError, "Active workers"):
            self.ra.migrate()
        head = self.ra.fetch(self.ra.branch)
        state = json.loads(self.ra.git("show", head + ":state.json"))
        state["tasks"][key].update(status="todo", token=None, lease_until=None)
        self.ra.publish(state, head, "test: operator releases old worker")
        result = self.ra.migrate()
        self.assertEqual(result["tasks_preserved"], 1)
        self.assertEqual(self.rb.snapshot()[1]["tasks"][key]["title"], "test")

    def test_ownership_loss_between_validation_and_atomic_push_cannot_publish(self):
        key = self.task(); claim = self.ra.claim(key, "a")
        path = self.ra.worktree(key, claim["token"]); base = git(path, "rev-parse", "HEAD")
        (path / "result.txt").write_text("old owner's result")
        cp = self.ra.checkpoint(key, claim["token"], "result", ["result.txt"])
        real = self.ra.git; stolen = False
        def steal_before_push(*args, **kwargs):
            nonlocal stolen
            if args[0] == "push" and "--atomic" in args and not stolen:
                stolen = True
                self.rb.update(key, claim["token"], "release")
                self.rb.claim(key, "b")
            return real(*args, **kwargs)
        self.ra.git = steal_before_push
        with self.assertRaises(bm.CoordinationError):
            self.ra.publish_result(key, claim["token"], cp["checkpoint"]["commit"], base, "receipt")
        self.assertTrue(stolen)
        self.assertEqual(git(self.origin, "rev-parse", "main"), base)

    def test_native_prepared_publisher_uses_local_qualification_owner(self):
        key = self.task(resource="qualification"); claim = self.ra.claim(key, "a")
        base = git(self.b, "rev-parse", "HEAD")
        (self.b / "receipt.txt").write_text("native game passed its qualification")
        git(self.b, "add", "receipt.txt"); git(self.b, "commit", "-qm", "native result")
        commit = git(self.b, "rev-parse", "HEAD")
        result = self.ra.publish_prepared(key, claim["token"], commit, base, "native receipt", self.b)
        self.assertEqual(result["source_commit"], commit)
        self.assertEqual(git(self.origin, "rev-parse", "main"), commit)

    def test_native_prepared_publisher_requires_qualification_resource(self):
        key = self.task(); claim = self.ra.claim(key, "a")
        base = git(self.b, "rev-parse", "HEAD")
        with self.assertRaisesRegex(bm.CoordinationError, "qualification"):
            self.ra.publish_prepared(key, claim["token"], base, base, "receipt", self.b)


if __name__ == "__main__":
    unittest.main()
