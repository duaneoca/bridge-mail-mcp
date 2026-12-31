import Foundation
import Observation
import os

/// What the menu and window show, kept current by reading settings.json and
/// activity.db once a second, and the one place the app changes settings.
///
/// Reads and saves run off the main thread. The model never talks to Bridge
/// (hard rule 10); everything it knows comes from those two files.
@MainActor @Observable
public final class AppModel {
    /// The activity log as read so far.
    public private(set) var feed = ActivityFeed()
    /// settings.json as last read.
    public private(set) var settings: LoadedSettings = .missing
    /// The status worked out from both.
    public private(set) var status = AppStatus(lines: [])
    /// False until the first read finishes, so the icon doesn't flash red at launch.
    public private(set) var hasRead = false
    /// True while a change is being saved.
    public var isSaving: Bool { savesInProgress > 0 }
    /// Whether `bridge-mail-mcp remote register` has written the remote
    /// server's plist, as of the last read.
    public private(set) var remoteRegistered = false
    /// True while the Remote access switch is starting or stopping the server.
    public private(set) var isSwitchingRemote = false
    /// When the app last turned remote access on, so the status says
    /// "starting" rather than "not running" for a few seconds.
    public private(set) var remoteStartedAt: Date?
    /// When the app last turned remote access off, so a server's last
    /// heartbeat isn't reported as a server still running.
    public private(set) var remoteStoppedAt: Date?
    /// Whether a remote server has a fresh heartbeat, as of the last read.
    public private(set) var remoteServerRunning = false
    /// The data folder the loaded remote service uses, when it isn't the
    /// app's: then the app's switch can't turn that server's access off.
    /// From launchctl, untrusted; nil when they match or it can't be told.
    public private(set) var remoteOtherFolder: String?
    /// How often launchctl is asked, since that runs a program.
    static let folderCheckSeconds: TimeInterval = 10
    private var folderCheckedAt: Date?
    private var folderCheckRunning = false

    private var savesInProgress = 0
    /// Reads are numbered, so one that finishes after a newer one is dropped.
    private var readsStarted = 0
    private var readsApplied = 0
    private var loop: Task<Void, Never>?
    private let reader: ActivityReader
    private let store: SettingsStore
    private let service: RemoteService
    private let installer: RuntimeInstaller?
    /// The server's commands the Setup tab runs, or nil in tests.
    public let commands: ServerCommands?
    /// The data folder `remote register` uses when run with no environment.
    private let defaultFolder: String
    private let clock: @Sendable () -> Date
    /// What putting the server in place has to say, or nil.
    public private(set) var runtime: RuntimeStatus?
    /// The server version in place, once the app has put it there or found
    /// it already there. Nil for a build that carries none.
    public private(set) var installedVersion: ReleaseVersion?
    private var installStarted = false
    /// The lock that lets the server's tools work while the app runs, or nil
    /// in tests (decision 0032).
    private let presence: AppPresence?
    /// Why the app couldn't hold that lock, if it couldn't.
    public private(set) var presenceFailure: AppPresence.Failure?
    private var pulse = ActivityPulse()
    /// Whether the menu bar icon shows its activity dot: a new call came in
    /// within the last few seconds.
    public private(set) var recentActivity = false

    /// The command that pauses bridge-mail-mcp from Terminal, which works even
    /// when the app can't save.
    public static let pauseCommand = "cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp pause"

    /// A model for the given files and remote service. `installer` puts the
    /// server the app carries in place at `start`; nil, as in tests, leaves
    /// it alone. `presence` is taken at each refresh until held; nil leaves
    /// it alone. `defaultFolder` and `clock` are replaceable for tests.
    public init(
        reader: ActivityReader = .standard(), store: SettingsStore = .standard(),
        service: RemoteService = .standard(), installer: RuntimeInstaller? = nil,
        commands: ServerCommands? = nil, presence: AppPresence? = nil,
        defaultFolder: String = SettingsStore.defaultFolder,
        clock: @escaping @Sendable () -> Date = { Date() }
    ) {
        self.presence = presence
        self.defaultFolder = defaultFolder
        self.reader = reader
        self.store = store
        self.service = service
        self.installer = installer
        self.commands = commands
        self.clock = clock
    }

