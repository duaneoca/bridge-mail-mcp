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

            ReadSection(model: model, read: settings.read)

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

/// Which folders the assistant can read (decision 0029): the mode, the
/// folders chosen for it, and a button that lists Bridge's folders to tick.
private struct ReadSection: View {
    let model: AppModel
    let read: ReadSettings?
    @State private var isChoosing = false

    private var mode: ReadMode { read?.mode ?? .all }
    private var chosen: [String] { PrivateFolders.chosen(read, mode: mode) }

    var body: some View {
        Section {
            Picker(
                "Folders",
                selection: Binding(get: { mode }, set: { wanted in setMode(wanted) })
            ) {
                Text("All folders").tag(ReadMode.all)
                Text("All but the folders I hide").tag(ReadMode.allExcept)
                Text("Only the folders I choose").tag(ReadMode.only)
            }
            .pickerStyle(.radioGroup)
            if mode != .all {
                if chosen.isEmpty {
                    Text(mode == .allExcept ? "No folders hidden yet." : "No folders chosen yet.")
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(Array(chosen.enumerated()), id: \.offset) { _, folder in
                        Text(verbatim: BlockedFolders.display(folder))
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .help(Text(verbatim: BlockedFolders.display(folder)))
                    }
                }
                Button(
                    mode == .allExcept ? "Choose Folders to Hide\u{2026}" : "Choose Folders\u{2026}"
                ) {
                    isChoosing = true
                }
            }
        } header: {
            Text("Folders the assistant can read")
        } footer: {
            Group {
                switch mode {
                case .all:
                    Text("The assistant can read every folder.")
                case .allExcept:
                    Text(
                        "Folders inside a hidden folder are hidden too. So are All Mail, Starred, and every label, because they show mail from the hidden folders."
                    )
                case .only:
                    Text(
                        "Folders inside these, and folders made later, stay private. All Mail is never readable."
                    )
                }
            }
            .font(.caption).foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .sheet(isPresented: $isChoosing) {
            FolderPickerSheet(model: model, mode: mode, original: chosen)
        }
    }

    private func setMode(_ wanted: ReadMode) {
        guard wanted != mode else { return }
        if PrivateFolders.modeChangeWidens(from: mode, to: wanted) {
            let text =
                wanted == .all
                ? "The assistant will be able to read mail in every folder, including All Mail, which holds a copy of every message."
                : "Folders private now may become readable. Each choice keeps its own list, so check the folders for this one."
            guard Alerts.confirm("Let the assistant read more?", text, action: "Change") else {
                return
            }
        }
        let seen = mode
        Alerts.saving { await model.setReadMode(wanted, from: seen) }
    }
}

/// Lists Bridge's folders with a box to tick for each. In "all but" mode a
/// ticked folder is hidden; in "only" mode it is readable. Saving asks first
/// if the change lets the assistant read more.
private struct FolderPickerSheet: View {
    let model: AppModel
    /// The mode and its list as they were when the sheet opened. Kept as
    /// state, so a settings refresh while it is open doesn't change what
    /// Save compares with.
    @State private var mode: ReadMode
    @State private var original: [String]
    @Environment(\.dismiss) private var dismiss
    @State private var listing: FolderListing?
    @State private var problem: String?
    @State private var selected: [String] = []
    @State private var isSaving = false

