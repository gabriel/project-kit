"""Archive and upload a signed iOS build. Also copied into standalone starters."""

import argparse
import os
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile


def add_source_arguments(parser, required=True):
    source = parser.add_mutually_exclusive_group(required=required)
    source.add_argument("--project", type=Path, help="Path to the .xcodeproj")
    source.add_argument("--workspace", type=Path, help="Path to the .xcworkspace")
    parser.add_argument("--scheme", required=required, help="Shared iOS scheme")
    parser.add_argument("--bundle-id", required=required, help="Expected App Store Connect bundle ID")


def add_arguments(parser):
    add_source_arguments(parser)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--archive-only", action="store_true", help="Create the signed archive without uploading")
    mode.add_argument("--upload-only", action="store_true", help="Retry an existing archive without rebuilding")


def validate_bundle_id(value):
    if not re.fullmatch(r"[A-Za-z0-9-]+(?:[.][A-Za-z0-9-]+)+", value):
        raise ValueError("Expected a concrete reverse-DNS bundle identifier.")


def authentication():
    options = ["-allowProvisioningUpdates"]
    key, key_id, issuer = (os.getenv("IOS_API_" + name) for name in ("KEY_PATH", "KEY_ID", "ISSUER_ID"))
    if any((key, key_id, issuer)):
        if not all((key, key_id, issuer)):
            raise ValueError("Set IOS_API_KEY_PATH, IOS_API_KEY_ID and IOS_API_ISSUER_ID together.")
        path = Path(key).expanduser().resolve()
        if not path.is_file() or path.is_relative_to(Path.cwd()):
            raise ValueError("IOS_API_KEY_PATH must point to an existing private key outside the checkout.")
        options += ["-authenticationKeyPath", path, "-authenticationKeyID", key_id,
                    "-authenticationKeyIssuerID", issuer]
    return options


def verify_archive(archive, bundle_id, build, team):
    if archive.is_symlink() or not (archive / "Info.plist").is_file():
        raise ValueError(f"Missing signed archive at {archive}.")
    with (archive / "Info.plist").open("rb") as file:
        properties = plistlib.load(file)["ApplicationProperties"]
    expected = {"CFBundleIdentifier": bundle_id, "CFBundleVersion": build, "Team": team}
    for key, value in expected.items():
        if properties.get(key) != value:
            raise ValueError(f"Unexpected {key} in {archive}. Expected {value}.")
    if not properties.get("SigningIdentity"):
        raise ValueError(f"Expected a signed app in {archive}.")
    # A multiplatform app can share its identifier and version across Mac
    # and iOS builds. Check the actual bundle before an upload-only retry.
    app = Path(properties.get("ApplicationPath", ""))
    if app.parent != Path("Applications") or app.suffix != ".app":
        raise ValueError(f"Missing application in {archive}.")
    with (archive / "Products" / app / "Info.plist").open("rb") as file:
        info = plistlib.load(file)
    if (info.get("CFBundleSupportedPlatforms") != ["iPhoneOS"]
            or info.get("CFBundleIdentifier") != bundle_id or info.get("CFBundleVersion") != build):
        raise ValueError(f"Expected an iOS device build for {bundle_id} ({build}) in {archive}.")


def upload(args):
    team = os.getenv("IOS_TEAM", "")
    build = os.getenv("IOS_BUILD_NUMBER", "")
    if not re.fullmatch(r"[A-Z0-9]{10}", team):
        raise ValueError("Set IOS_TEAM to the ten-character Apple Developer team ID.")
    if not re.fullmatch(r"[1-9][0-9]*", build):
        raise ValueError("Set IOS_BUILD_NUMBER to a positive, unused build number.")
    validate_bundle_id(args.bundle_id)
    auth = authentication()
    directory = Path("dist/ios") / args.bundle_id
    archive = directory / f"{build}.xcarchive"
    if not args.upload_only:
        source = args.project or args.workspace
        if not source.is_dir() or source.suffix != (".xcodeproj" if args.project else ".xcworkspace"):
            raise ValueError(f"Missing or invalid Xcode project or workspace at {source}.")
        if archive.exists() or archive.is_symlink():
            raise ValueError(f"{archive} already exists. Inspect it before retrying with --upload-only.")
        packages = []
        if getattr(args, "starter_packages", False):
            from packages import xcode_args
            packages = xcode_args("archive")
        directory.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "xcodebuild", "-project" if args.project else "-workspace", source, "-scheme", args.scheme,
            "-destination", "generic/platform=iOS", "-configuration", "Release",
            "-derivedDataPath", ".build/ios", "-archivePath", archive, *packages, *auth,
            "archive", f"DEVELOPMENT_TEAM={team}", f"CURRENT_PROJECT_VERSION={build}",
        ], check=True)

    verify_archive(archive, args.bundle_id, build, team)
    if args.archive_only:
        print(f"Archived {archive}")
        return

    options = dict(method="app-store-connect", destination="upload", signingStyle="automatic",
                   teamID=team, testFlightInternalTestingOnly=True, manageAppVersionAndBuildNumber=False)
    with tempfile.TemporaryDirectory() as temporary:
        plist = Path(temporary) / "ExportOptions.plist"
        plist.write_bytes(plistlib.dumps(options))
        subprocess.run(["xcodebuild", "-exportArchive", "-archivePath", archive,
                        "-exportOptionsPlist", plist, "-exportPath", directory / f"{build}-upload",
                        *auth], check=True)
    print(f"Uploaded {args.bundle_id} build {build} for internal TestFlight processing.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    parser.add_argument("--starter-packages", action="store_true", help=argparse.SUPPRESS)
    try:
        upload(parser.parse_args())
    except (OSError, ValueError, KeyError, plistlib.InvalidFileException, subprocess.CalledProcessError) as error:
        raise SystemExit(f"error: {error}") from error
