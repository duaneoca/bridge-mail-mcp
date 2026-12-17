import Darwin
import Foundation
import Testing

@testable import BridgeMailCore

/// launchctl as far as the remote commands use it, recording every call.
final class FakeLaunchctl: @unchecked Sendable {
    private let lock = NSLock()
    private var _calls: [[String]] = []
    var loaded: Bool
    var running: Bool
    /// The action that fails, with exit status 5.
    var fail: String?
    /// A second action that fails the same way.
    var failToo: String?
    /// How many prints still find the agent after a bootout.
    var lingers = 0
    /// Throw instead of running, as when launchctl can't be started.
    var cannotRun = false
    /// Called at bootout, to see what the settings said then.
    var onBootout: (@Sendable () -> Bool?)?
    private(set) var enabledAtBootout: Bool?
    /// The service's BRIDGE_MAIL_MCP_HOME, as `print` shows it.
    var dataFolder: String?

    init(loaded: Bool = false, running: Bool = false) {
        self.loaded = loaded
        self.running = running
    }

    var calls: [[String]] { lock.withLock { _calls } }
    var actions: [String] { calls.map { $0[0] } }

    func run(_ arguments: [String]) throws -> RemoteService.Output {
        try lock.withLock {
            _calls.append(arguments)
            if cannotRun { throw RemoteServiceError.couldNotRun("NSError") }
            let action = arguments[0]
            if action == fail || action == failToo {
                return RemoteService.Output(
                    status: 5, text: "\nBootstrap failed: 5: Input/output error\nmore\n")
            }
            switch action {
            case "print":
                if !loaded {
                    if lingers > 0 {
                        lingers -= 1
                        return RemoteService.Output(status: 0, text: "\tstate = not running\n")
                    }
                    return RemoteService.Output(status: 113, text: "Could not find service")
                }
                // Nested blocks repeat `state =`; only the agent's own line counts.
                let state = running ? "running" : "not running"
                let pid = running ? "\tpid = 4321\n" : ""
                return RemoteService.Output(
                    status: 0,
                    text: "gui/501/x = {\n\t\tstate = active\n\tstate = \(state)\n\(pid)"
                        + "\tlast exit code = 0\n\t\tpid = 9\n"
                        + "\tenvironment = {\n\t\tXPC_SERVICE_NAME => x\n"
                        + (dataFolder.map { "\t\tBRIDGE_MAIL_MCP_HOME => \($0)\n" } ?? "")
                        + "\t}\n}\n")
            case "bootout":
                if let onBootout { enabledAtBootout = onBootout() }
                guard loaded else { return RemoteService.Output(status: 3, text: "") }
                loaded = false
                running = false
                return RemoteService.Output(status: 0, text: "")
            case "bootstrap":
                loaded = true
                running = true
                return RemoteService.Output(status: 0, text: "")
            default:
                return RemoteService.Output(status: 64, text: "unknown")
            }
        }
    }
}

/// A plist path in a temporary folder, and a service that uses the fake.
struct Registration {
    let folder: TempFolder
    let fake: FakeLaunchctl
    let sleeps = SleepLog()

    init(registered: Bool = true, fake: FakeLaunchctl = FakeLaunchctl()) throws {
        folder = try TempFolder()
        self.fake = fake
        if registered { try folder.write("<plist/>", to: "agent.plist") }
    }

    var plist: String { folder.path + "/agent.plist" }

    var service: RemoteService {
        let fake = fake
        let sleeps = sleeps
        return RemoteService(
            plistPath: plist, uid: 501, run: { try fake.run($0) }, sleep: { sleeps.add($0) })
    }
}

final class SleepLog: @unchecked Sendable {
    private let lock = NSLock()
    private var total: TimeInterval = 0
    func add(_ seconds: TimeInterval) { lock.withLock { total += seconds } }
    var seconds: TimeInterval { lock.withLock { total } }
}

struct RemoteServiceTests {
    @Test func printIsReadOnlyAtTheAgentsOwnLevel() {
        let loaded = RemoteService.parse(
            "x = {\n\t\tstate = running\n\tstate = not running\n\tstate = running\n"
                + "\t\tpid = 7\n\tlast exit code = 1\n}\n")
        #expect(loaded == RemoteService.Loaded(running: false, pid: nil, lastExit: "1"))
        let running = RemoteService.parse("\tstate = running\n\tpid = 12\n")
        #expect(running == RemoteService.Loaded(running: true, pid: 12, lastExit: nil))
        #expect(RemoteService.parse("\tpid = -3\n").pid == nil)
    }

