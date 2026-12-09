import AppKit
import BridgeMailCore
import SwiftUI

@main
struct BridgeMailMCPApp: App {
    var body: some Scene {
        MenuBarExtra(AppInfo.displayName, systemImage: "envelope") {
            MenuContent()
        }

        Window(AppInfo.displayName, id: AppInfo.mainWindowID) {
            MainWindow()
        }
        // A menu bar app opens no window at launch.
        .defaultLaunchBehavior(.suppressed)
    }
}

struct MenuContent: View {
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Button("Open \(AppInfo.displayName)") {
            openWindow(id: AppInfo.mainWindowID)
            NSApplication.shared.activate()
        }
        Divider()
        Button("Quit") {
            NSApplication.shared.terminate(nil)
        }
        .keyboardShortcut("q")
    }
}

struct MainWindow: View {
    var body: some View {
        Text(AppInfo.displayName)
            .frame(minWidth: 480, minHeight: 320)
    }
}
