import Darwin
import Foundation
import Testing

@testable import BridgeMailCore

/// The server's `app` commands as far as Setup uses them, recording every
/// call with its standard input and environment.
final class FakeServer: @unchecked Sendable {
    struct Call {
        let program: String
        let arguments: [String]
        let environment: [String: String]
        let input: Data?
    }

    private let lock = NSLock()
    private var _calls: [Call] = []
    /// Answers by action (the argument after `app`), as JSON lines.
    var answers: [String: String] = [:]
    var cannotRun = false

    var calls: [Call] { lock.withLock { _calls } }
    var actions: [String] { calls.map { $0.arguments[5] } }

    static let fingerprint = Array(repeating: "AB", count: 32).joined(separator: ":")
    static let other = Array(repeating: "CD", count: 32).joined(separator: ":")

    init() {
        answers = [
            "check":
                #"{"ok": true, "results": [{"key": "settings", "name": "Settings", "ok": true, "note": null}, {"key": "login", "name": "Bridge accepts the login", "ok": true, "note": null}]}"#,
            "certificate":
                #"{"ok": true, "fingerprint": "\#(Self.fingerprint)", "trusted": false, "pinned_fingerprint": null, "pin_problem": null, "exported": null}"#,
            "trust": #"{"ok": true, "fingerprint": "\#(Self.fingerprint)"}"#,
            "store-password": #"{"ok": true}"#,
        ]
    }

    func run(
        _ program: String, _ arguments: [String], _ environment: [String: String], _ input: Data?,
        _ seconds: TimeInterval
    ) throws -> (status: Int32, output: Data) {
        try lock.withLock {
            _calls.append(
                Call(program: program, arguments: arguments, environment: environment, input: input)
            )
            if cannotRun { throw RemoteServiceError.couldNotRun("it took longer than 9 seconds") }
            var answer = answers[arguments[5]] ?? #"{"ok": false, "error": "x", "message": "?"}"#
            if arguments[5] == "certificate", arguments.contains("--compare") {
                let matches = input.map { String(decoding: $0, as: UTF8.self) } == "good"
                answer = answer.replacingOccurrences(
                    of: #""exported": null"#,
                    with: #""exported": {"fingerprint": "x", "matches": \#(matches)}"#)
            }
            let ok = answer.contains(#""ok": true"#)
            return (ok ? 0 : 1, Data((answer + "\n").utf8))
        }
    }

    func commands(_ folder: TempFolder) -> ServerCommands {
        ServerCommands(python: "/usr/bin/true", dataFolder: folder.path) {
            try self.run($0, $1, $2, $3, $4)
        }
    }
}

struct ServerCommandsTests {
    let folder: TempFolder
    let server = FakeServer()

    init() throws { folder = try TempFolder() }

    @Test func commandsRunTheRuntimeWithFixedArgumentsAndNoInheritedEnvironment() throws {
        let commands = server.commands(folder)
        let report = try commands.check()
        #expect(report.allOK)
        #expect(report.items.map(\.key) == ["settings", "login"])
        let call = try #require(server.calls.first)
        #expect(call.program == "/usr/bin/true")
        #expect(call.arguments == ["-I", "-B", "-m", "bridge_mail_mcp", "app", "check"])
        #expect(
            Set(call.environment.keys) == ["HOME", "BRIDGE_MAIL_MCP_HOME", "PATH", "LANG"])
        #expect(call.environment["BRIDGE_MAIL_MCP_HOME"] == folder.path)
        #expect(call.input == nil)
    }

    @Test func thePasswordGoesOnlyToStandardInput() throws {
        let password = "canary-Pa55word"
        try server.commands(folder).storePassword(password)
        let call = try #require(server.calls.first)
        #expect(call.arguments.last == "store-password")
        #expect(call.input == Data((password + "\n").utf8))
        #expect(!call.arguments.joined().contains(password))
        #expect(!call.environment.values.joined().contains(password))
    }

    @Test func theExportedCertificateIsComparedOnStandardInput() throws {
        let commands = server.commands(folder)
        let plain = try commands.certificate(exported: nil)
        #expect(plain.fingerprint == FakeServer.fingerprint)
        #expect(plain.exportedMatches == nil)
        #expect(server.calls.last?.arguments.last == "certificate")
        let compared = try commands.certificate(exported: Data("good".utf8))
        #expect(compared.exportedMatches == true)
        #expect(server.calls.last?.arguments.suffix(2) == ["certificate", "--compare"])
        #expect(try commands.certificate(exported: Data("bad".utf8)).exportedMatches == false)
    }

    @Test func trustSendsTheFingerprintShown() throws {
        try server.commands(folder).trust(fingerprint: FakeServer.fingerprint)
        #expect(
            server.calls.last?.arguments.suffix(3) == [
                "trust", "--fingerprint", FakeServer.fingerprint,
            ])
        #expect(throws: ServerCommands.unreadable) {
            try server.commands(folder).trust(fingerprint: "--fingerprint")
        }
    }

    @Test func aCheckThatFindsAProblemIsAReport() throws {
        server.answers["check"] =
            #"{"ok": false, "results": [{"key": "login", "name": "Bridge accepts the login", "ok": false, "note": "Bridge rejected the username or password."}]}"#
        let report = try server.commands(folder).check()
        #expect(!report.allOK)
        #expect(report.items.first?.note == "Bridge rejected the username or password.")
        server.answers["check"] = #"{"ok": false, "error": "failed", "message": "It broke."}"#
        #expect(throws: ServerCommandError.refused(code: "failed", message: "It broke.")) {
            try server.commands(folder).check()
        }
    }

    @Test func refusalsCarryTheServersCodeAndMessage() throws {
        server.answers["trust"] =
            #"{"ok": false, "error": "certificate_changed", "message": "Bridge now presents a different certificate."}"#
        #expect(
            throws: ServerCommandError.refused(
                code: "certificate_changed", message: "Bridge now presents a different certificate."
            )
        ) {
            try server.commands(folder).trust(fingerprint: FakeServer.fingerprint)
        }
    }

    @Test func answersThatArentOneJSONObjectAreRefused() throws {
        for garbled in [
            "", "Traceback (most recent call last):", "[1, 2]", #"{"results": []}"#,
            #"{"ok": true, "results": [{"key": 1}]}"#,
            #"{"ok": true, "fingerprint": "nope", "trusted": false}"#,
        ] {
            server.answers["check"] = garbled
            server.answers["certificate"] = garbled
            #expect(throws: ServerCommands.unreadable) { try server.commands(folder).check() }
            #expect(throws: ServerCommands.unreadable) {
                try server.commands(folder).certificate(exported: nil)
            }
        }
    }

    @Test func aMissingRuntimeOrOneThatCantRunSaysSo() throws {
        let server = server
        let missing = ServerCommands(python: folder.path + "/none", dataFolder: folder.path) {
            try server.run($0, $1, $2, $3, $4)
        }
        #expect(!missing.isAvailable)
        #expect(throws: ServerCommandError.notInstalled) { try missing.check() }
        #expect(server.calls.isEmpty)
        server.cannotRun = true
        #expect(throws: ServerCommandError.couldNotRun("it took longer than 9 seconds")) {
            try server.commands(folder).check()
        }
    }

    @Test func fingerprintsMustBeTheServersFormat() {
        #expect(CertificateReport.isFingerprint(FakeServer.fingerprint))
        let lower = Array(repeating: "ab", count: 32).joined(separator: ":")
        for bad in ["", "AB", lower, FakeServer.fingerprint + ":AB", "--compare"] {
            #expect(!CertificateReport.isFingerprint(bad))
        }
    }
}

