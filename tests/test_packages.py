"""Run generated Apple tasks with isolated, recording command-line tools."""

import json
import os
from pathlib import Path
import shutil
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
if tool == "swiftdepot" and args == ["--version"]:
    print("swiftdepot", os.getenv("DEPOT_VERSION", "0.2.3"))
    sys.exit()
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
    path = str(Path.cwd() if os.getenv("INVALID_OUTPUT") else path.resolve())
    if "--json-stats" in args:
        print(json.dumps(dict(schema_version=2 if os.getenv("UNKNOWN_SCHEMA") else 1,
                              packages_path=path, pin_count=3,
                              stats=dict(cache_status="cache_hit", fetched_pins=0,
                                         elapsed_ms=23, native_resolution=False))))
    else:
        print(path)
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

    def test_ci_uses_locked_inputs_persistent_scratch_and_one_restore_per_platform(self):
        output = self.root / "persistent builds"
        cas = self.root / "shared compiler"
        summary = self.root / "summary"
        env = dict(GITHUB_ACTIONS="true", PROJECT_KIT_BUILD_DIR=str(output),
                   PROJECT_KIT_XCODE_CACHE=str(cas), SWIFTDEPOT_INCREMENTAL="1",
                   GITHUB_STEP_SUMMARY=str(summary))
        for target in ("mac", "ios", "test"):
            depot, build = self.invoke(target, **env)
            packages = output / "swiftdepot" / target
            self.assertEqual(depot[0:2], ["swiftdepot", "--json-stats"])
            self.assertIn("--incremental", depot)
            self.assertIn(str(packages), depot)
            self.assertIn(str(packages / "graph"), build)
            if target == "test":
                self.assertNotIn("COMPILATION_CACHE", " ".join(build))
            else:
                self.assertIn(f"COMPILATION_CACHE_CAS_PATH={cas}", build)
                self.assertIn("COMPILATION_CACHE_ENABLE_CACHING=YES", build)
                mapping, = [arg for arg in build if arg.startswith("SWIFT_OTHER_PREFIX_MAPPINGS=")]
                self.assertIn(f'"{packages}/graph=/^packages"', mapping)
                self.assertIn(f'"{self.project}=/^project"', mapping)
        self.assertFalse(self.core.exists() or self.shared.exists())
        self.assertEqual(summary.read_text().count("fetched 0/3 pins"), 3)
        self.assertNotIn(str(self.root), summary.read_text())
        for error in ("UNKNOWN_SCHEMA", "INVALID_OUTPUT"):
            calls = self.invoke("mac", ok=False, **env, **{error: "1"})
            self.assertEqual([call[0] for call in calls], ["swiftdepot"])

    def test_beta_and_archive_do_not_inherit_debug_compiler_flags_or_shortcuts(self):
        self.core.write_text('{"pins":[],"version":3}')
        for target in ("beta", "archive"):
            depot, build = self.invoke(target, PROJECT_KIT_XCODE_CACHE=str(self.root / "shared"),
                                       SWIFTDEPOT_INCREMENTAL="1")
            self.assertNotIn("--incremental", depot)
            self.assertNotIn("COMPILATION_CACHE", " ".join(build))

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


