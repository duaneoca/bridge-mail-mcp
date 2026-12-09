import Foundation

/// Text from activity.db, made safe to show.
///
/// The server already escapes what it stores, but any process running as the
/// user can write the file, so the app does it again: anything that isn't
/// printable (controls, bidi and other format characters, separators) becomes
/// a visible escape such as `\u202e`, and the length is capped with "...".
/// After two combining marks on one character, further marks are escaped
/// too, so stacked marks can't draw over the rows around them.
/// Backslashes are left alone, so the server's own escapes read as written.
public enum DisplayText {
    /// `text` made safe to show, at most `limit` characters.
    public static func clean(_ text: String, limit: Int) -> String {
        var out = ""
        var length = 0
        var fitsWithMarker = out.endIndex
        var marks = 0
        for scalar in text.unicodeScalars {
            switch scalar.properties.generalCategory {
            case .nonspacingMark, .spacingMark, .enclosingMark: marks += 1
            default: marks = 0
            }
            let piece =
                PythonText.isPrintable(scalar.value) && marks <= 2
                ? String(scalar) : escape(scalar.value)
            if length + piece.count > limit {
                return String(out[..<fitsWithMarker]) + "..."
            }
            out += piece
            length += piece.count
            if length <= limit - 3 { fitsWithMarker = out.endIndex }
        }
        return out
    }

    private static func escape(_ value: UInt32) -> String {
        switch value {
        case 0x09: return "\\t"
        case 0x0A: return "\\n"
        case 0x0D: return "\\r"
        default:
            let digits = String(value, radix: 16)
            let width = value < 0x100 ? 2 : value < 0x10000 ? 4 : 8
            let prefix = value < 0x100 ? "\\x" : value < 0x10000 ? "\\u" : "\\U"
            return prefix + String(repeating: "0", count: width - digits.count) + digits
        }
    }

    /// Activity log times: `2026-12-07T14:03:22.125Z`, exactly. Anything else is nil.
    static func date(_ text: String) -> Date? {
        let bytes = Array(text.utf8)
        guard bytes.count == 24, bytes[4] == 0x2D, bytes[7] == 0x2D, bytes[10] == 0x54,
            bytes[13] == 0x3A, bytes[16] == 0x3A, bytes[19] == 0x2E, bytes[23] == 0x5A
        else { return nil }
        func number(_ range: Range<Int>) -> Int? {
            var value = 0
            for byte in bytes[range] {
                guard (0x30...0x39).contains(byte) else { return nil }
                value = value * 10 + Int(byte - 0x30)
            }
            return value
        }
        guard let year = number(0..<4), let month = number(5..<7), let day = number(8..<10),
            let hour = number(11..<13), let minute = number(14..<16),
            let second = number(17..<19), let millis = number(20..<23),
            (1...12).contains(month), (1...31).contains(day), hour < 24, minute < 60, second < 60
        else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = .gmt
        let parts = DateComponents(
            year: year, month: month, day: day, hour: hour, minute: minute, second: second)
        guard let whole = calendar.date(from: parts),
            calendar.component(.day, from: whole) == day
        else { return nil }
        return whole.addingTimeInterval(Double(millis) / 1000)
    }
}
