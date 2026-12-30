import Darwin
import Foundation
import Testing

@testable import BridgeMailCore

struct AppPresenceTests {
    /// Whether another open of `path` can take a shared lock, as the server asks.
    static func free(_ path: String) -> Bool {
        let fd = open(path, O_RDONLY | O_NOFOLLOW)
        guard fd >= 0 else { return true }
        defer { close(fd) }
        guard flock(fd, LOCK_SH | LOCK_NB) == 0 else { return false }
        flock(fd, LOCK_UN)
        return true
    }

    @Test func takingMakesAPrivateLockThatIsHeld() throws {
        let folder = try TempFolder()
        let presence = AppPresence(folder: folder.path)
        #expect(!presence.isHeld)
        #expect(try presence.take())
        #expect(presence.isHeld)
        #expect(try presence.take())  // again: still held
        var info = stat()
        #expect(stat(presence.path, &info) == 0)
        #expect(info.st_mode & 0o777 == 0o600)
        #expect(!Self.free(presence.path))
        presence.release()
        #expect(Self.free(presence.path))
    }

    @Test func aSecondCopyWaitsForTheFirstToQuit() throws {
        let folder = try TempFolder()
        let first = AppPresence(folder: folder.path)
        let second = AppPresence(folder: folder.path)
        #expect(try first.take())
        #expect(try !second.take())
        #expect(!second.isHeld)
        first.release()
        #expect(try second.take())
    }

    @Test func aLockFileRemovedWhileHeldIsTakenAgain() throws {
        let folder = try TempFolder()
        let presence = AppPresence(folder: folder.path)
        #expect(try presence.take())
        #expect(unlink(presence.path) == 0)
        #expect(Self.free(presence.path))  // the server sees no app
        #expect(try presence.take())
        #expect(!Self.free(presence.path))
    }

    @Test func aLockFileReplacedWhileHeldIsTakenAgain() throws {
        let folder = try TempFolder()
        let presence = AppPresence(folder: folder.path)
        #expect(try presence.take())
        let spare = folder.path + "/spare"
        #expect(FileManager.default.createFile(atPath: spare, contents: nil))
        #expect(rename(spare, presence.path) == 0)
        #expect(Self.free(presence.path))
        #expect(try presence.take())
        #expect(!Self.free(presence.path))
    }

    @Test func aMissingDataFolderIsMadePrivate() throws {
        let folder = try TempFolder()
        let data = folder.path + "/new/BridgeMailMCP"
        #expect(try AppPresence(folder: data).take())
        var info = stat()
        #expect(stat(data, &info) == 0)
        #expect(info.st_mode & 0o777 == 0o700)
    }

    @Test func aLooseFileIsTightened() throws {
        let folder = try TempFolder()
        let presence = AppPresence(folder: folder.path)
        #expect(FileManager.default.createFile(atPath: presence.path, contents: nil))
        chmod(presence.path, 0o644)
        #expect(try presence.take())
        var info = stat()
        #expect(stat(presence.path, &info) == 0)
        #expect(info.st_mode & 0o777 == 0o600)
    }

    @Test(arguments: ["link", "folder", "hard link"])
    func anythingButAPlainFileIsRefused(kind: String) throws {
        let folder = try TempFolder()
        let presence = AppPresence(folder: folder.path)
        let other = folder.path + "/other"
        #expect(FileManager.default.createFile(atPath: other, contents: nil))
        switch kind {
        case "link": #expect(symlink(other, presence.path) == 0)
        case "folder": #expect(mkdir(presence.path, 0o700) == 0)
        default: #expect(link(other, presence.path) == 0)
        }
        #expect(throws: AppPresence.Failure.unsafe) { try presence.take() }
        #expect(!presence.isHeld)
    }

    @Test func aFolderThatCantBeMadeIsReported() throws {
        let folder = try TempFolder()
        try folder.write("not a folder", to: "file")
        let presence = AppPresence(folder: folder.path + "/file/BridgeMailMCP")
        #expect(throws: AppPresence.Failure.self) { try presence.take() }
        #expect(AppPresence.Failure.cantOpen(ENOTDIR).message.contains("couldn't be opened"))
    }
}

@MainActor
struct AppPresenceModelTests {
    @Test func theModelHoldsTheLockOnceItRefreshes() async throws {
        let folder = try TempFolder()
        let presence = AppPresence(folder: folder.path)
        let model = AppModel(
            reader: ActivityReader(path: folder.path + "/activity.db"), store: folder.store,
            presence: presence, clock: { StatusModelTests.now })
        await model.refresh()
        #expect(presence.isHeld)
        #expect(model.presenceFailure == nil)
        #expect(!model.status.lines.contains { $0.text.contains("app.lock") })
    }

    @Test func aLockItCantHoldIsARedLine() async throws {
        let folder = try TempFolder()
        #expect(mkdir(folder.path + "/app.lock", 0o700) == 0)
        let model = AppModel(
            reader: ActivityReader(path: folder.path + "/activity.db"), store: folder.store,
            presence: AppPresence(folder: folder.path), clock: { StatusModelTests.now })
        await model.refresh()
        #expect(model.presenceFailure == .unsafe)
        let line = model.status.lines.first { $0.text.contains("app.lock") }
        #expect(line?.level == .problem)
        #expect(line?.detail?.contains("every tool refuses") == true)
    }
}
