"""Install signed Mac releases without accessing credentials or publishing anything."""

import base64
import json
import os
from pathlib import Path
import re
import tomllib

from project import require
from testflight import validate_bundle_id
from xcode_release import check_sparkle_pin, package_lock

ROOT = Path(__file__).resolve().parent / "templates/mac-release"
TASKS = {
    "check-release-credentials": "Check Developer ID, Apple notarization and the Sparkle key",
    "trial-release": "Sign and notarize VERSION BUILD locally without publishing",
    "beta": "Publish the next beta, or prepare VERSION BUILD without publishing",
    "release": "Prepare and verify a stable VERSION BUILD without publishing",
    "publish": "Publish a prepared VERSION BUILD from the tip of main",
    "verify-download": "Compare the public feed and installer with a prepared VERSION",
}


def add_arguments(parser):
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--starter", action="store_true", help="Add Sparkle to an unmodified Project Kit Mac starter")
    source.add_argument("--existing-updater", action="store_true", help="Keep the app's own Sparkle 2.11+ integration")
    parser.add_argument("--name", help="App, XcodeGen project and scheme name (default: directory name)")
    parser.add_argument("--bundle-id", required=True, help="Distribution bundle identifier")
    parser.add_argument("--repo", required=True, help="GitHub OWNER/REPO")
    parser.add_argument("--domain", required=True, help="HTTPS origin for appcast.xml and updates/")
    parser.add_argument("--bucket", help="Cloudflare R2 bucket (default: APP-updates)")
    parser.add_argument("--identity", required=True, help="Developer ID Application identity")
    parser.add_argument("--account", help="App-specific Sparkle account (default: lowercased app name)")
    parser.add_argument("--public-key", required=True, help="Base64 Sparkle Ed25519 public key")
    parser.add_argument("--notary-profile", default="REL", help="Stored notarytool profile (default: REL)")
    parser.add_argument("--credentials-dir", default="~/Library/Application Support/Release",
                        help="Optional dedicated keychain directory, enabled separately")
    parser.add_argument("--minimum-os", default="15.0", help="Minimum macOS version (default: 15.0)")
    parser.add_argument("--resources", type=Path, help="Bash script to copy extra resources, passed APP and SOURCE_PACKAGES")
    parser.add_argument("--background-svg", type=Path, help="Optional 640x420 installer artwork")
    parser.add_argument("--existing-website", action="store_true", help="Use an existing compatible website/ Worker")
    parser.add_argument("--print", action="store_true", dest="preview", help="Preview settings and paths without writing")


def settings(root, name, args):
    slug = name.lower()
    validate_bundle_id(args.bundle_id)
    require(re.fullmatch(r"[A-Za-z][a-zA-Z0-9-]*", name), "Use a simple app and scheme name.")
    require(re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", args.repo), "Supply OWNER/REPO.")
    require(re.fullmatch(r"https://(?:[a-z0-9][a-z0-9-]*[.])+[a-z]+", args.domain), "Use a bare HTTPS origin.")
    require(re.fullmatch(r"Developer ID Application: [^\r\n]+", args.identity), "Use a Developer ID Application identity.")
    require(re.fullmatch(r"\d+\.\d+(?:\.\d+)?", args.minimum_os), "Invalid macOS target.")
    require(len(base64.b64decode(args.public_key, validate=True)) == 32, "Expected a 32-byte Sparkle public key.")
    require(args.notary_profile.strip(), "Supply a stored notarytool profile.")
    directory = Path(args.credentials_dir).expanduser()
    require(directory.is_absolute() and not directory.resolve().is_relative_to(root),
            "Keep release credentials outside the checkout.")
    account = args.account or slug
    require(re.fullmatch(r"[A-Za-z0-9_-]+", account), "Supply a simple Sparkle account name.")
    bucket = args.bucket or slug + "-updates"
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket), "Invalid updates bucket name.")
    config = dict(workflow="signed", xcodegen=True, name=name, prefix=name.upper().replace("-", "_"),
                  bundle_id=args.bundle_id, repo=args.repo, domain=args.domain, bucket=bucket, identity=args.identity,
                  account=account, public_key=args.public_key, credentials_dir=args.credentials_dir,
                  marker=slug + "-enabled", notary_profile=args.notary_profile,
                  channel_key=name.replace("-", "") + "UpdateChannel", minimum_os=args.minimum_os)
    for path in (args.resources, args.background_svg):
        if path:
            require(not path.is_absolute() and (root / path).is_file() and (root / path).resolve().is_relative_to(root),
                    "Supply a file in this checkout.")
    if args.resources:
        config["resources"] = ["bash", "--", str(args.resources)]
    if args.background_svg:
        config["background_svg"] = str(args.background_svg)
    return config


