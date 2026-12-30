import CryptoKit
import Darwin
import Foundation

/// Puts the server runtime the app carries in place (decisions/0023).
///
/// The app carries Python, the server's packages, and the server in
/// `Contents/Resources/runtime`, built by `scripts/build-runtime.sh`. This
/// copies it to `runtime/versions/<version>-<build>/` in the data folder,
/// checks the copy, and points `runtime/current` at it in one step. Every
/// program that runs the server uses `runtime/current/bin/python3`, so the
/// path never changes between releases.
///
/// The copy is checked against `runtime.json` before anything uses it: every
/// file's SHA-256, no file missing or extra, no link outside the runtime, and
/// nothing writable by others or setuid. Then its server must report the
/// version the manifest names. Only then does `current` change. If any step
/// fails, the copy is removed and the runtime in use stays as it was.
///
/// The app never runs the server for the user's mail here: it runs only
/// `--version` to test a copy, and `remote register` to point the remote
/// server at `current` (see `refreshRemote`).
public struct RuntimeInstaller: Sendable {
    /// The runtime inside the app.
    public let bundled: String
    /// `<data folder>/runtime`.
    public let root: String
    let run: Runner

    /// Runs a program with arguments, with no shell and an empty
    /// environment, giving up after the given seconds.
    public typealias Runner =
        @Sendable (_ program: String, _ arguments: [String], _ seconds: TimeInterval) throws ->
        RemoteService.Output

    /// How long the copy's server may take to report its version. The first
    /// start after a copy can be slow while macOS checks each signature.
    static let testSeconds: TimeInterval = 60
    /// How long `remote register` may take: it starts Python twice.
    static let registerSeconds: TimeInterval = 60
    /// Written before `current` changes and removed once the remote server
    /// runs from it, so a launch after an interrupted update finishes the job.
    static let markerName = "remote-refresh-pending"
    /// How long to wait for another copy of the app to finish installing.
    static let lockSeconds: TimeInterval = 180

    /// What `install` did.
    public enum Outcome: Sendable, Equatable {
        /// This app carries no runtime: a build from source.
        case notBundled
        /// `current` already held this version and build.
        case upToDate(String)
        /// The runtime was put in place; `current` points at it.
        case installed(String)
        /// `current` holds a newer version than this app carries, from a
        /// newer app. It is left alone.
        case keptNewer(String)
    }

    /// An installer copying `bundled` into `root`. `run` is replaceable for tests.
    public init(
        bundled: String, root: String,
        run: @escaping Runner = RuntimeInstaller.execute
    ) {
        self.bundled = bundled
        self.root = root
        self.run = run
    }

    /// The installer for this app: its own resources, and the data folder
    /// the settings live in.
    public static func standard(dataFolder: String) -> RuntimeInstaller {
        RuntimeInstaller(
            bundled: (Bundle.main.resourcePath ?? "/nonexistent") + "/runtime",
            root: dataFolder + "/runtime")
    }

    /// Run a program with no shell and an empty environment.
    public static func execute(_ program: String, _ arguments: [String], _ seconds: TimeInterval)
        throws -> RemoteService.Output
    {
        try RemoteService.execute(program, arguments, seconds: seconds)
    }

    var versions: String { root + "/versions" }
    var current: String { root + "/current" }
    var previous: String { root + "/previous" }
    var marker: String { root + "/" + Self.markerName }

    /// The Python every program runs the server with.
    public var python: String { current + "/bin/python3" }

    /// Whether an update left the remote server to be pointed at `current`.
    public var remoteRefreshPending: Bool {
        var info = stat()
        return lstat(marker, &info) == 0
    }

