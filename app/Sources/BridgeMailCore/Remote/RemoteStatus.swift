import Foundation

/// Requests the running remote server refused for authentication.
public struct RemoteRejections: Sendable, Equatable {
    /// Counts above this show as this, with a plus.
    public static let countCap: Int64 = 1_000_000

    /// How many, across running remote servers, at most `countCap`.
    public let count: Int64
    /// The newest one, unless the time is in the future.
    public let latest: Date?

    /// The count in words, such as "1,234" or "1,000,000+".
    public var countText: String {
        count >= Self.countCap ? Self.countCap.formatted() + "+" : count.formatted()
    }
}

/// Works out the remote parts of the status (SPEC section 8).
public enum RemoteStatus {
    /// How long after the switch is turned on a missing server counts as starting.
    public static let startingSeconds: TimeInterval = 20
    /// How long after the switch is turned off a server's last heartbeat is
    /// expected to linger, since rows stay fresh for 10 seconds.
    public static let stoppingSeconds: TimeInterval = 15

    /// Remote servers with a fresh heartbeat. A row from the future by more
    /// than a few seconds isn't trusted.
    public static func freshServers(_ feed: ActivityFeed, now: Date) -> [ServerBeat] {
        feed.heartbeats.filter { beat in
            guard beat.transport == "http", let seen = beat.lastSeen else { return false }
            return abs(seen.timeIntervalSince(now)) <= StatusModel.freshSeconds
        }
    }

    /// The rejected requests of the running remote servers, or nil when none runs.
    public static func rejections(_ feed: ActivityFeed, now: Date) -> RemoteRejections? {
        let servers = freshServers(feed, now: now)
        guard !servers.isEmpty else { return nil }
        // The log is untrusted: add without overflowing, and stop at the cap.
        var total: Int64 = 0
        for count in servers.compactMap(\.remoteRejectedCount) {
            let (sum, overflow) = total.addingReportingOverflow(max(0, count))
            total = overflow ? RemoteRejections.countCap : min(sum, RemoteRejections.countCap)
        }
        let latest = servers.compactMap(\.remoteRejectedAt)
            .filter { $0 <= now.addingTimeInterval(StatusModel.freshSeconds) }.max()
        return RemoteRejections(count: total, latest: total == 0 ? nil : latest)
    }

    /// The Status section's Remote line, or nil when remote access was never
    /// set up and no remote server runs.
    ///
    /// `startedAt` and `stoppedAt` are when the app last switched remote access
    /// on and off.
    public static func line(
        feed: ActivityFeed, settings: LoadedSettings, startedAt: Date?, stoppedAt: Date? = nil,
        now: Date
    ) -> StatusLine? {
        var remote: RemoteSettings?
        if case .valid(let current) = settings { remote = current.remote }
        guard let remote, remote.enabled else {
            // Off, or the settings can't be used: the server refuses every
            // call, but a listener that is still up should be seen.
            let justStopped =
                stoppedAt.map { now >= $0 && now.timeIntervalSince($0) < stoppingSeconds } ?? false
            if !freshServers(feed, now: now).isEmpty && !justStopped {
                return StatusLine(
                    .remote, .notice, "Remote access is off, but a remote server is still running")
            }
            return remote == nil ? nil : StatusLine(.remote, .unknown, "Off")
        }
        if feed.shownProblem != nil {
            return StatusLine(
                .remote, .notice,
                "Remote access is on. The app can't tell whether the remote server is running, "
                    + "because the activity log can't be read")
        }
        if !freshServers(feed, now: now).isEmpty {
            return StatusLine(.remote, .good, "On, and the remote server is running")
        }
        if let startedAt, now >= startedAt, now.timeIntervalSince(startedAt) < startingSeconds {
            return StatusLine(.remote, .notice, "The remote server is starting")
        }
        return StatusLine(
            .remote, .problem, "Remote access is on, but the remote server isn't running")
    }
}
