# Mac releases and shared test infrastructure

Use this guide when adding Sparkle updates, signed disk images and automated
publication to an app. A [new Mac project](../README.md#mac-betas) can already
produce a beta ZIP without any of this infrastructure.

The app owns compilation, bundle contents, entitlements, artwork and the
website. Project Kit handles release selection, Apple and Sparkle credential
checks, notarization, DMGs, feed generation, publication to GitHub Releases
and Cloudflare R2, and live verification.

## Run and test on a Mac mini

Use the [runner-ci setup guide](runner-ci.md) to give another app a
repository-scoped runner, a reusable GitHub Actions workflow and a
`project-kit test` command. The command joins or starts CI for the pushed
commit and verifies that the GUI tests ran. Apps share the Mac mini’s
graphical session lock. The optional `debug-app` commands coordinate a stable
signed launch path across worktrees. These features work without release
credentials or a publishing configuration.

## Automatic betas

The [Beta workflow](host-beta.md) requests `make beta` from the host
after trusted main CI succeeds or on manual dispatch. Publishing runs on the signing
Mac, with a separate clone and credentials outside the shared CI guest.

## Use from a checkout

[Pin this repository](runner-ci.md#connect-the-app) by full commit and archive SHA-256 with mise.
Set `PROJECT_KIT_ROOT` to the extracted directory and run
`"$PROJECT_KIT_ROOT/project-kit"` in the **app checkout**. Hold the app’s build
lock for packaging and release commands. Start remote tests outside that lock.
Use Python 3.12, macOS with Xcode, GitHub CLI, Node/npm and a locked
`website/` project with Wrangler. The shared tool installs hash-pinned DMG build
dependencies into a separate virtual environment. Never run a moving branch
with access to release credentials.

For example, a project's `release.toml` can use the following shape.

```toml
workflow = "signed"
name = "Example"
prefix = "EXAMPLE"
bundle_id = "org.example.App"
repo = "example/app"
domain = "https://example.org"
bucket = "example-updates"
identity = "Developer ID Application: Example (TEAMID)"
account = "example"
public_key = "REPLACE_WITH_EXISTING_SPARKLE_PUBLIC_KEY"
credentials_dir = "~/Library/Application Support/Release"
marker = "example-enabled"
setup = ["scripts/build-app.sh", "--setup"]
build = ["scripts/build-app.sh", "--distribution"]
version = "1.0.0"
channel_key = "ExampleUpdateChannel"
```

Omit `version` to read `package.version` from Cargo.toml. Set `build_project` to
an XcodeGen project path for a rolling workflow's source build floor. The
wrapper supplies `EXAMPLE_DERIVED_DATA` with Sparkle 2 tools under
`SourcePackages/artifacts/sparkle/Sparkle/bin`. Use `distribution-env` to inspect
the public build settings. The build command receives those settings plus
`EXAMPLE_CHANNEL` and `CONFIGURATION` and must stage `dist/Example.app`.
Use `sign-sparkle APP --sign IDENTITY [codesign options]` before signing the
outer app. Supply a dmgbuild layout at `scripts/dmg-settings.py` that uses
`defines["app"]`. Optional `background_svg` requires rsvg-convert and supplies
`defines["background"]`.

## Release commands

**An unqualified `beta` builds and publishes immediately.** Run
`check-release-credentials` to check signing without publishing, or
`check-github` to check repository access alone. Credentials stay in the
Keychain. A project can opt into a dedicated keychain via its own marker file
in `credentials_dir` or an absolute `EXAMPLE_RELEASE_CREDENTIALS_DIR`. Each app
needs its own Sparkle account and matching public key. Keep the directory
owner-only and protect it as private signing material. The `keychain` command
provides `init`, `import-sparkle` (existing export on stdin), and `unlock`.

| Workflow | Commands and contract |
| --- | --- |
| `signed` | Release the clean tip of origin/main on Apple silicon. `beta VERSION BUILD` or `release VERSION BUILD` prepares and verifies only. Supply `docs/releases/VERSION.md`. `publish VERSION BUILD` verifies the same work directory again, publishes to GitHub and then R2, and checks the public channel redirect. |
| `rolling` | `beta`, `staging` or `promote` select versions across source, appcasts and local artifacts. Beta and promotion also include GitHub metadata. `publish beta\|staging\|release` retries a prepared update. `archive webkit\|chromium\|beta` packages a staged app. `appcast CHANNEL` prepares the feed. |

The signed workflow preserves the exact signed feed and keeps resumable
notarization receipts under `dist/releases/VERSION/work`. The app must require
signed feeds and bundle identifiers. The rolling workflow supports feeds with
signed enclosures and merges channel history in `dist/updates`. The build writes
`dist/release-source.json` with string fields `version`, `build`, and `commit`.
The optional `standalone_beta = true` adds a separate Beta installer on GitHub
and requires `CONFIGURATION=beta` and `dist/beta-release-source.json`. Chromium
uses `dist/chromium-release-source.json`. Neither alternate app enters the
in-place feed. Rolling publication deploys the Worker and verifies R2 before
GitHub. Staging skips GitHub.

## Development identity

Use `debug-identity` for debug builds only. It selects a single valid Apple
Development certificate by fingerprint. To choose explicitly, set
`EXAMPLE_CODE_SIGN_IDENTITY` or put one exact name or fingerprint on one line in
`~/.config/example/debug-signing-identity` or the shared
`~/.config/project-kit/debug-signing-identity`, in that order. The legacy
`~/.config/macos-release/debug-signing-identity` is the final fallback. The directory
respects `XDG_CONFIG_HOME`. Ambiguous or invalid selections fail. Use `-` for
ad hoc signing. CI defaults to ad hoc, as do developer Macs without an Apple
Development certificate, with a warning in the latter case.

Give each debug app and credential-reading helper a stable identifier distinct
from the distributed version. Keep checkout hashes in storage paths, separate
from code identity. Route debug configuration and Keychain services to their own
namespaces. Apple documents how [designated requirements](https://developer.apple.com/documentation/technotes/tn3127-inside-code-signing-requirements)
identify rebuilt apps and how [Keychain access controls](https://developer.apple.com/documentation/technotes/tn3137-on-mac-keychains)
work. The first access can still prompt. Changing identities, using ad hoc
signatures, or asking for a different resource can prompt again. This does
not grant permissions, change privacy settings, or sandbox untrusted checkouts.