    /// Put the bundled runtime in place if `current` doesn't already hold it.
    ///
    /// `keep` holds the versions running servers report: their folders
    /// aren't removed, because a running server still loads files from its
    /// own. Throws `RuntimeInstallError` and leaves `current` as it was if
    /// anything fails.
    public func install(keep: Set<String> = []) throws -> Outcome {
        guard FileManager.default.fileExists(atPath: bundled + "/runtime.json") else {
            return .notBundled
        }
        let manifest = try RuntimeManifest.read(bundled + "/runtime.json")
        // On a new Mac the data folder isn't there yet; the server makes it
        // the same way, readable only by the user. The folders holding it
        // (Application Support) are the system's.
        try Self.makePrivateFolder((root as NSString).deletingLastPathComponent)
        try Self.makePrivateFolder(root)
        try Self.makePrivateFolder(versions)
        // Two copies of the app opening at once take turns, so one's
        // cleanup can't remove the other's copy half way.
        let lock = try takeLock()
        defer { close(lock) }
        let name = manifest.folderName
        let installed = try installedName()
        if let installed, installed == name,
            (try? RuntimeManifest.read(versions + "/" + name + "/runtime.json")) == manifest
        {
            removeLeftovers(keep: keep)
            return .upToDate(name)
        }
        if let installed, let theirs = RuntimeManifest.Release(folderName: installed),
            theirs > manifest.release
        {
            return .keptNewer(installed)
        }
        try put(manifest)
        // Before `current` changes: if the app stops between the two, the
        // next launch still points the remote server at the new version.
        try markRemoteRefresh()
        try point(current, at: name)
        if let installed, installed != name {
            try? point(previous, at: installed)
        }
        removeLeftovers(keep: keep)
        return .installed(name)
    }

    /// Wait for `runtime/install.lock`, held until the returned descriptor
    /// is closed. The runtime folder is private, so only this user's
    /// programs can hold it.
    func takeLock() throws -> Int32 {
        let fd = open(root + "/install.lock", O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw RuntimeInstallError.switchFailed(Self.errno()) }
        // Another copy's install takes seconds; one that holds the lock past
        // the limit is stuck, and waiting forever would hide that.
        var waited: TimeInterval = 0
        while flock(fd, LOCK_EX | LOCK_NB) != 0 {
            let reason = Darwin.errno
            guard reason == EWOULDBLOCK || reason == EINTR, waited < Self.lockSeconds else {
                close(fd)
                throw RuntimeInstallError.busy
            }
            Thread.sleep(forTimeInterval: 0.2)
            waited += 0.2
        }
        return fd
    }

    /// Copy, check, and test the runtime, then give it its folder name.
    private func put(_ manifest: RuntimeManifest) throws {
        let name = manifest.folderName
        let partial = versions + "/.\(name).partial-\(UUID().uuidString)"
        do {
            try FileManager.default.copyItem(atPath: bundled, toPath: partial)
        } catch {
            try? FileManager.default.removeItem(atPath: partial)
            throw RuntimeInstallError.copyFailed(Self.reason(error))
        }
        do {
            try Self.check(partial, against: manifest)
            try test(partial, manifest)
            let target = versions + "/" + name
            // A folder with this name is from a copy that never finished
            // switching, or one that was changed, possibly the one `current`
            // uses. It is set aside and removed only once the new copy has
            // its name, and put back if that fails, so `current` never stays
            // pointing at nothing.
            var info = stat()
            var aside: String?
            if lstat(target, &info) == 0 {
                let moved = versions + "/.\(name).old-\(UUID().uuidString)"
                guard rename(target, moved) == 0 else {
                    throw RuntimeInstallError.switchFailed(Self.errno())
                }
                aside = moved
            }
            guard rename(partial, target) == 0 else {
                let reason = Self.errno()
                if let aside { rename(aside, target) }
                throw RuntimeInstallError.switchFailed(reason)
            }
            if let aside { try? FileManager.default.removeItem(atPath: aside) }
        } catch {
            try? FileManager.default.removeItem(atPath: partial)
            throw error
        }
    }

    /// The copy's server must start and report the manifest's version.
    private func test(_ folder: String, _ manifest: RuntimeManifest) throws {
        let output: RemoteService.Output
        do {
            output = try run(
                folder + "/bin/python3", ["-I", "-B", "-m", "bridge_mail_mcp", "--version"],
                Self.testSeconds)
        } catch let error as RemoteServiceError {
            throw RuntimeInstallError.testFailed(Self.describe(error))
        }
        let said = output.text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard output.status == 0, said == "bridge-mail-mcp \(manifest.version)" else {
            let first = said.split(whereSeparator: \.isNewline).first.map { String($0.prefix(200)) }
            throw RuntimeInstallError.testFailed(
                first.map { "it said: \($0)" } ?? "exit status \(output.status)")
        }
    }

