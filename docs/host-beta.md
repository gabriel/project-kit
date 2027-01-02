# GitHub Actions beta releases

After the main push checks pass, GitHub can ask a dedicated Mac to build,
sign and **publish** the next beta. Publishing runs through `make beta`
on the Mac. Pull requests continue to use the ordinary build and test jobs.

## Generate the workflow

Start in a trusted Mac app checkout with [signed releases](mac-releases.md),
a working update service, and `main` as the default branch. Verify that
`release.toml` names the correct GitHub repository and that the local
`mise beta` task calls its publisher. A fresh starter only creates a ZIP.
Add [build and test CI](ci.md) if the app has no push workflow yet.

```sh
project-kit add beta-ci --print
project-kit add beta-ci
```

The preview prints the exact `.github/workflows/beta.yml`. The installer
preserves existing files. It creates a Makefile if missing. If you have
one already, add this target or review the existing target before continuing.

```make
.PHONY: beta
beta:
	@mise run beta
```

Check `make -n beta` in the trusted checkout. Review and commit the
workflow and Makefile. The command never registers a runner, installs a
service or publishes a build. Automatic requests are off until enabled.

The default trigger is the display name of `.github/workflows/ci.yml`.
Give each push workflow a distinct, simple top-level `name:` on one line.
For an organization, supply the trusted maintainer's login with `--actor`.
For custom or path-filtered CI, list each filename with `--workflow`.
Use the same options for preview, installation and host configuration.

```sh
project-kit add beta-ci --actor alice --workflow mac.yml --workflow tests.yml
```

Automatic requests use [`workflow_run`](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)
after successful main pushes.
For projects with multiple path-filtered workflows each completion can send
a request. The host requires at least one configured push workflow and every
push run on the current SHA to have succeeded, including for manual publication.
No matching push check means no publication. An automatic request that arrives
early skips publication and lets the last successful completion try again.
Newer main commits supersede waiting work. Publishers already started finish.

## Trust boundary