    @Test func printTellsTheServicesDataFolder() {
        let text =
            "\tstate = running\n\tenvironment = {\n\t\tXPC_SERVICE_NAME => x\n"
            + "\t\tBRIDGE_MAIL_MCP_HOME => /else/where\n\t}\n"
        #expect(RemoteService.parse(text).dataFolder == "/else/where")
        #expect(RemoteService.parse(text).environmentFound)
        #expect(RemoteService.parse("\tstate = running\n").dataFolder == nil)
        #expect(!RemoteService.parse("\tstate = running\n").environmentFound)
        // Only environment blocks count, and the service's own wins.
        #expect(RemoteService.parse("BRIDGE_MAIL_MCP_HOME => /x\n").dataFolder == nil)
        let layered =
            "\targuments = {\n\t\tBRIDGE_MAIL_MCP_HOME => /forged\n\t}\n"
            + "\tinherited environment = {\n\t\tBRIDGE_MAIL_MCP_HOME => /app\n\t}\n"
            + "\tenvironment = {\n\t\tBRIDGE_MAIL_MCP_HOME => /other\n\t}\n"
        #expect(RemoteService.parse(layered).dataFolder == "/other")
        let inheritedOnly =
            "\tinherited environment = {\n\t\tBRIDGE_MAIL_MCP_HOME => /set\n\t}\n"
            + "\tenvironment = {\n\t\tXPC_SERVICE_NAME => x\n\t}\n"
        #expect(RemoteService.parse(inheritedOnly).dataFolder == "/set")
    }

    @Test func loadingRunsOnlyFixedArguments() throws {
        let setup = try Registration()
        #expect(try setup.service.load())
        #expect(
            setup.fake.calls == [
                ["print", "gui/501/\(RemoteService.label)"],
                ["bootstrap", "gui/501", setup.plist],
            ])
    }

    @Test func aRunningServerIsLeftAlone() throws {
        let setup = try Registration(fake: FakeLaunchctl(loaded: true, running: true))
        #expect(try !setup.service.load())
        #expect(setup.fake.actions == ["print"])
    }

    @Test func aLoadedStoppedAgentIsReloadedNotKickstarted() throws {
        let fake = FakeLaunchctl(loaded: true, running: false)
        fake.lingers = 2
        let setup = try Registration(fake: fake)
        #expect(try setup.service.load())
        #expect(setup.fake.actions == ["print", "bootout", "print", "print", "print", "bootstrap"])
        #expect(!setup.fake.actions.contains("kickstart"))
    }

    @Test func unloadWaitsForLaunchdToLetGo() throws {
        let fake = FakeLaunchctl(loaded: true, running: true)
        fake.lingers = 3
        let setup = try Registration(fake: fake)
        #expect(try setup.service.unload())
        #expect(setup.fake.actions == ["bootout", "print", "print", "print", "print"])
        #expect(abs(setup.sleeps.seconds - 0.3) < 0.001)
    }

    @Test func unloadGivesUpAfterTenSeconds() throws {
        let fake = FakeLaunchctl(loaded: true, running: true)
        fake.lingers = 1_000
        let setup = try Registration(fake: fake)
        #expect(throws: RemoteServiceError.didNotStop) { try setup.service.unload() }
        #expect(setup.sleeps.seconds >= RemoteService.unloadSeconds - 0.01)
        #expect(
            RemoteServiceError.didNotStop.message
                == "The remote server didn't stop within 10 seconds.")
    }

    @Test func unloadingWhatIsntLoadedIsFine() throws {
        let setup = try Registration()
        #expect(try !setup.service.unload())
        #expect(setup.fake.actions == ["bootout"])
    }

    @Test func launchctlFailuresKeepTheFirstLine() throws {
        let fake = FakeLaunchctl()
        fake.fail = "bootstrap"
        let setup = try Registration(fake: fake)
        #expect(throws: RemoteServiceError.self) { try setup.service.load() }
        do {
            try setup.service.load()
        } catch let error as RemoteServiceError {
            #expect(
                error.message
                    == "launchctl bootstrap failed: Bootstrap failed: 5: Input/output error")
        }
        let quiet = RemoteServiceError.failed("print", RemoteService.Output(status: 9, text: " \n"))
        #expect(quiet.message == "launchctl print failed: exit status 9")
        let long = RemoteServiceError.failed(
            "print", RemoteService.Output(status: 1, text: String(repeating: "x", count: 500)))
        #expect(long.message.count == "launchctl print failed: ".count + 200)
    }

    @Test func nothingIsLoadedWithoutARegistration() throws {
        let setup = try Registration(registered: false)
        #expect(!setup.service.isRegistered)
        #expect(throws: RemoteServiceError.notRegistered) { try setup.service.load() }
        #expect(setup.fake.calls.isEmpty)
    }

    @Test func aLinkIsntARegistration() throws {
        let setup = try Registration(registered: false)
        try setup.folder.write("<plist/>", to: "elsewhere.plist")
        symlink(setup.folder.path + "/elsewhere.plist", setup.plist)
        #expect(!setup.service.isRegistered)
        mkdir(setup.folder.path + "/folder.plist", 0o700)
        let folder = RemoteService(plistPath: setup.folder.path + "/folder.plist", uid: getuid())
        #expect(!folder.isRegistered)
        let real = RemoteService(plistPath: setup.folder.path + "/elsewhere.plist", uid: getuid())
        #expect(real.isRegistered)
        // Someone else's file isn't one this user's register wrote.
        let other = RemoteService(plistPath: setup.folder.path + "/elsewhere.plist", uid: 0)
        #expect(!other.isRegistered)
    }

    @Test func theStandardServiceUsesTheUsersLaunchAgents() {
        let service = RemoteService.standard()
        #expect(
            service.plistPath
                == FileManager.default.homeDirectoryForCurrentUser.path
                + "/Library/LaunchAgents/io.github.duaneoca.bridge-mail-mcp.remote.plist")
        #expect(service.uid == getuid())
        #expect(service.target == "gui/\(getuid())/io.github.duaneoca.bridge-mail-mcp.remote")
    }

    @Test func realLaunchctlRunsWithoutAShell() throws {
        // Read only: asks launchd about a label nothing ever registers. A CI
        // runner may have no login session, so any refusal will do.
        let output = try RemoteService.launch([
            "print", "gui/\(getuid())/io.github.duaneoca.no-such-agent",
        ])
        #expect(output.status != 0)
    }
}

