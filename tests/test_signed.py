from contextlib import ExitStack, chdir
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from argparse import Namespace
import signed
from signed import SPARKLE, SignedRelease
from support import SAMPLE


class AppcastTests(unittest.TestCase):
    def setUp(self):
        self.release = SignedRelease(SAMPLE)
        self.channel = ET.Element("channel")
        self.bundle = ET.SubElement(self.channel, SPARKLE + "bundleIdentifier")
        self.bundle.text = SAMPLE.bundle_id

    def add(self, build, version, channel=None):
        item = ET.SubElement(self.channel, "item")
        ET.SubElement(item, SPARKLE + "version").text = str(build)
        ET.SubElement(item, SPARKLE + "shortVersionString").text = version
        if channel:
            ET.SubElement(item, SPARKLE + "channel").text = channel
        enclosure = ET.SubElement(item, "enclosure", length="240",
                                  url=f"https://example.org/updates/Example-{version}.dmg")
        enclosure.set(SPARKLE + "edSignature", "signature")
        return enclosure

    def test_untagged_release_and_tagged_beta_share_a_feed(self):
        self.add(3, "0.1.0")
        self.add(2, "0.1.0-beta.1", "beta")
        self.assertEqual(self.release.parse_channel(self.channel), {
            3: ("0.1.0", 240, "signature"), 2: ("0.1.0-beta.1", 240, "signature"),
        })

    def test_beta_must_never_appear_on_release(self):
        self.add(2, "0.1.0-beta.1")
        with self.assertRaisesRegex(SystemExit, "channel"):
            self.release.parse_channel(self.channel)

    def test_will_not_overwrite_a_build(self):
        self.add(2, "0.1.0-beta.1", "beta")
        self.add(2, "0.1.0")
        with self.assertRaisesRegex(SystemExit, "version"):
            self.release.parse_channel(self.channel)

    def test_wrong_app_or_download_origin_is_rejected(self):
        enclosure = self.add(3, "0.1.0")
        self.bundle.text = "test.other"
        with self.assertRaisesRegex(SystemExit, "bundle identifier"):
            self.release.parse_channel(self.channel)
        self.bundle.text = SAMPLE.bundle_id
        enclosure.set("url", "https://other.org/Example-0.1.0.dmg")
        with self.assertRaisesRegex(SystemExit, "download URL"):
            self.release.parse_channel(self.channel)


class CredentialsTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.release = SignedRelease(SAMPLE)
        self.directory = self.home / "Library/Application Support/Release"
        self.directory.mkdir(parents=True)
        self.keychain = self.directory / "signing.keychain-db"
        stack.enter_context(patch.dict(os.environ, {"HOME": str(self.home), "EXAMPLE_DERIVED_DATA": "/tmp/derived"}, clear=True))
        self.helper = stack.enter_context(patch("apple.keychain"))
        self.output = stack.enter_context(patch("apple.output"))

    def test_another_apps_marker_does_not_select_this_app(self):
        (self.directory / "enabled").touch()
        os.environ["EXAMPLE_SIGNING_KEYCHAIN"] = "/legacy"
        self.assertEqual(self.release.signing_options(), ["--keychain", "/legacy"])
        self.release.notary("history")
        self.assertNotIn("--keychain", self.output.call_args.args)
        self.assertIsNone(SAMPLE.credentials())

    def test_enable_selects_only_a_successfully_verified_keychain(self):
        with patch.object(self.release, "check_credentials", side_effect=RuntimeError("failed")):
            with self.assertRaisesRegex(RuntimeError, "failed"):
                self.release.enable_credentials()
        self.assertIsNone(SAMPLE.credentials())
        self.assertNotIn("EXAMPLE_RELEASE_CREDENTIALS_DIR", os.environ)
        with patch.object(self.release, "check_credentials",
                          side_effect=lambda: self.assertEqual(SAMPLE.credentials(), self.directory)):
            self.release.enable_credentials()
            self.release.enable_credentials()
        self.assertNotIn("EXAMPLE_RELEASE_CREDENTIALS_DIR", os.environ)
        self.assertEqual(SAMPLE.credentials(), self.directory)
        self.assertEqual((self.directory / "example-enabled").stat().st_mode & 0o777, 0o600)

    def test_dedicated_keychain_is_reopened_for_apple_operations(self):
        (self.directory / "example-enabled").touch()
        os.environ["EXAMPLE_SIGNING_KEYCHAIN"] = "/legacy"
        self.assertEqual(self.release.signing_options(), ["--keychain", self.keychain])
        for action in ["history", "submit", "wait"]:
            self.release.notary(action)
            self.output.assert_called_with("xcrun", "notarytool", action, "--keychain-profile", "REL",
                                           "--keychain", self.keychain, "--output-format", "json")
        self.assertEqual(self.helper.call_count, 4)
        self.helper.assert_called_with("unlock", self.directory)

    def test_explicit_configuration_never_falls_back_to_login(self):
        os.environ["EXAMPLE_RELEASE_CREDENTIALS_DIR"] = "relative"
        with self.assertRaisesRegex(SystemExit, "absolute"):
            self.release.signing_options()
        os.environ["EXAMPLE_RELEASE_CREDENTIALS_DIR"] = "/missing"
        self.helper.side_effect = OSError("locked")
        with self.assertRaisesRegex(OSError, "locked"):
            self.release.check_sparkle()
        self.output.assert_not_called()

    def test_sparkle_uses_example_account_and_checks_published_key(self):
        os.environ["EXAMPLE_RELEASE_CREDENTIALS_DIR"] = str(self.directory)
        self.output.return_value = "test-signature"
        with patch("apple.subprocess.Popen") as popen:
            key = popen.return_value.__enter__.return_value
            key.wait.return_value = 0
            self.release.check_sparkle()
            self.assertEqual(popen.call_args.args[0], [
                "/usr/bin/security", "find-generic-password", "-a", "example",
                "-s", "https://sparkle-project.org", "-w", self.keychain,
            ])
            self.output.assert_called_with(SAMPLE.tools / "sign_update", "--ed-key-file", "-",
                                           "-p", "release.toml", stdin=key.stdout)
        self.helper.assert_called_with("verify-sparkle", SAMPLE.public_key, "test-signature", "release.toml")


class BetaTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(chdir(stack.enter_context(tempfile.TemporaryDirectory())))
        Path("Cargo.toml").write_text('[package]\nversion = "0.1.0"\n')
        self.release = SignedRelease(SAMPLE)
        self.old = {2: ("0.1.0-beta.1", 42, "old")}
        self.version = "0.1.0-beta.2"
        self.commit = "a" * 40
        stack.enter_context(patch("signed.check_website"))
        self.commands = stack.enter_context(patch("signed.run"))
        self.output = stack.enter_context(patch("signed.output", side_effect=self.command))
        stack.enter_context(patch.object(self.release, "check_credentials"))
        stack.enter_context(patch.object(self.release, "check_sparkle"))
        self.current_feed = stack.enter_context(patch.object(self.release, "current_feed", return_value=self.old))
        self.prepare = stack.enter_context(patch.object(self.release, "prepare", side_effect=self.stage))
        self.verify = stack.enter_context(patch.object(self.release, "verify_image"))
        self.feed = stack.enter_context(patch.object(self.release, "read_feed", return_value={
            **self.old, 3: (self.version, 3, "new"),
        }))
        self.sparkle = stack.enter_context(patch.object(self.release, "sparkle"))
        self.publish = stack.enter_context(patch.object(self.release, "publish"))

    def command(self, *args):
        return {
            ("uname", "-m"): "arm64",
            ("git", "status", "--porcelain"): "",
            ("git", "rev-parse", "HEAD"): self.commit,
            ("git", "ls-remote", "origin", "refs/heads/main"): self.commit,
            ("gh", "api", f"repos/{SAMPLE.repo}", "--jq", ".permissions.push"): "true",
            ("gh", "api", "--paginate", f"repos/{SAMPLE.repo}/releases?per_page=100",
             "--jq", ".[].tag_name"): "v0.1.0-beta.1",
            ("git", "ls-remote", "origin", f"refs/tags/v{self.version}"): "",
        }[args]

    def stage(self, directory, image, notes, version, build, channel, previous):
        image.write_bytes(b"dmg")
        (directory / "SHA256SUMS.txt").write_text(f"{signed.sha256(image)}  {image.name}\n")

    def invoke(self, action, version=None, build=None):
        self.release.execute(Namespace(action=action, version=version, build=int(build) if build else None))

    def test_beta_sequence_and_shared_build_numbers(self):
        self.assertEqual(self.release.next_beta({}), ("0.1.0-beta.1", 2))
        self.assertEqual(self.release.next_beta(self.old), (self.version, 3))
        self.old[4] = ("0.1.0", 42, "stable")
        self.assertEqual(self.release.next_beta(self.old), ("0.1.1-beta.1", 5))
        work = Path("dist/releases/0.1.1-beta.9/work")
        work.mkdir(parents=True)
        (work / "source.json").write_text(json.dumps({"version": "0.1.1-beta.9", "build": 18}))
        self.assertEqual(self.release.next_beta(self.old), ("0.1.1-beta.10", 19))

    def test_beta_publishes_verified_bytes_and_keeps_notes_for_retry(self):
        self.invoke("beta")
        directory = Path("dist/releases") / self.version
        image = directory / f"Example-{self.version}.dmg"
        notes = directory / "work/notes.md"
        self.assertIn(f"compare/v0.1.0-beta.1...{self.commit}", notes.read_text())
        self.commands.assert_any_call("make", "setup")
        self.verify.assert_called_once_with(image, self.version, 3, "beta")
        self.sparkle.assert_called_once_with("sign_update", "--verify", image, "new")
        self.publish.assert_called_once_with(directory, image, notes, self.version, "beta", self.commit,
                                             self.prepare.call_args.args[-1])
        self.invoke("publish", self.version, "3")
        self.prepare.assert_called_once()
        self.assertEqual(self.publish.call_count, 2)
        self.assertEqual(self.publish.call_args.args[2], notes)

    def test_explicit_beta_prepares_only_with_committed_notes(self):
        notes = Path(f"docs/releases/{self.version}.md")
        notes.parent.mkdir(parents=True)
        notes.write_text("Release highlights")
        self.invoke("beta", self.version, "3")
        self.assertEqual(self.prepare.call_args.args[2], notes)
        self.publish.assert_not_called()

    @patch.dict(os.environ, {}, clear=True)
    def test_trial_extends_only_a_local_feed_and_cannot_publish(self):
        previous = Path("appcast.xml")
        previous.write_bytes(b"local signed bytes")
        args = Namespace(action="trial-release", version=self.version, build=3, previous=previous)
        self.feed.side_effect = [self.old, self.feed.return_value]
        self.release.execute(args)
        self.assertEqual(self.prepare.call_args.args[0], Path("dist/trials") / self.version)
        self.assertFalse(Path("dist/releases").exists())
        self.current_feed.assert_not_called()
        self.publish.assert_not_called()
        self.assertTrue(all(call.args[0] in ("uname", "git") and "ls-remote" not in call.args
                            for call in self.output.call_args_list))
        self.feed.side_effect = [self.old]
        previous.write_bytes(b"different feed")
        with self.assertRaisesRegex(SystemExit, "already been prepared"):
            self.release.execute(args)

    @patch.dict(os.environ, {}, clear=True)
    def test_trial_never_relaxes_normal_main_requirement(self):
        self.output.side_effect = lambda *args: "other" if "ls-remote" in args else self.command(*args)
        self.feed.return_value = {3: (self.version, 3, "new")}
        self.release.execute(Namespace(action="trial-release", version=self.version, build=3, previous=None))
        self.assertTrue((Path("dist/trials") / self.version / "work/source.json").is_file())
        for action in ("publish", "beta"):
            with self.assertRaisesRegex(SystemExit, "origin/main"):
                self.invoke(action, self.version, 3)
        self.publish.assert_not_called()

    @patch.dict(os.environ, {"GITHUB_ACTIONS": "true"})
    def test_trial_requires_local_release_host(self):
        with self.assertRaisesRegex(SystemExit, "outside Actions"):
            self.release.execute(Namespace(action="trial-release", version=self.version, build=3, previous=None))
        self.prepare.assert_not_called()

    def test_partial_arguments_never_trigger_publication(self):
        for args in [("beta", self.version), ("publish",), ("release",), ("beta", "0.1.0", "3")]:
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.invoke(*args)
        self.prepare.assert_not_called()
        self.publish.assert_not_called()

    def test_github_release_without_feed_stops_before_build(self):
        self.old.clear()
        with self.assertRaisesRegex(SystemExit, "missing from the feed"):
            self.invoke("beta")
        self.prepare.assert_not_called()
        self.publish.assert_not_called()

    def test_reserved_tag_stops_before_build(self):
        self.output.side_effect = lambda *args: "taken" if args[-1].startswith("refs/tags/") else self.command(*args)
        with self.assertRaisesRegex(SystemExit, "already reserved"):
            self.invoke("beta")
        self.prepare.assert_not_called()
        self.publish.assert_not_called()

    def test_signed_feed_must_match_the_original_bytes(self):
        previous = Path("previous.xml")
        previous.write_bytes(b"original")
        self.current_feed.side_effect = lambda path: path.write_bytes(b"changed")
        with self.assertRaisesRegex(SystemExit, "Feed changed"):
            self.release.check_feed_unchanged(previous, Path("current.xml"))

    def test_feed_history_failure_stops_before_publication(self):
        del self.feed.return_value[2]
        with self.assertRaisesRegex(SystemExit, "Feed history changed"):
            self.invoke("beta")
        self.publish.assert_not_called()

    def test_main_must_still_match_after_build(self):
        with patch("signed.release_commit", side_effect=[self.commit, "b" * 40]):
            with self.assertRaisesRegex(SystemExit, "Checkout changed"):
                self.invoke("beta")
        self.publish.assert_not_called()
