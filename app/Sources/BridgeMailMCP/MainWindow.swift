import BridgeMailCore
import SwiftUI

struct MainWindow: View {
    let model: AppModel

    var body: some View {
        TabView {
            Tab("Status", systemImage: "checkmark.circle") {
                StatusView(model: model)
            }
            Tab("Activity", systemImage: "list.bullet") {
                ActivityView(model: model)
            }
            Tab("Permissions", systemImage: "lock") {
                PermissionsView(model: model)
            }
            Tab("Remote", systemImage: "globe") {
                RemoteView(model: model)
            }
            Tab("Account", systemImage: "person") {
                AccountView(model: model)
            }
        }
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

extension StatusLevel {
    var color: Color {
        switch self {
        case .unknown: return .secondary
        case .good: return .green
        case .notice: return .yellow
        case .problem: return .red
        }
    }

    var words: String {
        switch self {
        case .unknown: return "Unknown"
        case .good: return "Fine"
        case .notice: return "Notice"
        case .problem: return "Needs fixing"
        }
    }
}

// MARK: Status

struct StatusView: View {
    let model: AppModel

    var body: some View {
        Form {
            if !model.hasRead {
                Text("Checking...")
            }
            ForEach(Array(model.status.lines.enumerated()), id: \.offset) { _, line in
                LabeledContent {
                    VStack(alignment: .trailing, spacing: 2) {
                        Text(verbatim: line.text)
                            .multilineTextAlignment(.trailing)
                        if let checked = line.checkedAt {
                            Text("Checked at \(checked.formatted(date: .omitted, time: .standard))")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                } label: {
                    Label {
                        Text(Self.title(line.kind))
                    } icon: {
                        Image(systemName: "circle.fill").foregroundStyle(line.level.color)
                    }
                    .accessibilityValue(line.level.words)
                }
            }
            if model.status.level == .problem, let url = Links.troubleshooting {
                Link("How to fix each problem", destination: url)
            }
        }
        .formStyle(.grouped)
    }

    static func title(_ kind: StatusLine.Kind) -> String {
        switch kind {
        case .aiApp: return "AI app"
        case .settings: return "Settings"
        case .bridge: return "Bridge"
        case .certificate: return "Certificate"
        case .refusals: return "Activity"
        case .remote: return "Remote"
        }
    }
}

// MARK: Activity

struct ActivityView: View {
    let model: AppModel
    @State private var onlyRefusals = false
    @State private var onlyRemote = false

    private var calls: [ActivityCall] {
        model.feed.calls.filter { call in
            (!onlyRefusals || call.outcome == .refused) && (!onlyRemote || call.isRemote)
        }
    }

    private var emptyText: String {
        switch (onlyRefusals, onlyRemote) {
        case (true, true): return "No remote refusals"
        case (true, false): return "No refusals"
        case (false, true): return "No remote calls"
        case (false, false): return "No activity yet"
        }
    }

    var body: some View {
        VStack(alignment: .leading) {
            HStack {
                Toggle("Show only refusals", isOn: $onlyRefusals)
                Toggle("Show only remote calls", isOn: $onlyRemote)
            }
            .padding([.horizontal, .top])
            if let problem = model.feed.shownProblem {
                ContentUnavailableView(
                    "The activity log can't be read", systemImage: "exclamationmark.triangle",
                    description: Text(verbatim: problem.message))
            } else if calls.isEmpty {
                ContentUnavailableView(emptyText, systemImage: "tray")
            } else {
                List(calls) { call in
                    CallRow(call: call)
                }
            }
        }
    }
}

struct CallRow: View {
    let call: ActivityCall

    private var outcome: (String, Color) {
        switch call.outcome {
        case .running: return ("Running", .secondary)
        case .ok: return ("OK", .green)
        case .refused: return ("Refused", .red)
        case .error: return ("Error", .orange)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(
                    verbatim: call.startedAt?.formatted(date: .abbreviated, time: .standard) ?? "?"
                )
                .foregroundStyle(.secondary)
                .monospacedDigit()
                Text(verbatim: call.tool).bold()
                if call.isRemote {
                    Text("Remote")
                        .font(.caption)
                        .padding(.horizontal, 4)
                        .background(.purple.opacity(0.2), in: Capsule())
                    Text(verbatim: call.caller).foregroundStyle(.secondary)
                }
                if call.isWrite {
                    Text("Write")
                        .font(.caption)
                        .padding(.horizontal, 4)
                        .background(.blue.opacity(0.2), in: Capsule())
                }
                if let folder = call.folder {
                    Text(verbatim: folder).foregroundStyle(.secondary)
                }
                if let count = call.messageCount {
                    Text(count == 1 ? "1 message" : "\(count) messages")
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Text(outcome.0).foregroundStyle(outcome.1)
            }
            .lineLimit(1)
            if let reason = call.reasonText {
                Text(verbatim: reason).font(.callout)
            }
            if let subject = call.subject {
                Text(verbatim: subject).font(.callout).foregroundStyle(.secondary)
            }
        }
        // Text from the log is untrusted: keep anything odd inside its row.
        .lineLimit(2)
        .clipped()
        .padding(.vertical, 2)
        .listRowBackground(call.outcome == .refused ? Color.red.opacity(0.12) : nil)
    }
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
                Text("The settings file has a problem. See Permissions.")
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
