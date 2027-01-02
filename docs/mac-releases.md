# Mac releases and shared test infrastructure

Use this guide when adding Sparkle updates, signed disk images and automated
publication to an app. A [new Mac project](../README.md#mac-betas) can already
produce a beta ZIP without any of this infrastructure.

Project Kit can manage a Mac starter's build or call an app's existing
build scripts. It handles release selection, Apple and Sparkle credential
checks, notarization, DMGs, feed generation, publication to GitHub Releases
and Cloudflare R2, and live verification.

## Add signed updates to an XcodeGen app

Use an Apple silicon Mac with Xcode, mise, GitHub CLI and Node/npm.
[Pin the reviewed Project Kit commit and archive checksum](runner-ci.md#connect-the-app)
in the app before running any command with access to the release Keychain.
Use a registered distribution bundle ID. Every signed channel uses the
same ID. Debug and ad hoc builds omit the feed.

### Prepare a signing account

Use an existing Developer ID Application identity and a stored
`notarytool` profile (`REL` by default). For a dedicated signing Keychain,
use an owner-only directory outside the checkout with the team's identity
and profile already installed. The Keychain holds a separate Sparkle key
for each app. Back it up securely. To provision a **new, never shipped**
app, run this once on the signing Mac.

```sh
directory="$HOME/Library/Application Support/Release"
project-kit keychain generate-sparkle "$directory" notes
```

The command writes the new key directly to the dedicated Keychain,
refuses duplicate accounts and prints only the base64 public key. For an
existing installation, keep its public key and restore its matching
private key. Use `project-kit keychain import-sparkle DIRECTORY ACCOUNT`
with an existing export on standard input if needed. Interactive signing
also supports [Sparkle's login Keychain setup](https://sparkle-project.org/documentation/).
The installer never reads credentials.

### Generate and review

From a trusted `project-kit new mac` checkout with the matching bundle ID,
preview the changes. Supply the public value above as `SPARKLE_PUBLIC_KEY`.
Remove `--print` to apply the preview.

```sh
project-kit add mac-release --starter --print \
  --name Notes --bundle-id org.example.Notes --repo example/notes \
  --domain https://notes.example.org --account notes \
  --identity 'Developer ID Application: Example (TEAMID)' \
  --public-key "$SPARKLE_PUBLIC_KEY"
```

- `--starter` adds Sparkle and update commands to the stock Mac
  `project.yml` and `App/App.swift`. It refuses custom source. Run `mise build`
  on a developer Mac and commit the new `Package.resolved`.
- With `--existing-updater`, keep your existing Sparkle client and lockfile.
  Link Sparkle 2.11 or later and initialize it only in a distribution.
  Read the generated `channel_key` on first launch. Allow the `beta`
  channel only for subscribers and preserve their preference across installs.
- Managed builds use the app name for the Xcode project, scheme, executable
  and bundle filename. Set `MARKETING_VERSION` in `project.yml` or set
  `version` in `release.toml`. Use `--minimum-os` for a deployment target
  other than 15.0. The distribution uses Xcode's locked packages in
  `.build/distribution`, separate from SwiftDepot's writable development
  checkouts. Override with `NOTES_DERIVED_DATA` if needed.
- The staged bundle includes Sparkle's license and the Xcode package lock.
  `--resources scripts/notices.sh` calls a Bash script with the staged app
  and SourcePackages directory. `--background-svg` accepts 640×420 artwork
  and requires `rsvg-convert`. The default drag-to-Applications layout can
  be replaced with `scripts/dmg-settings.py`. Apps with custom entitlements,
  additional nested executables or other build systems should use the
  [custom build commands](#use-from-a-checkout).
- Use a bare HTTPS origin for the feed and downloads. The default
  `website/` contains an R2 Worker with channel redirects, byte-range
  downloads and no preview URLs. For a `*.workers.dev` origin the first
  label selects the Worker. Other origins create a custom-domain route
  when deployed. Use `--existing-website` to keep your compatible service.
  Run `npm --prefix website install --package-lock-only --ignore-scripts`
  and commit the lockfile. Run `npm --prefix website ci --ignore-scripts`
  and `npm --prefix website run build` to test and dry-run deployment.

### Stable and beta channels

Both signed installers use the same bundle ID, Sparkle public key and
`SUFeedURL`. Keep those values across upgrades. Each appcast entry gets a
unique, increasing `CFBundleVersion` across **both** channels. Use this
sequence for a new app, adjusting the numbers for an existing feed.

| Installer version | Build | Appcast entry | Eligible subscribers |
| --- | --- | --- | --- |
| `1.0.0-beta.1` | 2 | `<sparkle:channel>beta</sparkle:channel>` | Beta |
| `1.0.0` | 3 | Omit the channel element | Stable and Beta |
| `1.0.1-beta.1` | 4 | `<sparkle:channel>beta</sparkle:channel>` | Beta |

The app calls the stable choice `release`. It maps to Sparkle's
[default channel](https://sparkle-project.org/documentation/publishing/#channels).
In an existing updater, return an empty set from `allowedChannels(for:)`
for stable and `["beta"]` for beta. The latter includes the default channel.
Initialize the preference from the staged `channel_key` once, keep user
changes, and call `resetUpdateCycle()` when the selection changes. Choosing
stable while running a beta waits for a newer stable build. It never
downgrades the installed app. See the [starter client](../templates/mac-release/Updates.swift).

With the generated Worker, `/download/release` and `/download/beta` each
serve the newest installer for that channel or return 404 if it is empty.
`/download` prefers stable and falls back to beta. These are download links.
All signed copies check `/appcast.xml` for updates.

### Verify a local distribution

Review and commit the generated files. For the dedicated Keychain, use
`mise check-release-credentials --enable` once. It creates the app marker
only after checking Apple, the Sparkle signature and Developer ID.
Use `mise check-release-credentials` for the login Keychain or subsequent
checks. These checks never submit a build.

```sh
mise trial-release 1.0.0-beta.1 2
mise trial-release 1.0.0 3 --previous dist/trials/1.0.0-beta.1/appcast.xml
```

Trials require a clean, trusted local commit. They submit to Apple's
[notary service](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)
and verify the stapled app, DMG and [Sparkle feed](https://sparkle-project.org/documentation/customization/).
They never contact the production feed, publish to GitHub or write to R2.
Only a locally supplied and verified `--previous` feed is extended. Receipts
are resumable in `dist/trials/VERSION/work`. Trial versions do not reserve
production numbers and `publish` cannot use trial workspaces.

### Activate the update service

When ready for public downloads, sign in to Wrangler, verify the origin and
R2 binding and deploy the Worker once before preparing the first release.
Keep the bucket private. Skip bucket creation if it already exists.

```sh
cd website
npx --no-install wrangler r2 bucket create notes-updates
npm run deploy
```

Return to the app checkout. The new origin should return 404 for
`/appcast.xml` until the first publication. Review the commands below
before running `mise beta`. The generated tasks do not register a runner,
deploy the Worker or publish just by installing them.

If you deploy the site as part of a signed publication with
`NOTES_DEPLOY_SITE=1`, Project Kit retries a missing public feed for up
to five additional reads while the new route propagates. It leaves uploads
and deployment alone and rejects mismatched bytes immediately.

### Recheck a public download

Use `mise verify-download 1.0.0-beta.1` after publication or after a routing
change. For an existing integration, run `project-kit verify-download VERSION`.
This read-only check compares the live feed and final channel download
against the trusted files in `dist/releases/VERSION`. It checks the expected
redirect URL and SHA-256 without using a signing key or changing the service.
Use the most recent publication, since the feed changes with every release.
This check assumes the local release already passed signing and notarization.

## Run and test on a Mac mini

Use the [runner-ci setup guide](runner-ci.md) to give another app a
repository-scoped runner, a reusable GitHub Actions workflow and a
`project-kit test` command. The command joins or starts CI for the pushed
commit and verifies that the GUI tests ran. Apps share the Mac mini’s
graphical session lock. The optional `debug-app` commands coordinate a stable
signed launch path across worktrees. These features work without release
credentials or a publishing configuration.

## Automatic betas

After trying both channels and activating the update service, run
`project-kit add beta-ci --print` in the app checkout. Follow the
[Beta workflow guide](host-beta.md) to install the workflow, pin its
reviewed contents on the signing Mac and verify the connection. Enabling
automatic requests lets successful main pushes run `make beta` on that Mac.
The signed workflow picks the next beta sequence and build number, generates
notes if needed and publishes a GitHub prerelease and signed update.

Stable releases stay manual. Commit `docs/releases/VERSION.md`, let pending
betas finish and choose a build above both channels. Run
`mise release VERSION BUILD` to prepare, then `mise publish VERSION BUILD`
from the same clean main commit. Pause automatic requests before a stable
cut if you need to reserve a build number.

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
