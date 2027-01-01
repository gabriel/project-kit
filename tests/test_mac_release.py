"""Adopt a starter or custom app without accessing Apple, GitHub or Cloudflare."""

from contextlib import ExitStack, chdir
from dataclasses import replace
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from project import Project
from signed import SignedRelease
from support import SAMPLE
import xcode_release

CLI = Path(__file__).resolve().parents[1] / "project-kit"
ARGS = ["add", "mac-release", "--bundle-id", "org.example.Notes", "--repo", "org/Notes",
        "--identity", "Developer ID Application: Developer (1234567890)", "--domain", "https://notes.example.org",
        "--public-key", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="]


class MacReleaseSetupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="signed Mac ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "Notes"
        subprocess.run([sys.executable, CLI, "new", "mac", self.root, "--bundle-id", "org.example.Notes"],
                       check=True, capture_output=True)
        self.config = self.root / "release.toml"
        self.lock = self.root / xcode_release.package_lock("Notes")
        self.app = self.root / "App/App.swift"
        self.old = self.app.read_bytes()

    def invoke(self, *args, ok=True):
        result = subprocess.run([sys.executable, CLI, *ARGS, *args], cwd=self.root,
                                capture_output=True, text=True, timeout=20,
                                env=dict(os.environ, MISE_TRUSTED_CONFIG_PATHS=str(self.root.resolve())))
        self.assertEqual(result.returncode == 0, ok, result.stderr or result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def spark(self, version="2.11.1"):
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text(json.dumps({"pins": [{"identity": "sparkle", "state": {"version": version}}]}))

    def test_starter_preview_install_and_no_overwrite(self):
        result = self.invoke("--starter", "--print")
        self.assertIn("website/wrangler.json", result.stdout)
        self.assertIn("NotesUpdateChannel", result.stdout)
        self.assertFalse(self.config.exists())
        self.assertEqual(self.app.read_bytes(), self.old)
        self.invoke("--starter")
        with chdir(self.root), patch.dict(os.environ, {}, clear=True):
            project = Project.load()
            self.assertTrue(project.xcodegen)
            self.assertEqual(project.base_version(), "1.0.0")
            self.assertEqual(project.account, "notes")
            self.assertEqual(project.marker, "notes-enabled")
            self.assertEqual(project.feed, "https://notes.example.org/appcast.xml")
            self.assertEqual(project.tools, Path(".build/distribution/SourcePackages/artifacts/sparkle/Sparkle/bin"))
            self.assertIn("NotesUpdateChannel", Path("App/Updates.swift").read_text())
            self.assertIn("UpdateCommands", self.app.read_text())
            self.assertIn("exactVersion: 2.11.1", Path("project.yml").read_text())
            self.assertFalse(Path("mise-tasks/beta").exists())
            for task in ("trial-release", "release", "publish", "verify-download", "check-release-credentials"):
                self.assertTrue(os.access(Path("mise-tasks") / task, os.X_OK))
            wrangler = json.loads(Path("website/wrangler.json").read_text())
            self.assertFalse(wrangler["workers_dev"])
            self.assertEqual(wrangler["routes"][0]["pattern"], "notes.example.org")
            self.assertEqual(wrangler["r2_buckets"][0]["bucket_name"], project.bucket)
        first = self.config.read_bytes()
        self.invoke("--starter", ok=False)
        self.assertEqual(self.config.read_bytes(), first)

    def test_preserves_existing_updater_and_uses_workers_dev_without_custom_route(self):
        self.spark()
        (self.root / "scripts/extra notices.sh").touch()
        self.invoke("--existing-updater", "--domain", "https://notes-dev.example.workers.dev",
                    "--resources", "scripts/extra notices.sh")
        project = Project.load(self.config)
        self.assertEqual(project.resources, ["bash", "--", "scripts/extra notices.sh"])
        self.assertEqual(self.app.read_bytes(), self.old)
        self.assertFalse((self.root / "App/Updates.swift").exists())
        site = json.loads((self.root / "website/wrangler.json").read_text())
        self.assertTrue(site["workers_dev"])
        self.assertFalse(site["preview_urls"])
        self.assertNotIn("routes", site)
        self.assertEqual(site["name"], "notes-dev")
        self.assertEqual(site["vars"], {"APP_NAME": "Notes", "ORIGIN": project.domain})

    def test_preserves_custom_source_and_requires_bundle_bound_sparkle(self):
        self.app.write_text("custom")
        self.invoke("--starter", ok=False)
        self.invoke("--existing-updater", ok=False)
        self.spark("2.10.2")
        self.assertIn("2.11", self.invoke("--existing-updater", ok=False).stderr)
        self.assertEqual(self.app.read_text(), "custom")
        self.assertFalse(self.config.exists())

    def test_invalid_inputs_fail_before_writing(self):
        for flag, value in (("--public-key", "too-short"), ("--identity", "-"),
                            ("--domain", "http://example.org"), ("--domain", "https://example.org/updates"),
                            ("--bucket", "../private"), ("--account", "other/key"),
                            ("--credentials-dir", str(self.root / "keys")), ("--resources", "../outside.sh")):
            with self.subTest(flag=flag, value=value):
                self.invoke("--starter", flag, value, ok=False)
                self.assertFalse(self.config.exists())
                self.assertEqual(self.app.read_bytes(), self.old)

    def test_collisions_and_symlinks_do_not_leave_partially_enabled_releases(self):
        existing = self.root / "App/Updates.swift"
        existing.write_text("custom")
        self.invoke("--starter", ok=False)
        self.assertFalse(self.config.exists())
        self.assertEqual(existing.read_text(), "custom")
        existing.unlink()
        (self.root / "mise-tasks").symlink_to(self.root.parent, target_is_directory=True)
        self.invoke("--starter", ok=False)
        self.assertFalse(self.config.exists())
        self.assertFalse((self.root.parent / "publish").exists())
        self.assertEqual(self.app.read_bytes(), self.old)


class XcodeReleaseTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(chdir(stack.enter_context(tempfile.TemporaryDirectory())))
        stack.enter_context(patch.dict(os.environ, {}, clear=True))
        self.project = replace(SAMPLE, xcodegen=True, setup=[], build=[], channel_key="ExampleUpdateChannel",
                               resources=["bash", "notices.sh"])
        self.app = Path("work/Example.app")
        self.info = self.app / "Contents/Info.plist"
        self.helper = self.app / "Contents/Frameworks/Sparkle.framework/Versions/Current/Autoupdate"
        self.helper.parent.mkdir(parents=True)
        self.helper.touch()
        self.original = dict(CFBundleIdentifier=SAMPLE.bundle_id, CFBundleExecutable=SAMPLE.name,
                             LSMinimumSystemVersion="15.0", CFBundleVersion="1", CFBundleShortVersionString="1.0.0")
        self.info.write_bytes(plistlib.dumps(self.original))

    def test_staging_pins_identity_and_signs_nested_code_first(self):
        lock = xcode_release.package_lock(self.project.name)
        lock.parent.mkdir(parents=True)
        lock.write_text("locked")
        license_file = self.project.tools.parent / "LICENSE"
        license_file.parent.mkdir(parents=True)
        license_file.write_text("license")
        calls = []
        with patch("xcode_release.run", side_effect=lambda *args: calls.append(args)), \
                patch("apple.run", side_effect=lambda *args: calls.append(args)):
            xcode_release.build_app(SignedRelease(self.project), self.app, "1.2.3-beta.4", 7, "beta")
        self.assertIn("-onlyUsePackageVersionsFromResolvedFile", calls[0])
        self.assertIn("CODE_SIGNING_ALLOWED=NO", calls[0])
        self.assertEqual(calls[2], ("bash", "notices.sh", self.app, self.project.derived_data / "SourcePackages"))
        signed = [args for args in calls if "--force" in args]
        self.assertEqual([args[-1].name for args in signed],
                         ["Downloader.xpc", "Installer.xpc", "Updater.app", "Autoupdate", "Sparkle.framework", "Example.app"])
        for command in signed:
            for option in ("--timestamp", "runtime", SAMPLE.identity):
                self.assertIn(option, command)
        values = plistlib.loads(self.info.read_bytes())
        self.assertEqual(values["CFBundleVersion"], "7")
        self.assertEqual(values["CFBundleShortVersionString"], "1.2.3-beta.4")
        self.assertEqual(values["ExampleUpdateChannel"], "beta")
        self.assertEqual(values["SUFeedURL"], SAMPLE.feed)
        self.assertEqual(values["SUPublicEDKey"], SAMPLE.public_key)
        for flag in ("SUEnableAutomaticChecks", "SUVerifyUpdateBeforeExtraction",
                     "SURequireSignedFeed", "SURequireFeedBundleIdentifier"):
            self.assertIs(values[flag], True)
        self.assertIs(values["SUAllowsPackageUpdates"], False)
        self.assertEqual((self.app / "Contents/Resources/Licenses/Package.resolved").read_text(), "locked")

    def test_no_relabeling_another_app_or_resigning_an_existing_distribution(self):
        for key, value in (("CFBundleIdentifier", "org.Wrong"), ("CFBundleExecutable", "Other"),
                           ("LSMinimumSystemVersion", "17.0"), ("SUFeedURL", "https://example.org")):
            with self.subTest(key=key):
                contents = plistlib.dumps(self.original | {key: value})
                self.info.write_bytes(contents)
                with self.assertRaises(SystemExit):
                    xcode_release.configure(self.project, self.app, "1.0.0", 2, "release")
                self.assertEqual(self.info.read_bytes(), contents)
        self.helper.unlink()
        with self.assertRaisesRegex(SystemExit, "Link Sparkle"):
            xcode_release.configure(self.project, self.app, "1.0.0", 2, "release")