struct RemoteStatusTests {
    static let now = StatusModelTests.now

    static func beat(
        transport: String = "http", seenAgo: TimeInterval = 1, rejected: Int64? = 0,
        rejectedAt: Date? = nil
    ) -> ServerBeat {
        ServerBeat(
            pid: 2, startedAt: now, lastSeen: now.addingTimeInterval(-seenAgo), version: "0.3.0",
            transport: transport, settingsState: .ok, profile: "read_only", bridgeReachable: true,
            bridgeCheckedAt: now, pinOK: nil, pinCheckedAt: nil, remoteRejectedCount: rejected,
            remoteRejectedAt: rejectedAt)
    }

    static func remote(enabled: Bool) -> LoadedSettings {
        var settings = Settings()
        var remote = RemoteSettings()
        remote.enabled = enabled
        remote.publicURL = "https://mail.example.com/mcp"
        remote.issuer = "https://idp.example.com/"
        remote.allowedSubjects = ["auth0|1"]
        settings.remote = remote
        return .valid(settings)
    }

    static func line(
        _ beats: [ServerBeat], _ settings: LoadedSettings, startedAgo: TimeInterval? = nil
    ) -> StatusLine? {
        RemoteStatus.line(
            feed: StatusModelTests.feed(beats), settings: settings,
            startedAt: startedAgo.map { now.addingTimeInterval(-$0) }, now: now)
    }

    @Test func noRemoteSectionMeansNoLine() {
        #expect(Self.line([], StatusModelTests.organize) == nil)
        #expect(Self.line([], .missing) == nil)
        let status = StatusModel.evaluate(
            feed: StatusModelTests.feed([]), settings: StatusModelTests.organize, now: Self.now)
        #expect(!status.lines.contains { $0.kind == .remote })
    }

