"""Developer ID, Sparkle, notarization and disk images shared by both release workflows."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from project import output, require, run

ROOT = Path(__file__).resolve().parent


def keychain(*args):
    run("swift", "-suppress-warnings", ROOT / "release-keychain.swift", *args)


class Signing:
    def __init__(self, project):
        self.project = project

    def unlock(self):
        directory = self.project.credentials()
        if not directory:
            return []
        keychain("unlock", directory)
        return ["--keychain", directory / "signing.keychain-db"]

    def signing_options(self):
        options = self.unlock()
        legacy = self.project.env("SIGNING_KEYCHAIN")
        return options or (["--keychain", legacy] if legacy else [])

    def notary(self, *args):
        return output("xcrun", "notarytool", *args, "--keychain-profile", self.project.notary_profile,
                      *self.unlock(), "--output-format", "json")

    def sparkle(self, tool, *args):
        options = self.unlock()
        binary = self.project.tools / tool
        if not options:
            return output(binary, "--account", self.project.account, *args)
        # Never store the private key in argv, environment, Python or a temporary file.
        with subprocess.Popen(["/usr/bin/security", "find-generic-password", "-a", self.project.account,
                               "-s", "https://sparkle-project.org", "-w", options[1]],
                              stdout=subprocess.PIPE) as key:
            result = output(binary, "--ed-key-file", "-", *args, stdin=key.stdout)
            require(key.wait() == 0, "Cannot read the existing Sparkle key.")
            return result

    def check_sparkle(self):
        if self.project.credentials():
            signature = self.sparkle("sign_update", "-p", "release.toml")
            keychain("verify-sparkle", self.project.public_key, signature, "release.toml")
        else:
            try:
                public = self.sparkle("generate_keys", "-p")
            except subprocess.CalledProcessError as error:
                raise SystemExit(f"{error.output}\nUnlock account '{self.project.account}' or restore the existing "
                                 f"{self.project.name} signing key. Do not generate a replacement.") from error
            require(public == self.project.public_key, "Sparkle key does not match the configured public key.")

    def check_credentials(self):
        self.notary("history")
        self.check_sparkle()
        with tempfile.TemporaryDirectory() as tmp:
            probe = shutil.copy("/usr/bin/true", Path(tmp) / "probe")
            run("codesign", "--force", "--sign", self.project.identity, "--timestamp=none",
                *self.signing_options(), probe)
            run("codesign", "--verify", "--strict", probe)
        print(f"Verified Apple notarization, {self.project.name} Sparkle and Developer ID signing.")

    def enable_credentials(self):
        """Select the app's dedicated keychain only after all three checks pass."""
        project = self.project
        directory = Path(project.credentials_dir).expanduser()
        require(directory.is_absolute() and not directory.resolve().is_relative_to(Path.cwd()),
                "Choose a dedicated credentials directory outside the checkout.")
        require(re.fullmatch(r"[a-zA-Z0-9_-]+", project.marker), "Invalid keychain marker.")
        key = f"{project.prefix}_RELEASE_CREDENTIALS_DIR"
        require(os.environ.get(key, str(directory)) == str(directory),
                f"Unset {key} to enable the configured credentials directory.")
        marker = directory / project.marker
        require(not marker.is_symlink(), "Refusing a keychain marker symlink.")
        previous = os.environ.get(key)
        os.environ[key] = str(directory)
        try:
            self.check_credentials()
        finally:
            if previous is None:
                del os.environ[key]
            else:
                os.environ[key] = previous
        if not marker.is_file():
            marker.touch(mode=0o600, exist_ok=False)
        print(f"Enabled {project.name} signing with {directory}.")

    def notarize(self, archive, target, receipt):
        if not receipt.exists():
            submitted = self.notary("submit", archive)
            receipt.write_text(submitted)
        submission = json.loads(receipt.read_text())["id"]
        print(f"Waiting for Apple to notarize {target.name} ({submission})")
        result = json.loads(self.notary("wait", submission))
        require(result["status"] == "Accepted", f"Apple returned {result['status']} for {submission}.")
        run("xcrun", "stapler", "staple", target)
        run("xcrun", "stapler", "validate", target)

    def make_image(self, app, image):
        require(not image.exists(), f"Update archive already exists at {image}.")
        identity = output("codesign", "-dvvv", app, stderr=subprocess.STDOUT)
        require("Authority=Developer ID Application:" in identity, "Distribution needs Developer ID signing.")
        run("codesign", "--verify", "--deep", "--strict", app)
        cache = Path(self.project.env("BUILD_ROOT") or "dist")
        venv = cache / f"release-tools/dmg-python-{sys.version_info.major}.{sys.version_info.minor}"
        python = venv / "bin/python3"
        requirements = ROOT / "dmg-requirements.txt"
        stamp = venv / ".requirements"
        if not python.exists():
            run(sys.executable, "-m", "venv", venv)
        if not stamp.exists() or stamp.read_bytes() != requirements.read_bytes():
            run(python, "-m", "pip", "--disable-pip-version-check", "install",
                "--require-hashes", "--only-binary=:all:", "-r", requirements)
            shutil.copyfile(requirements, stamp)
        image.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=image.parent) as tmp:
            draft = Path(tmp) / "installer.dmg"
            options = []
            if self.project.background_svg:
                for width, name in [(640, "background.png"), (1280, "background@2x.png")]:
                    run("rsvg-convert", "-w", str(width), "-o", draft.parent / name, self.project.background_svg)
                options = ["-D", f"background={draft.parent / 'background.png'}"]
            settings = Path("scripts/dmg-settings.py")
            if self.project.xcodegen and not settings.exists():
                settings = ROOT / "templates/mac-release/dmg-settings.py"
            run(venv / "bin/dmgbuild", "-s", settings, "-D", f"app={app}",
                *options, app.stem, draft)
            run("hdiutil", "verify", "-quiet", draft)
            run("codesign", "--force", "--timestamp", "--sign", self.project.identity,
                *self.signing_options(), draft)
            run("codesign", "--verify", "--strict", draft)
            draft.rename(image)

    def generate_feed(self, channel, build, feed, folder, *, signed=False):
        args = [] if channel == "release" else ["--channel", channel]
        if signed:
            args += ["--maximum-versions", "0", "--embed-release-notes"]
        self.sparkle("generate_appcast", "--versions", str(build), "--maximum-deltas", "0",
                     "--download-url-prefix", self.project.updates + "/",
                     "--link", self.project.homepage or self.project.domain + "/", *args, "-o", feed, folder)


def sign_sparkle(app, options):
    """Sign Sparkle 2 from the innermost helpers out, before signing the app."""
    framework = Path(app) / "Contents/Frameworks/Sparkle.framework"
    for nested in ("XPCServices/Downloader.xpc", "XPCServices/Installer.xpc", "Updater.app", "Autoupdate"):
        run("codesign", "--force", *options, framework / "Versions/Current" / nested)
    run("codesign", "--force", *options, framework)
