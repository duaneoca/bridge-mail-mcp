/// Which tools the assistant may use. See docs/configuration.md#profiles.
public enum Profile: String, CaseIterable, Sendable {
    /// Read tools only. Where fresh installs start.
    case readOnly = "read_only"
    /// Read tools plus drafts, moves, and flags.
    case organize
    /// Read tools plus the tools switched on one by one.
    case custom
}

/// A tool that can change mail, switched on one by one under the custom profile.
public enum MailTool: String, CaseIterable, Sendable, Comparable {
    /// Save a draft for the user to review and send.
    case createDraft = "create_draft"
    /// Move a message to another folder (never Trash or Spam).
    case moveMessage = "move_message"
    /// Mark messages read, unread, flagged, or unflagged.
    case setFlags = "set_flags"

    /// Orders tools by name, as the settings file lists them.
    public static func < (lhs: MailTool, rhs: MailTool) -> Bool {
        lhs.rawValue < rhs.rawValue
    }
}

/// How the server talks to Bridge.
public enum ImapSecurity: String, Sendable {
    /// Plain connection upgraded with STARTTLS. Bridge's default.
    case starttls
    /// TLS from the start.
    case ssl
}

/// The Bridge connection details. The password stays in the Keychain.
public struct Account: Equatable, Sendable {
    /// The Bridge username for this account.
    public var bridgeUser: String
    /// `127.0.0.1` or `::1`.
    public var imapHost: String
    /// Bridge's IMAP port.
    public var imapPort: Int
    /// STARTTLS or SSL.
    public var imapSecurity: ImapSecurity
    /// The Keychain service name that holds the Bridge password.
    public var keychainService: String

    /// Makes account details. Saving checks them.
    public init(
        bridgeUser: String, imapHost: String, imapPort: Int, imapSecurity: ImapSecurity,
        keychainService: String
    ) {
        self.bridgeUser = bridgeUser
        self.imapHost = imapHost
        self.imapPort = imapPort
        self.imapSecurity = imapSecurity
        self.keychainService = keychainService
    }
}

/// The most a remote caller may do. See docs/configuration.md#remote.
public enum RemoteProfile: String, CaseIterable, Sendable {
    /// Read tools only. The default.
    case readOnly = "read_only"
    /// Read tools plus drafts, moves, and flags.
    case organize
}

/// Remote access settings. A missing section means remote access is off.
public struct RemoteSettings: Equatable, Sendable {
    /// The port the server uses on 127.0.0.1 when the file doesn't say.
    public static let defaultPort = 8765

    /// Whether the remote server answers tool calls.
    public var enabled = false
    /// The public https:// address the tunnel gives, if set.
    public var publicURL: String?
    /// The identity provider's issuer address, if set.
    public var issuer: String?
    /// Token subjects allowed in. Empty lets nobody in.
    public var allowedSubjects: [String] = []
    /// The most a remote caller may do.
    public var maxProfile = RemoteProfile.readOnly
    /// The port the remote server listens on, on 127.0.0.1.
    public var port = RemoteSettings.defaultPort

    /// Remote access as a new section has it: off, nothing set.
    public init() {}

    /// The settings remote access needs before it can be switched on, as the
    /// server names them. Empty when it's ready.
    public var missingForStart: [String] {
        var missing: [String] = []
        if publicURL == nil { missing.append("remote.public_url") }
        if issuer == nil { missing.append("remote.issuer") }
        if allowedSubjects.isEmpty { missing.append("remote.allowed_subjects") }
        return missing
    }
}

/// Which folders the assistant can read. See docs/configuration.md#read.
public enum ReadMode: String, CaseIterable, Sendable {
    /// Every folder.
    case all
    /// Every folder but the hidden ones and the folders inside them, and never
    /// All Mail, Starred, or a label.
    case allExcept = "all_except"
    /// Exactly the folders chosen, and never All Mail.
    case only
}

