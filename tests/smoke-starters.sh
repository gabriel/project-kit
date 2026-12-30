#!/bin/bash
# Real native builds, without Developer ID credentials, provisioning or uploads.
set -euo pipefail
unset MAC_DEVELOPER_ID MAC_NOTARY_PROFILE IOS_TEAM IOS_BUILD_NUMBER CARGO_TARGET_DIR
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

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
"$tool" new mac-ios "$work/Apple app" --name Notes --bundle-id org.example.Notes
(
  cd "$work/Apple app"
  mise install
  mise build
  mise test
  mise beta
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