    @Test func eachRemoteState() {
        #expect(Self.line([], Self.remote(enabled: false)) == StatusLine(.remote, .unknown, "Off"))
        #expect(
            Self.line([Self.beat()], Self.remote(enabled: false))
                == StatusLine(
                    .remote, .notice, "Remote access is off, but a remote server is still running"))
        #expect(
            Self.line([Self.beat()], Self.remote(enabled: true))
                == StatusLine(.remote, .good, "On, and the remote server is running"))
        #expect(
            Self.line([], Self.remote(enabled: true), startedAgo: 3)
                == StatusLine(.remote, .notice, "The remote server is starting"))
        let notRunning = StatusLine(
            .remote, .problem, "Remote access is on, but the remote server isn't running")
        #expect(Self.line([], Self.remote(enabled: true)) == notRunning)
        #expect(Self.line([], Self.remote(enabled: true), startedAgo: 30) == notRunning)
        // A start time in the future doesn't keep it "starting".
        #expect(Self.line([], Self.remote(enabled: true), startedAgo: -5) == notRunning)
        // A stale row, or a local server, isn't the remote server.
        #expect(Self.line([Self.beat(seenAgo: 30)], Self.remote(enabled: true)) == notRunning)
        #expect(
            Self.line([Self.beat(transport: "stdio")], Self.remote(enabled: true)) == notRunning)
    }

    @Test func theRemoteServerIsntAnAIApp() {
        let status = StatusModel.evaluate(
            feed: StatusModelTests.feed([Self.beat()]), settings: Self.remote(enabled: true),
            now: Self.now)
        // Remote-only use is normal: grey, so the icon stays green.
        #expect(
            status.lines.first
                == StatusLine(.aiApp, .unknown, "No AI app on this Mac is running bridge-mail-mcp"))
        #expect(status.level < .problem)
        let both = StatusModel.evaluate(
            feed: StatusModelTests.feed([Self.beat(), Self.beat(transport: "stdio")]),
            settings: Self.remote(enabled: true), now: Self.now)
        #expect(
            both.lines.first == StatusLine(.aiApp, .good, "An AI app is running bridge-mail-mcp"))
        // Only stdio servers are AI apps: an unknown transport isn't one.
        let odd = StatusModel.evaluate(
            feed: StatusModelTests.feed([Self.beat(transport: "")]),
            settings: Self.remote(enabled: true), now: Self.now)
        #expect(odd.lines.first?.level == .problem)
    }

    @Test func aServerStillRunningWhileOffIsShown() {
        let notice = StatusLine(
            .remote, .notice, "Remote access is off, but a remote server is still running")
        // Unusable settings, or no remote section at all.
        #expect(Self.line([Self.beat()], .missing) == notice)
        #expect(Self.line([Self.beat()], StatusModelTests.organize) == notice)
        // Not while the app's own stop lets the last heartbeat age out.
        let stopped = RemoteStatus.line(
            feed: StatusModelTests.feed([Self.beat()]), settings: Self.remote(enabled: false),
            startedAt: nil, stoppedAt: Self.now.addingTimeInterval(-5), now: Self.now)
        #expect(stopped == StatusLine(.remote, .unknown, "Off"))
        let later = RemoteStatus.line(
            feed: StatusModelTests.feed([Self.beat()]), settings: Self.remote(enabled: false),
            startedAt: nil, stoppedAt: Self.now.addingTimeInterval(-60), now: Self.now)
        #expect(later == notice)
    }

    @Test func anUnreadableLogIsntANotRunningServer() {
        let feed = StatusModelTests.feed([], problem: ActivityProblem(.newerFormat))
        let line = RemoteStatus.line(
            feed: feed, settings: Self.remote(enabled: true), startedAt: nil, now: Self.now)
        #expect(line?.level == .notice)
        #expect(line?.text.hasPrefix("Remote access is on. The app can't tell") == true)
    }

    @Test func aProblemTurnsTheIconRed() {
        let status = StatusModel.evaluate(
            feed: StatusModelTests.feed([Self.beat(transport: "stdio")]),
            settings: Self.remote(enabled: true), now: Self.now)
        #expect(status.level == .problem)
        #expect(status.summary == "Remote access is on, but the remote server isn't running")
    }

    @Test func rejectionsAreCountedAndClamped() {
        let at = Self.now.addingTimeInterval(-60)
        func rejections(_ beats: [ServerBeat]) -> RemoteRejections? {
            RemoteStatus.rejections(StatusModelTests.feed(beats), now: Self.now)
        }
        #expect(rejections([]) == nil)
        #expect(rejections([Self.beat(transport: "stdio")]) == nil)
        #expect(rejections([Self.beat()]) == RemoteRejections(count: 0, latest: nil))
        #expect(
            rejections([Self.beat(rejected: 3, rejectedAt: at)])
                == RemoteRejections(count: 3, latest: at))
        // A stdio row's columns are empty; a remote row from format 2 too.
        #expect(rejections([Self.beat(rejected: nil)]) == RemoteRejections(count: 0, latest: nil))
        let huge = rejections([
            Self.beat(rejected: .max, rejectedAt: at), Self.beat(rejected: .max, rejectedAt: at),
        ])
        #expect(huge?.count == RemoteRejections.countCap)
        #expect(huge?.countText == "1,000,000+")
        #expect(rejections([Self.beat(rejected: 1_234)])?.countText == "1,234")
        #expect(rejections([Self.beat(rejected: -5)])?.count == 0)
        // A time far in the future isn't shown.
        let future = rejections([
            Self.beat(rejected: 1, rejectedAt: Self.now.addingTimeInterval(3_600))
        ])
        #expect(future == RemoteRejections(count: 1, latest: nil))
    }
}

