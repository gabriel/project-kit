# GitHub Actions beta releases

Use **Actions → Beta → Run workflow** on `main`. Select **Verify the release
runner without publishing** to check the connection first. A normal manual
dispatch requests a fresh `make beta`, even for a previously handled SHA.
Rerunning a successful request does not request another release. An app may
decide it has no changes to ship.

For an app with a configured publishing task, keep the host entry point
and delegate to mise from the app's Makefile. Verify that `mise beta` runs
the intended publisher before enabling automatic requests. A fresh Mac
starter only creates a ZIP.

```make
.PHONY: beta
beta:
	@mise run beta
```

Automatic requests come from `workflow_run` after successful main pushes.
For projects with multiple path-filtered workflows each completion can send
a request. The host requires at least one configured push workflow and every
push run on the current SHA to have succeeded, including for manual publication.
No matching push check means no publication. An automatic request that arrives
early skips publication and lets the last successful completion try again.
Newer main commits supersede waiting work. Publishers already started finish.

## Trust boundary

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

A minimal configuration looks like this. Replace the sample paths, SHA and
workflow names. Use `git rev-parse HEAD:.github/workflows/beta.yml` on the
reviewed app commit for `workflow_blob`. A workflow edit needs a new review
and local pin. The Beta workflow must use job name `Host beta` and run name
`Beta SHA (workflow_run)`, `Beta SHA (workflow_dispatch)` or `Beta SHA (verify)`.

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
    "checkout": "/Users/release/sources/notes",
    "mise": true,
    "build_dirs": ["/Volumes/External/Builds/Machine/Notes/worktrees/checkout-id"]
  }]
}
```

Set `volume_uuid` from `diskutil info -plist` to check disk identity. The
publisher uses `Builds` on this volume. Supply the actual checkout-specific
directories for activity markers. Optional `env` is for per-app paths.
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
live CI without publishing, then verify the manual workflow on each repo.

## Recovery

Inspect the publisher log, `OWNER/REPO/state.json` and
`OWNER/REPO/SHA-RUN_ID.log`. An interrupted or failed publisher pauses that
app. Check the actual feed, tags, reserved versions and existing artifacts.
Finish partial publication with the app's documented recovery commands.
While idle, mark the SHA as `success` only after verifying publication. For
a confirmed safe retry restore the previous handled SHA with result
`baseline` and start a new dispatch. Keep the original log. A cancellation
after signing has started does not interrupt publication on the host.
