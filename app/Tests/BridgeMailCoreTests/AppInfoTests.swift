import Testing

@testable import BridgeMailCore

struct AppInfoTests {
    @Test func displayNameMatchesServerCommand() {
        #expect(AppInfo.displayName == "bridge-mail-mcp")
    }

    @Test func mainWindowIDIsNotEmpty() {
        #expect(!AppInfo.mainWindowID.isEmpty)
    }
}
