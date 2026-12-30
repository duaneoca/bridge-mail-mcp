// Turning settings.json bytes into settings, and settings into bytes, with the
// server's rules and in the server's order: too large, not UTF-8, the
// parser's first problem, too deep, half of a UTF-16 pair, then the schema.
// Fail closed: anything that isn't exactly valid is a problem.

/// Why a settings file can't be used. Every tool refuses while it stands.
public struct SettingsProblem: Error, Equatable, Sendable {
    /// What is wrong, in the same words the server uses.
    public let message: String
    let kind: Kind

    enum Kind: Equatable, Sendable {
        case tooLarge
        case notUTF8
        case syntax(line: Int, column: Int)
        case constant
        case numberTooLong
        case duplicateKey(key: JSONText, lines: [Int])
        case tooDeep
        case loneSurrogate
        case schema([SchemaProblem])
        case unreadable
    }

    init(_ kind: Kind, _ message: String) {
        self.kind = kind
        self.message = PythonText.safeMessage(message)
    }
}

/// What reading settings.json found.
public enum LoadedSettings: Equatable, Sendable {
    /// The file is valid.
    case valid(Settings)
    /// There is no settings file: setup hasn't run.
    case missing
    /// The file exists but can't be used, so every tool refuses.
    case invalid(SettingsProblem)

    /// The settings, when the file is valid.
    public var validSettings: Settings? {
        if case .valid(let settings) = self { return settings }
        return nil
    }

    /// Whether the file is valid with the kill switch on.
    public var isPaused: Bool {
        if case .valid(let settings) = self { return settings.killSwitch }
        return false
    }

    /// The text the server gives for a missing file.
    public static let missingMessage =
        "the settings file doesn't exist yet. "
        + "Use the Setup tab in the bridge-mail-mcp app, or run: bridge-mail-mcp setup"
}

enum SettingsFile {
    static let maxBytes = 64 * 1024

    static let loneSurrogateMessage =
        "the settings file has a \\u escape for half of a character pair "
        + "(\\ud800 to \\udfff on its own), which isn't text"

    /// Read settings from the file's bytes. Pass up to `maxBytes + 1` bytes.
    static func decode(_ bytes: [UInt8]) -> LoadedSettings {
        func invalid(_ kind: SettingsProblem.Kind, _ message: String) -> LoadedSettings {
            .invalid(SettingsProblem(kind, message))
        }
        if bytes.count > maxBytes {
            return invalid(.tooLarge, "the settings file is larger than \(maxBytes) bytes")
        }
        guard let codePoints = strictUTF8(bytes) else {
            return invalid(.notUTF8, "the settings file isn't UTF-8 text")
        }
        let document: JSONValue
        switch StrictJSON.parse(codePoints) {
        case .success(let value):
            document = value
        case .failure(let problem):
            let notJSON = "the settings file isn't valid JSON: "
            switch problem {
            case .syntax(let line, let column, let reason):
                return invalid(
                    .syntax(line: line, column: column),
                    notJSON + "line \(line), column \(column): \(reason)")
            case .constant(let name):
                return invalid(.constant, notJSON + "\(name) is not allowed")
            case .numberTooLong:
                return invalid(.numberTooLong, notJSON + "a number in the file is far too long")
            case .duplicateKey(let key):
                let all = lines(of: key, in: codePoints)
                return invalid(
                    .duplicateKey(key: key, lines: duplicateLines(all)),
                    notJSON + "the setting \(PythonText.repr(PythonText.shorten(key))) "
                        + "appears more than once\(duplicateLocation(all))")
            case .tooDeep:
                return invalid(.tooDeep, "the settings file is nested too deeply")
            }
        }
        if SettingsRules.nestingDepth(document) > SettingsRules.maxNesting {
            return invalid(.tooDeep, "the settings file is nested too deeply")
        }
        if SettingsRules.hasLoneSurrogate(document) {
            return invalid(.loneSurrogate, loneSurrogateMessage)
        }
        let problems = SettingsRules.problems(document)
        if problems.isEmpty {
            return .valid(Settings(validDocument: document))
        }
        return invalid(.schema(problems), combined(problems.map(\.line)))
    }

