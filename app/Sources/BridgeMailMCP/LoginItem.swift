import ServiceManagement

/// Open at Login, through macOS's login items. Off until the user turns it on.
@MainActor
enum LoginItem {
    static var isEnabled: Bool { SMAppService.mainApp.status == .enabled }

    /// Turns it on or off. Returns what to tell the user if macOS refused.
    static func set(_ enabled: Bool) -> String? {
        do {
            if enabled {
                try SMAppService.mainApp.register()
            } else {
                try SMAppService.mainApp.unregister()
            }
            return nil
        } catch {
            return "Couldn't turn Open at Login on or off\n"
                + "Open System Settings > General > Login Items & Extensions and change it there. "
                + "(\(error.localizedDescription))"
        }
    }
}
