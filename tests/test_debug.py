import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from debug import debug_identity


class SigningIdentityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name)
        environment = patch.dict(os.environ, {"XDG_CONFIG_HOME": directory.name}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        security = patch("debug.output")
        self.security = security.start()
        self.addCleanup(security.stop)
        self.development = "A" * 40
        self.distribution = "B" * 40
        self.security.return_value = (
            f'  1) {self.distribution} "Developer ID Application: Example (TEAM)"\n'
            f'  2) {self.development} "Apple Development: Example (ONE)"\n'
        )

    def test_selects_only_development_identities_and_rejects_misconfiguration(self):
        self.assertEqual(debug_identity("APP"), self.development)
        for invalid in (self.distribution, "Example", "C" * 40):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(SystemExit, "APP_CODE_SIGN_IDENTITY"):
                os.environ["APP_CODE_SIGN_IDENTITY"] = invalid
                debug_identity("APP")

    def test_never_guesses_between_certificates_and_honours_overrides(self):
        second = "C" * 40
        self.security.return_value += f'  3) {second} "Apple Development: Example (TWO)"\n'
        with self.assertRaisesRegex(SystemExit, "APP_CODE_SIGN_IDENTITY"):
            debug_identity("APP")
        for directory, identity, expected in (
            ("macos-release", self.development, self.development),
            ("project-kit", second.lower(), second),
            ("app", "Apple Development: Example (ONE)", self.development),
        ):
            path = self.config / directory / "debug-signing-identity"
            path.parent.mkdir()
            path.write_text(identity + "\n")
            self.assertEqual(debug_identity("APP"), expected)
        os.environ["APP_CODE_SIGN_IDENTITY"] = second
        self.assertEqual(debug_identity("APP"), second)

    def test_ci_and_explicit_adhoc_do_not_access_the_keychain(self):
        for env in ({"CI": "true"}, {"APP_CODE_SIGN_IDENTITY": "-"}):
            with patch.dict(os.environ, env):
                self.assertEqual(debug_identity("APP"), "-")
        self.security.assert_not_called()

    def test_no_development_certificate_warns_before_adhoc_signing(self):
        self.security.return_value = f'1) {self.distribution} "Developer ID Application: Example"'
        with patch("sys.stderr") as stderr:
            self.assertEqual(debug_identity("APP"), "-")
            self.assertIn("ad hoc", stderr.write.call_args_list[0].args[0])