    /// Every problem as one message, as the server's `validation_problem` writes it.
    static func combined(_ problems: [String]) -> String {
        if problems.count == 1 { return problems[0] }
        var lines = ["\(problems.count) problems:"] + problems.prefix(5).map { "- \($0)" }
        if problems.count > 5 { lines.append("- and \(problems.count - 5) more") }
        return lines.joined(separator: "\n")
    }

    /// The bytes as code points, or nil unless they are well-formed UTF-8:
    /// no overlong forms, no encoded surrogates, nothing cut off.
    static func strictUTF8(_ bytes: [UInt8]) -> [UInt32]? {
        var codePoints: [UInt32] = []
        codePoints.reserveCapacity(bytes.count)
        var iterator = bytes.makeIterator()
        var decoder = UTF8()
        while true {
            switch decoder.decode(&iterator) {
            case .scalarValue(let scalar): codePoints.append(scalar.value)
            case .emptyInput: return codePoints
            case .error: return nil
            }
        }
    }

    // MARK: Where a duplicate is

    /// Python's `\s` for text: every code point `str.isspace` accepts.
    private static func isSpace(_ value: UInt32) -> Bool {
        switch value {
        case 0x09...0x0D, 0x1C...0x20, 0x85, 0xA0, 0x1680, 0x2000...0x200A, 0x2028, 0x2029,
            0x202F, 0x205F, 0x3000:
            return true
        default:
            return false
        }
    }

    /// Every line where the name is written as `json.dumps(name)` followed by a
    /// colon. Like the server, it finds only names written without escapes.
    static func lines(of key: JSONText, in text: [UInt32]) -> [Int] {
        let needle = PythonText.jsonString(key).unicodeScalars.map(\.value)
        var lines: [Int] = []
        var line = 1
        var counted = 0  // text before this index is counted into `line`
        var index = 0
        while index + needle.count <= text.count {
            guard text[index..<index + needle.count].elementsEqual(needle) else {
                index += 1
                continue
            }
            var after = index + needle.count
            while after < text.count && isSpace(text[after]) { after += 1 }
            guard after < text.count && text[after] == 0x3A else {
                index += 1
                continue
            }
            line += text[counted..<index].filter { $0 == 0x0A }.count
            counted = index
            lines.append(line)
            index = after + 1
        }
        return lines
    }

    /// The lines the server names for a duplicate: the second copy when there
    /// are exactly two, otherwise up to five, and none when it can't tell.
    static func duplicateLines(_ all: [Int]) -> [Int] {
        if all.count < 2 { return [] }
        if all.count == 2 { return [all[1]] }
        return Array(all.prefix(5))
    }

    private static func duplicateLocation(_ all: [Int]) -> String {
        if all.count < 2 { return "" }
        if all.count == 2 { return " (again on line \(all[1]))" }
        let shown = all.prefix(5).map(String.init).joined(separator: ", ")
        let more = all.count > 5 ? ", and more" : ""
        return " (it's written on lines \(shown)\(more))"
    }

    // MARK: Writing

    /// The file's bytes, exactly as the server's `json.dumps(document, indent=2)` plus a newline.
    static func encode(_ settings: Settings) -> [UInt8] {
        Array((indented(settings.document, level: 0) + "\n").utf8)
    }

    private static func indented(_ value: JSONValue, level: Int) -> String {
        let inner = "\n" + String(repeating: " ", count: 2 * (level + 1))
        let outer = "\n" + String(repeating: " ", count: 2 * level)
        switch value {
        case .object(let members):
            if members.isEmpty { return "{}" }
            let parts = members.map {
                PythonText.jsonString($0.key) + ": " + indented($0.value, level: level + 1)
            }
            return "{" + inner + parts.joined(separator: "," + inner) + outer + "}"
        case .array(let items):
            if items.isEmpty { return "[]" }
            let parts = items.map { indented($0, level: level + 1) }
            return "[" + inner + parts.joined(separator: "," + inner) + outer + "]"
        default:
            return PythonText.json(value)
        }
    }
}