    /// The model the app uses: the standard files, and the installer for
    /// the same data folder.
    public static func standard() -> AppModel {
        let store = SettingsStore.standard()
        let installer = RuntimeInstaller.standard(dataFolder: store.folder)
        return AppModel(
            store: store, installer: installer,
            commands: ServerCommands(python: installer.python, dataFolder: store.folder),
            presence: AppPresence(folder: store.folder))
    }

    /// Read both files once and update everything shown.
    public func refresh() async {
        holdPresence()
        readsStarted += 1
        let number = readsStarted
        let request = feed.request(now: clock())
        let reader = reader
        let store = store
        let service = service
        let (read, loaded, registered) = await Task.detached {
            (reader.read(request), store.load(), service.isRegistered)
        }.value
        // A save's refresh can overtake the loop's: never show the older file.
        guard number > readsApplied else { return }
        readsApplied = number
        feed.apply(read)
        pulse.update(newestID: feed.calls.first?.id, readLog: feed.hasLog, now: clock())
        recentActivity = pulse.isOn(at: clock())
        settings = loaded
        remoteRegistered = registered
        let now = clock()
        // As the status line does: a server's last heartbeat lingers briefly
        // after a stop that worked.
        let justStopped =
            remoteStoppedAt.map {
                now >= $0 && now.timeIntervalSince($0) < RemoteStatus.stoppingSeconds
            } ?? false
        remoteServerRunning = !justStopped && !RemoteStatus.freshServers(feed, now: now).isEmpty
        status = StatusModel.evaluate(
            feed: feed, settings: loaded, now: clock(), remoteStartedAt: remoteStartedAt,
            remoteStoppedAt: remoteStoppedAt, remoteOtherFolder: remoteOtherFolder != nil,
            runtime: runtime, installed: installedVersion, presence: presenceFailure)
        hasRead = true
    }

    /// Take `app.lock` if this app doesn't hold it, or holds a copy that was
    /// removed or replaced. Another copy of the app holding it is fine: the
    /// tools work while any copy runs.
    private func holdPresence() {
        guard let presence else { return }
        do {
            _ = try presence.take()
            presenceFailure = nil
        } catch {
            presenceFailure = error
        }
    }

    /// Ask launchctl which data folder the remote service uses, every
    /// `folderCheckSeconds`. A failure, or output it can't read, leaves the
    /// last answer. It needs only the label, so it runs even when the plist
    /// is gone: a loaded agent stays loaded until logout.
    func checkRemoteFolder() async {
        guard !folderCheckRunning else { return }
        let now = clock()
        if let last = folderCheckedAt, now >= last,
            now.timeIntervalSince(last) < Self.folderCheckSeconds
        {
            return
        }
        folderCheckedAt = now
        folderCheckRunning = true
        defer { folderCheckRunning = false }
        let service = service
        let ours = (store.folder as NSString).standardizingPath
        let answer = await Self.offPool { Result { try service.loaded() } }
        guard case .success(let state) = answer else { return }
        if let state, !state.environmentFound { return }  // a format it can't read
        let theirs = state?.dataFolder.map { ($0 as NSString).standardizingPath }
        remoteOtherFolder = theirs.flatMap { $0 == ours ? nil : $0 }
    }

    /// Put the server the app carries in place, once, then switch the remote
    /// server to it if an update is waiting (decisions/0023).
    ///
    /// Versions that running servers report are kept, so a running server's
    /// files stay. Root's files would be root's, so as root nothing happens.
    public func installRuntime() async {
        guard let installer, !installStarted, geteuid() != 0 else { return }
        installStarted = true
        let now = clock()
        let keep = Set(
            feed.heartbeats.filter { beat in
                beat.lastSeen.map { abs($0.timeIntervalSince(now)) <= StatusModel.freshSeconds }
                    ?? false
            }.map(\.version))
        runtime = .installing
        let installed = await Self.offPool { Result { try installer.install(keep: keep) } }
        switch installed {
        case .failure(let error):
            runtime = .failed((error as? RuntimeInstallError)?.message ?? "\(error)")
            await refresh()
            return
        case .success(let outcome):
            runtime = nil
            installedVersion = outcome.version
        }
        // `remote register` runs with no environment, so it registers the
        // default data folder: only the app using that folder may run it.
        guard store.folder == defaultFolder else {
            await refresh()
            return
        }
        let service = service
        let remote = await Self.offPool { Result { try installer.refreshRemote(service: service) } }
        switch remote {
        case .failure(let error):
            runtime = .remoteFailed((error as? RuntimeInstallError)?.message ?? "\(error)")
        case .success(.otherFolder):
            runtime = .remoteOtherFolder
        case .success(.refreshed(restarted: true)):
            // Like the switch: a few seconds of "starting", not "not running".
            remoteStartedAt = clock()
        case .success:
            break
        }
        await refresh()
    }

