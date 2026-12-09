import Foundation

/// The app's running picture of the activity log, built up one read at a time.
///
/// Keeps the newest 500 calls, newest first, updates calls that were still
/// running, and starts over when the server replaced the log. A passing
/// problem (another process held the file) keeps the last picture; any other
/// problem clears it, so nothing stale is shown as current.
public struct ActivityFeed: Sendable, Equatable {
    /// How long a refusal keeps the status yellow.
    public static let refusalWindow: TimeInterval = 5 * 60

    /// Up to 500 calls, newest first.
    public private(set) var calls: [ActivityCall] = []
    /// Every server's row, from the last read.
    public private(set) var heartbeats: [ServerBeat] = []
    /// Whether a call was refused in the last 5 minutes.
    public private(set) var refusedRecently = false
    /// Whether activity.db exists.
    public private(set) var hasLog = false
    /// The log's format, from the last read.
    public private(set) var format: Int?
    /// The last problem, until a read succeeds.
    public private(set) var problem: ActivityProblem?
    private var file: FileIdentity?

    /// An empty picture, before the first read.
    public init() {}

    /// What to ask the reader for next.
    public func request(now: Date) -> ActivityReader.Request {
        ActivityReader.Request(
            afterID: calls.first?.id,
            refresh: calls.filter { $0.outcome == .running }.map(\.id),
            refusalsSince: now.addingTimeInterval(-Self.refusalWindow))
    }

    /// Take in one read's result.
    public mutating func apply(_ read: ActivityRead) {
        switch read {
        case .noLog:
            self = ActivityFeed()
        case .problem(let found):
            if !found.isPassing {
                self = ActivityFeed()
            }
            problem = found
        case .snapshot(let snapshot):
            problem = nil
            hasLog = true
            format = snapshot.format
            heartbeats = snapshot.heartbeats
            refusedRecently = snapshot.refusedRecently
            if snapshot.file != file {
                // A new file: what was read against the old one doesn't apply.
                let restarting = file != nil
                file = snapshot.file
                calls = []
                if restarting { return }  // the next read starts from the newest calls
            }
            merge(snapshot)
        }
    }

    private mutating func merge(_ snapshot: ActivitySnapshot) {
        let updates = Dictionary(
            snapshot.updatedCalls.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        var merged = snapshot.newCalls.filter { call in calls.first.map { call.id > $0.id } ?? true
        }
        merged += calls.map { updates[$0.id] ?? $0 }
        calls = Array(merged.prefix(ActivityReader.callLimit))
    }
}
