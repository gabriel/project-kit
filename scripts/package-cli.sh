#!/bin/bash
# Use a single commit for the version, executable, modules and starter resources.
set -euo pipefail
cd "$(dirname "$0")/.."
commit=$(git rev-parse HEAD)
version=$(git show "$commit:VERSION")
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Expected VERSION to be X.Y.Z" >&2; exit 1; }
name="project-kit-$version"
mkdir -p dist
git archive --format=tar.gz --prefix="$name/" --output="dist/$name.tar.gz" "$commit" -- \
  LICENSE README.md docs/ci.md docs/host-beta.md docs/mac-releases.md docs/runner-ci.md \
  VERSION project-kit macos-release templates dmg-requirements.txt \
  beta_ci.py host_beta.py beta-runner "Tart CI Beta Publisher" \
  release-keychain.swift staged-app.swift apple.py debug.py debug_app.py github_release.py \
  project.py promotion.py rolling.py ci_setup.py runner_ci.py runner_setup.py runner_capacity.py \
  scaffold.py signed.py storage.py testflight.py versions.py mac_release_setup.py xcode_release.py
cd dist
shasum -a 256 "$name.tar.gz" > "$name.tar.gz.sha256"
shasum -a 256 -c "$name.tar.gz.sha256"
