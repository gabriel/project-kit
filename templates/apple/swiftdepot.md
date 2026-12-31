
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

On GitHub Actions, commit lockfiles before building. The Project Kit workflow
sets `PROJECT_KIT_BUILD_DIR` for private build products and
`PROJECT_KIT_XCODE_CACHE` for reusable Debug compilation entries. Each
restore reports timing and fetched pins in the job summary. For other
workflows see [CI setup](https://github.com/gabriel/project-kit/blob/main/docs/ci.md).
