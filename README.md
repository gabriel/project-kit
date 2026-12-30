# Project Kit

Start a Mac app, an iOS app, a shared SwiftUI app or a Rust CLI from one
command. Each project gets editable source, a test, a local Git repository
and its own [mise](https://mise.jdx.dev/) tasks. Build it on another machine
without keeping a copy of the generator around.

## Start a project

Install Git and mise. Apple projects also need Xcode 26 or later with the
SDKs for your target platforms. From a directory where you keep projects,
try a shared Mac and iOS app.

```sh
git clone https://github.com/gabriel/project-kit.git
./project-kit/project-kit new apple Notes --bundle-id com.example.Notes
cd Notes
mise install
mise build
mise test
mise dev
```

Use your registered bundle ID for distribution. Omit `--bundle-id` for a
local experiment. The destination must be new or empty. To keep a different
directory name, pass `--name Notes`. Project Kit initializes `main` locally
and leaves committing, creating a remote and publishing to you.

From the Project Kit checkout, `mise new` is shorthand for `./project-kit new`.
Pick one starter and run the remaining tasks from its directory.

| Create | What you get | Distribution |
| --- | --- | --- |
| `mise new mac ../Notes` | SwiftUI Mac app | `mise beta` |
| `mise new ios ../Pocket` | SwiftUI iPhone app | `mise testflight` |
| `mise new apple ../Sketch` | One app targeting macOS and iOS | Both |
| `mise new rust ../note-tool` | Cargo binary with a locked toolchain | `mise release` builds an optimized local binary |

Use `mise tasks` to list commands. For Apple projects, edit `project.yml` and
run `mise setup` to regenerate the Xcode project. `mise dev` opens it in Xcode.
`mise build` builds each selected platform. `mise mac-build` and `mise ios-build`
target the Mac and iOS Simulator individually. `mise test` exercises the Swift
package in `Core/` without launching the app. For Rust, edit `src/main.rs`,
run `mise dev Ada` to pass an argument and use `mise test` for the Cargo tests.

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

## Add tasks to an existing app

From Project Kit, use `mise add` to install a file task in a trusted app
checkout. The command checks for conflicting tasks and aliases, then writes
an executable under `mise-tasks/`. Your existing `mise.toml` stays intact.
Review and commit the new file with your app.

```sh
mise add mac ../Notes --wrapper scripts/with-build.sh
mise add ios ../Pocket --project app/Pocket.xcodeproj --scheme Pocket --bundle-id org.example.Pocket
```

- Mac apps need a [release.toml](docs/mac-releases.md#use-from-a-checkout).
  Omit `--wrapper` if the project already supplies its build lock and settings.
- For iOS you can substitute `--workspace` for `--project`. The generated task
  accepts `--archive-only` or `--upload-only`. If you already have
  `mise ios-archive` and `mise ios-upload`, use `mise add ios ../Pocket` with
  no other flags. It runs the app's own tasks in order, keeping their signing
  and distribution settings. A failed archive stops the upload.
- For shared commands, [pin the tool by commit and checksum](docs/runner-ci.md#connect-the-app)
  and set `PROJECT_KIT_ROOT` in the app. For local testing, the tasks can
  also find `project-kit` on `PATH`. The Mac task recognizes older
  `MACOS_RELEASE_ROOT` pins. Keep release credentials away from moving branches.

## Project Kit development

Run `mise test` for the Python suite and Swift type check. Run `mise smoke`
on a Mac to generate temporary Apple and Rust projects, compile both, run
their tests and verify the locally signed beta. Neither command uploads an app.

Project Kit builds on [macos-release](https://github.com/gabriel/macos-release),
which remains available at its original URL for existing consumers. New
integrations can use the [Mac mini runner](docs/runner-ci.md) and
[host beta publisher](docs/host-beta.md) from this repository. Derived from
the AGPL-3.0 tooling in Hancho and Fritz. See [LICENSE](LICENSE).