struct CaptureTests {
    @Test func standardInputIsWrittenThenClosed() throws {
        let captured = try RemoteService.capture(
            "/bin/cat", [], input: Data("hello".utf8), seconds: 5)
        #expect(captured.status == 0)
        #expect(captured.output == Data("hello".utf8))
    }

    @Test func onlyTheGivenEnvironmentReachesTheProgram() throws {
        let captured = try RemoteService.capture(
            "/usr/bin/env", [], environment: ["ONLY": "this"], seconds: 5)
        #expect(String(decoding: captured.output, as: UTF8.self) == "ONLY=this\n")
        let folder = try RemoteService.capture("/bin/pwd", [], seconds: 5)
        #expect(String(decoding: folder.output, as: UTF8.self) == "/\n")
    }

    @Test func aProgramThatIgnoresItsInputStillFinishes() throws {
        let big = Data(repeating: 0x41, count: 1 << 20)
        let captured = try RemoteService.capture("/usr/bin/true", [], input: big, seconds: 5)
        #expect(captured.status == 0)
    }
}

struct SettingsCreationTests {
    @Test func savingTheFirstAccountCreatesAReadOnlyFileInAPrivateFolder() throws {
        let parent = try TempFolder()
        let store = SettingsStore(folder: parent.path + "/BridgeMailMCP")
        let account = Account(
            bridgeUser: "user@example.com", imapHost: "127.0.0.1", imapPort: 1143,
            imapSecurity: .starttls, keychainService: "bridge_mail_mcp")
        try store.update(creating: true) { $0.account = account }
        guard case .valid(let settings) = store.load() else {
            Issue.record("\(store.load())")
            return
        }
        #expect(settings.profile == .readOnly)
        #expect(!settings.killSwitch)
        #expect(settings.account == account)
        var info = stat()
        lstat(store.folder, &info)
        #expect(info.st_mode & 0o777 == 0o700)
        lstat(store.settingsPath, &info)
        #expect(info.st_mode & 0o777 == 0o600)
    }

