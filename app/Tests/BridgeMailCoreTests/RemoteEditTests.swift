import Darwin
import Foundation
import Testing

@testable import BridgeMailCore

/// The Remote tab's setup fields, Register, and Repair.
@MainActor
struct RemoteEditTests {
    static let remoteOn = """
        {"schema_version": 2, "kill_switch": false, "profile": "read_only", "remote": {\
        "enabled": true, "public_url": "https://mail.example.test/mcp", \
        "issuer": "https://id.example.test/", "allowed_subjects": ["auth0|1"], \
        "max_profile": "read_only", "port": 8765}}
        """

    let folder: TempFolder
    init() throws { folder = try TempFolder() }

    func model(commands: ServerCommands? = nil) -> AppModel {
        AppModel(
            reader: ActivityReader(path: folder.path + "/activity.db"), store: folder.store,
            commands: commands, clock: { StatusModelTests.now })
    }

    var remote: RemoteSettings? {
        guard case .valid(let settings) = folder.store.load() else { return nil }
        return settings.remote
    }

    @Test func theFirstValueMakesTheRemoteSection() async throws {
        try folder.write(AppModelTests.readOnly)
        let model = model()
        #expect(await model.setRemoteAddress(.issuer, to: " https://id.example.test/\n") == nil)
        let remote = try #require(remote)
        #expect(remote.issuer == "https://id.example.test/")
        #expect(!remote.enabled)
        #expect(remote.maxProfile == .readOnly)
        #expect(try folder.read().contains("\"schema_version\": 2"))
    }

    @Test(arguments: [
        "http://mail.example.test", "https://Mail.example.test", "https://user@mail.example.test",
        "https://mail.example.test/?x", "https://192.168.1.2", "mail.example.test", "",
    ])
    func anAddressTheServerWouldRefuseIsntSaved(_ text: String) async throws {
        try folder.write(Self.remoteOn)
        let model = model()
        let message = try #require(await model.setRemoteAddress(.publicURL, to: text))
        #expect(message.hasPrefix("That isn't a usable address"))
        #expect(message.contains("public address"))
        #expect(remote?.publicURL == "https://mail.example.test/mcp")
    }

    @Test func addressesAreSaved() async throws {
        try folder.write(Self.remoteOn)
        let model = model()
        #expect(await model.setRemoteAddress(.publicURL, to: "https://new.example.test/mcp") == nil)
        #expect(remote?.publicURL == "https://new.example.test/mcp")
        #expect(remote?.enabled == true)
    }

    @Test(arguments: ["80", "65536", "8765x", " ", "-8000", "0008765", "١٢٣٤"])
    func aPortOutOfRangeIsntSaved(_ text: String) async throws {
        try folder.write(Self.remoteOn)
        let model = model()
        #expect(await model.setRemotePort(text) == RemoteEditError.badPort.message)
        #expect(remote?.port == 8765)
    }

    @Test func aPortIsSaved() async throws {
        try folder.write(Self.remoteOn)
        let model = model()
        #expect(await model.setRemotePort(" 9000 ") == nil)
        #expect(remote?.port == 9000)
    }

    @Test func subjectsAreAddedOnceWithoutSpaces() async throws {
        try folder.write(Self.remoteOn)
        let model = model()
        #expect(await model.allowSubject("  auth0|2\n") == nil)
        #expect(await model.allowSubject("auth0|2") == nil)
        #expect(remote?.allowedSubjects == ["auth0|1", "auth0|2"])
        #expect(await model.allowSubject("   ") == RemoteEditError.emptySubject.message)
    }

    @Test func aSubjectWithALineBreakInsideIsRefusedByTheRules() async throws {
        try folder.write(Self.remoteOn)
        let model = model()
        #expect(await model.allowSubject("auth0|2\nauth0|3") != nil)
        #expect(remote?.allowedSubjects == ["auth0|1"])
    }

