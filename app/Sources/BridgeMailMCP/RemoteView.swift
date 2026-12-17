import BridgeMailCore
import SwiftUI

/// Remote access: the on and off switch, the remote limit, what the remote
/// server is doing, and its setup, which is shown but changed in Terminal.
struct RemoteView: View {
    let model: AppModel

    var body: some View {
        switch model.settings {
        case .valid(let settings):
            RemoteForm(model: model, settings: settings)
        case .missing:
            Form {
                Text("Remote access can't be set up until bridge-mail-mcp is set up.")
                Text("Run setup in Terminal first:")
                CommandText(command: Links.setupCommand)
                StopWithoutSettings(model: model)
                OtherFolderWarning(model: model)
            }
            .formStyle(.grouped)
        case .invalid:
            Form {
                Text(
                    "The settings file has a problem, so the app won't change it. See the Permissions tab."
                )
                Text("Every tool refuses until it's fixed, remote calls included.")
                StopWithoutSettings(model: model)
                OtherFolderWarning(model: model)
            }
            .formStyle(.grouped)
        }
    }
}

/// The loaded remote service reads another data folder's settings, so
/// nothing this app changes reaches it. Shown in every state of the tab.
private struct OtherFolderWarning: View {
    let model: AppModel

    var body: some View {
        if let other = model.remoteOtherFolder {
            Section {
                Text(
                    "The remote server uses a different data folder, so this app can't turn its remote access off: "
                ) + Text(verbatim: DisplayText.clean(other, limit: 200))
                Text(
                    "To stop it for good and register it with the usual folder, run these in a new Terminal window:"
                )
                CommandText(
                    command: RemoteForm.command + " remote unregister\n"
                        + RemoteService.registerCommand)
            }
        }
    }
}

/// Without usable settings every call refuses, but the remote server can
/// still be listening: offer to stop it.
private struct StopWithoutSettings: View {
    let model: AppModel

    var body: some View {
        if model.remoteRegistered {
            Section {
                if let line = model.status.lines.first(where: { $0.kind == .remote }) {
                    Text(verbatim: line.text)
                }
                Button("Stop the remote server") {
                    Alerts.saving { await model.setRemote(false) }
                }
                .disabled(model.isSwitchingRemote)
                Text("Or run this in Terminal:")
                CommandText(command: RemoteForm.command + " remote stop")
            }
        }
    }
}

private struct RemoteForm: View {
    let model: AppModel
    let settings: BridgeMailCore.Settings

    static let command = "cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp"

    var body: some View {
        Form {
            OtherFolderWarning(model: model)
            if let remote = settings.remote {
                switchSection(remote)
                limitSection(remote)
                activitySection
                setupSection(remote)
            } else {
                Section {
                    Text("Remote access isn't set up.")
                    Text(
                        "It lets an AI agent that runs in the cloud, rather than on this Mac, use your mail tools through a web address. Setting it up takes a tunnel and an identity provider."
                    )
                    .font(.callout).foregroundStyle(.secondary)
                    if let url = Links.remoteGuide {
                        Link("How to set up remote access", destination: url)
                    }
                }
            }
        }
        .formStyle(.grouped)
    }

    private var statusLine: StatusLine? {
        model.status.lines.first { $0.kind == .remote }
    }

    @ViewBuilder
    private func switchSection(_ remote: RemoteSettings) -> some View {
        let missing = remote.missingForStart
        let canTurnOn = missing.isEmpty && model.remoteRegistered
        Section {
            Toggle(
                "Remote access",
                isOn: Binding(
                    get: { remote.enabled },
                    set: { on in Alerts.saving { await model.setRemote(on) } })
            )
            // Turning it off always works; turning it on needs the setup done.
            .disabled(model.isSwitchingRemote || model.isSaving || (!remote.enabled && !canTurnOn))
            if let line = statusLine {
                LabeledContent("Server") {
                    Label {
                        Text(verbatim: line.text).multilineTextAlignment(.trailing)
                    } icon: {
                        Image(systemName: "circle.fill").foregroundStyle(line.level.color)
                    }
                    .accessibilityValue(line.level.words)
                }
            }
            if model.isSwitchingRemote {
                ProgressView().controlSize(.small)
            }
            if !remote.enabled && model.remoteServerRunning {
                // Off in the settings refuses every call, but the listener
                // should go too, for example after a stop that failed.
                Button("Stop the remote server") {
                    Alerts.saving { await model.setRemote(false) }
                }
                .disabled(model.isSwitchingRemote)
            }
            if !missing.isEmpty {
                Text("Remote access can't be switched on until these are set: ")
                    + Text(verbatim: missing.joined(separator: ", "))
                Text("Set them in Terminal, replacing the capitals with your own values:")
                CommandText(
                    command: [
                        "\(Self.command) settings remote url YOUR_PUBLIC_ADDRESS",
                        "\(Self.command) settings remote issuer YOUR_ISSUER",
                        "\(Self.command) settings remote allow-subject 'YOUR_SUBJECT'",
                    ].joined(separator: "\n"))
            }
            if !model.remoteRegistered {
                Text(
                    "The remote server isn't registered with macOS yet. Register it once in Terminal:"
                )
                CommandText(command: RemoteService.registerCommand)
            }
            Text(
                "Switching it off saves the setting first, so remote calls are refused at once, then stops the remote server. While it's on, the remote server starts when you log in."
            )
            .font(.caption).foregroundStyle(.secondary)
        }
    }

