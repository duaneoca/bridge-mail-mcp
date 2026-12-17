import BridgeMailCore
import SwiftUI

/// The tabs of the Settings window. The raw value is kept in the app's preferences.
enum SettingsTab: String {
    case permissions, remote, account
}

/// Everything the user can change or look up.
struct SettingsWindow: View {
    let model: AppModel
    /// Reopens on the tab used last.
    @AppStorage("settingsTab") private var tab = SettingsTab.permissions

    var body: some View {
        TabView(selection: $tab) {
            Tab("Permissions", systemImage: "lock", value: .permissions) {
                PermissionsView(model: model)
            }
            Tab("Remote", systemImage: "globe", value: .remote) {
                RemoteView(model: model)
            }
            Tab("Account", systemImage: "person", value: .account) {
                AccountView(model: model)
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

// MARK: Account

struct AccountView: View {
    let model: AppModel

    var body: some View {
        Form {
            switch model.settings {
            case .valid(let settings):
                if let account = settings.account {
                    LabeledContent("Bridge username") {
                        Text(verbatim: DisplayText.clean(account.bridgeUser, limit: 320))
                            .textSelection(.enabled)
                    }
                    LabeledContent("Host") { Text(verbatim: account.imapHost) }
                    LabeledContent("Port") { Text(verbatim: String(account.imapPort)) }
                    LabeledContent("Security") {
                        Text(account.imapSecurity == .starttls ? "STARTTLS" : "SSL")
                    }
                } else {
                    Text("No account is set up.")
                }
            case .missing:
                Text("bridge-mail-mcp isn't set up yet.")
            case .invalid:
                Text("The settings file has a problem. See the Permissions tab.")
            }
            Section {
                Text(
                    "You can't change these here yet. To change them, or to store a new Bridge password, run setup in Terminal:"
                )
                CommandText(command: Links.setupCommand)
            }
        }
        .formStyle(.grouped)
    }
}