def website(config):
    host = config["domain"].removeprefix("https://")
    workers_dev = host.endswith(".workers.dev")
    worker = host.split(".")[0] if workers_dev else config["name"].lower()
    wrangler = {
        "$schema": "node_modules/wrangler/config-schema.json",
        "name": worker, "compatibility_date": "2026-05-15", "main": "./worker.js",
        "workers_dev": workers_dev, "preview_urls": False,
        "r2_buckets": [{"binding": "UPDATES", "bucket_name": config["bucket"]}],
        "vars": {"APP_NAME": config["name"], "ORIGIN": config["domain"]},
    }
    if not workers_dev:
        wrangler["routes"] = [{"pattern": host, "custom_domain": True}]
    files = {"website/wrangler.json": json.dumps(wrangler, indent=2) + "\n",
             "website/.gitignore": "node_modules/\n.wrangler/\n.dev.vars*\n.env*\n"}
    for path in ("package.json", "worker.js", "worker.test.js"):
        files["website/" + path] = (ROOT / "website" / path).read_text()
    return files


def starter_changes(root, config, apple_files):
    base = apple_files(config["name"], config["bundle_id"], ["mac"])
    for path in ("App/App.swift", "project.yml"):
        require((root / path).read_text() == base[path],
                f"Preserve the customized {path}. Integrate Sparkle and use --existing-updater.")
    spec = base["project.yml"].replace("packages:\n", """packages:
  Sparkle:
    url: https://github.com/sparkle-project/Sparkle
    exactVersion: 2.11.1
""").replace("      - package: AppCore", "      - package: AppCore\n      - package: Sparkle")
    # Local ad hoc builds have no team identity for library validation.
    spec = spec.replace("ENABLE_HARDENED_RUNTIME: YES", "ENABLE_HARDENED_RUNTIME: NO")
    app = base["App/App.swift"].replace("    var body: some Scene", """    @StateObject private var updates = Updates()

    var body: some Scene""").replace("            CounterView()\n        }", """            CounterView()
        }
        .commands { UpdateCommands(updates: updates) }""")
    return {"App/App.swift": app, "project.yml": spec}


def install(root, args, tasks, apple_files):
    name = args.name or root.name
    config = settings(root, name, args)
    require((root / "project.yml").is_file(), "Run in an XcodeGen Mac project with project.yml.")
    files = {"release.toml": "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
                                     for key, value in config.items())}
    changes = {}
    if args.starter:
        changes = starter_changes(root, config, apple_files)
        swift = (ROOT / "Updates.swift").read_text()
        files["App/Updates.swift"] = swift.replace("@CHANNEL_KEY@", config["channel_key"])
    else:
        check_sparkle_pin(root / package_lock(name))
    if not args.existing_website:
        require(not (root / "website").exists(), "Preserve website/ and supply --existing-website.")
        files.update(website(config))
    for action, description in TASKS.items():
        if action == "beta" and action in tasks:
            # The starter already forwards to Project Kit when release.toml exists.
            beta = root / "scripts/beta.sh"
            run = tomllib.loads((root / "mise.toml").read_text()).get("tasks", {}).get("beta", {}).get("run")
            require(run == "bash scripts/beta.sh" and beta.is_file() and 'project-kit" beta "$@"' in beta.read_text(),
                    "Preserve or rename the custom beta task before adding the publisher.")
            continue
        require(action not in tasks, f"mise {action} already exists. Leaving the checkout unchanged.")
        files["mise-tasks/" + action] = f'''#!/bin/sh
#MISE description="{description}"
set -eu
exec "${{PROJECT_KIT_ROOT:+$PROJECT_KIT_ROOT/}}project-kit" {action} "$@"
'''
    for path in files | changes:
        target = root / path
        parents = [p for p in target.parents if p.is_relative_to(root)]
        require(not target.is_symlink() and all(not p.is_symlink() and (not p.exists() or p.is_dir()) for p in parents),
                f"Refusing to write through a symlink or regular file at {path}.")
        require(path in changes or not target.exists(), f"{path} already exists. Leaving the checkout unchanged.")
    if args.preview:
        print(files["release.toml"])
        print("Would write:", *sorted(files | changes), sep="\n  ")
        return
    # The starter checks release.toml to select its publisher. Install the
    # configuration last so an interrupted install cannot activate that path.
    release = files.pop("release.toml")
    for path, content in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x") as file:
            file.write(content)
            if path.startswith("mise-tasks/"):
                os.fchmod(file.fileno(), 0o755)
    for path, content in changes.items():
        (root / path).write_text(content)
    with (root / "release.toml").open("x") as file:
        file.write(release)
    print("Added signed Mac releases. Pin Project Kit in mise before using signing credentials.")
    if args.starter:
        print("Run mise build and commit the new Package.resolved.")
    if not args.existing_website:
        print("Run npm --prefix website install --package-lock-only --ignore-scripts and commit the lockfile.")
    print("Use mise check-release-credentials and mise trial-release 1.0.0-beta.1 2 before publishing.")
    print("Warning: mise beta without arguments publishes immediately from main.")
