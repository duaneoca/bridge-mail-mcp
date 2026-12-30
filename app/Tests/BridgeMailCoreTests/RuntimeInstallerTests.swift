import CryptoKit
import Darwin
import Foundation
import Testing

@testable import BridgeMailCore

/// A small runtime like the one `build-runtime.sh` makes, with a manifest
/// that matches it.
struct FakeRuntime {
    let folder: TempFolder
    let version: String
    let build: String

    init(version: String = "0.4.0", build: String = "7") throws {
        folder = try TempFolder()
        self.version = version
        self.build = build
        try write()
    }

    var path: String { folder.path + "/runtime" }

    private func write() throws {
        let manager = FileManager.default
        try manager.createDirectory(
            atPath: path + "/bin", withIntermediateDirectories: true)
        try manager.createDirectory(atPath: path + "/lib", withIntermediateDirectories: true)
        try Data("python \(version)\n".utf8).write(
            to: URL(fileURLWithPath: path + "/bin/python3.13"))
        chmod(path + "/bin/python3.13", 0o755)
        symlink("python3.13", path + "/bin/python3")
        try Data("library\n".utf8).write(to: URL(fileURLWithPath: path + "/lib/libpython.dylib"))
        try writeManifest()
    }

    func writeManifest(files: [String: String]? = nil, version: String? = nil) throws {
        let listed =
            files ?? [
                "bin/python3.13": Self.hash("python \(self.version)\n"),
                "bin/python3": "link:python3.13",
                "lib/libpython.dylib": Self.hash("library\n"),
            ]
        let document: [String: Any] = [
            "version": version ?? self.version, "build": build, "python": "3.13.11",
            "uv": "0.14.0", "files": listed,
        ]
        let data = try JSONSerialization.data(withJSONObject: document)
        try data.write(to: URL(fileURLWithPath: path + "/runtime.json"))
    }

    static func hash(_ text: String) -> String {
        SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }
}

/// Programs the installer runs, recorded. `--version` answers with the
/// version in the copied python3.13, as the real server would.
final class FakePrograms: @unchecked Sendable {
    private let lock = NSLock()
    private var _calls: [(String, [String])] = []
    var versionStatus: Int32 = 0
    var registerStatus: Int32 = 0
    var cannotRun = false

    var calls: [(String, [String])] { lock.withLock { _calls } }

    func run(_ program: String, _ arguments: [String], _ seconds: TimeInterval) throws
        -> RemoteService.Output
    {
        try lock.withLock {
            _calls.append((program, arguments))
            if cannotRun { throw RemoteServiceError.couldNotRun("NSError") }
            if arguments.last == "--version" {
                let real = (program as NSString).deletingLastPathComponent + "/python3.13"
                let text = (try? String(contentsOfFile: real, encoding: .utf8)) ?? ""
                let version = text.replacingOccurrences(of: "python ", with: "")
                return RemoteService.Output(
                    status: versionStatus, text: "bridge-mail-mcp \(version)")
            }
            return RemoteService.Output(
                status: registerStatus, text: registerStatus == 0 ? "" : "Couldn't register\n")
        }
    }
}

struct RuntimeInstallerTests {
    let data: TempFolder
    let programs = FakePrograms()

    init() throws {
        data = try TempFolder()
    }

    var root: String { data.path + "/runtime" }

    func installer(_ runtime: FakeRuntime) -> RuntimeInstaller {
        let programs = programs
        return RuntimeInstaller(
            bundled: runtime.path, root: root, run: { try programs.run($0, $1, $2) })
    }

    func link(_ name: String) -> String? {
        try? FileManager.default.destinationOfSymbolicLink(atPath: root + "/" + name)
    }

