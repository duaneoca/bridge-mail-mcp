import Foundation
import Observation

/// The Setup tab: the Bridge account, its password, Bridge's certificate,
/// and a check of every part (docs/app.md#setup).
///
/// The app saves the account in `settings.json` itself. Everything that
/// needs Bridge or the Keychain goes through `ServerCommands`.
@MainActor @Observable
public final class SetupModel {
    /// What a step said: a problem, or that it worked.
    public struct Message: Sendable, Equatable {
        /// True for a problem.
        public let isProblem: Bool
        /// Plain words. Server messages are shown after DisplayText.clean.
        public let text: String
    }

    /// The steps, for showing which one is running.
    public enum Step: Sendable, Equatable {
        case account, certificate, check, client
    }

    /// The Bridge username, as typed.
    public var user = "" { didSet { edited = true } }
    /// The Bridge password, as typed. Empty keeps the stored one.
    public var password = ""
    /// Bridge's IMAP port, as typed.
    public var port = "1143" { didSet { edited = true } }
    /// STARTTLS or SSL.
    public var security = ImapSecurity.starttls { didSet { edited = true } }
    /// Bridge's host: `127.0.0.1` unless the settings say `::1`.
    public private(set) var host = "127.0.0.1"

    /// The step running now, if any.
    public private(set) var running: Step?
    /// What saving the account said.
    public private(set) var accountMessage: Message?
    /// The certificate Bridge presents, as last read.
    public private(set) var certificate: CertificateReport?
    /// What the certificate step said.
    public private(set) var certificateMessage: Message?
    /// The last check.
    public private(set) var report: CheckReport?
    /// What the check said, when it couldn't run.
    public private(set) var checkMessage: Message?

    /// Fingerprints found not to match the exported file, so a later read
    /// without the file can't offer to trust them.
    private var mismatched: Set<String> = []
    /// Whether the fields were changed since they were filled from the file.
    private var edited = false
    private let app: AppModel
    private let commands: ServerCommands?

    /// A model saving through `app` and running `commands`, or nil commands
    /// when this build carries no server.
    public init(app: AppModel, commands: ServerCommands?) {
        self.app = app
        self.commands = commands
    }

    /// Whether this build can run the server's commands.
    public var canRunCommands: Bool { commands?.isAvailable ?? false }

    // MARK: AI app

    /// The message after adding the server to an AI app.
    public var clientMessage: Message?

    /// What an AI app needs to start the server, or nil when this build
    /// carries none. The data folder is named only when it isn't the default.
    public func clientConfig(version: String) -> ClientConfig? {
        guard let commands, commands.isAvailable else { return nil }
        let folder = commands.dataFolder
        return ClientConfig(
            python: commands.python,
            dataFolder: folder == SettingsStore.defaultFolder ? nil : folder, version: version)
    }

    /// Say that Claude Desktop didn't open the extension.
    public func extensionDidNotOpen() {
        clientMessage = Message(
            isProblem: true,
            text: "Claude Desktop didn't open the extension. Open Claude Desktop, then try "
                + "again, or use Copy Settings.")
    }

    /// Make the Claude Desktop extension, off the main thread. Returns its
    /// path for the window to open with Claude Desktop, or nil after
    /// setting a message.
    public func makeExtension(version: String) async -> String? {
        guard running == nil else { return nil }
        clientMessage = nil
        guard let config = clientConfig(version: version) else {
            clientMessage = Message(isProblem: true, text: ServerCommandError.notInstalled.message)
            return nil
        }
        running = .client
        defer { running = nil }
        let made = await Self.background { Result { try config.makeExtension() } }
        switch made {
        case .success(let path):
            clientMessage = Message(
                isProblem: false,
                text: "Claude Desktop asks you to confirm. Click Install there. If Claude "
                    + "Desktop's config file also lists bridge-mail-mcp from an earlier "
                    + "version, remove that entry.")
            return path
        case .failure:
            clientMessage = Message(isProblem: true, text: ClientConfigError.couldNotPack.message)
            return nil
        }
    }

