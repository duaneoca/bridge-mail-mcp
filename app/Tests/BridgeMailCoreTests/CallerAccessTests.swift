import Foundation
import Testing

@testable import BridgeMailCore

struct CallerAccessTests {
    static func settings(
        _ profile: Profile, tools: Set<MailTool> = [], remote: RemoteProfile? = .organize,
        remoteOn: Bool = true, paused: Bool = false
    ) -> Settings {
        var settings = Settings()
        settings.profile = profile
        settings.enabledTools = tools
        settings.killSwitch = paused
        if let remote {
            var section = RemoteSettings()
            section.enabled = remoteOn
            section.publicURL = "https://mail.example.com/mcp"
            section.issuer = "https://example.us.auth0.com/"
            section.allowedSubjects = ["auth0|example"]
            section.maxProfile = remote
            settings.remote = section
        }
        return settings
    }

    @Test(arguments: [
        (settings(.organize, remote: .readOnly), "Local: Organize · Remote: Read only"),
        (settings(.organize), "Local: Organize · Remote: Organize"),
        // The remote limit never gives more than Permissions.
        (settings(.readOnly), "Local: Read only · Remote: Read only"),
        (settings(.readOnly, remote: .readOnly), "Local: Read only · Remote: Read only"),
        (settings(.custom, tools: [.createDraft]), "Local: Custom · Remote: Custom"),
        (settings(.custom, remote: .readOnly), "Local: Custom · Remote: Read only"),
        (settings(.organize, remoteOn: false), "Local: Organize · Remote: Off"),
        (settings(.readOnly, remote: nil), "Read only"),
        (settings(.organize, remote: nil), "Organize"),
        (settings(.custom, remote: nil), "Custom"),
    ])
    func permissionsLine(settings: Settings, text: String) {
        #expect(CallerAccess.permissionsLine(settings) == text)
    }

    @Test(arguments: [
        (settings(.readOnly), "Currently Read only"),
        // Switches left on in the file count only under Custom.
        (settings(.readOnly, tools: [.createDraft]), "Currently Read only"),
        (settings(.organize), "Currently Organize: read, write drafts, move, and flag"),
        (settings(.custom), "Currently Custom: read only"),
        (settings(.custom, tools: [.createDraft]), "Currently Custom: read and write drafts"),
        (
            settings(.custom, tools: [.setFlags, .moveMessage]),
            "Currently Custom: read, move, and flag"
        ),
        (
            settings(.custom, tools: Set(MailTool.allCases)),
            "Currently Custom: read, write drafts, move, and flag"
        ),
    ])
    func permissionsDescription(settings: Settings, text: String) {
        #expect(CallerAccess.permissionsDescription(settings) == text)
    }

    static let onlyRead = "Right now, remote callers can only read mail."
    static let everything =
        "Right now, remote callers can read mail, write drafts, move mail, and flag mail."
    static let off = "Remote access is off, so remote callers can't do anything."

    @Test(arguments: [
        (settings(.readOnly), onlyRead),
        (settings(.readOnly, tools: [.createDraft]), onlyRead),
        (settings(.organize), everything),
        (settings(.organize, remote: .readOnly), onlyRead),
        (settings(.custom), onlyRead),
        (
            settings(.custom, tools: [.createDraft]),
            "Right now, remote callers can read mail and write drafts."
        ),
        (settings(.custom, tools: Set(MailTool.allCases)), everything),
        (settings(.custom, tools: Set(MailTool.allCases), remote: .readOnly), onlyRead),
        (settings(.organize, remoteOn: false), off),
        (settings(.organize, remoteOn: false, paused: true), off),
        (settings(.organize, remote: nil), off),
        (
            settings(.organize, paused: true),
            "bridge-mail-mcp is paused, so remote callers can't do anything until you resume."
        ),
    ])
    func remoteNow(settings: Settings, text: String) {
        #expect(CallerAccess.remoteNow(settings) == text)
    }

    /// The server refuses every remote call until the setup is complete.
    @Test func incompleteSetupCountsAsOff() {
        var settings = Self.settings(.organize)
        settings.remote?.allowedSubjects = []
        #expect(
            CallerAccess.remoteNow(settings)
                == "Remote access isn't completely set up, so remote callers can't do anything.")
        #expect(CallerAccess.permissionsLine(settings) == "Local: Organize · Remote: Off")
    }

    /// The remote server reads another folder's settings, so whatever these
    /// say, the app must not claim that remote callers can do less.
    @Test(arguments: [
        settings(.organize, remoteOn: false), settings(.organize, remote: .readOnly),
        settings(.organize, remote: nil), settings(.organize, paused: true),
    ])
    func anotherDataFolderIsUnknown(settings: Settings) {
        #expect(
            CallerAccess.remoteNow(settings, otherFolder: true)
                == "The remote server uses a different data folder, so this app can't tell what remote callers can do."
        )
        #expect(
            CallerAccess.permissionsLine(settings, otherFolder: true)
                == "Local: Organize · Remote: Unknown")
    }
}