struct LastRemoteCallTests {
    static func call(_ id: Int64, remote: Bool, _ outcome: CallOutcome = .ok) -> ActivityCall {
        ActivityCall(
            id: id, startedAt: nil, transport: remote ? "http" : "stdio",
            caller: remote ? "auth0|1" : "local", tool: "search", allowed: true, reasonCode: nil,
            isWrite: false, folder: nil, messageCount: nil, subject: nil, outcome: outcome,
            summary: nil, durationMS: nil)
    }

    static func snapshot(
        _ new: [ActivityCall], updated: [ActivityCall] = [], last: ActivityCall? = nil,
        file: FileIdentity = ActivityFeedTests.file
    ) -> ActivityRead {
        var snapshot = ActivitySnapshot(
            file: file, format: 3, heartbeats: [], newCalls: new, updatedCalls: updated,
            refusedRecently: false)
        snapshot.lastRemoteCall = last
        return .snapshot(snapshot)
    }

    @Test func foundOnceThenKeptCurrent() {
        var feed = ActivityFeed()
        #expect(feed.request(now: StatusModelTests.now).findLastRemote)
        feed.apply(Self.snapshot([Self.call(5, remote: false)], last: Self.call(2, remote: true)))
        #expect(feed.lastRemoteCall?.id == 2)
        #expect(!feed.request(now: StatusModelTests.now).findLastRemote)

        feed.apply(
            Self.snapshot([Self.call(7, remote: true, .running), Self.call(6, remote: false)]))
        #expect(feed.lastRemoteCall?.id == 7)
        #expect(feed.request(now: StatusModelTests.now).refresh == [7])
        feed.apply(Self.snapshot([], updated: [Self.call(7, remote: true, .refused)]))
        #expect(feed.lastRemoteCall?.outcome == .refused)

        // A newer local call doesn't replace it.
        feed.apply(Self.snapshot([Self.call(8, remote: false)]))
        #expect(feed.lastRemoteCall?.id == 7)
    }

    @Test func aRunningRemoteCallOutsideTheListIsStillRefreshed() {
        var feed = ActivityFeed()
        feed.apply(
            Self.snapshot([Self.call(5, remote: false)], last: Self.call(2, remote: true, .running))
        )
        #expect(feed.request(now: StatusModelTests.now).refresh == [2])
        feed.apply(Self.snapshot([], updated: [Self.call(2, remote: true)]))
        #expect(feed.lastRemoteCall?.outcome == .ok)
    }

    @Test func aNewFileForgetsIt() {
        var feed = ActivityFeed()
        feed.apply(Self.snapshot([Self.call(5, remote: true)]))
        #expect(feed.lastRemoteCall?.id == 5)
        feed.apply(Self.snapshot([], file: FileIdentity(device: 1, inode: 2)))
        #expect(feed.lastRemoteCall == nil)
        #expect(feed.request(now: StatusModelTests.now).findLastRemote)
        feed.apply(.noLog)
        #expect(feed.lastRemoteCall == nil)
    }

    @Test func theReaderFindsItPastTheNewestCalls() throws {
        let log = try TestLog()
        try log.exec(
            "INSERT INTO calls (id, started_at, transport, caller, tool, allowed, is_write, outcome) "
                + "VALUES (1, '2026-12-07T14:00:00.000Z', 'http', 'auth0|1', 'search', 1, 0, 'ok')")
        for id in 2...3 { try log.call(id) }
        let request = ActivityReader.Request(
            afterID: nil, refresh: [], refusalsSince: .distantPast, findLastRemote: true)
        guard case .snapshot(let found) = log.reader.read(request) else {
            Issue.record("expected a snapshot")
            return
        }
        #expect(found.lastRemoteCall?.id == 1)
        // One row the call checks refuse can't stand in for the real one.
        try log.exec(
            "INSERT INTO calls (id, started_at, transport, caller, tool, allowed, is_write, outcome) "
                + "VALUES (\(ActivityReader.maxCallID + 1), '2026-12-07T14:00:00.000Z', 'http', 'x', "
                + "'search', 1, 0, 'ok')")
        guard case .snapshot(let again) = log.reader.read(request) else {
            Issue.record("expected a snapshot")
            return
        }
        #expect(again.lastRemoteCall?.id == 1)
        #expect(found.lastRemoteCall?.caller == "auth0|1")
        #expect(found.lastRemoteCall?.isRemote == true)
        // Not asked for, not looked up.
        #expect(try log.snapshot().lastRemoteCall == nil)
    }
}

