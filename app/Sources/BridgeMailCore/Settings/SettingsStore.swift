import Darwin
import Foundation

/// Why a settings change wasn't saved. Each message has its own entry in
/// docs/troubleshooting.md, under "Menu bar app".
public enum SettingsWriteError: Error, Equatable, Sendable {
    /// There's no settings file. The app never creates one; setup does.
    case notSetUp
    /// The file is invalid, and the app leaves a broken file alone.
    case fileHasProblem(SettingsProblem)
    /// The settings folder is a link, belongs to someone else, or others can change it.
    case unsafeFolder(String)
    /// Another writer held the settings lock for the whole wait.
    case busy
    /// The change would break a rule, so it wasn't saved.
    case wouldBeInvalid(SettingsProblem)
    /// The file couldn't be written. Nothing was changed.
    case couldNotSave(String)

    /// What to show the user.
    public var message: String {
        switch self {
        case .notSetUp:
            return "Settings can't be changed here until bridge-mail-mcp is set up."
        case .fileHasProblem(let problem):
            return "The settings file has a problem, so the app won't change it.\n"
                + problem.message
        case .unsafeFolder(let reason):
            return "The settings folder isn't safe to use: \(reason)."
        case .busy:
            return "Another program is changing the settings. Try again in a moment."
        case .wouldBeInvalid(let problem):
            return "Couldn't save the settings, because the result would be invalid.\n"
                + problem.message
        case .couldNotSave(let reason):
            return "Couldn't save the settings (\(reason)). Nothing was changed."
        }
    }
}

/// settings.json in the data folder: read it, and change it the way every
/// settings writer must.
///
/// A change holds the writers' lock (`.settings.lock`, shared with the
/// `settings` commands) around reading, changing, and saving, checks the
/// result against every rule before writing, and replaces the file atomically
/// with mode 0600. It never creates the file, and never changes one that is
/// missing or invalid.
public struct SettingsStore: Sendable {
    /// The data folder, holding settings.json.
    public let folder: String

    /// A store for the given data folder.
    public init(folder: String) {
        self.folder = folder
    }

    /// The store for the data folder the server uses:
    /// `~/Library/Application Support/BridgeMailMCP`, or `BRIDGE_MAIL_MCP_HOME`
    /// when set, as for the server's tests.
    public static func standard() -> SettingsStore {
        if let override = ProcessInfo.processInfo.environment["BRIDGE_MAIL_MCP_HOME"],
            !override.isEmpty
        {
            return SettingsStore(folder: (override as NSString).expandingTildeInPath)
        }
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return SettingsStore(folder: home + "/Library/Application Support/BridgeMailMCP")
    }

    /// The settings file's path.
    public var settingsPath: String { folder + "/settings.json" }

    var lockPath: String { folder + "/.settings.lock" }

    private static func reason(_ code: Int32) -> String {
        String(cString: strerror(code))
    }

    // MARK: Reading

    /// Read and check the settings, as the server does before every tool call.
    public func load() -> LoadedSettings {
        // Non-blocking, so a FIFO planted at the path can't hang the app.
        let fd = open(settingsPath, O_RDONLY | O_CLOEXEC | O_NONBLOCK)
        if fd < 0 {
            if errno == ENOENT { return .missing }
            return unreadable(errno)
        }
        defer { close(fd) }
        var bytes: [UInt8] = []
        var buffer = [UInt8](repeating: 0, count: 16 * 1024)
        while bytes.count <= SettingsFile.maxBytes {
            let wanted = min(buffer.count, SettingsFile.maxBytes + 1 - bytes.count)
            let count = buffer.withUnsafeMutableBytes { read(fd, $0.baseAddress, wanted) }
            if count < 0 {
                if errno == EINTR { continue }
                return unreadable(errno)
            }
            if count == 0 { break }
            bytes.append(contentsOf: buffer[..<count])
        }
        return SettingsFile.decode(bytes)
    }

    private func unreadable(_ code: Int32) -> LoadedSettings {
        .invalid(
            SettingsProblem(.unreadable, "the settings file can't be read (\(Self.reason(code)))"))
    }

    // MARK: Changing

