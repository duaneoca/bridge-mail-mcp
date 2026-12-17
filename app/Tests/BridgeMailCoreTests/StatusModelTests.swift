import Foundation
import Testing

@testable import BridgeMailCore

struct StatusModelTests {
    static let now = Date(timeIntervalSince1970: 1_796_652_202)
    static func settings(_ profile: Profile, paused: Bool = false) -> LoadedSettings {
        var settings = Settings()
        settings.profile = profile
        settings.killSwitch = paused
        return .valid(settings)
    }

    static let organize = settings(.organize)

    static func beat(
        seenAgo: TimeInterval = 1, bridge: Bool? = true, bridgeAgo: TimeInterval = 5,
        pin: Bool? = nil,
        pinAgo: TimeInterval = 5
    ) -> ServerBeat {
        ServerBeat(
            pid: 1, startedAt: now, lastSeen: now.addingTimeInterval(-seenAgo), version: "0.2.0",
            transport: "stdio", settingsState: .ok, profile: "organize", bridgeReachable: bridge,
            bridgeCheckedAt: bridge == nil ? nil : now.addingTimeInterval(-bridgeAgo), pinOK: pin,
            pinCheckedAt: pin == nil ? nil : now.addingTimeInterval(-pinAgo))
    }

    static func feed(_ beats: [ServerBeat], refused: Bool = false, problem: ActivityProblem? = nil)
        -> ActivityFeed
    {
        var feed = ActivityFeed()
        if let problem {
            feed.apply(.problem(problem))
            return feed
        }
        feed.apply(
            .snapshot(
                ActivitySnapshot(
                    file: FileIdentity(device: 1, inode: 1), format: 2, heartbeats: beats,
                    newCalls: [],
                    updatedCalls: [], refusedRecently: refused)))
        return feed
    }

    static func status(
        _ beats: [ServerBeat], settings: LoadedSettings = organize, refused: Bool = false,
        problem: ActivityProblem? = nil
    ) -> AppStatus {
        StatusModel.evaluate(
            feed: feed(beats, refused: refused, problem: problem), settings: settings, now: now)
    }

    static func line(_ status: AppStatus, _ kind: StatusLine.Kind) -> StatusLine? {
        status.lines.first { $0.kind == kind }
    }

    @Test func greenWhenEverythingIsFine() {
        let status = Self.status([Self.beat(pin: true)])
        #expect(status.level == .good)
        #expect(status.summary == "Working")
        #expect(status.accessibilityLabel == "bridge-mail-mcp: working")
        #expect(Self.line(status, .certificate)?.text == "Matches the certificate you trusted")
    }

