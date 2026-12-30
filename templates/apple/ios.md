
## iOS and TestFlight

`mise ios-build` builds for the simulator. Before distribution, customize
`AppIcon.icon`, create the app record for `@BUNDLE_ID@` in App Store Connect
and sign in to your team in Xcode. Export `IOS_TEAM` and an unused positive
`IOS_BUILD_NUMBER`, then run `mise testflight` to archive and upload for
internal testing. For API authentication set `IOS_API_KEY_PATH`,
`IOS_API_KEY_ID` and `IOS_API_ISSUER_ID` together. Keep the private key outside
the checkout.

`mise ios-archive` stops before upload. `mise ios-upload` uses the existing
archive in `dist/ios/@BUNDLE_ID@/`. Check App Store Connect before retrying.
After processing, assign the build to your internal testers there.
