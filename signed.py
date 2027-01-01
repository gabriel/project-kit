"""Versioned release workspaces with a byte-preserved, signed Sparkle feed."""

import fcntl
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from apple import Signing
import github_release as github
import xcode_release
from project import output, require, run, sha256
from storage import check_website, fetch_feed, publish_update, verify_update
from versions import parse_version, build_number, next_prerelease

SPARKLE = "{http://www.andymatuschak.org/xml-namespaces/sparkle}"
VERSION = re.compile(r"[0-9]+[.][0-9]+[.][0-9]+(-beta[.][1-9][0-9]*)?")
RELEASES = Path("dist/releases")
TRIALS = Path("dist/trials")


def clean_commit():
    require(not output("git", "status", "--porcelain"), "Start with a clean checkout.")
    return output("git", "rev-parse", "HEAD")


def release_commit():
    commit = clean_commit()
    require(output("git", "ls-remote", "origin", "refs/heads/main").split()[:1] == [commit],
            "Release the merged origin/main commit.")
    return commit


class SignedRelease(Signing):
    def current_feed(self, destination):
        fetch_feed(self.project, destination)
        return self.read_feed(destination) if destination.exists() else {}

    def read_feed(self, path):
        self.sparkle("sign_update", "--verify", path)
        return self.parse_channel(ET.parse(path).find("channel"))

    def parse_channel(self, channel):
        require(channel is not None and channel.findtext(SPARKLE + "bundleIdentifier") == self.project.bundle_id,
                "Wrong appcast bundle identifier.")
        entries = {}
        for item in channel.findall("item"):
            build = int(item.findtext(SPARKLE + "version"))
            version = item.findtext(SPARKLE + "shortVersionString")
            require(build > 0 and build not in entries and VERSION.fullmatch(version or ""), "Invalid appcast version.")
            expected = "beta" if "-beta." in version else None
            require(item.findtext(SPARKLE + "channel") == expected, "Wrong Sparkle channel.")
            enclosure = item.find("enclosure")
            require(enclosure is not None and enclosure.get("url") == f"{self.project.domain}/updates/{self.project.name}-{version}.dmg",
                    "Unexpected download URL.")
            entries[build] = (version, int(enclosure.get("length")), enclosure.attrib[SPARKLE + "edSignature"])
        require(entries, "Empty appcast.")
        return entries

    def next_beta(self, published):
        base, _, _ = parse_version(self.project.base_version())
        versions = [parse_version(entry[0]) for entry in published.values()]
        build = max(published, default=1)
        for record in RELEASES.glob("*/work/source.json"):
            source = json.loads(record.read_text())
            require(source["version"] == record.parents[1].name, f"Invalid version in {record}.")
            versions.append(parse_version(source["version"]))
            build = max(build, build_number(str(source["build"])))
        return next_prerelease(base, "beta", versions, False), build + 1

    def check_github(self, published, version):
        require(output("gh", "api", f"repos/{self.project.repo}", "--jq", ".permissions.push") == "true",
                f"GitHub publication requires write access to {self.project.repo}.")
        tags = output("gh", "api", "--paginate", f"repos/{self.project.repo}/releases?per_page=100", "--jq", ".[].tag_name")
        known = {"v" + entry[0] for entry in published.values()}
        for tag in tags.splitlines():
            # Existing releases have no build metadata outside the feed.
            require(tag in known, f"GitHub {tag} is missing from the feed. Finish or reconcile it before publishing.")
        require(not output("git", "ls-remote", "origin", f"refs/tags/v{version}"),
                f"GitHub tag v{version} is already reserved.")

    def beta_notes(self, version, build, commit, published):
        notes = (f"## {self.project.name} {version} (build {build})\n\n"
                 f"Open the signed and notarized disk image and drag {self.project.name} to Applications. "
                 f"Requires Apple silicon and macOS {self.project.minimum_os} or later.\n\n")
        if published:
            previous = published[max(published)][0]
            notes += f"[Changes since {previous}](https://github.com/{self.project.repo}/compare/v{previous}...{commit})\n"
        return notes

    def verify_image(self, image, version, build, channel):
        run("hdiutil", "verify", "-quiet", image)
        run("codesign", "--verify", "--strict", image)
        run("xcrun", "stapler", "validate", image)
        run("spctl", "--assess", "--type", "open", "--context", "context:primary-signature", "-vv", image)
        with tempfile.TemporaryDirectory() as mount:
            run("hdiutil", "attach", "-quiet", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", mount, image)
            try:
                app = Path(mount) / f"{self.project.name}.app"
                require((Path(mount) / "Applications").readlink() == Path("/Applications"), "Missing installer link.")
                run("codesign", "--verify", "--strict", "--deep", app)
                run("xcrun", "stapler", "validate", app)
                run("spctl", "--assess", "--type", "execute", "-vv", app)
                identity = output("codesign", "-dvvv", app, stderr=subprocess.STDOUT)
                require(f"Authority={self.project.identity}" in identity and "runtime" in identity, "Incorrect Developer ID or runtime.")
                require(output("lipo", "-archs", app / "Contents/MacOS" / self.project.name) == "arm64", "Expected Apple silicon.")
                info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
                for key, value in self.project.update_info(version, build, channel).items():
                    require(info.get(key) == value, f"Invalid {key} in the packaged app.")
            finally:
                run("hdiutil", "detach", "-quiet", mount)

    def prepare(self, directory, image, notes, version, build, channel, previous):
        work = directory / "work"
        app = work / f"{self.project.name}.app"
        archive = work / f"{self.project.name}.zip"
        if not (work / "app.json").exists():
            print(f"Building {self.project.name} {version} ({build})")
            if app.exists():
                shutil.rmtree(app)
            if self.project.xcodegen:
                xcode_release.build_app(self, app, version, build, channel)
            else:
                env = dict(os.environ, CONFIGURATION="release", **self.project.distribution_env(version, build, channel))
                run(*self.project.build, env=env)
                run("ditto", self.project.app, app)
            run("ditto", "-c", "-k", "--keepParent", app, archive)
        if not image.exists():
            self.notarize(archive, app, work / "app.json")
            self.make_image(app, image)
        if not (directory / "SHA256SUMS.txt").exists():
            self.notarize(image, image, work / "dmg.json")
            (directory / "SHA256SUMS.txt").write_text(f"{sha256(image)}  {image.name}\n")

        # Keep Sparkle's work directory limited to one archive and the verified
        # previous feed. Never modify an XML document after Sparkle has signed it.
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            folder = Path(tmp)
            feed = folder / "appcast.xml"
            if previous.exists():
                shutil.copyfile(previous, feed)
            os.link(image, folder / image.name)
            shutil.copyfile(notes, folder / image.with_suffix(".md").name)
            self.generate_feed(channel, build, feed, folder, signed=True)
            feed.replace(directory / "appcast.xml")

    def check_feed_unchanged(self, previous, current):
        self.current_feed(current)
        require(current.exists() == previous.exists() and (not current.exists() or sha256(current) == sha256(previous)),
                "Feed changed during publication. Check the intervening release.")

    def verify_download(self, version):
        """Recheck the latest publication against trusted local artifacts without signing or uploading."""
        require(VERSION.fullmatch(version), "Use X.Y.Z or X.Y.Z-beta.N.")
        directory = RELEASES / version
        image = directory / f"{self.project.name}-{version}.dmg"
        feed = directory / "appcast.xml"
        sums = directory / "SHA256SUMS.txt"
        require(all(p.is_file() for p in (image, feed, sums)), f"Missing prepared release in {directory}.")
        require(sums.read_text() == f"{sha256(image)}  {image.name}\n", "Checksum mismatch.")
        entries = self.parse_channel(ET.parse(feed).find("channel"))
        require(any(entry[:2] == (version, image.stat().st_size) for entry in entries.values()),
                "Prepared installer is missing from the local feed.")
        channel = "beta" if "-beta." in version else "release"
        with tempfile.TemporaryDirectory() as tmp:
            verify_update(self.project, image, feed, Path(tmp), redirect=f"{self.project.domain}/download/{channel}")

    def publish(self, directory, image, notes, version, channel, commit, previous):
        work = directory / "work"
        self.check_feed_unchanged(previous, work / "current.xml")
        github.retry_github(github.publish, self.project, channel, version, commit,
                            [image, directory / "SHA256SUMS.txt"], notes)
        require(output("git", "ls-remote", "origin", f"refs/tags/v{version}").split()[:1] == [commit],
                "GitHub tag does not match this commit.")
        publish_update(self.project, image, directory / "appcast.xml", work,
                       guard=lambda current: self.check_feed_unchanged(previous, current),
                       redirect=f"{self.project.domain}/download/{channel}")

    def execute(self, args):
        if not self.project.xcodegen:
            return self.run_action(args)
        # Managed apps share one Xcode checkout and don't need a wrapper lock.
        Path("dist").mkdir(exist_ok=True)
        with Path("dist/.release.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return self.run_action(args)

    def run_action(self, args):
        if args.action == "check-release-credentials":
            if self.project.xcodegen:
                xcode_release.setup(self.project)
            if getattr(args, "enable", False):
                return self.enable_credentials()
            self.check_credentials()
            return
        trial = args.action == "trial-release"
        automatic = args.action == "beta" and args.version is None
        if not automatic:
            require(args.version and args.build is not None, "Specify a version and build number.")
            require(VERSION.fullmatch(args.version), "Use X.Y.Z or X.Y.Z-beta.N.")
            channel = "beta" if "-beta." in args.version else "release"
            require(args.action in (channel, "publish", "trial-release"), "Version and task must use the same channel.")
        require(args.action in ("beta", "publish", "release", "trial-release"), "Invalid signed release action.")
        require(output("uname", "-m") == "arm64", "Prepare on Apple silicon.")
        if trial:
            require(not os.getenv("GITHUB_ACTIONS"), "Run a signing trial on the release Mac outside Actions.")
        commit = clean_commit() if trial else release_commit()
        if self.project.xcodegen:
            xcode_release.setup(self.project)
            require(clean_commit() == commit, "Checkout changed during setup.")
        elif automatic:
            run(*self.project.setup)
        if args.action == "publish":
            self.check_sparkle()
        else:
            self.check_credentials()
        with tempfile.TemporaryDirectory() as tmp:
            previous = Path(tmp) / "previous.xml"
            if trial and args.previous:
                shutil.copyfile(args.previous, previous)
            self.release(args, automatic, commit, previous)

    def release(self, args, automatic, commit, previous):
        trial = args.action == "trial-release"
        if trial:
            old = self.read_feed(previous) if previous.exists() else {}
        else:
            old = self.current_feed(previous)
        version, build = args.version, args.build
        if automatic:
            version, build = self.next_beta(old)
            print(f"Preparing and publishing {self.project.name} {version} ({build}) from {commit}")
            self.check_github(old, version)
            check_website(self.project, check_bucket=True)
        elif not trial and not old and args.action != "publish":
            require(output("gh", "release", "list", "--repo", self.project.repo, "--limit", "1", "--json", "tagName") == "[]",
                    "A GitHub release already exists but the old feed is missing.")
        require(build > max(old, default=1), "The build number must increase across both channels.")
        require(all(entry[0] != version for entry in old.values()), "This version is already published.")
        channel = "beta" if "-beta." in version else "release"
        directory = (TRIALS if trial else RELEASES) / version
        work = directory / "work"
        require(not automatic or not directory.exists(), f"Inspect existing artifacts in {directory} before continuing.")
        record = work / "source.json"
        source = {"commit": commit, "version": version, "build": build}
        if trial:
            source["trial"] = True
            source["previous"] = sha256(previous) if previous.exists() else None
        notes = Path(f"docs/releases/{version}.md")
        if record.exists():
            require(json.loads(record.read_text()) == source, "This version has already been prepared from another build.")
            if not notes.is_file():
                notes = work / "notes.md"
        else:
            require(args.action != "publish", "Prepare and notarize this build before publishing.")
            require(trial or automatic or notes.is_file(), f"Missing {notes}.")
            work.mkdir(parents=True, exist_ok=True)
            if not notes.is_file():
                notes = work / "notes.md"
                notes.write_text(self.beta_notes(version, build, commit, old))
            record.write_text(json.dumps(source))
        require(notes.is_file(), f"Missing {notes}.")

        image = directory / f"{self.project.name}-{version}.dmg"
        if args.action != "publish":
            self.prepare(directory, image, notes, version, build, channel, previous)
        require((directory / "SHA256SUMS.txt").read_text() == f"{sha256(image)}  {image.name}\n",
                "Checksum mismatch.")
        self.verify_image(image, version, build, channel)
        entries = self.read_feed(directory / "appcast.xml")
        require(entries.keys() == old.keys() | {build} and old.items() <= entries.items(), "Feed history changed.")
        new_version, length, signature = entries[build]
        require((new_version, length) == (version, image.stat().st_size), "Archive version or size mismatch.")
        self.sparkle("sign_update", "--verify", image, signature)
        print(f"Verified {channel} build {build} in {directory}")
        if trial:
            require(clean_commit() == commit, "Checkout changed during the trial.")
            print("Local signing trial complete. No release, tag or update was published.")
            return
        if args.action == "publish":
            check_website(self.project)
        if automatic or args.action == "publish":
            require(release_commit() == commit, "Checkout changed during preparation.")
            self.publish(directory, image, notes, version, channel, commit, previous)
