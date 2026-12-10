import Darwin
import Foundation
import SQLite3

/// Reads activity.db, read-only, in one short transaction per read.
///
/// Each read opens the file afresh and closes it, so the app never holds a
/// read transaction that would stop the server's WAL checkpoints, and a log
/// the server replaced is picked up by the next read.
///
/// The file is checked first with `lstat`: a link, a second name, or a file
/// someone else owns is never opened, and neither is a data folder that is a
/// link. Links higher up the path, such as macOS's `/var`, are resolved first,
/// because SQLite's no-follow option refuses a link anywhere in the path.
/// `-wal` and `-shm`, which SQLite opens by name, get the same checks.
///
/// While a server runs, SQLite reads through its shared memory as usual. With
/// no server running there's usually no `-shm`, and a read-only connection
/// can't make one; and a server that crashed can leave files a read-only
/// connection can't recover. In both cases the main file is read as
/// unchanging (`immutable=1`), which shows everything up to the server's last
/// checkpoint. If `-wal` or the file itself changes during that read, the
/// result is thrown away and the next read tries again.
public struct ActivityReader: Sendable {
    /// The most calls one read returns, and the most the app keeps.
    public static let callLimit = 500
    /// The newest format this app knows.
    public static let newestFormat = 3
    static let busyTimeoutMS: Int32 = 250
    /// The longest one read may take, whatever the file holds.
    static let readDeadlineNS: UInt64 = 2_000_000_000
    /// The longest text or blob SQLite will hand over. Longer values fail the read.
    static let maxValueBytes: Int32 = 64 * 1024
    /// Call ids above this aren't ones the server would ever reach, so a row
    /// with one can't stop newer calls from showing.
    static let maxCallID: Int64 = 1 << 53

    /// Where activity.db is.
    public let path: String

    /// A reader for the log at `path`.
    public init(path: String) {
        self.path = path
    }

    /// The reader for the data folder the server uses.
    public static func standard() -> ActivityReader {
        ActivityReader(path: SettingsStore.standard().folder + "/activity.db")
    }

    /// What to read: calls after `afterID` (the newest 500 when nil), the
    /// current state of `refresh`, whether anything was refused since
    /// `refusalsSince`, and, when `findLastRemote` is set, the newest remote call.
    public struct Request: Sendable, Equatable {
        /// Read calls with a higher id. Nil reads the newest.
        public var afterID: Int64?
        /// Calls to read again, because they were still running.
        public var refresh: [Int64]
        /// Report whether any call was refused at or after this time.
        public var refusalsSince: Date
        /// Also find the newest call over the remote transport, however old.
        public var findLastRemote: Bool
        /// Read only heartbeat rows seen at or before this time, so rows
        /// dated in the future can't push the real ones out of the read.
        public var heartbeatsUpTo: Date?

        /// A request.
        public init(
            afterID: Int64?, refresh: [Int64], refusalsSince: Date, findLastRemote: Bool = false,
            heartbeatsUpTo: Date? = nil
        ) {
            self.afterID = afterID
            self.refresh = refresh
            self.refusalsSince = refusalsSince
            self.findLastRemote = findLastRemote
            self.heartbeatsUpTo = heartbeatsUpTo
        }
    }

