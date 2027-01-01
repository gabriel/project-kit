"""Public checks must never retry release writes or accept a different build."""

from contextlib import ExitStack, chdir
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from project import sha256
from signed import SignedRelease
from storage import publish_update, verify_update
from support import SAMPLE


class PublicDownloadTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(chdir(stack.enter_context(tempfile.TemporaryDirectory())))
        stack.enter_context(patch.dict(os.environ, {"EXAMPLE_DEPLOY_SITE": "1"}, clear=True))
        self.delay = stack.enter_context(patch("storage.time.sleep"))
        self.deploy = stack.enter_context(patch("storage.run"))
        self.r2 = stack.enter_context(patch("storage.wrangler", side_effect=self.wrangler))
        self.version = "1.2.3-beta.1"
        self.directory = Path("dist/releases") / self.version
        self.directory.mkdir(parents=True)
        self.image = self.directory / f"Example-{self.version}.dmg"
        self.image.write_bytes(b"signed")
        self.url = f"{SAMPLE.updates}/{self.image.name}"
        self.sums = self.directory / "SHA256SUMS.txt"
        self.sums.write_text(f"{sha256(self.image)}  {self.image.name}\n")
        self.feed = self.directory / "appcast.xml"
        self.feed.write_text(f"""<rss xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
          <channel><sparkle:bundleIdentifier>{SAMPLE.bundle_id}</sparkle:bundleIdentifier>
          <item><sparkle:version>4</sparkle:version><sparkle:channel>beta</sparkle:channel>
          <sparkle:shortVersionString>{self.version}</sparkle:shortVersionString>
          <enclosure url="{self.url}" length="6" sparkle:edSignature="signature" /></item></channel></rss>""")
        self.request = stack.enter_context(patch("storage.download", side_effect=self.download))
        self.installer = stack.enter_context(patch("storage.output", side_effect=self.curl))

    def wrangler(self, *args):
        if "get" in args:
            Path("received.dmg").write_bytes(self.image.read_bytes())

    def download(self, url, destination):
        self.assertEqual(url, SAMPLE.feed)
        destination.write_bytes(self.feed.read_bytes())
        return "200"

    def curl(self, *args):
        self.assertEqual(args[0], "curl")
        self.assertEqual(args[-1], SAMPLE.domain + "/download/beta")
        args[args.index("-o") + 1].write_bytes(self.image.read_bytes())
        return self.url

    def test_new_worker_can_take_time_to_serve_the_first_feed(self):
        def propagating(url, destination):
            if self.request.call_count < 3:
                destination.write_bytes(b"error code: 1042")
                return "404"
            return self.download(url, destination)

        self.request.side_effect = propagating
        guard = Mock()
        publish_update(SAMPLE, self.image, self.feed, Path("."), guard=guard, redirect=SAMPLE.domain + "/download/beta")
        self.assertEqual(self.request.call_count, 3)
        self.assertEqual(self.delay.call_count, 2)
        self.assertEqual(guard.call_count, 2)
        self.assertEqual([call.args[2] for call in self.r2.call_args_list], ["put", "get", "put"])
        self.deploy.assert_called_once_with("npm", "run", "deploy", cwd="website")
        self.installer.assert_called_once()

    def test_missing_feed_is_only_retried_after_a_deployment_and_has_a_limit(self):
        for deployed, code, retries in [(False, "404", 0), (True, "404", 5), (True, "403", 0)]:
            with self.subTest(deployed=deployed, code=code):
                self.delay.reset_mock()
                self.request.side_effect = lambda *_: code
                with self.assertRaisesRegex(SystemExit, "HTTP " + code):
                    verify_update(SAMPLE, self.image, self.feed, Path("."), deployed=deployed)
                self.assertEqual(self.delay.call_count, retries)
        self.installer.assert_not_called()

    def test_different_feed_is_not_treated_as_a_missing_route(self):
        Path("current.xml").write_bytes(b"different")
        self.request.side_effect = lambda *_: "200"
        with self.assertRaisesRegex(SystemExit, "Public feed does not match"):
            verify_update(SAMPLE, self.image, self.feed, Path("."), deployed=True)
        self.delay.assert_not_called()
        self.installer.assert_not_called()

    def test_read_only_check_uses_a_disposable_directory_and_the_live_beta_redirect(self):
        SignedRelease(SAMPLE).verify_download(self.version)
        self.assertFalse(self.request.call_args.args[1].parent.exists())
        self.installer.assert_called_once()
        self.r2.assert_not_called()
        self.deploy.assert_not_called()

    def test_recheck_rejects_an_unexpected_redirect_or_different_bytes(self):
        for url, data in [(SAMPLE.domain + "/wrong", self.image.read_bytes()), (self.url, b"wrong")]:
            def curl(*args):
                args[args.index("-o") + 1].write_bytes(data)
                return url

            self.installer.side_effect = curl
            with self.assertRaisesRegex(SystemExit, "public download does not match"):
                SignedRelease(SAMPLE).verify_download(self.version)
        self.r2.assert_not_called()
        self.deploy.assert_not_called()

    def test_local_damage_is_reported_before_downloading(self):
        self.image.write_bytes(b"bad")
        with self.assertRaisesRegex(SystemExit, "Checksum mismatch"):
            SignedRelease(SAMPLE).verify_download(self.version)
        self.request.assert_not_called()
