import Foundation

/// Whether the menu bar icon shows its activity dot: for a few seconds after
/// the app sees a call newer than any it saw before.
///
/// Calls already in the log when the app opens don't count, and neither does
/// a new log file starting its ids again.
public struct ActivityPulse: Sendable, Equatable {
    /// How long the dot stays after a new call.
    public static let seconds: TimeInterval = 3

    private var newest: Int64?
    private var seenAt: Date?

    /// A pulse that has seen no calls yet.
    public init() {}

    /// Take in the newest call id after a read. `readLog` is whether the read
    /// found the log: a first read of a log with no calls makes any later
    /// call new.
    public mutating func update(newestID: Int64?, readLog: Bool = true, now: Date) {
        guard let newestID else {
            if newest == nil && readLog { newest = 0 }
            return
        }
        if let newest, newestID > newest { seenAt = now }
        newest = newestID
    }

    /// Whether the dot shows at `now`. A time before the last new call, such
    /// as after the clock was set back, doesn't keep it on.
    public func isOn(at now: Date) -> Bool {
        guard let seenAt, now >= seenAt else { return false }
        return now.timeIntervalSince(seenAt) < Self.seconds
    }
}
