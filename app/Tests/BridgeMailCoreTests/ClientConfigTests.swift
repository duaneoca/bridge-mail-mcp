import Foundation
import Testing

@testable import BridgeMailCore

struct ClientConfigTests {
    static let python =
        "/Users/someone/Library/Application Support/BridgeMailMCP/runtime/current/bin/python3"

    private func json(_ text: String) throws -> [String: Any] {
        try #require(
            JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any])
    }

    @Test func settingsNameThePythonAndArgumentsOnly() throws {
        let text = ClientConfig(python: Self.python, version: "0.4.0").settingsText
        let block = try json(text)
        let servers = try #require(block["mcpServers"] as? [String: Any])
        let entry = try #require(servers["bridge-mail-mcp"] as? [String: Any])
        #expect(entry["command"] as? String == Self.python)
        #expect(entry["args"] as? [String] == ["-I", "-B", "-m", "bridge_mail_mcp", "serve"])
        #expect(entry["env"] == nil)
        #expect(Set(entry.keys) == ["command", "args"])
        #expect(!text.contains(#"\/"#))
    }

    @Test func anotherDataFolderIsNamed() throws {
        let text = ClientConfig(python: Self.python, dataFolder: "/tmp/x", version: "1")
            .settingsText
        let entry = try #require(
            (try json(text)["mcpServers"] as? [String: Any])?["bridge-mail-mcp"] as? [String: Any])
        #expect(entry["env"] as? [String: String] == ["BRIDGE_MAIL_MCP_HOME": "/tmp/x"])
    }

    @Test func theExtensionIsAZipWithTheManifestAtTheTop() throws {
        let folder = try TempFolder()
        let config = ClientConfig(python: Self.python, version: "0.4.0")
        let path = try config.makeExtension(in: folder.path)
        #expect(path.hasSuffix("/bridge-mail-mcp.mcpb"))
        // Made again, it replaces the last one rather than piling up.
        #expect(try config.makeExtension(in: folder.path) == path)
        #expect(try FileManager.default.contentsOfDirectory(atPath: folder.path).count == 1)
        let work = (path as NSString).deletingLastPathComponent
        var info = stat()
        #expect(stat(work, &info) == 0 && info.st_mode & 0o777 == 0o700)

        let out = folder.path + "/unzipped"
        let unzip = Process()
        unzip.executableURL = URL(fileURLWithPath: "/usr/bin/ditto")
        unzip.arguments = ["-x", "-k", path, out]
        try unzip.run()
        unzip.waitUntilExit()
        let names = try FileManager.default.contentsOfDirectory(atPath: out).sorted()
        #expect(names == ["README.txt", "manifest.json"])

        let manifest = try #require(
            JSONSerialization.jsonObject(
                with: Data(contentsOf: URL(fileURLWithPath: out + "/manifest.json")))
                as? [String: Any])
        #expect(manifest["name"] as? String == "bridge-mail-mcp")
        #expect(manifest["version"] as? String == "0.4.0")
        let server = try #require(manifest["server"] as? [String: Any])
        #expect(server["type"] as? String == "binary")
        #expect(server["entry_point"] as? String == "README.txt")
        let mcp = try #require(server["mcp_config"] as? [String: Any])
        #expect(mcp["command"] as? String == Self.python)
        #expect(mcp["args"] as? [String] == ClientConfig.arguments)
        #expect(mcp["env"] == nil)
    }
}

@MainActor
struct ClientSetupTests {
    @Test func withoutAServerThereIsNothingToAdd() async throws {
        let folder = try TempFolder()
        let app = AppModel(
            reader: ActivityReader(path: folder.path + "/activity.db"), store: folder.store,
            clock: { StatusModelTests.now })
        let setup = SetupModel(app: app, commands: nil)
        #expect(setup.clientConfig(version: "1") == nil)
        #expect(await setup.makeExtension(version: "1") == nil)
        #expect(setup.clientMessage?.text == ServerCommandError.notInstalled.message)
    }

    @Test func theConfigUsesTheServersPythonAndNamesATestFolder() throws {
        let folder = try TempFolder()
        let server = FakeServer()
        let app = AppModel(
            reader: ActivityReader(path: folder.path + "/activity.db"), store: folder.store,
            clock: { StatusModelTests.now })
        let commands = server.commands(folder)
        let setup = SetupModel(app: app, commands: commands)
        let config = try #require(setup.clientConfig(version: "1"))
        #expect(config.python == commands.python)
        #expect(config.dataFolder == folder.path)
    }
}