@MainActor
struct RemoteSwitchTests {
    static func settings(enabled: Bool, complete: Bool = true) -> String {
        let setup =
            complete
            ? "\"public_url\": \"https://mail.example.com/mcp\", "
                + "\"issuer\": \"https://idp.example.com/\", \"allowed_subjects\": [\"auth0|1\"]"
            : "\"allowed_subjects\": []"
        return "{\"schema_version\": 2, \"kill_switch\": false, \"profile\": \"read_only\", "
            + "\"remote\": {\"enabled\": \(enabled), \(setup), \"max_profile\": \"read_only\", "
            + "\"port\": 8765}}"
    }

    let data: TempFolder
    let setup: Registration

    init(registered: Bool = true, fake: FakeLaunchctl = FakeLaunchctl(), file: String) throws {
        data = try TempFolder()
        try data.write(file)
        setup = try Registration(registered: registered, fake: fake)
    }

    init() throws { try self.init(file: Self.settings(enabled: false)) }

    var model: AppModel {
        AppModel(
            reader: ActivityReader(path: data.path + "/activity.db"), store: data.store,
            service: setup.service, clock: { StatusModelTests.now })
    }

    var enabled: Bool? {
        if case .valid(let settings) = data.store.load() { return settings.remote?.enabled }
        return nil
    }

