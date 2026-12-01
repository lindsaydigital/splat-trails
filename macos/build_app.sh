#!/bin/bash
# Builds "Splat Trails.app" and a .dmg in dist/.
#
#   macos/build_app.sh                 ad-hoc signed (fine for your own Mac; others must right-click > Open)
#   DEVELOPER_ID="Developer ID Application: Name (TEAMID)" macos/build_app.sh
#                                      signed with hardened runtime, ready to notarize
#   ... NOTARY_PROFILE=name            also notarizes and staples (profile from `xcrun notarytool store-credentials`)
#
# Needs Xcode's command line tools (swiftc). Downloads a standalone Python once into macos/.cache.
# The app does NOT contain PyTorch, SHARP or its weights: it installs the libraries on first launch, and SHARP's
# weights download from Apple after the user accepts Apple's licence.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' splat_trails/__init__.py)
BUNDLE_ID="${BUNDLE_ID:-io.github.lindsaydigital.splattrails}"

PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261124/cpython-3.12.16%2B20261124-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_SHA="9d6d9d0d85feda3f9cb4eb3e048f0fed21ed280feda087927eaa4fbc7124826f"
CACHE=macos/.cache
APP="build/Splat Trails.app"
C="$APP/Contents"

echo "== Python"
mkdir -p "$CACHE"
if [ ! -f "$CACHE/python.tgz" ] || [ "$(shasum -a 256 "$CACHE/python.tgz" | cut -d' ' -f1)" != "$PY_SHA" ]; then
  curl -fL --progress-bar -o "$CACHE/python.tgz" "$PY_URL"
  [ "$(shasum -a 256 "$CACHE/python.tgz" | cut -d' ' -f1)" = "$PY_SHA" ] || { echo "Python download checksum mismatch"; exit 1; }
fi

rm -rf "$APP"
mkdir -p "$C/MacOS" "$C/Resources/app"
tar -xzf "$CACHE/python.tgz" -C "$C/Resources"            # -> Resources/python
P="$C/Resources/python"
rm -rf "$P"/lib/python3.12/{idlelib,tkinter,turtledemo,ensurepip,lib2to3} "$P"/lib/tcl* "$P"/lib/tk* "$P"/lib/itcl* "$P"/lib/thread* "$P"/lib/libtcl* "$P"/lib/libtk* \
       "$P"/lib/python3.12/lib-dynload/_tkinter* \
       "$P"/bin/idle* "$P"/bin/2to3* "$P"/bin/pydoc* "$P"/share "$P"/include
find "$P" -name "__pycache__" -type d -prune -exec rm -rf {} +

echo "== App code"
rsync -a --exclude "__pycache__" --exclude "*.pyc" splat_trails "$C/Resources/app/"
cp macos/launch.py "$C/Resources/app/"
cp macos/AppIcon.icns "$C/Resources/"
sed -e "s/__VERSION__/$VERSION/g" -e "s/__BUNDLE_ID__/$BUNDLE_ID/g" macos/Info.plist > "$C/Info.plist"

echo "== Launcher"
xcrun swiftc -O -target arm64-apple-macos13 -o "$C/MacOS/Splat Trails" macos/Launcher.swift

echo "== Sign"
if [ -n "${DEVELOPER_ID:-}" ]; then
  SIGN=(codesign --force --timestamp --options runtime --entitlements macos/entitlements.plist --sign "$DEVELOPER_ID")
else
  SIGN=(codesign --force --sign -)
fi
# every Mach-O inside first (deepest first), then the app itself
find "$C/Resources/python" -type f \( -perm -u+x -o -name "*.so" -o -name "*.dylib" \) -print0 |
  while IFS= read -r -d '' f; do
    if file -b "$f" | grep -q "Mach-O"; then "${SIGN[@]}" "$f" >/dev/null 2>&1; fi
  done
"${SIGN[@]}" "$APP" 2>&1 | grep -v "replacing existing signature" || true
codesign --verify --strict "$APP" && echo "signature ok ($([ -n "${DEVELOPER_ID:-}" ] && echo "Developer ID" || echo "ad-hoc"))"

echo "== Disk image"
mkdir -p dist
DMG="dist/SplatTrails-$VERSION-macOS-arm64.dmg"
STAGE=$(mktemp -d)
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
hdiutil create -quiet -volname "Splat Trails" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"
[ -n "${DEVELOPER_ID:-}" ] && codesign --force --timestamp --sign "$DEVELOPER_ID" "$DMG"

if [ -n "${NOTARY_PROFILE:-}" ] && [ -n "${DEVELOPER_ID:-}" ]; then
  echo "== Notarize"
  # notarytool exits 0 even when Apple rejects the upload, so read the status it reports
  RESULT=$(xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait --output-format json)
  STATUS=$(printf '%s' "$RESULT" | /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin).get("status",""))')
  SUBMISSION=$(printf '%s' "$RESULT" | /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin).get("id",""))')
  echo "Apple's verdict: $STATUS (submission $SUBMISSION)"
  if [ "$STATUS" != "Accepted" ]; then
    echo "Notarization was not accepted. Apple's log:"
    xcrun notarytool log "$SUBMISSION" --keychain-profile "$NOTARY_PROFILE" || true
    exit 1
  fi
  xcrun stapler staple "$DMG"
fi

echo
du -sh "$APP" "$DMG"
echo "Built $APP and $DMG"