    private func limitSection(_ remote: RemoteSettings) -> some View {
        Section("Remote limit") {
            Text("Remote callers may use")
            Picker(
                "Remote callers may use",
                selection: Binding(
                    get: { remote.maxProfile },
                    set: { profile in
                        Alerts.saving { await model.change { $0.remote?.maxProfile = profile } }
                    })
            ) {
                Self.choice(
                    "Same as Permissions tab", CallerAccess.permissionsDescription(settings)
                )
                .tag(RemoteProfile.organize)
                Self.choice("Read only", "Even if the Permissions tab allows more")
                    .tag(RemoteProfile.readOnly)
            }
            .pickerStyle(.inline)
            .labelsHidden()
            .disabled(model.isSaving)
            Text(
                verbatim: CallerAccess.remoteNow(
                    settings, otherFolder: model.remoteOtherFolder != nil)
            )
            .font(.caption).foregroundStyle(.secondary)
        }
    }

    /// A choice's name with a description under it, as one text so
    /// that VoiceOver reads them together.
    private static func choice(_ name: String, _ description: String) -> Text {
        Text(verbatim: name + "\n")
            + Text(verbatim: description).font(.caption).foregroundStyle(.secondary)
    }

    private var activitySection: some View {
        Section("Remote activity") {
            LabeledContent("Last remote call") {
                if let call = model.feed.lastRemoteCall {
                    VStack(alignment: .trailing, spacing: 2) {
                        Text(verbatim: call.tool).bold()
                        Text(verbatim: call.caller).foregroundStyle(.secondary)
                        Text(
                            verbatim: call.startedAt?.formatted(date: .abbreviated, time: .standard)
                                ?? "?"
                        )
                        .foregroundStyle(.secondary).monospacedDigit()
                    }
                    .lineLimit(1)
                    .clipped()
                } else {
                    Text("None yet").foregroundStyle(.secondary)
                }
            }
            LabeledContent("Requests refused for authentication") {
                if let rejections = RemoteStatus.rejections(model.feed, now: Date()) {
                    VStack(alignment: .trailing, spacing: 2) {
                        Text(verbatim: rejections.countText).monospacedDigit()
                        if let latest = rejections.latest {
                            Text(
                                "Newest at \(latest.formatted(date: .abbreviated, time: .standard))"
                            )
                            .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                } else {
                    Text(
                        model.feed.shownProblem == nil
                            ? "The remote server isn't running"
                            : "Unknown: the activity log can't be read"
                    )
                    .foregroundStyle(.secondary)
                }
            }
            Text(
                "Counted since the remote server started. Anyone who knows your public address can send requests without a valid token; each one is refused."
            )
            .font(.caption).foregroundStyle(.secondary)
        }
    }

    private func setupSection(_ remote: RemoteSettings) -> some View {
        Section("Setup") {
            LabeledContent("Public address") { Self.value(remote.publicURL) }
            LabeledContent("Issuer") { Self.value(remote.issuer) }
            LabeledContent("Allowed subjects") {
                if remote.allowedSubjects.isEmpty {
                    Text("None: nobody is let in").foregroundStyle(.secondary)
                } else {
                    VStack(alignment: .trailing, spacing: 2) {
                        // By position: Swift treats some differently written text as equal.
                        ForEach(Array(remote.allowedSubjects.enumerated()), id: \.offset) {
                            _, subject in
                            Text(verbatim: DisplayText.clean(subject, limit: 255))
                                .lineLimit(1).clipped().textSelection(.enabled)
                        }
                    }
                }
            }
            LabeledContent("Port") { Text(verbatim: "127.0.0.1:\(remote.port)") }
            Text(
                "You can't change these here yet. Step 3 of the remote access guide has the Terminal commands that change them."
            )
            if let url = Links.remoteGuide {
                Link("Remote access guide", destination: url)
            }
            Text("To check the remote server from Terminal, run:")
            CommandText(command: "\(Self.command) remote status")
        }
    }

    @ViewBuilder
    private static func value(_ text: String?) -> some View {
        if let text {
            Text(verbatim: DisplayText.clean(text, limit: 300))
                .lineLimit(2).clipped().textSelection(.enabled)
        } else {
            Text("Not set").foregroundStyle(.secondary)
        }
    }
}
