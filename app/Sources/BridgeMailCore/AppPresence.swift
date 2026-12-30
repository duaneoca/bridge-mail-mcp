import Darwin
import Foundation

/// Holds an exclusive lock on `app.lock` in the data folder for as long as
/// the app runs (decisions/0032-tools-need-the-app.md).
///
/// The server's tools refuse while nobody holds it. macOS drops the lock when
/// the app quits or crashes, so the app never has to release it.
public final class AppPresence: @unchecked Sendable {
    /// Why the lock couldn't be taken, other than another copy holding it.
    public enum Failure: Error, Sendable, Equatable {
        /// The data folder couldn't be made, or the file couldn't be opened.
        case cantOpen(Int32)
        /// Something other than a private file of this user's is at the path.
        case unsafe

        /// What to tell the user.
        public var message: String {
            switch self {
            case .cantOpen(let code):
                return
                    "app.lock in the data folder couldn't be opened: \(String(cString: strerror(code)))."
            case .unsafe:
                return "app.lock in the data folder isn't a file this app made. "
                    + "Move it to the Desktop, then quit the app and open it again."
            }
        }
    }

    /// The data folder.
    public let folder: String
    /// The lock file.
    public var path: String { folder + "/app.lock" }

    private let lock = NSLock()
    private var descriptor: Int32 = -1

    /// The lock for the given data folder.
    public init(folder: String) {
        self.folder = folder
    }

    /// Whether this app holds a lock. `take` checks that it is still on the
    /// file at `path`.
    public var isHeld: Bool { lock.withLock { descriptor >= 0 } }

    /// Take the lock if nobody holds it. True if this app holds it now, false
    /// if another program does, such as another copy of the app. Never waits.
    public func take() throws(Failure) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if descriptor >= 0 {
            if holdsTheFileAtPath() { return true }
            // Removed or replaced while the app ran: the server can't see
            // this lock any more, so take the one at the path.
            close(descriptor)
            descriptor = -1
        }
        try makeFolder()
        let fd = open(path, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK, 0o600)
        guard fd >= 0 else {
            let code = Darwin.errno
            throw code == ELOOP || code == EISDIR ? .unsafe : .cantOpen(code)
        }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_uid == getuid(),
            info.st_nlink == 1
        else {
            close(fd)
            throw .unsafe
        }
        if info.st_mode & 0o777 != 0o600 { fchmod(fd, 0o600) }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
            close(fd)
            return false
        }
        descriptor = fd
        return true
    }

    /// Whether the held descriptor is still the file at `path`.
    private func holdsTheFileAtPath() -> Bool {
        var held = stat()
        var atPath = stat()
        guard fstat(descriptor, &held) == 0, lstat(path, &atPath) == 0 else { return false }
        return held.st_dev == atPath.st_dev && held.st_ino == atPath.st_ino
    }

    /// Give the lock up, as quitting does. For tests.
    func release() {
        lock.withLock {
            if descriptor >= 0 { close(descriptor) }
            descriptor = -1
        }
    }

    deinit {
        if descriptor >= 0 { close(descriptor) }
    }

    /// The data folder, made private if it isn't there yet. An existing one
    /// is left as it is: the settings store checks it.
    private func makeFolder() throws(Failure) {
        guard !FileManager.default.fileExists(atPath: folder) else { return }
        do {
            try FileManager.default.createDirectory(
                atPath: folder, withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700])
        } catch {
            throw .cantOpen(ENOENT)
        }
    }
}
