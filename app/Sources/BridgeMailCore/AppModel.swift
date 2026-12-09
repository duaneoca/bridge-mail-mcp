import Foundation
import Observation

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

    private var savesInProgress = 0
    /// Reads are numbered, so one that finishes after a newer one is dropped.
    private var readsStarted = 0
    private var readsApplied = 0
    private var loop: Task<Void, Never>?
    private let reader: ActivityReader
    private let store: SettingsStore
    private let clock: @Sendable () -> Date

    /// The command that pauses bridge-mail-mcp from Terminal, which works even
    /// when the app can't save.
    public static let pauseCommand = "cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp pause"

    /// A model for the given files. `clock` is replaceable for tests.
    public init(
        reader: ActivityReader = .standard(), store: SettingsStore = .standard(),
        clock: @escaping @Sendable () -> Date = { Date() }
    ) {
        self.reader = reader
        self.store = store
        self.clock = clock
    }

    /// Read both files once and update everything shown.
    public func refresh() async {
        readsStarted += 1
        let number = readsStarted
        let request = feed.request(now: clock())
        let reader = reader
        let store = store
        let (read, loaded) = await Task.detached {
            (reader.read(request), store.load())
        }.value
        // A save's refresh can overtake the loop's: never show the older file.
        guard number > readsApplied else { return }
        readsApplied = number
        feed.apply(read)
        settings = loaded
        status = StatusModel.evaluate(feed: feed, settings: loaded, now: clock())
        hasRead = true
    }

    /// Start refreshing every second, once. Further calls do nothing.
    public func start() {
        guard loop == nil else { return }
        loop = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.refresh()
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    /// Save one change to the settings. Returns what to tell the user if it
    /// wasn't saved, or nil.
    ///
    /// `edit` is applied to the settings as they are on disk at that moment,
    /// under the writers' lock, so it changes only what the user changed.
    public func change(_ edit: @escaping @Sendable (inout Settings) throws -> Void) async -> String?
    {
        savesInProgress += 1
        defer { savesInProgress -= 1 }
        let store = store
        let result = await Task.detached {
            Result { try store.update(edit) }
        }.value
        await refresh()
        switch result {
        case .success: return nil
        case .failure(let error as SettingsWriteError): return error.message
        case .failure(let error as BlockedFolderError): return error.message
        case .failure(let error):
            return "Couldn't save the settings (\(error)). Nothing was changed."
        }
    }

    /// Pause or resume. If pausing fails, the message says how to pause from Terminal.
    public func setPaused(_ paused: Bool) async -> String? {
        guard let message = await change({ $0.killSwitch = paused }) else { return nil }
        guard paused else { return message }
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
}
