import AppKit
import BridgeMailCore
import SwiftUI
import UniformTypeIdentifiers

/// The Setup tab: connect to Proton Mail Bridge, confirm its certificate,
/// and check every part. The app saves the account itself; everything that
/// needs Bridge or the Keychain runs as a server command (decisions/0024).
struct SetupView: View {
    let model: AppModel
    @Bindable var setup: SetupModel
    @State private var confirmingTrust = false

    var body: some View {
        Form {
            if !setup.canRunCommands {
                Section {
                    Text(
                        "This copy of the app has no server to run, so it can save the account "
                            + "but can't store the password, check the certificate, or test the "
                            + "connection. Use a release build, or run setup in Terminal:")
                    CommandText(command: Links.setupCommand)
                }
            }
            if case .invalid = model.settings {
                Section {
                    Text(
                        "The settings file has a problem, so the account can't be saved. "
                            + "See the Permissions tab.")
                }
            }
            accountSection
            certificateSection
            checkSection
            clientSection
        }
        .formStyle(.grouped)
        .disabled(setup.running != nil)
        .onAppear { setup.fill() }
        // The typed password isn't kept around once the window is closed.
        .onDisappear { setup.forgetPassword() }
        .onChange(of: model.settings) { setup.fill() }
        .confirmationDialog(
            trustQuestion, isPresented: $confirmingTrust, titleVisibility: .visible
        ) {
            Button(
                setup.trustReplacesPin ? "Replace" : "Trust Without Comparing", role: .destructive
            ) {
                Task { await setup.trust() }
            }
        } message: {
            Text(trustWarning)
        }
    }

    private var trustQuestion: String {
        setup.trustReplacesPin
            ? "Replace the certificate you trusted before?" : "Trust without comparing?"
    }

    private var trustWarning: String {
        var parts: [String] = []
        if setup.trustReplacesPin {
            parts.append(
                "Bridge presents a different certificate from the one you trusted. Bridge "
                    + "makes a new one only rarely, for example after a reinstall. Another "
                    + "program answering on Bridge's port would look the same.")
        }
        if setup.trustSkipsComparison {
            parts.append(
                "Without the file Bridge exports, nothing shows that this certificate is "
                    + "Bridge's. Compare the exported certificate instead if you can.")
        }
        return parts.joined(separator: " ")
    }

    // MARK: Account

    private var accountSection: some View {
        Section {
            Text(
                "Bridge has its own password for mail apps. It isn't your Proton password. "
                    + "In Bridge, select your account and open its mailbox details, then copy "
                    + "the IMAP username and password here."
            )
            .font(.callout)
            Button("Open Bridge") { BridgeApp.open() }
            TextField("Username", text: $setup.user)
                .textContentType(.username)
            SecureField(
                "Password", text: $setup.password,
                prompt: Text(
                    setup.savedAccount == nil ? "From Bridge" : "Leave empty to keep the stored one"
                ))
            LabeledContent("Host") { Text(verbatim: setup.host) }
            TextField("Port", text: $setup.port)
            Picker("Security", selection: $setup.security) {
                Text("STARTTLS").tag(ImapSecurity.starttls)
                Text("SSL").tag(ImapSecurity.ssl)
            }
            Text(
                "Compare the port and security with the ones Bridge shows. The password is stored in your Mac's Keychain, never in a file."
            )
            .font(.caption).foregroundStyle(.secondary)
            HStack {
                Button("Save") { Task { await setup.saveAccount() } }
                    .keyboardShortcut(.defaultAction)
                if setup.running == .account { ProgressView().controlSize(.small) }
            }
            MessageText(message: setup.accountMessage)
        } header: {
            Text("Proton Mail Bridge")
        }
    }

    // MARK: Certificate

    private var certificateSection: some View {
        Section {
            Text(
                "This confirms the program on Bridge's port is Bridge. In Bridge, open Settings, "
                    + "then Advanced settings, and choose Export TLS certificates. Then choose "
                    + "the exported cert.pem here."
            )
            .font(.callout)
            HStack {
                Button("Choose Exported Certificate\u{2026}") { chooseCertificate() }
                Button("Check Without the File") { Task { await setup.readCertificate() } }
                if setup.running == .certificate { ProgressView().controlSize(.small) }
            }
            .disabled(setup.savedAccount == nil)
            if let certificate = setup.certificate {
                LabeledContent("Bridge's certificate") {
                    Text(verbatim: certificate.fingerprint)
                        .font(.system(.caption, design: .monospaced))
                        .textSelection(.enabled)
                        .multilineTextAlignment(.trailing)
                }
            }
            MessageText(message: setup.certificateMessage)
            if setup.canTrust {
                Button("Trust") {
                    if setup.trustSkipsComparison || setup.trustReplacesPin {
                        confirmingTrust = true
                    } else {
                        Task { await setup.trust() }
                    }
                }
            }
            Text(
                "Afterwards, delete the exported files. One of them, key.pem, is private to Bridge."
            )
            .font(.caption).foregroundStyle(.secondary)
        } header: {
            Text("Certificate")
        }
    }

