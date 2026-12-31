import Foundation
import Testing

@testable import BridgeMailCore

/// The private folder picker's rules and its server command (decision 0029).
@MainActor
struct PrivateFoldersTests {
    /// "Café" written with one code point and with two, which Swift's `==`
    /// calls equal and Python's doesn't.
    static let composed = "Folders/Caf\u{E9}"
    static let decomposed = "Folders/Cafe\u{301}"

    static let readOnly = """
        {"schema_version": 1, "kill_switch": false, "profile": "read_only"}
        """
    static let hidingPersonal = """
        {"schema_version": 3, "kill_switch": false, "profile": "read_only", "read": {\
        "mode": "all_except", "hidden_folders": ["Folders/Personal"], \
        "readable_folders": ["INBOX"]}}
        """

    static let listing = FolderListing(
        folders: [
            ListedFolder(name: "INBOX", selectable: true, inAllExcept: true, inOnly: true),
            ListedFolder(name: "Folders", selectable: false, inAllExcept: true, inOnly: true),
            ListedFolder(
                name: "Folders/Personal", selectable: true, inAllExcept: true, inOnly: true),
            ListedFolder(name: "All Mail", selectable: true, inAllExcept: false, inOnly: false),
            ListedFolder(name: "Starred", selectable: true, inAllExcept: false, inOnly: true),
        ], more: false)

    let folder: TempFolder
    init() throws { folder = try TempFolder() }

    func model(commands: ServerCommands? = nil) -> AppModel {
        AppModel(
            reader: ActivityReader(path: folder.path + "/activity.db"), store: folder.store,
            commands: commands, clock: { StatusModelTests.now })
    }

    var read: ReadSettings? {
        guard case .valid(let settings) = folder.store.load() else { return nil }
        return settings.read
    }

    // MARK: Rules

