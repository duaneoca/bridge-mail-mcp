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
        case aiApp, settings, bridge, certificate, refusals, remote, server
    }

    /// What the line is about.
    public let kind: Kind
    /// Its color.
    public let level: StatusLevel
    /// Plain words. For a problem, the heading of its troubleshooting section.
    public let text: String
    /// A shorter form for the menu and the icon's spoken label, if `text` is long.
    public let shortText: String?
    /// An explanation shown under the text, if it needs one.
    public let detail: String?
    /// When the server found what the line says, for Bridge and the certificate.
    public let checkedAt: Date?

    /// A line.
    public init(
        _ kind: Kind, _ level: StatusLevel, _ text: String, shortText: String? = nil,
        detail: String? = nil, checkedAt: Date? = nil
    ) {
        self.kind = kind
        self.level = level
        self.text = text
        self.shortText = shortText
        self.detail = detail
        self.checkedAt = checkedAt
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
        return worst.shortText ?? worst.text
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

    static let notSetUp = "bridge-mail-mcp isn't set up yet"
    static let settingsProblem =
        "bridge-mail-mcp's settings file has a problem, so every tool refuses until it's fixed"

    static let certificateNotChecked =
        "The server checks this as soon as Bridge is open, unless it's paused. "
        + "This app never connects to Bridge itself."

    /// The status for what was read, at `now`. `remoteStartedAt` and
    /// `remoteStoppedAt` are when the app last switched remote access on and off.
    /// `remoteOtherFolder` is whether the remote server reads other settings.
    /// `runtime` is what putting the server in place left to say, if anything.
    /// `installed` is the server version the app put in place, if it knows one.
    /// `presence` is why the app couldn't hold `app.lock`, if it couldn't.
    public static func evaluate(
        feed: ActivityFeed, settings: LoadedSettings, now: Date, remoteStartedAt: Date? = nil,
        remoteStoppedAt: Date? = nil, remoteOtherFolder: Bool = false,
        runtime: RuntimeStatus? = nil, installed: ReleaseVersion? = nil,
        presence: AppPresence.Failure? = nil
    ) -> AppStatus {
        var lines: [StatusLine] = []
        if let presence {
            lines.append(
                StatusLine(
                    .server, .problem, "The assistant's tools are off because of app.lock",
                    shortText: "The assistant's tools are off",
                    detail: presence.message
                        + " While the app can't hold this file, every tool refuses, as if the app were closed."
                ))
        }
        if let runtime { lines.append(runtime.line) }
        let fresh = feed.heartbeats.filter { beat in
            guard let seen = beat.lastSeen else { return false }
            // A row from the future by more than a few seconds isn't trusted either.
            return abs(seen.timeIntervalSince(now)) <= freshSeconds
        }

        // AI app: the servers AI apps start. The remote server has its own line.
        let local = fresh.filter { $0.transport == "stdio" }
        // A version that isn't a plain release, such as a build from source,
        // is never called older.
        let oldest = installed.flatMap { installed in
            local.compactMap { ReleaseVersion($0.version) }.filter { $0 < installed }.min()
        }
        if let problem = feed.shownProblem {
            lines.append(StatusLine(.aiApp, .problem, problem.message))
        } else if let oldest, let installed {
            lines.append(
                StatusLine(
                    .aiApp, .notice, "An AI app is still running bridge-mail-mcp \(oldest)",
                    shortText: "An AI app is running an older version",
                    detail:
                        "This Mac has \(installed). Quit the AI app and open it again to use it."
                ))
        } else if local.isEmpty && fresh.contains(where: { $0.transport == "http" }) {
            // Remote use alone is normal: don't keep the icon red for it,
            // which would hide every other red line.
            lines.append(
                StatusLine(.aiApp, .unknown, "No AI app on this Mac is running bridge-mail-mcp"))
        } else if local.isEmpty {
            lines.append(StatusLine(.aiApp, .problem, "No AI app is running bridge-mail-mcp"))
        } else if local.count == 1 {
            lines.append(StatusLine(.aiApp, .good, "An AI app is running bridge-mail-mcp"))
        } else {
            lines.append(
                StatusLine(.aiApp, .good, "\(local.count) AI apps are running bridge-mail-mcp"))
        }

        // Settings: the app's own read of settings.json, unless a running
        // server says every tool refuses, which wins. (A server re-reads the
        // file every 2 seconds, so right after a fix this can lag that long.)
        let serverStates = Set(fresh.compactMap(\.settingsState))
        switch settings {
        case .missing:
            lines.append(StatusLine(.settings, .problem, notSetUp))
        case .invalid:
            lines.append(StatusLine(.settings, .problem, settingsProblem))
        case .valid where serverStates.contains(.invalid):
            lines.append(StatusLine(.settings, .problem, settingsProblem))
        case .valid where serverStates.contains(.missing):
            lines.append(StatusLine(.settings, .problem, notSetUp))
        case .valid(let current):
            if current.killSwitch {
                lines.append(
                    StatusLine(.settings, .notice, "bridge-mail-mcp is paused by the user"))
            } else {
                // The color and the menu's words are about the profile alone.
                lines.append(
                    StatusLine(
                        .settings, current.profile == .readOnly ? .notice : .good,
                        CallerAccess.permissionsLine(current, otherFolder: remoteOtherFolder),
                        shortText: CallerAccess.name(current.profile)))
            }
        }

        // Bridge and certificate: any running server's failure counts, so one
        // server's good result can't hide another's bad one, whatever times
        // the rows claim.
        // The time shown is the newest one among the rows that say it, and
        // only if it isn't in the future.
        func newest(_ beats: [ServerBeat], _ time: (ServerBeat) -> Date?) -> Date? {
            beats.compactMap(time).filter { $0 <= now.addingTimeInterval(freshSeconds) }.max()
        }
        let unreachable = fresh.filter { $0.bridgeReachable == false }
        let reachable = fresh.filter { $0.bridgeReachable == true }
        let bridgeDown = !unreachable.isEmpty
        if bridgeDown {
            lines.append(
                StatusLine(
                    .bridge, .problem, "Can't reach Proton Mail Bridge",
                    checkedAt: newest(unreachable, \.bridgeCheckedAt)))
        } else if !reachable.isEmpty {
            lines.append(
                StatusLine(
                    .bridge, .good, "Bridge is reachable",
                    checkedAt: newest(reachable, \.bridgeCheckedAt)))
        } else {
            lines.append(StatusLine(.bridge, .unknown, "Not checked yet"))
        }

        let mismatched = fresh.filter { $0.pinOK == false }
        let matched = fresh.filter { $0.pinOK == true }
        if !mismatched.isEmpty {
            lines.append(
                StatusLine(
                    .certificate, .problem,
                    "Bridge's certificate didn't match the last time the server connected",
                    checkedAt: newest(mismatched, \.pinCheckedAt)))
        } else if !matched.isEmpty {
            if bridgeDown {
                // An old match says nothing about whatever answers now.
                lines.append(
                    StatusLine(
                        .certificate, .unknown, "Not checked since Bridge became unreachable"))
            } else {
                lines.append(
                    StatusLine(
                        .certificate, .good, "Matches the certificate you trusted",
                        checkedAt: newest(matched, \.pinCheckedAt)))
            }
        } else {
            lines.append(
                StatusLine(
                    .certificate, .unknown, "Not checked yet", detail: certificateNotChecked))
        }

        if let remote = RemoteStatus.line(
            feed: feed, settings: settings, startedAt: remoteStartedAt,
            stoppedAt: remoteStoppedAt, now: now)
        {
            lines.append(remote)
        }
        if feed.refusedRecently {
            lines.append(StatusLine(.refusals, .notice, "A call was refused in the last 5 minutes"))
        }
        if feed.mayBeBehind && !fresh.isEmpty {
            lines.append(
                StatusLine(.refusals, .notice, "The activity list may be missing the newest calls"))
        }
        return AppStatus(lines: lines)
    }
}
