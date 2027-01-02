# GitHub Actions, Swift caches and Tart

Use hosted runners first. Use a dedicated Mac or Tart guest when several
equally trusted repositories build the same libraries, or tests need a
persistent graphical login.

## Add a workflow

Pick the command for your project.

```sh
project-kit new apple Notes --ci
project-kit new rust note-tool --ci
project-kit add ci ExistingApp
project-kit add swiftdepot MyLibrary --package .
project-kit add ci MyLibrary --tasks swiftdepot
```

Review and commit the generated files. The small `.github/workflows/ci.yml`
caller pins the [reusable workflow](../.github/workflows/runner-ci.yml) by
commit. It requests read access to repository contents, runs on pull
requests and pushes to `main`, and allows manual dispatch after it lands on
the default branch. No release configuration or signing secrets are needed.
For another branch or an existing workflow, use `--branch trunk` or
`--workflow checks.yml`. Project Kit leaves existing files alone.
Use `--print` to validate the local tasks and preview a caller on stdout
without creating or replacing a workflow.

For a Mac app with [signed Sparkle releases](mac-releases.md), follow
[`project-kit add beta-ci`](host-beta.md) to request a beta after the main
push checks pass. Keep the build and test workflow on its normal runner.
The separate Beta workflow sends a request to a dedicated listener on
the signing Mac. Never run the publishing task in a pull request job.

| Task set | Runs | Where to use it |
| --- | --- | --- |
| `mise` (default) | `mise build`, then `mise test` | Starters or custom projects with local build and test tasks |
| `swiftdepot` | `mise swiftdepot build`, then `mise swiftdepot test` | An adopted Swift package, or an Xcode scheme with a suitable default test destination |
| `gui` | `mise ci-build`, then `runner-ci-session mise ci-test` | Guarded Mac with a graphical login. Hosted fallback runs only `ci-build` |

Use `--runner macos-26` for Apple builds and `--runner ubuntu-24.04` for
Linux-compatible tasks. Rust starters default to Ubuntu. A task that calls
`project-kit test` dispatches CI itself. Use the GUI task set for those
apps so the workflow never dispatches another test run.

### Test-only Mac betas

New Mac starters include `mise beta-local`. It always builds an ad hoc
`dist/NotesBeta.zip` with a separate bundle ID and no update feed, even
when `mise beta` publishes signed releases. To save this ZIP as a GitHub
Actions artifact after tests, run the following in a trusted checkout.

```sh
project-kit add ci Notes --app Notes --beta-local
```

If a CI caller already exists, append `--print` and review its workflow
pin and `beta-local` input. Custom apps need a local `mise beta-local`
task that writes `dist/APPBeta.zip` matching `--app`. Keep this task
independent of release credentials, the publishing task and upload services.

The hosted macOS job saves the ZIP for seven days on successful
default-branch pushes and manual branch runs by the trusted actor.
Use `--actor LOGIN` for an organization. Pull requests skip packaging.
When [automatic signed publishing](host-beta.md) is enabled, only a
manual **CI** run produces this ZIP. A manual CI run cannot trigger a
signed release. Use **Beta** for signing host verification or publication.

### Adopt an existing GUI app

```sh
project-kit add swiftdepot Notes --project app/Notes.xcodeproj --scheme Notes
project-kit add ci Notes --runner tart-private --repo example/notes \
  --actor maintainer --tasks gui --app Notes --swift-cache
```

If the app already calls the Mac mini workflow, add `--print` to the
second command and compare the generated job with the existing one.
Keep the original filename, dependencies between jobs, contributor checks,
queue policy, timeout and snapshot settings. Change the reusable workflow
pin and enable `swift-cache: true`. The original `mini` runner default
keeps the existing label selection. Select a Tart pool only after checking
that every intended registration, including extra workers, has its label.

Keep the app's build locks, signing flags and test configuration. Within
`ci-build`, compile tests with `mise swiftdepot build-for-testing -- -destination 'platform=macOS'`.
Within `ci-test`, use `mise swiftdepot test-without-building -- -destination 'platform=macOS'`
with the same settings and products. Hold the shared GUI lock only for
window and Keychain operations. See [the Mac runner guide](runner-ci.md)
for Debug host swapping, snapshots and the original `mini` labels.

