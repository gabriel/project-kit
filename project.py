"""Project-local release settings. Resolve paths against the caller's checkout."""

from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tomllib


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def output(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


@dataclass(frozen=True)
class Project:
    name: str
    prefix: str
    bundle_id: str
    repo: str
    domain: str
    bucket: str
    identity: str
    public_key: str
    account: str
    credentials_dir: str
    marker: str
    setup: list[str] = field(default_factory=list)
    build: list[str] = field(default_factory=list)
    workflow: str = "signed"
    minimum_os: str = "15.0"
    channel_key: str = "UpdateChannel"
    background_svg: str = ""
    version: str = ""
    build_project: str = ""
    standalone_beta: bool = False
    notary_profile: str = "REL"
    homepage: str = ""
    notes: str = ""
    xcodegen: bool = False
    resources: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path=Path("release.toml")):
        with path.open("rb") as file:
            values = tomllib.load(file)
        # Rolling deployments support overrides for an alternate release service.
        prefix = values["prefix"]
        if values.get("workflow") == "rolling":
            for key, suffix in (("domain", "RELEASE_BASE_URL"), ("identity", "CODE_SIGN_IDENTITY"),
                                ("public_key", "SPARKLE_PUBLIC_ED_KEY"), ("account", "SPARKLE_KEY_ACCOUNT"),
                                ("homepage", "HOMEPAGE_URL")):
                if value := os.getenv(f"{prefix}_{suffix}"):
                    values[key] = value
        if profile := os.getenv(f"{prefix}_NOTARY_PROFILE"):
            values["notary_profile"] = profile
        project = cls(**values)
        require(re.fullmatch("[A-Z][A-Z0-9_]*", prefix), "Invalid environment variable prefix.")
        require(project.workflow in ("rolling", "signed"), "Expected rolling or signed workflow.")
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", project.name), "Invalid app filename.")
        require(re.fullmatch(r"https://[A-Za-z0-9.-]+", project.domain), "Expected an HTTPS release origin.")
        require(not project.homepage or project.homepage.startswith("https://"), "Use an HTTPS homepage.")
        require(project.identity and project.identity != "-", "Distribution requires Developer ID signing.")
        require(project.public_key and project.account and project.notary_profile, "Incomplete signing configuration.")
        require(isinstance(project.xcodegen, bool), "Expected a boolean xcodegen setting.")
        if project.xcodegen:
            require(project.workflow == "signed" and not project.setup and not project.build,
                    "XcodeGen manages setup and build for the signed workflow.")
            require(isinstance(project.resources, list) and all(isinstance(s, str) and s for s in project.resources),
                    "Use an argument array for the optional resources command.")
            require(project.identity.startswith("Developer ID Application: "),
                    "Use a Developer ID Application signing identity.")
        else:
            require(all(isinstance(cmd, list) and cmd and all(isinstance(s, str) for s in cmd)
                        for cmd in (project.setup, project.build)), "Use argument arrays for setup and build.")
        if project.workflow == "rolling":
            for key, expected in (("SPARKLE_FEED_URL", project.feed), ("UPDATE_DOWNLOAD_URL_PREFIX", project.updates)):
                require(project.env(key) in ("", expected), f"{prefix}_{key} must use the Worker domain.")
        return project

    def env(self, key):
        return os.getenv(f"{self.prefix}_{key}", "")

    @property
    def feed(self):
        return self.domain + "/appcast.xml"

    @property
    def updates(self):
        return self.domain + "/updates"

    @property
    def app(self):
        return Path(f"dist/{self.name}.app")

    @property
    def derived_data(self):
        derived = self.env("DERIVED_DATA") or (".build/distribution" if self.xcodegen else "")
        require(derived, f"Run through the project's build wrapper to set {self.prefix}_DERIVED_DATA.")
        return Path(derived)

    @property
    def tools(self):
        return self.derived_data / "SourcePackages/artifacts/sparkle/Sparkle/bin"

    def update_info(self, version, build, channel):
        """Write and check the same signed feed policy in every distribution."""
        return {
            "CFBundleIdentifier": self.bundle_id, "CFBundleVersion": str(build),
            "CFBundleShortVersionString": version, self.channel_key: channel,
            "SUFeedURL": self.feed, "SUPublicEDKey": self.public_key,
            "SUEnableAutomaticChecks": True, "SUVerifyUpdateBeforeExtraction": True,
            "SURequireSignedFeed": True, "SURequireFeedBundleIdentifier": True,
            "SUAllowsPackageUpdates": False, "LSMinimumSystemVersion": self.minimum_os,
        }

    def base_version(self):
        if self.xcodegen and not self.version:
            match = re.search(r"""^\s*MARKETING_VERSION:\s*["']?(\d+\.\d+\.\d+)["']?\s*$""",
                              Path("project.yml").read_text(), re.MULTILINE)
            require(match, "Set MARKETING_VERSION in project.yml or version in release.toml.")
            return match[1]
        return self.version or tomllib.loads(Path("Cargo.toml").read_text())["package"]["version"]

    def build_floor(self):
        if not self.build_project:
            return "2"
        match = re.search(r"^\s*CURRENT_PROJECT_VERSION:\s*([0-9]+)\s*$",
                          Path(self.build_project).read_text(), re.MULTILINE)
        require(match, f"Missing CURRENT_PROJECT_VERSION in {self.build_project}")
        return match[1]

    def credentials(self):
        override = self.env("RELEASE_CREDENTIALS_DIR")
        if override:
            require(Path(override).is_absolute(), f"{self.prefix}_RELEASE_CREDENTIALS_DIR must be absolute.")
            return Path(override)
        directory = Path(self.credentials_dir).expanduser()
        return directory if (directory / self.marker).is_file() else None

    def distribution_env(self, version, build, channel=None):
        values = dict(DISTRIBUTION="1", CODE_SIGN_IDENTITY=self.identity, VERSION=version,
                      BUILD_NUMBER=str(build), NOTARY_PROFILE=self.notary_profile, SPARKLE_FEED_URL=self.feed,
                      SPARKLE_PUBLIC_ED_KEY=self.public_key, SPARKLE_KEY_ACCOUNT=self.account,
                      RELEASE_CREDENTIALS_DIR=str(self.credentials() or ""))
        if channel is not None:
            values["CHANNEL"] = channel
        require(all("\n" not in value for value in values.values()), "Expected single-line distribution settings.")
        return {f"{self.prefix}_{k}": v for k, v in values.items()}