    @Test func theLastSubjectStaysWhileRemoteAccessIsOn() async throws {
        try folder.write(Self.remoteOn)
        let model = model()
        #expect(await model.disallowSubject("auth0|1") == RemoteEditError.lastSubject.message)
        #expect(remote?.allowedSubjects == ["auth0|1"])
        #expect(await model.change { $0.remote?.enabled = false } == nil)
        #expect(await model.disallowSubject("auth0|1") == nil)
        #expect(remote?.allowedSubjects == [])
    }

    @Test func withoutTheServerTheAppCantRegisterOrRepair() async throws {
        let model = model()
        #expect(!model.canRegisterRemote)
        #expect(!model.canRepair)
        #expect(
            await model.registerRemote(fresh: false) == RuntimeInstallError.notInstalled.message)
        #expect(await model.repair() == ServerCommandError.notInstalled.message)
    }

    @Test func repairSaysWhatChanged() async throws {
        let server = FakeServer()
        server.answers["repair"] =
            #"{"ok": true, "backup": "settings.json.invalid-20261229T120000000000Z", "kept_account": true, "nothing_readable": false}"#
        let model = model(commands: server.commands(folder))
        #expect(model.canRepair)
        let message = await model.repair()
        #expect(message.hasPrefix("The settings file was replaced"))
        #expect(message.contains("settings.json.invalid-20261229T120000000000Z"))
        #expect(message.contains("Your Bridge account was kept"))
        #expect(!message.contains("no folder is readable"))
        #expect(server.actions == ["repair"])
    }

    @Test func repairSaysWhenNoFolderIsReadable() async throws {
        let server = FakeServer()
        server.answers["repair"] =
            #"{"ok": true, "backup": "settings.json.invalid-20261229T120000000000Z", "kept_account": false, "nothing_readable": true}"#
        let message = await model(commands: server.commands(folder)).repair()
        #expect(message.contains("no folder is readable until you choose them"))
    }

    @Test func aRepairAnswerWithoutTheReadableFlagIsUnreadable() async throws {
        let server = FakeServer()
        server.answers["repair"] =
            #"{"ok": true, "backup": "settings.json.invalid-20261229T120000000000Z", "kept_account": true}"#
        let message = await model(commands: server.commands(folder)).repair()
        #expect(message.hasPrefix("The settings file wasn't repaired."))
    }

    @Test func repairOfAFileWithoutProblemsOnlyPauses() async throws {
        let server = FakeServer()
        server.answers["repair"] =
            #"{"ok": true, "backup": null, "kept_account": false, "nothing_readable": false}"#
        let message = await model(commands: server.commands(folder)).repair()
        #expect(message.hasPrefix("bridge-mail-mcp is paused."))
    }

    @Test func aRepairThatFailedSaysWhy() async throws {
        let server = FakeServer()
        server.answers["repair"] =
            #"{"ok": false, "error": "backup_failed", "message": "The settings file couldn't be backed up (No space left on device), so it wasn't changed."}"#
        let message = await model(commands: server.commands(folder)).repair()
        #expect(message.hasPrefix("The settings file wasn't repaired."))
        #expect(message.contains("No space left on device"))
    }

    @Test(arguments: [
        ("settings.json.invalid-20261229T120000000000Z", true),
        ("settings.json.invalid-20261229T120000000000Z-3", true),
        ("../settings.json.invalid-1", false),
        ("settings.json.invalid-1/x", false),
        ("settings.json", false),
        ("settings.json.invalid-\u{202E}1", false),
    ])
    func onlyABackupNameTheServerMakesIsShown(_ name: String, _ shown: Bool) {
        #expect(RepairReport.isBackupName(name) == shown)
    }

    @Test func aPauseTheAppCantSaveIsTriedAgainThroughTheServer() async throws {
        try folder.write(AppModelTests.readOnly)
        let server = FakeServer()
        server.answers["repair"] =
            #"{"ok": true, "backup": null, "kept_account": false, "nothing_readable": false}"#
        let model = model(commands: server.commands(folder))
        await model.refresh()
        // Another writer holds the lock, so the app's own save gives up.
        let fd = open(folder.path + "/.settings.lock", O_RDWR | O_CREAT, 0o600)
        #expect(flock(fd, LOCK_EX) == 0)
        defer { close(fd) }
        #expect(await model.setPaused(true) == nil)
        #expect(server.actions == ["repair"])
    }

    @Test func aBackupNameTheAppWouldntMakeIsAnUnreadableAnswer() async throws {
        let server = FakeServer()
        server.answers["repair"] =
            #"{"ok": true, "backup": "../elsewhere", "kept_account": true, "nothing_readable": false}"#
        let message = await model(commands: server.commands(folder)).repair()
        #expect(message.hasPrefix("The settings file wasn't repaired."))
        #expect(message.contains("couldn't be read"))
    }

    @Test func subjectsCompareByCodePointAsTheServerDoes() async throws {
        try folder.write(Self.remoteOn)
        let model = model()
        // "é" written as one code point, then as e and a combining accent.
        #expect(await model.allowSubject("caf\u{E9}") == nil)
        #expect(await model.allowSubject("cafe\u{301}") == nil)
        #expect(remote?.allowedSubjects.count == 3)
        #expect(await model.disallowSubject("cafe\u{301}") == nil)
        #expect(
            remote?.allowedSubjects.map { Array($0.unicodeScalars) }
                == [Array("auth0|1".unicodeScalars), Array("caf\u{E9}".unicodeScalars)])
    }

    @Test func pauseThatCantSavePointsAtRepair() async throws {
        try folder.write("{broken")
        let server = FakeServer()
        let model = model(commands: server.commands(folder))
        let message = try #require(await model.setPaused(true))
        #expect(message.hasSuffix("use Repair on the Permissions tab in Settings."))
        #expect(!message.contains("Terminal"))
    }
}