/// The read section. A missing section means every folder is readable
/// (decision 0029). Each mode keeps its own list, so switching modes never
/// turns a private list into an allowed one.
public struct ReadSettings: Equatable, Sendable {
    /// Which folders the assistant can read.
    public var mode: ReadMode
    /// The folders `allExcept` hides, as Bridge lists them.
    public var hiddenFolders: [String] = []
    /// The folders `only` allows, as Bridge lists them.
    public var readableFolders: [String] = []

    /// A read section with this mode and empty lists.
    public init(mode: ReadMode) {
        self.mode = mode
    }
}

/// Everything in settings.json, as the server reads it.
///
/// Text is kept exactly as written: Swift's `==` treats some differently
/// written text as equal, but the file and the server never do.
public struct Settings: Equatable, Sendable {
    /// When on, every tool refuses.
    public var killSwitch = false
    /// Which tools the assistant may use.
    public var profile = Profile.readOnly
    /// The tools switched on, used only by the custom profile.
    public var enabledTools: Set<MailTool> = []
    /// The Bridge connection, if setup has run.
    public var account: Account?
    /// Extra folders the assistant may not move mail into.
    public var blockedFolders: [String] = []
    /// Whether the activity log records message subjects.
    public var includeSubjects = false
    /// Reserved for the attachment download tool.
    public var downloadDir = "~/Downloads/BridgeMailMCP"
    /// Remote access, if the file has a remote section.
    public var remote: RemoteSettings?
    /// Which folders the assistant can read, if the file has a read section.
    /// Every folder when it doesn't.
    public var read: ReadSettings?

    /// Settings as a fresh install has them: read-only, nothing else set.
    public init() {}
}

extension Settings {
    /// The note at the top of every saved file. The same text as the server's
    /// `ABOUT`; the Python test of files the app wrote checks they match.
    static let about =
        "Settings for bridge-mail-mcp. Every setting is explained at "
        + "https://github.com/duaneoca/bridge-mail-mcp/blob/main/docs/configuration.md "
        + "Edit with care: if this file has any mistake, every tool refuses until it is fixed. "
        + "To change settings safely, use: bridge-mail-mcp settings"

    /// Settings from a document that has passed every rule.
    ///
    /// `tools.download_attachment` is ignored, so a hand-edited `true` can't arm
    /// a tool that hasn't shipped, and is dropped on the next save.
    init(validDocument document: JSONValue) {
        if case .bool(let flag) = document["kill_switch"] { killSwitch = flag }
        if case .string(let name) = document["profile"], let value = Profile(rawValue: name.string)
        {
            profile = value
        }
        if case .object(let members) = document["tools"] {
            for member in members {
                if case .bool(true) = member.value, let tool = MailTool(rawValue: member.key.string)
                {
                    enabledTools.insert(tool)
                }
            }
        }
        if let raw = document["account"], case .string(let user) = raw["bridge_user"],
            case .string(let host) = raw["imap_host"],
            case .integer(let port) = raw["imap_port"], let portNumber = port.intValue,
            case .string(let security) = raw["imap_security"],
            let securityValue = ImapSecurity(rawValue: security.string),
            case .string(let service) = raw["keychain_service"]
        {
            account = Account(
                bridgeUser: user.string, imapHost: host.string, imapPort: portNumber,
                imapSecurity: securityValue, keychainService: service.string)
        }
        if case .array(let items) = document["move"]?["blocked_folders"] {
            blockedFolders = items.compactMap { item in
                if case .string(let text) = item { return text.string }
                return nil
            }
        }
        if case .bool(let flag) = document["activity"]?["include_subjects"] {
            includeSubjects = flag
        }
        if case .string(let text) = document["attachments"]?["download_dir"] {
            downloadDir = text.string
        }
        if let raw = document["remote"] {
            remote = RemoteSettings(validSection: raw)
        }
        if let raw = document["read"] {
            read = ReadSettings(validSection: raw)
        }
    }