    func versions() -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: root + "/versions")) ?? []).sorted()
    }

    func mode(_ path: String) -> mode_t {
        var info = stat()
        lstat(path, &info)
        return info.st_mode & 0o777
    }

    @Test func aBuildWithoutARuntimeDoesNothing() throws {
        let missing = RuntimeInstaller(bundled: data.path + "/none", root: root)
        #expect(try missing.install() == .notBundled)
        #expect(!FileManager.default.fileExists(atPath: root))
    }

    @Test func installsIntoPrivateFoldersAndPointsCurrentAtIt() throws {
        let runtime = try FakeRuntime()
        #expect(try installer(runtime).install() == .installed("0.4.0-7"))
        #expect(link("current") == "versions/0.4.0-7")
        #expect(link("previous") == nil)
        #expect(versions() == ["0.4.0-7"])
        #expect(mode(root) == 0o700)
        #expect(mode(root + "/versions") == 0o700)
        let version = programs.calls.first
        #expect(version?.0.hasSuffix("/bin/python3") == true)
        #expect(version?.1 == ["-I", "-B", "-m", "bridge_mail_mcp", "--version"])
        // The runtime is tested in its partial copy, not in place.
        #expect(version?.0.contains(".partial-") == true)
        #expect(installer(runtime).python == root + "/current/bin/python3")
        #expect(installer(runtime).remoteRefreshPending)
    }

    @Test func aNewMacGetsAPrivateDataFolder() throws {
        let runtime = try FakeRuntime()
        let programs = programs
        let fresh = data.path + "/BridgeMailMCP"
        let installer = RuntimeInstaller(
            bundled: runtime.path, root: fresh + "/runtime", run: { try programs.run($0, $1, $2) })
        #expect(try installer.install() == .installed("0.4.0-7"))
        #expect(mode(fresh) == 0o700)
    }

    @Test func theSameRuntimeIsNotCopiedTwice() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        let before = programs.calls.count
        #expect(try installer(runtime).install() == .upToDate("0.4.0-7"))
        #expect(programs.calls.count == before)
    }

    @Test func anUpdateKeepsThePreviousVersion() throws {
        let old = try FakeRuntime(version: "0.4.0", build: "7")
        _ = try installer(old).install()
        let new = try FakeRuntime(version: "0.4.1", build: "8")
        #expect(try installer(new).install() == .installed("0.4.1-8"))
        #expect(link("current") == "versions/0.4.1-8")
        #expect(link("previous") == "versions/0.4.0-7")
        #expect(versions() == ["0.4.0-7", "0.4.1-8"])
    }

    @Test func olderVersionsGoUnlessAServerStillRunsThem() throws {
        for (version, build) in [("0.4.0", "7"), ("0.4.1", "8"), ("0.4.2", "9")] {
            let runtime = try FakeRuntime(version: version, build: build)
            _ = try installer(runtime).install(keep: ["0.4.0"])
        }
        #expect(versions() == ["0.4.0-7", "0.4.1-8", "0.4.2-9"])
        let last = try FakeRuntime(version: "0.4.3", build: "10")
        _ = try installer(last).install()
        // 0.4.0 has no server left; 0.4.1 isn't previous any more.
        #expect(versions() == ["0.4.2-9", "0.4.3-10"])
    }

    @Test func anOlderAppLeavesANewerRuntimeAlone() throws {
        let newer = try FakeRuntime(version: "0.5.0", build: "12")
        _ = try installer(newer).install()
        let older = try FakeRuntime(version: "0.4.0", build: "7")
        #expect(try installer(older).install() == .keptNewer("0.5.0-12"))
        #expect(link("current") == "versions/0.5.0-12")
        // Compared as numbers: 0.10.0 is newer than 0.9.0.
        let ten = try FakeRuntime(version: "0.10.0", build: "20")
        _ = try installer(ten).install()
        #expect(link("current") == "versions/0.10.0-20")
    }

    @Test func aChangedFileIsRefusedAndCurrentStays() throws {
        let old = try FakeRuntime(version: "0.4.0", build: "7")
        _ = try installer(old).install()
        let new = try FakeRuntime(version: "0.4.1", build: "8")
        try Data("changed\n".utf8).write(
            to: URL(fileURLWithPath: new.path + "/lib/libpython.dylib"))
        #expect(
            throws: RuntimeInstallError.checkFailed(
                "lib/libpython.dylib doesn't match runtime.json")
        ) {
            try installer(new).install()
        }
        #expect(link("current") == "versions/0.4.0-7")
        #expect(versions() == ["0.4.0-7"])
    }

    @Test func anExtraOrMissingFileIsRefused() throws {
        let extra = try FakeRuntime()
        try Data("x".utf8).write(to: URL(fileURLWithPath: extra.path + "/lib/sitecustomize.py"))
        #expect(
            throws: RuntimeInstallError.checkFailed(
                "lib/sitecustomize.py doesn't match runtime.json")
        ) {
            try installer(extra).install()
        }
        let missing = try FakeRuntime()
        try FileManager.default.removeItem(atPath: missing.path + "/lib/libpython.dylib")
        #expect(
            throws: RuntimeInstallError.checkFailed(
                "lib/libpython.dylib doesn't match runtime.json")
        ) {
            try installer(missing).install()
        }
        #expect(link("current") == nil)
        #expect(versions().isEmpty)
    }

    @Test func linksOutOfTheRuntimeAndWritableFilesAreRefused() throws {
        let outward = try FakeRuntime()
        symlink("/usr/bin/python3", outward.path + "/bin/other")
        #expect(throws: RuntimeInstallError.checkFailed("bin/other points outside the runtime")) {
            try installer(outward).install()
        }
        let upward = try FakeRuntime()
        symlink("../../x", upward.path + "/bin/other")
        #expect(throws: RuntimeInstallError.checkFailed("bin/other points outside the runtime")) {
            try installer(upward).install()
        }
        let writable = try FakeRuntime()
        chmod(writable.path + "/lib/libpython.dylib", 0o666)
        #expect(
            throws: RuntimeInstallError.checkFailed(
                "lib/libpython.dylib can be changed by other users, or is setuid")
        ) {
            try installer(writable).install()
        }
    }

    @Test func aServerThatDoesntStartIsRefused() throws {
        let runtime = try FakeRuntime()
        programs.versionStatus = 1
        #expect(throws: RuntimeInstallError.self) { try installer(runtime).install() }
        #expect(link("current") == nil)
        #expect(versions().isEmpty)
        programs.versionStatus = 0
        programs.cannotRun = true
        #expect(throws: RuntimeInstallError.testFailed("it couldn't be run (NSError)")) {
            try installer(runtime).install()
        }
    }

    @Test func aServerReportingAnotherVersionIsRefused() throws {
        let runtime = try FakeRuntime()
        try runtime.writeManifest(version: "0.4.9")
        // The manifest's files still match; only the version differs.
        #expect(throws: RuntimeInstallError.testFailed("it said: bridge-mail-mcp 0.4.0")) {
            try installer(runtime).install()
        }
    }

    @Test func manifestsThatCouldEscapeAreRefused() throws {
        for (version, build) in [
            ("../../x", "1"), ("0.4.0", "1/../.."), ("0.4", "1"), ("0.4.0", ""),
        ] {
            let runtime = try FakeRuntime()
            let document: [String: Any] = [
                "version": version, "build": build, "files": ["a": "b"],
            ]
            try JSONSerialization.data(withJSONObject: document).write(
                to: URL(fileURLWithPath: runtime.path + "/runtime.json"))
            #expect(
                throws: RuntimeInstallError.badManifest("its version or build isn't plain numbers")
            ) {
                try installer(runtime).install()
            }
        }
        let outside = try FakeRuntime()
        try outside.writeManifest(files: ["../x": "a"])
        #expect(throws: RuntimeInstallError.badManifest("it names a file outside the runtime")) {
            try installer(outside).install()
        }
        #expect(!FileManager.default.fileExists(atPath: root + "/current"))
    }

    @Test func aCurrentThatIsntALinkIsLeftAlone() throws {
        let runtime = try FakeRuntime()
        try FileManager.default.createDirectory(
            atPath: root + "/current", withIntermediateDirectories: true)
        #expect(throws: RuntimeInstallError.notOurs(root + "/current")) {
            try installer(runtime).install()
        }
        try FileManager.default.removeItem(atPath: root + "/current")
        symlink("/usr", root + "/current")
        #expect(throws: RuntimeInstallError.notOurs(root + "/current")) {
            try installer(runtime).install()
        }
    }

    @Test func aRootThatIsALinkIsRefused() throws {
        let elsewhere = try TempFolder()
        symlink(elsewhere.path, root)
        let runtime = try FakeRuntime()
        #expect(throws: RuntimeInstallError.notOurs(root)) {
            try installer(runtime).install()
        }
    }

    @Test func twoAppsOpeningAtOnceTakeTurns() async throws {
        let runtime = try FakeRuntime()
        let first = installer(runtime)
        let second = installer(runtime)
        async let one = Task.detached { try first.install() }.value
        async let two = Task.detached { try second.install() }.value
        let outcomes = [try await one, try await two]
        #expect(outcomes.contains(.installed("0.4.0-7")))
        #expect(outcomes.contains(.upToDate("0.4.0-7")))
        #expect(versions() == ["0.4.0-7"])
        #expect(link("current") == "versions/0.4.0-7")
    }

    @Test func leftoversFromAStoppedCopyAreRemoved() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        let partial = root + "/versions/.0.4.1-8.partial-ABC"
        try FileManager.default.createDirectory(atPath: partial, withIntermediateDirectories: true)
        #expect(try installer(runtime).install() == .upToDate("0.4.0-7"))
        #expect(versions() == ["0.4.0-7"])
    }

    @Test func aChangedInstalledCopyIsReplaced() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        // Someone changed runtime.json in the installed copy.
        try Data("{}".utf8).write(
            to: URL(fileURLWithPath: root + "/versions/0.4.0-7/runtime.json"))
        #expect(try installer(runtime).install() == .installed("0.4.0-7"))
        #expect(
            try RuntimeManifest.read(root + "/versions/0.4.0-7/runtime.json").version == "0.4.0")
    }

    @Test func theQuarantineFlagIsRemovedFromTheCopy() throws {
        let runtime = try FakeRuntime()
        let file = runtime.path + "/lib/libpython.dylib"
        let flag = "0081;00000000;Safari;"
        #expect(setxattr(file, "com.apple.quarantine", flag, flag.utf8.count, 0, 0) == 0)
        _ = try installer(runtime).install()
        let copied = root + "/versions/0.4.0-7/lib/libpython.dylib"
        #expect(getxattr(copied, "com.apple.quarantine", nil, 0, 0, 0) < 0)
    }

    // MARK: Remote server

    @Test func remoteRefreshRegistersFromCurrentAndRestartsALoadedServer() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        let registration = try Registration(fake: FakeLaunchctl(loaded: true, running: true))
        let result = try installer(runtime).refreshRemote(service: registration.service)
        #expect(result == .refreshed(restarted: true))
        let register = programs.calls.last
        #expect(register?.0 == root + "/current/bin/python3")
        #expect(register?.1 == ["-I", "-B", "-m", "bridge_mail_mcp", "remote", "register"])
        #expect(registration.fake.actions == ["print", "bootout", "print", "print", "bootstrap"])
        #expect(!installer(runtime).remoteRefreshPending)
        #expect(try installer(runtime).refreshRemote(service: registration.service) == .nothingToDo)
    }

    @Test func remoteRefreshOnlyRegistersAServerThatIsntLoaded() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        let registration = try Registration()
        #expect(
            try installer(runtime).refreshRemote(service: registration.service)
                == .refreshed(restarted: false))
        #expect(registration.fake.actions == ["print"])
    }

    @Test func remoteRefreshWithNothingRegisteredClearsTheMarker() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        let registration = try Registration(registered: false)
        #expect(try installer(runtime).refreshRemote(service: registration.service) == .nothingToDo)
        #expect(!installer(runtime).remoteRefreshPending)
        #expect(programs.calls.count == 1)  // only the version test
    }

    @Test func remoteRefreshLeavesAnotherDataFolderAlone() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        let fake = FakeLaunchctl(loaded: true, running: true)
        fake.dataFolder = "/Users/someone/elsewhere"
        let registration = try Registration(fake: fake)
        #expect(try installer(runtime).refreshRemote(service: registration.service) == .otherFolder)
        #expect(installer(runtime).remoteRefreshPending)
        #expect(programs.calls.count == 1)
    }

    @Test func remoteRefreshLeavesAStoppedServiceWithItsOwnFolderAlone() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        let registration = try Registration()
        let plist: [String: Any] = [
            "Label": RemoteService.label,
            "EnvironmentVariables": ["BRIDGE_MAIL_MCP_HOME": "/Users/someone/elsewhere"],
        ]
        try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
            .write(to: URL(fileURLWithPath: registration.plist))
        #expect(registration.service.plistSetsDataFolder)
        #expect(try installer(runtime).refreshRemote(service: registration.service) == .otherFolder)
        #expect(programs.calls.count == 1)
        // A plist without one, or one that can't be read, doesn't count.
        try Data("not a plist".utf8).write(to: URL(fileURLWithPath: registration.plist))
        #expect(!registration.service.plistSetsDataFolder)
    }

    @Test func remoteRefreshRunsNothingWithoutACurrentLink() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        unlink(root + "/current")
        let registration = try Registration(fake: FakeLaunchctl(loaded: true, running: true))
        #expect(try installer(runtime).refreshRemote(service: registration.service) == .nothingToDo)
        #expect(programs.calls.count == 1)
        #expect(registration.fake.actions.isEmpty)
    }

    @Test func aFailedRegisterKeepsTheMarkerForNextTime() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        programs.registerStatus = 1
        let registration = try Registration(fake: FakeLaunchctl(loaded: true, running: true))
        #expect(throws: RuntimeInstallError.remoteFailed("Couldn't register")) {
            try installer(runtime).refreshRemote(service: registration.service)
        }
        #expect(installer(runtime).remoteRefreshPending)
        #expect(registration.fake.actions == ["print"])
    }

    @Test func releasesCompareAsNumbers() {
        let a = RuntimeManifest.Release(folderName: "0.9.0-5")!
        let b = RuntimeManifest.Release(folderName: "0.10.0-1")!
        let c = RuntimeManifest.Release(folderName: "0.10.0-2")!
        #expect(a < b && b < c)
        for bad in [
            "0.4.0", "0.4.0-", "0.4.0-1-2", "a.b.c-1", "0.4.0-١", "../0.4.0-1", "1234567.0.0-1",
        ] {
            #expect(RuntimeManifest.Release(folderName: bad) == nil)
        }
    }
}

