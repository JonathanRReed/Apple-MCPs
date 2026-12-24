#!/bin/bash
# Builds the signed helper into src/apple_mcp_helper/, where the wheel picks it up.
# Signs ad hoc, or with the certificate named in SIGN_IDENTITY. release.sh sets that.
set -euo pipefail

# The only place that names the bundle identifier. macOS ties every permission to it and to
# the signing team, so changing it after a release makes people grant access again.
BUNDLE_ID="io.github.jonathanrreed.apple-mcps.helper"

here="$(cd "$(dirname "$0")" && pwd)"
app="$here/src/apple_mcp_helper/Apple MCP Helper.app"
version="$(sed -n 's/^version = "\(.*\)"$/\1/p' "$here/pyproject.toml")"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

for arch in arm64 x86_64; do
  xcrun swiftc -parse-as-library -swift-version 5 -O -target "$arch-apple-macosx14.0" \
    "$here/Helper.swift" -o "$work/$arch"
done
rm -rf "$app"
mkdir -p "$app/Contents/MacOS"
lipo -create "$work/arm64" "$work/x86_64" -output "$app/Contents/MacOS/apple-mcp-helper"

cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleDevelopmentRegion</key><string>en</string>
<key>CFBundleDisplayName</key><string>Apple MCP Helper</string>
<key>CFBundleExecutable</key><string>apple-mcp-helper</string>
<key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
<key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
<key>CFBundleName</key><string>Apple MCP Helper</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>$version</string>
<key>CFBundleVersion</key><string>$version</string>
<key>LSBackgroundOnly</key><true/>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>LSUIElement</key><true/>
<key>NSCalendarsFullAccessUsageDescription</key><string>Apple MCP Helper reads your events when your AI assistant asks for them.</string>
<key>NSContactsUsageDescription</key><string>Apple MCP Helper reads your contacts when your AI assistant asks for them.</string>
<key>NSRemindersFullAccessUsageDescription</key><string>Apple MCP Helper reads your reminders when your AI assistant asks for them.</string>
</dict></plist>
PLIST

# The hardened runtime blocks these reads without the matching entitlement. Reminders has none of its own.
cat > "$work/entitlements.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>com.apple.security.personal-information.addressbook</key><true/>
<key>com.apple.security.personal-information.calendars</key><true/>
</dict></plist>
PLIST

identity="${SIGN_IDENTITY:--}"
timestamp=(--timestamp)
if [ "$identity" = "-" ]; then timestamp=(--timestamp=none); fi
codesign --force --sign "$identity" --options runtime "${timestamp[@]}" --entitlements "$work/entitlements.plist" "$app"
codesign --verify --strict "$app"
echo "Built $app ($version)"
