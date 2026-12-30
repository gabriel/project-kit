#!/bin/bash
# Real native builds, without Developer ID credentials, provisioning or uploads.
set -euo pipefail
unset MAC_DEVELOPER_ID MAC_NOTARY_PROFILE IOS_TEAM IOS_BUILD_NUMBER CARGO_TARGET_DIR
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

./project-kit new apple "$work/Apple app" --name Notes --bundle-id org.example.Notes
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

./project-kit new rust "$work/greet"
(
  cd "$work/greet"
  mise install
  mise setup
  mise build
  mise test
  mise release
  test "$(target/release/greet Ada)" = "Hello, Ada!"
)
