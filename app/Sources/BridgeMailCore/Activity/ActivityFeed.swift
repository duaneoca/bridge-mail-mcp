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
    /// Whether the last read may have missed the newest calls (see `ActivitySnapshot`).
    public private(set) var mayBeBehind = false
    /// The newest call over the remote transport, however old. Found once per
    /// file, then kept current from the calls each read brings.
    public private(set) var lastRemoteCall: ActivityCall?
    /// Whether the last read brought a full 500 new calls, so a remote call
    /// may have been passed over.
    private var lastReadWasFull = false
    /// The last problem, until a read succeeds.
    public private(set) var problem: ActivityProblem?
    /// How many reads in a row had a passing problem. After a few, the
    /// problem is shown, because it isn't passing after all.
    public private(set) var passingProblems = 0

    /// Passing problems in a row before the status shows them.
    public static let passingProblemLimit = 5

    /// The problem to show, if any: any lasting one, or a passing one that kept happening.
    public var shownProblem: ActivityProblem? {
        guard let problem else { return nil }
        return !problem.isPassing || passingProblems >= Self.passingProblemLimit ? problem : nil
    }
    private var file: FileIdentity?

    /// An empty picture, before the first read.
    public init() {}

    /// What to ask the reader for next.
    public func request(now: Date) -> ActivityReader.Request {
        var running = calls.filter { $0.outcome == .running }.map(\.id)
        if let remote = lastRemoteCall, remote.outcome == .running, !running.contains(remote.id) {
            running.append(remote.id)
        }
        return ActivityReader.Request(
            afterID: calls.first?.id,
            refresh: running,
            refusalsSince: now.addingTimeInterval(-Self.refusalWindow),
            // With no calls kept, the next read starts from the newest calls,
            // so it looks for the newest remote one too; and again after a
            // read so full that calls between two reads may have been missed.
            findLastRemote: calls.isEmpty || lastReadWasFull,
            heartbeatsUpTo: now.addingTimeInterval(StatusModel.freshSeconds))
    }

    /// Take in one read's result.
    public mutating func apply(_ read: ActivityRead) {
        switch read {
        case .noLog:
            self = ActivityFeed()
        case .problem(let found):
            let streak = found.isPassing ? passingProblems + 1 : 0
            if !found.isPassing {
                self = ActivityFeed()
            }
            problem = found
            passingProblems = streak
        case .snapshot(let snapshot):
            problem = nil
            passingProblems = 0
            hasLog = true
            format = snapshot.format
            heartbeats = snapshot.heartbeats
            refusedRecently = snapshot.refusedRecently
            mayBeBehind = snapshot.mayBeBehind
            if snapshot.file != file {
                // A new file: what was read against the old one doesn't apply.
                let restarting = file != nil
                file = snapshot.file
                calls = []
                lastRemoteCall = nil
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
        let remote =
            ([lastRemoteCall, snapshot.lastRemoteCall].compactMap { $0 }
            + merged.filter { $0.transport == "http" })
            .max { $0.id < $1.id }
        lastRemoteCall = remote.map { updates[$0.id] ?? $0 }
        lastReadWasFull = snapshot.newCalls.count >= ActivityReader.callLimit
        merged += calls.map { updates[$0.id] ?? $0 }
        calls = Array(merged.prefix(ActivityReader.callLimit))
    }
}
