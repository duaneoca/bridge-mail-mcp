import Darwin
import Foundation
import SQLite3
import Testing

@testable import BridgeMailCore

/// A database made the way the server makes it, in either format.
final class TestLog {
    static let repoRoot = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent()
    static let current = try! String(
        contentsOf: repoRoot.appendingPathComponent("shared/activity.sql"), encoding: .utf8)
    static let format2 = try! String(
        contentsOf: repoRoot.appendingPathComponent("server/tests/unit/data/activity-format-2.sql"),
        encoding: .utf8)
    static let format1 = try! String(
        contentsOf: repoRoot.appendingPathComponent("server/tests/unit/data/activity-format-1.sql"),
        encoding: .utf8)

    let folder: TempFolder
    let path: String
    /// Open while "a server is running", so -wal and -shm exist.
    private(set) var writer: OpaquePointer?

    init(schema: String = TestLog.current) throws {
        folder = try TempFolder()
        path = folder.path + "/activity.db"
        var db: OpaquePointer?
        sqlite3_open(path, &db)
        writer = db
        try exec("PRAGMA journal_mode = WAL")
        try exec(schema)
        chmod(path, 0o600)
    }

    deinit { sqlite3_close(writer) }

    func exec(_ sql: String) throws {
        var error: UnsafeMutablePointer<CChar>?
        if sqlite3_exec(writer, sql, nil, nil, &error) != SQLITE_OK {
            let message = error.map { String(cString: $0) } ?? "?"
            sqlite3_free(error)
            throw CocoaError(.fileWriteUnknown, userInfo: [NSDebugDescriptionErrorKey: message])
        }
    }

    /// Stop the "server": the last connection closing removes -wal and -shm.
    func stopServer() {
        // Apple's SQLite keeps -wal and -shm by default; the server's doesn't.
        var keep: Int32 = 0
        sqlite3_file_control(writer, "main", SQLITE_FCNTL_PERSIST_WAL, &keep)
        sqlite3_close(writer)
        writer = nil
    }

    func call(
        _ id: Int, tool: String = "search", outcome: String? = "'ok'", reason: String = "NULL",
        startedAt: String = "2026-12-07T14:03:22.125Z", extra: String = ""
    ) throws {
        try exec(
            "INSERT INTO calls (id, started_at, transport, caller, tool, allowed, reason, is_write, "
                + "outcome\(extra.isEmpty ? "" : ", subject")) VALUES (\(id), '\(startedAt)', 'stdio', "
                + "'local', '\(tool)', \(reason == "NULL" ? 1 : 0), \(reason), 0, \(outcome ?? "NULL")"
                + "\(extra.isEmpty ? "" : ", " + extra))")
    }

    var reader: ActivityReader { ActivityReader(path: path) }

    func read(afterID: Int64? = nil, refresh: [Int64] = [], since: Date = .distantPast)
        -> ActivityRead
    {
        reader.read(
            ActivityReader.Request(afterID: afterID, refresh: refresh, refusalsSince: since))
    }

    func snapshot(afterID: Int64? = nil, refresh: [Int64] = []) throws -> ActivitySnapshot {
        guard case .snapshot(let snapshot) = read(afterID: afterID, refresh: refresh) else {
            Issue.record("expected a snapshot, got \(read())")
            throw CocoaError(.fileReadUnknown)
        }
        return snapshot
    }
}

func problemKind(_ read: ActivityRead) -> ActivityProblem.Kind? {
    if case .problem(let problem) = read { return problem.kind }
    return nil
}

struct ActivityReaderTests {
    @Test func noFileMeansNoLog() throws {
        let folder = try TempFolder()
        let read = ActivityReader(path: folder.path + "/activity.db").read(
            .init(afterID: nil, refresh: [], refusalsSince: .now))
        #expect(read == .noLog)
    }

    @Test func readsCallsAndHeartbeatsWhileAServerRuns() throws {
        let log = try TestLog()
        try log.call(1)
        try log.call(2, tool: "move_message", outcome: "'refused'", reason: "'trash_or_spam'")
        try log.exec(
            "INSERT INTO heartbeat VALUES (42, '2026-12-07T14:00:00.000Z', '2026-12-07T14:03:22.125Z', "
                + "'0.2.0', 'stdio', 'ok', 'organize', 1, '2026-12-07T14:03:20.000Z', 0, "
                + "'2026-12-07T14:03:21.000Z', NULL, NULL)")
        #expect(FileManager.default.fileExists(atPath: log.path + "-shm"))
        let snapshot = try log.snapshot()
        #expect(snapshot.format == 3)
        #expect(snapshot.newCalls.map(\.id) == [2, 1])
        #expect(snapshot.newCalls[0].reasonText == "Moving to Trash or Spam is disabled")
        #expect(snapshot.newCalls[1].reasonText == nil)
        #expect(snapshot.refusedRecently)
        let beat = try #require(snapshot.heartbeats.first)
        #expect(beat.pid == 42 && beat.profile == "organize" && beat.settingsState == .ok)
        #expect(beat.bridgeReachable == true && beat.pinOK == false)
        #expect(beat.lastSeen == DisplayText.date("2026-12-07T14:03:22.125Z"))
    }

