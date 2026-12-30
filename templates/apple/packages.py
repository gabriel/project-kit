"""Prepare private package directories for the generated app and its Core tests."""

import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

PROJECT = Path("@NAME@.xcodeproj")
SCHEME = "@NAME@"
CORE = Path("Core")
CORE_LOCK = CORE / "Package.resolved"
APP_LOCK = PROJECT / "project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
BUILD = Path(".build/swiftdepot")
CACHE = Path(os.environ.get("SWIFTDEPOT_CACHE", Path.home() / "Library/Caches/swiftdepot"))
ENABLED = os.environ.get("PROJECT_KIT_SWIFTDEPOT", "@DEPOT_DEFAULT@") != "0"
OFFLINE = os.environ.get("SWIFTDEPOT_OFFLINE") == "1"


def core_only():
    """A fresh starter declares only Core. Let Xcode handle any other graph."""
    project = json.loads(subprocess.check_output(
        ["plutil", "-convert", "json", "-o", "-", "--", PROJECT / "project.pbxproj"]
    ))
    packages = [item for item in project["objects"].values()
                if item.get("isa") in ("XCLocalSwiftPackageReference", "XCRemoteSwiftPackageReference")]
    return (len(packages) == 1 and packages[0]["isa"] == "XCLocalSwiftPackageReference"
            and packages[0].get("relativePath") == "Core")


def native_resolve(lock):
    """Let Xcode or SwiftPM choose versions only on first use or an explicit refresh."""
    if OFFLINE:
        raise ValueError(f"Cannot resolve {lock} with SWIFTDEPOT_OFFLINE=1.")
    with tempfile.TemporaryDirectory(dir=BUILD) as work:
        if lock == CORE_LOCK:
            command = ["swift", "package", "--package-path", CORE, "--scratch-path", work, "resolve"]
        else:
            command = ["xcodebuild", "-project", PROJECT, "-scheme", SCHEME,
                       "-clonedSourcePackagesDirPath", Path(work) / "packages",
                       "-derivedDataPath", Path(work) / "derived", "-resolvePackageDependencies"]
        subprocess.run(command, check=True, stdout=sys.stderr)
        if lock == APP_LOCK and not lock.exists():
            state = Path(work) / "packages/workspace-state.json"
            if state.is_file():
                dependencies = json.loads(state.read_bytes())["object"]["dependencies"]
                if any(dep["state"]["name"] != "fileSystem" for dep in dependencies):
                    raise ValueError(f"Xcode resolved remote packages without writing {lock}.")


def prepare(lock, refresh=False):
    if lock.is_symlink() or (lock.exists() and not lock.is_file()):
        raise ValueError(f"Expected a regular lockfile at {lock}.")
    if not refresh and lock.exists():
        return

    use_core = lock == APP_LOCK and core_only()
    if use_core and not lock.exists():
        # Xcode honors this package's pins without emitting a shared file.
        # Use the same version selection for the app and its SwiftPM tests.
        prepare(CORE_LOCK)
    else:
        native_resolve(lock)
    if not lock.exists():
        # The pinned SwiftDepot 0.2.2 CLI needs a physical lockfile, even
        # when native resolution succeeds without any remote dependencies.
        if use_core:
            contents = CORE_LOCK.read_bytes()
            data = json.loads(contents)
            if (not isinstance(data, dict) or data.get("version") not in (2, 3)
                    or not isinstance(data.get("pins"), list)):
                raise ValueError(f"Invalid lockfile at {CORE_LOCK}.")
        else:
            contents = b'{"pins":[],"version":3}\n'
        lock.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=lock.parent) as stream:
            stream.write(contents)
            stream.flush()
            os.link(stream.name, lock)


def prepare_locks(*locks, refresh=False):
    # Parallel platform tasks must finish initializing the shared lockfiles
    # before either one starts restoring its own writable package tree.
    BUILD.mkdir(parents=True, exist_ok=True)
    with (BUILD / "resolve.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        for lock in locks:
            prepare(lock, refresh)


def restore(target):
    package = target == "test"
    prepare_locks(CORE_LOCK if package else APP_LOCK)
    selector = ["package", CORE] if package else ["xcode", PROJECT, "--scheme", SCHEME]
    scratch = BUILD / target
    command = ["swiftdepot", "--cache", CACHE, "--scratch", scratch]
    if OFFLINE:
        command.append("--offline")
    output = subprocess.check_output([*command, *selector], text=True)
    path = Path(output.rstrip("\n"))
    if not path.is_absolute() or path.resolve().parent != scratch.resolve() or not path.is_dir():
        raise ValueError("SwiftDepot returned an invalid package directory.")
    return path


def xcode_args(target):
    if not ENABLED:
        return []
    return ["-clonedSourcePackagesDirPath", restore(target),
            "-onlyUsePackageVersionsFromResolvedFile", "-skipPackageUpdates"]


def main(target, *arguments):
    if target == "resolve":
        prepare_locks(CORE_LOCK, APP_LOCK, refresh=True)
        return
    if target == "test":
        command = ["swift", "test", "--package-path", CORE]
        if ENABLED:
            command += ["--scratch-path", restore(target), "--force-resolved-versions"]
    else:
        command = ["xcodebuild", "-project", PROJECT, "-scheme", SCHEME, *xcode_args(target), *arguments]
    os.execvp(command[0], command)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Package preparation failed: {error}") from error