    @Test func withoutCreatingAMissingFileStillRefuses() throws {
        let folder = try TempFolder()
        #expect(throws: SettingsWriteError.notSetUp) {
            try folder.store.update { $0.includeSubjects = true }
        }
    }

    @Test func creatingKeepsAnExistingFileAndRefusesAnInvalidOne() throws {
        let folder = try TempFolder()
        try folder.write(
            "{\"schema_version\": 1, \"kill_switch\": true, \"profile\": \"organize\"}")
        try folder.store.update(creating: true) { $0.includeSubjects = true }
        let settings = try #require(folder.store.load().validSettings)
        #expect(settings.profile == .organize && settings.killSwitch)
        try folder.write("{")
        #expect(throws: SettingsWriteError.self) {
            try folder.store.update(creating: true) { $0.includeSubjects = true }
        }
        #expect(try folder.read() == "{")
    }
}

@MainActor
struct SetupModelTests {
    let folder: TempFolder
    let server = FakeServer()
    let app: AppModel
    let setup: SetupModel

    init() throws {
        folder = try TempFolder()
        app = AppModel(
            reader: ActivityReader(path: folder.path + "/activity.db"), store: folder.store,
            clock: { StatusModelTests.now })
        setup = SetupModel(app: app, commands: server.commands(folder))
    }

    @Test func aNewAccountNeedsItsPassword() async {
        setup.user = "user@example.com"
        await setup.saveAccount()
        #expect(setup.accountMessage?.isProblem == true)
        #expect(app.settings == .missing)
        #expect(server.calls.isEmpty)
    }

    @Test func savingCreatesTheSettingsThenStoresThePasswordThenChecks() async {
        setup.user = " user@example.com "
        setup.password = "bridge-password"
        await setup.saveAccount()
        #expect(setup.accountMessage?.isProblem == false)
        #expect(app.settings.validSettings?.account?.bridgeUser == "user@example.com")
        #expect(app.settings.validSettings?.profile == .readOnly)
        #expect(server.actions == ["store-password", "check"])
        #expect(setup.password.isEmpty)
        #expect(setup.report?.allOK == true)
    }

    @Test func aRefusedPasswordIsReportedAndTheAccountKept() async {
        server.answers["store-password"] =
            #"{"ok": false, "error": "keychain", "message": "The Keychain couldn't save the password."}"#
        setup.user = "user@example.com"
        setup.password = "bridge-password"
        await setup.saveAccount()
        #expect(setup.accountMessage?.isProblem == true)
        #expect(setup.accountMessage?.text.contains("The Keychain couldn't save") == true)
        #expect(app.settings.validSettings?.account != nil)
        #expect(server.actions == ["store-password"])
    }

    @Test func changingTheUsernameNeedsThePasswordButOtherFieldsDont() async throws {
        try folder.write(
            #"{"schema_version": 1, "kill_switch": false, "profile": "read_only", "account": {"bridge_user": "old@example.com", "imap_host": "127.0.0.1", "imap_port": 1143, "imap_security": "starttls", "keychain_service": "custom_service"}}"#
        )
        await app.refresh()
        setup.fill()
        #expect(setup.user == "old@example.com")
        setup.port = "1144"
        await setup.saveAccount()
        #expect(app.settings.validSettings?.account?.imapPort == 1144)
        #expect(app.settings.validSettings?.account?.keychainService == "custom_service")
        #expect(server.actions == ["check"])
        setup.user = "new@example.com"
        await setup.saveAccount()
        #expect(setup.accountMessage?.isProblem == true)
        #expect(app.settings.validSettings?.account?.bridgeUser == "old@example.com")
    }

