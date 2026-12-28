import Foundation
import Testing

@testable import BridgeMailCore

struct ReleaseVersionTests {
    @Test(arguments: [
        ("0.4.0", [0, 4, 0]), ("v0.4.0", [0, 4, 0]), ("1.10.2", [1, 10, 2]),
        ("v12.0.123456", [12, 0, 123_456]), ("00.4.0", [0, 4, 0]),
    ])
    func plainVersionsAreRead(text: String, parts: [Int]) {
        #expect(ReleaseVersion(text)?.parts == parts)
    }

    @Test(arguments: [
        "", "v", "0.4", "0.4.0.1", "0.4.0-beta", "0.4.0+1", "V0.4.0", "vv0.4.0", " 0.4.0",
        "0.4.0 ", "0.4.0\n", "-1.0.0", "+1.0.0", "1..0", "1.0.", ".1.0", "1.0.1234567",
        "\u{0661}.0.0", "１.0.0", "0x1.0.0", "1.0.0\u{0}", "0.4.0</a><script>",
        String(repeating: "9", count: 30),
    ])
    func anythingElseIsRefused(text: String) {
        #expect(ReleaseVersion(text) == nil)
    }

    @Test func versionsCompareAsNumbers() {
        let order = ["0.3.1", "0.4.0", "0.4.10", "0.10.0", "1.0.0"].compactMap(ReleaseVersion.init)
        #expect(order.count == 5)
        #expect(order == order.sorted())
        #expect(ReleaseVersion("0.4.0") == ReleaseVersion("v0.4.0"))
    }

    @Test func theDescriptionIsRebuiltFromTheNumbers() {
        #expect(ReleaseVersion("v00.04.1")?.description == "0.4.1")
    }
}

struct UpdateAnswerTests {
    static func answer(_ object: [String: Any]) -> Data {
        (try? JSONSerialization.data(withJSONObject: object)) ?? Data()
    }

    @Test func theTagIsTheVersion() {
        let data = Self.answer([
            "tag_name": "v0.4.1", "draft": false, "prerelease": false,
            "html_url": "https://example.test/not-used",
        ])
        #expect(UpdateCheck.version(fromAnswer: data) == ReleaseVersion("0.4.1"))
    }

    @Test(arguments: [
        #"{"tag_name": "v0.4.1", "prerelease": true}"#,
        #"{"tag_name": "v0.4.1", "draft": true}"#,
        #"{"tag_name": "v0.4.1-rc1"}"#,
        #"{"tag_name": 41}"#,
        #"{"name": "v0.4.1"}"#,
        #"{"message": "Not Found"}"#,
    ])
    func otherAnswersAreRefused(json: String) {
        #expect(UpdateCheck.version(fromAnswer: Data(json.utf8)) == nil)
    }

    @Test func notJSONIsRefused() {
        #expect(UpdateCheck.version(fromAnswer: Data("<html>".utf8)) == nil)
        #expect(UpdateCheck.version(fromAnswer: Data("[\"v0.4.1\"]".utf8)) == nil)
        #expect(UpdateCheck.version(fromAnswer: Data()) == nil)
    }

    @Test func aTooBigAnswerIsRefused() {
        let padding = String(repeating: "x", count: UpdateCheck.maxBytes)
        let data = Self.answer(["tag_name": "v0.4.1", "body": padding])
        #expect(data.count > UpdateCheck.maxBytes)
        #expect(UpdateCheck.version(fromAnswer: data) == nil)
    }

    @Test func theReleasePageIsBuiltByTheApp() throws {
        let version = try #require(ReleaseVersion("v0.4.1"))
        #expect(
            UpdateCheck.releasePage(version)?.absoluteString
                == "https://github.com/duaneoca/bridge-mail-mcp/releases/tag/v0.4.1")
    }

    @Test func theRequestGoesToGitHubOverHTTPS() {
        #expect(UpdateCheck.latestURL?.scheme == "https")
        #expect(UpdateCheck.latestURL?.host == "api.github.com")
    }
}

struct UpdateScheduleTests {
    static let now = Date(timeIntervalSince1970: 1_796_652_202)

