"""Prepare a GitHub Actions job with the system Python, before installing mise."""

import hashlib
import os
from pathlib import Path
import platform
import re
import subprocess


def key(*parts):
    return hashlib.sha256("\0".join(map(str, parts)).encode()).hexdigest()[:24]


def toolchain():
    if os.getenv("DEVELOPER_DIR"):
        candidates = [Path(os.environ["DEVELOPER_DIR"])]
    else:
        selected = subprocess.check_output(["/usr/bin/xcode-select", "-p"], text=True).strip()
        candidates = [Path(selected), *sorted(Path("/Applications").glob("Xcode*.app/Contents/Developer"))]
    for developer in dict.fromkeys(candidates):
        if not developer.is_absolute() or any(c in str(developer) for c in "\r\n"):
            raise SystemExit("Select an absolute Xcode developer directory.")
        env = dict(os.environ, DEVELOPER_DIR=str(developer))
        swift = subprocess.run(["/usr/bin/xcrun", "swift", "--version"], env=env, text=True, capture_output=True)
        match = re.search(r"Swift version (\d+)\.(\d+)", swift.stdout)
        if swift.returncode or not match or tuple(map(int, match.groups())) < (6, 3):
            continue
        # Standalone Command Line Tools can supply Swift but not xcodebuild.
        try:
            xcode = subprocess.check_output(["/usr/bin/xcodebuild", "-version"], env=env,
                                            text=True, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError:
            continue
        print(xcode.strip(), swift.stdout.strip(), sep="\n")
        return developer, key(xcode, swift.stdout, os.getenv("TOOLCHAINS", ""), platform.machine())
    raise SystemExit("Select Xcode with Swift 6.3 or newer for SwiftDepot.")


def storage(env, toolchain_id):
    workspace = Path(env["GITHUB_WORKSPACE"]).resolve()
    if env["HOST"] == "self-hosted":
        home = Path(env["HOME"])
        shared = Path(env.get("PROJECT_KIT_CACHE_ROOT") or home / "Library/Caches/project-kit")
        builds = Path(env.get("BUILDS_ROOT") or home / "Builds")
        # A registration handles one job at a time. Keep its writable state
        # across checkouts, including actions/checkout's git clean.
        checkout = key(env["VISIBILITY"], env["GITHUB_REPOSITORY"], env["RUNNER_NAME"],
                       workspace, env["GITHUB_JOB"], toolchain_id)
        output = builds / "Machine/ProjectKit/worktrees" / checkout
    elif env["HOST"] == "github-hosted":
        shared = Path(env["RUNNER_TEMP"]) / "project-kit"
        output = shared / "build"
    else:
        raise SystemExit("Unknown runner environment.")
    if env["VISIBILITY"] not in ("public", "private"):
        raise SystemExit("Unknown repository visibility.")
    shared /= env["VISIBILITY"]
    paths = dict(SWIFTDEPOT_CACHE=shared / "swiftdepot",
                 PROJECT_KIT_XCODE_CACHE=shared / toolchain_id / "CompilationCache.noindex",
                 PROJECT_KIT_BUILD_DIR=output)
    for path in paths.values():
        if (not path.is_absolute() or path.resolve().is_relative_to(workspace)
                or "\n" in str(path) or "\r" in str(path)):
            raise SystemExit("Use absolute cache and build paths outside the checkout.")
    for path in paths.values():
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = output / ".active"
    if marker.is_symlink():
        raise SystemExit("Refusing to update a linked activity marker.")
    marker.touch()
    return paths


def main():
    os.umask(0o077)
    developer, identifier = toolchain()
    paths = storage(os.environ, identifier)
    with open(os.environ["GITHUB_ENV"], "a") as file:
        print(f"DEVELOPER_DIR={developer}", file=file)
        for name, path in paths.items():
            print(f"{name}={path}", file=file)
    with open(os.environ["GITHUB_OUTPUT"], "a") as file:
        print(f"depot={paths['SWIFTDEPOT_CACHE']}", file=file)
        print(f"toolchain={identifier}", file=file)


if __name__ == "__main__":
    main()
