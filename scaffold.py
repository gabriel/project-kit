"""Create standalone projects or add mise tasks and CI to existing checkouts."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import tomllib

from project import output, require, run
import beta_ci
import mac_release_setup
import runner_setup
import testflight

ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "templates"
PLATFORMS = {"mac": ["mac"], "ios": ["ios"], "apple": ["mac", "ios"]}
MANIFESTS = {"project": (".xcodeproj", "project.pbxproj"),
             "workspace": (".xcworkspace", "contents.xcworkspacedata"),
             "package": (None, "Package.swift")}


def starter_kind(value):
    # Accept the 0.1.1 spelling before argparse validates the advertised choices.
    return "apple" if value == "mac-ios" else value


def add_commands(commands):
    new = commands.add_parser("new", help="Create a standalone project with mise tasks")
    new.add_argument("kind", type=starter_kind, choices=[*PLATFORMS, "rust"],
                     help="Use apple for one SwiftUI app targeting both macOS and iOS")
    new.add_argument("directory", type=Path, help="New or empty directory, e.g. ~/projects/Notes")
    new.add_argument("--name", help="App or crate name (default: directory name)")
    new.add_argument("--bundle-id", help="Apple bundle identifier (default: com.example.NAME)")
    new.add_argument("--no-swiftdepot", action="store_true",
                     help="Use native package resolution without SwiftDepot in an Apple starter")
    new.add_argument("--ci", action="store_true", help="Include GitHub-hosted build and test checks")

    add = commands.add_parser("add", help="Install a mise task or GitHub Actions workflow in an existing checkout")
    kinds = add.add_subparsers(dest="kind", required=True)
    mac = kinds.add_parser("mac", help="Add mise beta for the existing release.toml workflow")
    mac.add_argument("--wrapper", type=Path, help="Run the publisher through this build wrapper")
    release = kinds.add_parser("mac-release", help="Add Developer ID, notarization and signed Sparkle updates")
    mac_release_setup.add_arguments(release)
    ios = kinds.add_parser("ios", help="Add mise testflight for an Xcode project or existing iOS tasks")
    testflight.add_source_arguments(ios, required=False)
    depot = kinds.add_parser("swiftdepot", help="Add locked restores, builds and tests with SwiftDepot")
    source = depot.add_mutually_exclusive_group()
    source.add_argument("--project", type=Path, help="Relative path to an .xcodeproj")
    source.add_argument("--workspace", type=Path, help="Relative path to an .xcworkspace")
    source.add_argument("--package", type=Path, help="Relative directory containing Package.swift")
    depot.add_argument("--scheme", help="Xcode scheme (defaults to the only shared scheme)")
    depot.add_argument("--local-package", type=Path, action="append", default=[],
                       help="Local dependency relative to the Swift package (repeat for each one)")
    ci = kinds.add_parser("ci", help="Add a pinned GitHub Actions build and test workflow")
    ci.add_argument("--print", dest="preview", action="store_true",
                    help="Print the validated caller without writing a file, even if the workflow exists")
    ci.add_argument("--runner", choices=["macos-26", "ubuntu-24.04", *runner_setup.POOLS],
                    help="Hosted runner or guarded Tart pool (default: macos-26, Ubuntu for Rust starters)")
    ci.add_argument("--repo", help="OWNER/REPOSITORY, required for Tart")
    ci.add_argument("--app", help="App name for the job and Cargo cache (default: repository name)")
    ci.add_argument("--tasks", choices=["mise", "swiftdepot", "gui"], default="mise",
                    help="Use mise build/test, swiftdepot build/test or ci-build/ci-test for GUI apps")
    ci.add_argument("--swift-cache", action=argparse.BooleanOptionalAction,
                    help="Prepare SwiftDepot and compiler caches (automatic for SwiftDepot projects)")
    ci.add_argument("--no-hosted-cache", action="store_true",
                    help="Keep SwiftDepot downloads out of GitHub's cache, including on public repositories")
    ci.add_argument("--beta-local", action="store_true",
                    help="Save a test-only APPBeta.zip with mise beta-local on hosted macOS (requires --app)")
    runner_setup.policy_arguments(ci)
    beta = kinds.add_parser("beta-ci", help="Request a signed Mac beta after successful main CI")
    beta_ci.add_arguments(beta)
    for kind in (mac, release, ios, depot, ci, beta):
        kind.add_argument("directory", nargs="?", type=Path, default=Path("."))


def swift_script(template):
    # Both generated scripts must still work without Project Kit installed.
    shared = (TEMPLATES / "swift_build.py").read_text().strip()
    return template.read_text().replace("# @SWIFT_BUILD@", shared)


def apple_files(name, bundle_id, platforms, swiftdepot=True):
    root = TEMPLATES / "apple"
    bundle_id = bundle_id or "com.example." + name
    testflight.validate_bundle_id(bundle_id)
    destinations = {"mac": "macOS", "ios": "iOS"}
    values = {
        "@NAME@": name,
        "@DEPOT_DEFAULT@": "1" if swiftdepot else "0",
        "@BUNDLE_ID@": bundle_id,
        "@DESTINATIONS@": ", ".join(destinations[p] for p in platforms),
        "@BUILDS@": ", ".join(f'"{p}-build"' for p in platforms),
    }
    files = {path: (root / path).read_text() for path in (
        "project.yml", "App/App.swift", "AppIcon.icon/icon.json", "AppIcon.icon/Assets/Plus.svg",
        "Core/Package.swift", "Core/Sources/AppCore/Counter.swift",
        "Core/Tests/AppCoreTests/CounterTests.swift", "README.md", "mise.toml",
    )}
    files[".gitignore"] = (root / "gitignore").read_text()
    files["scripts/packages.py"] = swift_script(root / "packages.py")
    if swiftdepot:
        files["mise.toml"] += (root / "swiftdepot.toml").read_text()
        files["README.md"] += (root / "swiftdepot.md").read_text()
    for platform in platforms:
        files["mise.toml"] += (root / f"{platform}.toml").read_text()
        files["README.md"] += (root / f"{platform}.md").read_text()
    if "mac" in platforms:
        files["scripts/beta.sh"] = (root / "beta.sh").read_text()
    if "ios" in platforms:
        files["scripts/testflight.py"] = (ROOT / "testflight.py").read_text()
    for key, value in values.items():
        files = {path: contents.replace(key, value) for path, contents in files.items()}
    return files


def create(args):
    directory = args.directory.expanduser().absolute()
    require(not directory.is_symlink() and
            (not directory.exists() or (directory.is_dir() and not any(directory.iterdir()))),
            f"Choose a new or empty project directory. Refusing to overwrite {directory}.")
    name = args.name or directory.name
    if args.kind == "rust":
        require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name), "Use --name with a valid Rust crate name.")
        require(name not in {"build", "deps", "examples", "incremental"},
                f"Cargo reserves {name} for build output. Pick a different --name.")
        require(not args.no_swiftdepot, "--no-swiftdepot only applies to Apple projects.")
        require(not args.bundle_id, "A Rust CLI does not use an Apple bundle identifier.")
        root = TEMPLATES / "rust"
        files = {path: (root / path).read_text().replace("@NAME@", name)
                 for path in ("Cargo.toml", "Cargo.lock", "src/main.rs", "README.md", "mise.toml")}
        files[".gitignore"] = (root / "gitignore").read_text()
    else:
        require(re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", name),
                "Use --name with an initial letter and only letters, digits or hyphens.")
        files = apple_files(name, args.bundle_id, PLATFORMS[args.kind], not args.no_swiftdepot)

    if args.ci:
        rust = args.kind == "rust"
        files[".github/workflows/ci.yml"] = ci_workflow(
            "ubuntu-24.04" if rust else "macos-26", "mise", not rust and not args.no_swiftdepot, app=name)
    directory.mkdir(parents=True, exist_ok=True)
    for relative, contents in files.items():
        path = directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x") as file:
            file.write(contents)
    run("git", "init", "--quiet", "--initial-branch=main", directory)
    print(f"Created {name} in {directory}\n\n  cd {shlex.quote(str(directory))}\n  mise install\n  mise build\n  mise test")


def mac_task(root, args):
    require((root / "release.toml").is_file(), "Configure the Mac publisher in release.toml first.")
    wrapper = ""
    if args.wrapper:
        path = (root / args.wrapper).resolve()
        require(not args.wrapper.is_absolute() and path.is_relative_to(root)
                and path.is_file() and os.access(path, os.X_OK), "Choose an executable wrapper inside this checkout.")
        wrapper = shlex.quote("./" + str(args.wrapper)) + " "
    return f'''#MISE description="Publish the next Mac beta with release.toml"
set -eu
tool="${{PROJECT_KIT_ROOT:+$PROJECT_KIT_ROOT/}}project-kit"
if [ -z "${{PROJECT_KIT_ROOT:-}}" ] && [ -n "${{MACOS_RELEASE_ROOT:-}}" ]; then
  tool="$MACOS_RELEASE_ROOT/macos-release"
fi
exec {wrapper}"$tool" beta "$@"
'''


def ios_task(root, args, tasks):
    source = args.project or args.workspace
    if source or args.scheme or args.bundle_id:
        require(source and args.scheme and args.bundle_id, "Supply a project or workspace, --scheme and --bundle-id.")
        testflight.validate_bundle_id(args.bundle_id)
        require(not source.is_absolute() and (root / source).resolve().is_relative_to(root)
                and source.suffix == (".xcodeproj" if args.project else ".xcworkspace"),
                "Choose a relative Xcode project or workspace path in this checkout.")
        options = shlex.join(["--project" if args.project else "--workspace", str(source),
                              "--scheme", args.scheme, "--bundle-id", args.bundle_id])
        return f'''#MISE description="Archive and upload an internal TestFlight build"
set -eu
exec "${{PROJECT_KIT_ROOT:+$PROJECT_KIT_ROOT/}}project-kit" testflight {options} "$@"
'''
    require({"ios-archive", "ios-upload"} <= tasks.keys(),
            "Supply --project or --workspace, --scheme and --bundle-id, or define mise ios-archive and ios-upload.")
    return '''#MISE description="Archive and upload the iOS app to TestFlight"
set -eu
[ "$#" -eq 0 ] || { echo "Usage: mise testflight" >&2; exit 2; }
mise run ios-archive
exec mise run ios-upload
'''


def swiftdepot_source(root, args):
    for kind in MANIFESTS:
        if source := getattr(args, kind):
            return kind, source

    def xcode_choices(directory):
        return [(kind, path.relative_to(root)) for path in sorted(directory.iterdir())
                for kind, (suffix, _) in MANIFESTS.items() if path.suffix == suffix and path.is_dir()]

    # Also recognize layouts like app/Notes.xcodeproj. Never descend into
    # .build, linked directories, or an .xcodeproj's internal workspace.
    choices = xcode_choices(root)
    if not choices:
        for path in sorted(root.iterdir()):
            if not path.name.startswith(".") and not path.is_symlink() and path.is_dir():
                choices.extend(xcode_choices(path))
    if (root / "Package.swift").is_file():
        choices.append(("package", Path(".")))
    require(len(choices) == 1, "Choose --project, --workspace or --package. Found: "
            + (", ".join(f"--{kind} {shlex.quote(str(path))}" for kind, path in choices) or "no projects"))
    return choices[0]


def swiftdepot_task(root, args):
    kind, source = swiftdepot_source(root, args)
    suffix, manifest = MANIFESTS[kind]
    path = root / source
    require(not source.is_absolute() and ".." not in source.parts and not str(source).startswith("-")
            and (not suffix or source.suffix == suffix) and (path / manifest).is_file()
            and (path / manifest).resolve().is_relative_to(root),
            f"Choose a relative {suffix or 'Swift package'} directory containing {manifest} in this checkout.")
    scheme = args.scheme
    if kind == "package":
        require(scheme is None, "--scheme only applies to an Xcode project or workspace.")
        for local in args.local_package:
            file = path / local / "Package.swift"
            require(not local.is_absolute() and not str(local).startswith("-") and file.is_file()
                    and file.resolve().is_relative_to(root),
                    f"Choose a local package inside the checkout relative to {source}: {local}")
    else:
        require(not args.local_package, "--local-package only applies to standalone Swift packages.")
        if scheme is None:
            schemes = sorted(p.stem for p in (path / "xcshareddata/xcschemes").glob("*.xcscheme"))
            require(len(schemes) == 1, "Specify --scheme. Shared schemes: " + (", ".join(schemes) or "none"))
            scheme = schemes[0]
        require(scheme.strip() and not scheme.startswith("-"), "Choose a valid Xcode --scheme.")

    pin = tomllib.loads((TEMPLATES / "apple/swiftdepot.toml").read_text())["tools"]["github:gabriel/swift-depot"]
    tool = ", ".join(f"{key}={json.dumps(pin[key])}" for key in ("version", "checksum"))
    config = (kind, str(source), scheme, list(map(str, args.local_package)))
    task = swift_script(TEMPLATES / "swiftdepot")
    return task.replace("@TOOL@", tool).replace("@VERSION@", pin["version"]).replace("@CONFIG@", repr(config))


def local_tasks(root):
    # Even with --local, mise includes tasks from ancestor directories.
    # Never adopt an archive or upload task from a different project.
    records = json.loads(output("mise", "--no-hooks", "tasks", "ls", "--local", "--hidden", "--json", cwd=root))
    tasks = {}
    for item in records:
        path = Path(item["source"]).resolve()
        if path.is_relative_to(root):
            for name in (item["name"], *item["aliases"]):
                tasks[name] = path
    return tasks


def ci_workflow(runner, tasks, cache, *, app=None, repo=None, actor=None, branch="main", hosted_cache=True):
    # Keep caller data out of shell scripts and quote YAML scalars like 'on'.
    fields = {
        "@BRANCH@": json.dumps(branch),
        "@REPOSITORY@": json.dumps(repo) if repo else "${{ github.repository }}",
        "@APP@": json.dumps(app) if app else "${{ github.event.repository.name }}",
        "@RUNNER@": runner,
        "@TASKS@": tasks,
        "@SWIFT_CACHE@": json.dumps(cache),
    }
    body = (TEMPLATES / "ci.yml").read_text()
    for name, value in fields.items():
        body = body.replace(name, value)
    if actor:
        body += f"      actor: {json.dumps(actor)}\n"
    if not hosted_cache:
        body += "      hosted-cache: false\n"
    return body


def add_ci(root, args, tasks):
    runner_setup.validate(args.repo, args.actor, args.workflow, args.branch)
    require(not args.app or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]*", args.app), "Choose a valid --app name.")
    required = {"mise": {"build", "test"}, "swiftdepot": {"swiftdepot"}, "gui": {"ci-build", "ci-test"}}
    missing = sorted(required[args.tasks] - tasks.keys())
    require(not missing, "Missing local mise tasks: " + ", ".join(missing) + ". Check --tasks or add swiftdepot.")

    config = root / "mise.toml"
    tools = tomllib.loads(config.read_text()).get("tools", {}) if config.is_file() else {}
    apple = any((root / name).exists() for name in ("project.yml", "Package.swift", "release.toml"))
    rust = ("rust" in tools and (root / "Cargo.toml").is_file() and not apple
            and not any(root.glob("*.xcodeproj")) and not any(root.glob("*.xcworkspace")))
    cache = args.swift_cache
    if cache is None:
        cache = "swiftdepot" in tasks or "github:gabriel/swift-depot" in tools
    runner = args.runner or ("ubuntu-24.04" if rust and not cache else "macos-26")
    if runner in runner_setup.POOLS:
        require(args.repo, "Supply --repo OWNER/REPOSITORY for a Tart runner.")
    else:
        require(not args.actor or args.beta_local, "Use a Tart runner or --beta-local for --actor.")
        require(args.tasks != "gui", "Use a Tart runner for --tasks gui.")
    require(runner != "ubuntu-24.04" or not cache, "SwiftDepot needs macOS.")
    require(args.tasks != "swiftdepot" or cache, "The swiftdepot tasks require --swift-cache.")
    body = ci_workflow(runner, args.tasks, cache, app=args.app, repo=args.repo,
                       actor=args.actor, branch=args.branch, hosted_cache=not args.no_hosted_cache)
    if args.beta_local:
        require(runner == "macos-26" and args.tasks == "mise" and "beta-local" in tasks,
                "Use --beta-local with hosted macOS and a local mise beta-local task.")
        require(args.app and " " not in args.app, "Supply --app NAME for dist/NAMEBeta.zip.")
        body += "      beta-local: ${{ github.event_name == 'workflow_dispatch' || vars.PROJECT_KIT_AUTO_BETA != 'true' }}\n"
    if args.preview:
        return print(body, end="")

    folder = root / ".github/workflows"
    require(not folder.parent.is_symlink() and not folder.is_symlink(),
            "Refusing to write a workflow through a symlink.")
    path = folder / args.workflow
    require(not path.exists() and not path.is_symlink(),
            f"{path} already exists. Use --print to review the caller or choose a different --workflow.")
    folder.mkdir(parents=True, exist_ok=True)
    with path.open("x") as file:
        file.write(body)
    print(f"Added {path}. Review and commit the workflow.")


def add(args):
    root = args.directory.expanduser().resolve()
    require(root.is_dir(), f"Missing checkout at {root}.")
    tasks = local_tasks(root)
    if args.kind == "mac-release":
        return mac_release_setup.install(root, args, tasks, apple_files)
    if args.kind == "ci":
        return add_ci(root, args, tasks)
    if args.kind == "beta-ci":
        return beta_ci.install(root, args, tasks)
    task = {"mac": "beta", "ios": "testflight", "swiftdepot": "swiftdepot"}[args.kind]
    require(task not in tasks, f"mise {task} already exists. Leaving the checkout unchanged.")
    if args.kind == "swiftdepot":
        body = swiftdepot_task(root, args)
    else:
        body = "#!/bin/sh\n" + (mac_task(root, args) if args.kind == "mac" else ios_task(root, args, tasks))
    folder = root / "mise-tasks"
    require(not folder.is_symlink(), "Refusing to write through a mise-tasks symlink.")
    folder.mkdir(exist_ok=True)
    path = folder / task
    with path.open("x") as file:
        try:
            file.write(body)
            file.flush()
            os.fchmod(file.fileno(), 0o755)
            require(local_tasks(root).get(task) == path,
                    "mise did not discover the task. Check task_config.includes for mise-tasks.")
        except BaseException:
            # Only remove the file we created, never a concurrent replacement.
            if path.exists() and os.path.samefile(path, file.fileno()):
                path.unlink()
            raise
    print(f"Added {path}. Review the task before running mise {task}.")
