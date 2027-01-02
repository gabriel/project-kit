# Project Kit

Start a Mac app, an iOS app, a shared SwiftUI app or a Rust CLI from one
command. Each project gets editable source, a test, a local Git repository
and its own [mise](https://mise.jdx.dev/) tasks. Build it on another machine
without keeping a copy of the generator around.

## Install

Install the CLI from the [Homebrew tap](https://github.com/gabriel/homebrew-tap).
Homebrew also installs mise and Python.

```sh
brew install gabriel/tap/project-kit
project-kit --version
```

Run `project-kit --help` for all commands. Upgrade with
`brew upgrade gabriel/tap/project-kit`. To install manually, download the CLI
archive and its checksum from [Releases](https://github.com/gabriel/project-kit/releases/latest).
Verify the download with `shasum -a 256 -c project-kit-*.tar.gz.sha256`, extract
the archive and put a symlink to its `project-kit` executable on your `PATH`.
Keep the extracted files together. You'll need Python 3.11+ and mise.

## Start a project

Install Git. For the default Apple setup, use an Apple Silicon Mac with
macOS 15 or later and Xcode with Swift 6.3 or newer and the SDKs for your
platforms. Try a shared Mac and iOS app from any directory.

```sh
project-kit new apple Notes --bundle-id com.example.Notes
cd Notes
mise install
mise build
mise test
mise dev
```

If mise asks for trust, review the generated `mise.toml` and run `mise trust`.
Use your registered bundle ID for distribution. Omit `--bundle-id` for a
local experiment. The destination must be new or empty. To keep a different
directory name, pass `--name Notes`. Project Kit initializes `main` locally
and leaves committing, creating a remote and publishing to you.

Pick one starter and run the remaining tasks from its directory.

| Create | What you get | Distribution |
| --- | --- | --- |
| `project-kit new mac Notes` | SwiftUI Mac app | `mise beta` |
| `project-kit new ios Pocket` | SwiftUI iPhone app | `mise testflight` |
| `project-kit new apple Sketch` | One SwiftUI app targeting macOS and iOS | `mise beta` and `mise testflight` |
| `project-kit new rust note-tool` | Cargo binary with a locked toolchain | `mise release` builds an optimized local binary |

Use `mise tasks` to list commands. For Apple projects, edit `project.yml` and
run `mise setup` to regenerate the Xcode project. `mise dev` opens it in Xcode.
`mise build` builds each selected platform. `mise mac-build` and `mise ios-build`
target the Mac and iOS Simulator individually. `mise test` exercises the Swift
package in `Core/` without launching the app. For Rust, edit `src/main.rs`,
run `mise dev Ada` to pass an argument and use `mise test` for the Cargo tests.

## GitHub Actions

Include a pinned build and test workflow with `--ci`, or add it to a trusted
checkout that already defines `mise build` and `mise test`.

```sh
project-kit new apple Sketch --ci
project-kit add ci Notes
```

Review and commit `.github/workflows/ci.yml`. Apple projects run on hosted
macOS and Rust starters on Ubuntu. New Apple starters with SwiftDepot reuse
package downloads and report fetches in the job summary. For cross-repository
reuse, configure trusted builds on the same Mac to share SwiftDepot's store
and Xcode's compilation cache. Every runner gets its own build directory.

See [GitHub Actions, caches and Tart](docs/ci.md) for existing Swift packages,
GUI tests, host and guest setup, and how to measure cache reuse.

## Swift packages in Apple apps

New Mac, iOS and shared Apple projects use [SwiftDepot 0.2.3](https://github.com/gabriel/swift-depot/releases/tag/v0.2.3).
`mise install` installs the pinned CLI and verifies its checksum. Each build,
Core test, local beta and iOS archive gets a private package directory under
`.build/swiftdepot/`. Projects and worktrees share downloaded dependencies
in `~/Library/Caches/swiftdepot`. Set `SWIFTDEPOT_CACHE` to change that path.

Run `mise build` and `mise test` on a fresh checkout. The starter builds without
a `Package.resolved` file. When only `Core` brings in remote dependencies,
SwiftDepot can use `Core/Package.resolved` directly. A shared Xcode lockfile
inside the generated `.xcodeproj` takes precedence for app builds.

After changing dependencies in `Core/Package.swift` or `project.yml`, run
`mise resolve`. Review and commit the lockfiles SwiftPM and Xcode produce.
The rest of the generated Xcode project stays ignored.

After an online build and test, try `SWIFTDEPOT_OFFLINE=1 mise build` or
`SWIFTDEPOT_OFFLINE=1 mise test` with the same toolchain and dependencies.
For a single native build, use `PROJECT_KIT_SWIFTDEPOT=0 mise build`.
On Intel Macs or older toolchains with Xcode 26+, start with
`project-kit new mac Notes --no-swiftdepot` to omit the SwiftDepot install.
The same flag works for `ios` and `apple`. For a project you already have,
[add a SwiftDepot task](#use-swiftdepot-in-an-existing-app).

## Use SwiftDepot in an existing app

From a trusted checkout, add a standalone mise task. It leaves your existing
build, signing and release tasks, tool pins and lockfiles alone.

```sh
project-kit add swiftdepot
mise swiftdepot build
mise swiftdepot --json-stats
```

Review and commit `mise-tasks/swiftdepot`. The task pins SwiftDepot with the same
version and checksum as new Apple projects. Teammates only need mise, Python 3
and the [Apple toolchain](#start-a-project). If automatic tool installation is
disabled, run `mise install --include-task-tools` first.

Project Kit looks for an Xcode project or workspace in the checkout root,
then one directory below it, and considers a root `Package.swift`. It asks
you to choose when there are multiple candidates or shared schemes. Generate
any missing Xcode project first. You can also select a target explicitly.

```sh
project-kit add swiftdepot Notes --project app/Notes.xcodeproj --scheme Notes
project-kit add swiftdepot Suite --workspace Suite.xcworkspace --scheme "Suite Mac"
project-kit add swiftdepot Library --package Client --local-package ../Shared
```

Paths are relative to the checkout, except `--local-package` which is relative
to `--package`. Repeat it for each local SwiftPM dependency, including transitive
ones. Xcode projects declare their own local packages.

Run the task from the checkout. Put SwiftDepot flags before the action and
native build or test arguments after it.

```sh
mise swiftdepot build -- -configuration Debug -destination 'generic/platform=iOS Simulator'
mise swiftdepot --offline build -- -destination 'platform=macOS'
mise swiftdepot build-for-testing -- -destination 'platform=macOS'
mise swiftdepot test-without-building -- -destination 'platform=macOS'
mise swiftdepot test -- --filter ParserTests   # standalone Swift package
mise swiftdepot --incremental build
```

- `mise swiftdepot` prints the private package path for an existing build
  script. `build` and `test` pass it straight to Xcode or SwiftPM with locked
  resolution. Keep any app-specific setup or build wrapper around the task.
- For new remote dependencies or a missing required lock, run
  `mise swiftdepot resolve` to let the native resolver select versions.
  Review and commit the resulting lockfiles. A local-only graph needs no
  lockfile. Xcode can also use the lock of a sole local package.
- Change the shared cache with `SWIFTDEPOT_CACHE`. Give concurrent builds
  separate `SWIFTDEPOT_SCRATCH` directories (default `.build/swiftdepot/app`).
  Ignore generated build outputs in Git. Use `--incremental` only in trusted
  private workspaces with reliable timestamps, such as local APFS.
- `--offline` requires a previously validated graph and applies to restore.
  The subsequent build has its own network behavior. The equivalent environment
  variables are `SWIFTDEPOT_OFFLINE=1` and `SWIFTDEPOT_INCREMENTAL=1`.

### Keep an existing build script

If your script already sets up the app, restore once inside its build lock
and pass the path to the same project and scheme you configured.

```sh
set -eu
packages="$(mise swiftdepot)"
xcodebuild -project app/Notes.xcodeproj -scheme Notes \
  -clonedSourcePackagesDirPath "$packages" \
  -onlyUsePackageVersionsFromResolvedFile -skipPackageUpdates build
```

For a standalone Swift package, pass `--scratch-path "$packages"` and
`--force-resolved-versions` to `swift build` or `swift test`.

### Measure the whole build

`mise swiftdepot --json-stats` times the restore. Xcode still loads the
package graph, and verifying an existing checkout can add time to a small
edit. Before changing your default workflow, compare your usual command with
`time mise swiftdepot build` using matching flags and warm download caches.
Use separate build directories and compare fresh builds, repeated builds
without changes, and rebuilds after the same source edit.

## Mac betas

In a fresh Mac project, `mise beta` produces `dist/NotesBeta.zip` with a
separate `.beta` bundle identifier. The default ad hoc signature is for
local testing. To distribute a notarized ZIP, set both `MAC_DEVELOPER_ID`
(the full Developer ID Application identity) and `MAC_NOTARY_PROFILE`
(a notarytool Keychain profile). The task signs, submits to Apple, staples
and validates the ticket before packaging. You decide where to share the ZIP.

**Adding a configured `release.toml` changes `mise beta` to build and publish
immediately** through the signed or rolling Mac workflow. Set up the
[app build wrapper, signing and publishing services](docs/mac-releases.md)
and pin Project Kit first. For a signed feed, `mise beta VERSION BUILD`
prepares the release without publishing.

### Signed Mac updates

Use `project-kit add mac-release --help` for an XcodeGen app. Choose
`--starter` to add Sparkle to a fresh Mac starter or `--existing-updater` for
an app with its own update UI. Preview the configuration with `--print`.
Project Kit signs the staged app and its Sparkle helpers, notarizes and
staples the app and installer, and verifies a signed, bundle-bound appcast.

Follow the [setup and trial guide](docs/mac-releases.md#add-signed-updates-to-an-xcodegen-app).
`mise trial-release 1.0.0-beta.1 2` exercises the pipeline on a clean local
commit. It submits to Apple and keeps the results in `dist/trials/`.
It doesn't publish a release or require a running update service.
After publication, use `mise verify-download VERSION` to compare the public
feed and installer with the latest prepared release without publishing again.

### Stable releases and automatic betas

[Stable and beta installers](docs/mac-releases.md#stable-and-beta-channels)
share one signed Sparkle feed. The first signed install sets the default
channel. Users can opt into beta updates and still receive stable releases.
Publish stable builds explicitly with `mise release VERSION BUILD` followed
by `mise publish VERSION BUILD`.

For a test ZIP without publication, run `mise beta-local`. To build it
automatically after hosted tests, use [`project-kit add ci Notes --app Notes --beta-local`](docs/ci.md#test-only-mac-betas).

For an app with signed releases and a main push workflow, preview and add
the separate GitHub Actions workflow for betas.

```sh
project-kit add beta-ci Notes --print
project-kit add beta-ci Notes
```

The workflow requests a beta from a dedicated signing Mac. Follow
[host setup and verification](docs/host-beta.md) before enabling the
`PROJECT_KIT_AUTO_BETA` repository variable. Every qualifying push can
**publish a new beta**. Signing credentials stay off GitHub Actions.

## iOS TestFlight

Create an [App Store Connect app record](https://developer.apple.com/help/app-store-connect/create-an-app-record/add-a-new-app/)
for the release bundle ID and sign into the team in Xcode. Customize the
starter icon in `AppIcon.icon`. Use an unused positive build number.

```sh
export IOS_TEAM=ABCDE12345
export IOS_BUILD_NUMBER=17
mise testflight
```

This archives for an iOS device and **uploads an internal-only build**.
For automated signing, set `IOS_API_KEY_PATH`, `IOS_API_KEY_ID` and
`IOS_API_ISSUER_ID` together. Keep the private key outside the checkout.
Mac signing, Sparkle and website settings are independent of TestFlight.

Use `mise ios-archive` to stop before uploading. Project Kit checks the
signature metadata, team, bundle ID and build number before export. An
archive in `dist/ios/BUNDLE_ID/BUILD.xcarchive` is never silently replaced.
If upload fails, [check App Store Connect](https://developer.apple.com/help/app-store-connect/manage-builds/upload-builds/)
before running `mise ios-upload` with the same settings. After processing,
[assign the build to internal testers](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers/).

## Add distribution tasks to an existing app

Use `project-kit add` to install a file task in a trusted app checkout.
Omit the directory to use the current one. The command checks for conflicting
tasks and aliases, then writes an executable under `mise-tasks/`. Your existing
`mise.toml` stays intact. Review and commit the new file with your app.

```sh
project-kit add mac Notes --wrapper scripts/with-build.sh
project-kit add ios Pocket --project app/Pocket.xcodeproj --scheme Pocket --bundle-id org.example.Pocket
```

- Mac apps need a [release.toml](docs/mac-releases.md#use-from-a-checkout).
  Omit `--wrapper` if the project already supplies its build lock and settings.
- For iOS you can substitute `--workspace` for `--project`. The generated task
  accepts `--archive-only` or `--upload-only`. If you already have
  `mise ios-archive` and `mise ios-upload`, use `project-kit add ios Pocket` with
  no other flags. It runs the app's own tasks in order, keeping their signing
  and distribution settings. A failed archive stops the upload.
- For shared commands, [pin the tool by commit and checksum](docs/runner-ci.md#connect-the-app)
  and set `PROJECT_KIT_ROOT` in the app. For local testing, the tasks can
  also find `project-kit` on `PATH`. The Mac task recognizes older
  `MACOS_RELEASE_ROOT` pins. Keep release credentials away from moving branches.

## Project Kit development

In a source checkout, `mise new` and `mise add` run the local `./project-kit`.
The `mise build` alias packages the committed CLI for the reusable workflow.
Run `mise test` for the Python suite and Swift type check. Run `mise smoke`
on a Mac to generate temporary Apple and Rust projects, compile both, run
their tests and verify the locally signed beta. Neither command uploads an app.

To build a CLI release, commit the new `VERSION` and run the following on
the commit you plan to tag. Packaging always uses the committed files.

```sh
mise package
mise smoke "dist/project-kit-$(cat VERSION).tar.gz"
```

Tag that commit as `vX.Y.Z` and attach the archive and its `.sha256` file
from `dist/` to the GitHub release. Update the URL and SHA-256 in the tap's
`Formula/project-kit.rb` and run `brew test gabriel/tap/project-kit` on the
new install.

Project Kit builds on [macos-release](https://github.com/gabriel/macos-release),
which remains available at its original URL for existing consumers. New
integrations can use the [Mac mini runner](docs/runner-ci.md) and
[host beta publisher](docs/host-beta.md) from this repository. Derived from
the AGPL-3.0 tooling in Hancho and Fritz. See [LICENSE](LICENSE).
