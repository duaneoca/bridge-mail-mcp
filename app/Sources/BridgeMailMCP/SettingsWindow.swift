import BridgeMailCore
import SwiftUI

/// The tabs of the Settings window. The raw value is kept in the app's preferences.
enum SettingsTab: String {
    case setup, permissions, remote

    /// The preferences key that holds the tab.
    static let key = "settingsTab"
}

/// Everything the user can change or look up.
struct SettingsWindow: View {
    let model: AppModel
    let setup: SetupModel
    /// Reopens on the tab used last.
    @AppStorage(SettingsTab.key) private var tab = SettingsTab.setup

    var body: some View {
        TabView(selection: $tab) {
            Tab("Setup", systemImage: "wrench.and.screwdriver", value: .setup) {
                SetupView(model: model, setup: setup)
            }
            Tab("Permissions", systemImage: "lock", value: .permissions) {
                PermissionsView(model: model)
            }
            Tab("Remote", systemImage: "globe", value: .remote) {
                RemoteView(model: model)
            }
        }
        // Below the title bar: the automatic style puts the tabs in it, which
        // hides the window's title.
        .tabViewStyle(.grouped)
        .padding(.top, 8)
        .frame(minWidth: 560, minHeight: 420)
    }
}

/// A command to copy into Terminal.
struct CommandText: View {
    let command: String

    var body: some View {
        Text(verbatim: command)
            .font(.system(.body, design: .monospaced))
            .textSelection(.enabled)
            .padding(8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.quaternary, in: RoundedRectangle(cornerRadius: 6))
    }
}

enum Links {
    static let troubleshooting = URL(
        string:
            "https://github.com/duaneoca/bridge-mail-mcp/blob/main/docs/troubleshooting.md#menu-bar-app"
    )
    static let setupCommand = "cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp setup"
    static let settingsShowCommand =
        "cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp settings show"
    static let remoteGuide = URL(
        string: "https://github.com/duaneoca/bridge-mail-mcp/blob/main/docs/remote.md")
}