Review [GitHub's guidance on self-hosted runners](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners).
Keep the signing account off general-purpose CI. Register a dedicated listener
per repository with `--no-default-labels` and a unique label. Require approval
for all outside contributors on public repositories. Restrict write access to
trusted maintainers. Never approve an untrusted workflow for a release runner.
Labels alone do not enforce authorization.

The **Tart CI Release Runner** launcher uses a clean environment and a macOS
sandbox. It gives its listener a private runner directory, a write-only
request channel and read-only results. It does not grant access to app
checkouts, signing directories or the host GitHub configuration. Job-start
checks reject other workflows. The listener never checks out app code.
The sandbox profile depends on macOS system interfaces. Retest isolation and
connectivity after OS or runner upgrades.

**Tart CI Beta Publisher** runs separately on the Mac when launchd sees a
nonempty request directory. It accepts only numeric run IDs and attempts.
The host queries GitHub itself for the live job, runner, actor, event,
reviewed workflow blob, SHA and push results. It never executes runner input,
reads ticket contents or downloads CI artifacts. Only the private host
checkout runs app code. Protect main and review all dependencies accordingly.
The host holds one lock across apps. Public Actions logs receive progress and
the outcome. Full build and signing output stays private.

## Provisioning

Use the signing account with working GitHub CLI, Git, Xcode, mise, deployment
and release credentials. Set up the following private directories with mode
700. Keep all settings and state outside source control.

* `~/Library/Application Support/Tart CI/Betas` contains the reviewed
  `host_beta.py`, executable `Tart CI Beta Publisher`, `config.json` and
  one `OWNER/REPO/state.json` per app.
* `~/.local/share/tart-release-runners` contains `tools/` with the four
  listener files from `beta-runner/` (launcher, sandbox profile, guard and
  request scripts). For each repository name create `NAME/runner`,
  `NAME/home`, `NAME/temp`, `inbox/NAME` and `results/NAME`. Preserve case.
* Give each app a clean dedicated HTTPS clone on local branch main, with
  `https://github.com/OWNER/REPO.git` as origin. Trust the reviewed mise
  configuration and check release credentials in that clone.

A reviewed Project Kit checkout or unpacked CLI archive contains the
publisher and `beta-runner/` files. As the signing user in the reviewed app checkout,
print the entry for the private publisher's `apps` array. Supply the
absolute path of the separate signing clone. Keep the repo name's case
in the path. The runner name and label use the lowercased repo name.

```sh
project-kit add beta-ci --host-config "$HOME/.local/share/tart-betas/notes"
```

This only prints JSON. It checks that the generated workflow matches the
working file and the Git blob in `HEAD`. Compare `workflow_blob` with
`git rev-parse HEAD:.github/workflows/beta.yml` on the reviewed commit.
Review any change before replacing the pin. The Beta workflow uses job
name `Host beta` and run name
`Beta SHA (workflow_run)`, `Beta SHA (workflow_dispatch)` or `Beta SHA (verify)`.

Here is a minimal private configuration. When adding another app, preserve
existing entries, queues, state and credentials.

```json
{
  "volume": "/Volumes/External",
  "queue": "/Users/release/.local/share/tart-release-runners",
  "apps": [{
    "repo": "example/notes",
    "actor": "example",
    "runner": "host-beta-notes",
    "workflow_blob": "REVIEWED_BETA_YML_BLOB",
    "workflows": [".github/workflows/ci.yml"],
    "checkout": "/Users/release/.local/share/tart-betas/notes",
    "mise": true,
    "env": {"USER": "release"}
  }]
}
```

Set `volume_uuid` from `diskutil info -plist` to check disk identity. The
publisher uses `Builds` on this volume. For apps using `Machine/`, add
the actual worktree-specific paths to `build_dirs` so the host refreshes
each `.active` marker before building. The generated `env.USER` supplies the
signing login to XcodeGen in the publisher's clean environment. Check it
on the signing Mac. Use `env` for additional per-app paths.
`release_subject` is a Python regex. Auto requests skip ranges where every
first-parent commit subject since the previous handled revision matches.
For a new installation seed each state file with
`{"sha":"CURRENT_MAIN_SHA","result":"baseline"}`. Keep existing state when
upgrading and unload the old interval job while idle.

Install a checksum-verified official Actions runner in each runner directory.
Register it for the matching repository only, with the configured name,
`--no-default-labels --labels tart-beta-notes` (substitute the app label).
Run the listener launcher as a KeepAlive user LaunchAgent with arguments
`NAME OWNER/REPO ACTOR`, e.g. `notes example/notes example`. Never start
`run.sh` directly outside the sandbox.

Run `beta-runner/build-publisher.sh` and open the installed app once with
`open -g -W "$HOME/Applications/Tart CI Beta Publisher.app" --args --check-storage`.
Allow it to access the build volume. Verify the resulting `storage-check`
file. Use a single user LaunchAgent pointing to the app's named executable
with `QueueDirectories` listing all absolute inbox paths, no timer, and
private stdout and stderr files. Keep the account logged in. Run
`"./Tart CI Beta Publisher" --check` from the private directory to inspect
live CI without publishing.

## Verify and enable

1. Confirm the repository's dedicated runner is online with just its
   `tart-beta-notes` label. Merge the reviewed workflow into `main` and
   let push CI finish. GitHub runs this workflow from the default branch.
2. In **Actions → Beta → Run workflow**, select `main` and leave **Verify
   the release runner without publishing** checked. Look for the expected
   SHA, `Push CI: passed` and `No publication`. This checks the job,
   actor, pin and host connection without calling `make beta`.
3. To allow automatic publication, add the **repository variable**
   `PROJECT_KIT_AUTO_BETA` with value `true` under **Settings → Secrets
   and variables → Actions → Variables**. The next qualifying push can
   publish. Changing the variable alone does not start a run. If the host
   is already provisioned and you want the merge itself to publish, pin
   the reviewed workflow and enable this variable before the merge.
4. To pause new automatic requests, remove the variable or set it to
   `false`. Inspect queued work separately. Do not interrupt active signing.

An unchecked manual dispatch explicitly requests publication even while
automatic requests are off. It can publish another beta for the same SHA.
Rerunning the same successful dispatch never requests a second release.

## Recovery

Inspect the publisher log, `OWNER/REPO/state.json` and
`OWNER/REPO/SHA-RUN_ID.log`. An interrupted or failed publisher pauses that
app. Check the actual feed, tags, reserved versions and existing artifacts.
Finish partial publication with the app's documented recovery commands.
While idle, mark the SHA as `success` only after verifying publication. For
a confirmed safe retry restore the previous handled SHA with result
`baseline` and start a new dispatch. Keep the original log. A cancellation
after signing has started does not interrupt publication on the host.
