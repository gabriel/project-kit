from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "project-kit"
CONFIG = """
name = "Sample"
prefix = "SAMPLE"
bundle_id = "org.example.Sample"
repo = "org/sample"
domain = "https://downloads.example.org"
bucket = "updates"
identity = "Developer ID Application: Example"
public_key = "test-key"
account = "sample"
credentials_dir = "~/Release"
marker = "sample-enabled"
setup = ["make", "setup"]
build = ["make", "app"]
version = "1.2.3"
"""


class CommandTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="release checkout ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {"HOME": str(self.root), "PATH": str(self.root), "CI": "true"}
        self.config = self.root / "release.toml"
        self.config.write_text(CONFIG)

    def invoke(self, *args):
        return subprocess.run([sys.executable, CLI, *args], cwd=self.root, env=self.env,
                              text=True, capture_output=True, timeout=10)

    def test_global_command_works_outside_a_project_via_a_symlink(self):
        self.config.unlink()
        link = self.root / "project-kit"
        link.symlink_to(CLI)
        version = CLI.with_name("VERSION").read_text().strip()
        self.assertRegex(version, r"^[0-9]+\.[0-9]+\.[0-9]+$")
        result = subprocess.run([sys.executable, link, "--version"], cwd=self.root, env=self.env,
                                text=True, capture_output=True, check=True)
        self.assertEqual(result.stdout, f"project-kit {version}\n")
        help_text = self.invoke().stdout
        self.assertIn("project-kit new apple", help_text)
        self.assertNotIn("project-kit new mac-ios", help_text)
        self.assertIn("release.toml", self.invoke("beta").stderr)
        self.assertFalse((self.root / "dist").exists())

    def test_distribution_settings_are_for_this_checkout(self):
        result = self.invoke("distribution-env")
        self.assertEqual(result.returncode, 0, result.stderr)
        settings = dict(line.split("=", 1) for line in result.stdout.splitlines())
        self.assertEqual(settings["SAMPLE_SPARKLE_FEED_URL"], "https://downloads.example.org/appcast.xml")
        self.assertEqual(settings["SAMPLE_SPARKLE_PUBLIC_ED_KEY"], "test-key")
        self.assertEqual(settings["SAMPLE_VERSION"], "1.2.3")
        self.assertEqual(self.invoke("debug-identity").stdout, "-\n")

    def test_legacy_entry_point_preserves_the_callers_checkout(self):
        result = subprocess.run([sys.executable, CLI.with_name("macos-release"), "distribution-env"],
                                cwd=self.root, env=self.env, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout, self.invoke("distribution-env").stdout)

    def test_ci_can_choose_adhoc_for_debug_only(self):
        self.config.write_text(CONFIG + 'workflow = "rolling"\n')
        self.env["SAMPLE_CODE_SIGN_IDENTITY"] = "-"
        debug = self.invoke("debug-identity")
        self.assertEqual(debug.returncode, 0, debug.stderr)
        self.assertEqual(debug.stdout, "-\n")
        release = self.invoke("distribution-env")
        self.assertNotEqual(release.returncode, 0)
        self.assertIn("Developer ID", release.stderr)

    def test_wrong_workflow_or_partial_arguments_stop_before_any_external_commands(self):
        for args, diagnostic in (
            (("beta", "1.2.3-beta.1"), "Specify a version"),
            (("release", "1.2.3-beta.1", "2"), "same channel"),
            (("publish",), "Specify a version"),
            (("verify-download", "../1.2.3"), "Use X.Y.Z"),
            (("verify-download", "1.2.3"), "Missing prepared release"),
            (("staging",), "signed feed workflow"),
        ):
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(diagnostic, result.stderr)
        self.config.write_text(CONFIG + 'workflow = "rolling"\n')
        for args, diagnostic in (
            (("publish", "beta", "3"), "prepared beta"),
            (("verify-download", "1.2.3"), "requires the signed workflow"),
            (("beta", "1.2.3-beta.1", "3"), "without arguments"),
        ):
            result = self.invoke(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(diagnostic, result.stderr)

    def test_release_credentials_are_checked_without_building_or_publishing(self):
        tools = self.root / "SourcePackages/artifacts/sparkle/Sparkle/bin"
        tools.mkdir(parents=True)
        self.env["SAMPLE_DERIVED_DATA"] = str(self.root)
        for binary, expected, response in (
            (self.root / "xcrun", "notarytool history", "{}"),
            (tools / "generate_keys", "--account sample -p", "test-key"),
            (self.root / "codesign", "--", ""),
        ):
            binary.write_text(f'#!/bin/sh\ncase "$*" in\n  "{expected}"*) echo "{response}" ;;\n  *) exit 1 ;;\nesac\n')
            binary.chmod(0o755)
        result = self.invoke("check-release-credentials")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Verified", result.stdout)
        self.assertFalse((self.root / "dist").exists())

    def test_app_path_is_shared_but_data_identity_is_per_checkout(self):
        self.config.write_text('name = "Sketch Pad"\nprefix = "PAD"\nbundle_id = "org.example.Sketch"\n')
        result = self.invoke("debug-app", "path")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.root / "Library/Developer/Sketch Pad/Debug/Sketch Pad.app"))
        first = self.invoke("debug-app", "data-id")
        self.assertRegex(first.stdout.strip(), r"^org\.example\.Sketch\.debug\.[a-f0-9]{8}$")
        self.root = self.root / "second checkout"
        self.root.mkdir()
        (self.root / "release.toml").write_text(self.config.read_text())
        self.assertEqual(self.invoke("debug-app", "path").stdout, result.stdout)
        self.assertNotEqual(first.stdout, self.invoke("debug-app", "data-id").stdout)

    def test_app_commands_reject_unsafe_inputs_without_launching(self):
        for args, reason in (
            (("--bundle-id", "org.example.Sample", "quit"), "distinct"),
            (("smoke", "--ready-file", "../another-file"), "relative"),
            (("test", "Sample.app"), "Supply a command"),
        ):
            result = self.invoke("debug-app", *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(reason, result.stderr)
        self.config.write_text(CONFIG.replace('name = "Sample"', 'name = "../Applications"'))
        self.assertIn("Invalid app filename", self.invoke("debug-app", "open").stderr)