    @Test func readsAfterTheServerStopped() throws {
        let log = try TestLog()
        try log.call(1)
        log.stopServer()
        #expect(!FileManager.default.fileExists(atPath: log.path + "-shm"))
        let snapshot = try log.snapshot()
        #expect(snapshot.newCalls.map(\.id) == [1])
        #expect(
            !FileManager.default.fileExists(atPath: log.path + "-shm"), "reading creates nothing")
    }

    @Test func readsWhatACrashedServerLeftBehind() throws {
        let log = try TestLog()
        try log.call(1)
        try log.exec("PRAGMA wal_checkpoint(TRUNCATE)")
        try log.call(2)  // only in the -wal, which a read-only connection can't recover
        // Copy the files as a crash would leave them, without the writer's locks.
        let crashed = try TempFolder()
        for suffix in ["", "-wal", "-shm"] {
            try FileManager.default.copyItem(
                atPath: log.path + suffix, toPath: crashed.path + "/activity.db" + suffix)
        }
        let read = ActivityReader(path: crashed.path + "/activity.db").read(
            .init(afterID: nil, refresh: [], refusalsSince: .now))
        guard case .snapshot(let snapshot) = read else { Issue.record("\(read)"); return }
        #expect(snapshot.newCalls.map(\.id) == [2, 1])
        #expect(!snapshot.mayBeBehind)

        // Without -shm, only what was checkpointed can be read, and the snapshot says so.
        unlink(crashed.path + "/activity.db-shm")
        let behind = ActivityReader(path: crashed.path + "/activity.db").read(
            .init(afterID: nil, refresh: [], refusalsSince: .now))
        guard case .snapshot(let older) = behind else {
            Issue.record("\(behind)")
            return
        }
        #expect(older.newCalls.map(\.id) == [1])
        #expect(older.mayBeBehind)
        #expect(!FileManager.default.fileExists(atPath: crashed.path + "/activity.db-shm"))
    }

    @Test func viewsTriggersAndMissingTablesAreRefusedBeforeReading() throws {
        let endless =
            "WITH RECURSIVE r(id) AS (SELECT 1 UNION ALL SELECT id + 1 FROM r) SELECT id, "
            + "'x' AS started_at, 'stdio' AS transport, 'x' AS caller, 'search' AS tool, 1 AS allowed, "
            + "NULL AS reason, 0 AS is_write, NULL AS folder, NULL AS message_count, NULL AS subject, "
            + "'ok' AS outcome, NULL AS summary, NULL AS duration_ms FROM r"
        let schemas = [
            "CREATE TABLE heartbeat (pid); CREATE VIEW calls AS \(endless); PRAGMA user_version = 2;",
            TestLog.format2
                + "CREATE TRIGGER t AFTER INSERT ON heartbeat BEGIN DELETE FROM calls; END;",
            "CREATE TABLE heartbeat (pid); PRAGMA user_version = 2;",
        ]
        for schema in schemas {
            let log = try TestLog(schema: schema)
            let started = Date()
            #expect(problemKind(log.read()) == .wrongShape)
            #expect(Date().timeIntervalSince(started) < 1)
        }
    }

    @Test func hugeValuesFailTheReadInsteadOfLoading() throws {
        let log = try TestLog()
        try log.call(1, extra: "'\(String(repeating: "x", count: 70_000))'")
        guard case .problem(let problem) = log.read() else {
            Issue.record("expected a problem")
            return
        }
        #expect(problem.kind == .wrongShape)
        #expect(problem.message.contains("too long"))
    }

    @Test func idsNoServerReachesAreDropped() throws {
        let log = try TestLog()
        try log.call(1)
        try log.exec(
            "INSERT INTO calls (id, started_at, transport, caller, tool, allowed, is_write, outcome) "
                + "VALUES (9223372036854775807, 'x', 'stdio', 'x', 'search', 1, 0, 'ok')")
        #expect(try log.snapshot().newCalls.map(\.id) == [1])
    }

    @Test func readsFormat1WithoutCertificateStatus() throws {
        let log = try TestLog(schema: TestLog.format1)
        try log.exec(
            "INSERT INTO heartbeat VALUES (7, 'a', '2026-12-07T14:03:22.125Z', '0.1.0', 'stdio', "
                + "'paused', NULL, NULL, NULL)")
        let snapshot = try log.snapshot()
        #expect(snapshot.format == 1)
        #expect(snapshot.heartbeats.first?.pinOK == nil)
        #expect(snapshot.heartbeats.first?.settingsState == .paused)
    }

    @Test func readsFormat2WithoutRejections() throws {
        let log = try TestLog(schema: TestLog.format2)
        try log.exec(
            "INSERT INTO heartbeat VALUES (7, 'a', '2026-12-07T14:03:22.125Z', '0.2.0', 'stdio', "
                + "'ok', 'read_only', 1, NULL, 1, '2026-12-07T14:03:22.125Z')")
        let snapshot = try log.snapshot()
        #expect(snapshot.format == 2)
        #expect(snapshot.heartbeats.first?.pinOK == true)
        #expect(snapshot.heartbeats.first?.remoteRejectedCount == nil)
    }

    @Test func readsTheRejectionCount() throws {
        let log = try TestLog()
        try log.exec(
            "INSERT INTO heartbeat VALUES (7, 'a', '2026-12-07T14:03:22.125Z', '0.3.0', 'http', "
                + "'ok', 'read_only', 1, NULL, NULL, NULL, 12, '2026-12-07T14:05:00.000Z')")
        try log.exec(
            "INSERT INTO heartbeat VALUES (8, 'a', '2026-12-07T14:03:21.125Z', '0.3.0', 'stdio', "
                + "'ok', 'read_only', 1, NULL, NULL, NULL, NULL, NULL)")
        let beats = try log.snapshot().heartbeats
        #expect(beats.count == 2)
        #expect(beats[0].remoteRejectedCount == 12)
        #expect(beats[0].remoteRejectedAt == DisplayText.date("2026-12-07T14:05:00.000Z"))
        #expect(beats[1].remoteRejectedCount == nil)
        #expect(beats[1].remoteRejectedAt == nil)
    }

    @Test func hostileRejectionValuesAreDropped() throws {
        // No types or checks, as a hostile writer could make the table.
        let log = try TestLog(
            schema: """
                CREATE TABLE calls (id INTEGER PRIMARY KEY, started_at, transport, caller, tool,
                    allowed, reason, is_write, folder, message_count, subject, outcome, summary,
                    duration_ms);
                CREATE TABLE heartbeat (pid, started_at, last_seen, version, transport,
                    settings_state, profile, bridge_reachable, bridge_checked_at, pin_ok,
                    pin_checked_at, remote_rejected_count, remote_rejected_at);
                PRAGMA user_version = 3;
                """)
        let values = ["-5", "'12'", "1.5", "x'00'", "7"]
        for (index, value) in values.enumerated() {
            let transport = index == 4 ? "stdio" : "http"
            try log.exec(
                "INSERT INTO heartbeat VALUES (\(index + 1), 'a', '2026-12-07T14:03:2\(index).000Z', "
                    + "'0.3.0', '\(transport)', 'ok', NULL, NULL, NULL, NULL, NULL, \(value), "
                    + "'not a time')")
        }
        let beats = try log.snapshot().heartbeats
        #expect(beats.count == 5)
        #expect(beats.allSatisfy { $0.remoteRejectedCount == nil && $0.remoteRejectedAt == nil })
    }

    @Test func format3WithoutTheNewColumnsShowsNoServers() throws {
        // The heartbeat query fails, so the read falls back to the file's
        // saved part, which a hostile writer can't make claim a server.
        let log = try TestLog(
            schema: TestLog.format2.replacingOccurrences(
                of: "PRAGMA user_version = 2;", with: "PRAGMA user_version = 3;"))
        try log.exec(
            "INSERT INTO heartbeat (pid, started_at, last_seen, version, transport, settings_state) "
                + "VALUES (1, 'a', '2026-12-07T14:03:22.125Z', '0.3.0', 'http', 'ok')")
        switch log.read() {
        case .problem: break
        case .snapshot(let snapshot): #expect(snapshot.heartbeats.isEmpty)
        default: Issue.record("unexpected result")
        }
    }

    @Test func newerFormatIsReported() throws {
        let log = try TestLog()
        try log.exec("PRAGMA user_version = 4")
        guard case .problem(let problem) = log.read() else {
            Issue.record("expected a problem"); return
        }
        #expect(problem.kind == .newerFormat)
        #expect(
            problem.message == "The activity log was made by a newer version of bridge-mail-mcp")
    }

    @Test func aLogBeingCreatedIsEmpty() throws {
        let log = try TestLog(schema: "SELECT 1")
        let snapshot = try log.snapshot()
        #expect(snapshot.format == 0 && snapshot.newCalls.isEmpty)
    }

    @Test func onlyNewCallsAndRefreshedOnesAreRead() throws {
        let log = try TestLog()
        try log.call(1, outcome: nil)
        try log.call(2)
        try log.exec("UPDATE calls SET outcome = 'error' WHERE id = 1")
        try log.call(3)
        let snapshot = try log.snapshot(afterID: 2, refresh: [1])
        #expect(snapshot.newCalls.map(\.id) == [3])
        #expect(snapshot.updatedCalls.map(\.outcome) == [.error])
    }

    @Test func atMost500CallsAreRead() throws {
        let log = try TestLog()
        try log.exec("BEGIN")
        for id in 1...600 { try log.call(id) }
        try log.exec("COMMIT")
        let snapshot = try log.snapshot()
        #expect(snapshot.newCalls.count == 500)
        #expect(snapshot.newCalls.first?.id == 600)
    }

    @Test func refusalsCountOnlyInsideTheWindow() throws {
        let log = try TestLog()
        try log.call(
            1, outcome: "'refused'", reason: "'paused'", startedAt: "2026-12-07T14:00:00.000Z")
        let after = try #require(DisplayText.date("2026-12-07T14:00:00.001Z"))
        guard case .snapshot(let late) = log.read(since: after) else {
            Issue.record("no snapshot"); return
        }
        #expect(!late.refusedRecently)
    }

    @Test func linksSecondNamesAndOthersFilesAreNeverOpened() throws {
        let log = try TestLog()
        let linkPath = log.folder.path + "/link.db"
        symlink(log.path, linkPath)
        #expect(
            problemKind(
                ActivityReader(path: linkPath).read(
                    .init(afterID: nil, refresh: [], refusalsSince: .now))) == .unsafe)

        Darwin.link(log.path, log.folder.path + "/second.db")
        #expect(problemKind(log.read()) == .unsafe)
        unlink(log.folder.path + "/second.db")
        #expect(problemKind(log.read()) == nil)

    }

    @Test func aLinkedWalFileIsNeverOpened() throws {
        let log = try TestLog()
        log.stopServer()
        #expect(symlink(log.folder.path + "/elsewhere", log.path + "-wal") == 0)
        guard case .problem(let problem) = log.read() else {
            Issue.record("expected a problem")
            return
        }
        #expect(problem.kind == .unsafe)
        #expect(problem.message.contains("activity.db-wal"))
    }

    @Test func aFolderInPlaceOfTheLogIsRefused() throws {
        let folder = try TempFolder()
        mkdir(folder.path + "/activity.db", 0o700)
        #expect(
            problemKind(
                ActivityReader(path: folder.path + "/activity.db").read(
                    .init(afterID: nil, refresh: [], refusalsSince: .now))) == .unsafe)
    }

    @Test func aDamagedFileIsReported() throws {
        let folder = try TempFolder()
        let path = folder.path + "/activity.db"
        try Data(repeating: 0x41, count: 8192).write(to: URL(fileURLWithPath: path))
        let read = ActivityReader(path: path).read(
            .init(afterID: nil, refresh: [], refusalsSince: .now))
        #expect(problemKind(read) == .damaged)
    }

    @Test func pathsWithSpacesAndPercentSignsWork() throws {
        let folder = try TempFolder()
        let inner = folder.path + "/Application Support %20?#"
        mkdir(inner, 0o700)
        let path = inner + "/activity.db"
        var db: OpaquePointer?
        sqlite3_open(path, &db)
        sqlite3_exec(db, "PRAGMA journal_mode = WAL;" + TestLog.current, nil, nil, nil)
        sqlite3_close(db)
        let read = ActivityReader(path: path).read(
            .init(afterID: nil, refresh: [], refusalsSince: .now))
        guard case .snapshot(let snapshot) = read else { Issue.record("\(read)"); return }
        #expect(snapshot.format == 3)
    }

    @Test func hostileTextIsEscapedCappedAndWrongTypesDropped() throws {
        // Tables without types or checks, as a hostile writer could make them.
        let log = try TestLog(
            schema: """
                CREATE TABLE calls (id INTEGER PRIMARY KEY, started_at, transport, caller, tool,
                    allowed, reason, is_write, folder, message_count, subject, outcome, summary,
                    duration_ms);
                CREATE TABLE heartbeat (pid, started_at, last_seen, version, transport,
                    settings_state, profile, bridge_reachable, bridge_checked_at, pin_ok,
                    pin_checked_at);
                PRAGMA user_version = 2;
                """)
        let long = String(repeating: "x", count: 10_000)
        try log.call(1, extra: "'\u{202E}evil' || char(0) || '\(long)'")
        try log.exec(
            "INSERT INTO calls (id, started_at, transport, caller, tool, allowed, is_write, outcome) "
                + "VALUES (2, 'not a time', 'stdio', 'x', 'search', 1, 0, 'ok')")
        try log.exec(
            "INSERT INTO calls (id, started_at, transport, caller, tool, allowed, is_write, outcome) "
                + "VALUES (3, 'x', 'stdio', 'x', 99, 1, 0, 'ok')")
        try log.exec(
            "INSERT INTO calls (id, started_at, transport, caller, tool, allowed, is_write, outcome) "
                + "VALUES (4, 'x', 'stdio', 'x', 'search', 1, 0, 'surprise')")
        try log.exec(
            "INSERT INTO calls (id, started_at, transport, caller, tool, allowed, is_write, outcome, reason) "
                + "VALUES (5, 'x', 'stdio', 'x', 'search', 0, 0, 'refused', 'Not A Code')")
        let snapshot = try log.snapshot()
        #expect(
            snapshot.newCalls.map(\.id) == [5, 2, 1],
            "a non-text tool and an unknown outcome are dropped")
        let subject = try #require(snapshot.newCalls.last?.subject)
        #expect(subject.hasPrefix("\\u202eevil\\x00xxx"))
        #expect(subject.count == 200 && subject.hasSuffix("..."))
        #expect(snapshot.newCalls[1].startedAt == nil)
        #expect(
            snapshot.newCalls[0].reasonCode == nil && snapshot.newCalls[0].reasonText == "Refused")
    }
}

