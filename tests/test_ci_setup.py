"""Verify the command previews and exercise provisioning with no live VMs or agents."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ci_setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.parser = argparse.ArgumentParser()
        ci_setup.add_commands(self.parser.add_subparsers())
        tmp = tempfile.TemporaryDirectory(prefix="Tart setup ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.dict(os.environ, GITHUB_ACTIONS=""))
        self.enterContext(patch("ci_setup.tart_path", return_value="tart"))

    def invoke(self, *args):
        options = self.parser.parse_args(["ci", *args])
        with redirect_stdout(StringIO()) as log:
            options.setup(options)
        return log.getvalue()

    @patch("ci_setup.run")
    @patch("ci_setup.output")
    def test_previews_are_offline_and_do_not_register_or_start_services(self, output, run):
        preview = self.invoke("vm", "ci", "--base", "clean")
        self.assertIn("TART_NO_AUTO_PRUNE=1 tart clone clean ci", preview)
        self.assertIn("--no-display-refit", preview)
        self.assertIn("--no-clipboard", preview)
        guest = self.invoke("runner", "org/notes", "--runner", "tart-private", "--actor", "maintainer",
                            "--branch", "trunk", "--slots", "2", "--workflow", "mac.yml")
        self.assertIn("--labels runner-ci,notes-isolated-account,tart-private", guest)
        self.assertIn("maintainer, mac.yml, trunk", guest)
        self.assertNotIn("--token", guest)
        for args in [("vm", "ci", "--base", "CI"), ("vm", "name", "--base", "registry/image:tag"),
                     ("vm", "ci", "--base", "mac", "--memory", "0"),
                     ("runner", "org/notes", "--runner", "tart-public", "--slots", "0"),
                     ("runner", "org/notes", "--runner", "tart-public", "--cache-root", "relative")]:
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.invoke(*args)
        output.assert_not_called()
        run.assert_not_called()

    @patch("ci_setup.run")
    @patch("ci_setup.output")
    def test_apply_only_clones_a_clean_stopped_local_mac_and_verifies_settings(self, output, run):
        options = ["vm", "ci", "--base", "clean", "--cpu", "6", "--memory", "10240", "--apply"]
        base = dict(OS="darwin", State="stopped")
        clone = dict(base, CPU=6, Memory=10240, Display="1600x1000pt")
        images = json.dumps([dict(Name="clean")])
        for replies in [["[]"], [json.dumps([dict(Name="CI"), dict(Name="clean")])],
                        [images, json.dumps(dict(base, State="running"))],
                        [images, json.dumps(dict(base, OS="linux"))]]:
            output.side_effect = replies
            with self.subTest(replies=replies), self.assertRaises(SystemExit):
                self.invoke(*options)
            run.assert_not_called()
        output.side_effect = [images, json.dumps(base), json.dumps(clone)]
        self.assertIn("verified", self.invoke(*options))
        first, second = run.call_args_list
        self.assertEqual(first.args, ("tart", "clone", "clean", "ci"))
        self.assertEqual(first.kwargs["env"]["TART_NO_AUTO_PRUNE"], "1")
        self.assertEqual(second.args, ("tart", "set", "ci", "--cpu", "6", "--memory", "10240",
                                       "--display", "1600x1000pt", "--no-display-refit"))
        self.assertEqual(output.call_args.args, ("tart", "get", "ci", "--format", "json"))
        output.side_effect = [images, json.dumps(base), json.dumps(dict(clone, CPU=8))]
        with self.assertRaisesRegex(SystemExit, "tart get ci"):
            self.invoke(*options)
        self.assertEqual(run.call_count, 4)  # Never delete, start or retry a partial clone.

    def registration(self):
        directory = self.home / "actions runner"
        directory.mkdir()
        self.enterContext(patch.object(Path, "cwd", return_value=directory))
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch("ci_setup.output", return_value="runner-ci"))
        (directory / ".runner").write_text(json.dumps({"gitHubUrl": "https://github.com/org/notes"}))
        plist = self.home / "Library/LaunchAgents/example.plist"
        plist.parent.mkdir(parents=True)
        plist.write_bytes(plistlib.dumps(dict(Label="example", WorkingDirectory=str(directory),
                                              UserName="runner-ci", EnvironmentVariables=dict(BUILDS_ROOT="/builds"))))
        (directory / ".service").write_text(str(plist))
        return directory, plist

    def test_guard_verifies_event_rerun_and_cache_before_reserving_a_job_slot(self):
        directory, plist = self.registration()
        root = self.home / "guest's shared cache"
        root.mkdir()
        with patch("runner_setup.subprocess.run") as launch:
            launch.return_value.returncode = 1
            self.invoke("runner", "org/notes", "--runner", "tart-private", "--actor", "alice",
                        "--cache-root", str(root), "--keep-storage", "--slots", "2", "--apply")
            self.assertEqual(launch.call_args.args[0][1], "bootstrap")
        settings = plistlib.loads(plist.read_bytes())["EnvironmentVariables"]
        self.assertEqual(settings["PROJECT_KIT_CACHE_ROOT"], str(root))
        self.assertEqual(settings["BUILDS_ROOT"], "/builds")
        helper = directory / "runner_capacity.py"
        self.assertEqual(helper.read_bytes(), Path(ci_setup.__file__).with_name("runner_capacity.py").read_bytes())
        self.assertEqual(helper.stat().st_mode & 0o777, 0o500)
        hook = Path(settings["ACTIONS_RUNNER_HOOK_JOB_STARTED"])
        hook.write_text(hook.read_text().replace("/usr/bin/id -un", "echo runner-ci")
                       .replace("/usr/bin/python3 -I", "echo"))
        event = directory / "event.json"
        ref = "refs/heads/main"

        def job(visibility="private", trigger="alice", actor="alice"):
            event.write_text(json.dumps({"repository": {"visibility": visibility}}))
            env = dict(GITHUB_EVENT_PATH=str(event), GITHUB_EVENT_NAME="push", GITHUB_REF=ref, GITHUB_ACTOR=actor,
                       GITHUB_TRIGGERING_ACTOR=trigger, GITHUB_REPOSITORY="org/notes",
                       GITHUB_WORKFLOW_REF=f"org/notes/.github/workflows/ci.yml@{ref}")
            return subprocess.run(["/bin/bash", hook], env=env, capture_output=True, text=True)

        self.assertEqual(job().stdout.strip(), f"{helper} reserve --slots 2")
        for event_args in [dict(trigger="other"), dict(actor="other"), dict(visibility="public")]:
            result = job(**event_args)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("reserve", result.stdout)
        root.rmdir()
        self.assertIn("Missing Swift cache", job().stderr)

    @patch("runner_setup.subprocess.run")
    def test_apply_never_replaces_site_hooks_or_installs_from_a_job(self, launch):
        root, _ = self.registration()
        options = ("runner", "org/notes", "--runner", "tart-public", "--apply")
        with patch.dict(os.environ, GITHUB_ACTIONS="true"), self.assertRaisesRegex(SystemExit, "outside GitHub"):
            self.invoke(*options)
        with self.assertRaisesRegex(SystemExit, "existing writable cache"):
            self.invoke(*options, "--cache-root", str(self.home / "disconnected"))
        hook = root / "runner-ci-guard.sh"
        hook.write_text("verify_external_volume")
        with self.assertRaisesRegex(SystemExit, "Preserve"):
            self.invoke(*options)
        self.assertEqual(hook.read_text(), "verify_external_volume")
        launch.assert_not_called()