    /// The folder name `current` points at, or nil if there is no `current`.
    func installedName() throws -> String? {
        var info = stat()
        guard lstat(current, &info) == 0 else { return nil }
        guard info.st_mode & S_IFMT == S_IFLNK,
            let target = try? FileManager.default.destinationOfSymbolicLink(atPath: current)
        else {
            throw RuntimeInstallError.notOurs(current)
        }
        let prefix = "versions/"
        guard target.hasPrefix(prefix) else { throw RuntimeInstallError.notOurs(current) }
        let name = String(target.dropFirst(prefix.count))
        guard RuntimeManifest.Release(folderName: name) != nil else {
            throw RuntimeInstallError.notOurs(current)
        }
        return name
    }

    /// Point the link at `path` at `versions/<name>`, replacing it in one step.
    private func point(_ path: String, at name: String) throws {
        let temporary = root + "/.link-\(UUID().uuidString)"
        guard symlink("versions/" + name, temporary) == 0 else {
            throw RuntimeInstallError.switchFailed(Self.errno())
        }
        guard rename(temporary, path) == 0 else {
            let reason = Self.errno()
            unlink(temporary)
            throw RuntimeInstallError.switchFailed(reason)
        }
    }

    /// Remove copies that never finished, and versions nothing uses: not
    /// `current`, not `previous`, and not one a running server reports.
    /// Failures are ignored; the next launch tries again.
    func removeLeftovers(keep: Set<String>) {
        let manager = FileManager.default
        guard let names = try? manager.contentsOfDirectory(atPath: versions) else { return }
        let inUse = [current, previous].compactMap { link -> String? in
            guard let target = try? manager.destinationOfSymbolicLink(atPath: link),
                target.hasPrefix("versions/")
            else { return nil }
            return String(target.dropFirst("versions/".count))
        }
        for name in names {
            if name.hasPrefix(".") {
                try? manager.removeItem(atPath: versions + "/" + name)
                continue
            }
            guard let release = RuntimeManifest.Release(folderName: name) else { continue }
            if inUse.contains(name) || keep.contains(release.version) { continue }
            try? manager.removeItem(atPath: versions + "/" + name)
        }
    }

    // MARK: Remote server

    /// What `refreshRemote` did.
    public enum RemoteRefresh: Sendable, Equatable {
        /// Nothing was waiting, or the remote server isn't registered.
        case nothingToDo
        /// The remote server now runs from `current`; `restarted` says
        /// whether it was running and was restarted.
        case refreshed(restarted: Bool)
        /// The remote server uses another data folder, so the app left it
        /// alone. The marker stays.
        case otherFolder
    }

    /// Mark that the remote server must be pointed at `current`. Done before
    /// `current` changes, so an interrupted update is finished later.
    public func markRemoteRefresh() throws {
        let fd = open(marker, O_WRONLY | O_CREAT | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw RuntimeInstallError.switchFailed(Self.errno()) }
        close(fd)
    }

    /// If an update is waiting and the remote server is registered, register
    /// it again from `current` with the server's own `remote register`, and
    /// restart it if launchd has it loaded. The marker is removed only once
    /// that worked.
    ///
    /// The app's data folder is the default one. A remote server registered
    /// with another (`BRIDGE_MAIL_MCP_HOME`) is left alone, because
    /// registering again from the app would point it at the default.
    public func refreshRemote(service: RemoteService) throws -> RemoteRefresh {
        guard remoteRefreshPending else { return .nothingToDo }
        let lock = try takeLock()
        defer { close(lock) }
        // Another copy of the app may have finished the job while this one waited.
        guard remoteRefreshPending else { return .nothingToDo }
        // Run only what `current` names when it is a link this app made.
        guard try installedName() != nil else { return .nothingToDo }
        guard service.isRegistered else {
            unlink(marker)
            return .nothingToDo
        }
        let state: RemoteService.Loaded?
        do {
            state = try service.loaded()
        } catch let error as RemoteServiceError {
            throw RuntimeInstallError.remoteFailed(error.message)
        }
        if let state, state.environmentFound, state.dataFolder != nil { return .otherFolder }
        // A stopped service's folder is only in its plist.
        if service.plistSetsDataFolder { return .otherFolder }
        try runRemote("register")
        var restarted = false
        if state != nil {
            do {
                try service.unload()
                try service.load()
                restarted = true
            } catch let error as RemoteServiceError {
                throw RuntimeInstallError.remoteFailed(error.message)
            }
        }
        unlink(marker)
        return .refreshed(restarted: restarted)
    }