    @Test func switchingOnSavesThenLoads() async throws {
        let model = model
        #expect(await model.setRemote(true) == nil)
        #expect(enabled == true)
        #expect(setup.fake.actions == ["print", "bootstrap"])
        #expect(model.remoteRegistered)
        #expect(!model.isSwitchingRemote)
        // No heartbeat yet: starting, not a problem.
        #expect(
            model.status.lines.contains(
                StatusLine(.remote, .notice, "The remote server is starting")))
    }

    @Test func switchingOffClearsTheSettingBeforeUnloading() async throws {
        let fake = FakeLaunchctl(loaded: true, running: true)
        let test = try RemoteSwitchTests(fake: fake, file: Self.settings(enabled: true))
        let store = test.data.store
        fake.onBootout = {
            if case .valid(let settings) = store.load() { return settings.remote?.enabled }
            return nil
        }
        let model = test.model
        #expect(await model.setRemote(false) == nil)
        #expect(test.enabled == false)
        #expect(fake.enabledAtBootout == false)
        #expect(fake.actions == ["bootout", "print"])
        // The last heartbeat isn't reported as a server still running.
        #expect(model.remoteStoppedAt == StatusModelTests.now)
    }

    @Test func withoutARegistrationNothingChanges() async throws {
        let test = try RemoteSwitchTests(registered: false, file: Self.settings(enabled: false))
        let message = try #require(await test.model.setRemote(true))
        #expect(message.hasPrefix("The remote server isn't registered with macOS yet.\n"))
        #expect(message.hasSuffix(RemoteService.registerCommand))
        #expect(test.enabled == false)
        #expect(test.setup.fake.calls.isEmpty)
    }

    @Test func anIncompleteSetupIsRefusedBeforeLaunchctl() async throws {
        let test = try RemoteSwitchTests(file: Self.settings(enabled: false, complete: false))
        let message = try #require(await test.model.setRemote(true))
        #expect(
            message
                == "Remote access isn't set up yet. Not set yet: remote.public_url, remote.issuer, remote.allowed_subjects"
        )
        #expect(test.setup.fake.calls.isEmpty)

        let none = try RemoteSwitchTests(file: AppModelTests.readOnly)
        #expect(
            await none.model.setRemote(true)?.hasPrefix("Remote access isn't set up yet.") == true)
        #expect(none.setup.fake.calls.isEmpty)
    }

    @Test func aFailedStartPutsTheSwitchBack() async throws {
        let fake = FakeLaunchctl()
        fake.fail = "bootstrap"
        let test = try RemoteSwitchTests(fake: fake, file: Self.settings(enabled: false))
        let model = test.model
        let message = try #require(await model.setRemote(true))
        #expect(message.hasPrefix("launchctl bootstrap failed: Bootstrap failed: 5"))
        #expect(message.contains("\nRemote access was left off."))
        #expect(test.enabled == false)
        #expect(model.remoteStartedAt == nil)
        // And nothing stays loaded while the switch says off.
        #expect(fake.actions.suffix(1) == ["bootout"])
    }

    @Test func aFailedStartKeepsItOnIfItWasOn() async throws {
        let fake = FakeLaunchctl()
        fake.fail = "bootstrap"
        let test = try RemoteSwitchTests(fake: fake, file: Self.settings(enabled: true))
        let message = try #require(await test.model.setRemote(true))
        #expect(message.contains("Remote access was already on and stays on"))
        #expect(test.enabled == true)
    }

    @Test func whenLaunchctlCantRunTheMessageSaysSo() async throws {
        let fake = FakeLaunchctl()
        fake.cannotRun = true
        let test = try RemoteSwitchTests(fake: fake, file: Self.settings(enabled: false))
        let message = try #require(await test.model.setRemote(true))
        #expect(message.hasPrefix("launchctl couldn't be run (NSError)."))
        #expect(test.enabled == false)
    }

    @Test func stopTurnsRemoteOffEvenIfLaunchctlFails() async throws {
        let fake = FakeLaunchctl(loaded: true, running: true)
        fake.fail = "bootout"
        let test = try RemoteSwitchTests(fake: fake, file: Self.settings(enabled: true))
        let message = try #require(await test.model.setRemote(false))
        #expect(message.hasSuffix("\nThe remote server may still be running."))
        #expect(test.enabled == false)
    }

    @Test func stopStopsTheServerEvenWithBrokenSettings() async throws {
        let test = try RemoteSwitchTests(
            fake: FakeLaunchctl(loaded: true, running: true), file: "{ not json")
        let message = try #require(await test.model.setRemote(false))
        #expect(message.hasSuffix("\nRemote access wasn't turned off in the settings."))
        #expect(!message.contains("may still be running"))
        #expect(test.setup.fake.actions == ["bootout", "print"])
        #expect(!test.setup.fake.loaded)
    }

    @Test func aFailedStopDoesntHideAStillRunningServer() async throws {
        let fake = FakeLaunchctl(loaded: true, running: true)
        fake.fail = "bootout"
        let test = try RemoteSwitchTests(fake: fake, file: Self.settings(enabled: true))
        let model = test.model
        _ = await model.setRemote(false)
        #expect(model.remoteStoppedAt == nil)
        let worked = try RemoteSwitchTests(
            fake: FakeLaunchctl(loaded: true, running: true), file: Self.settings(enabled: true))
        let stopped = worked.model
        #expect(await stopped.setRemote(false) == nil)
        #expect(stopped.remoteStoppedAt != nil)
    }

    @Test func aServiceWithAnotherDataFolderIsNoticed() async throws {
        let fake = FakeLaunchctl(loaded: true, running: true)
        fake.dataFolder = "/else/where"
        let test = try RemoteSwitchTests(fake: fake, file: Self.settings(enabled: true))
        let model = test.model
        await model.refresh()
        await model.checkRemoteFolder()
        #expect(model.remoteOtherFolder == "/else/where")
        await model.refresh()
        let line = model.status.lines.first { $0.kind == .settings }
        #expect(line?.text.hasSuffix("Remote: Unknown") == true)

        let same = FakeLaunchctl(loaded: true, running: true)
        let ours = try RemoteSwitchTests(fake: same, file: Self.settings(enabled: true))
        same.dataFolder = ours.data.store.folder + "/"
        let matching = ours.model
        await matching.refresh()
        await matching.checkRemoteFolder()
        #expect(matching.remoteOtherFolder == nil)

        let plain = try RemoteSwitchTests(
            fake: FakeLaunchctl(loaded: true, running: true), file: Self.settings(enabled: true))
        let usual = plain.model
        await usual.refresh()
        await usual.checkRemoteFolder()
        #expect(usual.remoteOtherFolder == nil)
    }

    @Test func theFolderIsCheckedEvenWithoutThePlist() async throws {
        let fake = FakeLaunchctl(loaded: true, running: true)
        fake.dataFolder = "/else/where"
        let test = try RemoteSwitchTests(
            registered: false, fake: fake, file: Self.settings(enabled: false))
        let model = test.model
        await model.checkRemoteFolder()
        #expect(model.remoteOtherFolder == "/else/where")
    }

    @Test func aFailedStartThatCantUnloadDoesntHideTheServer() async throws {
        let fake = FakeLaunchctl()
        fake.fail = "bootstrap"
        let test = try RemoteSwitchTests(fake: fake, file: Self.settings(enabled: false))
        fake.failToo = "bootout"
        let model = test.model
        _ = await model.setRemote(true)
        #expect(model.remoteStoppedAt == nil)
    }

    @Test func theCeilingSavesOnItsOwn() async throws {
        let test = try RemoteSwitchTests()
        #expect(await test.model.change { $0.remote?.maxProfile = .organize } == nil)
        #expect(try test.data.read().contains("\"max_profile\": \"organize\""))
        #expect(test.enabled == false)
        #expect(test.setup.fake.calls.isEmpty)
    }
}