    private func chooseCertificate() {
        let panel = NSOpenPanel()
        panel.message = "Choose the cert.pem file that Bridge exported."
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        panel.directoryURL =
            FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)
            .first
        guard panel.runModal() == .OK, let url = panel.url else { return }
        Task { await setup.compare(exportedFile: url) }
    }

    // MARK: Check

    private var checkSection: some View {
        Section {
            if let report = setup.report {
                ForEach(report.items) { item in
                    HStack(alignment: .firstTextBaseline) {
                        Image(systemName: item.ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                            .foregroundStyle(item.ok ? .green : .red)
                            .accessibilityLabel(item.ok ? "OK" : "Needs fixing")
                        VStack(alignment: .leading, spacing: 2) {
                            Text(verbatim: DisplayText.clean(item.name, limit: 100))
                            if let note = item.note {
                                Text(verbatim: DisplayText.clean(note, limit: 600))
                                    .font(.caption).foregroundStyle(.secondary)
                                    .textSelection(.enabled)
                            }
                        }
                    }
                }
            } else {
                Text("Checks each part, including one login to Bridge.")
                    .font(.callout)
            }
            MessageText(message: setup.checkMessage)
            HStack {
                Button(setup.report == nil ? "Check" : "Check Again") {
                    Task { await setup.check() }
                }
                if setup.running == .check { ProgressView().controlSize(.small) }
            }
        } header: {
            Text("Check")
        }
    }
}

extension SetupView {
    // MARK: AI app

    fileprivate var clientSection: some View {
        Section {
            Text(
                "Add bridge-mail-mcp to the AI app you use. It points the app at the server "
                    + "this app keeps up to date, so you only do this once.")
            if ClaudeDesktop.location != nil {
                HStack {
                    Button("Add to Claude Desktop") {
                        Task {
                            if let path = await setup.makeExtension(version: AppVersion.current),
                                !(await ClaudeDesktop.open(extensionAt: path))
                            {
                                setup.extensionDidNotOpen()
                            }
                        }
                    }
                    .disabled(!setup.canRunCommands)
                    if setup.running == .client { ProgressView().controlSize(.small) }
                }
            } else {
                Text("Claude Desktop isn't installed on this Mac.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            MessageText(message: setup.clientMessage)
            Text(
                "For another AI app, copy these settings and paste them where it lists its "
                    + "MCP servers. They hold no password."
            )
            .font(.callout)
            Button("Copy Settings") {
                guard let text = setup.clientConfig(version: AppVersion.current)?.settingsText
                else { return }
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(text, forType: .string)
            }
            .disabled(!setup.canRunCommands)
        } header: {
            Text("AI app")
        }
    }
}

/// The app's own version, for the extension it makes.
enum AppVersion {
    static var current: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.0.0"
    }
}

/// Claude Desktop, found by its identifier. It opens the extension and asks
/// the user to confirm; the app never edits its config file (decisions/0030).
enum ClaudeDesktop {
    @MainActor static var location: URL? {
        NSWorkspace.shared.urlForApplication(withBundleIdentifier: ClientConfig.claudeDesktop)
    }

    /// Whether Claude Desktop is open.
    @MainActor static var isRunning: Bool {
        !NSRunningApplication.runningApplications(withBundleIdentifier: ClientConfig.claudeDesktop)
            .isEmpty
    }

    /// Quit Claude Desktop the usual way and open it again. Returns what to
    /// tell the user if it didn't work, or nil. Never forces it to quit.
    @MainActor static func restart() async -> String? {
        let running = NSRunningApplication.runningApplications(
            withBundleIdentifier: ClientConfig.claudeDesktop)
        // Reopen the copy that was running, not whichever one macOS finds.
        let runningCopy = running.lazy.compactMap(\.bundleURL).first
        for app in running { app.terminate() }
        for _ in 0..<60 where !running.allSatisfy(\.isTerminated) {
            try? await Task.sleep(for: .milliseconds(500))
        }
        guard running.allSatisfy(\.isTerminated) else {
            return "Claude Desktop didn't quit\n"
                + "It may be asking you something. Answer it or quit Claude Desktop yourself, then open it again."
        }
        guard let app = runningCopy ?? location else {
            return "Claude Desktop quit, but couldn't be opened again\nOpen it from Applications."
        }
        do {
            _ = try await NSWorkspace.shared.openApplication(
                at: app, configuration: NSWorkspace.OpenConfiguration())
            return nil
        } catch {
            return "Claude Desktop quit, but couldn't be opened again\nOpen it from Applications."
        }
    }

    /// Open the extension with Claude Desktop; false if it couldn't.
    @MainActor static func open(extensionAt path: String) async -> Bool {
        guard let app = location else { return false }
        do {
            _ = try await NSWorkspace.shared.open(
                [URL(fileURLWithPath: path)], withApplicationAt: app,
                configuration: NSWorkspace.OpenConfiguration())
            return true
        } catch {
            return false
        }
    }
}

/// A step's message, red for a problem. Server messages are escaped like
/// any text from outside the app.
private struct MessageText: View {
    let message: SetupModel.Message?

    var body: some View {
        if let message {
            Label {
                Text(verbatim: DisplayText.clean(message.text, limit: 1_000))
                    .textSelection(.enabled)
            } icon: {
                Image(
                    systemName: message.isProblem
                        ? "exclamationmark.triangle.fill" : "checkmark.circle.fill"
                )
                .foregroundStyle(message.isProblem ? .red : .green)
            }
        }
    }
}

/// Proton Mail Bridge, opened by its identifier, or its download page.
enum BridgeApp {
    static let identifier = "com.protonmail.bridge"
    static let downloadPage = URL(string: "https://proton.me/mail/bridge")

    @MainActor static func open() {
        if let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: identifier) {
            NSWorkspace.shared.openApplication(at: app, configuration: .init())
        } else if let page = downloadPage {
            NSWorkspace.shared.open(page)
        }
    }
}
