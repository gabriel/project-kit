
## Mac beta

`mise mac-build` makes a Debug app. `mise beta` packages a separate, optimized
Mac app in `dist/@NAME@Beta.zip`. It uses an ad hoc signature for local testing
unless you set both `MAC_DEVELOPER_ID` and `MAC_NOTARY_PROFILE` to sign and
notarize it with your Developer ID Application identity and notarytool profile.

Adding a [Project Kit release.toml](https://github.com/gabriel/project-kit/blob/main/docs/mac-releases.md)
switches `mise beta` to the shared publishing workflow. Configure the app's
build wrapper and pin `PROJECT_KIT_ROOT` before doing so. That workflow
**publishes immediately** when called without arguments.