    /// Register the remote server with macOS from `current`, with the
    /// server's own `remote register`, as the Remote tab's switch and its
    /// Register button do. With `fresh`, `remote unregister` runs first: for
    /// a remote server registered with another data folder, which it stops.
    ///
    /// Like `refreshRemote`, it registers the default data folder, so only
    /// the app using that folder may call it.
    public func registerRemote(fresh: Bool) throws {
        guard FileManager.default.isExecutableFile(atPath: python) else {
            throw RuntimeInstallError.notInstalled
        }
        let lock = try takeLock()
        defer { close(lock) }
        guard try installedName() != nil else { throw RuntimeInstallError.notInstalled }
        if fresh { try runRemote("unregister") }
        try runRemote("register")
    }

    /// Run `bridge-mail-mcp remote <action>` from `current`, with no environment.
    private func runRemote(_ action: String) throws {
        let output: RemoteService.Output
        do {
            output = try run(
                python, ["-I", "-B", "-m", "bridge_mail_mcp", "remote", action],
                Self.registerSeconds)
        } catch let error as RemoteServiceError {
            throw RuntimeInstallError.remoteFailed(Self.describe(error))
        }
        guard output.status == 0 else {
            let first = output.text.split(whereSeparator: \.isNewline).first
                .map { String($0.prefix(300)) }
            throw RuntimeInstallError.remoteFailed(first ?? "exit status \(output.status)")
        }
    }

    // MARK: Checks

    /// Check every file in `folder` against the manifest, and take the
    /// quarantine flag off each: files copied out of a downloaded app carry
    /// it, and the copy is already checked here.
    static func check(_ folder: String, against manifest: RuntimeManifest) throws {
        let manager = FileManager.default
        guard let walker = manager.enumerator(atPath: folder) else {
            throw RuntimeInstallError.checkFailed("the copy can't be read")
        }
        var found: [String: String] = [:]
        while let relative = walker.nextObject() as? String {
            let path = folder + "/" + relative
            var info = stat()
            guard lstat(path, &info) == 0 else {
                throw RuntimeInstallError.checkFailed("\(relative) can't be read")
            }
            removexattr(path, "com.apple.quarantine", XATTR_NOFOLLOW)
            let mode = info.st_mode
            if mode & (S_IWGRP | S_IWOTH | S_ISUID | S_ISGID) != 0 {
                throw RuntimeInstallError.checkFailed(
                    "\(relative) can be changed by other users, or is setuid")
            }
            if info.st_uid != getuid() {
                throw RuntimeInstallError.checkFailed("\(relative) belongs to another user")
            }
            switch mode & S_IFMT {
            case S_IFDIR:
                continue
            case S_IFLNK:
                // The walker doesn't follow links. If it ever did, what it
                // found behind one would count as an extra file and fail.
                let target = (try? manager.destinationOfSymbolicLink(atPath: path)) ?? ""
                if target.hasPrefix("/") || target.split(separator: "/").contains("..") {
                    throw RuntimeInstallError.checkFailed("\(relative) points outside the runtime")
                }
                found[relative] = "link:" + target
            case S_IFREG:
                if relative == "runtime.json" { continue }
                found[relative] = try sha256(path)
            default:
                throw RuntimeInstallError.checkFailed("\(relative) isn't a file, folder, or link")
            }
        }
        removexattr(folder, "com.apple.quarantine", XATTR_NOFOLLOW)
        if let problem = Set(found.keys).symmetricDifference(manifest.files.keys).sorted().first
            ?? found.keys.sorted().first(where: { found[$0] != manifest.files[$0] })
        {
            throw RuntimeInstallError.checkFailed("\(problem) doesn't match runtime.json")
        }
    }

