"""Create standalone projects or add distribution tasks to existing checkouts."""

import json
import os
from pathlib import Path
import re
import shlex

from project import output, require, run
import testflight

ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "templates"
PLATFORMS = {"mac": ["mac"], "ios": ["ios"], "apple": ["mac", "ios"]}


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

    add = commands.add_parser("add", help="Install a mise distribution task in an existing checkout")
    kinds = add.add_subparsers(dest="kind", required=True)
    mac = kinds.add_parser("mac", help="Add mise beta for the existing release.toml workflow")
    mac.add_argument("--wrapper", type=Path, help="Run the publisher through this build wrapper")
    ios = kinds.add_parser("ios", help="Add mise testflight for an Xcode project or existing iOS tasks")
    testflight.add_source_arguments(ios, required=False)
    for kind in (mac, ios):
        kind.add_argument("directory", nargs="?", type=Path, default=Path("."))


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
    files["scripts/packages.py"] = (root / "packages.py").read_text()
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


def add(args):
    root = args.directory.expanduser().resolve()
    require(root.is_dir(), f"Missing checkout at {root}.")
    task = "beta" if args.kind == "mac" else "testflight"
    tasks = local_tasks(root)
    require(task not in tasks, f"mise {task} already exists. Leaving the checkout unchanged.")
    body = mac_task(root, args) if args.kind == "mac" else ios_task(root, args, tasks)
    folder = root / "mise-tasks"
    require(not folder.is_symlink(), "Refusing to write through a mise-tasks symlink.")
    folder.mkdir(exist_ok=True)
    path = folder / task
    with path.open("x") as file:
        try:
            file.write("#!/bin/sh\n" + body)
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