    @Test func notCheckedYetStillCountsAsGreen() {
        let status = Self.status([Self.beat(bridge: nil, pin: nil)])
        #expect(status.level == .good)
        #expect(Self.line(status, .bridge)?.level == .unknown)
        #expect(status.summary == "Working")
        #expect(Self.line(status, .certificate)?.text == "Not checked yet")
        #expect(
            Self.line(status, .certificate)?.detail
                == "The server checks this as soon as Bridge is open, unless it's paused. "
                + "This app never connects to Bridge itself."
        )
        #expect(Self.line(status, .bridge)?.detail == nil)
    }

    @Test func onlyTheUncheckedCertificateIsExplained() {
        for beat in [
            Self.beat(pin: true), Self.beat(pin: false), Self.beat(bridge: false, pin: true),
        ] {
            #expect(Self.status([beat]).lines.allSatisfy { $0.detail == nil })
        }
    }

    /// The window shows local and remote callers; the menu and icon keep the
    /// profile's name, and the color is about the profile alone.
    @Test(arguments: [
        (Profile.readOnly, "Local: Read only · Remote: Read only", StatusLevel.notice, "Read only"),
        (.organize, "Local: Organize · Remote: Read only", .good, "Working"),
    ])
    func permissionsLineShowsBothCallers(
        profile: Profile, text: String, level: StatusLevel, summary: String
    ) {
        let settings = CallerAccessTests.settings(profile, remote: .readOnly)
        let remoteBeat = ServerBeat(
            pid: 2, startedAt: Self.now, lastSeen: Self.now, version: "0.3.0", transport: "http",
            settingsState: .ok, profile: "organize", bridgeReachable: true,
            bridgeCheckedAt: Self.now, pinOK: nil, pinCheckedAt: nil)
        let status = Self.status([Self.beat(), remoteBeat], settings: .valid(settings))
        #expect(Self.line(status, .settings)?.text == text)
        #expect(Self.line(status, .settings)?.level == level)
        #expect(status.summary == summary)
    }

    @Test(arguments: [
        (settings(.readOnly), "Read only"),
        (settings(.organize, paused: true), "bridge-mail-mcp is paused by the user"),
    ])
    func yellowForReadOnlyAndPaused(settings: LoadedSettings, text: String) {
        let status = Self.status([Self.beat()], settings: settings)
        #expect(status.level == .notice)
        #expect(status.summary == text)
        #expect(
            status.accessibilityLabel.hasPrefix("bridge-mail-mcp: working, with something to know"))
    }

    @Test func yellowAfterARecentRefusal() {
        let status = Self.status([Self.beat()], refused: true)
        #expect(status.level == .notice)
        #expect(status.summary == "A call was refused in the last 5 minutes")
    }

    @Test func redWithoutAFreshHeartbeat() {
        for beats in [[], [Self.beat(seenAgo: 11)], [Self.beat(seenAgo: -60)]] {
            let status = Self.status(beats)
            #expect(status.level == .problem)
            #expect(status.summary == "No AI app is running bridge-mail-mcp")
        }
    }

    @Test func redBeatsYellow() {
        let status = Self.status([], settings: Self.settings(.readOnly), refused: true)
        #expect(status.level == .problem)
        #expect(
            status.accessibilityLabel
                == "bridge-mail-mcp: needs fixing: No AI app is running bridge-mail-mcp")
    }

    @Test func redForLockedSettings() {
        #expect(
            Self.status([Self.beat()], settings: .missing).summary
                == "bridge-mail-mcp isn't set up yet")
        let invalid = LoadedSettings.invalid(SettingsProblem(.unreadable, "x"))
        #expect(Self.status([Self.beat()], settings: invalid).level == .problem)
    }

    @Test func redWhenBridgeIsUnreachableAndAnOldMatchIsntShownAsCurrent() {
        let status = Self.status([Self.beat(bridge: false, pin: true)])
        #expect(status.level == .problem)
        #expect(Self.line(status, .bridge)?.text == "Can't reach Proton Mail Bridge")
        #expect(Self.line(status, .certificate)?.level == .unknown)
    }

    @Test func redOnACertificateMismatch() {
        let status = Self.status([Self.beat(pin: false)])
        #expect(
            status.summary == "Bridge's certificate didn't match the last time the server connected"
        )
    }

    @Test func anyServersFailureCountsWhateverTheTimesSay() {
        let bad = Self.beat(bridge: false, bridgeAgo: 9, pin: false, pinAgo: 9)
        let good = Self.beat(bridge: true, bridgeAgo: -1_000_000, pin: true, pinAgo: -1_000_000)
        let status = Self.status([bad, good])
        #expect(Self.line(status, .aiApp)?.text == "2 AI apps are running bridge-mail-mcp")
        #expect(Self.line(status, .bridge)?.level == .problem)
        #expect(Self.line(status, .certificate)?.level == .problem)
    }

    @Test func aMismatchWithoutATimeIsStillRed() {
        let beat = ServerBeat(
            pid: 1, startedAt: nil, lastSeen: Self.now, version: "x", transport: "stdio",
            settingsState: .ok, profile: nil, bridgeReachable: true, bridgeCheckedAt: nil,
            pinOK: false,
            pinCheckedAt: nil)
        #expect(Self.status([beat]).level == .problem)
    }

    @Test func aServerThatRefusesEverythingWinsOverTheAppsRead() {
        for (state, text) in [
            (ServerSettingsState.invalid, StatusModel.settingsProblem),
            (.missing, StatusModel.notSetUp),
        ] {
            let beat = ServerBeat(
                pid: 1, startedAt: nil, lastSeen: Self.now, version: "x", transport: "stdio",
                settingsState: state, profile: nil, bridgeReachable: nil, bridgeCheckedAt: nil,
                pinOK: nil, pinCheckedAt: nil)
            let status = Self.status([beat])
            #expect(status.level == .problem)
            #expect(Self.line(status, .settings)?.text == text)
        }
    }

    @Test func linesShowWhenTheServerCheckedButNeverAFutureTime() {
        let status = Self.status([
            Self.beat(bridge: true, bridgeAgo: 7, pin: true, pinAgo: 30),
            Self.beat(bridge: true, bridgeAgo: 3, pin: true, pinAgo: -1_000_000),
        ])
        #expect(Self.line(status, .bridge)?.checkedAt == Self.now.addingTimeInterval(-3))
        #expect(Self.line(status, .certificate)?.checkedAt == Self.now.addingTimeInterval(-30))
        let bad = Self.status([
            Self.beat(bridge: true, bridgeAgo: 1, pin: false, pinAgo: 20),
            Self.beat(bridge: false, bridgeAgo: 4, pin: true, pinAgo: 2),
        ])
        #expect(Self.line(bad, .bridge)?.checkedAt == Self.now.addingTimeInterval(-4))
        #expect(Self.line(bad, .certificate)?.checkedAt == Self.now.addingTimeInterval(-20))
    }

    @Test func aFeedThatMayBeBehindIsANotice() {
        var feed = ActivityFeed()
        var snapshot = ActivitySnapshot(
            file: FileIdentity(device: 1, inode: 1), format: 2, heartbeats: [Self.beat()],
            newCalls: [],
            updatedCalls: [], refusedRecently: false)
        snapshot.mayBeBehind = true
        feed.apply(.snapshot(snapshot))
        let status = StatusModel.evaluate(feed: feed, settings: Self.organize, now: Self.now)
        #expect(status.summary == "The activity list may be missing the newest calls")
    }

    @Test func anUnreadableLogIsRedButAPassingProblemIsnt() {
        let status = Self.status([], problem: ActivityProblem(.damaged, "it's damaged"))
        #expect(status.summary == "The activity log can't be read (it's damaged)")
        var feed = Self.feed([Self.beat()])
        feed.apply(.problem(ActivityProblem(.busy, "database is locked")))
        let passing = StatusModel.evaluate(feed: feed, settings: Self.organize, now: Self.now)
        #expect(passing.level == .good, "the last picture is kept")
        for _ in 1..<ActivityFeed.passingProblemLimit {
            feed.apply(.problem(ActivityProblem(.busy, "database is locked")))
        }
        let stuck = StatusModel.evaluate(feed: feed, settings: Self.organize, now: Self.now)
        #expect(stuck.summary == "The activity log can't be read (database is locked)")
    }
}