    static func sha256(_ path: String) throws -> String {
        guard let handle = FileHandle(forReadingAtPath: path) else {
            throw RuntimeInstallError.checkFailed("\(path) can't be read")
        }
        defer { try? handle.close() }
        var hash = SHA256()
        while true {
            let chunk = try handle.read(upToCount: 1 << 20) ?? Data()
            if chunk.isEmpty { break }
            hash.update(data: chunk)
        }
        return hash.finalize().map { String(format: "%02x", $0) }.joined()
    }

    /// Make a folder only this user can open, or check the one that's there
    /// is a real folder this user owns. Never follows a link.
    static func makePrivateFolder(_ path: String) throws {
        if mkdir(path, 0o700) != 0 && Darwin.errno != EEXIST {
            throw RuntimeInstallError.folder(path, errno())
        }
        var info = stat()
        guard lstat(path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR, info.st_uid == getuid()
        else {
            throw RuntimeInstallError.notOurs(path)
        }
        if info.st_mode & 0o077 != 0 { chmod(path, 0o700) }
    }

    static func errno() -> String { String(cString: strerror(Darwin.errno)) }

    static func reason(_ error: Error) -> String {
        let underlying = (error as NSError).userInfo[NSUnderlyingErrorKey] as? NSError
        if let underlying, underlying.domain == NSPOSIXErrorDomain {
            return String(cString: strerror(Int32(underlying.code)))
        }
        return (error as NSError).localizedDescription
    }

    static func describe(_ error: RemoteServiceError) -> String {
        if case .couldNotRun(let why) = error { return "it couldn't be run (\(why))" }
        return error.message
    }
}

/// `runtime.json`, as `scripts/build-runtime.sh` writes it.
public struct RuntimeManifest: Sendable, Equatable {
    /// The server's version, such as `0.4.0`.
    public let version: String
    /// The app's build number.
    public let build: String
    /// Every file's SHA-256, or `link:<target>` for a link, by path.
    public let files: [String: String]
    /// The version and build, checked to be plain numbers.
    public let release: Release

    /// A version and build, compared as numbers.
    public struct Release: Sendable, Equatable, Comparable {
        /// The version, such as `0.4.0`.
        public let version: String
        let parts: [Int]

        /// The release a folder name such as `0.4.0-5` names, or nil if it
        /// isn't one: three numbers, a dash, and a number, each short.
        public init?(folderName: String) {
            let pieces = folderName.split(separator: "-", omittingEmptySubsequences: false)
            guard pieces.count == 2 else { return nil }
            self.init(version: String(pieces[0]), build: String(pieces[1]))
        }

        init?(version: String, build: String) {
            let numbers = version.split(separator: ".", omittingEmptySubsequences: false)
            let all = numbers + [Substring(build)]
            guard numbers.count == 3,
                all.allSatisfy({
                    !$0.isEmpty && $0.count <= 6 && $0.allSatisfy(\.isASCII)
                        && $0.allSatisfy(\.isNumber)
                })
            else { return nil }
            self.version = version
            self.parts = all.compactMap { Int($0) }
        }

        /// Whether `lhs` is the earlier release.
        public static func < (lhs: Release, rhs: Release) -> Bool {
            lhs.parts.lexicographicallyPrecedes(rhs.parts)
        }
    }

    /// `<version>-<build>`, the installed folder's name.
    public var folderName: String { version + "-" + build }

    /// The largest manifest read: it lists a few thousand files.
    static let maxBytes = 4 * 1024 * 1024