    /// Read the log once. Never changes or creates anything.
    ///
    /// Can wait up to a quarter of a second while the server holds the file,
    /// so call it off the main thread.
    public func read(_ request: Request) -> ActivityRead {
        let folder = (path as NSString).deletingLastPathComponent
        var folderInfo = stat()
        if lstat(folder, &folderInfo) != 0 {
            if errno == ENOENT { return .noLog }
            return .problem(ActivityProblem(.unreadable, String(cString: strerror(errno))))
        }
        if folderInfo.st_mode & S_IFMT != S_IFDIR {
            return .problem(ActivityProblem(.unsafe, "the data folder is a link or not a folder"))
        }
        guard let real = realpath(folder, nil) else {
            return .problem(ActivityProblem(.unreadable, String(cString: strerror(errno))))
        }
        let resolved = String(cString: real)
        free(real)
        // The resolved folder must be the one just checked, not a link swapped in since.
        var resolvedInfo = stat()
        guard lstat(resolved, &resolvedInfo) == 0, resolvedInfo.st_dev == folderInfo.st_dev,
            resolvedInfo.st_ino == folderInfo.st_ino
        else {
            return .problem(
                ActivityProblem(.busy, "the data folder changed while it was being read"))
        }
        let path = resolved + "/" + (self.path as NSString).lastPathComponent
        let identity: FileIdentity
        switch check(path) {
        case .missing: return .noLog
        case .unsafe(let why): return .problem(ActivityProblem(.unsafe, why))
        case .unreadable(let why): return .problem(ActivityProblem(.unreadable, why))
        case .ok(let found): identity = found
        }
        var hasShm = false
        for suffix in ["-wal", "-shm"] {
            switch check(path + suffix) {
            case .missing: break
            case .unsafe(let why):
                return .problem(ActivityProblem(.unsafe, "activity.db\(suffix) " + why))
            case .unreadable(let why): return .problem(ActivityProblem(.unreadable, why))
            case .ok: if suffix == "-shm" { hasShm = true }
            }
        }
        if hasShm {
            let result = Self.readDatabase(
                path: path, immutable: false, identity: identity, request)
            guard case .problem(let problem) = result, problem.kind == .unreadable else {
                // Replaced between the check and the open: the rows aren't from `identity`.
                if case .snapshot = result, Self.state(path).identity != identity {
                    return .problem(
                        ActivityProblem(.busy, "it was replaced while it was being read"))
                }
                return result
            }
        }
        // No server, or one that left files behind: read the main file as unchanging.
        let before = (Self.state(path), Self.state(path + "-wal"))
        let result = Self.readDatabase(path: path, immutable: true, identity: identity, request)
        if before.0.identity != identity || Self.state(path) != before.0
            || Self.state(path + "-wal") != before.1
        {
            return .problem(ActivityProblem(.busy, "a server changed it while it was being read"))
        }
        if case .snapshot(var snapshot) = result, before.1.size > 0 {
            snapshot.mayBeBehind = true
            return .snapshot(snapshot)
        }
        return result
    }

    /// Enough of a file's state to tell whether it changed: identity, size, and modification time.
    private struct FileState: Equatable {
        var identity: FileIdentity?
        var size: Int64 = 0
        var modified = timespec()

        static func == (lhs: FileState, rhs: FileState) -> Bool {
            lhs.identity == rhs.identity && lhs.size == rhs.size
                && lhs.modified.tv_sec == rhs.modified.tv_sec
                && lhs.modified.tv_nsec == rhs.modified.tv_nsec
        }
    }

    private static func state(_ path: String) -> FileState {
        var info = stat()
        guard lstat(path, &info) == 0 else { return FileState() }
        let identity = FileIdentity(device: UInt64(info.st_dev), inode: UInt64(info.st_ino))
        return FileState(identity: identity, size: info.st_size, modified: info.st_mtimespec)
    }

    // MARK: File checks

    private enum Checked {
        case ok(FileIdentity)
        case missing
        case unsafe(String)
        case unreadable(String)
    }

    private func check(_ path: String) -> Checked {
        var info = stat()
        if lstat(path, &info) != 0 {
            if errno == ENOENT { return .missing }
            return .unreadable(String(cString: strerror(errno)))
        }
        if info.st_mode & S_IFMT != S_IFREG { return .unsafe("it is a link or not a plain file") }
        if info.st_uid != getuid() { return .unsafe("it belongs to another user") }
        if info.st_nlink > 1 { return .unsafe("it has another name (a hard link)") }
        return .ok(FileIdentity(device: UInt64(info.st_dev), inode: UInt64(info.st_ino)))
    }

    // MARK: SQLite

