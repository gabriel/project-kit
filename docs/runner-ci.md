# Run and test macOS apps on a Mac mini

Give each trusted repository its own GitHub Actions runner under the standard
macOS login `runner-ci`. Each app builds independently. The reusable workflow
holds `~/Library/Caches/runner-mac-mini-session.lock` during `mise ci-test`
so only one project opens windows at a time. The release Mac and its signing
keys can stay separate.

To generate the caller or prepare a new Tart guest, see
[GitHub Actions, caches and Tart](ci.md). The manual steps here cover the
original Mac mini runner and apps with custom Debug and GUI tasks.

## Set up the host once per repository

1. Use an Apple Silicon Mac with Xcode and a graphical login as `runner-ci`.
   Keep personal data and distribution credentials out of this account.
   All runners under the same account can access its files. Only share it
   among repositories you trust equally.
2. For public projects, consider [GitHub’s self-hosted runner risks](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners).
   Require approval for **all outside collaborators** before registering a
   runner and review workflow changes before approving runs. The default
   workflow uses GitHub-hosted macOS for builds of external PRs.
3. In the app repository’s **Settings → Actions → Runners**, add a macOS ARM64
   runner. Follow GitHub’s download and checksum steps in a new private
   directory, for example `~/actions-runners/actions-runner-example-notes`.
   Run `./config.sh` for `https://github.com/example/notes` using the short-lived
   registration token. Keep the default labels and add `runner-ci` and
   `notes-isolated-account`. Substitute the repository name for `notes`.
   Give every registration its own working directory. Leave the service
   stopped until the guard is installed.
4. From a reviewed copy of Project Kit, run the following command. Replace
   the hostname, runner directory and repository with yours.

```sh
ssh runner-ci@mini.local \
  'cd ~/actions-runners/actions-runner-example-notes && /usr/bin/python3 - example/notes' \
  < "$PROJECT_KIT_ROOT/runner_setup.py"
```

[The installer](../runner_setup.py) checks the account and repository, uses
`./svc.sh install` if needed and loads the LaunchAgent in the login’s GUI
domain with `SessionCreate` disabled. Build, mise and Cargo caches live under
`~/Library/Caches/notes-ci` on the internal disk. The
[job-start hook](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/run-scripts)
is a standalone copy in the runner installation, outside the checkout.
It checks the actor, repository, caller workflow and event before job steps
run. It allows pushes to the default branch, branch dispatches and the
trusted actor’s same-repository PRs. Keep this hook in place even when using
workflow conditions.

For an organization, append `--actor LOGIN` to the remote command and pass
the same `actor` in the caller workflow. Use `--workflow public-ci.yml` or
`--branch trunk` for a different caller filename or default branch. The
defaults are `ci.yml` and `main`. Run the reviewed installer again to update
the hook. It refuses to change an active agent’s launch settings or replace
an unrelated hook. After stopping an idle service, wait until `launchctl print`
no longer finds it before running the installer. When adopting a runner with
working build storage, pass
`--keep-storage` on every installation to leave `BUILDS_ROOT`, `MISE_DATA_DIR`
and `MISE_CACHE_DIR` as configured. Check that the runner is online after
signing in.

## Connect the app

Pin the reviewed commit in `mise.toml` and the workflow. Replace both
placeholders below. To get the archive digest, run
`curl -fsSL https://codeload.github.com/gabriel/project-kit/tar.gz/FULL_COMMIT_SHA | shasum -a 256`.

```toml
[tools]
python = "3.12.14"

[tools."http:project-kit"]
version = "FULL_COMMIT_SHA"
url = "https://codeload.github.com/gabriel/project-kit/tar.gz/{{ version }}"
checksum = "sha256:ARCHIVE_SHA256"
format = "tar.gz"
strip_components = 1

[env]
PROJECT_KIT_ROOT = { value = "{{ tools['project-kit']?.path | default(value='') }}", tools = true }
```

