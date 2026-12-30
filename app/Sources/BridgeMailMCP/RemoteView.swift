import BridgeMailCore
import SwiftUI

/// Remote access: the on and off switch, the remote limit, what the remote
/// server is doing, and its setup.
struct RemoteView: View {
    let model: AppModel

    var body: some View {
        switch model.settings {
        case .valid(let settings):
            RemoteForm(model: model, settings: settings)
        case .missing:
            Form {
                Text("Remote access can't be set up until bridge-mail-mcp is set up.")
                Text("Save your Bridge account on the Setup tab first.")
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
                if model.canRegisterRemote {
                    Button("Register It with This App\u{2019}s Folder\u{2026}") {
                        guard
                            Alerts.confirm(
                                "Register the remote server again?",
                                "This stops the remote server and registers it again with this app\u{2019}s data folder. It then follows the settings shown here, including the Remote access switch.",
                                action: "Register")
                        else { return }
                        Alerts.saving { await model.registerRemote(fresh: true) }
                    }
                    .disabled(model.isSwitchingRemote || model.isSaving)
                } else {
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
                RemoteSetupSection(model: model, remote: remote)
            } else {
                Section {
                    Text("Remote access isn't set up.")
                    Text(
                        "It lets an AI agent that runs in the cloud, rather than on this Mac, use your mail tools through a web address. Setting it up takes a tunnel and an identity provider. Fill in the values below as the guide describes."
                    )
                    .font(.callout).foregroundStyle(.secondary)
                    if let url = Links.remoteGuide {
                        Link("How to set up remote access", destination: url)
                    }
                }
                RemoteSetupSection(model: model, remote: RemoteSettings())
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
        let canTurnOn =
            missing.isEmpty && (model.remoteRegistered || model.canRegisterRemote)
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
            if let version = RemoteStatus.freshServers(model.feed, now: Date()).first?.version {
                LabeledContent("Version") {
                    Text(verbatim: DisplayText.clean(version, limit: 40))
                }
            }
            if !missing.isEmpty {
                Text(
                    "Remote access can't be switched on until the public address, the issuer, and at least one allowed subject are set below."
                )
            }
            if !model.remoteRegistered && !model.canRegisterRemote {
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
}

/// The remote server's setup: the public address, the issuer, who may sign
/// in, and the port. Each change is checked as the server would check it,
/// and saved on its own.
private struct RemoteSetupSection: View {
    let model: AppModel
    let remote: RemoteSettings
    @State private var newSubject = ""

    var body: some View {
        Section("Setup") {
            SettingField(
                title: "Public address", saved: remote.publicURL,
                prompt: "https://mail.example.com/mcp", disabled: model.isSaving
            ) { await model.setRemoteAddress(.publicURL, to: $0) }
            Text(
                "The https:// address your tunnel gives. Changing it restarts the remote server."
            )
            .font(.caption).foregroundStyle(.secondary)
            SettingField(
                title: "Issuer", saved: remote.issuer, prompt: "https://example.auth0.com/",
                disabled: model.isSaving
            ) { issuer in
                // Subjects are unique only within one issuer: confirm a change
                // that applies to the next request.
                if remote.enabled,
                    !Alerts.confirm(
                        "Change the issuer while remote access is on?",
                        "It applies to the next request. Your allowed subjects stay, and each is then trusted from the new issuer, so check they belong to it.",
                        action: "Change")
                {
                    return nil
                }
                return await model.setRemoteAddress(.issuer, to: issuer)
            }
            Text("Your identity provider\u{2019}s issuer address, exactly as it gives it.")
                .font(.caption).foregroundStyle(.secondary)
            subjects
            SettingField(
                title: "Port", saved: String(remote.port),
                prompt: String(RemoteSettings.defaultPort),
                disabled: model.isSaving
            ) { await model.setRemotePort($0) }
            Text(
                "The remote server listens on 127.0.0.1 at this port. Point your tunnel at it. Changing it restarts the remote server."
            )
            .font(.caption).foregroundStyle(.secondary)
            if let url = Links.remoteGuide {
                Link("Remote access guide", destination: url)
            }
        }
    }

    @ViewBuilder
    private var subjects: some View {
        LabeledContent("Allowed subjects") {
            if remote.allowedSubjects.isEmpty {
                Text("None: nobody is let in").foregroundStyle(.secondary)
            }
        }
        // By position: Swift treats some differently written text as equal.
        ForEach(Array(remote.allowedSubjects.enumerated()), id: \.offset) { _, subject in
            HStack {
                Text(verbatim: DisplayText.clean(subject, limit: 255))
                    .lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                Spacer()
                Button {
                    Alerts.saving { await model.disallowSubject(subject) }
                } label: {
                    Image(systemName: "minus.circle")
                }
                .buttonStyle(.borderless)
                .accessibilityLabel("Remove")
                .help("Stop letting this subject in")
                .disabled(model.isSaving)
            }
        }
        HStack {
            TextField("Add a subject", text: $newSubject, prompt: Text("auth0|1234567890"))
                .labelsHidden()
                .onSubmit(add)
            Button("Add", action: add)
                .disabled(
                    model.isSaving
                        || newSubject.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
        Text(
            "Who may use remote access: the subject (sub) of each person\u{2019}s token, as your identity provider shows it. Nobody else is let in."
        )
        .font(.caption).foregroundStyle(.secondary)
    }

    private func add() {
        let subject = newSubject
        Task { @MainActor in
            if let message = await model.allowSubject(subject) {
                Alerts.show(message)
            } else {
                newSubject = ""
            }
        }
    }
}

/// A text setting, saved when the user presses Return or clicks Save.
/// Until then the field shows what they typed; after a refusal it keeps it.
private struct SettingField: View {
    let title: String
    let saved: String?
    let prompt: String
    let disabled: Bool
    let save: @MainActor (String) async -> String?
    @State private var draft: String?

    private var changed: Bool { draft.map { $0 != (saved ?? "") } ?? false }

    var body: some View {
        LabeledContent(title) {
            HStack {
                TextField(
                    title,
                    text: Binding(get: { draft ?? saved ?? "" }, set: { draft = $0 }),
                    prompt: Text(verbatim: prompt)
                )
                .labelsHidden()
                .multilineTextAlignment(.trailing)
                .onSubmit(commit)
                if changed {
                    Button("Save", action: commit).disabled(disabled)
                }
            }
        }
    }

    private func commit() {
        guard changed, let value = draft else { return }
        Task { @MainActor in
            if let message = await save(value) {
                Alerts.show(message)
            } else {
                draft = nil
            }
        }
    }
}
