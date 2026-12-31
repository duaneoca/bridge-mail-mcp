import Foundation
import Testing

@testable import BridgeMailCore

/// The shared settings vectors: Swift must reach every verdict in expected.json,
/// as the server's Python tests do (decision 0012).
enum Vectors {
    static let repoRoot = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()
    static let folder = repoRoot.appendingPathComponent("shared/settings-vectors")

    struct Valid: Decodable, Sendable {
        var profile: String
        var kill_switch: Bool
        var enabled_tools: [String]
        var blocked_folders: [String]
        var include_subjects: Bool
        var has_account: Bool
        var remote: Remote?
        var read: Read?
    }

    struct Read: Decodable, Sendable, Equatable {
        var mode: String
        var hidden_folders: [String]
        var readable_folders: [String]
    }

    struct Remote: Decodable, Sendable, Equatable {
        var enabled: Bool
        var public_url: String?
        var issuer: String?
        var allowed_subjects: [String]
        var max_profile: String
        var port: Int
    }

    struct Invalid: Decodable, Sendable {
        struct Problem: Decodable, Sendable {
            var path: String
            var rule: String
        }
        var kind: String
        var line: Int?
        var column: Int?
        var key: String?
        var lines: [Int]?
        var problems: [Problem]?
    }

    struct Expected: Decodable, Sendable {
        var valid: [String: Valid]
        var invalid: [String: Invalid]
    }

    static let expected: Expected = {
        let empty = Expected(valid: [:], invalid: [:])
        guard let data = try? Data(contentsOf: folder.appendingPathComponent("expected.json"))
        else { return empty }
        return (try? JSONDecoder().decode(Expected.self, from: data)) ?? empty
    }()

    static func names(_ group: String) -> [String] {
        (group == "valid" ? Array(expected.valid.keys) : Array(expected.invalid.keys)).sorted()
    }

    static func bytes(_ group: String, _ name: String) throws -> [UInt8] {
        [UInt8](
            try Data(contentsOf: folder.appendingPathComponent(group).appendingPathComponent(name)))
    }

    static func decode(_ group: String, _ name: String) throws -> LoadedSettings {
        SettingsFile.decode(try bytes(group, name))
    }
}

struct SettingsVectorTests {
    @Test func everyVectorHasAnExpectation() throws {
        for group in ["valid", "invalid"] {
            let onDisk = try FileManager.default.contentsOfDirectory(
                atPath: Vectors.folder.appendingPathComponent(group).path
            ).filter { !$0.hasPrefix(".") }
            #expect(Set(onDisk) == Set(Vectors.names(group)), "\(group)/ and expected.json differ")
            #expect(!onDisk.isEmpty)
        }
    }

