import Darwin
import Foundation
import Testing

@testable import BridgeMailCore

/// A private data folder in the temporary folder, removed afterwards.
final class TempFolder {
    let path: String

    init() throws {
        var template = Array(
            (NSTemporaryDirectory() + "bridge-mail-mcp-test.XXXXXX").utf8CString)
        guard let made = template.withUnsafeMutableBufferPointer({ mkdtemp($0.baseAddress) })
        else { throw CocoaError(.fileWriteUnknown) }
        path = String(cString: made)
        chmod(path, 0o700)
    }

    deinit {
        try? FileManager.default.removeItem(atPath: path)
    }

    var store: SettingsStore { SettingsStore(folder: path) }

    func write(_ text: String, to name: String = "settings.json") throws {
        try Data(text.utf8).write(to: URL(fileURLWithPath: path + "/" + name))
    }

    func read(_ name: String = "settings.json") throws -> String {
        String(
            decoding: try Data(contentsOf: URL(fileURLWithPath: path + "/" + name)), as: UTF8.self)
    }

    func names() throws -> [String] {
        try FileManager.default.contentsOfDirectory(atPath: path).sorted()
    }
}

struct SettingsStoreTests {
    private static let minimal =
        "{\"schema_version\": 1, \"kill_switch\": false, \"profile\": \"read_only\"}"

    private func error(_ body: () throws -> Void) -> SettingsWriteError? {
        do {
            try body()
            return nil
        } catch let error as SettingsWriteError {
            return error
        } catch {
            return nil
        }
    }

    @Test func missingFileOrFolderLoadsAsMissing() throws {
        let temp = try TempFolder()
        #expect(temp.store.load() == .missing)
        #expect(SettingsStore(folder: temp.path + "/nope").load() == .missing)
    }

    @Test func aChangeNeverCreatesTheFile() throws {
        let temp = try TempFolder()
        #expect(error { try temp.store.update { $0.killSwitch = true } } == .notSetUp)
        #expect(try temp.names() == [], "nothing is created, not even the lock file")
        let gone = SettingsStore(folder: temp.path + "/nope")
        #expect(error { try gone.update { $0.killSwitch = true } } == .notSetUp)
    }

    @Test func anInvalidFileIsLeftAlone() throws {
        let temp = try TempFolder()
        let broken = "{\"schema_version\": 1, \"kill_switch\": false}"
        try temp.write(broken)
        guard case .fileHasProblem(let problem) = error({ try temp.store.update { _ in } }) else {
            Issue.record("expected fileHasProblem")
            return
        }
        #expect(problem.message == "missing the required setting 'profile'")
        #expect(try temp.read() == broken)
    }

    @Test func aChangeIsSavedPrivatelyAndAtomically() throws {
        let temp = try TempFolder()
        try temp.write(Self.minimal)
        chmod(temp.path + "/settings.json", 0o644)
        let saved = try temp.store.update {
            $0.profile = .custom
            $0.enabledTools = [.setFlags]
        }
        #expect(saved.profile == .custom)
        #expect(temp.store.load() == .valid(saved))
        #expect(try temp.read() == String(decoding: SettingsFile.encode(saved), as: UTF8.self))
        var info = stat()
        stat(temp.path + "/settings.json", &info)
        #expect(info.st_mode & 0o777 == 0o600)
        #expect(try temp.names() == [".settings.lock", "settings.json"])
    }

    @Test func aChangeKeepsTheRemoteSection() throws {
        let temp = try TempFolder()
        try temp.write(
            """
            {"schema_version": 2, "kill_switch": false, "profile": "read_only",
             "remote": {"enabled": true, "public_url": "https://mail.example.com/mcp",
                        "issuer": "https://idp.example.com/", "allowed_subjects": ["a|1"],
                        "max_profile": "organize", "port": 9000}}
            """)
        let saved = try temp.store.update { $0.profile = .organize }
        let remote = try #require(saved.remote)
        #expect(remote.enabled)
        #expect(remote.publicURL == "https://mail.example.com/mcp")
        #expect(remote.allowedSubjects == ["a|1"])
        #expect(remote.maxProfile == .organize)
        #expect(remote.port == 9000)
        #expect(try temp.read().contains("\"schema_version\": 2"))
    }

    @Test func aRemoteSectionNeedsVersion2() throws {
        let temp = try TempFolder()
        try temp.write(
            "{\"schema_version\": 1, \"kill_switch\": false, \"profile\": \"read_only\", \"remote\": {}}"
        )
        guard case .invalid(let problem) = temp.store.load() else {
            Issue.record("a version 1 file with remote should be invalid")
            return
        }
        #expect(problem.message.contains("should be 2, because the file has a remote section"))
    }

