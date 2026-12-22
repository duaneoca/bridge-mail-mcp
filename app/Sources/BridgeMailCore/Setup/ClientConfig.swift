import Foundation

/// What an AI app needs to start the server: the installed runtime's Python
/// and fixed arguments, never a password (hard rule 7). Claude Desktop gets
/// it as an extension the user opens and confirms; other apps get settings
/// to copy (decisions/0030).
public struct ClientConfig: Sendable {
    /// The Python every server runs, `runtime/current/bin/python3`. Its path
    /// doesn't change between releases, so an update needs no new entry.
    public let python: String
    /// Set only when the app uses another data folder than the default, as
    /// debug builds can; release builds never do.
    public let dataFolder: String?
    /// The extension's version, the app's own.
    public let version: String

    /// A config for the server run by `python`.
    public init(python: String, dataFolder: String? = nil, version: String) {
        self.python = python
        self.dataFolder = dataFolder
        self.version = version
    }

    /// The name of the entry in an AI app's list of servers.
    public static let serverName = "bridge-mail-mcp"
    /// The arguments of the local server, as `bridge-mail-mcp serve` runs it.
    public static let arguments = ["-I", "-B", "-m", "bridge_mail_mcp", "serve"]
    /// Claude Desktop's bundle identifier.
    public static let claudeDesktop = "com.anthropic.claudefordesktop"

    var environment: [String: String] {
        dataFolder.map { ["BRIDGE_MAIL_MCP_HOME": $0] } ?? [:]
    }

    /// The entry, as most AI apps write it under `mcpServers`.
    var entry: [String: Any] {
        var entry: [String: Any] = ["command": python, "args": Self.arguments]
        if !environment.isEmpty { entry["env"] = environment }
        return entry
    }

    /// Settings to paste into an AI app that lists its servers as JSON.
    public var settingsText: String {
        let block = ["mcpServers": [Self.serverName: entry]]
        let data =
            (try? JSONSerialization.data(
                withJSONObject: block,
                options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]))
        return data.flatMap { String(data: $0, encoding: .utf8) } ?? ""
    }

    /// The extension's manifest (MCP Bundle format). The server it starts
    /// lives outside the bundle, in the runtime the app keeps current.
    func manifest() throws -> Data {
        var config: [String: Any] = ["command": python, "args": Self.arguments]
        if !environment.isEmpty { config["env"] = environment }
        let manifest: [String: Any] = [
            "manifest_version": "0.3",
            "name": Self.serverName,
            "display_name": Self.serverName,
            "version": version,
            "description":
                "Proton Mail through Proton Mail Bridge. Permissions are set in the "
                + "bridge-mail-mcp menu bar app.",
            "author": ["name": Self.serverName],
            "repository": [
                "type": "git", "url": "https://github.com/duaneoca/bridge-mail-mcp",
            ],
            "license": "MIT",
            "server": [
                "type": "binary",
                "entry_point": Self.readmeName,
                "mcp_config": config,
            ],
            "tools_generated": true,
            "compatibility": ["platforms": ["darwin"]],
        ]
        return try JSONSerialization.data(
            withJSONObject: manifest,
            options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
    }

    static let readmeName = "README.txt"
    static let readme = """
        This extension starts the bridge-mail-mcp server that the bridge-mail-mcp \
        menu bar app installs. It holds no password and no program of its own. \
        Permissions are set in the menu bar app.

        """

    /// Write the extension, `bridge-mail-mcp.mcpb`, into a private folder
    /// inside `temporary` (the user's own temporary folder), replacing the
    /// one made last time, and return its path.
    public func makeExtension(in temporary: String = NSTemporaryDirectory()) throws -> String {
        let manager = FileManager.default
        let work = (temporary as NSString).appendingPathComponent("bridge-mail-mcp-extension")
        try? manager.removeItem(atPath: work)
        // Made afresh, never reused: creating fails if anything, even a
        // link, is still there, so nothing is followed or packed by mistake.
        try manager.createDirectory(
            atPath: work, withIntermediateDirectories: false,
            attributes: [.posixPermissions: 0o700])
        var info = stat()
        guard lstat(work, &info) == 0, info.st_mode & S_IFMT == S_IFDIR,
            info.st_uid == geteuid(), info.st_mode & 0o077 == 0
        else { throw ClientConfigError.couldNotPack }
        try manager.createDirectory(
            atPath: work + "/bundle", withIntermediateDirectories: false,
            attributes: [.posixPermissions: 0o700])
        try manifest().write(to: URL(fileURLWithPath: work + "/bundle/manifest.json"))
        try Data(Self.readme.utf8).write(
            to: URL(fileURLWithPath: work + "/bundle/" + Self.readmeName))
        let output = work + "/" + Self.serverName + ".mcpb"
        // An MCP Bundle is a zip archive with the manifest at its top level.
        let zipped = try RemoteService.capture(
            "/usr/bin/ditto", ["-c", "-k", "--norsrc", work + "/bundle", output], seconds: 30)
        guard zipped.status == 0, manager.fileExists(atPath: output) else {
            throw ClientConfigError.couldNotPack
        }
        return output
    }
}

/// Why the extension couldn't be made.
public enum ClientConfigError: Error, Equatable {
    case couldNotPack

    /// What the Setup tab shows.
    public var message: String {
        "The extension couldn't be made. Use Copy Settings instead, as the troubleshooting "
            + "guide shows for Claude Desktop."
    }
}
