"""Run the CLI against an isolated Xcode stand-in, never an Apple account."""

import json
from pathlib import Path
import plistlib
import shlex
import subprocess
import sys
import tempfile
import tomllib
import unittest

from scaffold import apple_files

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = "org.example.notes"
TEAM = "ABCDE12345"
BUILD = "17"

XCODEBUILD = r'''#!/usr/bin/env python3
import json, os, plistlib, sys
from pathlib import Path

args = sys.argv[1:]
with open("calls", "a") as file:
    print(json.dumps(args), file=file)
archive = Path(args[args.index("-archivePath") + 1])
if "archive" in args:
    if os.getenv("FAIL_ARCHIVE"):
        sys.exit(3)
    archive.mkdir()
    app = archive / "Products/Applications/Notes.app"
    app.mkdir(parents=True)
    info = dict(CFBundleIdentifier="org.example.notes", CFBundleVersion=os.environ["IOS_BUILD_NUMBER"])
    properties = dict(info, Team=os.environ["IOS_TEAM"], SigningIdentity="Apple Development: Sample",
                      ApplicationPath="Applications/Notes.app")
    info["CFBundleSupportedPlatforms"] = [os.getenv("PLATFORM", "iPhoneOS")]
    (app / "Info.plist").write_bytes(plistlib.dumps(info))
    if field := os.getenv("WRONG_FIELD"):
        properties[field] = ""
    (archive / "Info.plist").write_bytes(plistlib.dumps({"ApplicationProperties": properties}))
elif "-exportArchive" in args:
    options = Path(args[args.index("-exportOptionsPlist") + 1])
    Path("options.plist").write_bytes(options.read_bytes())
    if os.getenv("FAIL_UPLOAD"):
        sys.exit(4)
else:
    sys.exit(5)
'''


class TestFlightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="testflight ")
        self.addCleanup(temp.cleanup)
        parent = Path(temp.name)
        self.root = parent / "app checkout"
        self.root.mkdir()
        self.source = self.root / "My Notes.xcodeproj"
        self.source.mkdir()
        self.archive = self.root / f"dist/ios/{BUNDLE}/{BUILD}.xcarchive"
        self.key = parent / "fake key.p8"
        self.key.write_text("FAKE-PRIVATE-CONTENT")
        binary = parent / "xcodebuild"
        binary.write_text(XCODEBUILD)
        binary.chmod(0o755)
        self.env = dict(PATH=f"{parent}:{Path(sys.executable).parent}", HOME=str(parent),
                        IOS_TEAM=TEAM, IOS_BUILD_NUMBER=BUILD)
        self.command = [sys.executable, ROOT / "project-kit", "testflight"]

    def invoke(self, *args, ok=True):
        source = "--workspace" if self.source.suffix == ".xcworkspace" else "--project"
        result = subprocess.run([*self.command, source, self.source.name, "--scheme", "Notes iOS",
                                 "--bundle-id", BUNDLE, *args],
                                cwd=self.root, env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode == 0, ok, result.stderr or result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(self.key.read_text(), result.stderr + result.stdout)
        return result

    def calls(self):
        return [json.loads(line) for line in (self.root / "calls").read_text().splitlines()]

    def test_signed_device_archive_and_internal_only_upload(self):
        self.invoke()
        archive, upload = self.calls()
        self.assertEqual(archive[:4], ["-project", self.source.name, "-scheme", "Notes iOS"])
        self.assertIn("generic/platform=iOS", archive)
        self.assertIn("Release", archive)
        self.assertIn(f"DEVELOPMENT_TEAM={TEAM}", archive)
        self.assertIn(f"CURRENT_PROJECT_VERSION={BUILD}", archive)
        for call in (archive, upload):
            self.assertIn("-allowProvisioningUpdates", call)
            self.assertNotIn("-authenticationKeyPath", call)
            self.assertEqual(self.root / call[call.index("-archivePath") + 1], self.archive)
        self.assertEqual(upload[0], "-exportArchive")
        options = plistlib.loads((self.root / "options.plist").read_bytes())
        self.assertEqual(options, dict(method="app-store-connect", destination="upload", signingStyle="automatic",
                                       teamID=TEAM, testFlightInternalTestingOnly=True,
                                       manageAppVersionAndBuildNumber=False))
        self.assertFalse(Path(upload[upload.index("-exportOptionsPlist") + 1]).exists())

    def test_workspace_and_api_credentials_are_used_for_both_operations(self):
        self.source = self.root / "My Notes.xcworkspace"
        self.source.mkdir()
        self.env.update(IOS_API_KEY_PATH=str(self.key), IOS_API_KEY_ID="KEY", IOS_API_ISSUER_ID="ISSUER")
        self.invoke("--archive-only")
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.calls()[0][:2], ["-workspace", self.source.name])
        self.assertFalse((self.root / "options.plist").exists())
        self.assertIn("already exists", self.invoke(ok=False).stderr)
        self.invoke("--upload-only")
        self.assertEqual(len(self.calls()), 2)
        for call in self.calls():
            for flag, value in (("Path", str(self.key.resolve())), ("ID", "KEY"), ("IssuerID", "ISSUER")):
                self.assertEqual(call[call.index("-authenticationKey" + flag) + 1], value)
        self.assertNotIn(self.key.read_text(), (self.root / "calls").read_text())

    def test_invalid_inputs_stop_before_provisioning(self):
        checkout_key = self.root / "bad.p8"
        checkout_key.write_text("fake")
        for changes, reason in (
            ({"IOS_TEAM": ""}, "IOS_TEAM"),
            ({"IOS_BUILD_NUMBER": "0"}, "IOS_BUILD_NUMBER"),
            ({"IOS_BUILD_NUMBER": "../3"}, "IOS_BUILD_NUMBER"),
            ({"IOS_API_KEY_ID": "KEY"}, "together"),
            ({"IOS_API_KEY_PATH": str(checkout_key), "IOS_API_KEY_ID": "KEY", "IOS_API_ISSUER_ID": "ID"},
             "outside the checkout"),
        ):
            with self.subTest(changes=changes):
                env = self.env
                self.env = dict(env, **changes)
                self.assertIn(reason, self.invoke(ok=False).stderr)
                self.env = env
        self.assertIn("Missing signed archive", self.invoke("--upload-only", ok=False).stderr)
        self.source.rmdir()
        self.assertIn("Missing or invalid Xcode", self.invoke(ok=False).stderr)
        self.assertFalse((self.root / "calls").exists())
        self.assertFalse((self.root / "dist").exists())

    def test_failed_archive_or_mismatched_archive_never_reaches_export(self):
        self.env["FAIL_ARCHIVE"] = "1"
        self.invoke(ok=False)
        self.env.pop("FAIL_ARCHIVE")
        for i, field in enumerate(("Team", "CFBundleIdentifier", "CFBundleVersion", "SigningIdentity"), start=1):
            with self.subTest(field=field):
                self.env.update(IOS_BUILD_NUMBER=str(i), WRONG_FIELD=field)
                self.invoke(ok=False)
                self.invoke("--upload-only", ok=False)
        self.assertEqual(len(self.calls()), 5)
        self.assertTrue(all("archive" in call for call in self.calls()))
        self.assertFalse((self.root / "options.plist").exists())

    def test_standalone_helper_retains_archive_for_explicit_retry_after_export_failure(self):
        self.command = [sys.executable, ROOT / "testflight.py"]
        self.env["FAIL_UPLOAD"] = "1"
        self.invoke(ok=False)
        self.assertTrue(self.archive.is_dir())
        upload = self.calls()[1]
        self.assertFalse(Path(upload[upload.index("-exportOptionsPlist") + 1]).exists())
        self.env.pop("FAIL_UPLOAD")
        self.invoke("--upload-only")
        self.assertEqual([call[0] for call in self.calls()], ["-project", "-exportArchive", "-exportArchive"])

    def test_generated_starter_restores_for_archive_but_skips_restore_on_upload_retry(self):
        files = apple_files("Notes", BUNDLE, ["ios"])
        tasks = tomllib.loads(files["mise.toml"])["tasks"]
        (self.root / "scripts").mkdir()
        for script in ("scripts/testflight.py", "scripts/packages.py"):
            (self.root / script).write_text(files[script])
        lock = self.root / "Notes.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
        lock.parent.mkdir(parents=True)
        lock.write_text('{"pins":[],"version":3}')
        binary = self.root.parent / "swiftdepot"
        binary.write_text("""#!/usr/bin/env python3
from pathlib import Path
import sys
assert sys.argv[-4:] == ["xcode", "Notes.xcodeproj", "--scheme", "Notes"]
path = Path(sys.argv[sys.argv.index("--scratch") + 1]) / "graph"
path.mkdir(parents=True)
print(path.resolve())
""")
        binary.chmod(0o755)
        for task in ("ios-archive", "ios-upload"):
            if task == "ios-upload":
                binary.unlink()
            subprocess.run(shlex.split(tasks[task]["run"]), cwd=self.root, env=self.env, check=True,
                           capture_output=True, timeout=10)
        archive, upload = self.calls()
        self.assertEqual(archive[archive.index("-clonedSourcePackagesDirPath") + 1],
                         str((self.root / ".build/swiftdepot/archive/graph").resolve()))
        self.assertIn("-onlyUsePackageVersionsFromResolvedFile", archive)
        self.assertIn("-skipPackageUpdates", archive)
        self.assertEqual(upload[0], "-exportArchive")
        self.assertNotIn("-clonedSourcePackagesDirPath", upload)

    def test_retry_rejects_other_apple_platforms_even_for_the_same_identifier(self):
        self.env["PLATFORM"] = "MacOSX"
        self.assertIn("iOS device", self.invoke(ok=False).stderr)
        self.assertIn("iOS device", self.invoke("--upload-only", ok=False).stderr)
        self.assertEqual(len(self.calls()), 1)
