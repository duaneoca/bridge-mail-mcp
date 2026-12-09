import BridgeMailCore
import SwiftUI

/// Profile, tools, blocked folders, pause, and subjects. Every control saves
/// through `AppModel.change`, which changes only that one setting.
struct PermissionsView: View {
    let model: AppModel

    var body: some View {
        switch model.settings {
        case .valid(let settings):
            PermissionsForm(model: model, settings: settings)
        case .missing:
            Form {
                Text("Settings can't be changed here until bridge-mail-mcp is set up.")
                Text("Run setup in Terminal. It creates a read-only settings file:")
                CommandText(command: Links.setupCommand)
            }
            .formStyle(.grouped)
        case .invalid(let problem):
            Form {
                Text("The settings file has a problem, so the app won't change it.")
                Text(verbatim: DisplayText.clean(problem.message, limit: 1_500))
                    .textSelection(.enabled)
                    .lineLimit(12)
                    .clipped()
                Text("Every tool refuses until it's fixed. To see the problem, run:")
                CommandText(command: Links.settingsShowCommand)
                Text("To make every tool refuse on purpose while you fix it, run:")
                CommandText(command: AppModel.pauseCommand)
            }
            .formStyle(.grouped)
        }
    }
}

private struct PermissionsForm: View {
    let model: AppModel
    let settings: BridgeMailCore.Settings
    @State private var newFolder = ""
    @State private var folderError: String?

    private func save(_ edit: @escaping @Sendable (inout BridgeMailCore.Settings) -> Void) {
        Alerts.saving { await model.change(edit) }
    }

    var body: some View {
        Form {
            Section {
                Toggle(
                    "Pause",
                    isOn: Binding(
                        get: { settings.killSwitch },
                        set: { paused in Alerts.saving { await model.setPaused(paused) } }))
                Text("While paused, every tool refuses, including get_permissions.")
                    .font(.caption).foregroundStyle(.secondary)
            }

            Section("Profile") {
                Picker(
                    "Profile",
                    selection: Binding(
                        get: { settings.profile },
                        set: { profile in save { $0.profile = profile } })
                ) {
                    Text("Read only").tag(Profile.readOnly)
                    Text("Organize").tag(Profile.organize)
                    Text("Custom").tag(Profile.custom)
                }
                .pickerStyle(.radioGroup)
                if settings.profile == .custom {
                    ForEach(MailTool.allCases, id: \.self) { tool in
                        Toggle(
                            tool.rawValue,
                            isOn: Binding(
                                get: { settings.enabledTools.contains(tool) },
                                set: { on in
                                    save { settings in
                                        if on {
                                            settings.enabledTools.insert(tool)
                                        } else {
                                            settings.enabledTools.remove(tool)
                                        }
                                    }
                                }))
                    }
                    Text("The read tools are always on.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }

            Section("Blocked folders") {
                LabeledContent("Trash and Spam") {
                    Text("Always blocked").foregroundStyle(.secondary)
                }
                // By position: Swift treats some differently written names as equal.
                ForEach(Array(settings.blockedFolders.enumerated()), id: \.offset) { _, folder in
                    LabeledContent {
                        Button("Remove") {
                            Alerts.saving { await model.unblock(folder) }
                        }
                    } label: {
                        Text(verbatim: BlockedFolders.display(folder))
                            .lineLimit(1)
                            .clipped()
                    }
                }
                HStack {
                    TextField(
                        "Folder, as Bridge names it (for example Folders/Receipts)",
                        text: $newFolder
                    )
                    .onSubmit(add)
                    Button("Add", action: add)
                }
                if let folderError {
                    Text(verbatim: folderError).foregroundStyle(.red)
                }
                Text("Blocking a folder also blocks every folder inside it.")
                    .font(.caption).foregroundStyle(.secondary)
            }

            Section("Activity log") {
                Toggle(
                    "Log subjects",
                    isOn: Binding(
                        get: { settings.includeSubjects },
                        set: { on in save { $0.includeSubjects = on } }))
                Text(
                    "Adds message subjects to the activity log, which any program running as you can read."
                )
                .font(.caption).foregroundStyle(.secondary)
            }

            Text("Changes apply to the assistant's next tool call.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .formStyle(.grouped)
        .disabled(model.isSaving)
    }

    private func add() {
        let folder = newFolder
        Task { @MainActor in
            if let message = await model.block(folder) {
                folderError = message
            } else {
                folderError = nil
                newFolder = ""
            }
        }
    }
}
