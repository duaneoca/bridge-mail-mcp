import Foundation
import Testing

@testable import BridgeMailCore

/// Setup against the real server and GreenMail, run by hand (docs/internal/testing.md):
///
///     docker compose -f server/tests/docker-compose.yml up -d
///     TEST_RUNNER_BRIDGE_MAIL_MCP_E2E_PYTHON=<runtime>/bin/python3 xcodebuild ... test
///
/// It stores GreenMail's synthetic password in the login Keychain under its
/// own service name, never the one the server uses, and removes it at the end.
@MainActor
struct SetupEndToEndTests {
    nonisolated static let python = ProcessInfo.processInfo.environment[
        "BRIDGE_MAIL_MCP_E2E_PYTHON"]
    static let service = "bridge_mail_mcp_e2e_test"
    static let user = "tester@example.test"

    @Test(.enabled(if: python != nil, "set BRIDGE_MAIL_MCP_E2E_PYTHON to run"))
    func setupWorksAgainstGreenMail() async throws {
        let folder = try TempFolder()
        defer {
            _ = try? RemoteService.capture(
                "/usr/bin/security",
                ["delete-generic-password", "-s", Self.service, "-a", Self.user], seconds: 10)
        }
        try folder.write(
            #"{"schema_version": 1, "kill_switch": false, "profile": "read_only", "account": {"bridge_user": "\#(Self.user)", "imap_host": "127.0.0.1", "imap_port": 3993, "imap_security": "ssl", "keychain_service": "\#(Self.service)"}}"#
        )
        let app = AppModel(
            reader: ActivityReader(path: folder.path + "/activity.db"), store: folder.store)
        await app.refresh()
        let setup = SetupModel(
            app: app,
            commands: ServerCommands(python: try #require(Self.python), dataFolder: folder.path))
        setup.fill()
        setup.password = "greenmail-test-only"
        await setup.saveAccount()
        #expect(
            setup.accountMessage?.isProblem == false, "\(String(describing: setup.accountMessage))")

        // GreenMail's certificate, as Bridge would export it.
        let shown = try RemoteService.capture(
            "/usr/bin/openssl", ["s_client", "-connect", "127.0.0.1:3993"], input: Data(),
            seconds: 15)
        let text = String(decoding: shown.output, as: UTF8.self)
        let start = try #require(text.range(of: "-----BEGIN CERTIFICATE-----"))
        let end = try #require(text.range(of: "-----END CERTIFICATE-----"))
        let pem = folder.path + "/cert.pem"
        try Data((text[start.lowerBound..<end.upperBound] + "\n").utf8).write(
            to: URL(fileURLWithPath: pem))

        await setup.compare(exportedFile: URL(fileURLWithPath: pem))
        #expect(setup.certificate?.exportedMatches == true)
        #expect(setup.canTrust)
        await setup.trust()
        #expect(setup.certificate?.trusted == true)
        let report = try #require(setup.report)
        #expect(report.allOK, "\(report.items)")
        #expect(report.items.map(\.key).contains("login"))

        // Bridge's private key is refused without being quoted.
        let key = folder.path + "/key.pem"
        try Data("-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n".utf8).write(
            to: URL(fileURLWithPath: key))
        await setup.compare(exportedFile: URL(fileURLWithPath: key))
        #expect(setup.certificateMessage?.text.contains("private key") == true)
        #expect(setup.certificateMessage?.text.contains("AAAA") == false)

        // A wrong password is reported by the check.
        setup.password = "wrong-password"
        await setup.saveAccount()
        #expect(
            setup.report?.items.first { $0.key == "login" }?.ok == false,
            "\(String(describing: setup.accountMessage)) \(String(describing: setup.report))")
    }
}
