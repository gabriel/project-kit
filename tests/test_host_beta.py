import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import host_beta as beta


class HostBeta(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.root = self.folder / "app"
        self.root.mkdir()
        self.app = dict(repo="owner/app", actor="owner", checkout=str(self.root),
                        workflows=[".github/workflows/check.yml"],
                        build_dirs=[str(self.folder / "build")])
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "commit.gpgsign", "false")
        self.git("remote", "add", "origin", "https://github.com/owner/app.git")
        (self.root / "Makefile").write_text("beta:\n\t@echo beta >> ../calls\n\t@test ! -e ../fail\n")
        self.git("add", "Makefile")
        self.previous = self.commit("existing")
        self.state = self.folder / "state.json"
        beta.save(self.state, {"sha": self.previous, "result": "baseline"})
        self.sha = self.commit("change")
        self.run_data = dict(event="push", head_sha=self.sha, head_branch="main",
                             actor={"login": "owner"}, triggering_actor={"login": "owner"},
                             status="completed", conclusion="success",
                             repository={"full_name": "owner/app"}, head_repository={"full_name": "owner/app"},
                             path=self.app["workflows"][0])
        self.data = dict(total_count=1, workflow_runs=[self.run_data])
        self.calls = self.folder / "calls"
        self.head = self.start(patch.object(beta, "head", return_value=self.sha))
        self.api = self.start(patch.object(beta, "api", return_value=self.data))
        original = beta.output

        def local(*cmd, **kwargs):
            if cmd[:2] == ("git", "fetch"):
                self.git("update-ref", "refs/remotes/origin/main", self.sha)
                return ""
            return original(*cmd, **kwargs)
        self.start(patch.object(beta, "output", side_effect=local))

    def start(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self, message):
        self.git("commit", "--allow-empty", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def request(self, mode="workflow_run", ticket="42-1"):
        with patch.object(beta, "authorize", return_value=(self.sha, mode)):
            return beta.handle(self.app, self.folder, ticket, lambda _: None)

    def test_authorization_binds_live_job_actor_attempt_and_workflow(self):
        self.app.update(runner="host-beta-app", workflow_blob="pinned")
        run = dict(self.run_data, event="workflow_run", id=42, run_attempt=1, status="in_progress",
                   path=".github/workflows/beta.yml", display_title=f"Beta {self.sha} (workflow_run)")
        job = dict(name="Host beta", status="in_progress", runner_name="host-beta-app")
        file = dict(sha="pinned")

        def check():
            self.api.side_effect = [run, {"jobs": [job]}, file]
            return beta.authorize(self.app, "42", "1")

        self.assertEqual(check(), (self.sha, "workflow_run"))
        for obj, field, value in ((run, "id", 43), (run, "status", "completed"),
                                  (run, "actor", {"login": "other"}), (run, "event", "pull_request"),
                                  (run, "head_branch", "feature"), (run, "run_attempt", 2),
                                  (run, "path", "other.yml"), (run, "display_title", "Beta another SHA"),
                                  (job, "runner_name", "other"), (file, "sha", "unreviewed")):
            with self.subTest(field=field), patch.dict(obj, {field: value}), self.assertRaises(ValueError):
                check()
        run.update(event="workflow_dispatch", display_title=f"Beta {self.sha} (verify)")
        self.assertEqual(check(), (self.sha, "verify"))


    def test_gate_requires_trusted_successful_main_push(self):
        self.assertEqual(beta.gate(self.app, self.sha), "passed")
        for key, value in (("event", "pull_request"), ("head_sha", self.previous),
                           ("head_branch", "feature"), ("actor", {"login": "other"}),
                           ("triggering_actor", {"login": "other"}), ("head_repository", None),
                           ("repository", {"full_name": "other/app"}), ("path", "elsewhere.yml"),
                           ("status", "queued"), ("conclusion", "cancelled")):
            with self.subTest(key=key), patch.dict(self.run_data, {key: value}):
                self.assertNotEqual(beta.gate(self.app, self.sha), "passed")
        self.data["total_count"] = 2
        self.assertNotEqual(beta.gate(self.app, self.sha), "passed")
        self.data["workflow_runs"].append(dict(self.run_data, conclusion="failure"))
        self.assertNotEqual(beta.gate(self.app, self.sha), "passed")
        self.data.update(total_count=0, workflow_runs=[])
        self.assertNotEqual(beta.gate(self.app, self.sha), "passed")

    def test_auto_exactly_once_and_manual_by_run_id(self):
        self.git("reset", "--hard", self.previous)
        self.assertIn("Verified", self.request("verify"))
        self.assertFalse(self.calls.exists())
        self.assertIn("succeeded", self.request())
        self.assertEqual(self.git("rev-parse", "HEAD"), self.sha)
        self.assertTrue((self.folder / "build/.active").exists())
        self.assertIn("already", self.request(ticket="44-1"))
        self.assertIn("succeeded", self.request("workflow_dispatch", "45-1"))
        self.assertIn("already", self.request("workflow_dispatch", "45-2"))
        self.assertEqual(self.calls.read_text(), "beta\nbeta\n")

    def test_private_publisher_builds_with_standard_permissions(self):
        previous_mask = os.umask(0o077)
        self.addCleanup(os.umask, previous_mask)
        self.assertIn("succeeded", self.request())
        self.assertEqual(self.calls.stat().st_mode & 0o777, 0o644)
        log = self.folder / f"{self.sha}-42.log"
        for path in (log, self.state):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_pending_siblings_and_stale_tip(self):
        with patch.dict(self.run_data, status="in_progress"):
            self.assertIn("No publication", self.request())
            with self.assertRaisesRegex(ValueError, "CI"):
                self.request("workflow_dispatch")
        self.head.side_effect = [self.sha, "b" * 40]
        with self.assertRaisesRegex(ValueError, "changed"):
            self.request()
        self.head.side_effect = None
        with patch.object(beta, "gate", side_effect=["passed", "failure"]), self.assertRaises(ValueError):
            self.request()
        self.assertFalse(self.calls.exists())

    def test_dirty_or_wrong_remote_blocks_checkout(self):
        dirty = self.root / "untracked"
        dirty.touch()
        with self.assertRaisesRegex(ValueError, "clean"):
            self.request()
        dirty.unlink()
        self.git("remote", "set-url", "--push", "origin", "https://github.com/other/app.git")
        with self.assertRaisesRegex(ValueError, "remote"):
            self.request()
        self.assertFalse(self.calls.exists())

    def test_only_release_commits_are_skipped(self):
        self.app["release_subject"] = "change"
        self.assertIn("release metadata", self.request())
        self.assertFalse(self.calls.exists())
        self.assertEqual(json.loads(self.state.read_text())["sha"], self.sha)
        self.commit("new feature")
        self.sha = self.commit("change")
        self.run_data["head_sha"] = self.head.return_value = self.sha
        self.assertIn("succeeded", self.request())

    def test_partial_publication_pauses_only_this_app(self):
        (self.folder / "fail").touch()
        with self.assertRaisesRegex(ValueError, "failed"):
            self.request()
        self.assertEqual(self.calls.read_text(), "beta\n")
        self.head.return_value = "c" * 40
        with self.assertRaisesRegex(ValueError, "paused"):
            self.request()
        beta.save(self.state, {"sha": self.sha, "result": "started"})
        with self.assertRaisesRegex(ValueError, "paused"):
            self.request()

    def test_queue_does_not_follow_ticket_links_or_trust_payloads(self):
        inbox = self.folder / "inbox/app"
        results = self.folder / "results/app"
        inbox.mkdir(parents=True)
        results.mkdir(parents=True)
        (inbox / "42-1").symlink_to(self.state)
        (inbox / "invalid").write_text("anything")
        config = dict(volume="/", queue=str(self.folder))
        with patch.object(beta, "handle", return_value="accepted") as handle:
            beta.process(config, self.folder, self.app)
        self.assertEqual(handle.call_count, 1)
        self.assertEqual(handle.call_args.args[2], "42-1")
        self.assertEqual((results / "42-1").read_text(), "OK: accepted\n")
        self.assertTrue(self.state.exists())
        self.assertEqual(list(inbox.iterdir()), [])