/// A running remote server is restarted for a new port only while remote access is on.
@MainActor
struct RemoteRestartTests {
    func running(settings: String) async throws -> (AppModel, Registration, TestLog) {
        let log = try TestLog()
        try log.exec(
            "INSERT INTO heartbeat VALUES (42, '2026-12-07T14:00:00.000Z', '2026-12-07T14:03:22.125Z', "
                + "'0.4.0', 'http', 'ok', 'read_only', 1, '2026-12-07T14:03:20.000Z', 0, "
                + "'2026-12-07T14:03:21.000Z', NULL, NULL)")
        try log.folder.write(settings)
        let registration = try Registration(fake: FakeLaunchctl(loaded: true, running: true))
        let model = AppModel(
            reader: log.reader, store: log.folder.store, service: registration.service,
            clock: { StatusModelTests.now })
        await model.refresh()
        #expect(model.remoteServerRunning)
        return (model, registration, log)
    }

    func restarts(_ registration: Registration) -> Bool {
        registration.fake.calls.contains { $0.first == "bootout" }
            && registration.fake.calls.contains { $0.first == "bootstrap" }
    }

    @Test func aNewPortRestartsTheServerWhileRemoteAccessIsOn() async throws {
        let (model, registration, log) = try await running(settings: RemoteEditTests.remoteOn)
        #expect(await model.setRemotePort("9000") == nil)
        #expect(restarts(registration))
        withExtendedLifetime(log) {}
    }

    @Test func aNewPortLeavesAServerAloneWhileRemoteAccessIsOff() async throws {
        let off = RemoteEditTests.remoteOn.replacingOccurrences(
            of: "\"enabled\": true", with: "\"enabled\": false")
        let (model, registration, log) = try await running(settings: off)
        #expect(await model.setRemotePort("9000") == nil)
        #expect(!registration.fake.calls.contains { $0.first == "bootstrap" })
        withExtendedLifetime(log) {}
    }
}
