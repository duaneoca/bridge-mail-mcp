import BridgeMailCore
import SwiftUI

/// What's happening: the status lines, with the assistant's calls below them.
struct StatusWindow: View {
    let model: AppModel

    var body: some View {
        VStack(spacing: 0) {
            StatusView(model: model)
                // As tall as its lines, so the activity list gets the rest.
                .scrollDisabled(true)
                .fixedSize(horizontal: false, vertical: true)
            ActivityView(model: model)
                .frame(minHeight: 120)
        }
        // No minimum height here: the window's is what the lines and list need,
        // and it grows when a line is added, so none is ever cut off.
        .frame(minWidth: 560)
    }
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
                        if let detail = line.detail {
                            Text(verbatim: detail)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .multilineTextAlignment(.trailing)
                        }
                        if line.kind == .aiApp, line.level == .notice, ClaudeDesktop.isRunning {
                            Button("Restart Claude Desktop\u{2026}") { restartClaude() }
                        }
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

    /// Asks first, because quitting Claude Desktop stops whatever it's doing.
    private func restartClaude() {
        guard
            Alerts.confirm(
                "Restart Claude Desktop?",
                "Claude Desktop quits and opens again, so it starts the bridge-mail-mcp this Mac has now. "
                    + "Anything it's in the middle of stops, including conversations and coding sessions. "
                    + "If another AI app is the one running the older version, quit and reopen that one instead.",
                action: "Restart")
        else { return }
        Task { @MainActor in
            if let message = await ClaudeDesktop.restart() { Alerts.show(message) }
        }
    }

    static func title(_ kind: StatusLine.Kind) -> String {
        switch kind {
        case .aiApp: return "AI app"
        case .settings: return "Permissions"
        case .bridge: return "Bridge"
        case .certificate: return "Certificate"
        case .refusals: return "Activity"
        case .remote: return "Remote"
        case .server: return "Server"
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
            Text("Activity")
                .font(.headline)
                .accessibilityAddTraits(.isHeader)
                .padding([.horizontal])
            HStack {
                Toggle("Show only refusals", isOn: $onlyRefusals)
                Toggle("Show only remote calls", isOn: $onlyRemote)
            }
            .padding(.horizontal)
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