A project that only needs remote tests can use a `release.toml` with just
`repo`. The other fields below enable
the optional Debug commands. Existing release projects already have them.

```toml
repo = "example/notes"
name = "Notes"
prefix = "NOTES"
bundle_id = "org.example.Notes"
```

Save the following as `.github/workflows/ci.yml`. The default branch must
contain the caller workflow before GitHub accepts manual dispatches. Let
active runs finish restoring the app when new commits arrive.

```yaml
name: Notes
on:
  pull_request:
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: read
jobs:
  macos:
    uses: gabriel/project-kit/.github/workflows/runner-ci.yml@FULL_COMMIT_SHA
    with:
      repository: example/notes
      app: Notes
      snapshots: notes-ui
```

The [workflow](../.github/workflows/runner-ci.yml) runs two app-owned mise
tasks. Define them alongside the local test command in `mise.toml`.

```toml
[tasks.test]
tools = { gh = "2.103.3" }
run = '"$PROJECT_KIT_ROOT/project-kit" test'

[tasks.ci-build]
run = "scripts/ci-build.sh"

[tasks.ci-test]
run = "scripts/ci-test.sh"
```

- `ci-build` runs on both kinds of Mac. Compile the app and its test host,
  sign Debug builds and run non-graphical checks. Use `PROJECT_KIT_RUNNER`
  (`self-hosted` or `github-hosted`) to scope hardware-dependent checks.
  The workflow also sets `MACOS_RELEASE_RUNNER` for existing scripts.
- `ci-test` runs only on the mini under the account-wide lock. Launch and
  quit the app, run its tests and propagate failures. Take any checkout
  locks inside this task. Leave the shared lock file in place.
- Omit `snapshots` for apps without images. With the example setting, save
  synthetic test windows in `dist/notes-ui/*.png`. The workflow uploads them
  for seven days and fails a successful test run that produced no PNGs.
- For comparison tests, set `snapshot-failures: notes-ui-diagnostics` to save
  the contents of `dist/snapshot-failures/` only when the test step fails.
  This directory may include nested images, diffs and logs.
- Set `timeout-minutes` when builds and the wait for a free session might
  exceed the default 120 minutes.

Sign in to GitHub CLI with access to run the workflow. Commit, push and run
`mise test` from the clean app checkout. It joins a live run or dispatches a
new one and checks the commit, runner labels and GUI step. The monitor refreshes
once a minute. If GitHub interrupts it, the command checks the same run and
can resume once. A rate-limited read waits for GitHub's retry time before a
single retry. Dispatch requests are never replayed. The command refuses to
dispatch recursively in Actions. For custom workflows, `project-kit test
--help` lists overrides for the workflow, detached default branch,
repository-specific label and required step name.

## Use the same session in an existing workflow

For a trusted job with custom runner labels, multiple build lanes or a
separate checkout, use the [composite action](../runner-ci/action.yml)
before checkout. Pin the action to a reviewed commit. Keep the caller’s
repository and event restrictions in place. The action checks the account
and graphical login once the job starts. The runner’s registration, access
policy and job-start hook control which jobs can start.

```yaml
steps:
  - uses: gabriel/project-kit/runner-ci@FULL_COMMIT_SHA
  - uses: actions/checkout@v5
    with:
      persist-credentials: false
  - run: ./scripts/build-tests
  - run: runner-ci-session ./scripts/run-tests
```

The action selects Apple Git and puts `runner-ci-session` on the job’s PATH.
Pass `with: { app: Notes }` to also set a persistent Cargo home in
`$BUILDS_ROOT/Machine/Notes/ci/cargo-home`. Omit the input to keep an existing
cache layout. Use `runner-ci-session COMMAND [ARG ...]` around each group of
GUI or Keychain operations, including cleanup. It waits on the same persistent
file as the reusable workflow and returns the command’s exit status. Avoid
nesting calls because the lock is exclusive. Keep compilation outside the lock.

## Optional stable Debug app

