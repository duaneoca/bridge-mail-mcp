import AppKit
import BridgeMailCore
import SwiftUI

/// Profile, tools, folders mail can't be moved into, pause, and subjects. Every
/// control saves through `AppModel.change`, which changes only that one setting.
/// Open at Login is at the end; it's macOS's setting, not in the settings file.
struct PermissionsView: View {
    let model: AppModel

    var body: some View {
        switch model.settings {
        case .valid(let settings):
            PermissionsForm(model: model, settings: settings)
        case .missing:
            Form {
                Text("Settings can't be changed here until bridge-mail-mcp is set up.")
                Text(
                    "Save your Bridge account on the Setup tab. It creates a read-only settings file."
                )
                OpenAtLoginSection()
            }
            .formStyle(.grouped)
        case .invalid(let problem):
            Form {
                Text("The settings file has a problem, so the app won't change it.")
                Text(verbatim: DisplayText.clean(problem.message, limit: 1_500))
                    .textSelection(.enabled)
                    .lineLimit(12)
                    .clipped()
                if model.canRepair {
                    Text(
                        "Every tool refuses until it's fixed. Repair replaces it with a paused file that keeps your Bridge account, after saving a copy. You then set your other choices again."
                    )
                    RepairButton(model: model)
                } else {
                    Text("Every tool refuses until it's fixed. To see the problem, run:")
                    CommandText(command: Links.settingsShowCommand)
                    Text("To make every tool refuse on purpose while you fix it, run:")
                    CommandText(command: AppModel.pauseCommand)
                }
                OpenAtLoginSection()
            }
            .formStyle(.grouped)
        }
    }
}

/// Replaces a settings file with a problem with a paused one, after asking.
struct RepairButton: View {
    let model: AppModel

    var body: some View {
        Button("Repair\u{2026}") { Self.repair(model) }
            .disabled(model.isSaving)
    }

    /// Ask, then repair and say what happened.
    @MainActor
    static func repair(_ model: AppModel) {
        guard
            Alerts.confirm(
                "Repair the settings file?",
                "A copy of the file is saved in the data folder. Then it\u{2019}s replaced with one that keeps your Bridge account and is paused, so every tool refuses until you turn Pause off. Every other setting goes back to its default, including remote access, which turns off.",
                action: "Repair")
        else { return }
        Task { @MainActor in Alerts.show(await model.repair()) }
    }
}

private struct PermissionsForm: View {
    let model: AppModel
    let settings: BridgeMailCore.Settings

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
                Text(
                    "Applies to every AI app, on this Mac and remote. The Remote tab can limit remote callers further."
                )
                .font(.caption).foregroundStyle(.secondary)
            }

            FolderSection(model: model, folders: settings.blockedFolders)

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

            OpenAtLoginSection()
        }
        .formStyle(.grouped)
        .disabled(model.isSaving)
    }
}

/// The folders mail can't be moved into, with + and - below the list.
private struct FolderSection: View {
    let model: AppModel
    let folders: [String]
    /// By position: Swift treats some differently written names as equal.
    @State private var selection: Int?
    @State private var isAdding = false

    /// A row's height and the most rows shown before the list scrolls.
    private static let rowHeight: CGFloat = 28
    private static let maxRows = 8

    private var selectedFolder: String? {
        guard let selection, folders.indices.contains(selection) else { return nil }
        return folders[selection]
    }

