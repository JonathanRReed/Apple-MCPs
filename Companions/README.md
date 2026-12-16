# Home Snapshot

This optional Mac Catalyst app saves HomeKit readings for Apple-Tools. It runs on macOS 14 or later. The Health export reader works independently.

## Build

Use a Mac with full Xcode, [XcodeGen](https://github.com/yonaskolb/XcodeGen) and an Apple Developer Program team. Run `xcodegen generate` in this folder and open `AppleCompanions.xcodeproj`. Choose a unique bundle ID and your team for HomeSnapshot. The project uses automatic signing.

Sign in under **Xcode > Settings > Apple Accounts**. Under **Signing & Capabilities**, select your Apple Developer Program team and leave **Automatically manage signing** enabled. Xcode needs an Apple Development certificate and a Mac Catalyst development profile for your bundle ID. [Apple lists HomeKit under Apple Developer Program capabilities](https://developer.apple.com/help/account/reference/supported-capabilities-macos/). A Developer ID Application certificate alone cannot grant HomeKit access.

The MCP release includes this helper as source only. Your team and profile stay local. Regenerating the project resets any signing choices you made in Xcode.

## Read a home

1. Select **HomeSnapshot** and **My Mac (Mac Catalyst)**. Verify the [HomeKit capability](https://developer.apple.com/documentation/homekit/enabling-homekit-in-your-app).
2. Run the app, click **Load homes** and grant access. Click **Refresh** for one home.
3. Copy the file path shown in the app into `APPLE_HOME_SNAPSHOT` and restart Apple-Tools. Call `apple_get_home` and compare the rooms with Home.

The app saves the file in a private folder under Application Support. Refresh again for new readings. Cancelling a refresh leaves the previous file in place. The app replaces the previous home's snapshot after a successful refresh. The capture time marks the start of the scan. An unreachable accessory or a failed read can leave a value missing. Power uses 1 for on and 0 for off. The other readings use percent, degrees Celsius or lux. Scene names are for reference only.

## Remove access

Clear `APPLE_HOME_SNAPSHOT`, restart Apple-Tools and delete the snapshot at the path shown in the app. Revoke Home access in System Settings. Revoking permission alone leaves the last file on disk.
