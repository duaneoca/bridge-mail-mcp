import Foundation
import Testing

@testable import BridgeMailCore

struct ActivityPulseTests {
    static let now = StatusModelTests.now

    @Test func callsAlreadyThereDontLightIt() {
        var pulse = ActivityPulse()
        pulse.update(newestID: 40, now: Self.now)
        #expect(!pulse.isOn(at: Self.now))
    }

    @Test func aNewCallLightsItForAFewSeconds() {
        var pulse = ActivityPulse()
        pulse.update(newestID: 40, now: Self.now)
        pulse.update(newestID: 41, now: Self.now)
        #expect(pulse.isOn(at: Self.now))
        #expect(pulse.isOn(at: Self.now + ActivityPulse.seconds - 0.5))
        #expect(!pulse.isOn(at: Self.now + ActivityPulse.seconds))
    }

    @Test func theSameCallDoesntLightItAgain() {
        var pulse = ActivityPulse()
        pulse.update(newestID: 40, now: Self.now)
        pulse.update(newestID: 41, now: Self.now)
        pulse.update(newestID: 41, now: Self.now + 10)
        #expect(!pulse.isOn(at: Self.now + 10))
    }

    @Test func aFirstCallAfterAnEmptyLogLightsIt() {
        var pulse = ActivityPulse()
        pulse.update(newestID: nil, now: Self.now)
        pulse.update(newestID: 1, now: Self.now)
        #expect(pulse.isOn(at: Self.now))
    }

    @Test func noLogYetThenOldCallsDontLightIt() {
        var pulse = ActivityPulse()
        pulse.update(newestID: nil, readLog: false, now: Self.now)
        pulse.update(newestID: 7, now: Self.now)
        #expect(!pulse.isOn(at: Self.now))
    }

    @Test func aReplacedLogsEmptyReadDoesntResetIt() {
        var pulse = ActivityPulse()
        pulse.update(newestID: 50, now: Self.now)
        pulse.update(newestID: nil, now: Self.now + 1)  // a new file's first read
        pulse.update(newestID: 3, now: Self.now + 2)
        #expect(!pulse.isOn(at: Self.now + 2))
    }

    @Test func aNewLogStartingAgainDoesntLightIt() {
        var pulse = ActivityPulse()
        pulse.update(newestID: 900, now: Self.now)
        pulse.update(newestID: 3, now: Self.now + 10)
        #expect(!pulse.isOn(at: Self.now + 10))
        pulse.update(newestID: 4, now: Self.now + 11)
        #expect(pulse.isOn(at: Self.now + 11))
    }

    @Test func aClockSetBackDoesntKeepItOn() {
        var pulse = ActivityPulse()
        pulse.update(newestID: 1, now: Self.now)
        pulse.update(newestID: 2, now: Self.now)
        #expect(!pulse.isOn(at: Self.now - 60))
    }
}

@MainActor
struct ActivityPulseModelTests {
    @Test func theModelLightsTheDotForANewCallOnly() async throws {
        let log = try TestLog()
        try log.call(1)
        let clock = TestClock()
        let model = AppModel(
            reader: log.reader, store: log.folder.store, clock: { clock.now })
        await model.refresh()
        #expect(!model.recentActivity)
        try log.call(2)
        await model.refresh()
        #expect(model.recentActivity)
        clock.now += ActivityPulse.seconds
        await model.refresh()
        #expect(!model.recentActivity)
    }
}

final class TestClock: @unchecked Sendable {
    private let lock = NSLock()
    private var value = StatusModelTests.now
    var now: Date {
        get { lock.withLock { value } }
        set { lock.withLock { value = newValue } }
    }
}
