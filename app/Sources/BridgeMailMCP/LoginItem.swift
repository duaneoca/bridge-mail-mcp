import ServiceManagement

/// Open at Login, through macOS's login items. Off until the user turns it on.
@MainActor
enum LoginItem {
    /// On, including when macOS is waiting for the user to approve it.
    static var isEnabled: Bool {
        let status = SMAppService.mainApp.status
        return status == .enabled || status == .requiresApproval
    }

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
