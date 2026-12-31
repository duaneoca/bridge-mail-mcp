import Foundation

/// The server's `bridge-mail-mcp app ...` commands, which the Setup tab runs
/// for anything that needs Bridge or the Keychain (decisions/0024).
///
/// The app never talks to Bridge or the Keychain itself (hard rule 10). It
/// runs the installed runtime's Python by its fixed path, with fixed
/// arguments, no shell, and a time limit, and reads one JSON object from its
/// output. The only things it sends are the exported certificate and the
/// Bridge password, both on standard input, which is then closed: the
/// password is never in arguments, the environment, a file, or a log
/// (hard rule 7).
public struct ServerCommands: Sendable {
    /// The Python that runs the server: `runtime/current/bin/python3`.
    public let python: String
    /// The data folder, passed as `BRIDGE_MAIL_MCP_HOME` so the commands use
    /// the same settings as the app.
    public let dataFolder: String
    let run: Runner

    /// Runs a program with arguments, environment, standard input, and a
    /// time limit. Throws `RemoteServiceError` if it couldn't be run.
    public typealias Runner =
        @Sendable (
            _ program: String, _ arguments: [String], _ environment: [String: String],
            _ input: Data?, _ seconds: TimeInterval
        ) throws -> (status: Int32, output: Data)

    /// Time limits. Storing the password can wait for the user to unlock
    /// the Keychain; checking logs in to Bridge once.
    static let quickSeconds: TimeInterval = 45
    static let checkSeconds: TimeInterval = 120
    /// More than the server's own worst case (120 seconds for `security`
    /// and 30 to read the password back), so the app doesn't report a
    /// failure for a password that was stored after all.
    static let passwordSeconds: TimeInterval = 200
    /// The largest exported certificate file sent; the server refuses more.
    public static let maxExportedBytes = 64 * 1024

    /// Commands run by `python`, for the settings in `dataFolder`. `run` is
    /// replaceable for tests.
    public init(python: String, dataFolder: String, run: @escaping Runner = ServerCommands.launch) {
        self.python = python
        self.dataFolder = dataFolder
        self.run = run
    }

    /// Run with `RemoteService.capture`: no shell, only the given environment.
    public static func launch(
        _ program: String, _ arguments: [String], _ environment: [String: String],
        _ input: Data?, _ seconds: TimeInterval
    ) throws -> (status: Int32, output: Data) {
        let captured = try RemoteService.capture(
            program, arguments, environment: environment, input: input, seconds: seconds)
        return (captured.status, captured.output)
    }

    /// Whether the runtime is in place. Builds from source carry none.
    public var isAvailable: Bool { FileManager.default.isExecutableFile(atPath: python) }

    // MARK: Commands

    /// `app check`: each part of the setup, one result each.
    public func check() throws -> CheckReport {
        // A check that finds a problem answers `ok: false` with its results.
        let answer = try call(["check"], seconds: Self.checkSeconds, reportsProblems: true)
        guard let items = answer["results"] as? [[String: Any]] else { throw Self.unreadable }
        let results = items.compactMap { item -> CheckReport.Item? in
            guard let key = item["key"] as? String, let name = item["name"] as? String,
                let ok = item["ok"] as? Bool
            else { return nil }
            return CheckReport.Item(key: key, name: name, ok: ok, note: item["note"] as? String)
        }
        guard results.count == items.count, !results.isEmpty else { throw Self.unreadable }
        return CheckReport(items: results)
    }

    /// `app certificate`: the certificate Bridge presents and whether it is
    /// trusted, compared with `exported` (the file from Bridge) if given.
    public func certificate(exported: Data?) throws -> CertificateReport {
        var arguments = ["certificate"]
        if exported != nil { arguments.append("--compare") }
        let answer = try call(arguments, input: exported, seconds: Self.quickSeconds)
        guard let fingerprint = answer["fingerprint"] as? String,
            CertificateReport.isFingerprint(fingerprint),
            let trusted = answer["trusted"] as? Bool
        else { throw Self.unreadable }
        var match: Bool?
        if exported != nil {
            guard let compared = answer["exported"] as? [String: Any],
                let matches = compared["matches"] as? Bool
            else { throw Self.unreadable }
            match = matches
        }
        let pinned = answer["pinned_fingerprint"] as? String
        return CertificateReport(
            fingerprint: fingerprint, trusted: trusted,
            pinnedFingerprint: pinned.flatMap { CertificateReport.isFingerprint($0) ? $0 : nil },
            pinProblem: answer["pin_problem"] as? String, exportedMatches: match)
    }

