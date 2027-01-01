# Signed Mac update setup

## User request

Set up signing, notarization and automatic updates for Tarty the same way Hancho does.
ProjectKit should be doing this for us, so update that to do it and then use it on this project to try it out

## Delegated PR monitoring

Monitor the open PR for gabriel/project-kit on codex/scaffold-signed-updates through completion. Verify the checks apply to the latest head. Diagnose and fix any failures on that branch, commit and push necessary fixes, and monitor again after each push. Work in /Users/local/projects/project-kit-tarty-release. Follow the supplied AGENTS instructions. This delegated prompt is already logged. Do not merge, publish builds, run signing commands or modify Tarty. Report final checks, head SHA and any blockers.

## Follow-up requests

Rename the app to TartyTime.. create website on cloudflare.. we'll pick a domain later. Create github repo at gabriel/tarty-time...

Publish a signed beta on the website now

## Delegated follow-up for the live download check

Project Kit PR #9 on codex/scaffold-signed-updates has a new commit for verifying public downloads after a Cloudflare deployment. Monitor its latest head through all CI checks again, diagnose and fix any failures, commit and push fixes if needed, then recheck every new head. Work in /Users/local/projects/project-kit-tarty-release. Follow the supplied AGENTS instructions. This prompt is already logged. Do not merge, sign or publish releases, deploy services, or modify TartyTime. Report the tested SHA and results.
