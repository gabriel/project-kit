"""Exercise creation and adoption from a caller's working directory."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "project-kit"


class ScaffoldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="project kit ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(os.environ, MISE_NO_UPDATE_CHECK="1")
        for key in ("MAC_DEVELOPER_ID", "MAC_NOTARY_PROFILE", "MACOS_RELEASE_ROOT", "PROJECT_KIT_ROOT"):
            self.env.pop(key, None)

    def invoke(self, *args, ok=True):
        result = subprocess.run([sys.executable, CLI, *args], cwd=self.root, env=self.env,
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode == 0, ok, result.stderr or result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def test_standalone_projects_have_only_their_platform_tasks(self):
        for kind, extra in (
            ("mac", {"mac-build", "beta", "beta-local"}),
            ("ios", {"ios-build", "testflight", "ios-archive", "ios-upload"}),
            ("apple", {"mac-build", "beta", "beta-local", "ios-build", "testflight", "ios-archive", "ios-upload"}),
            ("rust", {"release"}),
        ):
            with self.subTest(kind=kind):
                root = self.root / f"My {kind} checkout"
                name = "my_cli" if kind == "rust" else "Fancy-App"
                options = [] if kind == "rust" else ["--bundle-id", "dev.sample.app"]
                self.invoke("new", kind, root, "--name", name, *options)
                self.assertTrue((root / ".git/HEAD").read_text().endswith("refs/heads/main\n"))
                config = tomllib.loads((root / "mise.toml").read_text())
                common = {"setup", "dev", "build", "test"}
                if kind != "rust":
                    common.add("resolve")
                self.assertSetEqual(set(config["tasks"]), common | extra)
                self.assertFalse((root / "release.toml").exists())
                self.assertEqual((root / "scripts/beta.sh").exists(), "beta" in extra)
                self.assertEqual((root / "scripts/testflight.py").exists(), "testflight" in extra)
                if kind == "rust":
                    self.assertEqual(tomllib.loads((root / "Cargo.toml").read_text())["package"]["name"], name)
                    self.assertNotIn("python", config["tools"])
                    self.assertNotIn("github:gabriel/swift-depot", config["tools"])
                    self.assertFalse((root / "scripts/packages.py").exists())
                    self.assertFalse((root / "project.yml").exists())
                else:
                    depot = config["tools"]["github:gabriel/swift-depot"]
                    self.assertRegex(depot["version"], r"^\d+\.\d+\.\d+$")
                    self.assertRegex(depot["checksum"], r"^sha256:[0-9a-f]{64}$")
                    self.assertTrue((root / "scripts/packages.py").is_file())
                    self.assertIn('PRODUCT_BUNDLE_IDENTIFIER: "dev.sample.app"', (root / "project.yml").read_text())
                    self.assertTrue((root / "AppIcon.icon/Assets/Plus.svg").is_file())
                    self.assertEqual(set(config["tasks"]["build"]["depends"]), extra & {"mac-build", "ios-build"})
                for path in root.rglob("*"):
                    if path.is_file() and ".git" not in path.parts:
                        contents = path.read_text()
                        self.assertNotIn(str(ROOT), contents)
                        self.assertNotRegex(contents, r"@[A-Z_]+@")

    def test_apple_starter_can_keep_the_native_package_manager(self):
        self.invoke("new", "mac", "Legacy", "--no-swiftdepot")
        project = self.root / "Legacy"
        config = tomllib.loads((project / "mise.toml").read_text())
        self.assertNotIn("github:gabriel/swift-depot", config["tools"])
        self.assertNotIn("resolve", config["tasks"])
        self.assertFalse((project / "scripts/testflight.py").exists())
        self.invoke("new", "rust", "Tool", "--no-swiftdepot", ok=False)

    def test_mac_ios_alias_generates_the_same_shared_project(self):
        def generated(kind):
            root = self.root / kind / "Notes"
            self.invoke("new", kind, root, "--bundle-id", "org.example.Notes")
            return {p.relative_to(root): p.read_bytes() for p in root.rglob("*")
                    if p.is_file() and ".git" not in p.parts}

        self.assertEqual(generated("apple"), generated("mac-ios"))

    def test_new_help_and_errors_list_the_current_starters(self):
        for output in (self.invoke("new", "--help").stdout,
                       self.invoke("new", "unknown", "Notes", ok=False).stderr):
            self.assertIn("apple", output)
            self.assertNotIn("mac-ios", output)

    def test_rejects_overwrites_and_unsafe_names_before_writing(self):
        existing = self.root / "Notes"
        existing.mkdir()
        (existing / "mine").write_text("preserve")
        self.invoke("new", "mac", existing, ok=False)
        self.assertEqual(list(existing.iterdir()), [existing / "mine"])
        self.assertEqual((existing / "mine").read_text(), "preserve")
        for args in (("mac", "Unsafe", "--name", "Input;touch file"), ("ios", "Unsafe", "--bundle-id", "../bad"),
                     ("rust", "Unsafe", "--bundle-id", "com.example.App"), ("rust", "Unsafe", "--name", "-"),
                     ("rust", "Unsafe", "--name", "build")):
            self.invoke("new", *args, ok=False)
            self.assertFalse((self.root / "Unsafe").exists())
        target = self.root / "Target"
        target.mkdir()
        (self.root / "Link").symlink_to(target)
        self.invoke("new", "mac", "Link", ok=False)
        self.assertFalse(list(target.iterdir()))

    def tool(self, name, script):
        path = self.root / "fake tools" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("#!/bin/sh\nset -eu\n" + script)
        path.chmod(0o755)
        return path

    def test_starter_beta_delegates_explicit_version_and_build_to_configured_release(self):
        self.invoke("new", "mac", "Notes")
        app = self.root / "Notes"
        self.tool("project-kit", 'printf "%s\\n" "$@" > calls')
        env = dict(self.env, PROJECT_KIT_ROOT=str(self.root / "fake tools"), PATH="/nonexistent")
        command = ["/bin/bash", "scripts/beta.sh", "1.0.0-beta.1", "2"]
        denied = subprocess.run(command, cwd=app, env=env, capture_output=True, text=True)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("release.toml", denied.stderr)
        (app / "release.toml").write_text('workflow = "signed"\n')
        subprocess.run(command, cwd=app, env=env, check=True)
        self.assertEqual((app / "calls").read_text().splitlines(), ["beta", "1.0.0-beta.1", "2"])

    def test_local_beta_never_runs_the_configured_publisher_or_distribution_signing(self):
        self.invoke("new", "mac", "Notes")
        app = self.root / "Notes"
        (app / "release.toml").write_text('workflow = "signed"\n')
        config = tomllib.loads((app / "mise.toml").read_text())
        tools = self.tool("project-kit", "exit 17").parent
        self.tool("python3", 'test -z "${MAC_DEVELOPER_ID:-}${MAC_NOTARY_PROFILE:-}"')
        self.tool("codesign", 'test "$1" = --verify')
        self.tool("ditto", 'touch "$5"')
        env = dict(self.env, PATH=f"{tools}:/bin:/usr/bin", PROJECT_KIT_ROOT=str(tools),
                   MAC_DEVELOPER_ID="Developer ID Application: Example", MAC_NOTARY_PROFILE="private")
        subprocess.run(config["tasks"]["beta-local"]["run"].split(), cwd=app, env=env,
                       capture_output=True, check=True)
        self.assertTrue((app / "dist/NotesBeta.zip").is_file())

    def test_mac_beta_never_downgrades_partial_or_failed_signing_to_local_only(self):
        self.invoke("new", "mac", "Notes")
        app = self.root / "Notes"
        env = dict(self.env, MAC_DEVELOPER_ID="Developer ID Application: Example",
                   PROJECT_KIT_SWIFTDEPOT="0",
                   PATH=f"{self.root}/fake tools:{Path(sys.executable).parent}:/bin:/usr/bin")
        for name in ("codesign", "xcodebuild", "ditto", "xcrun"):
            self.tool(name, 'echo "${0##*/} $*" >> log\n'
                            'if [ "$1" = "notarytool" ]; then exit 17; fi\n')
        command = ["/bin/bash", "scripts/beta.sh"]
        partial = subprocess.run(command, cwd=app, env=env, capture_output=True, text=True)
        self.assertNotEqual(partial.returncode, 0)
        self.assertIn("MAC_NOTARY_PROFILE", partial.stderr)
        self.assertFalse((app / "log").exists())
        failed = subprocess.run(command, cwd=app, env=dict(env, MAC_NOTARY_PROFILE="example"))
        self.assertEqual(failed.returncode, 17)
        calls = (app / "log").read_text()
        self.assertIn("--options runtime --timestamp --sign Developer ID Application: Example", calls)
        self.assertIn("xcrun notarytool submit", calls)
        self.assertNotIn("stapler", calls)
        self.assertFalse(list((app / "dist").iterdir()))

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_existing_mac_preserves_wrapper_arguments_and_mise_configuration(self):
        config = self.root / "mise.toml"
        original = '[tasks]\nbuild = "echo build"\n'
        config.write_text(original)
        self.invoke("add", "mac", ok=False)
        (self.root / "release.toml").write_text('workflow = "rolling"\n')
        wrapper = self.tool("lock build", 'echo wrapper > calls\nexec "$@"')
        tool = self.tool("project-kit", 'printf "%s\\n" "$@" >> calls')
        self.env["PROJECT_KIT_ROOT"] = str(tool.parent)
        self.invoke("add", "mac", "--wrapper", wrapper.relative_to(self.root))
        subprocess.run(["mise", "beta", "1.0.0-beta.1", "7"], cwd=self.root, env=self.env, check=True, timeout=20)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["wrapper", "beta", "1.0.0-beta.1", "7"])
        self.assertEqual(config.read_text(), original)
        task = self.root / "mise-tasks/beta"
        before = task.read_bytes()
        self.invoke("add", "mac", ok=False)
        self.assertEqual(task.read_bytes(), before)

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_existing_ios_tasks_run_in_order_and_never_upload_after_archive_failure(self):
        config = self.root / "mise.toml"
        config.write_text('[tasks]\nios-archive = \'echo archive >> log; test -f ready\'\n'
                          'ios-upload = "echo upload >> log"\n')
        self.invoke("add", "ios")
        result = subprocess.run(["mise", "testflight"], cwd=self.root, env=self.env, capture_output=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / "log").read_text(), "archive\n")
        (self.root / "ready").touch()
        subprocess.run(["mise", "testflight"], cwd=self.root, env=self.env, check=True, timeout=20)
        self.assertEqual((self.root / "log").read_text(), "archive\narchive\nupload\n")

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_add_does_not_use_another_projects_tasks_or_leave_an_undiscoverable_task(self):
        (self.root / "mise.toml").write_text('[tasks]\nios-archive = "true"\nios-upload = "true"\n')
        child = self.root / "Child"
        child.mkdir()
        self.invoke("add", "ios", child, ok=False)
        self.assertFalse((child / "mise-tasks/testflight").exists())
        self.env["MISE_TRUSTED_CONFIG_PATHS"] = str(child.resolve())
        (child / "mise.toml").write_text('[task_config]\nincludes = ["custom"]\n')
        (child / "release.toml").touch()
        result = self.invoke("add", "mac", child, ok=False)
        self.assertIn("task_config.includes", result.stderr)
        self.assertFalse((child / "mise-tasks/beta").exists())

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_add_ios_for_workspace_quotes_user_input_and_honors_task_aliases(self):
        tool = self.tool("project-kit", 'printf "%s\\n" "$@" > calls')
        self.env["PROJECT_KIT_ROOT"] = str(tool.parent)
        config = self.root / "mise.toml"
        config.write_text('[tasks.submit]\nalias = "testflight"\nrun = "false"\n')
        options = ["--workspace", "My Project.xcworkspace", "--scheme", "Notes' iOS", "--bundle-id", "dev.notes.app"]
        self.assertIn("already exists", self.invoke("add", "ios", *options, ok=False).stderr)
        self.assertFalse((self.root / "mise-tasks").exists())
        config.unlink()
        self.invoke("add", "ios", "--workspace", "App.xcworkspace", ok=False)
        self.invoke("add", "ios", *options)
        subprocess.run(["mise", "testflight", "--archive-only"], cwd=self.root, env=self.env, check=True, timeout=20)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["testflight", *options, "--archive-only"])

    def test_new_ci_is_opt_in_and_pins_a_hosted_build_for_each_starter(self):
        self.invoke("new", "mac", "App")
        self.assertFalse((self.root / "App/.github").exists())
        for kind, runner, cache, options in [
            ("apple", "macos-26", "true", []), ("mac", "macos-26", "true", []),
            ("ios", "macos-26", "false", ["--no-swiftdepot"]), ("rust", "ubuntu-24.04", "false", []),
        ]:
            with self.subTest(kind=kind):
                self.invoke("new", kind, kind, "--ci", *options)
                body = (self.root / kind / ".github/workflows/ci.yml").read_text()
                self.assertIn("contents: read", body)
                self.assertRegex(body, r"uses: gabriel/project-kit/\.github/workflows/runner-ci\.yml@[0-9a-f]{40}\n")
                self.assertIn("repository: ${{ github.repository }}", body)
                self.assertIn(f"runner: {runner}", body)
                self.assertIn(f"swift-cache: {cache}", body)
                self.assertNotRegex(body, r"@[A-Z_]+@|secrets|self-hosted")

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_add_ci_detects_apple_rust_and_standalone_packages(self):
        self.env["MISE_TRUSTED_CONFIG_PATHS"] = str(self.root.resolve())
        for kind, runner in (("apple", "macos-26"), ("rust", "ubuntu-24.04")):
            self.invoke("new", kind, kind)
            self.invoke("add", "ci", kind)
            workflow = self.root / kind / ".github/workflows/ci.yml"
            body = workflow.read_text()
            self.assertIn(f"runner: {runner}", body)
            self.assertIn("swift-cache: " + ("true" if kind == "apple" else "false"), body)
            self.invoke("add", "ci", kind, "--runner", "macos-26", ok=False)
            self.assertEqual(workflow.read_text(), body)

        (self.root / "Package.swift").touch()
        self.invoke("add", "swiftdepot")
        self.invoke("add", "ci", "--tasks", "swiftdepot", "--no-swift-cache", ok=False)
        self.invoke("add", "ci", "--tasks", "swiftdepot", "--no-hosted-cache")
        package = (self.root / ".github/workflows/ci.yml").read_text()
        self.assertIn("tasks: swiftdepot", package)
        self.assertIn("swift-cache: true", package)
        self.assertIn("hosted-cache: false", package)

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_add_ci_preserves_gui_tasks_and_quotes_a_custom_workflow(self):
        config = self.root / "mise.toml"
        original = '[tasks.compile]\nalias = "ci-build"\nrun = "false"\n[tasks.ci-test]\nrun = "false"\n'
        config.write_text(original)
        self.invoke("add", "ci", "--tasks", "gui", "--app", "My Notes", "--runner", "tart-private",
                    "--repo", "example/notes", "--actor", "maintainer", "--branch", "on", "--workflow", "mac.yaml",
                    "--swift-cache")
        workflow = (self.root / ".github/workflows/mac.yaml").read_text()
        for field in ('branches: ["on"]', 'app: "My Notes"', 'actor: "maintainer"', 'repository: "example/notes"',
                      "runner: tart-private", "tasks: gui", "swift-cache: true"):
            self.assertIn(field, workflow)
        self.assertEqual(config.read_text(), original)

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_print_ci_validates_tasks_and_preserves_a_custom_caller(self):
        config = self.root / "mise.toml"
        config.write_text('[tasks]\nci-build = "true"\nci-test = "true"\n')
        args = ["add", "ci", "--runner", "tart-public", "--repo", "team/notes", "--actor", "alice",
                "--tasks", "gui", "--workflow", "public-ci.yml", "--print"]
        preview = self.invoke(*args).stdout
        self.assertTrue(preview.startswith("name: CI\n"))
        self.assertIn("tasks: gui", preview)
        folder = self.root / ".github/workflows"
        self.assertFalse(folder.exists())
        folder.mkdir(parents=True)
        existing = folder / "public-ci.yml"
        existing.write_text("name: Preserve me\n")
        self.assertEqual(self.invoke(*args).stdout, preview)
        self.assertEqual(existing.read_text(), "name: Preserve me\n")
        self.assertEqual(list(folder.iterdir()), [existing])
        config.write_text('[tasks]\nci-test = "true"\n')
        self.assertIn("ci-build", self.invoke(*args, ok=False).stderr)

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_ci_rejects_missing_tasks_invalid_combinations_and_symlinks_before_writing(self):
        config = self.root / "mise.toml"
        config.write_text('[tasks]\nbuild = "true"\ntest = "true"\n')
        for options in (["--tasks", "swiftdepot"], ["--actor", "user"], ["--runner", "tart-public"],
                        ["--workflow", "../other.yml"], ["--branch", "main\nnext"], ["--app", "${{ github.token }}"],
                        ["--runner", "ubuntu-24.04", "--swift-cache"], ["--repo", "team/notes\njob: test"]):
            with self.subTest(options=options):
                self.invoke("add", "ci", *options, ok=False)
                self.assertFalse((self.root / ".github").exists())
        child = self.root / "child"
        child.mkdir()
        self.assertIn("Missing local mise tasks", self.invoke("add", "ci", child, ok=False).stderr)
        (self.root / ".github").symlink_to(child)
        self.assertIn("symlink", self.invoke("add", "ci", ok=False).stderr)
        self.assertFalse(list(child.iterdir()))