    @Test func aDayAfterTheLastCheckItIsDue() {
        let day = UpdateSchedule.interval
        #expect(UpdateSchedule.isDue(enabled: true, lastChecked: nil, now: Self.now))
        #expect(UpdateSchedule.isDue(enabled: true, lastChecked: Self.now - day, now: Self.now))
        #expect(
            !UpdateSchedule.isDue(enabled: true, lastChecked: Self.now - day + 60, now: Self.now))
    }

    @Test func aLastCheckInTheFutureDoesntStopTheChecks() {
        #expect(UpdateSchedule.isDue(enabled: true, lastChecked: Self.now + 3_600, now: Self.now))
    }

    @Test func aCheckWithNoAnswerIsTriedAgainAnHourLater() {
        let day = UpdateSchedule.interval
        let hour = UpdateSchedule.retryInterval
        let old = Self.now - day * 2
        #expect(
            !UpdateSchedule.isDue(
                enabled: true, lastChecked: old, lastAttempt: Self.now - hour + 60, now: Self.now))
        #expect(
            UpdateSchedule.isDue(
                enabled: true, lastChecked: old, lastAttempt: Self.now - hour, now: Self.now))
        #expect(
            UpdateSchedule.isDue(
                enabled: true, lastChecked: old, lastAttempt: Self.now + hour, now: Self.now))
    }

    @Test func switchedOffItIsNeverDue() {
        #expect(!UpdateSchedule.isDue(enabled: false, lastChecked: nil, now: Self.now))
    }
}

@MainActor
struct UpdateModelTests {
    static let now = Date(timeIntervalSince1970: 1_796_652_202)

    /// Preferences of their own, so tests never touch the app's.
    static func defaults() -> UserDefaults {
        let name = "bridge-mail-mcp-tests-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: name)!
        defaults.removePersistentDomain(forName: name)
        return defaults
    }

    final class Calls: @unchecked Sendable {
        private let lock = NSLock()
        private var value = 0
        var count: Int { lock.withLock { value } }
        func add() { lock.withLock { value += 1 } }
    }

    static func model(
        installed: String? = "0.4.0", answer: Result<String, UpdateCheckError> = .success("0.4.0"),
        defaults: UserDefaults = defaults(), calls: Calls = Calls()
    ) -> UpdateModel {
        let now = Self.now
        return UpdateModel(
            installed: installed.flatMap(ReleaseVersion.init), defaults: defaults,
            fetch: {
                calls.add()
                switch answer {
                case .success(let text): return ReleaseVersion(text)!
                case .failure(let error): throw error
                }
            }, clock: { now })
    }

    @Test func aNewerReleaseIsOffered() async {
        let model = Self.model(answer: .success("0.4.1"))
        let message = await model.checkNow()
        #expect(model.available == ReleaseVersion("0.4.1"))
        #expect(message.hasPrefix("bridge-mail-mcp 0.4.1 is available\n"))
        #expect(
            model.releasePage?.absoluteString
                == "https://github.com/duaneoca/bridge-mail-mcp/releases/tag/v0.4.1")
    }

    @Test(arguments: ["0.4.0", "0.3.9"])
    func theSameOrAnOlderReleaseIsNotOffered(latest: String) async {
        let model = Self.model(answer: .success(latest))
        let message = await model.checkNow()
        #expect(model.available == nil)
        #expect(message == "bridge-mail-mcp 0.4.0 is the latest version")
    }

    @Test func aBuildWithoutAVersionIsNeverOfferedOne() async {
        let model = Self.model(installed: nil, answer: .success("9.0.0"))
        let message = await model.checkNow()
        #expect(model.available == nil)
        #expect(message.hasPrefix("The latest release is 9.0.0\n"))
    }

    @Test func aFailedCheckChangesNothing() async {
        let defaults = Self.defaults()
        let first = Self.model(answer: .success("0.4.1"), defaults: defaults)
        _ = await first.checkNow()
        let failing = Self.model(answer: .failure(.unexpectedAnswer), defaults: defaults)
        let message = await failing.checkNow()
        #expect(message == UpdateCheckError.unexpectedAnswer.message)
        #expect(failing.available == ReleaseVersion("0.4.1"))
        #expect(defaults.object(forKey: UpdateSchedule.Key.lastChecked) as? Date == Self.now)
    }

    @Test func theLastAnswerIsKeptAcrossLaunches() async {
        let defaults = Self.defaults()
        _ = await Self.model(answer: .success("0.5.0"), defaults: defaults).checkNow()
        let next = Self.model(answer: .failure(.unreachable), defaults: defaults)
        #expect(next.available == ReleaseVersion("0.5.0"))
    }

    @Test func aStoredVersionThatIsntOneIsIgnored() {
        let defaults = Self.defaults()
        defaults.set("0.5.0-evil", forKey: UpdateSchedule.Key.latest)
        #expect(Self.model(defaults: defaults).latest == nil)
    }

    @Test func theDailyCheckRunsOnlyWhenDueAndOn() async {
        let defaults = Self.defaults()
        let calls = Calls()
        let model = Self.model(defaults: defaults, calls: calls)
        await model.checkIfDue()
        #expect(calls.count == 1)
        await model.checkIfDue()
        #expect(calls.count == 1)  // checked a moment ago

        let off = Self.defaults()
        let offCalls = Calls()
        let switchedOff = Self.model(defaults: off, calls: offCalls)
        switchedOff.isDailyCheckOn = false
        await switchedOff.checkIfDue()
        #expect(offCalls.count == 0)
        #expect(off.object(forKey: UpdateSchedule.Key.enabled) as? Bool == false)
        #expect(Self.model(defaults: off).isDailyCheckOn == false)
    }

    @Test func aFailedDailyCheckWaitsBeforeTryingAgain() async {
        let calls = Calls()
        let model = Self.model(answer: .failure(.unreachable), calls: calls)
        await model.checkIfDue()
        await model.checkIfDue()
        #expect(calls.count == 1)
    }

    @Test func theDailyCheckIsOnUntilSwitchedOff() {
        #expect(Self.model().isDailyCheckOn)
    }
}

