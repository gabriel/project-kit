
## Swift packages

`mise install` includes [SwiftDepot](https://github.com/gabriel/swift-depot)
for Apple Silicon, macOS 15+ and Xcode with Swift 6.3+. Run `mise build` and
`mise test` online once. A new app needs no `Package.resolved` file.
After changing package requirements, run `mise resolve`. Commit
`Core/Package.resolved` or
`@NAME@.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved`
when generated. If both exist, commit both. SwiftDepot can use the Core lock
directly when the app has no shared Xcode lock.

Each task has its own package directory in `.build/swiftdepot/`. Downloads
are shared across projects in `~/Library/Caches/swiftdepot`. Set
`SWIFTDEPOT_CACHE` to change the cache location. With the same packages and
toolchain, use `SWIFTDEPOT_OFFLINE=1 mise build` or `SWIFTDEPOT_OFFLINE=1 mise test`
to require a cached graph. Use `PROJECT_KIT_SWIFTDEPOT=0 mise build` for a
native build.