@MainActor
struct RuntimeInstallInAppTests {
    @Test func theModelPutsTheServerInPlaceAndRefreshesTheRemoteServer() async throws {
        let data = try TempFolder()
        let runtime = try FakeRuntime()
        let programs = FakePrograms()
        let registration = try Registration(fake: FakeLaunchctl(loaded: true, running: true))
        let installer = RuntimeInstaller(
            bundled: runtime.path, root: data.path + "/runtime",
            run: { try programs.run($0, $1, $2) })
        let model = AppModel(
            reader: ActivityReader(path: data.path + "/activity.db"), store: data.store,
            service: registration.service, installer: installer, defaultFolder: data.path,
            clock: { StatusModelTests.now })
        await model.installRuntime()
        #expect(model.runtime == nil)
        #expect(!model.status.lines.contains { $0.kind == .server })
        #expect(
            try FileManager.default.destinationOfSymbolicLink(
                atPath: data.path + "/runtime/current")
                == "versions/0.4.0-7")
        #expect(programs.calls.map(\.1.last) == ["--version", "register"])
        #expect(registration.fake.actions.last == "bootstrap")
        #expect(model.remoteStartedAt == StatusModelTests.now)
        // Once per launch.
        await model.installRuntime()
        #expect(programs.calls.count == 2)
    }

    @Test func aFailureShowsAProblemLine() async throws {
        let data = try TempFolder()
        let runtime = try FakeRuntime()
        let programs = FakePrograms()
        programs.versionStatus = 1
        let installer = RuntimeInstaller(
            bundled: runtime.path, root: data.path + "/runtime",
            run: { try programs.run($0, $1, $2) })
        let model = AppModel(
            reader: ActivityReader(path: data.path + "/activity.db"), store: data.store,
            service: try Registration(registered: false).service, installer: installer,
            clock: { StatusModelTests.now })
        await model.installRuntime()
        let line = model.status.lines.first { $0.kind == .server }
        #expect(line?.level == .problem)
        #expect(line?.text == "The server couldn't be put in place")
        #expect(model.status.level == .problem)
    }

    @Test func anotherDataFolderNeverRegistersTheRemoteServer() async throws {
        let data = try TempFolder()
        let runtime = try FakeRuntime()
        let programs = FakePrograms()
        let registration = try Registration(fake: FakeLaunchctl(loaded: true, running: true))
        let installer = RuntimeInstaller(
            bundled: runtime.path, root: data.path + "/runtime",
            run: { try programs.run($0, $1, $2) })
        let model = AppModel(
            reader: ActivityReader(path: data.path + "/activity.db"), store: data.store,
            service: registration.service, installer: installer, defaultFolder: "/elsewhere",
            clock: { StatusModelTests.now })
        await model.installRuntime()
        #expect(programs.calls.map(\.1.last) == ["--version"])
        #expect(registration.fake.actions.isEmpty)
        #expect(installer.remoteRefreshPending)
    }

    @Test func theRemoteLinesSayWhatHappened() {
        #expect(RuntimeStatus.installing.line.level == .notice)
        #expect(RuntimeStatus.remoteFailed("x").line.level == .problem)
        #expect(RuntimeStatus.remoteOtherFolder.line.level == .notice)
    }
}