struct OlderServerTests {
    static func beat(_ version: String, transport: String = "stdio") -> ServerBeat {
        ServerBeat(
            pid: 1, startedAt: StatusModelTests.now,
            lastSeen: StatusModelTests.now.addingTimeInterval(-1), version: version,
            transport: transport, settingsState: .ok, profile: "organize", bridgeReachable: true,
            bridgeCheckedAt: StatusModelTests.now, pinOK: true,
            pinCheckedAt: StatusModelTests.now)
    }

    static func aiApp(_ beats: [ServerBeat], installed: String?) -> StatusLine? {
        let status = StatusModel.evaluate(
            feed: StatusModelTests.feed(beats), settings: StatusModelTests.organize,
            now: StatusModelTests.now, installed: installed.flatMap(ReleaseVersion.init))
        return StatusModelTests.line(status, .aiApp)
    }

    @Test func anOlderServerIsYellowAndNamed() {
        let line = Self.aiApp([Self.beat("0.4.0"), Self.beat("0.3.1")], installed: "0.4.0")
        #expect(line?.level == .notice)
        #expect(line?.text == "An AI app is still running bridge-mail-mcp 0.3.1")
        #expect(line?.shortText == "An AI app is running an older version")
        #expect(line?.detail == "This Mac has 0.4.0. Quit the AI app and open it again to use it.")
    }

    @Test(arguments: ["0.4.0", "0.4.1", "0.4.0.dev3", "unknown", ""])
    func theSameANewerOrAnUnreadableVersionIsFine(version: String) {
        #expect(Self.aiApp([Self.beat(version)], installed: "0.4.0")?.level == .good)
    }

    @Test func withoutAnInstalledVersionNothingIsCalledOlder() {
        #expect(Self.aiApp([Self.beat("0.1.0")], installed: nil)?.level == .good)
    }

    @Test func anOlderRemoteServerIsNotAnAIApp() {
        let line = Self.aiApp(
            [Self.beat("0.4.0"), Self.beat("0.3.1", transport: "http")], installed: "0.4.0")
        #expect(line?.level == .good)
    }

    @Test func theInstallersFolderNameGivesTheVersion() {
        #expect(RuntimeInstaller.Outcome.installed("0.4.0-7").version == ReleaseVersion("0.4.0"))
        #expect(RuntimeInstaller.Outcome.upToDate("0.4.1-9").version == ReleaseVersion("0.4.1"))
        #expect(RuntimeInstaller.Outcome.keptNewer("0.5.0-12").version == ReleaseVersion("0.5.0"))
        #expect(RuntimeInstaller.Outcome.notBundled.version == nil)
    }
}
