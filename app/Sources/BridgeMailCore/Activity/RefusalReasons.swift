/// Plain words for the refusal codes the server stores in `calls.reason`.
///
/// The server's test `test_refusal_codes_in_app.py` checks that every code it
/// can write is listed here.
public enum RefusalReasons {
    static let texts: [String: String] = [
        "app_not_running": "The bridge-mail-mcp app wasn't open",
        "bad_argument": "The tool was given an argument it can't use",
        "bad_folder": "Folder names can't contain control characters",
        "calls_too_fast": "The remote caller made too many calls in a short time",
        "flag_not_allowed": "Only Seen and Flagged can be changed",
        "folder_blocked": "Moving to this folder is blocked by your settings",
        "mark_as_read_not_allowed": "Marking as read isn't allowed by the current profile",
        "no_caller": "The call came without its caller (a bug in bridge-mail-mcp)",
        "no_flags": "No flags were given to add or remove",
        "no_read_scope": "The remote caller's token doesn't grant mail:read",
        "not_allowed": "This tool isn't allowed by the current profile",
        "not_set_up": "bridge-mail-mcp isn't set up yet",
        "paused": "bridge-mail-mcp is paused",
        "remote_not_allowed": "Not allowed for remote callers",
        "remote_off": "Remote access is turned off",
        "settings_invalid": "The settings file has a problem",
        "subject_not_allowed": "The remote caller isn't on the allowed list",
        "too_many_calls": "Too many calls from this caller were waiting",
        "trash_or_spam": "Moving to Trash or Spam is disabled",
        "unknown_tool": "There is no tool by that name",
    ]

    /// The words for `code`, or a general sentence for a code this app doesn't know.
    public static func text(for code: String?) -> String {
        guard let code else { return "Refused" }
        return texts[code] ?? "Refused (\(code))"
    }

    /// Whether `code` has the shape the server writes: a lowercase letter, then
    /// lowercase letters and underscores, at most 40 characters.
    static func isCode(_ code: String) -> Bool {
        let bytes = Array(code.utf8)
        guard (1...40).contains(bytes.count), (0x61...0x7A).contains(bytes[0]) else { return false }
        return bytes.allSatisfy { (0x61...0x7A).contains($0) || $0 == 0x5F }
    }
}