Use `project-kit debug-identity` when signing both the app and test host.
Give them the same Debug identifier, by default `org.example.Notes.debug`.
Before signing the ordinary app, embed the output of `debug-app data-id` in
its `NotesDataIdentifier` Info.plist key. Use this value to partition local
data by checkout. `debug-app --bundle-id ID --data-key KEY` supports apps
with existing conventions.

```sh
tool="$PROJECT_KIT_ROOT/project-kit"
app=dist/Notes.app
plutil -insert NotesDataIdentifier -string "$("$tool" debug-app data-id)" "$app/Contents/Info.plist"
# Sign the nested code and the app here.
"$tool" debug-app open
"$tool" debug-app quit
```

The shared path is `~/Library/Developer/Notes/Debug/Notes.app`. A checkout
can only restart or quit its own Debug session. The separate `quit-release`
operation targets the release identifier at that checkout’s exact
`dist/Notes.app` path. Direct Xcode launches bypass this coordination.

A hosted-test task can reuse that path after building and signing both
bundles. Supply your existing Xcode project, scheme, destination and derived
data arguments when invoking `test-without-building`.

```sh
tool="$PROJECT_KIT_ROOT/project-kit"
debug_app=$("$tool" debug-app path)
"$tool" debug-app smoke
"$tool" debug-app test "$signed_test_host" xcodebuild "${xcode_args[@]}" \
  CONFIGURATION_BUILD_DIR="${debug_app%/*}" test-without-building
```

`smoke` opens the ordinary app with fresh `NOTES_DATA_DIR` and
`NOTES_MODELS_DIR` directories, waits for launch and quits that process.
The app must honor these variables for data isolation. Optionally wait for
a file in the fresh data directory using `smoke --ready-file '{data_id}.sqlite'`.
The hosted command runs under the app lock. Its exit status propagates and
the previous Debug bundle is restored on success or failure.

## Add a second runner on a shared Mac

Use a separate runner installation, registration, checkout and writable build
directory for each worker. Keep the same repository guard and labels, and keep
the graphical session lock for all UI and Keychain work. A second checkout
can compile while the first is testing. Never share a Cargo target directory,
DerivedData or staged checkout between concurrent jobs.

To let four registrations share three concurrent job slots, install the
reviewed [runner_capacity.py](../runner_capacity.py) outside the checkout,
alongside the job-start guard. Append this command to **all four runners**
after all trust and storage checks. Reapply it when regenerating the guard.
Use a Python 3 interpreter installed on the runner.

```sh
/opt/homebrew/bin/python3 -I "$HOME/Library/Application Support/Tart CI/runner_capacity.py" reserve --slots 3
```

The hook records the Actions worker PID and start time under
`~/Library/Caches/runner-mac-mini-extra.slot`. It waits up to one hour for
any slot to become free. Use the same limit in every participating guard.
This allows two secondary registrations to proceed when original runners are
idle. A cancelled job needs no background monitor or completion hook. Do not
remove or replace the slot file while the runners are active.

### Limit per-revision Rust outputs

For Hancho-style worktrees that lock `build.lock` for the duration of a
build and put Cargo outputs in `Cargo`, run the following from a trusted
job-start hook before compiling. Set `worktree` to the physical build path
for that registration. Preview first and add `--apply` to remove the listed
cache entries. Use fixed crate names and a path from the runner configuration.

```sh
/opt/homebrew/bin/python3 -I "$HOME/Library/Application Support/Tart CI/runner_capacity.py" \
  trim "$worktree" hancho fritz-gguf
```

The helper skips busy worktrees. It considers only completed, hashed units
in the named crates under `Cargo/debug/build`. It keeps the newest 24 units
per crate and at least three of each fingerprint kind. This limits old revision
builds by count. Disk use varies with the size of those builds. Links, hidden
markers, unrecognized layouts, release products and shared package downloads
are left alone. Output lists the action, allocated bytes, newest file timestamp
in nanoseconds since the Unix epoch and path, separated by tabs.