struct DisplayTextTests {
    @Test func escapesWhatIsntPrintableAndLeavesBackslashes() {
        #expect(
            DisplayText.clean("a\tb\u{7}\\x00\u{200F}\u{1F600}", limit: 100)
                == "a\\tb\\x07\\x00\\u200f\u{1F600}")
    }

    @Test func stackedCombiningMarksAreEscaped() {
        #expect(
            DisplayText.clean("e\u{301}\u{302}\u{303}x", limit: 100) == "e\u{301}\u{302}\\u0303x")
    }

    @Test func theFreshestHeartbeatsAreRead() throws {
        let log = try TestLog()
        try log.exec("BEGIN")
        for pid in 1...150 {
            try log.exec(
                "INSERT INTO heartbeat (pid, started_at, last_seen, version, transport, settings_state) "
                    + "VALUES (\(pid), 'a', '2026-01-01T00:00:00.000Z', 'x', 'stdio', 'ok')")
        }
        try log.exec(
            "INSERT INTO heartbeat (pid, started_at, last_seen, version, transport, settings_state) "
                + "VALUES (9999, 'a', '2026-12-07T14:03:22.125Z', 'x', 'stdio', 'ok')")
        try log.exec("COMMIT")
        let snapshot = try log.snapshot()
        #expect(snapshot.heartbeats.count == 100)
        #expect(snapshot.heartbeats.first?.pid == 9999)
    }

    @Test func capsWithAMarkerNeverInsideAnEscape() {
        #expect(DisplayText.clean("abcdef", limit: 6) == "abcdef")
        #expect(DisplayText.clean("abcdefg", limit: 6) == "abc...")
        #expect(DisplayText.clean("ab\u{0}cdef", limit: 6) == "ab...")
    }

    @Test func datesMustHaveTheServersExactShape() {
        #expect(
            DisplayText.date("2026-12-07T14:03:22.125Z")
                == Date(timeIntervalSince1970: 1_796_652_202.125))
        for bad in [
            "2026-12-07T14:03:22Z", "2026-02-30T00:00:00.000Z", "2026-12-07 14:03:22.125Z",
            "２026-12-07T14:03:22.125Z",
        ] {
            #expect(DisplayText.date(bad) == nil, "\(bad)")
        }
        #expect(
            ActivityReader.timestamp(DisplayText.date("2026-12-07T14:03:22.125Z")!)
                == "2026-12-07T14:03:22.125Z")
    }

    @Test func refusalCodesHaveTheServersShape() {
        #expect(RefusalReasons.isCode("trash_or_spam"))
        for bad in ["", "Trash", "_x", "a-b", String(repeating: "a", count: 41)] {
            #expect(!RefusalReasons.isCode(bad), "\(bad)")
        }
        #expect(RefusalReasons.text(for: "something_new") == "Refused (something_new)")
    }
}
