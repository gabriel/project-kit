"""Run generated Apple tasks with isolated, recording command-line tools."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scaffold import apple_files


TOOLS = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
if tool == "plutil":
    print(Path(args[-1]).read_text())
    sys.exit()
with open("calls", "a") as log:
    print(json.dumps([tool, *args]), file=log)
if tool == "swiftdepot":
    if os.getenv("FAIL_RESTORE"):
        sys.exit(7)
    path = Path(args[args.index("--scratch") + 1]) / "graph"
    path.mkdir(parents=True, exist_ok=True)
    print(Path.cwd() if os.getenv("INVALID_OUTPUT") else path.resolve())
if tool == "xcodebuild" and "-resolvePackageDependencies" in args:
    lock = Path(os.environ["SHARED_LOCK"])
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text('{"version":3,"pins":[],"originHash":"xcode"}')
'''


class PackageTasks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="Apple starter ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        files = apple_files("Notes", None, ["mac", "ios"])
        self.script = self.root / "packages.py"
        self.script.write_text(files["scripts/packages.py"])
        for name in ("plutil", "swift", "xcodebuild", "swiftdepot"):
            tool = self.root / name
            tool.write_text(TOOLS)
            tool.chmod(0o755)
        self.core = self.root / "Core/Package.resolved"
        self.core.parent.mkdir()
        self.manifest = self.core.with_name("Package.swift")
        self.manifest.write_text(files["Core/Package.swift"])
        self.project = self.root / "Notes.xcodeproj"
        self.project.mkdir()
        self.shared = self.project / "project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
        self.project_file = self.project / "project.pbxproj"
        self.local = {"isa": "XCLocalSwiftPackageReference", "relativePath": "Core"}
        self.project_file.write_text(json.dumps({"objects": {"a": self.local}}))
        self.env = dict(PATH=f"{self.root}:{Path(sys.executable).parent}", HOME=str(self.root),
                        SWIFTDEPOT_CACHE=str(self.root / "other cache"), SHARED_LOCK=str(self.shared))

    def invoke(self, *args, ok=True, **env):
        result = subprocess.run([sys.executable, "-B", self.script, *args], cwd=self.root,
                                env={**self.env, **env}, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        log = self.root / "calls"
        if not log.exists():
            return []
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        log.unlink()
        return calls

    def test_first_build_then_offline_test_use_different_workspaces(self):
        resolve, depot, build = self.invoke("mac", "-quiet", "build")
        self.assertEqual(resolve[:4], ["swift", "package", "--package-path", "Core"])
        self.assertEqual(resolve[-1], "resolve")
        self.assertFalse(self.core.exists())
        self.assertFalse(self.shared.exists())
        self.assertEqual(depot, ["swiftdepot", "--cache", self.env["SWIFTDEPOT_CACHE"],
                                 "--scratch", ".build/swiftdepot/mac", "xcode", "Notes.xcodeproj",
                                 "--scheme", "Notes"])
        self.assertEqual(build[-6:], ["-clonedSourcePackagesDirPath", str(self.root / ".build/swiftdepot/mac/graph"),
                                      "-onlyUsePackageVersionsFromResolvedFile", "-skipPackageUpdates",
                                      "-quiet", "build"])
        self.assertEqual(self.invoke("mac", "-quiet", "build"), [depot, build])
        depot, test = self.invoke("test", SWIFTDEPOT_OFFLINE="1")
        self.assertEqual(depot[-3:], ["--offline", "package", "Core"])
        self.assertEqual(test, ["swift", "test", "--package-path", "Core", "--scratch-path",
                                str(self.root / ".build/swiftdepot/test/graph"), "--force-resolved-versions"])

    def test_manifest_changes_and_explicit_refresh_repeat_native_resolution(self):
        resolve, depot, test = self.invoke("test")
        self.assertEqual(self.invoke("test"), [depot, test])
        self.manifest.write_text(self.manifest.read_text() + "\n// edited\n")
        changed, _, _ = self.invoke("test")
        self.assertEqual(changed[:4], resolve[:4])
        refresh, = self.invoke("resolve")
        self.assertEqual(refresh[:4], resolve[:4])
        self.assertFalse(self.shared.exists())
        self.assertFalse(self.core.exists())

    def test_core_lock_is_used_in_place_and_never_copied_into_xcode(self):
        self.core.write_text('{"pins":[],"version":3}')
        before = self.core.read_bytes()
        for offline in ("0", "1"):
            depot, build = self.invoke("mac", "build", SWIFTDEPOT_OFFLINE=offline)
            self.assertEqual(depot[-4:], ["xcode", "Notes.xcodeproj", "--scheme", "Notes"])
            self.assertEqual("--offline" in depot, offline == "1")
            self.assertEqual(build[0], "xcodebuild")
            self.assertEqual(self.core.read_bytes(), before)
            self.assertFalse(self.shared.exists())

    def test_direct_xcode_packages_require_xcode_selection_and_preserve_existing_locks(self):
        self.project_file.write_text(json.dumps({"objects": {
            "a": self.local, "b": {"isa": "XCRemoteSwiftPackageReference"}}}))
        self.core.write_text('{"pins":[],"version":2}')
        resolve, depot, build = self.invoke("ios", "build")
        self.assertEqual(resolve[0], "xcodebuild")
        self.assertIn("-resolvePackageDependencies", resolve)
        self.assertEqual(json.loads(self.shared.read_text())["originHash"], "xcode")
        self.core.write_text("unrelated")
        self.assertEqual(self.invoke("ios", "build"), [depot, build])
        self.assertEqual(self.core.read_text(), "unrelated")

    def test_bad_core_lock_and_offline_miss_never_trigger_unlocked_resolution(self):
        offline, = self.invoke("mac", SWIFTDEPOT_OFFLINE="1", FAIL_RESTORE="1", ok=False)
        self.assertIn("--offline", offline)
        self.assertEqual(offline[0], "swiftdepot")
        self.assertEqual(self.invoke("resolve", SWIFTDEPOT_OFFLINE="1", ok=False), [])
        self.core.write_text("invalid")
        depot, = self.invoke("mac", FAIL_RESTORE="1", ok=False)
        self.assertEqual(depot[0], "swiftdepot")
        self.assertEqual(self.core.read_text(), "invalid")
        self.assertFalse(self.shared.exists())
        self.core.unlink()
        self.core.symlink_to(self.project_file)
        self.assertEqual(self.invoke("mac", ok=False), [])
        self.assertFalse(self.shared.exists())

    def test_restore_failures_stop_the_build_and_opt_out_runs_native_tools(self):
        self.core.write_text('{"pins":[],"version":3}')
        for error in ("FAIL_RESTORE", "INVALID_OUTPUT"):
            calls = self.invoke("mac", "build", ok=False, **{error: "1"})
            self.assertEqual([call[0] for call in calls], ["swiftdepot"])
        self.assertEqual(self.invoke("mac", "build", PROJECT_KIT_SWIFTDEPOT="0"),
                         [["xcodebuild", "-project", "Notes.xcodeproj", "-scheme", "Notes", "build"]])
        self.assertEqual(self.invoke("test", PROJECT_KIT_SWIFTDEPOT="0"),
                         [["swift", "test", "--package-path", "Core"]])