    @Test(arguments: Vectors.names("valid"))
    func validVector(name: String) throws {
        let want = try #require(Vectors.expected.valid[name])
        let loaded = try Vectors.decode("valid", name)
        guard case .valid(let settings) = loaded else {
            Issue.record("\(name) should be valid: \(loaded)")
            return
        }
        #expect(settings.profile.rawValue == want.profile)
        #expect(settings.killSwitch == want.kill_switch)
        #expect(settings.enabledTools.map(\.rawValue).sorted() == want.enabled_tools)
        // Compared as code points: Swift's == would let a differently written folder pass.
        #expect(
            settings.blockedFolders.map(JSONText.init) == want.blocked_folders.map(JSONText.init))
        #expect(settings.includeSubjects == want.include_subjects)
        #expect((settings.account != nil) == want.has_account)
        #expect((settings.remote == nil) == (want.remote == nil))
        if let remote = settings.remote, let wanted = want.remote {
            #expect(remote.enabled == wanted.enabled)
            // Compared as code points, as above.
            #expect(remote.publicURL.map(JSONText.init) == wanted.public_url.map(JSONText.init))
            #expect(remote.issuer.map(JSONText.init) == wanted.issuer.map(JSONText.init))
            #expect(
                remote.allowedSubjects.map(JSONText.init)
                    == wanted.allowed_subjects.map(JSONText.init))
            #expect(remote.maxProfile.rawValue == wanted.max_profile)
            #expect(remote.port == wanted.port)
        }
        #expect((settings.read == nil) == (want.read == nil))
        if let read = settings.read, let wanted = want.read {
            #expect(read.mode.rawValue == wanted.mode)
            // Compared as code points, as above.
            #expect(
                read.hiddenFolders.map(JSONText.init) == wanted.hidden_folders.map(JSONText.init))
            #expect(
                read.readableFolders.map(JSONText.init)
                    == wanted.readable_folders.map(JSONText.init))
        }
    }

    @Test(arguments: Vectors.names("invalid"))
    func invalidVector(name: String) throws {
        let want = try #require(Vectors.expected.invalid[name])
        let loaded = try Vectors.decode("invalid", name)
        guard case .invalid(let problem) = loaded else {
            Issue.record("\(name) should be invalid")
            return
        }
        let kind = want.kind
        switch problem.kind {
        case .tooLarge: #expect(kind == "too_large")
        case .notUTF8: #expect(kind == "not_utf8")
        case .constant: #expect(kind == "constant")
        case .numberTooLong: #expect(kind == "number_too_long")
        case .tooDeep: #expect(kind == "too_deep")
        case .loneSurrogate: #expect(kind == "lone_surrogate")
        case .unreadable: Issue.record("a vector can't be unreadable")
        case .syntax(let line, let column):
            #expect(kind == "syntax")
            #expect(line == want.line)
            #expect(column == want.column)
        case .duplicateKey(let key, let lines):
            #expect(kind == "duplicate_key")
            #expect(key == JSONText(try #require(want.key)))
            #expect(lines == want.lines)
        case .schema(let problems):
            #expect(kind == "schema")
            let wanted = (want.problems ?? []).map { "\($0.path) \($0.rule)" }
            let found = problems.map { "\($0.dottedPath) \($0.rule.rawValue)" }
            #expect(found.sorted() == wanted.sorted())
        }
        #expect(!problem.message.isEmpty)
    }
}

/// Files for the server to check, written when CI sets BRIDGE_MAIL_MCP_SWIFT_OUTPUT:
/// settings the app saved, and the app's message for every invalid vector. The
/// Python test test_swift_written_settings.py reads them.
struct CrossCheckOutput {
    static var samples: [(String, Settings)] {
        var paused = Settings()
        paused.killSwitch = true
        paused.profile = .organize

        var custom = Settings()
        custom.profile = .custom
        custom.enabledTools = Set(MailTool.allCases)
        custom.includeSubjects = true

        var account = Settings()
        account.account = Account(
            bridgeUser: "someone@example.com", imapHost: "127.0.0.1", imapPort: 1143,
            imapSecurity: .starttls, keychainService: "bridge_mail_mcp")

        var unusual = Settings()
        unusual.account = Account(
            bridgeUser: "R\u{E9}my \u{1F600} \"q\" \\ e\u{301} \u{202E}x", imapHost: "::1",
            imapPort: 65535, imapSecurity: .ssl, keychainService: "a.b-c_D9")
        unusual.blockedFolders = [
            "Folders/Re\u{E7}us", "Folders/Rec\u{327}us", "Labels/\u{1F4E6}", "tab\there",
            "del\u{7F}", "line\u{2028}sep", "</script>", String(repeating: "x", count: 512),
        ]
        unusual.downloadDir = "~/T\u{E9}l\u{E9}chargements"

        var emptyRemote = Settings()
        emptyRemote.remote = RemoteSettings()

        var remote = Settings()
        var section = RemoteSettings()
        section.enabled = true
        section.publicURL = "https://mail.example.com:8443/mcp/a~b"
        section.issuer = "https://example.us.auth0.com/"
        section.allowedSubjects = ["auth0|0001", "R\u{E9}my \u{202E}x", "\"q\" \\"]
        section.maxProfile = .organize
        section.port = 65535
        remote.remote = section

        var nothingReadable = Settings()
        nothingReadable.read = ReadSettings(mode: .only)

        var allExcept = remote
        var section3 = ReadSettings(mode: .allExcept)
        section3.hiddenFolders = ["Folders/Personal", "Folders/Re\u{E7}us", "</script>"]
        section3.readableFolders = ["INBOX", "Labels/\u{1F4E6}"]
        allExcept.read = section3

        return [
            ("default", Settings()), ("paused-organize", paused), ("custom-all", custom),
            ("account", account), ("unusual-text", unusual), ("remote-empty", emptyRemote),
            ("remote-full", remote), ("read-nothing", nothingReadable),
            ("read-and-remote", allExcept),
        ]
    }