    /// Start refreshing every second, once, and put the server in place.
    /// Further calls do nothing.
    public func start() {
        guard loop == nil else { return }
        loop = Task { [weak self] in
            var first = true
            while !Task.isCancelled {
                guard let self else { return }
                await self.refresh()
                if first {
                    first = false
                    // After the first read, so running servers' versions are known.
                    Task { [weak self] in await self?.installRuntime() }
                }
                // On its own, so a hung launchctl can't hold up the status.
                Task { [weak self] in await self?.checkRemoteFolder() }
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    /// Save one change to the settings. Returns what to tell the user if it
    /// wasn't saved, or nil.
    ///
    /// `edit` is applied to the settings as they are on disk at that moment,
    /// under the writers' lock, so it changes only what the user changed.
    /// `creating` makes a missing file first, read-only (see `SettingsStore.update`).
    public func change(
        creating: Bool = false, _ edit: @escaping @Sendable (inout Settings) throws -> Void
    ) async -> String? {
        savesInProgress += 1
        defer { savesInProgress -= 1 }
        let store = store
        let result = await Task.detached {
            Result { try store.update(creating: creating, edit) }
        }.value
        await refresh()
        switch result {
        case .success: return nil
        case .failure(let error as SettingsWriteError): return error.message
        case .failure(let error as BlockedFolderError): return error.message
        case .failure(let error as RemoteServiceError): return error.message
        case .failure(let error as RemoteEditError): return error.message
        case .failure(let error as ReadChangeError): return error.message
        case .failure(let error):
            return "Couldn't save the settings (\(error)). Nothing was changed."
        }
    }

    /// Pause or resume. If pausing fails, the message says how to pause from Terminal.
    public func setPaused(_ paused: Bool) async -> String? {
        guard let message = await change({ $0.killSwitch = paused }) else { return nil }
        guard paused else { return message }
        if canRepair {
            // `app repair` on a file without problems only pauses, and saves
            // without the app's folder checks, so it may work where this didn't.
            if case .valid = settings {
                let repaired = await repair()
                if repaired.hasPrefix(Self.pausedPrefix) { return nil }
                return message + "\n\n" + repaired
            }
            return message + "\n\nTo pause now, use Repair on the Permissions tab in Settings."
        }
        return message + "\n\nTo pause now, run this in Terminal:\n" + Self.pauseCommand
    }

    /// Add a blocked folder. Returns what to tell the user if it wasn't added.
    public func block(_ folder: String) async -> String? {
        await change { settings in
            settings.blockedFolders = try BlockedFolders.adding(folder, to: settings.blockedFolders)
        }
    }

    /// Remove a blocked folder, exactly as written in the file.
    public func unblock(_ folder: String) async -> String? {
        await change { settings in
            settings.blockedFolders = BlockedFolders.removing(folder, from: settings.blockedFolders)
        }
    }

    /// Choose which folders the assistant can read: every folder, all but
    /// the hidden ones, or only the chosen ones (decision 0029). Each mode
    /// keeps its own list. Returns what to tell the user if it wasn't saved.
    /// `expected` is the mode the user saw, which must still be the one on disk.
    public func setReadMode(_ mode: ReadMode, from expected: ReadMode) async -> String? {
        await change { try PrivateFolders.setMode(mode, from: expected, in: &$0) }
    }

    /// Change the list `mode` keeps: hidden folders, or readable ones.
    /// Returns what to tell the user if it wasn't saved.
    public func changeReadFolders(
        adding added: [String], removing removed: [String], mode: ReadMode
    )
        async -> String?
    {
        await change {
            PrivateFolders.apply(adding: added, removing: removed, mode: mode, to: &$0)
        }
    }

    /// Every folder Bridge lists, for the private folder picker
    /// (`bridge-mail-mcp app folders`). The app never talks to Bridge itself.
    public func listFolders() async -> Result<FolderListing, ServerCommandError> {
        guard let commands, commands.isAvailable else { return .failure(.notInstalled) }
        return await Self.offPool {
            do {
                return .success(try commands.folders())
            } catch let error as ServerCommandError {
                return .failure(error)
            } catch {
                return .failure(.couldNotRun("\(error)"))
            }
        }
    }

    /// Turn remote access on or off, as `bridge-mail-mcp remote start` and
    /// `remote stop` do. Returns what to tell the user if something failed.
    ///
    /// On: the plist must be registered; then `remote.enabled` is set and the
    /// agent loaded. If loading fails, the switch is put back the way it was.
    /// Off: the agent is unloaded and `remote.enabled` cleared, each tried
    /// even if the other fails, so a broken settings file can't keep the
    /// server running and a launchctl failure can't keep remote access on.
    public func setRemote(_ on: Bool) async -> String? {
        guard !isSwitchingRemote else { return nil }
        // Root's launchd domain isn't the user's; the CLI refuses the same way.
        guard geteuid() != 0 else { return RemoteServiceError.runningAsRoot.message }
        isSwitchingRemote = true
        defer { isSwitchingRemote = false }
        return on ? await startRemote() : await stopRemote()
    }

    private func startRemote() async -> String? {
        let service = service
        if await !Task.detached(operation: { service.isRegistered }).value {
            // Registered on first use, so there's no separate step.
            guard canRegisterRemote else {
                await refresh()
                return "The remote server isn't registered with macOS yet.\n"
                    + "Run this in Terminal, then switch Remote access on again:\n"
                    + RemoteService.registerCommand
            }
            if let message = await registerRemote(fresh: false) { return message }
            guard await Task.detached(operation: { service.isRegistered }).value else {
                return RemoteServiceError.notRegistered.message
            }
        }
        let wasOn = OSAllocatedUnfairLock<Bool?>(initialState: nil)
        if let message = await change({ settings in
            guard var remote = settings.remote else {
                throw RemoteServiceError.notSetUp(RemoteSettings().missingForStart)
            }
            let missing = remote.missingForStart
            guard missing.isEmpty else { throw RemoteServiceError.notSetUp(missing) }
            let enabled = remote.enabled
            wasOn.withLock { $0 = enabled }
            remote.enabled = true
            settings.remote = remote
        }) {
            return message
        }
        remoteStartedAt = clock()
        let result = await Self.offPool { Result { try service.load() } }
        guard case .failure(let error) = result else {
            await refresh()
            return nil
        }
        remoteStartedAt = nil
        let problem = (error as? RemoteServiceError)?.message ?? "\(error)"
        let note: String
        if wasOn.withLock({ $0 }) == true {
            note = "Remote access was already on and stays on, but the server isn't running."
        } else if await change({ $0.remote?.enabled = false }) == nil {
            note = "Remote access was left off."
            // launchd may have loaded it after all, for example after a slow
            // bootstrap: don't leave it loaded while the switch says off.
            if await Self.offPool({ (try? service.unload()) != nil }) {
                remoteStoppedAt = clock()
            }
        } else {
            note = "Remote access is on, but the remote server didn't start."
        }
        await refresh()
        return problem + "\n" + note + " Fix the problem above, then switch Remote access on again."
    }

    /// Run launchctl work on a dispatch thread: unloading can wait up to
    /// 10 seconds, which shouldn't hold one of Swift's few concurrency threads.
    private nonisolated static func offPool<T: Sendable>(
        _ work: @escaping @Sendable () -> T
    ) async -> T {
        await withCheckedContinuation { continuation in
            DispatchQueue.global().async { continuation.resume(returning: work()) }
        }
    }

    /// Whether the app can run the server's own `remote register`: it
    /// carries the server, and uses the default data folder, which is the
    /// one `remote register` registers. Builds from source can't.
    public var canRegisterRemote: Bool {
        guard let installer, store.folder == defaultFolder else { return false }
        return FileManager.default.isExecutableFile(atPath: installer.python)
    }

    /// Register the remote server with macOS, as `bridge-mail-mcp remote
    /// register` does. With `fresh`, unregister it first, which stops a
    /// remote server that uses another data folder. Returns what to tell
    /// the user if it failed.
    public func registerRemote(fresh: Bool) async -> String? {
        guard let installer, canRegisterRemote else {
            return RuntimeInstallError.notInstalled.message
        }
        let result = await Self.offPool { Result { try installer.registerRemote(fresh: fresh) } }
        await refresh()
        guard case .failure(let error) = result else { return nil }
        let why: String
        if case .remoteFailed(let reason)? = error as? RuntimeInstallError {
            why = reason
        } else {
            why = (error as? RuntimeInstallError)?.message ?? "\(error)"
        }
        return "The remote server couldn't be registered with macOS: " + why
    }

    static let pausedPrefix = "bridge-mail-mcp is paused."

    /// Whether the app can run Repair: it carries the server.
    public var canRepair: Bool { commands?.isAvailable ?? false }

    /// Repair: pause, and replace a settings file with a problem with a
    /// paused one, keeping a copy (`bridge-mail-mcp app repair`). Returns
    /// what to tell the user, whether it worked or not.
    public func repair() async -> String {
        guard let commands, commands.isAvailable else {
            return ServerCommandError.notInstalled.message
        }
        savesInProgress += 1
        defer { savesInProgress -= 1 }
        let result = await Self.offPool { Result { try commands.repair() } }
        await refresh()
        switch result {
        case .failure(let error):
            let message = (error as? ServerCommandError)?.message ?? "\(error)"
            return "The settings file wasn't repaired.\n" + message
        case .success(let report):
            guard let backup = report.backup else {
                return Self.pausedPrefix + "\nThe settings file had no problem, so nothing "
                    + "else changed. Turn Pause off when you're ready."
            }
            return "The settings file was replaced, and bridge-mail-mcp is paused.\n"
                + "A copy of the old file was saved in the data folder as \(backup). "
                + (report.keptAccount
                    ? "Your Bridge account was kept. " : "Its Bridge account couldn't be read. ")
                + (report.nothingReadable
                    ? "Which folders the assistant can read couldn't be told, so no folder is "
                        + "readable until you choose them. " : "")
                + "Everything else is back to the defaults: the Read only profile, no tool "
                + "switches, no blocked folders, and remote access off. Set them again, then "
                + "turn Pause off."
        }
    }

    /// Set the remote server's public address or the identity provider's
    /// issuer. Changing the address restarts a running remote server, which
    /// reads it only when it starts.
    public func setRemoteAddress(_ field: RemoteAddressField, to text: String) async -> String? {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard SettingsRules.isHTTPSURL(value.unicodeScalars.map(\.value)) else {
            return RemoteEditError.notAnAddress(field).message
        }
        if let message = await change({ settings in
            var remote = settings.remote ?? RemoteSettings()
            switch field {
            case .publicURL: remote.publicURL = value
            case .issuer: remote.issuer = value
            }
            settings.remote = remote
        }) {
            return message
        }
        return field == .publicURL ? await restartRemoteIfRunning() : nil
    }

    /// Set the port the remote server listens on, on 127.0.0.1. Restarts a
    /// running remote server.
    public func setRemotePort(_ text: String) async -> String? {
        let digits = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard digits.count <= 5, digits.allSatisfy({ $0.isASCII && $0.isNumber }),
            let port = Int(digits), RemoteEditError.portRange.contains(port)
        else { return RemoteEditError.badPort.message }
        if let message = await change({ settings in
            var remote = settings.remote ?? RemoteSettings()
            remote.port = port
            settings.remote = remote
        }) {
            return message
        }
        return await restartRemoteIfRunning()
    }

    /// Let a token subject in. Spaces around it are dropped.
    public func allowSubject(_ text: String) async -> String? {
        let subject = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !subject.isEmpty else { return RemoteEditError.emptySubject.message }
        return await change { settings in
            var remote = settings.remote ?? RemoteSettings()
            // Compared by code point, as the server compares them.
            let scalars = Array(subject.unicodeScalars)
            if !remote.allowedSubjects.contains(where: { Array($0.unicodeScalars) == scalars }) {
                remote.allowedSubjects.append(subject)
            }
            settings.remote = remote
        }
    }

    /// Stop letting a token subject in, as written in the file. The last one
    /// can't go while remote access is on.
    public func disallowSubject(_ subject: String) async -> String? {
        await change { settings in
            guard var remote = settings.remote else { return }
            let scalars = Array(subject.unicodeScalars)
            let kept = remote.allowedSubjects.filter { Array($0.unicodeScalars) != scalars }
            if remote.enabled && kept.isEmpty && !remote.allowedSubjects.isEmpty {
                throw RemoteEditError.lastSubject
            }
            remote.allowedSubjects = kept
            settings.remote = remote
        }
    }

    /// The remote server reads its address and port only when it starts.
    /// Only while remote access is on: a server still running while it's
    /// off is left to Stop the remote server, not started again.
    private func restartRemoteIfRunning() async -> String? {
        guard remoteServerRunning, settings.validSettings?.remote?.enabled == true else {
            return nil
        }
        let service = service
        remoteStartedAt = clock()
        let result = await Self.offPool {
            Result {
                try service.unload()
                try service.load()
            }
        }
        await refresh()
        guard case .failure(let error) = result else { return nil }
        remoteStartedAt = nil
        return "Saved, but the remote server couldn't be restarted to use it: "
            + ((error as? RemoteServiceError)?.message ?? "\(error)")
            + "\nSwitch Remote access off and on again."
    }

    private func stopRemote() async -> String? {
        let service = service
        var problems: [String] = []
        remoteStartedAt = nil
        // The setting first: it is what refuses remote calls, at once and at
        // the next login, even if the app quits while launchctl is waiting.
        if let message = await change({ $0.remote?.enabled = false }) {
            problems.append(message + "\nRemote access wasn't turned off in the settings.")
        }
        let result = await Self.offPool { Result { try service.unload() } }
        if case .failure(let error) = result {
            let problem = (error as? RemoteServiceError)?.message ?? "\(error)"
            problems.append(problem + "\nThe remote server may still be running.")
        } else {
            // Only after a stop that worked: otherwise "still running" must show.
            remoteStoppedAt = clock()
        }
        await refresh()
        return problems.isEmpty ? nil : problems.joined(separator: "\n\n")
    }
}

extension RuntimeInstaller.Outcome {
    /// The server version now in place, or nil if the app carries none.
    var version: ReleaseVersion? {
        switch self {
        case .notBundled:
            return nil
        case .upToDate(let name), .installed(let name), .keptNewer(let name):
            return RuntimeManifest.Release(folderName: name).flatMap {
                ReleaseVersion($0.version)
            }
        }
    }
}

/// The two addresses on the Remote tab.
public enum RemoteAddressField: Sendable, Equatable {
    /// `remote.public_url`, the address the tunnel gives.
    case publicURL
    /// `remote.issuer`, the identity provider's issuer.
    case issuer
}

/// Why a remote setting wasn't changed. Worded as the server's
/// `bridge-mail-mcp settings remote` words them.
public enum RemoteEditError: Error, Equatable, Sendable {
    case notAnAddress(RemoteAddressField)
    case badPort
    case emptySubject
    case lastSubject

    static let portRange = 1024...65535

    /// What to tell the user.
    public var message: String {
        switch self {
        case .notAnAddress(let field):
            let name = field == .publicURL ? "public address" : "issuer"
            return "That isn't a usable address, so nothing was changed.\nThe \(name) must start "
                + "with https://, and can't contain a user name, ?, #, spaces, or letters "
                + "outside A to Z."
        case .badPort:
            return "The port must be a number from 1024 to 65535, so nothing was changed."
        case .emptySubject:
            return "Paste a subject first. Nothing was changed."
        case .lastSubject:
            return "That's the last allowed subject, and remote access is on, so nothing was "
                + "changed.\nTurn remote access off first."
        }
    }
}