    /// `app trust`: trust Bridge's certificate, only if it still has the
    /// fingerprint the user was shown (decisions/0025).
    public func trust(fingerprint: String) throws {
        guard CertificateReport.isFingerprint(fingerprint) else { throw Self.unreadable }
        _ = try call(["trust", "--fingerprint", fingerprint], seconds: Self.quickSeconds)
    }

    /// `app store-password`: store the Bridge password in the Keychain for
    /// the account in the settings. The password goes only to standard input.
    public func storePassword(_ password: String) throws {
        var bytes = Data(password.utf8)
        bytes.append(0x0A)
        // Best effort only: other copies of the password may stay in memory
        // until the app reuses it. It never leaves the process except on the pipe.
        defer { bytes.resetBytes(in: 0..<bytes.count) }
        _ = try call(["store-password"], input: bytes, seconds: Self.passwordSeconds)
    }

    /// `app repair`: pause, and replace an invalid settings file with a
    /// paused one that keeps only its account, after backing it up.
    public func repair() throws -> RepairReport {
        let answer = try call(["repair"], seconds: Self.quickSeconds)
        guard let kept = answer["kept_account"] as? Bool,
            let nothingReadable = answer["nothing_readable"] as? Bool
        else { throw Self.unreadable }
        // A name this app wouldn't make is an answer it can't trust, not "no backup".
        let backup = answer["backup"] as? String
        if let backup, !RepairReport.isBackupName(backup) { throw Self.unreadable }
        guard backup != nil || answer["backup"] is NSNull else { throw Self.unreadable }
        return RepairReport(backup: backup, keptAccount: kept, nothingReadable: nothingReadable)
    }

    /// `app folders`: every folder Bridge lists, for the private folder
    /// picker. Logs in to Bridge, as `check` does.
    public func folders() throws -> FolderListing {
        let answer = try call(["folders"], seconds: Self.checkSeconds)
        guard let items = answer["folders"] as? [[String: Any]], let more = answer["more"] as? Bool
        else { throw Self.unreadable }
        let folders = try items.map { item -> ListedFolder in
            guard let name = item["name"] as? String, !name.isEmpty,
                let selectable = item["selectable"] as? Bool,
                let inAllExcept = item["in_all_except"] as? Bool,
                let inOnly = item["in_only"] as? Bool
            else { throw Self.unreadable }
            return ListedFolder(
                name: name, selectable: selectable, inAllExcept: inAllExcept, inOnly: inOnly)
        }
        return FolderListing(folders: folders, more: more)
    }

    // MARK: Running

    static let unreadable = ServerCommandError.refused(
        code: "unreadable", message: "The server's answer couldn't be read.")

    /// The environment: nothing the app inherited, only where the settings
    /// and the user's home are, so `security` finds the user's Keychain.
    var environment: [String: String] {
        [
            "HOME": UserHome.path, "BRIDGE_MAIL_MCP_HOME": dataFolder, "PATH": "/usr/bin:/bin",
            "LANG": "en_US.UTF-8",
        ]
    }