struct ActivityFeedTests {
    static let file = FileIdentity(device: 1, inode: 1)

    static func call(_ id: Int64, _ outcome: CallOutcome = .ok) -> ActivityCall {
        ActivityCall(
            id: id, startedAt: nil, transport: "stdio", caller: "local", tool: "search",
            allowed: true,
            reasonCode: nil, isWrite: false, folder: nil, messageCount: nil, subject: nil,
            outcome: outcome,
            summary: nil, durationMS: nil)
    }

    static func snapshot(
        _ new: [ActivityCall], updated: [ActivityCall] = [], file: FileIdentity = file
    ) -> ActivityRead {
        .snapshot(
            ActivitySnapshot(
                file: file, format: 2, heartbeats: [], newCalls: new, updatedCalls: updated,
                refusedRecently: false))
    }

    @Test func mergesNewCallsAndUpdatesRunningOnes() {
        var feed = ActivityFeed()
        feed.apply(Self.snapshot([Self.call(2, .running), Self.call(1)]))
        let request = feed.request(now: .now)
        #expect(request.afterID == 2 && request.refresh == [2])
        feed.apply(Self.snapshot([Self.call(3)], updated: [Self.call(2, .refused)]))
        #expect(feed.calls.map(\.id) == [3, 2, 1])
        #expect(feed.calls[1].outcome == .refused)
    }

    @Test func keepsTheNewest500() {
        var feed = ActivityFeed()
        feed.apply(Self.snapshot((1...500).reversed().map { Self.call(Int64($0)) }))
        feed.apply(Self.snapshot([Self.call(502), Self.call(501)]))
        #expect(feed.calls.count == 500)
        #expect(feed.calls.first?.id == 502 && feed.calls.last?.id == 3)
    }

    @Test func aReplacedLogStartsOver() {
        var feed = ActivityFeed()
        feed.apply(Self.snapshot([Self.call(9)]))
        feed.apply(Self.snapshot([Self.call(1)], file: FileIdentity(device: 1, inode: 2)))
        #expect(feed.calls.isEmpty)
        #expect(feed.request(now: .now).afterID == nil)
        feed.apply(Self.snapshot([Self.call(1)], file: FileIdentity(device: 1, inode: 2)))
        #expect(feed.calls.map(\.id) == [1])
    }

    @Test func problemsClearThePictureUnlessTheyPass() {
        var feed = ActivityFeed()
        feed.apply(Self.snapshot([Self.call(1)]))
        feed.apply(.problem(ActivityProblem(.busy)))
        #expect(feed.calls.count == 1 && feed.problem?.kind == .busy)
        feed.apply(.problem(ActivityProblem(.unsafe, "it is a link or not a plain file")))
        #expect(feed.calls.isEmpty && feed.problem?.kind == .unsafe)
        feed.apply(.noLog)
        #expect(!feed.hasLog && feed.problem == nil)
    }
}
