#!/bin/bash
# Makes a signed, notarized release of the Mac app: dist/SplatTrails-<version>-macOS-arm64.dmg
#
#   macos/release.sh           build, sign, notarize, verify, then tag the commit v<version>
#   macos/release.sh --check   only check that everything is ready (no build, nothing sent to Apple)
#
# Before a release: bump __version__ in splat_trails/__init__.py and commit.
# One-time setup (already done on the MacBook Pro): a "Developer ID Application" certificate in the login keychain,
# and notary credentials saved with
#   xcrun notarytool store-credentials splattrails --apple-id <your Apple ID> --team-id 6ZZUCWF3T2
# Neither value below is secret: they only name things stored in the keychain.
set -euo pipefail
cd "$(dirname "$0")/.."

DEVELOPER_ID="${DEVELOPER_ID:-Developer ID Application: Lindsay Digital (6ZZUCWF3T2)}"
NOTARY_PROFILE="${NOTARY_PROFILE:-splattrails}"
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' splat_trails/__init__.py)
TAG="v$VERSION"
DMG="dist/SplatTrails-$VERSION-macOS-arm64.dmg"

ok()   { printf '  \033[32m✓\033[0m %s\n' "$1"; }
stop() { printf '  \033[31m✗\033[0m %s\n' "$1"; exit 1; }

echo "Splat Trails $VERSION"
echo "== Checks"
[ -n "$VERSION" ] || stop "Couldn't read __version__ from splat_trails/__init__.py."
if [ -n "$(git status --porcelain)" ]; then
  git status --short | sed 's/^/      /'
  stop "There are uncommitted changes (above). Commit them first, so the release matches a saved version."
fi
ok "Everything is committed ($(git rev-parse --short HEAD))"
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  stop "$TAG has already been released. Bump __version__ in splat_trails/__init__.py and commit."
fi
ok "$TAG hasn't been released yet"
security find-identity -v -p codesigning | grep -qF "\"$DEVELOPER_ID\"" \
  || stop "Signing certificate not found in the keychain: $DEVELOPER_ID"
ok "Signing certificate: $DEVELOPER_ID"
xcrun notarytool history --keychain-profile "$NOTARY_PROFILE" >/dev/null 2>&1 \
  || stop "Notary credentials '$NOTARY_PROFILE' not found or not working. Run: xcrun notarytool store-credentials $NOTARY_PROFILE ..."
ok "Notary credentials: $NOTARY_PROFILE"
xcrun --find swiftc >/dev/null 2>&1 || stop "Xcode command line tools not found (xcode-select --install)."
ok "Swift compiler"

if [ "${1:-}" = "--check" ]; then
  echo "Ready to release $TAG."
  exit 0
fi

echo "== Build, sign and notarize (5-10 minutes, mostly waiting for Apple)"
DEVELOPER_ID="$DEVELOPER_ID" NOTARY_PROFILE="$NOTARY_PROFILE" macos/build_app.sh

echo "== Verify, as another Mac would"
xcrun stapler validate "$DMG" >/dev/null || stop "No notarization ticket stapled to $DMG"
ok "Notarization ticket is attached"
spctl -a -t open --context context:primary-signature "$DMG" 2>/dev/null || stop "Gatekeeper rejects the disk image"
ok "Gatekeeper accepts the disk image"
MNT=$(mktemp -d)
hdiutil attach -quiet -nobrowse -readonly -mountpoint "$MNT" "$DMG"
trap 'hdiutil detach -quiet "$MNT" 2>/dev/null || true' EXIT
spctl -a -t exec "$MNT/Splat Trails.app" 2>/dev/null || stop "Gatekeeper rejects the app inside the disk image"
codesign --verify --deep --strict "$MNT/Splat Trails.app" || stop "The app's signature doesn't verify"
ok "Gatekeeper accepts the app (Notarized Developer ID)"

git tag -a "$TAG" -m "Splat Trails $VERSION"
ok "Tagged this commit $TAG (local only; push it with: git push origin $TAG)"

echo
echo "Ready to share:"
echo "  $PWD/$DMG"
echo "  $(du -h "$DMG" | cut -f1), sha256 $(shasum -a 256 "$DMG" | cut -d' ' -f1)"
