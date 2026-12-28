import Foundation
import Observation

/// Whether a newer release exists, from a check once a day and on request
/// (decisions/0027-update-checks.md).
///
/// It only tells the user. The user downloads the new app and replaces this
/// one; the new app then puts its server in place.
@MainActor @Observable
public final class UpdateModel {
    /// The version of this app, or nil for a build that doesn't say one.
    public let installed: ReleaseVersion?
    /// The latest release GitHub named at the last check that got an answer.
    public private(set) var latest: ReleaseVersion?
    /// True while a check runs.
    public private(set) var isChecking = false
    /// Whether the daily check is on.
    public var isDailyCheckOn: Bool {
        didSet { defaults.set(isDailyCheckOn, forKey: UpdateSchedule.Key.enabled) }
    }

    /// A newer release than this app, if the last check found one.
    public var available: ReleaseVersion? {
        guard let latest, let installed, latest > installed else { return nil }
        return latest
    }

    /// How often the app looks at whether the daily check is due.
    static let wakeSeconds: TimeInterval = 15 * 60

    private let defaults: UserDefaults
    private let fetch: @Sendable () async throws -> ReleaseVersion
    private let clock: @Sendable () -> Date
    private var loop: Task<Void, Never>?

    /// A model for an app of version `installed`. `defaults`, `fetch`, and
    /// `clock` are replaceable for tests.
    public init(
        installed: ReleaseVersion?, defaults: UserDefaults = .standard,
        fetch: @escaping @Sendable () async throws -> ReleaseVersion = UpdateCheck.fetchLatest,
        clock: @escaping @Sendable () -> Date = { Date() }
    ) {
        self.installed = installed
        self.defaults = defaults
        self.fetch = fetch
        self.clock = clock
        isDailyCheckOn = defaults.object(forKey: UpdateSchedule.Key.enabled) as? Bool ?? true
        // The last answer stays useful until the next one, even across launches.
        latest = (defaults.string(forKey: UpdateSchedule.Key.latest)).flatMap(ReleaseVersion.init)
    }

    /// The model for this app, from its version in Info.plist.
    public static func standard() -> UpdateModel {
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString")
        return UpdateModel(installed: (version as? String).flatMap(ReleaseVersion.init))
    }

    /// Start checking once a day while the daily check is on, once.
    /// Further calls do nothing.
    public func start() {
        guard loop == nil else { return }
        loop = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.checkIfDue()
                try? await Task.sleep(for: .seconds(Self.wakeSeconds))
            }
        }
    }

    /// Check if the daily check is on and due. A failure changes nothing and
    /// is tried again an hour later.
    func checkIfDue() async {
        let last = defaults.object(forKey: UpdateSchedule.Key.lastChecked) as? Date
        let attempt = defaults.object(forKey: UpdateSchedule.Key.lastAttempt) as? Date
        guard
            UpdateSchedule.isDue(
                enabled: isDailyCheckOn, lastChecked: last, lastAttempt: attempt, now: clock())
        else { return }
        _ = await check()
    }

    /// Check now, as **Check for Updates** does. Returns what to tell the user.
    public func checkNow() async -> String {
        switch await check() {
        case nil:
            return "Already checking for updates\nTry again in a moment."
        case .failure(let error):
            return error.message
        case .success(let version):
            if let available {
                return "bridge-mail-mcp \(available) is available\n"
                    + "Download it from the releases page, then replace this app with it. "
                    + "Your settings stay as they are."
            }
            if let installed {
                return "bridge-mail-mcp \(installed) is the latest version"
            }
            return "The latest release is \(version)\n"
                + "This build doesn't say which version it is, so the app can't compare."
        }
    }

    /// The release page to open: the available release's, or the latest one's.
    public var releasePage: URL? {
        (available ?? latest).flatMap(UpdateCheck.releasePage)
    }

    /// One check, or nil if one is already running.
    private func check() async -> Result<ReleaseVersion, UpdateCheckError>? {
        guard !isChecking else { return nil }
        isChecking = true
        defer { isChecking = false }
        defaults.set(clock(), forKey: UpdateSchedule.Key.lastAttempt)
        let fetch = fetch
        let result = await Task.detached { () -> Result<ReleaseVersion, UpdateCheckError> in
            do {
                return .success(try await fetch())
            } catch let error as UpdateCheckError {
                return .failure(error)
            } catch {
                return .failure(.unreachable)
            }
        }.value
        if case .success(let version) = result {
            latest = version
            defaults.set(version.description, forKey: UpdateSchedule.Key.latest)
            defaults.set(clock(), forKey: UpdateSchedule.Key.lastChecked)
        }
        return result
    }
}
