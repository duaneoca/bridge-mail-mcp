import Foundation

/// How a status line, or the whole app, looks. Higher is worse.
public enum StatusLevel: Int, Sendable, Comparable {
    /// Not known yet, such as Bridge before the server first checked it. Counts as good.
    case unknown = 0
    case good = 1
    /// Yellow: working, with something to know.
    case notice = 2
    /// Red: something needs fixing.
    case problem = 3

    /// Worse levels compare higher.
    public static func < (lhs: StatusLevel, rhs: StatusLevel) -> Bool {
        lhs.rawValue < rhs.rawValue
    }
}

/// One line of the Status section.
public struct StatusLine: Sendable, Equatable {
    /// Which part of the setup a line is about.
    public enum Kind: Sendable, Equatable {
        case aiApp, settings, bridge, certificate, refusals
    }

    /// What the line is about.
    public let kind: Kind
    /// Its color.
    public let level: StatusLevel
    /// Plain words. For a problem, the heading of its troubleshooting section.
    public let text: String

    /// A line.
    public init(_ kind: Kind, _ level: StatusLevel, _ text: String) {
        self.kind = kind
        self.level = level
        self.text = text
    }
}

/// Everything the icon, menu, and Status section show.
public struct AppStatus: Sendable, Equatable {
    /// The Status section's lines, in order.
    public let lines: [StatusLine]

    /// The icon's color: the worst line. Unknown counts as good.
    public var level: StatusLevel { max(.good, lines.map(\.level).max() ?? .good) }

    /// The menu's one-line status: the worst line's words, or that all is well.
    public var summary: String {
        guard level > .good, let worst = lines.first(where: { $0.level == level }) else {
            return "Working"
        }
        return worst.text
    }

    /// What VoiceOver reads for the icon.
    public var accessibilityLabel: String {
        switch level {
        case .unknown, .good: return "bridge-mail-mcp: working"
        case .notice: return "bridge-mail-mcp: working, with something to know: " + summary
        case .problem: return "bridge-mail-mcp: needs fixing: " + summary
        }
    }
}

/// Works out the status from what the app read (SPEC section 8).
public enum StatusModel {
    /// A heartbeat row counts when it was written within this many seconds.
    public static let freshSeconds: TimeInterval = 10

    /// The status for what was read, at `now`.
    public static func evaluate(
        feed: ActivityFeed, settings: LoadedSettings, now: Date
    ) -> AppStatus {
        var lines: [StatusLine] = []
        let fresh = feed.heartbeats.filter { beat in
            guard let seen = beat.lastSeen else { return false }
            // A row from the future by more than a few seconds isn't trusted either.
            return abs(seen.timeIntervalSince(now)) <= freshSeconds
        }

        // AI app
        if let problem = feed.problem, !problem.isPassing {
            lines.append(StatusLine(.aiApp, .problem, problem.message))
        } else if fresh.isEmpty {
            lines.append(StatusLine(.aiApp, .problem, "No AI app is running bridge-mail-mcp"))
        } else if fresh.count == 1 {
            lines.append(StatusLine(.aiApp, .good, "An AI app is running bridge-mail-mcp"))
        } else {
            lines.append(
                StatusLine(.aiApp, .good, "\(fresh.count) AI apps are running bridge-mail-mcp"))
        }

        // Settings, from the app's own read of settings.json
        switch settings {
        case .missing:
            lines.append(StatusLine(.settings, .problem, "bridge-mail-mcp isn't set up yet"))
        case .invalid:
            lines.append(
                StatusLine(
                    .settings, .problem,
                    "bridge-mail-mcp's settings file has a problem, so every tool refuses until it's fixed"
                ))
        case .valid(let current):
            if current.killSwitch {
                lines.append(
                    StatusLine(.settings, .notice, "bridge-mail-mcp is paused by the user"))
            } else {
                switch current.profile {
                case .readOnly: lines.append(StatusLine(.settings, .notice, "Read only"))
                case .organize: lines.append(StatusLine(.settings, .good, "Organize"))
                case .custom: lines.append(StatusLine(.settings, .good, "Custom"))
                }
            }
        }

        // Bridge: the newest check among running servers
        let bridge = newest(fresh.filter { $0.bridgeReachable != nil }, by: \.bridgeCheckedAt)
        let bridgeDown = bridge?.bridgeReachable == false
        switch bridge?.bridgeReachable {
        case true?: lines.append(StatusLine(.bridge, .good, "Bridge is reachable"))
        case false?: lines.append(StatusLine(.bridge, .problem, "Can't reach Proton Mail Bridge"))
        case nil: lines.append(StatusLine(.bridge, .unknown, "Not checked yet"))
        }

        // Certificate: the newest check among running servers
        let pin = newest(fresh.filter { $0.pinOK != nil }, by: \.pinCheckedAt)
        switch pin?.pinOK {
        case false?:
            lines.append(
                StatusLine(
                    .certificate, .problem,
                    "Bridge's certificate didn't match the last time the server connected"))
        case true? where bridgeDown:
            // An old match says nothing about whatever answers now.
            lines.append(
                StatusLine(.certificate, .unknown, "Not checked since Bridge became unreachable"))
        case true?:
            lines.append(StatusLine(.certificate, .good, "Matches the certificate you trusted"))
        case nil:
            lines.append(StatusLine(.certificate, .unknown, "Not checked yet"))
        }

        if feed.refusedRecently {
            lines.append(StatusLine(.refusals, .notice, "A call was refused in the last 5 minutes"))
        }
        return AppStatus(lines: lines)
    }

    /// The beat with the latest time in `key`, ignoring beats without one.
    private static func newest(_ beats: [ServerBeat], by key: KeyPath<ServerBeat, Date?>)
        -> ServerBeat?
    {
        beats.compactMap { beat in beat[keyPath: key].map { (beat, $0) } }.max { $0.1 < $1.1 }?.0
    }
}