    @Test func remoteMissingForStartNamesEveryGap() {
        var remote = RemoteSettings()
        #expect(
            remote.missingForStart == [
                "remote.public_url", "remote.issuer", "remote.allowed_subjects",
            ])
        remote.publicURL = "https://a.example/mcp"
        remote.issuer = "https://b.example/"
        remote.allowedSubjects = ["x"]
        #expect(remote.missingForStart.isEmpty)
    }

    @Test func savingDropsTheReservedToolAndRewritesTheNote() throws {
        let temp = try TempFolder()
        try temp.write(
            "{\"_about\": \"mine\", \"schema_version\": 1, \"kill_switch\": false, "
                + "\"profile\": \"custom\", \"tools\": {\"download_attachment\": true}}")
        try temp.store.update { _ in }
        let text = try temp.read()
        #expect(!text.contains("download_attachment"))
        #expect(text.contains(Settings.about))
    }

    @Test func aChangeThatBreaksARuleIsNotSaved() throws {
        let temp = try TempFolder()
        try temp.write(Self.minimal)
        let result = error {
            try temp.store.update { $0.blockedFolders = (0...200).map { "Folder \($0)" } }
        }
        guard case .wouldBeInvalid(let problem) = result else {
            Issue.record("expected wouldBeInvalid, got \(String(describing: result))")
            return
        }
        #expect(problem.message == "move.blocked_folders: has more than 200 entries")
        #expect(try temp.read() == Self.minimal)
        #expect(try temp.names() == [".settings.lock", "settings.json"])
    }

    @Test func aChangeThatThrowsSavesNothing() throws {
        struct Stop: Error {}
        let temp = try TempFolder()
        try temp.write(Self.minimal)
        #expect(throws: Stop.self) {
            try temp.store.update {
                $0.killSwitch = true
                throw Stop()
            }
        }
        #expect(try temp.read() == Self.minimal)
    }

    @Test func concurrentFirstSavesAllLand() throws {
        // Before any lock file exists, writers racing to create it all succeed.
        for _ in 0..<5 {
            let folder = try TempFolder()
            try folder.write(Self.minimal)
            let store = folder.store
            let failures = Failures()
            DispatchQueue.concurrentPerform(iterations: 40) { index in
                do {
                    try store.update { $0.blockedFolders.append("f\(index)") }
                } catch {
                    failures.add("\(error)")
                }
            }
            #expect(failures.all.isEmpty)
            guard case .valid(let settings) = store.load() else {
                Issue.record("not valid")
                return
            }
            #expect(settings.blockedFolders.count == 40)
        }
    }

    @Test func anotherWriterHoldingTheLockMakesTheChangeWaitThenGiveUp() throws {
        let temp = try TempFolder()
        try temp.write(Self.minimal)
        let fd = open(temp.path + "/.settings.lock", O_RDWR | O_CREAT, 0o600)
        defer { close(fd) }
        #expect(flock(fd, LOCK_EX) == 0)
        let start = Date()
        #expect(error { try temp.store.update(timeout: 0.3) { $0.killSwitch = true } } == .busy)
        #expect(Date().timeIntervalSince(start) >= 0.3)
        #expect(try temp.read() == Self.minimal)
        flock(fd, LOCK_UN)
        try temp.store.update(timeout: 0.3) { $0.killSwitch = true }
    }

    @Test func aFolderOthersCanChangeIsMadePrivate() throws {
        let temp = try TempFolder()
        try temp.write(Self.minimal)
        chmod(temp.path, 0o777)
        try temp.store.update { $0.killSwitch = true }
        var info = stat()
        stat(temp.path, &info)
        #expect(info.st_mode & 0o777 == 0o700)
    }

    @Test func aHardLinkedLockFileIsRefused() throws {
        let temp = try TempFolder()
        try temp.write(Self.minimal)
        try temp.write("", to: "elsewhere")
        link(temp.path + "/elsewhere", temp.path + "/.settings.lock")
        #expect(
            error { try temp.store.update { _ in } }
                == .unsafeFolder("its lock file isn't a plain file of yours"))
    }

    @Test func aLinkedFolderIsRefused() throws {
        let temp = try TempFolder()
        try FileManager.default.createDirectory(
            atPath: temp.path + "/real", withIntermediateDirectories: false,
            attributes: [.posixPermissions: 0o700])
        try temp.write(Self.minimal, to: "real/settings.json")
        symlink(temp.path + "/real", temp.path + "/link")
        let linked = SettingsStore(folder: temp.path + "/link")
        #expect(
            error { try linked.update { _ in } } == .unsafeFolder("it is a link or not a folder"))
    }

    @Test func aLinkedLockFileIsRefused() throws {
        let temp = try TempFolder()
        try temp.write(Self.minimal)
        try temp.write("", to: "elsewhere")
        symlink(temp.path + "/elsewhere", temp.path + "/.settings.lock")
        #expect(
            error { try temp.store.update { _ in } } == .unsafeFolder("its lock file is a link"))
    }

    @Test func aFolderInPlaceOfTheFileIsUnreadable() throws {
        let temp = try TempFolder()
        try FileManager.default.createDirectory(
            atPath: temp.path + "/settings.json", withIntermediateDirectories: false)
        guard case .invalid(let problem) = temp.store.load() else {
            Issue.record("expected invalid")
            return
        }
        #expect(problem.message == "the settings file can't be read (Is a directory)")
    }

    @Test func onlyTheFirst65537BytesAreRead() throws {
        let temp = try TempFolder()
        try temp.write(String(repeating: " ", count: 1_000_000))
        guard case .invalid(let problem) = temp.store.load() else {
            Issue.record("expected invalid")
            return
        }
        #expect(problem.kind == .tooLarge)
    }
}

/// Errors collected from several threads.
final class Failures: @unchecked Sendable {
    private let lock = NSLock()
    private var items: [String] = []

    func add(_ item: String) {
        lock.lock()
        items.append(item)
        lock.unlock()
    }

    var all: [String] {
        lock.lock()
        defer { lock.unlock() }
        return items
    }
}