struct FutureHeartbeatTests {
    @Test func futureRowsCantPushTheRealOneOut() throws {
        let log = try TestLog()
        for pid in 1...150 {
            try log.exec(
                "INSERT INTO heartbeat (pid, started_at, last_seen, version, transport, "
                    + "settings_state) VALUES (\(1000 + pid), '9999-01-01T00:00:00.000Z', "
                    + "'9999-01-01T00:00:00.000Z', 'x', 'http', 'ok')")
        }
        try log.exec(
            "INSERT INTO heartbeat (pid, started_at, last_seen, version, transport, settings_state) "
                + "VALUES (7, '2026-12-07T14:00:00.000Z', '2026-12-07T14:03:22.125Z', '0.3.0', "
                + "'http', 'ok')")
        let upTo = try #require(DisplayText.date("2026-12-07T14:03:32.000Z"))
        let request = ActivityReader.Request(
            afterID: nil, refresh: [], refusalsSince: .distantPast, heartbeatsUpTo: upTo)
        guard case .snapshot(let found) = log.reader.read(request) else {
            Issue.record("expected a snapshot")
            return
        }
        #expect(found.heartbeats.map(\.pid) == [7])
        // The feed asks for that limit.
        let asked = ActivityFeed().request(now: upTo).heartbeatsUpTo
        #expect(asked == upTo.addingTimeInterval(StatusModel.freshSeconds))
    }

    @Test func aFullReadLooksForTheRemoteCallAgain() {
        var feed = ActivityFeed()
        let many = (1...Int64(ActivityReader.callLimit)).reversed().map {
            LastRemoteCallTests.call($0, remote: false)
        }
        feed.apply(LastRemoteCallTests.snapshot(many))
        #expect(feed.request(now: StatusModelTests.now).findLastRemote)
        feed.apply(LastRemoteCallTests.snapshot([LastRemoteCallTests.call(501, remote: false)]))
        #expect(!feed.request(now: StatusModelTests.now).findLastRemote)
    }
}

struct LaunchEdgeTests {
    @Test func aSignalIsntAnExitStatus() {
        // SIGQUIT is 3, which would read as launchctl's "not loaded".
        #expect(throws: RemoteServiceError.self) {
            try RemoteService.execute("/bin/sh", ["-c", "kill -QUIT $$"], seconds: 5)
        }
    }

    @Test func onSuccessTheOutputWinsOverWarnings() throws {
        let output = try RemoteService.execute(
            "/bin/sh", ["-c", "echo 'warning' >&2; printf '\\tstate = running\\n'"], seconds: 5)
        #expect(output.status == 0)
        #expect(RemoteService.parse(output.text).running)
        let failed = try RemoteService.execute(
            "/bin/sh", ["-c", "echo out; echo 'Bootstrap failed' >&2; exit 5"], seconds: 5)
        #expect(failed.text.hasPrefix("Bootstrap failed"))
    }

    @Test func aProgramThatIgnoresTermIsKilled() {
        let start = Date()
        #expect(throws: RemoteServiceError.couldNotRun("it took longer than 1 seconds")) {
            try RemoteService.execute(
                "/bin/sh", ["-c", "trap '' TERM; sleep 30 & wait; sleep 30"], seconds: 1)
        }
        #expect(Date().timeIntervalSince(start) < 10)
    }

    @Test func theEnvironmentIsEmpty() throws {
        let output = try RemoteService.execute("/usr/bin/env", [], seconds: 5)
        #expect(output.text.isEmpty)
    }

    @Test func onlyRemoteServiceStartsPrograms() throws {
        let sources = TestLog.repoRoot.appendingPathComponent("app/Sources")
        var starters: [String] = []
        let files = FileManager.default.enumerator(atPath: sources.path)
        while let name = files?.nextObject() as? String {
            guard name.hasSuffix(".swift") else { continue }
            let text = try String(
                contentsOf: sources.appendingPathComponent(name), encoding: .utf8)
            if ["Process(", "posix_spawn", "NSTask", " system(", "popen(", "execv"].contains(
                where: {
                    text.contains($0)
                })
            {
                starters.append(name)
            }
        }
        #expect(starters == ["BridgeMailCore/Remote/RemoteService.swift"])
    }
}
