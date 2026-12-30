import Darwin
import Foundation

/// The launchd agent that runs the remote server, as
/// `bridge-mail-mcp remote register` writes it (decisions/0019).
///
/// The app never builds a command line from anything it read. It runs only
/// `/bin/launchctl`, without a shell, with the fixed label, the user's ID, and
/// the fixed plist path, and it never reads the plist's contents. Loading and
/// unloading follow the CLI's `remote start` and `remote stop` step for step:
/// unload waits until launchd lets the agent go, and a loaded agent that isn't
/// running is unloaded and loaded fresh rather than kickstarted, which would
/// wait out launchd's 30-second restart throttle.
public struct RemoteService: Sendable {
    /// The agent's launchd label.
    public static let label = "io.github.duaneoca.bridge-mail-mcp.remote"
    /// The only program the app runs.
    public static let launchctl = "/bin/launchctl"
    /// The longest one launchctl run may take.
    static let commandSeconds: TimeInterval = 15
    /// How long unloading waits for launchd to let the agent go.
    static let unloadSeconds: TimeInterval = 10
    static let pollSeconds: TimeInterval = 0.1
    /// launchctl's exit statuses for "not loaded": 113 from print, 3 from bootout.
    static let notLoaded: Set<Int32> = [3, 113]

    /// The command that registers the agent, for when it isn't registered.
    public static let registerCommand =
        "cd ~/bridge-mail-mcp/server && uv run bridge-mail-mcp remote register"

    /// What one launchctl run gave back.
    public struct Output: Sendable, Equatable {
        /// Its exit status.
        public let status: Int32
        /// Its error output, or its output if that was empty.
        public let text: String

        /// An output.
        public init(status: Int32, text: String) {
            self.status = status
            self.text = text
        }
    }

    /// Runs launchctl with the given arguments. Throws `RemoteServiceError`
    /// if it couldn't be run or took too long.
    public typealias Runner = @Sendable ([String]) throws -> Output

    /// What launchd says about a loaded agent.
    public struct Loaded: Sendable, Equatable {
        /// Whether the server process is running.
        public let running: Bool
        /// Its process ID, while running.
        public let pid: Int64?
        /// How the last run ended, as launchctl words it.
        public let lastExit: String?
        /// The data folder the service was given with `BRIDGE_MAIL_MCP_HOME`
        /// (by `remote register` run with it set), or nil for the default.
        /// launchctl's text, so untrusted: shown only after DisplayText.clean.
        public var dataFolder: String? = nil
        /// Whether the service's own `environment` block was found, so that
        /// a nil `dataFolder` means the default rather than "couldn't tell".
        public var environmentFound = false
    }

    /// Where the plist is.
    public let plistPath: String
    let uid: uid_t
    let run: Runner
    let sleep: @Sendable (TimeInterval) -> Void

    /// A service for the plist at `plistPath`. `run` and `sleep` are
    /// replaceable for tests.
    public init(
        plistPath: String, uid: uid_t = getuid(), run: @escaping Runner = RemoteService.launch,
        sleep: @escaping @Sendable (TimeInterval) -> Void = { Thread.sleep(forTimeInterval: $0) }
    ) {
        self.plistPath = plistPath
        self.uid = uid
        self.run = run
        self.sleep = sleep
    }

    /// The service for this user: `~/Library/LaunchAgents/<label>.plist`,
    /// with the home folder from the user database (see `UserHome`).
    public static func standard() -> RemoteService {
        RemoteService(plistPath: UserHome.path + "/Library/LaunchAgents/\(label).plist")
    }

    var domain: String { "gui/\(uid)" }
    var target: String { "\(domain)/\(Self.label)" }

    /// Whether `remote register` has written the plist: a regular file this
    /// user owns. A link isn't one `register` wrote (it replaces links), so
    /// launchctl is never pointed at whatever a link leads to.
    public var isRegistered: Bool {
        var info = stat()
        guard lstat(plistPath, &info) == 0 else { return false }
        return info.st_mode & S_IFMT == S_IFREG && info.st_uid == uid
    }

    /// Whether the plist gives the server its own data folder
    /// (`BRIDGE_MAIL_MCP_HOME`, from `remote register` run with it set).
    /// Read only to decide to leave such a service alone, never to run
    /// anything from it: a plist that is too big or unreadable counts as
    /// not setting one.
    public var plistSetsDataFolder: Bool {
        guard isRegistered, let handle = FileHandle(forReadingAtPath: plistPath) else {
            return false
        }
        defer { try? handle.close() }
        guard let data = try? handle.read(upToCount: 64 * 1024 + 1), data.count <= 64 * 1024,
            let document = try? PropertyListSerialization.propertyList(from: data, format: nil)
                as? [String: Any],
            let environment = document["EnvironmentVariables"] as? [String: Any]
        else { return false }
        return environment["BRIDGE_MAIL_MCP_HOME"] != nil
    }