    /// Load the settings, apply `change`, and save the result.
    ///
    /// Blocks for up to `timeout` seconds while another writer holds the lock,
    /// so call it off the main thread. Returns the settings as saved.
    @discardableResult
    public func update(
        timeout: Double = 5, _ change: (inout Settings) throws -> Void
    ) throws -> Settings {
        try checkFolder()
        let lock = try openLockFile()
        defer { close(lock) }  // closing the descriptor releases the lock
        try acquire(lock, timeout: timeout)

        let current: Settings
        switch load() {
        case .missing: throw SettingsWriteError.notSetUp
        case .invalid(let problem): throw SettingsWriteError.fileHasProblem(problem)
        case .valid(let settings): current = settings
        }
        var updated = current
        try change(&updated)
        let bytes = SettingsFile.encode(updated)
        // Check exactly the bytes about to be written, with the reading rules.
        let saved: Settings
        switch SettingsFile.decode(bytes) {
        case .valid(let settings): saved = settings
        case .invalid(let problem): throw SettingsWriteError.wouldBeInvalid(problem)
        case .missing: throw SettingsWriteError.couldNotSave("unexpected result")
        }
        try write(bytes)
        return saved
    }

    /// The folder must be a real folder, not a link, owned by this user, that
    /// no one else can change. A missing folder means setup hasn't run.
    private func checkFolder() throws {
        var info = stat()
        if lstat(folder, &info) != 0 {
            if errno == ENOENT { throw SettingsWriteError.notSetUp }
            throw SettingsWriteError.couldNotSave(Self.reason(errno))
        }
        if info.st_mode & S_IFMT != S_IFDIR {
            throw SettingsWriteError.unsafeFolder("it is a link or not a folder")
        }
        if info.st_uid != getuid() {
            throw SettingsWriteError.unsafeFolder("it belongs to another user")
        }
        if info.st_mode & (S_IWGRP | S_IWOTH) != 0 {
            throw SettingsWriteError.unsafeFolder("other users can change it")
        }
    }

    private func openLockFile() throws -> Int32 {
        let fd = open(lockPath, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK, 0o600)
        if fd < 0 {
            if errno == ELOOP { throw SettingsWriteError.unsafeFolder("its lock file is a link") }
            throw SettingsWriteError.couldNotSave(Self.reason(errno))
        }
        var info = stat()
        if fstat(fd, &info) != 0 || info.st_mode & S_IFMT != S_IFREG || info.st_uid != getuid() {
            close(fd)
            throw SettingsWriteError.unsafeFolder("its lock file isn't a plain file of yours")
        }
        return fd
    }

    private func acquire(_ fd: Int32, timeout: Double) throws {
        let deadline = Date().addingTimeInterval(timeout)
        while flock(fd, LOCK_EX | LOCK_NB) != 0 {
            guard errno == EWOULDBLOCK || errno == EINTR else {
                throw SettingsWriteError.couldNotSave(Self.reason(errno))
            }
            if Date() >= deadline { throw SettingsWriteError.busy }
            usleep(50_000)
        }
    }

    /// Write to a new private file in the same folder, flush it to disk, then
    /// rename it over settings.json, so readers see the old file or the new one.
    private func write(_ bytes: [UInt8]) throws {
        var template = Array((folder + "/.settings.XXXXXX.tmp").utf8CString)
        let fd = template.withUnsafeMutableBufferPointer { mkstemps($0.baseAddress, 4) }
        if fd < 0 { throw SettingsWriteError.couldNotSave(Self.reason(errno)) }
        let tempPath = String(
            decoding: template.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
        var done = false
        defer {
            if !done { unlink(tempPath) }
        }
        do {
            defer { close(fd) }
            if fchmod(fd, 0o600) != 0 { throw SettingsWriteError.couldNotSave(Self.reason(errno)) }
            var offset = 0
            while offset < bytes.count {
                let count = bytes[offset...].withUnsafeBytes {
                    Darwin.write(fd, $0.baseAddress, $0.count)
                }
                if count < 0 {
                    if errno == EINTR { continue }
                    throw SettingsWriteError.couldNotSave(Self.reason(errno))
                }
                offset += count
            }
            if fsync(fd) != 0 { throw SettingsWriteError.couldNotSave(Self.reason(errno)) }
        }
        if rename(tempPath, settingsPath) != 0 {
            throw SettingsWriteError.couldNotSave(Self.reason(errno))
        }
        done = true
    }
}
