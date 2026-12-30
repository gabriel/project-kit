#!/bin/bash
# Real native builds, without Developer ID credentials, provisioning or uploads.
set -euo pipefail
unset MAC_DEVELOPER_ID MAC_NOTARY_PROFILE IOS_TEAM IOS_BUILD_NUMBER CARGO_TARGET_DIR
unset PROJECT_KIT_SWIFTDEPOT SWIFTDEPOT_OFFLINE SWIFTDEPOT_SCRATCH SWIFTDEPOT_INCREMENTAL
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export SWIFTDEPOT_CACHE="$work/shared cache"

tool="$PWD/project-kit"
if [[ $# -gt 0 ]]; then
  # Exercise the installed layout from outside the source checkout.
  version=$(cat VERSION)
  tar -xzf "$1" -C "$work"
  tool="$work/project-kit"
  ln -s "project-kit-$version/project-kit" "$tool"
  test "$("$tool" --version)" = "project-kit $version"
fi
cd "$work"
"$tool" new apple "$work/Apple app" --name Notes --bundle-id org.example.Notes
(
  cd "$work/Apple app"
  mise install
  test "$(mise exec -- swiftdepot --version)" = "swiftdepot 0.2.3"
  # Keep fixture repositories and version fingerprints out of the user's SwiftPM cache.
  export CFFIXED_USER_HOME="$work/swift-home" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
  mkdir -p "$CFFIXED_USER_HOME"
  mise build
  mise test
  SWIFTDEPOT_OFFLINE=1 mise beta
  shared=Notes.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved
  test ! -e Core/Package.resolved
  test ! -e "$shared"
  git check-ignore -q Notes.xcodeproj/project.pbxproj
  for target in mac ios test beta; do
    test -f .build/swiftdepot/"$target"/*/workspace-state.json
  done
  ditto -x -k dist/NotesBeta.zip "$work/extracted"
  app="$work/extracted/NotesBeta.app"
  codesign --verify --deep --strict "$app"
  test "$(plutil -extract CFBundleIdentifier raw "$app/Contents/Info.plist")" = org.example.Notes.beta
  test -d .build/ios/Build/Products/Debug-iphonesimulator/Notes.app
  if mise testflight >"$work/preflight.log" 2>&1; then
    echo "TestFlight should require a team before archiving." >&2
    exit 1
  fi
  grep -q IOS_TEAM "$work/preflight.log"

  # Exercise a real Git dependency from Core without relying on an external repository.
  kit="$work/DepotKit.git"
  git init -q --template= "$kit"
  mkdir -p "$kit/Sources/DepotKit"
  cat >"$kit/Package.swift" <<'SWIFT'
// swift-tools-version: 6.0
import PackageDescription
let package = Package(name: "DepotKit", products: [.library(name: "DepotKit", targets: ["DepotKit"])],
                      targets: [.target(name: "DepotKit")])
SWIFT
  echo 'public let step = 1' >"$kit/Sources/DepotKit/Step.swift"
  git -C "$kit" add .
  GIT_AUTHOR_DATE=2026-01-01T00:00:00Z GIT_COMMITTER_DATE=2026-01-01T00:00:00Z \
    git -C "$kit" -c user.name=Test -c user.email=test@example.invalid commit -qm "Test dependency"
  git -C "$kit" tag 1.0.0
  revision=$(git -C "$kit" rev-parse HEAD)
  sed -i '' -e 's|    targets: \[$|    dependencies: [.package(url: "https://example.invalid/DepotKit.git", exact: "1.0.0")],\
    targets: [|' -e 's/.target(name: "AppCore")/.target(name: "AppCore", dependencies: ["DepotKit"])/' Core/Package.swift
  sed -i '' -e '1i\
import DepotKit
' -e 's/value += 1/value += step/' Core/Sources/AppCore/Counter.swift
  export GIT_ALLOW_PROTOCOL=file
  run_with_fixture() {
    GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="url.file://$kit.insteadOf" \
      GIT_CONFIG_VALUE_0="https://example.invalid/DepotKit.git" mise "$@"
  }
  run_with_fixture resolve
  test "$(plutil -extract pins.0.state.revision raw Core/Package.resolved)" = "$revision"
  test "$(git ls-files -o --exclude-standard -- Core/Package.resolved)" = Core/Package.resolved
  test ! -e "$shared"
  run_with_fixture test
  run_with_fixture mac-build
  test ! -e "$shared"
  # Repeat without the local Git rewrite or the original writable workspaces.
  git add .
  git -c user.name=Test -c user.email=test@example.invalid commit -qm "Test app"
  git worktree add --detach "$work/Other checkout" HEAD
  cd "$work/Other checkout"
  SWIFTDEPOT_OFFLINE=1 mise mac-build
  SWIFTDEPOT_OFFLINE=1 mise test
  # Adopt the existing project and its standalone package. Neither task
  # should need the Git rewrite or a manually supplied Xcode lockfile.
  "$tool" add swiftdepot
  packages="$(mise swiftdepot --offline)"
  test "$(git -C "$packages/checkouts/DepotKit" rev-parse HEAD)" = "$revision"
  mise swiftdepot --offline --incremental build -- -quiet -configuration Debug \
    -destination 'generic/platform=macOS' -derivedDataPath .build/adopted CODE_SIGNING_ALLOWED=NO
  test -x .build/adopted/Build/Products/Debug/Notes.app/Contents/MacOS/Notes
  "$tool" add swiftdepot Core
  (cd Core && mise swiftdepot --offline test)
  test ! -e "$shared"
  git diff --exit-code

  # A package declared in project.yml belongs to Xcode. Only its shared
  # lockfile should be created and visible to Git in this new checkout.
  "$tool" new mac "$work/Direct" --name Notes
  cd "$work/Direct"
  sed -i '' -e '/^packages:$/a\
  DepotKit:\
    url: https://example.invalid/DepotKit.git\
    exactVersion: 1.0.0
' -e '/- package: AppCore/a\
      - package: DepotKit
' project.yml
  run_with_fixture mac-build
  test ! -e Core/Package.resolved
  test "$(plutil -extract pins.0.state.revision raw "$shared")" = "$revision"
  test "$(git ls-files -o --exclude-standard -- "$shared")" = "$shared"
)

"$tool" new rust "$work/greet"
(
  cd "$work/greet"
  mise install
  mise setup
  mise build
  mise test
  mise release
  test "$(target/release/greet Ada)" = "Hello, Ada!"
)