    /// The version the file is saved as: the lowest that holds these settings.
    var schemaVersion: Int {
        if read != nil { return SettingsRules.readSchemaVersion }
        if remote != nil { return SettingsRules.remoteSchemaVersion }
        return 1
    }

    /// The document saved to disk, in the order the server writes it.
    var document: JSONValue {
        func text(_ string: String) -> JSONValue { .string(JSONText(string)) }
        func member(_ key: String, _ value: JSONValue) -> JSONMember {
            JSONMember(key: JSONText(key), value: value)
        }
        var members = [
            member("_about", text(Self.about)),
            member(
                "schema_version",
                .integer(JSONInteger(negative: false, digits: String(schemaVersion)))),
            member("kill_switch", .bool(killSwitch)),
            member("profile", text(profile.rawValue)),
            member(
                "tools", .object(enabledTools.sorted().map { member($0.rawValue, .bool(true)) })),
        ]
        if let account {
            let port = JSONInteger(
                negative: account.imapPort < 0, digits: String(account.imapPort.magnitude))
            members.append(
                member(
                    "account",
                    .object([
                        member("bridge_user", text(account.bridgeUser)),
                        member("imap_host", text(account.imapHost)),
                        member("imap_port", .integer(port)),
                        member("imap_security", text(account.imapSecurity.rawValue)),
                        member("keychain_service", text(account.keychainService)),
                    ])))
        }
        members.append(
            member("move", .object([member("blocked_folders", .array(blockedFolders.map(text)))])))
        members.append(
            member("activity", .object([member("include_subjects", .bool(includeSubjects))])))
        members.append(member("attachments", .object([member("download_dir", text(downloadDir))])))
        if let remote {
            var fields = [member("enabled", .bool(remote.enabled))]
            if let url = remote.publicURL { fields.append(member("public_url", text(url))) }
            if let issuer = remote.issuer { fields.append(member("issuer", text(issuer))) }
            fields.append(member("allowed_subjects", .array(remote.allowedSubjects.map(text))))
            fields.append(member("max_profile", text(remote.maxProfile.rawValue)))
            fields.append(
                member(
                    "port",
                    .integer(
                        JSONInteger(
                            negative: remote.port < 0, digits: String(remote.port.magnitude)))))
            members.append(member("remote", .object(fields)))
        }
        if let read {
            members.append(
                member(
                    "read",
                    .object([
                        member("mode", text(read.mode.rawValue)),
                        member("hidden_folders", .array(read.hiddenFolders.map(text))),
                        member("readable_folders", .array(read.readableFolders.map(text))),
                    ])))
        }
        return .object(members)
    }
}

extension RemoteSettings {
    /// Remote settings from a section that has passed every rule.
    init(validSection raw: JSONValue) {
        if case .bool(let flag) = raw["enabled"] { enabled = flag }
        if case .string(let text) = raw["public_url"] { publicURL = text.string }
        if case .string(let text) = raw["issuer"] { issuer = text.string }
        if case .array(let items) = raw["allowed_subjects"] {
            allowedSubjects = items.compactMap { item in
                if case .string(let text) = item { return text.string }
                return nil
            }
        }
        if case .string(let name) = raw["max_profile"],
            let value = RemoteProfile(rawValue: name.string)
        {
            maxProfile = value
        }
        if case .integer(let number) = raw["port"], let value = number.intValue { port = value }
    }
}

extension ReadSettings {
    /// A read section that has passed every rule.
    init(validSection raw: JSONValue) {
        var mode = ReadMode.only
        if case .string(let name) = raw["mode"], let value = ReadMode(rawValue: name.string) {
            mode = value
        }
        self.init(mode: mode)
        hiddenFolders = Self.names(raw["hidden_folders"])
        readableFolders = Self.names(raw["readable_folders"])
    }

    private static func names(_ value: JSONValue?) -> [String] {
        guard case .array(let items) = value else { return [] }
        return items.compactMap { item in
            if case .string(let text) = item { return text.string }
            return nil
        }
    }
}