    init(model: AppModel, mode: ReadMode, original: [String]) {
        self.model = model
        _mode = State(initialValue: mode)
        _original = State(initialValue: original)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(
                mode == .allExcept
                    ? "Hide folders from the assistant"
                    : "Let the assistant read only these folders"
            )
            .font(.headline)
            content
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button("Save", action: save)
                    .keyboardShortcut(.defaultAction)
                    .disabled(listing == nil || isSaving)
            }
        }
        .padding(20)
        .frame(width: 460, height: 520)
        .task { await load() }
    }

    @ViewBuilder private var content: some View {
        if let listing {
            let missing = PrivateFolders.missing(selected, listing: listing, mode: mode)
            List {
                if !missing.isEmpty, !listing.more {
                    Section {
                        ForEach(Array(missing.enumerated()), id: \.offset) { _, name in
                            row(name, note: "Not in Bridge any more", warning: true, enabled: true)
                        }
                    } header: {
                        Label(
                            "Bridge no longer has these folders. Untick them to take them off the list.",
                            systemImage: "exclamationmark.triangle"
                        )
                        .foregroundStyle(.orange)
                    }
                }
                Section {
                    ForEach(Array(listing.folders.enumerated()), id: \.offset) { _, folder in
                        listedRow(folder)
                    }
                }
            }
            if listing.more {
                Text(
                    "Bridge has folders this list can't show. To keep them private, hide a folder that holds them, or use Only mode."
                )
                .font(.caption).foregroundStyle(.secondary)
            }
            if let problem {
                Text(verbatim: problem).foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else if let problem {
            VStack(alignment: .leading, spacing: 8) {
                Text("Couldn't get the folders from Bridge.")
                Text(verbatim: DisplayText.clean(problem, limit: 1_000))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Button("Try Again") { Task { await load() } }
            }
            Spacer()
        } else {
            HStack {
                ProgressView().controlSize(.small)
                Text("Asking Bridge for your folders\u{2026}")
            }
            Spacer()
        }
    }

    @ViewBuilder private func listedRow(_ folder: ListedFolder) -> some View {
        let isChosen = PrivateFolders.contains(selected, folder.name, mode: mode)
        if mode == .allExcept, !folder.inAllExcept {
            row(folder.name, note: "Always hidden in this mode", isOn: true, enabled: false)
        } else if mode == .only, !folder.inOnly {
            row(folder.name, note: "Never readable", isOn: false, enabled: false)
        } else if mode == .only, !folder.selectable {
            row(folder.name, note: "Holds only other folders", isOn: false, enabled: false)
        } else if mode == .allExcept, !isChosen,
            let parent = PrivateFolders.hiddenBy(folder.name, hidden: selected)
        {
            row(
                folder.name, note: "Hidden with " + BlockedFolders.display(parent), isOn: true,
                enabled: false)
        } else if mode == .only, isChosen, folder.showsCopies {
            row(
                folder.name, note: "Shows copies of mail from other folders, private ones too",
                warning: true, enabled: true)
        } else {
            row(folder.name, note: nil, enabled: true)
        }
    }

    /// One folder with its box. `isOn` overrides the box for rows that can't change.
    private func row(
        _ name: String, note: String?, warning: Bool = false, isOn: Bool? = nil, enabled: Bool
    ) -> some View {
        Toggle(
            isOn: Binding(
                get: { isOn ?? PrivateFolders.contains(selected, name, mode: mode) },
                set: { on in toggle(name, on) })
        ) {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: BlockedFolders.display(name))
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .help(Text(verbatim: BlockedFolders.display(name)))
                if let note {
                    Text(verbatim: note)
                        .font(.caption)
                        .foregroundStyle(warning ? .orange : .secondary)
                }
            }
        }
        .toggleStyle(.checkbox)
        .disabled(!enabled)
    }

    private func toggle(_ name: String, _ on: Bool) {
        problem = nil
        if on {
            if !selected.contains(where: { PrivateFolders.same($0, name) }) {
                selected.append(name)
            }
        } else {
            selected.removeAll { PrivateFolders.contains([$0], name, mode: mode) }
        }
    }

    private func load() async {
        problem = nil
        selected = original
        switch await model.listFolders() {
        case .success(let found): listing = found
        case .failure(let error): problem = error.message
        }
    }

    private func save() {
        let added = selected.filter { name in !original.contains { PrivateFolders.same($0, name) } }
        let removed = original.filter { name in
            !selected.contains { PrivateFolders.same($0, name) }
        }
        guard !added.isEmpty || !removed.isEmpty else {
            dismiss()
            return
        }
        let widened = PrivateFolders.widened(from: original, to: selected, mode: mode)
        if !widened.isEmpty {
            let shown = widened.prefix(10).map { "\u{2022} " + BlockedFolders.display($0) }
            var text =
                "The assistant will be able to read mail in:\n" + shown.joined(separator: "\n")
            if widened.count > shown.count { text += "\nand \(widened.count - shown.count) more" }
            if mode == .allExcept {
                text += "\nand the folders inside them."
            }
            let copies = widened.filter { name in
                listing?.folders.contains { PrivateFolders.same($0.name, name) && $0.showsCopies }
                    ?? false
            }
            if mode == .only, !copies.isEmpty {
                text +=
                    "\n\nStarred and labels show copies of messages from other folders, private ones too."
            }
            guard Alerts.confirm("Let the assistant read more?", text, action: "Save") else {
                return
            }
        }
        isSaving = true
        Task { @MainActor in
            problem = await model.changeReadFolders(adding: added, removing: removed, mode: mode)
            isSaving = false
            if problem == nil { dismiss() }
        }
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