    var body: some View {
        Section {
            VStack(spacing: 0) {
                List(selection: $selection) {
                    LabeledContent("Trash and Spam") { Text("Always on this list") }
                        .foregroundStyle(.secondary)
                        .selectionDisabled()
                    ForEach(Array(folders.enumerated()), id: \.offset) { _, folder in
                        Text(verbatim: BlockedFolders.display(folder))
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .help(Text(verbatim: BlockedFolders.display(folder)))
                    }
                }
                .environment(\.defaultMinListRowHeight, Self.rowHeight)
                .frame(height: Self.rowHeight * CGFloat(min(folders.count + 2, Self.maxRows)))
                .onDeleteCommand(perform: remove)
                Divider()
                HStack(spacing: 0) {
                    Button {
                        isAdding = true
                    } label: {
                        Image(systemName: "plus").frame(width: 28, height: 24)
                            .contentShape(Rectangle())
                    }
                    .accessibilityLabel("Add folder")
                    .help("Add folder")
                    Divider()
                    Button(action: remove) {
                        Image(systemName: "minus").frame(width: 28, height: 24)
                            .contentShape(Rectangle())
                    }
                    .accessibilityLabel("Remove folder")
                    .help("Remove folder")
                    .disabled(selectedFolder == nil)
                    Divider()
                    Spacer()
                }
                .buttonStyle(.borderless)
                .frame(height: 24)
            }
            .listRowInsets(EdgeInsets())
        } header: {
            Text("Don't move mail into these folders")
        } footer: {
            Text(
                "Folders inside these are covered too. The assistant can still read mail in all of them."
            )
            .font(.caption).foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        // By bytes, for the same reason as above. After any change, the same
        // position can be another folder.
        .onChange(of: folders.map { Array($0.utf8) }) { selection = nil }
        .sheet(isPresented: $isAdding) { AddFolderSheet(model: model) }
    }

    private func remove() {
        guard let folder = selectedFolder else { return }
        Alerts.saving { await model.unblock(folder) }
    }
}

/// Asks for a folder's name, and stays open with the reason if it can't be added.
private struct AddFolderSheet: View {
    let model: AppModel
    @Environment(\.dismiss) private var dismiss
    @FocusState private var isFocused: Bool
    @State private var name = ""
    @State private var problem: String?
    @State private var isAdding = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Add a folder").font(.headline)
            TextField("Folder name", text: $name, prompt: Text("Folders/Receipts"))
                .textFieldStyle(.roundedBorder)
                .focused($isFocused)
                .onChange(of: name) { problem = nil }
            if let problem {
                Text(verbatim: problem)
                    .foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text("Type the name as Bridge shows it, such as Folders/Receipts.")
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button("Add", action: add)
                    .keyboardShortcut(.defaultAction)
                    .disabled(isAdding)
            }
            .padding(.top, 4)
        }
        .padding(20)
        .frame(width: 380)
        .onAppear { isFocused = true }
    }

    private func add() {
        guard !isAdding else { return }
        isAdding = true
        let folder = name
        Task { @MainActor in
            problem = await model.block(folder)
            isAdding = false
            if problem == nil { dismiss() } else { isFocused = true }
        }
    }
}

/// Open at Login. macOS keeps this setting and System Settings can change it
/// too, so it's read again whenever the user comes back to the app.
private struct OpenAtLoginSection: View {
    @State private var isOn = LoginItem.isEnabled
    @Environment(UpdateModel.self) private var updates

    var body: some View {
        Section("This app") {
            Toggle(
                "Open at Login",
                isOn: Binding(
                    get: { isOn },
                    set: { wanted in
                        let message = LoginItem.set(wanted)
                        isOn = LoginItem.isEnabled
                        if let message { Alerts.show(message) }
                    }))
            Text(
                "Opens this menu bar app when you log in to your Mac. The assistant can use bridge-mail-mcp only while this app is open, so turn this on to keep access after a restart."
            )
            .font(.caption).foregroundStyle(.secondary)
            @Bindable var updates = updates
            Toggle("Check for updates once a day", isOn: $updates.isDailyCheckOn)
            Text(
                "Asks GitHub for the latest release and shows a newer one in the menu. It sends nothing about you or your mail; GitHub sees your internet address, as for any web page. You can also choose Check for Updates in the menu at any time."
            )
            .font(.caption).foregroundStyle(.secondary)
        }
        .onAppear { isOn = LoginItem.isEnabled }
        .onReceive(
            NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)
        ) { _ in isOn = LoginItem.isEnabled }
    }
}