    /// The saved account, if there is one.
    public var savedAccount: Account? { app.settings.validSettings?.account }

    /// Fill the fields from the settings file, unless the user has changed them.
    public func fill() {
        guard !edited, let account = savedAccount else { return }
        user = account.bridgeUser
        port = String(account.imapPort)
        security = account.imapSecurity
        host = account.imapHost
        edited = false
    }

    // MARK: Account

    /// Save the account, then store the password if one was typed, then check.
    public func saveAccount() async {
        guard running == nil else { return }
        accountMessage = nil
        let saved = savedAccount
        let creating = app.settings == .missing
        let name = user.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty else {
            accountMessage = Message(isProblem: true, text: "Paste the username from Bridge.")
            return
        }
        guard let number = Int(port.trimmingCharacters(in: .whitespaces)) else {
            accountMessage = Message(
                isProblem: true, text: "The port must be a number, such as 1143.")
            return
        }
        // The Keychain item belongs to the username, so a new one needs its password.
        if password.isEmpty && saved?.bridgeUser != name {
            accountMessage = Message(
                isProblem: true,
                text: "Paste the password from Bridge. It isn't your Proton password.")
            return
        }
        guard password.isEmpty || commands != nil else {
            accountMessage = Message(isProblem: true, text: ServerCommandError.notInstalled.message)
            return
        }
        running = .account
        defer { running = nil }
        let account = Account(
            bridgeUser: name, imapHost: host, imapPort: number, imapSecurity: security,
            keychainService: saved?.keychainService ?? Self.keychainService)
        if let problem = await app.change(creating: true, { $0.account = account }) {
            accountMessage = Message(isProblem: true, text: problem)
            return
        }
        edited = false
        if !password.isEmpty, let commands {
            let typed = password
            let stored = await Self.background { Result { try commands.storePassword(typed) } }
            if case .failure(let error) = stored {
                accountMessage = Message(
                    isProblem: true,
                    text: "The account was saved, but the password wasn't stored. "
                        + Self.describe(error))
                return
            }
            password = ""
        }
        accountMessage = Message(
            isProblem: false,
            text: creating
                ? "Saved. A new setup starts read-only: the assistant can read and search, "
                    + "but can't write drafts or move anything."
                : "Saved.")
        running = nil
        await check()
    }

    /// The Keychain service name a new account gets, as the server's setup uses.
    public static let keychainService = "bridge_mail_mcp"

    // MARK: Certificate

    /// Read the certificate Bridge presents and compare it with the file the
    /// user exported from Bridge. Reads at most a little more than the
    /// server accepts, and never shows the file's contents.
    public func compare(exportedFile url: URL) async {
        guard running == nil else { return }
        running = .certificate
        // Off the main thread: a file that is slow to read can't freeze the window.
        let read = await Self.background {
            Result {
                let handle = try FileHandle(forReadingFrom: url)
                defer { try? handle.close() }
                return try handle.read(upToCount: ServerCommands.maxExportedBytes + 1) ?? Data()
            }
        }
        running = nil
        guard case .success(let data) = read else {
            certificate = nil
            certificateMessage = Message(
                isProblem: true,
                text: "That file can't be read. Choose the cert.pem Bridge exported.")
            return
        }
        // Bridge exports its private key beside the certificate. It is never
        // sent anywhere: refused here, before the server sees it.
        if data.range(of: Data("PRIVATE KEY".utf8)) != nil {
            certificate = nil
            certificateMessage = Message(
                isProblem: true,
                text: "That file is Bridge's private key, not its certificate. "
                    + "Choose cert.pem instead.")
            return
        }
        await readCertificate(exported: data)
    }

    /// Read the certificate Bridge presents, compared with `exported` if given.
    public func readCertificate(exported: Data? = nil) async {
        guard running == nil else { return }
        guard let commands else {
            certificateMessage = Message(
                isProblem: true, text: ServerCommandError.notInstalled.message)
            return
        }
        running = .certificate
        defer { running = nil }
        certificate = nil
        certificateMessage = nil
        let result = await Self.background {
            Result { try commands.certificate(exported: exported) }
        }
        switch result {
        case .success(let report):
            if report.exportedMatches == false { mismatched.insert(report.fingerprint) }
            certificate = report
            certificateMessage = Self.describe(report)
        case .failure(let error):
            certificateMessage = Message(isProblem: true, text: Self.describe(error))
        }
    }