    @Test func namesCompareAsPythonCompares() {
        #expect(!PrivateFolders.same(Self.composed, Self.decomposed))
        #expect(PrivateFolders.same(Self.composed, Self.composed))
        #expect(!PrivateFolders.contains([Self.composed], Self.decomposed, mode: .only))
        #expect(PrivateFolders.contains(["inbox"], "INBOX", mode: .only))
        #expect(PrivateFolders.contains(["inbox"], "INBOX", mode: .allExcept))
        #expect(
            PrivateFolders.contains(["folders.personal/"], "Folders/Personal", mode: .allExcept))
        #expect(PrivateFolders.contains([Self.composed], Self.decomposed, mode: .allExcept))
        #expect(!PrivateFolders.contains(["Folders"], "Folders/Personal", mode: .allExcept))
        #expect(!PrivateFolders.contains(["INBOX"], "INBOX", mode: .all))
        // A dotless i is not an ASCII i, so it never names INBOX.
        #expect(!PrivateFolders.contains(["\u{131}nbox"], "INBOX", mode: .only))
    }

    @Test func whatEachModeLetsTheUserChoose() {
        let byName = Dictionary(
            uniqueKeysWithValues: Self.listing.folders.map { ($0.name, $0) })
        #expect(byName["Folders"]?.canChoose(in: .allExcept) == true)
        #expect(byName["Folders"]?.canChoose(in: .only) == false)
        #expect(byName["All Mail"]?.canChoose(in: .allExcept) == false)
        #expect(byName["All Mail"]?.canChoose(in: .only) == false)
        #expect(byName["Starred"]?.canChoose(in: .allExcept) == false)
        #expect(byName["Starred"]?.canChoose(in: .only) == true)
        #expect(byName["Starred"]?.showsCopies == true)
        #expect(byName["INBOX"]?.showsCopies == false)
        #expect(byName["INBOX"]?.canChoose(in: .all) == false)
    }

    @Test func foldersInsideAHiddenFolderAreHiddenWithIt() {
        let hidden = ["Folders/Personal"]
        #expect(PrivateFolders.hiddenBy("Folders/Personal/Old", hidden: hidden) == hidden[0])
        #expect(PrivateFolders.hiddenBy("folders.personal.old", hidden: hidden) == hidden[0])
        #expect(PrivateFolders.hiddenBy(" FOLDERS/PERSONAL/OLD ", hidden: hidden) == hidden[0])
        #expect(PrivateFolders.hiddenBy(" FOLDERS/PERSONAL/ ", hidden: hidden) == nil)
        #expect(PrivateFolders.hiddenBy("Folders/Personal", hidden: hidden) == nil)
        #expect(PrivateFolders.hiddenBy("folders/personal", hidden: hidden) == nil)
        #expect(PrivateFolders.hiddenBy("Folders/PersonalOld", hidden: hidden) == nil)
        #expect(PrivateFolders.hiddenBy("Folders", hidden: hidden) == nil)
        #expect(
            PrivateFolders.hiddenBy(Self.decomposed + "/Old", hidden: [Self.composed])
                == Self.composed)
    }

    @Test func chosenFoldersBridgeNoLongerHas() {
        let chosen = ["Folders/Personal", "Folders/Gone", "inbox"]
        #expect(
            PrivateFolders.missing(chosen, listing: Self.listing, mode: .only) == ["Folders/Gone"])
        // A hidden name written another way still hides Bridge's folder, so it isn't missing.
        let hidden = ["folders/personal", "Folders/Gone", "FOLDERS.Personal/"]
        #expect(
            PrivateFolders.missing(hidden, listing: Self.listing, mode: .allExcept)
                == ["Folders/Gone"])
        #expect(
            PrivateFolders.missing(["Folders/Personal"], listing: Self.listing, mode: .only)
                == [])
    }

    @Test func changesThatLetTheAssistantReadMore() {
        let old = ["A", "B"]
        let new = ["B", "C"]
        #expect(PrivateFolders.widened(from: old, to: new, mode: .allExcept) == ["A"])
        #expect(PrivateFolders.widened(from: old, to: new, mode: .only) == ["C"])
        #expect(PrivateFolders.widened(from: old, to: new, mode: .all) == [])
        #expect(
            PrivateFolders.widened(from: [Self.composed], to: [Self.decomposed], mode: .only)
                == [Self.decomposed])
        #expect(!PrivateFolders.modeChangeWidens(from: .all, to: .only))
        #expect(!PrivateFolders.modeChangeWidens(from: .all, to: .allExcept))
        #expect(PrivateFolders.modeChangeWidens(from: .only, to: .all))
        #expect(PrivateFolders.modeChangeWidens(from: .only, to: .allExcept))
        #expect(PrivateFolders.modeChangeWidens(from: .allExcept, to: .only))
        #expect(!PrivateFolders.modeChangeWidens(from: .only, to: .only))
    }

    @Test func partsCompareByScalarsAsThePythonServerDoes() {
        // NFKC and case folding turn these into different code points in
        // Python, so the server doesn't hide one through the other, though
        // Swift's `==` calls them equal.
        let hidden = "Folders/\u{390}"
        let listed = "Folders/\u{3AA}\u{301}"
        #expect(!PrivateFolders.contains([hidden], listed, mode: .allExcept))
        #expect(PrivateFolders.hiddenBy(listed + "/Old", hidden: [hidden]) == nil)
        let listing = FolderListing(
            folders: [
                ListedFolder(name: listed, selectable: true, inAllExcept: true, inOnly: true)
            ],
            more: false)
        #expect(PrivateFolders.missing([hidden], listing: listing, mode: .allExcept) == [hidden])
    }

    @Test func aCharacterTheServerDoesntKnowMatchesOnlyExactly() {
        let unknown = "Folders/X\u{378}"
        #expect(PrivateFolders.contains([unknown], unknown, mode: .allExcept))
        #expect(!PrivateFolders.contains([unknown], "folders/x\u{378}", mode: .allExcept))
        #expect(PrivateFolders.hiddenBy(unknown + "/Old", hidden: [unknown]) == nil)
        #expect(PrivateFolders.hiddenBy("Folders/X/Old", hidden: ["Folders/X"]) == "Folders/X")
    }

    // MARK: Saving

    @Test func aModeChangedMeanwhileIsntOverwritten() async throws {
        try folder.write(Self.hidingPersonal)
        let message = await model().setReadMode(.all, from: .only)
        #expect(message == ReadChangeError.changed.message)
        #expect(read?.mode == .allExcept)
    }

    @Test func choosingAModeMakesTheReadSection() async throws {
        try folder.write(Self.readOnly)
        let model = model()
        #expect(await model.setReadMode(.all, from: .all) == nil)
        #expect(read == nil, "all folders with no read section changes nothing")
        #expect(try folder.read().contains("\"schema_version\": 1"))
        #expect(await model.setReadMode(.only, from: .all) == nil)
        #expect(read == ReadSettings(mode: .only))
        #expect(try folder.read().contains("\"schema_version\": 3"))
    }

    @Test func switchingModesKeepsBothLists() async throws {
        try folder.write(Self.hidingPersonal)
        let model = model()
        #expect(await model.setReadMode(.only, from: .allExcept) == nil)
        #expect(read?.mode == .only)
        #expect(read?.hiddenFolders == ["Folders/Personal"])
        #expect(read?.readableFolders == ["INBOX"])
        #expect(await model.setReadMode(.all, from: .only) == nil)
        #expect(read?.mode == .all)
        #expect(read?.hiddenFolders == ["Folders/Personal"])
    }

    @Test func savingChangesOnlyTheChosenList() async throws {
        try folder.write(Self.hidingPersonal)
        let model = model()
        #expect(
            await model.changeReadFolders(
                adding: [Self.composed, "Folders/Personal"], removing: [], mode: .allExcept)
                == nil)
        #expect(read?.hiddenFolders == ["Folders/Personal", Self.composed])
        #expect(
            await model.changeReadFolders(
                adding: [Self.decomposed], removing: ["Folders/Personal"], mode: .allExcept)
                == nil)
        #expect(read?.hiddenFolders == [Self.composed, Self.decomposed])
        #expect(read?.readableFolders == ["INBOX"])
        #expect(read?.mode == .allExcept)
        #expect(
            await model.changeReadFolders(adding: ["Sent"], removing: ["INBOX"], mode: .only)
                == nil)
        #expect(read?.readableFolders == ["Sent"])
        #expect(read?.mode == .allExcept, "the list changes, not the mode")
    }

    @Test func aListOverTheLimitIsntSaved() async throws {
        try folder.write(Self.hidingPersonal)
        let many = (0..<BlockedFolders.maxCount).map { "Folders/F\($0)" }
        let message = await model().changeReadFolders(adding: many, removing: [], mode: .allExcept)
        #expect(message != nil)
        #expect(read?.hiddenFolders == ["Folders/Personal"])
    }

    @Test func savingNeedsASettingsFile() async {
        #expect(await model().setReadMode(.only, from: .all) != nil)
    }

    // MARK: The folders command

    @Test func foldersAreReadFromTheServer() async throws {
        let server = FakeServer()
        server.answers["folders"] =
            #"{"ok": true, "more": false, "folders": [{"name": "INBOX", "selectable": true, "in_all_except": true, "in_only": true}, {"name": "All Mail", "selectable": true, "in_all_except": false, "in_only": false}]}"#
        let found = try await model(commands: server.commands(folder)).listFolders().get()
        #expect(found.folders.map(\.name) == ["INBOX", "All Mail"])
        #expect(found.folders[1].inAllExcept == false)
        #expect(!found.more)
        #expect(server.actions == ["folders"])
    }

    @Test(arguments: [
        #"{"ok": true, "folders": []}"#,
        #"{"ok": true, "more": false}"#,
        #"{"ok": true, "more": false, "folders": [{"name": "", "selectable": true, "in_all_except": true, "in_only": true}]}"#,
        #"{"ok": true, "more": false, "folders": [{"name": "INBOX", "selectable": true, "in_only": true}]}"#,
        #"{"ok": true, "more": false, "folders": [{"name": 7, "selectable": true, "in_all_except": true, "in_only": true}]}"#,
    ])
    func anAnswerThatIsntAListingIsRefused(_ answer: String) async {
        let server = FakeServer()
        server.answers["folders"] = answer
        let result = await model(commands: server.commands(folder)).listFolders()
        #expect(throws: ServerCommandError.self) { try result.get() }
        if case .failure(let error) = result { #expect(error.code == "unreadable") }
    }

    @Test func aRefusalIsPassedOn() async {
        let server = FakeServer()
        server.answers["folders"] =
            #"{"ok": false, "error": "bridge_unreachable", "message": "Bridge isn't running."}"#
        let result = await model(commands: server.commands(folder)).listFolders()
        if case .failure(let error) = result {
            #expect(error.message == "Bridge isn't running.")
        } else {
            Issue.record("expected a refusal")
        }
    }

    @Test func withoutTheServerThereAreNoFolders() async {
        let result = await model().listFolders()
        if case .failure(let error) = result {
            #expect(error == .notInstalled)
        } else {
            Issue.record("expected notInstalled")
        }
    }
}