Adding a workflow never rewrites an app's build scripts. If you already
have custom jobs, you can keep them and add this step **after checkout**
and before installing tools on macOS.

```yaml
- uses: gabriel/project-kit/swift-cache@c8459cf3b445b102a4a360a4d54f89c692206b17
  with:
    hosted-cache: 'false'
```

Use the new standalone task, or adapt the existing scripts to consume the
paths below. Older copies of generated tasks stay local to their apps.
Review the diff before porting changes. If an app already stores its own
products alongside dependencies, give SwiftDepot a separate shared root.

## What can be reused

| Environment variable | Contents | Lifetime |
| --- | --- | --- |
| `SWIFTDEPOT_CACHE` | Verified Git sources, artifacts, prebuilts and graph receipts | Shared across trusted apps in one visibility group |
| `PROJECT_KIT_XCODE_CACHE` | Xcode compilation cache | Shared within a visibility group and toolchain |
| `PROJECT_KIT_BUILD_DIR` | Writable package copies, SwiftPM scratch and DerivedData | Private to a repository, runner, job, checkout path and toolchain |

On self-hosted Macs the first two live under
`${PROJECT_KIT_CACHE_ROOT:-$HOME/Library/Caches/project-kit}/public` or
`private`. The third lives under
`${BUILDS_ROOT:-$HOME/Builds}/Machine/ProjectKit/worktrees/<id>` outside
the checkout. The action refreshes its `.active` marker before the build.
Each Apple starter also separates macOS, simulator and Core test outputs.
Use distinct runner names and checkouts. Give simultaneous custom builds
different scratch and DerivedData directories. Keep Cargo targets private.