    private static func uri(_ path: String, immutable: Bool) -> String {
        let allowed = CharacterSet(
            charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/-._~")
        let encoded = path.addingPercentEncoding(withAllowedCharacters: allowed) ?? path
        return "file:" + encoded + (immutable ? "?immutable=1" : "?mode=ro")
    }

    private static func readDatabase(
        path: String, immutable: Bool, identity: FileIdentity, _ request: Request
    ) -> ActivityRead {
        var db: OpaquePointer?
        let flags =
            SQLITE_OPEN_READONLY | SQLITE_OPEN_NOFOLLOW | SQLITE_OPEN_URI | SQLITE_OPEN_NOMUTEX
        let opened = sqlite3_open_v2(uri(path, immutable: immutable), &db, flags, nil)
        defer { sqlite3_close_v2(db) }
        guard opened == SQLITE_OK, let db else { return .problem(problem(db, opened)) }
        sqlite3_busy_timeout(db, busyTimeoutMS)
        // A hostile file can't make the app run code from its schema, hand over
        // huge values, or keep a query going: a view that never ends is cut off.
        sqlite3_limit(db, SQLITE_LIMIT_LENGTH, maxValueBytes)
        let deadline = UnsafeMutablePointer<UInt64>.allocate(capacity: 1)
        defer { deadline.deallocate() }
        deadline.pointee = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) + readDeadlineNS
        sqlite3_progress_handler(
            db, 1000,
            { context in
                guard let context else { return 1 }
                let limit = context.assumingMemoryBound(to: UInt64.self).pointee
                return clock_gettime_nsec_np(CLOCK_UPTIME_RAW) > limit ? 1 : 0
            }, deadline)
        defer { sqlite3_progress_handler(db, 0, nil, nil) }
        let connection = Connection(db: db)
        do {
            try connection.execute("PRAGMA trusted_schema = OFF")
            try connection.execute("BEGIN")
            defer { try? connection.execute("COMMIT") }
            let format = try connection.integer("PRAGMA user_version")
            if format == 0 {
                // A server is creating it right now.
                return .snapshot(
                    ActivitySnapshot(
                        file: identity, format: 0, heartbeats: [], newCalls: [], updatedCalls: [],
                        refusedRecently: false))
            }
            if format > Int64(newestFormat) { return .problem(ActivityProblem(.newerFormat)) }
            if format < 1 { return .problem(ActivityProblem(.unreadable, "format \(format)")) }
            // Only the server's two tables, with no views or triggers that could
            // stand in for them or run when read.
            let shape = try connection.integer(
                "SELECT (SELECT count(*) FROM sqlite_master WHERE type = 'table' "
                    + "AND name IN ('calls', 'heartbeat')) = 2 AND (SELECT count(*) FROM "
                    + "sqlite_master WHERE type IN ('view', 'trigger')) = 0")
            if shape != 1 {
                return .problem(ActivityProblem(.wrongShape, "its tables aren't the server's"))
            }
            let beats = try connection.heartbeats(format: format, upTo: request.heartbeatsUpTo)
            let newCalls: [ActivityCall]
            if let after = request.afterID {
                newCalls = try connection.calls(
                    "WHERE id > ? ORDER BY id DESC LIMIT \(callLimit)", [.integer(after)])
            } else {
                newCalls = try connection.calls("ORDER BY id DESC LIMIT \(callLimit)", [])
            }
            let refresh = Array(request.refresh.prefix(callLimit))
            let updated =
                refresh.isEmpty
                ? []
                : try connection.calls(
                    "WHERE id IN ("
                        + Array(repeating: "?", count: refresh.count).joined(separator: ",")
                        + ")", refresh.map { .integer($0) })
            let refused = try connection.integer(
                "SELECT EXISTS (SELECT 1 FROM calls WHERE outcome = 'refused' AND started_at >= ?)",
                [.text(timestamp(request.refusalsSince))])
            var snapshot = ActivitySnapshot(
                file: identity, format: Int(format), heartbeats: beats, newCalls: newCalls,
                updatedCalls: updated, refusedRecently: refused != 0)
            if request.findLastRemote {
                // The row checks `calls` applies, in SQL, so one row that
                // fails them can't stand in for the real newest remote call.
                snapshot.lastRemoteCall = try connection.calls(
                    "WHERE transport = 'http' AND typeof(id) = 'integer' AND id BETWEEN 1 AND "
                        + "\(maxCallID) AND typeof(tool) = 'text' AND (outcome IS NULL OR "
                        + "outcome IN ('ok', 'refused', 'error')) ORDER BY id DESC LIMIT 1", []
                ).first
            }
            return .snapshot(snapshot)
        } catch let error as SQLiteError {
            return .problem(problem(db, error.code))
        } catch {
            return .problem(ActivityProblem(.unreadable, "\(error)"))
        }
    }