    /// The settings as plain values, compared field by field in Python.
    static func intent(_ settings: Settings) -> [String: Any] {
        var account: Any = NSNull()
        if let value = settings.account {
            account = [
                "bridge_user": value.bridgeUser, "imap_host": value.imapHost,
                "imap_port": value.imapPort, "imap_security": value.imapSecurity.rawValue,
                "keychain_service": value.keychainService,
            ]
        }
        var remote: Any = NSNull()
        if let value = settings.remote {
            remote = [
                "enabled": value.enabled,
                "public_url": value.publicURL.map { $0 as Any } ?? NSNull(),
                "issuer": value.issuer.map { $0 as Any } ?? NSNull(),
                "allowed_subjects": value.allowedSubjects,
                "max_profile": value.maxProfile.rawValue, "port": value.port,
            ]
        }
        var read: Any = NSNull()
        if let value = settings.read {
            read = [
                "mode": value.mode.rawValue, "hidden_folders": value.hiddenFolders,
                "readable_folders": value.readableFolders,
            ]
        }
        return [
            "remote": remote, "read": read,
            "kill_switch": settings.killSwitch, "profile": settings.profile.rawValue,
            "enabled_tools": settings.enabledTools.map(\.rawValue).sorted(),
            "account": account, "blocked_folders": settings.blockedFolders,
            "include_subjects": settings.includeSubjects, "download_dir": settings.downloadDir,
        ]
    }

    @Test func writeFilesForTheServerToCheck() throws {
        guard let output = ProcessInfo.processInfo.environment["BRIDGE_MAIL_MCP_SWIFT_OUTPUT"],
            !output.isEmpty
        else { return }
        let folder = URL(fileURLWithPath: output)
        let written = folder.appendingPathComponent("written")
        try FileManager.default.createDirectory(at: written, withIntermediateDirectories: true)
        for (name, settings) in Self.samples {
            let bytes = SettingsFile.encode(settings)
            try Data(bytes).write(to: written.appendingPathComponent(name + ".json"))
            // What the app meant, so the server can check it read the same thing.
            let intent = try JSONSerialization.data(
                withJSONObject: Self.intent(settings), options: [.sortedKeys])
            try intent.write(to: written.appendingPathComponent(name + ".intent"))
        }
        var messages: [String: String] = [:]
        for name in Vectors.names("invalid") {
            if case .invalid(let problem) = try Vectors.decode("invalid", name) {
                messages[name] = problem.message
            }
        }
        let data = try JSONSerialization.data(withJSONObject: messages, options: [.sortedKeys])
        try data.write(to: folder.appendingPathComponent("messages.json"))
    }

    @Test(arguments: samples.map(\.0))
    func samplesRoundTrip(name: String) throws {
        let settings = try #require(Self.samples.first { $0.0 == name }?.1)
        // Compared as bytes: Swift's == on text would hide a change in how it's written.
        let bytes = SettingsFile.encode(settings)
        guard case .valid(let back) = SettingsFile.decode(bytes) else {
            Issue.record("\(name) didn't read back as valid")
            return
        }
        #expect(SettingsFile.encode(back) == bytes)
    }
}