    /// The agent's state, or nil if launchd hasn't loaded it.
    public func loaded() throws -> Loaded? {
        let result = try run(["print", target])
        if Self.notLoaded.contains(result.status) { return nil }
        guard result.status == 0 else { throw RemoteServiceError.failed("print", result) }
        return Self.parse(result.text)
    }

    /// The agent's own fields from `launchctl print`. Nested blocks (one tab
    /// deeper) repeat `state =` for other things, so only lines one tab deep
    /// count, and only the first of each.
    static func parse(_ text: String) -> Loaded {
        var fields: [String: String] = [:]
        // The service's own variables (from the plist) win over those it
        // inherits (`launchctl setenv`); other blocks, such as `arguments`,
        // don't count.
        var own: String?
        var inherited: String?
        var environmentFound = false
        var block: String?
        let variable = "\t\tBRIDGE_MAIL_MCP_HOME => "
        for line in text.split(separator: "\n", omittingEmptySubsequences: false) {
            if line == "\tenvironment = {" {
                block = "own"
                environmentFound = true
            } else if line == "\tinherited environment = {" {
                block = "inherited"
            } else if line.hasPrefix("\t"), !line.hasPrefix("\t\t") {
                block = nil  // `\t}` or the next field ends the block
            } else if let current = block, line.hasPrefix(variable) {
                let value = String(line.dropFirst(variable.count))
                if current == "own", own == nil, !value.isEmpty { own = value }
                if current == "inherited", inherited == nil, !value.isEmpty { inherited = value }
            }
            guard line.hasPrefix("\t"), !line.hasPrefix("\t\t") else { continue }
            let body = line.dropFirst()
            for name in ["state", "pid", "last exit code"] where fields[name] == nil {
                let prefix = name + " = "
                if body.hasPrefix(prefix) {
                    let value = body.dropFirst(prefix.count)
                    if !value.isEmpty { fields[name] = String(value) }
                }
            }
        }
        return Loaded(
            running: fields["state"] == "running",
            pid: fields["pid"].flatMap { Int64($0) }.flatMap { $0 > 0 ? $0 : nil },
            lastExit: fields["last exit code"], dataFolder: own ?? inherited,
            environmentFound: environmentFound)
    }

    /// Start the server. False if it was already running.
    ///
    /// A loaded agent that isn't running is unloaded, then loaded fresh.
    @discardableResult
    public func load() throws -> Bool {
        guard isRegistered else { throw RemoteServiceError.notRegistered }
        if let state = try loaded() {
            if state.running { return false }
            try unload()
        }
        let result = try run(["bootstrap", domain, plistPath])
        guard result.status == 0 else { throw RemoteServiceError.failed("bootstrap", result) }
        return true
    }

    /// Stop the server and unload the agent, then wait until launchd has let
    /// it go, so a load straight after works. False if it wasn't loaded.
    @discardableResult
    public func unload() throws -> Bool {
        let result = try run(["bootout", target])
        if Self.notLoaded.contains(result.status) { return false }
        guard result.status == 0 else { throw RemoteServiceError.failed("bootout", result) }
        var waited: TimeInterval = 0
        while waited < Self.unloadSeconds {
            if try loaded() == nil { return true }
            sleep(Self.pollSeconds)
            waited += Self.pollSeconds
        }
        if try loaded() == nil { return true }
        throw RemoteServiceError.didNotStop
    }

    /// Run `/bin/launchctl` with `arguments`, with no shell and an empty
    /// environment, giving up after 15 seconds.
    public static func launch(_ arguments: [String]) throws -> Output {
        try execute(launchctl, arguments, seconds: commandSeconds)
    }

    /// `launch` for any program, so tests can check the edge cases with one
    /// that misbehaves.
    static func execute(_ program: String, _ arguments: [String], seconds: TimeInterval) throws
        -> Output
    {
        let captured = try capture(program, arguments, seconds: seconds)
        // On success the answer is the output, whatever warnings went to errors.
        let said = String(decoding: captured.errors, as: UTF8.self)
        let text =
            captured.status == 0 || said.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? String(decoding: captured.output, as: UTF8.self) : said
        return Output(status: captured.status, text: text)
    }

    /// What a program wrote, kept apart.
    struct Captured: Sendable {
        let status: Int32
        let output: Data
        let errors: Data
    }