    private static func problem(_ db: OpaquePointer?, _ code: Int32) -> ActivityProblem {
        let message =
            db.map { String(cString: sqlite3_errmsg($0)) } ?? String(cString: sqlite3_errstr(code))
        switch code & 0xFF {
        case SQLITE_CORRUPT, SQLITE_NOTADB: return ActivityProblem(.damaged, "it's damaged")
        case SQLITE_BUSY, SQLITE_LOCKED: return ActivityProblem(.busy, message)
        case SQLITE_INTERRUPT: return ActivityProblem(.wrongShape, "reading it took too long")
        case SQLITE_TOOBIG: return ActivityProblem(.wrongShape, "it holds a value that is too long")
        default: return ActivityProblem(.unreadable, message)
        }
    }

    /// The server's time format, for comparing with stored times as text.
    static func timestamp(_ date: Date) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = .gmt
        let parts = calendar.dateComponents(
            [.year, .month, .day, .hour, .minute, .second, .nanosecond], from: date)
        func pad(_ value: Int?, _ width: Int) -> String {
            let text = String(value ?? 0)
            return String(repeating: "0", count: max(0, width - text.count)) + text
        }
        return pad(parts.year, 4) + "-" + pad(parts.month, 2) + "-" + pad(parts.day, 2) + "T"
            + pad(parts.hour, 2) + ":" + pad(parts.minute, 2) + ":" + pad(parts.second, 2) + "."
            + pad((parts.nanosecond ?? 0) / 1_000_000, 3) + "Z"
    }
}

struct SQLiteError: Error {
    let code: Int32
}

/// A thin wrapper over one read-only connection.
private struct Connection {
    enum Value {
        case integer(Int64)
        case text(String)
    }

    let db: OpaquePointer

    static let callColumns =
        "id, started_at, transport, caller, tool, allowed, reason, is_write, folder, "
        + "message_count, subject, outcome, summary, duration_ms"

    func execute(_ sql: String) throws {
        let code = sqlite3_exec(db, sql, nil, nil, nil)
        if code != SQLITE_OK { throw SQLiteError(code: code) }
    }

    func query(_ sql: String, _ values: [Value], row: (Row) -> Void) throws {
        var statement: OpaquePointer?
        var code = sqlite3_prepare_v2(db, sql, -1, &statement, nil)
        defer { sqlite3_finalize(statement) }
        guard code == SQLITE_OK, let statement else { throw SQLiteError(code: code) }
        let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        for (index, value) in values.enumerated() {
            switch value {
            case .integer(let number):
                code = sqlite3_bind_int64(statement, Int32(index + 1), number)
            case .text(let text):
                code = sqlite3_bind_text(statement, Int32(index + 1), text, -1, transient)
            }
            if code != SQLITE_OK { throw SQLiteError(code: code) }
        }
        while true {
            code = sqlite3_step(statement)
            if code == SQLITE_DONE { return }
            if code != SQLITE_ROW { throw SQLiteError(code: code) }
            row(Row(statement: statement))
        }
    }

    func integer(_ sql: String, _ values: [Value] = []) throws -> Int64 {
        var result: Int64?
        try query(sql, values) { result = $0.integer(0) }
        guard let result else { throw SQLiteError(code: SQLITE_MISMATCH) }
        return result
    }

