import Testing

@testable import BridgeMailCore

struct AppInfoTests {
    @Test func displayNameMatchesServerCommand() {
        #expect(AppInfo.displayName == "bridge-mail-mcp")
    }

    @Test func windowsHaveDifferentIDs() {
        #expect(!AppInfo.statusWindowID.isEmpty)
        #expect(!AppInfo.settingsWindowID.isEmpty)
        #expect(AppInfo.statusWindowID != AppInfo.settingsWindowID)
    }
}
