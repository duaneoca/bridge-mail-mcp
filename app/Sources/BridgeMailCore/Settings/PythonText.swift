// Text formatting that matches the server's, so the app shows a settings
// problem in the same words as `bridge-mail-mcp settings show`. Each function
// names the Python it copies.

enum PythonText {
    /// Python's `str.isprintable` for one code point: false for controls,
    /// format characters, surrogates, private use, unassigned code points, and
    /// separators other than the plain space.
    ///
    /// Swift's Unicode tables can be newer than the server's Python. For a
    /// character assigned since, the app may show it where the server shows an
    /// escape. Only the wording can differ, never whether a file is valid.
    static func isPrintable(_ value: UInt32) -> Bool {
        if value == 0x20 { return true }
        guard let scalar = Unicode.Scalar(value) else { return false }
        switch scalar.properties.generalCategory {
        case .control, .format, .surrogate, .privateUse, .unassigned,
            .lineSeparator, .paragraphSeparator, .spaceSeparator:
            return false
        default:
            return true
        }
    }

    private static func hex(_ value: UInt32, width: Int) -> String {
        let digits = String(value, radix: 16)
        return String(repeating: "0", count: max(0, width - digits.count)) + digits
    }

    /// The `\x`, `\u`, or `\U` escape Python uses for a code point.
    private static func escape(_ value: UInt32) -> String {
        if value < 0x100 { return "\\x" + hex(value, width: 2) }
        if value < 0x10000 { return "\\u" + hex(value, width: 4) }
        return "\\U" + hex(value, width: 8)
    }

    private static func string(_ codePoints: [UInt32]) -> String {
        JSONText(codePoints: codePoints).string
    }

    /// `repr(text)` for a str.
    static func repr(_ text: JSONText) -> String {
        let singleQuote: UInt32 = 0x27
        let doubleQuote: UInt32 = 0x22
        let quote =
            text.codePoints.contains(singleQuote) && !text.codePoints.contains(doubleQuote)
            ? doubleQuote : singleQuote
        var out = String(Unicode.Scalar(UInt8(quote)))
        for value in text.codePoints {
            switch value {
            case quote, 0x5C: out += "\\" + string([value])
            case 0x09: out += "\\t"
            case 0x0A: out += "\\n"
            case 0x0D: out += "\\r"
            default: out += isPrintable(value) ? string([value]) : escape(value)
            }
        }
        return out + String(Unicode.Scalar(UInt8(quote)))
    }

    /// `_shorten`: at most 200 code points, then "...".
    static func shorten(_ text: String) -> String {
        let scalars = Array(text.unicodeScalars)
        if scalars.count <= 200 { return text }
        var view = String.UnicodeScalarView()
        view.append(contentsOf: scalars[..<200])
        return String(view) + "..."
    }

    /// `_shorten` for text that may hold half of a UTF-16 pair.
    static func shorten(_ text: JSONText) -> JSONText {
        if text.count <= 200 { return text }
        return JSONText(codePoints: Array(text.codePoints[..<200]) + [0x2E, 0x2E, 0x2E])
    }

    /// `safe_message`: escape every unprintable code point except line breaks,
    /// as the `unicode_escape` codec does, then cap at 1,500 code points.
    static func safeMessage(_ text: String) -> String {
        var out: [Unicode.Scalar] = []
        for scalar in text.unicodeScalars {
            let value = scalar.value
            if value == 0x0A || isPrintable(value) {
                out.append(scalar)
                continue
            }
            let escaped: String
            switch value {
            case 0x09: escaped = "\\t"
            case 0x0D: escaped = "\\r"
            default: escaped = escape(value)
            }
            out.append(contentsOf: escaped.unicodeScalars)
        }
        var view = String.UnicodeScalarView()
        if out.count > 1500 {
            view.append(contentsOf: out[..<1500])
            return String(view) + "..."
        }
        view.append(contentsOf: out)
        return String(view)
    }

    /// `json.dumps(text)`: quoted, with everything outside printable ASCII escaped.
    static func jsonString(_ text: JSONText) -> String {
        var out = "\""
        for value in text.codePoints {
            switch value {
            case 0x22: out += "\\\""
            case 0x5C: out += "\\\\"
            case 0x0A: out += "\\n"
            case 0x0D: out += "\\r"
            case 0x09: out += "\\t"
            case 0x08: out += "\\b"
            case 0x0C: out += "\\f"
            case 0x20...0x7E: out += string([value])
            case 0x10000...:
                let offset = value - 0x10000
                out += "\\u" + hex(0xD800 + (offset >> 10), width: 4)
                out += "\\u" + hex(0xDC00 + (offset & 0x3FF), width: 4)
            default: out += "\\u" + hex(value, width: 4)
            }
        }
        return out + "\""
    }

    /// `repr(float)`, which `json.dumps` uses, except that infinity is `Infinity`.
    static func float(_ value: Double) -> String {
        if value.isInfinite { return value < 0 ? "-Infinity" : "Infinity" }
        return "\(value)"
    }

    /// `json.dumps(value)` with its default separators.
    static func json(_ value: JSONValue) -> String {
        switch value {
        case .null: return "null"
        case .bool(let flag): return flag ? "true" : "false"
        case .integer(let number): return number.text
        case .real(let number): return float(number)
        case .string(let text): return jsonString(text)
        case .array(let items): return "[" + items.map(json).joined(separator: ", ") + "]"
        case .object(let members):
            let parts = members.map { jsonString($0.key) + ": " + json($0.value) }
            return "{" + parts.joined(separator: ", ") + "}"
        }
    }
}