    @Test func onlyANewFileIsCalledReadOnly() async throws {
        try folder.write(#"{"schema_version": 1, "kill_switch": false, "profile": "organize"}"#)
        await app.refresh()
        setup.user = "user@example.com"
        setup.password = "bridge-password"
        await setup.saveAccount()
        #expect(setup.accountMessage == SetupModel.Message(isProblem: false, text: "Saved."))
        #expect(app.settings.validSettings?.profile == .organize)
    }

    @Test func aBadPortIsRefusedBeforeSaving() async {
        setup.user = "user@example.com"
        setup.password = "p"
        for bad in ["abc", "0", "70000"] {
            setup.port = bad
            await setup.saveAccount()
            #expect(setup.accountMessage?.isProblem == true)
        }
        #expect(app.settings == .missing)
        #expect(server.calls.isEmpty)
    }

    @Test func matchingCertificatesCanBeTrustedAndTrustSendsWhatWasShown() async throws {
        let file = folder.path + "/cert.pem"
        try Data("good".utf8).write(to: URL(fileURLWithPath: file))
        await setup.compare(exportedFile: URL(fileURLWithPath: file))
        #expect(setup.certificate?.exportedMatches == true)
        #expect(setup.canTrust && !setup.trustSkipsComparison)
        await setup.trust()
        #expect(
            server.calls.first { $0.arguments[5] == "trust" }?.arguments.last
                == FakeServer.fingerprint)
        #expect(setup.certificate?.trusted == true)
        #expect(server.actions == ["certificate", "trust", "check"])
    }

    @Test func certificatesThatDontMatchCantBeTrusted() async throws {
        let file = folder.path + "/cert.pem"
        try Data("bad".utf8).write(to: URL(fileURLWithPath: file))
        await setup.compare(exportedFile: URL(fileURLWithPath: file))
        #expect(setup.certificate?.exportedMatches == false)
        #expect(setup.certificateMessage?.isProblem == true)
        #expect(!setup.canTrust)
        await setup.trust()
        #expect(!server.actions.contains("trust"))
    }

    @Test func aMismatchIsRememberedWhenReadAgainWithoutTheFile() async throws {
        let file = folder.path + "/cert.pem"
        try Data("bad".utf8).write(to: URL(fileURLWithPath: file))
        await setup.compare(exportedFile: URL(fileURLWithPath: file))
        await setup.readCertificate()
        #expect(setup.certificate?.exportedMatches == nil)
        #expect(!setup.canTrust)
    }

    @Test func aPrivateKeyIsNeverSent() async throws {
        let file = folder.path + "/key.pem"
        try Data("-----BEGIN PRIVATE KEY-----\nAAAA\n".utf8).write(to: URL(fileURLWithPath: file))
        await setup.compare(exportedFile: URL(fileURLWithPath: file))
        #expect(server.calls.isEmpty)
        #expect(setup.certificateMessage?.text.contains("private key") == true)
    }

    @Test func replacingATrustedCertificateNeedsConfirming() async {
        server.answers["certificate"] =
            #"{"ok": true, "fingerprint": "\#(FakeServer.fingerprint)", "trusted": false, "pinned_fingerprint": "\#(FakeServer.other)", "pin_problem": null, "exported": null}"#
        await setup.readCertificate()
        #expect(setup.canTrust && setup.trustReplacesPin)
        setup.password = "typed"
        setup.forgetPassword()
        #expect(setup.password.isEmpty)
    }

    @Test func onlyTheStartOfABigFileIsSent() async throws {
        let file = folder.path + "/big.pem"
        try Data(repeating: 0x41, count: 1 << 20).write(to: URL(fileURLWithPath: file))
        await setup.compare(exportedFile: URL(fileURLWithPath: file))
        #expect(server.calls.last?.input?.count == ServerCommands.maxExportedBytes + 1)
    }

    @Test func withoutTheFileTrustIsAWarnedChoice() async {
        await setup.readCertificate()
        #expect(setup.canTrust && setup.trustSkipsComparison)
    }

    @Test func aChangedCertificateSaysSoAndATrustedOneOffersNothing() async {
        server.answers["certificate"] =
            #"{"ok": true, "fingerprint": "\#(FakeServer.fingerprint)", "trusted": false, "pinned_fingerprint": "\#(FakeServer.other)", "pin_problem": null, "exported": null}"#
        await setup.readCertificate()
        #expect(setup.certificateMessage?.isProblem == true)
        server.answers["certificate"] =
            #"{"ok": true, "fingerprint": "\#(FakeServer.fingerprint)", "trusted": true, "pinned_fingerprint": "\#(FakeServer.fingerprint)", "pin_problem": null, "exported": null}"#
        await setup.readCertificate()
        #expect(!setup.canTrust)
    }

    @Test func withoutAServerOnlySavingWithoutAPasswordWorks() async throws {
        let bare = SetupModel(app: app, commands: nil)
        #expect(!bare.canRunCommands)
        bare.user = "user@example.com"
        bare.password = "p"
        await bare.saveAccount()
        #expect(bare.accountMessage?.text == ServerCommandError.notInstalled.message)
        await bare.check()
        #expect(bare.checkMessage?.text == ServerCommandError.notInstalled.message)
    }
}