    static func describe(_ report: CertificateReport) -> Message {
        switch report.exportedMatches {
        case true?:
            return report.trusted
                ? Message(
                    isProblem: false, text: "The certificates match, and it's already trusted.")
                : Message(isProblem: false, text: "The certificates match. Click Trust.")
        case false?:
            return Message(
                isProblem: true,
                text: "The certificates don't match. Don't trust it: another program may be "
                    + "answering on Bridge's port. Quit it, restart Bridge, and try again.")
        case nil:
            if report.trusted {
                return Message(isProblem: false, text: "Bridge's certificate is already trusted.")
            }
            if report.pinnedFingerprint != nil {
                return Message(
                    isProblem: true,
                    text: "Bridge presents a different certificate from the one you trusted. "
                        + "Compare it with the one Bridge exports before you trust it.")
            }
            return Message(
                isProblem: false,
                text: "Not trusted yet. Compare it with the certificate Bridge exports.")
        }
    }

    /// Whether Trust may be offered: a certificate was read and it isn't
    /// trusted, and it wasn't found to differ from the exported one.
    public var canTrust: Bool {
        guard let certificate, !certificate.trusted else { return false }
        return certificate.exportedMatches != false && !mismatched.contains(certificate.fingerprint)
    }

    /// Whether trusting now skips the comparison, so the user must be warned.
    public var trustSkipsComparison: Bool { certificate?.exportedMatches == nil }

    /// Whether trusting now replaces a certificate trusted earlier, which
    /// the user must confirm even after a match.
    public var trustReplacesPin: Bool { certificate?.pinnedFingerprint != nil }

    /// Forget the typed password, as when the Settings window closes.
    public func forgetPassword() { password = "" }

    /// Trust the certificate the user was shown (hard rule 8: only on the
    /// user's click). The server saves it only if Bridge still presents it.
    public func trust() async {
        guard running == nil, canTrust, let shown = certificate?.fingerprint, let commands else {
            return
        }
        running = .certificate
        defer { running = nil }
        let result = await Self.background { Result { try commands.trust(fingerprint: shown) } }
        switch result {
        case .success:
            certificate = certificate.map {
                CertificateReport(
                    fingerprint: $0.fingerprint, trusted: true, pinnedFingerprint: $0.fingerprint,
                    pinProblem: nil, exportedMatches: $0.exportedMatches)
            }
            certificateMessage = Message(
                isProblem: false,
                text: "Trusted. You can delete the files you exported from Bridge.")
        case .failure(let error):
            certificateMessage = Message(isProblem: true, text: Self.describe(error))
            return
        }
        running = nil
        await check()
    }

    // MARK: Check

    /// Check every part of the setup, including one login to Bridge.
    public func check() async {
        guard running == nil else { return }
        guard let commands else {
            checkMessage = Message(isProblem: true, text: ServerCommandError.notInstalled.message)
            return
        }
        running = .check
        defer { running = nil }
        checkMessage = nil
        let result = await Self.background { Result { try commands.check() } }
        switch result {
        case .success(let found): report = found
        case .failure(let error):
            report = nil
            checkMessage = Message(isProblem: true, text: Self.describe(error))
        }
    }

    // MARK: Helpers

    static func describe(_ error: Error) -> String {
        (error as? ServerCommandError)?.message ?? "It didn't work (\(type(of: error)))."
    }

    /// Run a command off the main thread: one can wait two minutes.
    private nonisolated static func background<T: Sendable>(
        _ work: @escaping @Sendable () -> T
    ) async -> T {
        await withCheckedContinuation { continuation in
            DispatchQueue.global().async { continuation.resume(returning: work()) }
        }
    }
}