    /// Run `program` with `arguments`, with no shell and only `environment`,
    /// giving up after `seconds`. `input`, if given, is written to its
    /// standard input, which is then closed, so a program that reads it
    /// never waits for more; otherwise standard input is empty. Each of its
    /// outputs is cut off after 64 KB.
    static func capture(
        _ program: String, _ arguments: [String], environment: [String: String] = [:],
        input: Data? = nil, seconds: TimeInterval
    ) throws -> Captured {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: program)
        process.arguments = arguments
        process.environment = environment
        process.currentDirectoryURL = URL(fileURLWithPath: "/")
        let feed = input.map { _ in Pipe() }
        process.standardInput = feed ?? FileHandle.nullDevice
        let output = Pipe()
        let errors = Pipe()
        process.standardOutput = output
        process.standardError = errors
        let finished = DispatchSemaphore(value: 0)
        process.terminationHandler = { _ in finished.signal() }
        do {
            try process.run()
        } catch {
            throw RemoteServiceError.couldNotRun(String(describing: type(of: error)))
        }
        if let feed, let input {
            // Off this thread, so a program that never reads can't stall the
            // app; the time limit still applies. A program that exits first
            // closes the pipe, and the write fails quietly.
            let writer = feed.fileHandleForWriting
            // Writing to a program that has exited would raise SIGPIPE,
            // which ends the whole app; this makes it a failed write instead.
            _ = fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1)
            DispatchQueue.global().async {
                try? writer.write(contentsOf: input)
                try? writer.close()
            }
        }
        // Read while it runs, so a full pipe can't stall it.
        let reading = DispatchGroup()
        let collected = OutputBox()
        for (pipe, isError) in [(output, false), (errors, true)] {
            reading.enter()
            DispatchQueue.global().async {
                let data = pipe.fileHandleForReading.readDataToEndOfFile()
                collected.set(Data(data.prefix(64 * 1024)), isError: isError)
                reading.leave()
            }
        }
        if finished.wait(timeout: .now() + seconds) == .timedOut {
            process.terminate()
            if finished.wait(timeout: .now() + 2) == .timedOut {
                kill(process.processIdentifier, SIGKILL)
                _ = finished.wait(timeout: .now() + 2)
            }
            throw RemoteServiceError.couldNotRun("it took longer than \(Int(seconds)) seconds")
        }
        _ = reading.wait(timeout: .now() + 2)
        // A signal's number would read as an exit status: 3 would mean "not loaded".
        guard process.terminationReason == .exit else {
            throw RemoteServiceError.couldNotRun(
                "it was stopped by signal \(process.terminationStatus)")
        }
        let (out, err) = collected.get()
        return Captured(status: process.terminationStatus, output: out, errors: err)
    }
}

/// Output gathered from two reader threads.
private final class OutputBox: @unchecked Sendable {
    private let lock = NSLock()
    private var output = Data()
    private var errors = Data()

    func set(_ data: Data, isError: Bool) {
        lock.withLock {
            if isError { errors = data } else { output = data }
        }
    }

    func get() -> (Data, Data) {
        lock.withLock { (output, errors) }
    }
}

/// Why the remote server couldn't be started or stopped. The messages match
/// the CLI's, so the same troubleshooting entries apply.
public enum RemoteServiceError: Error, Equatable, Sendable {
    case notRegistered
    case couldNotRun(String)
    /// launchctl refused: the action and its first line of output.
    case failedWith(action: String, reason: String)
    case didNotStop
    /// Remote access is missing settings it needs before it can be switched on.
    case notSetUp([String])
    /// The app is running as root, whose launchd domain isn't the user's.
    case runningAsRoot

    static func failed(_ action: String, _ result: RemoteService.Output) -> RemoteServiceError {
        let first = result.text.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .first { !$0.isEmpty }
        let reason = first.map { String($0.prefix(200)) } ?? "exit status \(result.status)"
        return .failedWith(action: action, reason: reason)
    }

    /// What to tell the user.
    public var message: String {
        switch self {
        case .notRegistered:
            return "The remote server isn't registered with macOS yet. "
                + "Switch Remote access on to register it."
        case .couldNotRun(let why): return "launchctl couldn't be run (\(why))."
        case .failedWith(let action, let reason): return "launchctl \(action) failed: \(reason)"
        case .didNotStop:
            return "The remote server didn't stop within "
                + "\(Int(RemoteService.unloadSeconds)) seconds."
        case .runningAsRoot:
            return "Don't run bridge-mail-mcp as root. Quit it and open it as yourself."
        case .notSetUp(let missing):
            return "Remote access isn't set up yet. Not set yet: "
                + missing.joined(separator: ", ")
        }
    }
}
