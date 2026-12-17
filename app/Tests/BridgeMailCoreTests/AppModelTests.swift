import Foundation
import Testing

@testable import BridgeMailCore

@MainActor
struct AppModelTests {
    static let readOnly =
        "{\"schema_version\": 1, \"kill_switch\": false, \"profile\": \"read_only\"}"

    static func model(_ folder: TempFolder) -> AppModel {
        AppModel(
            reader: ActivityReader(path: folder.path + "/activity.db"), store: folder.store,
            clock: { StatusModelTests.now })
    }

    @Test func refreshReadsBothFiles() async throws {
        let folder = try TempFolder()
        let model = Self.model(folder)
        #expect(!model.hasRead)
        await model.refresh()
        #expect(model.hasRead)
        #expect(model.settings == .missing)
        #expect(model.status.level == .problem)

        try folder.write(Self.readOnly)
        await model.refresh()
        guard case .valid(let settings) = model.settings else {
            Issue.record("\(model.settings)")
            return
        }
        #expect(settings.profile == .readOnly)
    }

    @Test func changesSaveAndShowAtOnce() async throws {
        let folder = try TempFolder()
        try folder.write(Self.readOnly)
        let model = Self.model(folder)
        #expect(await model.change { $0.profile = .organize } == nil)
        #expect(model.settings.validSettings?.profile == .organize)
        #expect(try folder.read().contains("\"profile\": \"organize\""))
        #expect(!model.isSaving)

        #expect(await model.setPaused(true) == nil)
        #expect(model.settings.validSettings?.killSwitch == true)
        #expect(await model.setPaused(false) == nil)
        #expect(model.settings.validSettings?.killSwitch == false)
    }

    @Test func blockingFollowsTheServersRules() async throws {
        let folder = try TempFolder()
        try folder.write(Self.readOnly)
        let model = Self.model(folder)
        #expect(await model.block(" Folders/Receipts ") == nil)
        #expect(await model.block("folders/RECEIPTS/") == "That folder is already on the list")
        #expect(await model.block("Folders/Trash") == "Trash and Spam are always on this list")
        #expect(model.settings.validSettings?.blockedFolders == ["Folders/Receipts"])
        #expect(await model.unblock("Folders/Receipts") == nil)
        #expect(model.settings.validSettings?.blockedFolders == [])
    }

    @Test func aFailedPauseSaysHowToPauseFromTerminal() async throws {
        let folder = try TempFolder()
        try folder.write("{ not json")
        let model = Self.model(folder)
        let message = try #require(await model.setPaused(true))
        #expect(message.hasPrefix("The settings file has a problem, so the app won't change it."))
        #expect(message.hasSuffix(AppModel.pauseCommand))
        // Resuming has no such fallback: there's nothing to undo from Terminal.
        let resume = try #require(await model.setPaused(false))
        #expect(!resume.contains(AppModel.pauseCommand))
    }

    @Test func anOlderReadNeverReplacesANewerOne() async throws {
        let folder = try TempFolder()
        try folder.write(Self.readOnly)
        let model = Self.model(folder)
        // Start a read, save while it runs, and let both finish in either order.
        async let slow: Void = model.refresh()
        let saved = await model.change { $0.profile = .organize }
        await slow
        #expect(saved == nil)
        await model.refresh()
        #expect(model.settings.validSettings?.profile == .organize)
    }

    @Test func startRunsTheLoopOnce() async throws {
        let folder = try TempFolder()
        let model = Self.model(folder)
        model.start()
        model.start()
        for _ in 0..<50 where !model.hasRead {
            try await Task.sleep(for: .milliseconds(20))
        }
        #expect(model.hasRead)
    }

    @Test func aMissingFileIsNeverCreated() async throws {
        let folder = try TempFolder()
        let model = Self.model(folder)
        #expect(
            await model.change { $0.includeSubjects = true } == SettingsWriteError.notSetUp.message)
        #expect(try folder.names().isEmpty)
    }
}

extension LoadedSettings {
    var validSettings: Settings? {
        if case .valid(let settings) = self { return settings }
        return nil
    }
}
