#!/bin/bash
set -euo pipefail

# The hosted CI task must stay local even after the app adopts signed releases.
if [[ "${1:-}" == --local ]]; then
  shift
  unset MAC_DEVELOPER_ID MAC_NOTARY_PROFILE
elif [[ -e release.toml ]]; then
  exec "${PROJECT_KIT_ROOT:+$PROJECT_KIT_ROOT/}project-kit" beta "$@"
fi

if (( $# )); then
  echo "Version arguments require the signed release.toml workflow." >&2
  exit 2
fi
if [[ -n "${MAC_DEVELOPER_ID:-}" || -n "${MAC_NOTARY_PROFILE:-}" ]]; then
  : "${MAC_DEVELOPER_ID:?Set a Developer ID Application signing identity}"
  : "${MAC_NOTARY_PROFILE:?Set a notarytool Keychain profile}"
  [[ "$MAC_DEVELOPER_ID" == "Developer ID Application: "* ]] || {
    echo "Expected a Developer ID Application identity." >&2
    exit 2
  }
fi

python3 -B scripts/packages.py beta -quiet -configuration Release \
  -destination 'generic/platform=macOS' -derivedDataPath .build/beta \
  PRODUCT_NAME=@NAME@Beta PRODUCT_BUNDLE_IDENTIFIER=@BUNDLE_ID@.beta CODE_SIGN_IDENTITY=- build
app=.build/beta/Build/Products/Release/@NAME@Beta.app
mkdir -p dist
work=$(mktemp -d dist/.beta.XXXXXXXX)
trap 'rm -rf "$work"' EXIT

if [[ -n "${MAC_DEVELOPER_ID:-}" ]]; then
  codesign --force --options runtime --timestamp --sign "$MAC_DEVELOPER_ID" "$app"
  ditto -c -k --keepParent "$app" "$work/submit.zip"
  xcrun notarytool submit "$work/submit.zip" --keychain-profile "$MAC_NOTARY_PROFILE" --wait
  xcrun stapler staple "$app"
  xcrun stapler validate "$app"
else
  echo "Local beta only. Set MAC_DEVELOPER_ID and MAC_NOTARY_PROFILE for a notarized ZIP."
fi
codesign --verify --deep --strict "$app"
ditto -c -k --keepParent "$app" "$work/@NAME@Beta.zip"
mv "$work/@NAME@Beta.zip" dist/
echo "Created dist/@NAME@Beta.zip"
