import AppKit
import BridgeMailCore
import SwiftUI

@main
struct BridgeMailMCPApp: App {
    @State private var model: AppModel
    @State private var setup: SetupModel
    @State private var updates: UpdateModel
    /// Whether there is no account yet: then Settings opens on Setup at launch.
    private let needsSetup: Bool

    init() {
        let model = AppModel.standard()
        _model = State(initialValue: model)
        _setup = State(initialValue: SetupModel(app: model, commands: model.commands))
        let updates = UpdateModel.standard()
        _updates = State(initialValue: updates)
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
        updates.start()
    }

    var body: some Scene {
        MenuBarExtra {
            MenuContent(model: model, updates: updates)
        } label: {
            Image(
                nsImage: StatusIcon.image(
                    for: model.hasRead ? model.status.level : nil,
                    active: model.hasRead && model.recentActivity)
            )
            .accessibilityLabel(
                model.hasRead
                    ? model.status.accessibilityLabel
                        + (model.recentActivity ? ". The assistant just made a call" : "")
                    : "bridge-mail-mcp: checking"
            )
        }

        // A menu bar app opens no window at launch.
        Window(WindowTitle.status, id: AppInfo.statusWindowID) {
            StatusWindow(model: model)
        }
        .environment(updates)
        .defaultLaunchBehavior(.suppressed)
        .defaultSize(width: 640, height: 620)

        Window(WindowTitle.settings, id: AppInfo.settingsWindowID) {
            SettingsWindow(model: model, setup: setup)
        }
        .environment(updates)
        .defaultLaunchBehavior(needsSetup ? .presented : .suppressed)
        .defaultSize(width: 640, height: 620)
    }
}

/// Window titles. The menu item that opens each window starts with the same words.
enum WindowTitle {
    static let status = "Status and Activity"
    static let settings = "Settings"
}

/// The menu bar icon: an envelope colored by the status, with a small dot in
/// the accent color for a few seconds after the assistant makes a call.
enum StatusIcon {
    static func image(for level: StatusLevel?, active: Bool = false) -> NSImage {
        let envelope = envelope(for: level)
        guard active else { return envelope }
        // Drawn on each appearance, so the dot follows the accent color.
        let size = envelope.size
        let image = NSImage(size: size, flipped: false) { rect in
            envelope.draw(in: rect)
            let diameter = (size.height * 0.45).rounded()
            let dot = NSRect(
                x: rect.maxX - diameter, y: rect.minY, width: diameter, height: diameter)
            // A gap around the dot, so it stands apart from the envelope.
            NSGraphicsContext.current?.compositingOperation = .clear
            NSBezierPath(ovalIn: dot.insetBy(dx: -1.5, dy: -1.5)).fill()
            NSGraphicsContext.current?.compositingOperation = .sourceOver
            NSColor.controlAccentColor.setFill()
            NSBezierPath(ovalIn: dot).fill()
            return true
        }
        image.isTemplate = false
        return image
    }

    private static func envelope(for level: StatusLevel?) -> NSImage {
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

    /// Asks before doing something the user may not expect. True for `action`.
    static func confirm(_ title: String, _ text: String, action: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: action)
        alert.addButton(withTitle: "Cancel")
        NSApplication.shared.activate()
        return alert.runModal() == .alertFirstButtonReturn
    }

    /// The result of **Check for Updates**, with a button to the releases
    /// page when a newer release exists.
    static func showUpdate(_ message: String, page: URL?) {
        let alert = NSAlert()
        let parts = message.split(separator: "\n", maxSplits: 1)
        alert.messageText = String(parts.first ?? "")
        alert.informativeText = parts.count > 1 ? String(parts[1]) : ""
        if let page {
            alert.addButton(withTitle: "Open the Releases Page")
            alert.addButton(withTitle: "Later")
            NSApplication.shared.activate()
            if alert.runModal() == .alertFirstButtonReturn { NSWorkspace.shared.open(page) }
        } else {
            NSApplication.shared.activate()
            alert.runModal()
        }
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
    let updates: UpdateModel
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Text(verbatim: model.hasRead ? model.status.summary : "Checking...")
        Button(WindowTitle.status) { open(AppInfo.statusWindowID) }
        if let version = updates.available, let page = updates.releasePage {
            Button("Download bridge-mail-mcp \(version.description)\u{2026}") {
                NSWorkspace.shared.open(page)
            }
        }
        Divider()
        // Shown for a missing or broken file too: Pause then explains why it
        // can't save and gives the Terminal command that always works.
        let paused = model.settings.isPaused
        Button(paused ? "Resume" : "Pause") {
            if case .invalid = model.settings, model.canRepair {
                // Pause can't save a file with a problem; Repair can.
                RepairButton.repair(model)
            } else {
                Alerts.saving { await model.setPaused(!paused) }
            }
        }
        .disabled(model.isSaving || !model.hasRead)
        Button(WindowTitle.settings + "\u{2026}") { open(AppInfo.settingsWindowID) }
            .keyboardShortcut(",")
        Button("Check for Updates\u{2026}") {
            Task { @MainActor in
                let message = await updates.checkNow()
                Alerts.showUpdate(
                    message, page: updates.available.flatMap { _ in updates.releasePage })
            }
        }
        .disabled(updates.isChecking)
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