extension RuntimeInstallerTests {
    @Test func registeringRunsTheServersOwnRegisterFromCurrent() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        try installer(runtime).registerRemote(fresh: false)
        let arguments = programs.calls.filter { $0.0.hasSuffix("/current/bin/python3") }.map(\.1)
        #expect(arguments == [["-I", "-B", "-m", "bridge_mail_mcp", "remote", "register"]])
    }

    @Test func registeringFreshUnregistersFirst() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        try installer(runtime).registerRemote(fresh: true)
        let actions = programs.calls.filter { $0.0.hasSuffix("/current/bin/python3") }
            .compactMap(\.1.last)
        #expect(actions == ["unregister", "register"])
    }

    @Test func registeringNeedsTheServerInPlace() throws {
        let runtime = try FakeRuntime()
        #expect(throws: RuntimeInstallError.notInstalled) {
            try installer(runtime).registerRemote(fresh: false)
        }
        #expect(programs.calls.isEmpty)
    }

    @Test func aRegisterThatFailsSaysWhy() throws {
        let runtime = try FakeRuntime()
        _ = try installer(runtime).install()
        programs.registerStatus = 1
        #expect(throws: RuntimeInstallError.remoteFailed("Couldn't register")) {
            try installer(runtime).registerRemote(fresh: false)
        }
    }

    @MainActor
    @Test func theModelRegistersOnlyForTheDefaultFolder() async throws {
        let runtime = try FakeRuntime()
        let installer = installer(runtime)
        _ = try installer.install()
        let other = AppModel(
            reader: ActivityReader(path: data.path + "/activity.db"), store: data.store,
            installer: installer, defaultFolder: data.path + "/elsewhere")
        #expect(!other.canRegisterRemote)
        let model = AppModel(
            reader: ActivityReader(path: data.path + "/activity.db"), store: data.store,
            installer: installer, defaultFolder: data.path)
        #expect(model.canRegisterRemote)
        #expect(await model.registerRemote(fresh: false) == nil)
        programs.registerStatus = 1
        #expect(
            await model.registerRemote(fresh: false)
                == "The remote server couldn't be registered with macOS: Couldn't register")
    }
}
