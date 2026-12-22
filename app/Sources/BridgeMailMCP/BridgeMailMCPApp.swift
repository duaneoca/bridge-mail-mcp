import AppKit
import BridgeMailCore
import SwiftUI

@main
struct BridgeMailMCPApp: App {
    @State private var model: AppModel
    @State private var setup: SetupModel
    /// Whether there is no account yet: then Settings opens on Setup at launch.
    private let needsSetup: Bool

    init() {
        let model = AppModel.standard()
        _model = State(initialValue: model)
        _setup = State(initialValue: SetupModel(app: model, commands: model.commands))
        switch SettingsStore.standard().load() {
        case .valid(let settings): needsSetup = settings.account == nil
        case .missing: needsSetup = true
        case .invalid: needsSetup = false  // Permissions explains it; Setup can't fix it yet
        }
        if needsSetup {
            UserDefaults.standard.set(SettingsTab.setup.rawValue, forKey: SettingsTab.key)
        }
        // Started here, not from a view, so it runs whether or not any view appears.
        model.start()
    }

    var body: some Scene {
        MenuBarExtra {
            MenuContent(model: model)
        } label: {
            Image(nsImage: StatusIcon.image(for: model.hasRead ? model.status.level : nil))
                .accessibilityLabel(
                    model.hasRead ? model.status.accessibilityLabel : "bridge-mail-mcp: checking"
                )
        }

        // A menu bar app opens no window at launch.
        Window(WindowTitle.status, id: AppInfo.statusWindowID) {
            StatusWindow(model: model)
        }
        .defaultLaunchBehavior(.suppressed)
        .defaultSize(width: 640, height: 620)

        Window(WindowTitle.settings, id: AppInfo.settingsWindowID) {
            SettingsWindow(model: model, setup: setup)
        }
        .defaultLaunchBehavior(needsSetup ? .presented : .suppressed)
        .defaultSize(width: 640, height: 620)
    }
}

/// Window titles. The menu item that opens each window starts with the same words.
enum WindowTitle {
    static let status = "Status and Activity"
    static let settings = "Settings"
}

/// The menu bar icon: an envelope colored by the status.
enum StatusIcon {
    static func image(for level: StatusLevel?) -> NSImage {
        let base = NSImage.SymbolConfiguration(pointSize: 14, weight: .regular)
        let color: NSColor?
        switch level {
        case nil: color = nil
        case .unknown, .good: color = .systemGreen
        case .notice: color = .systemYellow
        case .problem: color = .systemRed
        }
        let name = color == nil ? "envelope" : "envelope.fill"
        let configuration = color.map { base.applying(.init(paletteColors: [$0])) } ?? base
        guard
            let image = NSImage(systemSymbolName: name, accessibilityDescription: nil)?
                .withSymbolConfiguration(configuration)
        else { return NSImage() }
        // Before the first read the icon follows the menu bar's own color.
        image.isTemplate = color == nil
        return image
    }
}

/// Shows a message the user needs to see, from the menu or the window.
@MainActor
enum Alerts {
    static func show(_ message: String) {
        let alert = NSAlert()
        let parts = message.split(separator: "\n", maxSplits: 1)
        // Messages can quote the settings file, so they are escaped like any file text.
        alert.messageText = DisplayText.clean(parts.first.map(String.init) ?? message, limit: 300)
        alert.informativeText =
            parts.count > 1
            ? String(parts[1]).split(separator: "\n", omittingEmptySubsequences: false)
                .map { DisplayText.clean(String($0), limit: 1_500) }.joined(separator: "\n")
            : ""
        alert.alertStyle = .warning
        NSApplication.shared.activate()
        alert.runModal()
    }

    /// Runs a settings change and shows its message if it failed.
    static func saving(_ work: @escaping @MainActor () async -> String?) {
        Task { @MainActor in
            if let message = await work() { show(message) }
        }
    }
}

struct MenuContent: View {
    let model: AppModel
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Text(verbatim: model.hasRead ? model.status.summary : "Checking...")
        Button(WindowTitle.status) { open(AppInfo.statusWindowID) }
        Divider()
        // Shown for a missing or broken file too: Pause then explains why it
        // can't save and gives the Terminal command that always works.
        let paused = model.settings.isPaused
        Button(paused ? "Resume" : "Pause") {
            Alerts.saving { await model.setPaused(!paused) }
        }
        .disabled(model.isSaving || !model.hasRead)
        Button(WindowTitle.settings + "\u{2026}") { open(AppInfo.settingsWindowID) }
            .keyboardShortcut(",")
        Divider()
        Button("Quit") {
            NSApplication.shared.terminate(nil)
        }
        .keyboardShortcut("q")
    }

    private func open(_ window: String) {
        openWindow(id: window)
        NSApplication.shared.activate()
    }
}
