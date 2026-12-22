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
    /// `~/Library/Application Support/BridgeMailMCP`.
    ///
    /// Debug builds also follow `BRIDGE_MAIL_MCP_HOME`, as the server's tests do.
    /// Release builds don't, so a stray variable can't point the app's Pause at
    /// a file the server never reads.
    public static func standard() -> SettingsStore {
        #if DEBUG
            if let override = ProcessInfo.processInfo.environment["BRIDGE_MAIL_MCP_HOME"],
                !override.isEmpty
            {
                return SettingsStore(folder: (override as NSString).expandingTildeInPath)
            }
        #endif
        return SettingsStore(folder: defaultFolder)
    }

    /// The data folder the server uses unless `BRIDGE_MAIL_MCP_HOME` says otherwise.
    public static var defaultFolder: String {
        UserHome.path + "/Library/Application Support/BridgeMailMCP"
    }

    /// The settings file's path.
    public var settingsPath: String { folder + "/settings.json" }

    private static func reason(_ code: Int32) -> String {
        String(cString: strerror(code))
    }

    // MARK: Reading

    /// Read and check the settings, as the server does before every tool call.
    public func load() -> LoadedSettings {
        // Non-blocking, so a FIFO planted at the path can't hang the app.
        let fd = open(settingsPath, O_RDONLY | O_CLOEXEC | O_NONBLOCK)
        return read(fd)
    }

    /// Read settings.json from an opened folder.
    private func load(in folderFD: Int32) -> LoadedSettings {
        read(openat(folderFD, "settings.json", O_RDONLY | O_CLOEXEC | O_NONBLOCK))
    }

    /// Read and check what `fd` points at, closing it. A negative `fd` reports `errno`.
    private func read(_ fd: Int32) -> LoadedSettings {
        if fd < 0 {
            if errno == ENOENT { return .missing }
            return unreadable(errno)
        }
        defer { close(fd) }
        var bytes: [UInt8] = []
        var buffer = [UInt8](repeating: 0, count: 16 * 1024)
        while bytes.count <= SettingsFile.maxBytes {
            let wanted = min(buffer.count, SettingsFile.maxBytes + 1 - bytes.count)
            let count = buffer.withUnsafeMutableBytes { Darwin.read(fd, $0.baseAddress, wanted) }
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
    ///
    /// Everything after the folder check goes through one descriptor for the
    /// folder, so swapping the folder for a link part way through can't
    /// redirect the write.
    ///
    /// Change only what the user changed, on the settings `change` is given.
    /// Assigning a whole `Settings` kept from earlier would undo anything
    /// another writer saved since, such as `bridge-mail-mcp pause`. Don't skip
    /// a save because two `Settings` are `==`: Swift compares text by
    /// canonical equivalence, and the file and the server compare code points.
    ///
    /// With `creating`, a missing file (and data folder) is made first, from
    /// the defaults a new install gets: read-only, as `bridge-mail-mcp setup`
    /// makes it (hard rule 6). Only the Setup tab's Save does this.
    @discardableResult
    public func update(
        timeout: Double = 5, creating: Bool = false, _ change: (inout Settings) throws -> Void
    ) throws -> Settings {
        let folderFD = try openFolder(creating: creating)
        defer { close(folderFD) }
        // Refuse before creating the lock file, so a folder without settings gains nothing.
        if !creating, case .missing = load(in: folderFD) { throw SettingsWriteError.notSetUp }
        let lock = try openLockFile(in: folderFD)
        defer { close(lock) }  // closing the descriptor releases the lock
        try acquire(lock, timeout: timeout)

        let current: Settings
        switch load(in: folderFD) {
        case .missing:
            guard creating else { throw SettingsWriteError.notSetUp }
            current = Settings()
        case .invalid(let problem): throw SettingsWriteError.fileHasProblem(problem)
        case .valid(let settings): current = settings
        }
        var updated = current
        try change(&updated)
        let bytes = SettingsFile.encode(updated)
        // Check exactly the bytes about to be written, with the reading rules,
        // and that they read back as the settings asked for.
        let saved: Settings
        switch SettingsFile.decode(bytes) {
        case .valid(let settings): saved = settings
        case .invalid(let problem): throw SettingsWriteError.wouldBeInvalid(problem)
        case .missing:
            throw SettingsWriteError.couldNotSave("the new settings couldn't be read back")
        }
        guard SettingsFile.encode(saved) == bytes else {
            throw SettingsWriteError.couldNotSave("the new settings couldn't be read back")
        }
        try write(bytes, in: folderFD)
        return saved
    }

    /// Open the folder, which must be a real folder, not a link, owned by this
    /// user. If others can change it, it is made private (0700), as the server's
    /// own folder check does, rather than refused: refusing would leave Pause
    /// unusable while the server keeps running. A missing folder means setup
    /// hasn't run.
    private func openFolder(creating: Bool = false) throws -> Int32 {
        // The folders holding it (Application Support) are the system's.
        if creating, mkdir(folder, 0o700) != 0, errno != EEXIST {
            throw SettingsWriteError.couldNotSave(Self.reason(errno))
        }
        let fd = open(folder, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        if fd < 0 {
            switch errno {
            case ENOENT: throw SettingsWriteError.notSetUp
            case ELOOP, ENOTDIR:
                throw SettingsWriteError.unsafeFolder("it is a link or not a folder")
            default: throw SettingsWriteError.couldNotSave(Self.reason(errno))
            }
        }
        var info = stat()
        let problem: String?
        if fstat(fd, &info) != 0 {
            problem = Self.reason(errno)
        } else if info.st_uid != getuid() {
            problem = "it belongs to another user"
        } else if info.st_mode & 0o777 != 0o700 && fchmod(fd, 0o700) != 0 {
            problem = "it couldn't be made private (\(Self.reason(errno)))"
        } else {
            problem = nil
        }
        if let problem {
            close(fd)
            throw SettingsWriteError.unsafeFolder(problem)
        }
        return fd
    }

    private func openLockFile(in folderFD: Int32) throws -> Int32 {
        let flags = O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK
        var fd = openat(folderFD, ".settings.lock", flags, 0o600)
        // When two writers create the lock file at the same moment, macOS can
        // fail one of them with ENOENT. The file exists by then, so try again.
        var tries = 0
        while fd < 0 && errno == ENOENT && tries < 20 {
            tries += 1
            usleep(1_000)
            fd = openat(folderFD, ".settings.lock", flags, 0o600)
        }
        if fd < 0 {
            if errno == ELOOP { throw SettingsWriteError.unsafeFolder("its lock file is a link") }
            throw SettingsWriteError.couldNotSave(Self.reason(errno))
        }
        var info = stat()
        if fstat(fd, &info) != 0 || info.st_mode & S_IFMT != S_IFREG || info.st_uid != getuid()
            || info.st_nlink > 1
        {
            close(fd)
            throw SettingsWriteError.unsafeFolder("its lock file isn't a plain file of yours")
        }
        return fd
    }

    private func acquire(_ fd: Int32, timeout: Double) throws {
        // A monotonic clock, so changing the time can't stretch or cut the wait.
        let clock = ContinuousClock()
        let deadline = clock.now.advanced(by: .milliseconds(Int(timeout * 1000)))
        while flock(fd, LOCK_EX | LOCK_NB) != 0 {
            guard errno == EWOULDBLOCK || errno == EINTR else {
                throw SettingsWriteError.couldNotSave(Self.reason(errno))
            }
            if clock.now >= deadline { throw SettingsWriteError.busy }
            usleep(50_000)
        }
    }

    /// Write to a new private file in the folder, flush it to disk, then
    /// rename it over settings.json, so readers see the old file or the new one.
    private func write(_ bytes: [UInt8], in folderFD: Int32) throws {
        var fd: Int32 = -1
        var tempName = ""
        for _ in 0..<100 {
            tempName = ".settings.\(UInt64.random(in: 0...UInt64.max)).tmp"
            fd = openat(
                folderFD, tempName, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
            if fd >= 0 || errno != EEXIST { break }
        }
        if fd < 0 { throw SettingsWriteError.couldNotSave(Self.reason(errno)) }
        var done = false
        defer {
            if !done { unlinkat(folderFD, tempName, 0) }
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
        if renameat(folderFD, tempName, folderFD, "settings.json") != 0 {
            throw SettingsWriteError.couldNotSave(Self.reason(errno))
        }
        done = true
    }
}
