"""Build a locked XcodeGen app and add update settings only to its staged copy."""

import json
from pathlib import Path
import plistlib
import re
import shutil

from apple import sign_sparkle
from project import require, run


def package_lock(name):
    return Path(name + ".xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved")


def check_sparkle_pin(lock):
    require(lock.is_file() and not lock.is_symlink(), f"Resolve and commit {lock} before signing.")
    pins = json.loads(lock.read_text())["pins"]
    version = next((p["state"].get("version", "") for p in pins if p["identity"] == "sparkle"), "")
    require(re.fullmatch(r"2\.\d+\.\d+", version) and int(version.split(".")[1]) >= 11,
            "Resolve Sparkle 2.11 or later in the app for bundle-bound signed feeds.")


def xcode(project):
    return ["xcodebuild", "-project", f"{project.name}.xcodeproj", "-scheme", project.name,
            "-configuration", "Release", "-destination", "generic/platform=macOS",
            "-derivedDataPath", project.derived_data,
            "-clonedSourcePackagesDirPath", project.derived_data / "SourcePackages",
            "-onlyUsePackageVersionsFromResolvedFile", "-skipPackageUpdates", "-quiet"]


def setup(project):
    # Use the distribution checkout's own locked Xcode artifacts. SwiftDepot
    # may use a different writable tree for each developer or CI build.
    check_sparkle_pin(package_lock(project.name))
    run("xcodegen", "generate")
    run(*xcode(project), "-resolvePackageDependencies")
    for tool in ("generate_appcast", "sign_update", "generate_keys"):
        require((project.tools / tool).is_file(), f"Xcode did not resolve Sparkle's {tool}.")


def configure(project, app, version, build, channel):
    info = app / "Contents/Info.plist"
    require(not info.is_symlink(), "Refusing to write through a plist symlink.")
    values = plistlib.loads(info.read_bytes())
    require(values.get("CFBundleIdentifier") == project.bundle_id, "Wrong release bundle identifier.")
    require(values.get("CFBundleExecutable") == project.name, "Unexpected app executable.")
    require(values.get("LSMinimumSystemVersion") == project.minimum_os, "Wrong deployment target.")
    require((app / "Contents/Frameworks/Sparkle.framework/Versions/Current/Autoupdate").is_file(),
            "Link Sparkle in your Mac app and configure the updater before signing.")
    require("SUFeedURL" not in values and "SUPublicEDKey" not in values,
            "Keep the Sparkle feed and signing key out of ordinary builds.")
    values.update(project.update_info(version, build, channel))
    info.write_bytes(plistlib.dumps(values, fmt=plistlib.FMT_BINARY))


def build_app(signing, app, version, build, channel):
    project = signing.project
    run(*xcode(project), "ARCHS=arm64", "CODE_SIGNING_ALLOWED=NO", "build")
    product = project.derived_data / "Build/Products/Release" / app.name
    run("ditto", product, app)
    packages = project.derived_data / "SourcePackages"
    notices = app / "Contents/Resources/Licenses"
    notices.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(packages / "artifacts/sparkle/Sparkle/LICENSE", notices / "Sparkle.txt")
    shutil.copyfile(package_lock(project.name), notices / "Package.resolved")
    if project.resources:
        run(*project.resources, app, packages)
    configure(project, app, version, build, channel)
    options = ["--sign", project.identity, "--options", "runtime", "--timestamp", *signing.signing_options()]
    sign_sparkle(app, options)
    run("codesign", "--force", *options, app)
    run("codesign", "--verify", "--deep", "--strict", app)
