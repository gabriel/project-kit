#!/bin/bash
# Real native builds, without Developer ID credentials, provisioning or uploads.
set -euo pipefail
unset MAC_DEVELOPER_ID MAC_NOTARY_PROFILE IOS_TEAM IOS_BUILD_NUMBER CARGO_TARGET_DIR
unset PROJECT_KIT_SWIFTDEPOT SWIFTDEPOT_OFFLINE SWIFTDEPOT_SCRATCH SWIFTDEPOT_INCREMENTAL
unset PROJECT_KIT_XCODE_CACHE PROJECT_KIT_BUILD_DIR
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
  test -x "$work/project-kit-$version/Tart CI Beta Publisher"
  test -f "$work/project-kit-$version/host_beta.py"
  test -x "$work/project-kit-$version/beta-runner/Tart CI Release Runner"
fi
cd "$work"
export MISE_TRUSTED_CONFIG_PATHS="$(pwd -P)"
"$tool" ci vm test-guest --base clean-xcode | grep 'clone clean-xcode test-guest'
"$tool" ci runner example/Notes --runner tart-public --slots 2 | grep 'Notes-isolated-account,tart-public'
"$tool" new apple "$work/Apple app" --name Notes --bundle-id org.example.Notes --ci
(
  cd "$work/Apple app"
  grep -q 'swift-cache: true' .github/workflows/ci.yml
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
  export PROJECT_KIT_XCODE_CACHE="$work/compilation cache"
  run_with_fixture mac-build
  test -n "$(find "$PROJECT_KIT_XCODE_CACHE" -type f -print -quit)"
  test ! -e "$shared"
  # Different app, same library. With no Git rewrite, only the shared store
  # can supply the pin. A new graph can still require native validation.
  (
    "$tool" new mac "$work/Second"
    cp Core/Package.swift Core/Package.resolved "$work/Second/Core/"
    cp Core/Sources/AppCore/Counter.swift "$work/Second/Core/Sources/AppCore/"
    cd "$work/Second"
    export GITHUB_ACTIONS=true GITHUB_STEP_SUMMARY="$work/second-summary"
    export PROJECT_KIT_BUILD_DIR="$work/second build"
    mise build
    test -x "$PROJECT_KIT_BUILD_DIR/mac/Build/Products/Debug/Second.app/Contents/MacOS/Second"
    grep -q 'fetched 0/1 pins' "$GITHUB_STEP_SUMMARY"
    SWIFTDEPOT_OFFLINE=1 SWIFTDEPOT_INCREMENTAL=1 mise mac-build
    grep -q 'workspace_hit' "$GITHUB_STEP_SUMMARY"
    cmp Core/Package.resolved "$work/Apple app/Core/Package.resolved"
    test ! -e .build/swiftdepot
  )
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
  "$tool" add ci Core --tasks swiftdepot
  grep -q 'tasks: swiftdepot' Core/.github/workflows/ci.yml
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
  # Simulate first use on a developer Mac. Actions only consumes committed locks.
  GITHUB_ACTIONS=false run_with_fixture mac-build
  test ! -e Core/Package.resolved
  test "$(plutil -extract pins.0.state.revision raw "$shared")" = "$revision"
  test "$(git ls-files -o --exclude-standard -- "$shared")" = "$shared"
)

"$tool" new mac "$work/Updates" --bundle-id org.example.Updates --ci
(
  cd "$work/Updates"
  "$tool" add mac-release --starter --repo example/Updates --bundle-id org.example.Updates \
    --domain https://updates.example.org --identity "Developer ID Application: Example" \
    --public-key AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=
  "$tool" add beta-ci
  "$tool" add beta-ci --print | cmp - .github/workflows/beta.yml
  test "$(make -n beta)" = "mise run beta"
  "$tool" add ci --app Updates --beta-local --print | grep -q 'beta-local:'
  node --test website/worker.test.js
  mise resolve
  mise build
  app=.build/mac/Build/Products/Debug/Updates.app
  test -x "$app/Contents/Frameworks/Sparkle.framework/Versions/Current/Autoupdate"
  if plutil -extract SUFeedURL raw "$app/Contents/Info.plist" > /dev/null 2>&1; then
    echo "Local build should not check for updates" >&2
    exit 1
  fi
  "$tool" distribution-env | grep 'UPDATES_SPARKLE_FEED_URL=https://updates.example.org/appcast.xml'
  # With release.toml present the hosted build must still skip publishing.
  PROJECT_KIT_ROOT="$work/no-publisher" mise beta-local
  ditto -x -k dist/UpdatesBeta.zip "$work/extracted"
  beta="$work/extracted/UpdatesBeta.app"
  codesign --verify --deep --strict "$beta"
  test "$(plutil -extract CFBundleIdentifier raw "$beta/Contents/Info.plist")" = org.example.Updates.beta
  if plutil -extract SUFeedURL raw "$beta/Contents/Info.plist" > /dev/null 2>&1; then
    echo "Local beta should not check for updates" >&2
    exit 1
  fi
)

"$tool" new rust "$work/greet"
(
  cd "$work/greet"
  "$tool" add ci
  grep -q 'runner: ubuntu-24.04' .github/workflows/ci.yml
  "$tool" add ci --print | cmp - .github/workflows/ci.yml
  mise install
  mise setup
  mise build
  mise test
  mise release
  test "$(target/release/greet Ada)" = "Hello, Ada!"
)