[SwiftDepot](https://github.com/gabriel/swift-depot) reuses matching Git URLs
and revisions even across different dependency graphs. Each new graph can
still need one native resolution. Commit the actual `Package.resolved` files
after `mise resolve` or `mise swiftdepot resolve`. A local-only graph can have
no pins. An offline miss fails without choosing new versions. Enable
`SWIFTDEPOT_OFFLINE=1` only for validated graphs. Reserve
`SWIFTDEPOT_INCREMENTAL=1` for trusted private scratch on a filesystem with
reliable timestamps.

For Debug builds the generated adapter sets Xcode's
`COMPILATION_CACHE_ENABLE_CACHING` and `COMPILATION_CACHE_CAS_PATH` and maps
checkout-specific Swift package and project prefixes. This lets equivalent
compiler inputs match across apps. SDK, architecture, flags and source
changes can still cause misses. Starter betas and archives skip these flags.
A standalone Swift package uses its own persistent SwiftPM build tree.

On hosted machines the action uses `RUNNER_TEMP`. Only public default-branch
pushes and same-repository PRs in public repositories use the
[GitHub cache](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching)
for SwiftDepot. It is scoped to that repository. The key includes the
toolchain and dependency inputs. A partial match can seed verified objects
for a new graph. Forks can read base-branch caches through other workflows.
For public apps that access any private packages, use `--no-hosted-cache`
or set `hosted-cache: false` in the caller. Never store credentials there.
No compiler cache, DerivedData or VM store is uploaded by this action.
Use `--no-swift-cache` with the mise task set to omit the entire step.

## Prepare the host

Read [GitHub's self-hosted runner guidance](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners)
before registering a runner. Prefer GitHub-hosted checks for public projects.
All jobs under the same guest login can reach its files and Keychain. Labels
and separate directories only route work and organize caches. Use separate
guests and storage for different trust levels. Keep personal data, release
credentials, host mounts and production runners out of the base image.

1. On an Apple Silicon Mac, install [Tart](https://tart.run/quick-start/).
   Prepare a clean local macOS image with a standard `runner-ci` user,
   Git, Xcode with Swift 6.3+, required SDKs and Project Kit. Finish Xcode
   first launch. Shut down the base **before** registering any runners.
2. Preview the plan, then apply it on the host. Adjust `--cpu`, `--memory`
   (MB) and `--display` to fit the host and any snapshot baselines.

```sh
project-kit ci vm swift-ci --base clean-xcode
project-kit ci vm swift-ci --base clean-xcode --cpu 8 --memory 8192 --display 1600x1000pt --apply
```

The command clones only a stopped local Mac, disables automatic pruning,
refuses existing destinations and verifies the stopped clone. It leaves a
partial clone in place for inspection if configuration fails. Start it in
the foreground with the printed `tart run` command. No host service is
installed. Sign in as `runner-ci` in the guest.

## Prepare each guest runner

1. For each repository, use **Settings → Actions → Runners** to download
   and verify the macOS ARM64 runner in its own private installation
   directory. Give each registration a unique name and work directory.
   For public repos require approval for all outside collaborators and
   review code and workflow changes before permitting any run.
2. Preview from that installation. Keep the repository, trusted GitHub
   login, workflow, branch and pool consistent with the generated caller.
   Use `tart-private` for private repositories and `tart-public` for public
   ones. The actor defaults to the owner. Organizations need `--actor LOGIN`.
3. Run the printed `./config.sh` command once. Keep the default labels plus
   `runner-ci`, `notes-isolated-account` and the selected pool. Enter GitHub's
   short-lived token at the interactive prompt. Keep the runner stopped.
4. Run the same Project Kit command with `--apply` inside the guest.

```sh
project-kit ci runner example/notes --runner tart-private --actor maintainer --slots 2
project-kit ci runner example/notes --runner tart-private --actor maintainer --slots 2 --apply
```

Apply verifies the registration, installs the
[job-start hook](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/run-scripts)
outside the checkout and loads the runner's per-user LaunchAgent in the GUI
login. Verify the labels and online status on GitHub. The hook checks the
account, repository, visibility, workflow, actor and triggering actor.
It admits trusted default-branch pushes, branch dispatches and the trusted
actor's own same-repository PRs. Other PRs use hosted macOS in the generated
workflow. A visibility mismatch fails the check.

Use the same optional `--slots N` across all participating registrations
in the login. This limits whole jobs, including time waiting for the GUI.
Start conservatively and measure memory pressure and queueing before
increasing it. The [capacity helper](runner-ci.md#add-a-second-runner-on-a-shared-mac)
reclaims slots using worker identity. The session lock still limits graphical
work to one job.

Use `--keep-storage` to preserve existing build and mise paths. For shared
storage on a mounted guest disk, give each runner the same existing absolute
`--cache-root` outside runner installations. The hook checks that the
directory is present and writable. Keep any site-specific mount identity,
encryption or disk-space checks. The installer refuses a different existing
guard or capacity helper. Review custom hooks manually and prepare a fresh
installation for changes. Never clone a registered runner.

## Check the result

1. Compare locked URL and revision pairs, then pilot two equally trusted
   apps with the same Xcode, destination, configuration and compiler options.
2. Build the first app, then the second with fresh DerivedData. Look for
   fewer fetched pins in the GitHub step summary. The first build of a
   distinct graph can report `missing_graph` while fetching zero pins.
   A repeat on the same runner should report `workspace_hit`.
3. For compiler diagnostics use `mise swiftdepot build -- -configuration Debug
   COMPILATION_CACHE_ENABLE_DIAGNOSTIC_REMARKS=YES -showBuildTimingSummary`.
   Compare the library targets and wall time as well as total hits, which
   include SDK modules. Vary one pin and check that changed code rebuilds.
4. Track time before a job starts, compile time and time inside the GUI
   step separately. Repeat under similar load. Keep the shared cache only
   where saved work outweighs verification, disk and contention costs.

Inspect space while jobs are idle with `swiftdepot --cache "$SWIFTDEPOT_CACHE"
cache inspect` and preview cleanup with `swiftdepot --cache "$SWIFTDEPOT_CACHE"
cache prune --dry-run`. Keep active worktrees and the live compiler store
intact. To roll back a trial, restore the previous caller and build tasks.
