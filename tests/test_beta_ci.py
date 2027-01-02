"""Exercise the release workflow and host enrollment without a live runner."""

import getpass
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import host_beta
from test_mac_release import ARGS, CLI


class BetaCITests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="beta CI ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "Notes"
        self.env = dict(os.environ, MISE_TRUSTED_CONFIG_PATHS=str(self.root))
        self.env.pop("PROJECT_KIT_ROOT", None)
        subprocess.run([sys.executable, CLI, "new", "mac", self.root, "--ci", "--bundle-id", "org.example.Notes"],
                       env=self.env, check=True, capture_output=True)
        self.ci = self.root / ".github/workflows/ci.yml"
        self.beta = self.ci.with_name("beta.yml")
        self.make = self.root / "Makefile"

    def invoke(self, *args, ok=True):
        result = subprocess.run([sys.executable, CLI, *args], cwd=self.root, env=self.env,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode == 0, ok, result.stderr or result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout if ok else result.stderr

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def test_local_artifact_only_uses_a_dedicated_task_on_hosted_mac(self):
        args = ["add", "ci", "--beta-local", "--print"]
        self.invoke(*args, ok=False)
        self.invoke(*args, "--app", "Notes", "--runner", "tart-public", "--repo", "org/Notes", ok=False)
        body = self.invoke(*args, "--app", "Notes", "--actor", "alice")
        self.assertIn("beta-local: ", body)
        self.assertIn("vars.PROJECT_KIT_AUTO_BETA != 'true'", body)
        self.assertIn("github.event_name == 'workflow_dispatch'", body)
        self.assertNotIn("beta-local:", self.ci.read_text())
        config = self.root / "mise.toml"
        config.write_text(config.read_text().replace("tasks.beta-local", "tasks.other"))
        self.assertIn("mise beta-local", self.invoke(*args, "--app", "Notes", ok=False))

    def test_preview_install_and_preserve_workflow(self):
        self.assertIn("release.toml", self.invoke("add", "beta-ci", ok=False))
        self.invoke(*ARGS, "--starter")
        before = self.ci.read_bytes()
        preview = self.invoke("add", "beta-ci", "--print")
        self.assertFalse(self.make.exists())
        self.assertFalse(self.beta.exists())
        self.invoke("add", "beta-ci")
        self.assertEqual(self.beta.read_text(), preview)
        self.assertEqual(self.ci.read_bytes(), before)
        for gate in ('workflows: ["CI"]', "branches: [main]", "types: [completed]", "permissions: {}",
                     "github.repository == 'org/Notes'", "github.ref == 'refs/heads/main'",
                     "github.actor == 'org'", "github.triggering_actor == 'org'",
                     "vars.PROJECT_KIT_AUTO_BETA == 'true'", "github.event.workflow_run.event == 'push'",
                     "github.event.workflow_run.head_repository.full_name == github.repository",
                     "github.event.workflow_run.head_sha == github.sha",
                     "github.event.workflow_run.conclusion == 'success'", "runs-on: tart-beta-notes",
                     "name: Host beta", "verify_only:", "default: true", '"$BETA_CLIENT"'):
            self.assertIn(gate, preview)
        for unsafe in ("pull_request", "uses:", "secrets.", "checkout@", "run: make"):
            self.assertNotIn(unsafe, preview)
        self.assertEqual(subprocess.check_output(["make", "-n", "beta"], cwd=self.root, text=True).strip(),
                         "mise run beta")
        self.beta.write_text("keep me")
        self.assertIn("already exists", self.invoke("add", "beta-ci", ok=False))
        self.assertEqual(self.invoke("add", "beta-ci", "--print"), preview)
        self.assertEqual(self.beta.read_text(), "keep me")

    def test_host_pin_matches_committed_workflow_and_publisher_contract(self):
        self.invoke(*ARGS, "--starter")
        self.ci.with_name("lint.yaml").write_text("name: 'Lint Swift' # display name\non: push\n")
        self.make.write_text("beta: setup\n\t@mise run beta\n")
        args = ["add", "beta-ci", "--actor", "alice", "--workflow", "ci.yml", "--workflow", "lint.yaml"]
        self.invoke(*args)
        self.assertIn('workflows: ["CI", "Lint Swift"]', self.beta.read_text())
        self.assertIn("github.actor == 'alice'", self.beta.read_text())
        self.assertIn("beta: setup", self.make.read_text())
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "commit.gpgsign=false",
                 "commit", "-qm", "Reviewed workflow")
        clone = self.root.parent / "signing clone"
        config = json.loads(self.invoke(*args, "--host-config", clone))
        self.assertEqual(config, dict(repo="org/Notes", actor="alice", runner="host-beta-notes",
                                      workflow_blob=self.git("rev-parse", "HEAD:.github/workflows/beta.yml"),
                                      workflows=[".github/workflows/ci.yml", ".github/workflows/lint.yaml"],
                                      checkout=str(clone), mise=True, env={"USER": getpass.getuser()}))
        self.assertFalse(clone.exists())
        sha = self.git("rev-parse", "HEAD")
        repo = {"full_name": config["repo"]}
        actor = {"login": config["actor"]}
        run = dict(id=42, run_attempt=1, status="in_progress", head_sha=sha, event="workflow_run",
                   head_branch="main", repository=repo, head_repository=repo, actor=actor, triggering_actor=actor,
                   path=".github/workflows/beta.yml", display_title=f"Beta {sha} (workflow_run)")
        job = dict(name="Host beta", status="in_progress", runner_name=config["runner"])
        with patch.object(host_beta, "api", side_effect=[run, {"jobs": [job]}, {"sha": config["workflow_blob"]}]):
            self.assertEqual(host_beta.authorize(config, "42", "1"), (sha, "workflow_run"))

        self.invoke(*args, "--host-config", self.root, ok=False)
        self.beta.write_text("unreviewed edit")
        self.invoke(*args, "--host-config", clone, ok=False)
        self.beta.write_text(self.invoke("add", "beta-ci", "--print"))
        self.assertIn("commit", self.invoke("add", "beta-ci", "--host-config", clone, ok=False))

    def test_invalid_inputs_and_collisions_do_not_enable_publication(self):
        self.invoke(*ARGS, "--starter")
        for args in (("--workflow", "../ci.yml"), ("--workflow", "missing.yml"), ("--workflow", "beta.yml"),
                     ("--actor", "a' || true"), ("--workflow", "ci.yml", "--workflow", "ci.yml")):
            with self.subTest(args=args):
                self.invoke("add", "beta-ci", *args, ok=False)
        original = self.ci.read_bytes()
        for unsafe in ("name: Beta", "name: CI\nname: Another", "name: ${{ secrets.token }}", "on: push"):
            self.ci.write_text(unsafe)
            self.invoke("add", "beta-ci", ok=False)
        self.ci.write_bytes(original)
        self.assertFalse(self.make.exists())
        self.make.write_text("build:\n\t@echo keep\n")
        self.assertIn("beta:", self.invoke("add", "beta-ci", ok=False))
        self.assertEqual(self.make.read_text(), "build:\n\t@echo keep\n")
        self.make.unlink()
        self.beta.symlink_to(self.root.parent / "missing")
        self.invoke("add", "beta-ci", ok=False)
        self.assertFalse(self.make.exists())
        self.beta.unlink()
        outside = self.root.parent / "external"
        self.ci.parent.rename(outside)
        self.ci.parent.symlink_to(outside)
        self.invoke("add", "beta-ci", ok=False)
        self.assertFalse(self.beta.exists())
        self.assertFalse(self.make.exists())
