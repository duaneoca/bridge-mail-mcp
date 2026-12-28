import Foundation

/// A release version such as `0.4.0`: three numbers, compared as numbers.
public struct ReleaseVersion: Sendable, Equatable, Comparable, CustomStringConvertible {
    /// The numbers, such as `[0, 4, 0]`.
    public let parts: [Int]

    /// The version `text` names, or nil if it isn't exactly three short
    /// numbers separated by dots, with an optional `v` in front.
    ///
    /// Anything else is refused, such as `0.4.0-beta`, `0.4`, or a number
    /// with a sign, so text from GitHub can't be shown or used as a version
    /// unless it is one.
    public init?(_ text: String) {
        var body = Substring(text)
        if body.first == "v" { body = body.dropFirst() }
        guard body.utf8.count <= 20 else { return nil }
        let pieces = body.split(separator: ".", omittingEmptySubsequences: false)
        guard pieces.count == 3 else { return nil }
        var parts: [Int] = []
        for piece in pieces {
            guard (1...6).contains(piece.utf8.count),
                piece.utf8.allSatisfy({ (UInt8(ascii: "0")...UInt8(ascii: "9")).contains($0) }),
                let number = Int(piece)
            else { return nil }
            parts.append(number)
        }
        self.parts = parts
    }

    /// The version as `0.4.0`, rebuilt from the numbers.
    public var description: String { parts.map(String.init).joined(separator: ".") }

    /// Earlier versions compare lower.
    public static func < (lhs: ReleaseVersion, rhs: ReleaseVersion) -> Bool {
        lhs.parts.lexicographicallyPrecedes(rhs.parts)
    }
}

/// Why a check for updates didn't give an answer.
public enum UpdateCheckError: Error, Sendable, Equatable {
    /// GitHub couldn't be reached, or answered with an error.
    case unreachable
    /// GitHub answered, but not with a release version the app understands.
    case unexpectedAnswer

    /// What to tell the user.
    public var message: String {
        switch self {
        case .unreachable:
            return "Couldn't check for updates\n"
                + "GitHub couldn't be reached. Check your internet connection and try again later."
        case .unexpectedAnswer:
            return "Couldn't check for updates\n"
                + "GitHub's answer didn't name a release version this app understands. "
                + "Try again later, or look at the releases page."
        }
    }
}

/// Asks GitHub for the latest release (decisions/0027-update-checks.md).
///
/// The request carries no account, address, or identifier. The answer is
/// untrusted: only its version is read, it is refused unless it is a plain
/// version, and the link to the download is built here, never taken from it.
public enum UpdateCheck {
    /// GitHub's answer for the latest release. Drafts and pre-releases are
    /// never "latest", so they are never offered.
    public static let latestURL = URL(
        string: "https://api.github.com/repos/duaneoca/bridge-mail-mcp/releases/latest")

    /// The most of GitHub's answer the app reads. A release's answer is a
    /// few kilobytes; a bigger one is refused.
    public static let maxBytes = 256 * 1024

    /// How long a check may take.
    public static let timeout: TimeInterval = 20

    /// The page for `version`, built from its numbers.
    public static func releasePage(_ version: ReleaseVersion) -> URL? {
        URL(string: "https://github.com/duaneoca/bridge-mail-mcp/releases/tag/v\(version)")
    }

    /// The version GitHub's answer names, or nil if it names none the app accepts.
    public static func version(fromAnswer data: Data) -> ReleaseVersion? {
        guard data.count <= maxBytes,
            let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            let tag = object["tag_name"] as? String
        else { return nil }
        // "latest" never returns these, but an answer saying so is still refused.
        if object["draft"] as? Bool == true || object["prerelease"] as? Bool == true {
            return nil
        }
        return ReleaseVersion(tag)
    }

    /// Fetch the latest release's version from GitHub.
    public static func fetchLatest() async throws -> ReleaseVersion {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieAcceptPolicy = .never
        configuration.httpShouldSetCookies = false
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.timeoutIntervalForRequest = timeout
        configuration.timeoutIntervalForResource = timeout
        configuration.httpAdditionalHeaders = ["Accept-Language": "en"]
        let session = URLSession(configuration: configuration)
        defer { session.finishTasksAndInvalidate() }

        guard let latestURL else { throw UpdateCheckError.unreachable }
        var request = URLRequest(url: latestURL)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        // GitHub refuses requests without one. It names the program only.
        request.setValue(AppInfo.displayName, forHTTPHeaderField: "User-Agent")
        // A fixed language, so the request doesn't carry the user's.
        request.setValue("en", forHTTPHeaderField: "Accept-Language")

        let bytes: URLSession.AsyncBytes
        let response: URLResponse
        do {
            (bytes, response) = try await session.bytes(for: request, delegate: NoRedirects())
        } catch {
            throw UpdateCheckError.unreachable
        }
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
            http.url?.host == latestURL.host
        else { throw UpdateCheckError.unreachable }
        var data = Data()
        do {
            for try await byte in bytes {
                data.append(byte)
                guard data.count <= maxBytes else { throw UpdateCheckError.unexpectedAnswer }
            }
        } catch let error as UpdateCheckError {
            throw error
        } catch {
            throw UpdateCheckError.unreachable
        }
        guard let version = version(fromAnswer: data) else {
            throw UpdateCheckError.unexpectedAnswer
        }
        return version
    }
}

/// Refuses every redirect, so the request goes nowhere but `latestURL`.
/// A redirect then ends the check as unreachable.
final class NoRedirects: NSObject, URLSessionTaskDelegate, Sendable {
    func urlSession(
        _ session: URLSession, task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest
    ) async -> URLRequest? {
        nil
    }
}

/// When the daily check is due, kept in the app's preferences.
public struct UpdateSchedule: Sendable {
    /// Preference keys.
    public enum Key {
        /// Whether the daily check is on. Missing means on.
        public static let enabled = "updateCheckEnabled"
        /// When the last check got an answer.
        public static let lastChecked = "updateLastChecked"
        /// When the last check started, whether or not it got an answer.
        public static let lastAttempt = "updateLastAttempt"
        /// The latest version GitHub named then.
        public static let latest = "updateLatestVersion"
    }

    /// How often the check runs.
    public static let interval: TimeInterval = 24 * 60 * 60

    /// How long after a check that got no answer the next one may run.
    public static let retryInterval: TimeInterval = 60 * 60

    /// Whether a daily check should run at `now`, after one at `lastChecked`.
    /// A time in the future, such as after the clock was set back, counts
    /// as due, so it can't stop the checks.
    /// A check that got no answer, at `lastAttempt`, is tried again only
    /// after `retryInterval`.
    public static func isDue(
        enabled: Bool, lastChecked: Date?, lastAttempt: Date? = nil, now: Date
    ) -> Bool {
        guard enabled else { return false }
        if let lastAttempt, lastAttempt <= now,
            now.timeIntervalSince(lastAttempt) < retryInterval
        {
            return false
        }
        guard let lastChecked, lastChecked <= now else { return true }
        return now.timeIntervalSince(lastChecked) >= interval
    }
}
