"""Exercise the composite action's storage policy without a GitHub runner."""

import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "swift-cache/prepare.py"
spec = importlib.util.spec_from_file_location("cache_setup", SCRIPT)
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)


class CacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="runner storage ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = dict(HOME=str(self.root), GITHUB_WORKSPACE=str(self.root / "checkout"),
                        RUNNER_NAME="notes-1", GITHUB_JOB="ci", GITHUB_REPOSITORY="team/notes",
                        HOST="self-hosted", VISIBILITY="public", RUNNER_TEMP=str(self.root / "tmp"),
                        PROJECT_KIT_CACHE_ROOT=str(self.root / "shared downloads"),
                        BUILDS_ROOT=str(self.root / "external builds"))

    def prepare(self, version="toolchain", **changes):
        return cache.storage({**self.env, **changes}, version)

    def test_reuse_downloads_and_compiler_entries_but_isolate_mutable_worktrees(self):
        paths = self.prepare()
        output = paths["PROJECT_KIT_BUILD_DIR"]
        self.assertTrue(output.is_relative_to(Path(self.env["BUILDS_ROOT"]) / "Machine/ProjectKit/worktrees"))
        marker = output / ".active"
        self.assertTrue(marker.is_file())
        os.utime(marker, (1, 1))
        self.assertEqual(paths, self.prepare())
        self.assertGreater(marker.stat().st_mtime, 1)
        for change in (dict(GITHUB_REPOSITORY="team/other"), dict(RUNNER_NAME="notes-2"),
                       dict(GITHUB_JOB="ui"), dict(GITHUB_WORKSPACE=str(self.root / "other"))):
            other = self.prepare(**change)
            self.assertEqual(paths["SWIFTDEPOT_CACHE"], other["SWIFTDEPOT_CACHE"])
            self.assertEqual(paths["PROJECT_KIT_XCODE_CACHE"], other["PROJECT_KIT_XCODE_CACHE"])
            self.assertNotEqual(output, other["PROJECT_KIT_BUILD_DIR"])
        upgraded = self.prepare("new")
        self.assertEqual(paths["SWIFTDEPOT_CACHE"], upgraded["SWIFTDEPOT_CACHE"])
        self.assertNotEqual(paths["PROJECT_KIT_XCODE_CACHE"], upgraded["PROJECT_KIT_XCODE_CACHE"])
        self.assertNotEqual(output, upgraded["PROJECT_KIT_BUILD_DIR"])

    def test_no_vm_or_private_state_on_a_hosted_job(self):
        public = self.prepare()
        private = self.prepare(VISIBILITY="private")
        for name in ("SWIFTDEPOT_CACHE", "PROJECT_KIT_XCODE_CACHE"):
            self.assertNotEqual(public[name], private[name])
        hosted = self.prepare(HOST="github-hosted")
        for path in hosted.values():
            self.assertTrue(path.is_relative_to(self.root / "tmp"))
            self.assertTrue(path.is_dir())
        self.assertFalse(hosted["PROJECT_KIT_BUILD_DIR"].is_relative_to(hosted["SWIFTDEPOT_CACHE"]))

    def test_invalid_pool_and_unsafe_paths_fail_before_writing(self):
        for change in (dict(HOST="unknown"), dict(VISIBILITY="unknown"), dict(BUILDS_ROOT="relative"),
                       dict(PROJECT_KIT_CACHE_ROOT=self.env["GITHUB_WORKSPACE"]),
                       dict(BUILDS_ROOT=str(self.root / "new\nEVIL=1"))):
            with self.subTest(change=change), self.assertRaises(SystemExit):
                self.prepare(**change)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_system_python_exports_to_github_files_and_respects_selected_xcode(self):
        env_file, out = self.root / "env", self.root / "outputs"
        dev = self.root / "fake Xcode"
        env = dict(self.env, GITHUB_ENV=str(env_file), GITHUB_OUTPUT=str(out), DEVELOPER_DIR=str(dev))
        with patch.dict(os.environ, env, clear=True), patch.object(cache.os, "umask"), \
                patch.object(cache.subprocess, "run") as swift, \
                patch.object(cache.subprocess, "check_output", return_value="Xcode 27\nBuild version ABC") as xcode:
            for compiler in ("Apple Swift version 6.2.1", "unknown"):
                swift.return_value = subprocess.CompletedProcess([], 0, compiler)
                with self.assertRaisesRegex(SystemExit, "6.3"):
                    cache.main()
                self.assertFalse(env_file.exists())
                xcode.assert_not_called()
            swift.return_value = subprocess.CompletedProcess([], 0, "Apple Swift version 6.10.1")
            cache.main()
        values = dict(line.split("=", 1) for line in env_file.read_text().splitlines())
        outputs = dict(line.split("=", 1) for line in out.read_text().splitlines())
        self.assertEqual(values["DEVELOPER_DIR"], str(dev))
        self.assertEqual(values["SWIFTDEPOT_CACHE"], outputs["depot"])
        self.assertIn(outputs["toolchain"], values["PROJECT_KIT_XCODE_CACHE"])

    def test_command_line_tools_do_not_hide_a_compatible_full_xcode(self):
        developer = self.root / "Xcode.app/Contents/Developer"
        replies = ["/Library/Developer/CommandLineTools", subprocess.CalledProcessError(1, "xcodebuild"),
                   "Xcode 27\nBuild version ABC"]
        with patch.dict(os.environ, {}, clear=True), patch.object(Path, "glob", return_value=[developer]), \
                patch.object(cache.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "Swift version 6.3")), \
                patch.object(cache.subprocess, "check_output", side_effect=replies):
            self.assertEqual(cache.toolchain()[0], developer)