    /// Every server's row. Columns a format doesn't have are read as nil: the
    /// certificate status from format 2, the rejection count from format 3.
    func heartbeats(format: Int64, upTo: Date?) throws -> [ServerBeat] {
        let withPin = format >= 2
        let withRejections = format >= 3
        let pin = withPin ? ", pin_ok, pin_checked_at" : ", NULL, NULL"
        let rejections = withRejections ? ", remote_rejected_count, remote_rejected_at" : ""
        var beats: [ServerBeat] = []
        try query(
            "SELECT pid, started_at, last_seen, version, transport, settings_state, profile, "
                + "bridge_reachable, bridge_checked_at\(pin)\(rejections) FROM heartbeat "
                + (upTo == nil ? "" : "WHERE last_seen <= ? ")
                + "ORDER BY last_seen DESC LIMIT 100",
            upTo.map { [.text(ActivityReader.timestamp($0))] } ?? []
        ) { row in
            guard let pid = row.integer(0) else { return }
            let transport = row.text(4, limit: 10) ?? ""
            // Only an HTTP server counts rejections; a count anywhere else
            // isn't one the server wrote.
            let rejections = withRejections && transport == "http"
            beats.append(
                ServerBeat(
                    pid: pid, startedAt: row.date(1), lastSeen: row.date(2),
                    version: row.text(3, limit: 40) ?? "", transport: transport,
                    settingsState: row.text(5, limit: 10).flatMap(
                        ServerSettingsState.init(rawValue:)),
                    profile: row.text(6, limit: 20), bridgeReachable: row.flag(7),
                    bridgeCheckedAt: row.date(8), pinOK: withPin ? row.flag(9) : nil,
                    pinCheckedAt: withPin ? row.date(10) : nil,
                    remoteRejectedCount: rejections ? row.count(11) : nil,
                    remoteRejectedAt: rejections ? row.date(12) : nil))
        }
        return beats
    }

    func calls(_ clause: String, _ values: [Value]) throws -> [ActivityCall] {
        var calls: [ActivityCall] = []
        try query("SELECT \(Self.callColumns) FROM calls " + clause, values) { row in
            guard let id = row.integer(0), id > 0, id <= ActivityReader.maxCallID,
                let tool = row.text(4, limit: 100)
            else { return }
            let outcome: CallOutcome
            if row.isNull(11) {
                outcome = .running
            } else if let text = row.rawText(11, limit: 10),
                let known = CallOutcome(rawValue: text),
                known != .running
            {
                outcome = known
            } else {
                return  // not an outcome the server writes
            }
            calls.append(
                ActivityCall(
                    id: id, startedAt: row.date(1), transport: row.text(2, limit: 10) ?? "",
                    caller: row.text(3, limit: 200) ?? "", tool: tool,
                    allowed: row.flag(5) ?? false,
                    reasonCode: row.rawText(6, limit: 40).flatMap {
                        RefusalReasons.isCode($0) ? $0 : nil
                    },
                    isWrite: row.flag(7) ?? false, folder: row.text(8, limit: 512),
                    messageCount: row.count(9), subject: row.text(10, limit: 200), outcome: outcome,
                    summary: row.text(12, limit: 200), durationMS: row.count(13)))
        }
        return calls
    }
}

/// One result row. Every getter checks the stored type and returns nil for
/// anything else, so a file with the wrong types can't be misread.
private struct Row {
    let statement: OpaquePointer

    func isNull(_ column: Int32) -> Bool { sqlite3_column_type(statement, column) == SQLITE_NULL }

    func integer(_ column: Int32) -> Int64? {
        guard sqlite3_column_type(statement, column) == SQLITE_INTEGER else { return nil }
        return sqlite3_column_int64(statement, column)
    }

    func count(_ column: Int32) -> Int64? {
        integer(column).flatMap { $0 >= 0 ? $0 : nil }
    }

    func flag(_ column: Int32) -> Bool? {
        switch integer(column) {
        case 0: return false
        case 1: return true
        default: return nil
        }
    }

    /// The stored text, read no further than needed for `limit` characters.
    func rawText(_ column: Int32, limit: Int) -> String? {
        guard sqlite3_column_type(statement, column) == SQLITE_TEXT,
            let pointer = sqlite3_column_text(statement, column)
        else { return nil }
        let length = Int(sqlite3_column_bytes(statement, column))
        // A character is at most 4 bytes, so this is enough to know whether it fits.
        let wanted = min(length, limit * 4 + 4)
        return String(decoding: UnsafeBufferPointer(start: pointer, count: wanted), as: UTF8.self)
    }

    func text(_ column: Int32, limit: Int) -> String? {
        rawText(column, limit: limit).map { DisplayText.clean($0, limit: limit) }
    }

    func date(_ column: Int32) -> Date? {
        rawText(column, limit: 24).flatMap(DisplayText.date)
    }
}
