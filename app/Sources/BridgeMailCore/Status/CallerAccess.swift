/// Plain words for what local and remote callers can do under the settings.
///
/// The server decides (policy.py, `allowed_tools`); this only describes it. A
/// remote caller gets what Permissions and the remote limit both allow. Its
/// sign-in token can narrow that further, which the app can't see.
public enum CallerAccess {
    /// The profile's name, as the Permissions tab shows it.
    static func name(_ profile: Profile) -> String {
        switch profile {
        case .readOnly: return "Read only"
        case .organize: return "Organize"
        case .custom: return "Custom"
        }
    }

    /// The Status window's Permissions line while nothing is paused or broken.
    /// With `otherFolder`, the remote server reads another folder's settings,
    /// so these say nothing about remote callers.
    static func permissionsLine(_ settings: Settings, otherFolder: Bool = false) -> String {
        let local = name(settings.profile)
        if otherFolder { return "Local: \(local) · Remote: Unknown" }
        guard let remote = settings.remote else { return local }
        let remoteName: String
        if !isOn(remote) {
            remoteName = "Off"
        } else if remote.maxProfile == .readOnly {
            remoteName = name(.readOnly)
        } else {
            remoteName = local
        }
        return "Local: \(local) · Remote: \(remoteName)"
    }

    /// What "Same as Permissions tab" means now, for under that choice.
    public static func permissionsDescription(_ settings: Settings) -> String {
        let current = "Currently " + name(settings.profile)
        if settings.profile == .readOnly { return current }
        let tools = writeTools(settings)
        guard !tools.isEmpty else { return current + ": read only" }
        return current + ": " + list(["read"] + tools.map(shortWords))
    }

    /// What remote callers can do right now, in one or two sentences.
    /// `otherFolder` is as for the Permissions line.
    public static func remoteNow(_ settings: Settings, otherFolder: Bool = false) -> String {
        if otherFolder {
            return
                "The remote server uses a different data folder, so this app can't tell what remote callers can do."
        }
        guard let remote = settings.remote, remote.enabled else {
            return "Remote access is off, so remote callers can't do anything."
        }
        guard isOn(remote) else {
            return "Remote access isn't completely set up, so remote callers can't do anything."
        }
        if settings.killSwitch {
            return
                "bridge-mail-mcp is paused, so remote callers can't do anything until you resume."
        }
        let tools = remote.maxProfile == .organize ? writeTools(settings) : []
        guard !tools.isEmpty else { return "Right now, remote callers can only read mail." }
        return "Right now, remote callers can " + list(["read mail"] + tools.map(words)) + "."
    }

    /// Whether remote calls can run, as the server's `remote_enabled` decides.
    private static func isOn(_ remote: RemoteSettings) -> Bool {
        remote.enabled && remote.missingForStart.isEmpty
    }

    /// The tools that change mail which the profile allows, in a fixed order.
    private static func writeTools(_ settings: Settings) -> [MailTool] {
        switch settings.profile {
        case .readOnly: return []
        case .organize: return MailTool.allCases
        case .custom: return MailTool.allCases.filter(settings.enabledTools.contains)
        }
    }

    private static func shortWords(_ tool: MailTool) -> String {
        switch tool {
        case .createDraft: return "write drafts"
        case .moveMessage: return "move"
        case .setFlags: return "flag"
        }
    }

    private static func words(_ tool: MailTool) -> String {
        switch tool {
        case .createDraft: return "write drafts"
        case .moveMessage: return "move mail"
        case .setFlags: return "flag mail"
        }
    }

    /// "a and b", or "a, b, and c".
    private static func list(_ items: [String]) -> String {
        guard items.count > 2, let last = items.last else {
            return items.joined(separator: " and ")
        }
        return items.dropLast().joined(separator: ", ") + ", and " + last
    }
}
