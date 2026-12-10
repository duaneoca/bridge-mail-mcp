import Foundation

// What the app reads from activity.db. Every value comes from a file any
// process running as the user can write, so text is escaped and capped again
// (DisplayText) and anything of the wrong type or shape is dropped.

/// How a call ended, or `running` while the server hasn't finished it.
public enum CallOutcome: String, Sendable, Equatable {
    case running, ok, refused, error
}

/// One tool call from the `calls` table.
public struct ActivityCall: Sendable, Equatable, Identifiable {
    /// The row's id. Higher is newer.
    public let id: Int64
    /// Nil when the stored time can't be read.
    public let startedAt: Date?
    /// `stdio` or `http`.
    public let transport: String
    /// Who called, as the server names it.
    public let caller: String
    /// The tool's name.
    public let tool: String
    /// Whether the guard let the call run.
    public let allowed: Bool
    /// The refusal code, only if it has the shape the server writes.
    public let reasonCode: String?
    /// Whether the call could change mail.
    public let isWrite: Bool
    /// The folder it used, if any.
    public let folder: String?
    /// How many messages it touched.
    public let messageCount: Int64?
    /// The subject, only when the user turned subjects on.
    public let subject: String?
    /// How it ended.
    public let outcome: CallOutcome
    /// A short count-style summary.
    public let summary: String?
    /// How long it took.
    public let durationMS: Int64?

    /// Whether it came over the remote transport.
    public var isRemote: Bool { transport == "http" }

    /// The reason in plain words, for a refused call.
    public var reasonText: String? {
        guard outcome == .refused || !allowed else { return nil }
        return RefusalReasons.text(for: reasonCode)
    }
}

/// What a server says its settings file means.
public enum ServerSettingsState: String, Sendable, Equatable {
    case ok, paused, missing, invalid
}

/// One running server's row from the `heartbeat` table.
public struct ServerBeat: Sendable, Equatable {
    /// The server's process id.
    public let pid: Int64
    /// When it started.
    public let startedAt: Date?
    /// When it last wrote its row.
    public let lastSeen: Date?
    /// Its version.
    public let version: String
    /// `stdio` or `http`.
    public let transport: String
    /// What it says the settings file means.
    public let settingsState: ServerSettingsState?
    /// Its profile, when the settings are usable.
    public let profile: String?
    /// Whether Bridge's port answered at the last check.
    public let bridgeReachable: Bool?
    /// When it last checked Bridge.
    public let bridgeCheckedAt: Date?
    /// Always nil in a format 1 log, which has no certificate columns.
    public let pinOK: Bool?
    /// When the certificate result was found.
    public let pinCheckedAt: Date?
    /// Remote requests refused for authentication since an HTTP server
    /// started. Nil for a stdio server, and in a format 1 or 2 log.
    public let remoteRejectedCount: Int64?
    /// When the newest of those was refused.
    public let remoteRejectedAt: Date?

    /// A row.
    public init(
        pid: Int64, startedAt: Date?, lastSeen: Date?, version: String, transport: String,
        settingsState: ServerSettingsState?, profile: String?, bridgeReachable: Bool?,
        bridgeCheckedAt: Date?, pinOK: Bool?, pinCheckedAt: Date?,
        remoteRejectedCount: Int64? = nil, remoteRejectedAt: Date? = nil
    ) {
        self.pid = pid
        self.startedAt = startedAt
        self.lastSeen = lastSeen
        self.version = version
        self.transport = transport
        self.settingsState = settingsState
        self.profile = profile
        self.bridgeReachable = bridgeReachable
        self.bridgeCheckedAt = bridgeCheckedAt
        self.pinOK = pinOK
        self.pinCheckedAt = pinCheckedAt
        self.remoteRejectedCount = remoteRejectedCount
        self.remoteRejectedAt = remoteRejectedAt
    }
}

/// Which file was read, so a log the server set aside and replaced is noticed.
public struct FileIdentity: Sendable, Equatable {
    /// The file's device.
    public let device: UInt64
    /// The file's inode.
    public let inode: UInt64
}

/// What one read returned.
public struct ActivitySnapshot: Sendable, Equatable {
    /// Which file was read.
    public let file: FileIdentity
    /// Its format: 1 to 3, or 0 while a server creates it.
    public let format: Int
    /// Every server's row.
    public let heartbeats: [ServerBeat]
    /// Calls after the requested id, newest first, at most `ActivityReader.callLimit`.
    public let newCalls: [ActivityCall]
    /// The current state of calls that were still running.
    public let updatedCalls: [ActivityCall]
    /// Whether any call was refused since the requested time.
    public let refusedRecently: Bool
    /// True when the file was read as unchanging while a `-wal` with content
    /// sat beside it, so the newest calls may be missing.
    public internal(set) var mayBeBehind = false
    /// The newest remote call, when the request asked for it.
    public internal(set) var lastRemoteCall: ActivityCall?
}

/// Why the activity log couldn't be read.
public struct ActivityProblem: Error, Sendable, Equatable {
    /// What went wrong.
    public enum Kind: Sendable, Equatable {
        /// A link, a second name, or someone else's file: never read.
        case unsafe
        case damaged
        case newerFormat
        /// Its tables aren't the ones the server makes, or reading it took too long.
        case wrongShape
        /// Another process held it, or a server started during the read. Try again.
        case busy
        case unreadable
    }

    /// What went wrong.
    public let kind: Kind
    /// Plain words for the app, starting with the troubleshooting heading.
    public let message: String

    /// True for a problem that usually clears by the next read.
    public var isPassing: Bool { kind == .busy }

    init(_ kind: Kind, _ detail: String? = nil) {
        self.kind = kind
        let heading: String
        switch kind {
        case .newerFormat:
            heading = "The activity log was made by a newer version of bridge-mail-mcp"
        default: heading = "The activity log can't be read"
        }
        if let detail {
            self.message = heading + " (" + DisplayText.clean(detail, limit: 200) + ")"
        } else {
            self.message = heading
        }
    }
}

/// The result of reading the activity log once.
public enum ActivityRead: Sendable, Equatable {
    /// There's no activity.db: no server has run yet.
    case noLog
    case snapshot(ActivitySnapshot)
    case problem(ActivityProblem)
}