@unittest.skipUnless(shutil.which("mise"), "requires mise")
class AdoptedPackages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="existing app ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.task = self.root / "mise-tasks/swiftdepot"
        self.cache = self.root / "shared cache"
        self.scratch = self.root / "my scratch"
        self.packages = str(self.scratch / "graph")
        self.tools = dict(PATH=f"{self.root}:{Path(sys.executable).parent}", HOME=str(self.root),
                          SWIFTDEPOT_CACHE=str(self.cache), SWIFTDEPOT_SCRATCH=str(self.scratch),
                          SHARED_LOCK=str(self.root / "shared/Package.resolved"))
        for name in ("swift", "xcodebuild", "swiftdepot"):
            tool = self.root / name
            tool.write_text(TOOLS)
            tool.chmod(0o755)

    def add(self, *args, ok=True):
        cli = Path(__file__).resolve().parents[1] / "project-kit"
        result = subprocess.run([sys.executable, cli, "add", "swiftdepot", self.root, *args],
                                text=True, capture_output=True, timeout=20,
                                env=dict(os.environ, MISE_TRUSTED_CONFIG_PATHS=str(self.root)))
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr

    def invoke(self, *args, status=0, **env):
        result = subprocess.run([self.task, *args], cwd=self.root.parent, env={**self.tools, **env},
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        log = self.root / "calls"
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        log.unlink(missing_ok=True)
        return result, calls

    def test_project_preserves_mise_config_and_supplies_strict_xcode_flags(self):
        project = self.root / "My Notes.xcodeproj"
        schemes = project / "xcshareddata/xcschemes"
        schemes.mkdir(parents=True)
        (project / "project.pbxproj").touch()
        (schemes / "Notes' $(touch injected).xcscheme").touch()
        config = self.root / "mise.toml"
        original = '[tools."github:gabriel/swift-depot"]\nversion = "0.1.0"\n[tasks]\nbuild = "true"\n'
        config.write_text(original)
        self.add()
        self.assertEqual(config.read_text(), original)
        before = self.task.read_bytes()
        self.assertNotIn(str(self.root), self.task.read_text())
        self.assertIn("already exists", self.add(ok=False))
        self.assertEqual(self.task.read_bytes(), before)
        scheme = "Notes' $(touch injected)"
        destination = "generic/platform=iOS Simulator"
        result, (depot, build) = self.invoke("--offline", "--incremental", "build", "--", "-destination", destination)
        self.assertEqual(depot, ["swiftdepot", "--cache", str(self.cache), "--scratch", str(self.scratch),
                                 "--offline", "--incremental", "xcode", project.name, "--scheme", scheme])
        self.assertEqual(build, ["xcodebuild", "-project", project.name, "-scheme", scheme,
                                 "-clonedSourcePackagesDirPath", self.packages, "-onlyUsePackageVersionsFromResolvedFile",
                                 "-skipPackageUpdates", "-destination", destination, "build"])
        self.assertFalse((self.root / "injected").exists())
        self.assertFalse(Path(self.tools["SHARED_LOCK"]).exists())
        self.assertEqual(result.stdout, "")

    def test_workspace_and_explicit_native_resolve(self):
        path = "App/Notes.xcworkspace"
        (self.root / path).mkdir(parents=True)
        (self.root / path / "contents.xcworkspacedata").touch()
        self.add("--workspace", path, "--scheme", "Notes iOS")
        _, (resolve,) = self.invoke("resolve")
        self.assertEqual(resolve, ["xcodebuild", "-workspace", path, "-scheme", "Notes iOS",
                                   "-resolvePackageDependencies"])
        self.assertTrue(Path(self.tools["SHARED_LOCK"]).exists())
        _, (depot, test) = self.invoke("test", "-quiet")
        self.assertEqual(depot[-4:], ["xcode", path, "--scheme", "Notes iOS"])
        self.assertEqual(test[:5], resolve[:5])
        self.assertEqual(test[-2:], ["-quiet", "test"])

    def test_adopted_build_uses_ci_storage_and_preserves_explicit_paths_and_stdout(self):
        (self.root / "Notes.xcodeproj").mkdir()
        (self.root / "Notes.xcodeproj/project.pbxproj").touch()
        self.add("--scheme", "Notes")
        summary = self.root / "summary"
        output = self.root / "builds"
        env = dict(PROJECT_KIT_BUILD_DIR=str(output), PROJECT_KIT_XCODE_CACHE=str(self.cache),
                   GITHUB_STEP_SUMMARY=str(summary))
        result, (depot,) = self.invoke(**env)
        self.assertIn("--json-stats", depot)
        self.assertEqual(result.stdout.strip(), self.packages)
        self.assertIn("cache_hit", summary.read_text())
        result, (depot,) = self.invoke("--json-stats", **env)
        self.assertEqual(depot.count("--json-stats"), 1)
        self.assertEqual(json.loads(result.stdout)["packages_path"], self.packages)
        _, (_, build) = self.invoke("build", "--", "-derivedDataPath", "my data", **env)
        self.assertIn(f"COMPILATION_CACHE_CAS_PATH={self.cache}", build)
        self.assertEqual(build.count("-derivedDataPath"), 1)
        self.assertIn("my data", build)
        del self.tools["SWIFTDEPOT_SCRATCH"]
        _, (depot, build) = self.invoke("test", **env)
        self.assertIn(str(output / "swiftdepot/app"), depot)
        self.assertIn(str(output / "xcode"), build)
        for action in ("build-for-testing", "test-without-building"):
            _, (prepared, step) = self.invoke(action, **env)
            self.assertEqual(prepared, depot)
            self.assertEqual(step, [*build[:-1], action])

    def test_package_with_local_dependencies_and_restore_for_existing_scripts(self):
        for directory in ("Library", "Shared Kit", "Extras"):
            (self.root / directory).mkdir()
            (self.root / directory / "Package.swift").touch()
        self.add("--package", "Library", "--local-package", "../Shared Kit", "--local-package", "../Extras")
        _, calls = self.invoke("build-for-testing", status=2)
        self.assertEqual(calls, [])
        result, (restore,) = self.invoke()
        self.assertEqual(result.stdout, self.packages + "\n")
        self.assertEqual(restore[-6:], ["package", "Library", "--local-package", "../Shared Kit",
                                       "--local-package", "../Extras"])
        _, (restore,) = self.invoke("--json-stats", "restore", SWIFTDEPOT_OFFLINE="1", SWIFTDEPOT_INCREMENTAL="1")
        self.assertEqual(restore[5:8], ["--offline", "--incremental", "--json-stats"])
        _, (resolve,) = self.invoke("resolve")
        self.assertEqual(resolve, ["swift", "package", "--package-path", "Library", "resolve"])
        for action in ("build", "test"):
            _, (depot, swift) = self.invoke(action, "-c", "release")
            self.assertEqual(swift, ["swift", action, "--package-path", "Library", "--scratch-path",
                                     self.packages, "--force-resolved-versions", "-c", "release"])

    def test_stops_before_build_on_error_or_invalid_output(self):
        (self.root / "Package.swift").touch()
        self.add()
        for env, status in [({"FAIL_RESTORE": "1"}, 7), ({"INVALID_OUTPUT": "1"}, 1)]:
            _, (depot,) = self.invoke("build", status=status, **env)
            self.assertEqual(depot[-2:], ["package", "."])
        wrong, calls = self.invoke("build", status=2, DEPOT_VERSION="0.1.0")
        self.assertIn("--include-task-tools", wrong.stderr)
        self.assertFalse(calls)
        for args in [("--offline", "resolve"), ("build", "--scratch-path=elsewhere"),
                     ("test", "--package-path", ".."), ("build", "-scheme", "Other"),
                     ("--json-stats", "test"), ("restore", "extra")]:
            _, calls = self.invoke(*args, status=2)
            self.assertFalse(calls)

    def test_discovery_ignores_build_output_and_refuses_ambiguous_projects_and_schemes(self):
        project = self.root / "app/Notes.xcodeproj"
        schemes = project / "xcshareddata/xcschemes"
        schemes.mkdir(parents=True)
        (project / "project.pbxproj").touch()
        (self.root / ".build/Other.xcodeproj").mkdir(parents=True)
        manifest = self.root / "Package.swift"
        manifest.touch()
        self.assertIn("--project app/Notes.xcodeproj", self.add(ok=False))
        manifest.unlink()
        self.assertIn("--scheme", self.add(ok=False))
        (schemes / "Mac.xcscheme").touch()
        (schemes / "iOS.xcscheme").touch()
        self.assertIn("Mac, iOS", self.add(ok=False))
        self.assertFalse(self.task.parent.exists())
        self.add("--scheme", "iOS")
        _, (depot,) = self.invoke()
        self.assertEqual(depot[-4:], ["xcode", "app/Notes.xcodeproj", "--scheme", "iOS"])

    def test_invalid_inputs_and_escaping_paths_never_write_a_task(self):
        self.assertIn("--package", self.add(ok=False))
        (self.root / "Package.swift").touch()
        with tempfile.TemporaryDirectory() as other:
            (Path(other) / "Package.swift").touch()
            (self.root / "linked").symlink_to(other)
            for args in [("--package", str(self.root)), ("--package", "linked"),
                         ("--package", ".", "--scheme", "Mac"),
                         ("--package", ".", "--local-package", "linked"),
                         ("--package", ".", "--local-package", "Missing"),
                         ("--project", "Missing.xcodeproj"), ("--workspace", "."),
                         ("--package", ".", "--project", "Missing.xcodeproj")]:
                self.add(*args, ok=False)
                self.assertFalse(self.task.parent.exists())
            self.task.parent.symlink_to(other)
            self.assertIn("symlink", self.add(ok=False))
            self.assertFalse((Path(other) / "swiftdepot").exists())

    def test_never_shadows_an_existing_task_alias(self):
        (self.root / "Package.swift").touch()
        (self.root / "mise.toml").write_text('[tasks.existing]\nalias = "swiftdepot"\nrun = "true"\n')
        self.assertIn("already exists", self.add(ok=False))
        self.assertFalse(self.task.parent.exists())