    /// Run one command and return its answer when `ok` is true.
    /// With `reportsProblems`, an answer with `ok: false` and no `error`
    /// is a report, not a refusal.
    func call(
        _ arguments: [String], input: Data? = nil, seconds: TimeInterval,
        reportsProblems: Bool = false
    ) throws -> [String: Any] {
        guard isAvailable else { throw ServerCommandError.notInstalled }
        let result: (status: Int32, output: Data)
        do {
            result = try run(
                python, ["-I", "-B", "-m", "bridge_mail_mcp", "app"] + arguments, environment,
                input, seconds)
        } catch let error as RemoteServiceError {
            if case .couldNotRun(let why) = error { throw ServerCommandError.couldNotRun(why) }
            throw ServerCommandError.couldNotRun(error.message)
        }
        // One JSON object on one line; anything else isn't an answer.
        let line = result.output.split(separator: 0x0A).first ?? Data()
        guard let answer = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
            let ok = answer["ok"] as? Bool
        else { throw Self.unreadable }
        guard ok || (reportsProblems && answer["error"] == nil) else {
            let code = answer["error"] as? String ?? "failed"
            let message = answer["message"] as? String ?? "It didn't work."
            throw ServerCommandError.refused(
                code: String(code.prefix(40)), message: String(message.prefix(1_000)))
        }
        return answer
    }
}

/// What `app check` found.
public struct CheckReport: Sendable, Equatable {
    /// One part of the setup.
    public struct Item: Sendable, Equatable, Identifiable {
        /// A fixed key: settings, password, pin, reachable, matches, login.
        public let key: String
        /// What was checked, in words.
        public let name: String
        /// Whether it is fine.
        public let ok: Bool
        /// A note, or for a problem what to do.
        public let note: String?
        /// The key, so each part shows once.
        public var id: String { key }
    }

    /// Each part, in order.
    public let items: [Item]

    /// Whether every part is fine.
    public var allOK: Bool { items.allSatisfy(\.ok) }
}

/// What `app repair` did.
public struct RepairReport: Sendable, Equatable {
    /// The backup's file name in the data folder, if the file was invalid.
    public let backup: String?
    /// Whether the account was kept from the invalid file.
    public let keptAccount: Bool
    /// Whether no folder is readable now, because the invalid file's choice
    /// of folders couldn't be told.
    public let nothingReadable: Bool

    /// A backup name as the server makes it: no folder, nothing to escape.
    static func isBackupName(_ name: String) -> Bool {
        let prefix = "settings.json.invalid-"
        return name.hasPrefix(prefix) && name.count <= 80
            && name.dropFirst(prefix.count).allSatisfy {
                $0.isASCII && ($0.isNumber || $0.isUppercase || $0 == "-")
            }
    }
}

/// What `app certificate` found.
public struct CertificateReport: Sendable, Equatable {
    /// The SHA-256 fingerprint of the certificate Bridge presents, as
    /// 32 pairs of hex digits separated by colons.
    public let fingerprint: String
    /// Whether it is the certificate already trusted.
    public let trusted: Bool
    /// The trusted certificate's fingerprint, if one is trusted.
    public let pinnedFingerprint: String?
    /// Why the trusted certificate can't be used, if it can't.
    public let pinProblem: String?
    /// Whether the exported file matches, when one was compared.
    public let exportedMatches: Bool?

    /// A certificate fingerprint as the server writes it.
    static func isFingerprint(_ text: String) -> Bool {
        let pairs = text.split(separator: ":", omittingEmptySubsequences: false)
        return pairs.count == 32
            && pairs.allSatisfy { pair in
                pair.count == 2
                    && pair.allSatisfy { $0.isASCII && $0.isHexDigit && !$0.isLowercase }
            }
    }
}

/// Why a server command didn't do what was asked.
public enum ServerCommandError: Error, Equatable, Sendable {
    /// The app carries no server: a build from source.
    case notInstalled
    /// It couldn't be run, or took too long.
    case couldNotRun(String)
    /// The command refused: its fixed code and its message.
    case refused(code: String, message: String)

    /// The command's fixed code, if it refused.
    public var code: String? {
        if case .refused(let code, _) = self { return code }
        return nil
    }

    /// What to tell the user.
    public var message: String {
        switch self {
        case .notInstalled:
            return "This copy of the app has no server to run. Use a release build, "
                + "or run setup in Terminal."
        case .couldNotRun(let why):
            return "The server couldn't be run (\(why))."
        case .refused(_, let message):
            return message
        }
    }
}
