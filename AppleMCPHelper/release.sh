#!/bin/bash
# Makes the wheel to publish. Run it by hand on the Mac that holds the certificate; CI never does.
#
#   ./release.sh "Developer ID Application: NAME (TEAMID)" KEYCHAIN_PROFILE
#
# KEYCHAIN_PROFILE is a name you choose once, when you store the notary login:
#   xcrun notarytool store-credentials KEYCHAIN_PROFILE
# It uploads the app to Apple for notarization. It publishes nothing.
set -euo pipefail
if [ $# -ne 2 ]; then sed -n '2,8p' "$0"; exit 64; fi
identity="$1" profile="$2"
case "$identity" in "Developer ID Application: "*) ;; *) echo "The identity must be a Developer ID Application certificate." >&2; exit 64 ;; esac

here="$(cd "$(dirname "$0")" && pwd)"
app="$here/src/apple_mcp_helper/Apple MCP Helper.app"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

echo "== 1. Build and sign"
SIGN_IDENTITY="$identity" "$here/build.sh"

echo "== 2. Notarize"
ditto -c -k --keepParent "$app" "$work/helper.zip"
xcrun notarytool submit "$work/helper.zip" --keychain-profile "$profile" --wait --output-format json | tee "$work/notary.json"
grep -Eq '"status" *: *"Accepted"' "$work/notary.json" || { echo "Apple did not accept it. See: xcrun notarytool log ID --keychain-profile $profile" >&2; exit 1; }

echo "== 3. Staple the ticket, so the first launch works offline"
xcrun stapler staple "$app"

verify() {
  codesign --verify --strict --verbose=2 "$1"
  xcrun stapler validate "$1"
  spctl --assess --type execute --verbose=2 "$1"
}
echo "== 4. Verify the app"
verify "$app"

echo "== 5. Make the wheel and verify the app inside it"
rm -rf "$here/dist" "$here/build"
uv build --wheel --out-dir "$here/dist" "$here"
uv venv --quiet "$work/venv"
uv pip install --quiet --python "$work/venv/bin/python" "$here"/dist/*.whl
installed="$(find "$work/venv" -name 'Apple MCP Helper.app')"
verify "$installed"
"$installed/Contents/MacOS/apple-mcp-helper" --status

echo "== Done. Check the lines above, then publish by hand:"
ls -l "$here"/dist/*.whl
shasum -a 256 "$here"/dist/*.whl