    /// Read and check a manifest. The version and build become a folder
    /// name, so anything but plain numbers is refused.
    public static func read(_ path: String) throws -> RuntimeManifest {
        guard let handle = FileHandle(forReadingAtPath: path),
            let data = try? handle.read(upToCount: maxBytes + 1)
        else {
            throw RuntimeInstallError.badManifest("it can't be read")
        }
        try? handle.close()
        guard data.count <= maxBytes else { throw RuntimeInstallError.badManifest("it's too big") }
        guard let document = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            let version = document["version"] as? String,
            let build = document["build"] as? String,
            let files = document["files"] as? [String: String],
            !files.isEmpty
        else {
            throw RuntimeInstallError.badManifest("it isn't in the expected format")
        }
        guard let release = Release(version: version, build: build) else {
            throw RuntimeInstallError.badManifest("its version or build isn't plain numbers")
        }
        for path in files.keys {
            let parts = path.split(separator: "/", omittingEmptySubsequences: false)
            guard !path.hasPrefix("/"), !parts.contains(".."), !parts.contains(""),
                !parts.contains(".")
            else {
                throw RuntimeInstallError.badManifest("it names a file outside the runtime")
            }
        }
        return RuntimeManifest(version: version, build: build, files: files, release: release)
    }
}

/// Why the runtime couldn't be put in place. The runtime in use, if any,
/// stays as it was.
public enum RuntimeInstallError: Error, Equatable, Sendable {
    case badManifest(String)
    case folder(String, String)
    case notOurs(String)
    case copyFailed(String)
    case checkFailed(String)
    case testFailed(String)
    case switchFailed(String)
    case remoteFailed(String)
    case busy
    /// The server isn't in place yet, so it can't be run.
    case notInstalled

    /// What to tell the user, after "The server couldn't be put in place".
    public var message: String {
        switch self {
        case .badManifest(let why):
            return "The app's runtime.json can't be used: \(why). Download the app again."
        case .folder(let path, let why):
            return "Couldn't make the folder \(path) (\(why))."
        case .notOurs(let path):
            return "\(path) isn't a folder or link this app made. Move it out of the way, "
                + "then quit and open the app again."
        case .copyFailed(let why):
            return "Copying the server out of the app failed (\(why)). Check there's free space, "
                + "then quit and open the app again."
        case .checkFailed(let why):
            return "The copied server didn't match what the app carries: \(why). "
                + "Download the app again."
        case .testFailed(let why):
            return "The copied server didn't start: \(why)."
        case .switchFailed(let why):
            return "Switching to the new server failed (\(why)). Quit and open the app again."
        case .busy:
            return "Another copy of bridge-mail-mcp has been putting the server in place for "
                + "\(Int(RuntimeInstaller.lockSeconds / 60)) minutes. Quit every copy of the "
                + "app, then open it again."
        case .remoteFailed(let why):
            return "The remote server couldn't be switched to the new version: \(why)"
        case .notInstalled:
            return "The server isn't in place yet. Quit the app and open it again."
        }
    }
}

/// What the Status section says about putting the server in place. Nil, the
/// usual case, shows no line.
public enum RuntimeStatus: Sendable, Equatable {
    /// The app is copying and checking the server.
    case installing
    /// The server couldn't be put in place; the message says why.
    case failed(String)
    /// The server was put in place, but the remote server couldn't be
    /// switched to it.
    case remoteFailed(String)
    /// The remote server uses another data folder, so the app didn't switch it.
    case remoteOtherFolder

    /// The status line.
    public var line: StatusLine {
        switch self {
        case .installing:
            return StatusLine(.server, .notice, "Putting the server in place")
        case .failed(let message):
            return StatusLine(
                .server, .problem, "The server couldn't be put in place",
                detail: message + " Until it is, AI apps keep the server they had.")
        case .remoteFailed(let message):
            return StatusLine(
                .server, .problem, "The remote server still runs the earlier version",
                shortText: "The remote server wasn't updated",
                detail: message + " Quit and open the app again to try again.")
        case .remoteOtherFolder:
            return StatusLine(
                .server, .notice, "The remote server wasn't switched to the new version",
                detail: "It uses another data folder, which this app doesn't manage. "
                    + "To have this app manage it, use Register It with This App\u{2019}s Folder "
                    + "on the Remote tab.")
        }
    }
}
