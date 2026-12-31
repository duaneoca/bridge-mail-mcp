// The rules in shared/settings.schema.json, checked by hand, with the same
// problems and wording as the server's validation_problems in settings.py.
// The server uses a JSON Schema library; this follows that library's results
// for this one schema: which keywords apply to which kinds of value, how
// values compare, and the order problems come in.

/// One step in the path to a setting: a name, or a position in a list from 0.
enum SettingsPathPart: Hashable, Sendable, Comparable {
    case key(String)
    case index(Int)

    // The server sorts names before positions, names by code point, positions as numbers.
    static func < (lhs: SettingsPathPart, rhs: SettingsPathPart) -> Bool {
        switch (lhs, rhs) {
        case (.key(let left), .key(let right)):
            return JSONText(left) < JSONText(right)
        case (.index(let left), .index(let right)):
            return left < right
        case (.key, .index):
            return true
        case (.index, .key):
            return false
        }
    }
}

/// Which rule a schema problem breaks. Raw values are the names in the vectors' README.
enum SettingsRule: String, Sendable {
    case type
    case missing
    case unknownKey = "unknown_key"
    case enumeration = "enum"
    case range
    case length
    case maxItems = "max_items"
    case unique
    case pattern
    case controlCharacter = "control_character"
    case url
    case version
    case incomplete
}

/// A valid JSON document that breaks a settings rule.
struct SchemaProblem: Equatable, Sendable {
    var path: [SettingsPathPart]
    var rule: SettingsRule
    /// The plain-language reason, without the path.
    var text: String

    /// The path with dots, as the server writes it: `move.blocked_folders.1`.
    var dottedPath: String {
        path.map { part in
            switch part {
            case .key(let name): return name
            case .index(let index): return String(index)
            }
        }.joined(separator: ".")
    }

    /// The problem as the server writes it: `path: reason`, or the reason alone at the top.
    var line: String {
        path.isEmpty ? text : "\(dottedPath): \(text)"
    }
}

enum SettingsRules {
    static let maxNesting = 8
    static let toolNames = ["create_draft", "move_message", "set_flags", "download_attachment"]
    static let profiles = ["read_only", "organize", "custom"]
    static let hosts = ["127.0.0.1", "::1"]
    static let securities = ["starttls", "ssl"]
    static let remoteProfiles = ["read_only", "organize"]
    /// The schema version of a file with a remote section.
    static let remoteSchemaVersion = 2
    /// The schema version of a file with a read section.
    static let readSchemaVersion = 3
    static let readModes = ["all", "all_except", "only"]

    /// How deeply objects and arrays nest, counting the outermost as 1.
    static func nestingDepth(_ document: JSONValue) -> Int {
        var deepest = 0
        var pending: [(JSONValue, Int)] = [(document, 0)]
        while let (value, depth) = pending.popLast() {
            switch value {
            case .object(let members):
                deepest = max(deepest, depth + 1)
                pending.append(contentsOf: members.map { ($0.value, depth + 1) })
            case .array(let items):
                deepest = max(deepest, depth + 1)
                pending.append(contentsOf: items.map { ($0, depth + 1) })
            default:
                continue
            }
        }
        return deepest
    }

    /// Whether any name or text holds half of a UTF-16 pair.
    static func hasLoneSurrogate(_ document: JSONValue) -> Bool {
        var pending = [document]
        while let value = pending.popLast() {
            switch value {
            case .string(let text):
                if text.hasLoneSurrogate { return true }
            case .object(let members):
                for member in members {
                    if member.key.hasLoneSurrogate { return true }
                    pending.append(member.value)
                }
            case .array(let items):
                pending.append(contentsOf: items)
            default:
                continue
            }
        }
        return false
    }

    /// Every schema problem in the document, in the server's order. Empty if it is valid.
    ///
    /// Call only after checking nesting and lone surrogates, as the server does.
    static func problems(_ document: JSONValue) -> [SchemaProblem] {
        var checker = Checker()
        checker.root(document)
        // A stable sort by path, then drop repeats, as the server does.
        let sorted = checker.found.enumerated().sorted { left, right in
            if left.element.path != right.element.path {
                return left.element.path.lexicographicallyPrecedes(right.element.path)
            }
            return left.offset < right.offset
        }.map(\.element)
        var seen = Set<String>()
        var result = sorted.filter { seen.insert($0.line).inserted }
        guard case .object = document else { return result }
        func hasProblems(_ section: String) -> Bool {
            checker.found.contains { $0.path.first == .key(section) }
        }
        if !hasProblems("account"), let account = document["account"],
            let problem = accountTextProblem(account)
        {
            result.append(problem)
        }
        if let remote = document["remote"], !hasProblems("remote") {
            result += remoteTextProblems(remote)
        }
        // A read section needs version 3; a remote section without one needs 2.
        let needed: (version: Int, section: String)?
        if document["read"] != nil {
            needed = (readSchemaVersion, "read")
        } else if document["remote"] != nil {
            needed = (remoteSchemaVersion, "remote")
        } else {
            needed = nil
        }
        if let needed, !hasProblems("schema_version") {
            let matches = SettingsRules.equal(
                document["schema_version"] ?? .null,
                .integer(JSONInteger(negative: false, digits: String(needed.version))))
            if !matches {
                result.append(
                    SchemaProblem(
                        path: [.key("schema_version")], rule: .version,
                        text: "should be \(needed.version), because the file has a "
                            + "\(needed.section) section"))
            }
        }
        return result
    }

    static let urlProblem =
        "should be an https:// address with a lower-case host name, no user name, ? or #, "
        + "and only letters, digits, and URL punctuation. See docs/configuration.md"

    /// The checks the schema can't express for `remote`, in the server's order:
    /// both addresses, then each subject with a control character.
    private static func remoteTextProblems(_ remote: JSONValue) -> [SchemaProblem] {
        var problems: [SchemaProblem] = []
        for name in ["public_url", "issuer"] {
            if case .string(let text) = remote[name], !isHTTPSURL(text.codePoints) {
                problems.append(
                    SchemaProblem(
                        path: [.key("remote"), .key(name)], rule: .url, text: urlProblem))
            }
        }
        if case .array(let subjects) = remote["allowed_subjects"] {
            for (index, subject) in subjects.enumerated() {
                if case .string(let text) = subject,
                    text.codePoints.contains(where: { $0 <= 0x1F || $0 == 0x7F })
                {
                    problems.append(
                        SchemaProblem(
                            path: [.key("remote"), .key("allowed_subjects"), .index(index)],
                            rule: .controlCharacter,
                            text: "contains a control character or line break"))
                }
            }
        }
        let enabled = remote["enabled"].map { SettingsRules.equal($0, .bool(true)) } ?? false
        var hasSubjects = false
        if case .array(let subjects) = remote["allowed_subjects"] {
            hasSubjects = !subjects.isEmpty
        }
        if enabled, remote["public_url"] == nil || remote["issuer"] == nil || !hasSubjects {
            problems.append(
                SchemaProblem(
                    path: [.key("remote"), .key("enabled")], rule: .incomplete,
                    text:
                        "can't be true until remote.public_url, remote.issuer, "
                        + "and remote.allowed_subjects are set"))
        }
        return problems
    }

    /// The rule for `remote.public_url` and `remote.issuer`, the same as the
    /// server's `is_https_url`: `https://`, a lower-case host name (two or more
    /// labels of 1 to 63 of `a-z 0-9 -`, none starting or ending with `-`, the
    /// last starting with a letter, so never an IP address), an optional port
    /// from 1 to 65535 with no leading zero and never 443, and an optional path
    /// starting with `/` of URL path characters, with no `//`, no `.` or `..`
    /// segment, and every `%` followed by two hex digits other than `2e`.
    static func isHTTPSURL(_ codePoints: [UInt32]) -> Bool {
        let scheme = Array("https://".unicodeScalars.map(\.value))
        guard codePoints.starts(with: scheme) else { return false }
        let rest = Array(codePoints.dropFirst(scheme.count))
        let slash: UInt32 = 0x2F
        let authorityEnd = rest.firstIndex(of: slash) ?? rest.endIndex
        let authority = Array(rest[..<authorityEnd])
        let path = Array(rest[authorityEnd...])
        let colon: UInt32 = 0x3A
        let hostEnd = authority.firstIndex(of: colon) ?? authority.endIndex
        guard isURLHost(Array(authority[..<hostEnd])) else { return false }
        if hostEnd < authority.endIndex,
            !isURLPort(Array(authority[authority.index(after: hostEnd)...]))
        {
            return false
        }
        return path.isEmpty || isURLPath(path)
    }

    private static func isLowerOrDigit(_ value: UInt32) -> Bool {
        (0x61...0x7A).contains(value) || (0x30...0x39).contains(value)
    }

    private static func isURLHost(_ host: [UInt32]) -> Bool {
        let labels = host.split(separator: 0x2E, omittingEmptySubsequences: false)
        guard labels.count >= 2 else { return false }
        for label in labels {
            guard (1...63).contains(label.count),
                label.allSatisfy({ isLowerOrDigit($0) || $0 == 0x2D }),
                label.first != 0x2D, label.last != 0x2D
            else { return false }
        }
        guard let first = labels.last?.first else { return false }
        return (0x61...0x7A).contains(first)
    }

    private static func isURLPort(_ port: [UInt32]) -> Bool {
        guard (1...5).contains(port.count), port.allSatisfy({ (0x30...0x39).contains($0) }),
            port.first != 0x30
        else { return false }
        let value = port.reduce(0) { $0 * 10 + Int($1 - 0x30) }
        return (1...65535).contains(value) && value != 443
    }

    private static func isURLPath(_ path: [UInt32]) -> Bool {
        let allowed = Set(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._~!$&'()*+,;=:@%/-"
                .unicodeScalars.map(\.value))
        let hex = Set("0123456789abcdefABCDEF".unicodeScalars.map(\.value))
        guard path.allSatisfy({ allowed.contains($0) }) else { return false }
        for index in path.indices.dropLast() where path[index] == 0x2F && path[index + 1] == 0x2F {
            return false
        }
        for index in path.indices where path[index] == 0x25 {
            guard index + 2 < path.count, hex.contains(path[index + 1]),
                hex.contains(path[index + 2])
            else { return false }
            let escaped = [path[index + 1] | 0x20, path[index + 2] | 0x20]
            if escaped == [0x32, 0x65] { return false }  // %2e, an escaped dot
        }
        let dot: [UInt32] = [0x2E]
        let dots: [UInt32] = [0x2E, 0x2E]
        return path.split(separator: 0x2F, omittingEmptySubsequences: false).allSatisfy {
            Array($0) != dot && Array($0) != dots
        }
    }

    /// Checks the schema can't express exactly: control characters in
    /// bridge_user, and a keychain_service with a trailing line break.
    private static func accountTextProblem(_ account: JSONValue) -> SchemaProblem? {
        if case .string(let user) = account["bridge_user"],
            user.codePoints.contains(where: { $0 <= 0x1F || $0 == 0x7F })
        {
            return SchemaProblem(
                path: [.key("account"), .key("bridge_user")], rule: .controlCharacter,
                text: "contains a control character or line break")
        }
        if case .string(let service) = account["keychain_service"],
            !isKeychainService(service.codePoints)
        {
            return SchemaProblem(
                path: [.key("account"), .key("keychain_service")], rule: .pattern,
                text: "use 1 to 64 letters, digits, dots, dashes, or underscores")
        }
        return nil
    }

    /// 1 to 64 of A-Z a-z 0-9 . _ - and nothing else.
    static func isKeychainService(_ codePoints: [UInt32]) -> Bool {
        (1...64).contains(codePoints.count)
            && codePoints.allSatisfy { value in
                switch value {
                case 0x41...0x5A, 0x61...0x7A, 0x30...0x39, 0x2E, 0x5F, 0x2D: return true
                default: return false
                }
            }
    }

    /// JSON Schema's equality: text by code point, numbers by value (so 1 equals
    /// 1.0), and `true` never equal to 1.
    static func equal(_ left: JSONValue, _ right: JSONValue) -> Bool {
        switch (left, right) {
        case (.string(let one), .string(let two)):
            return one == two
        case (.array(let one), .array(let two)):
            return one.count == two.count && zip(one, two).allSatisfy { equal($0, $1) }
        case (.object(let one), .object(let two)):
            guard one.count == two.count else { return false }
            return one.allSatisfy { member in
                two.first { $0.key == member.key }.map { equal(member.value, $0.value) } ?? false
            }
        case (.bool(let one), .bool(let two)):
            return one == two
        case (.null, .null):
            return true
        case (.integer(let one), .integer(let two)):
            return one.text == two.text
        case (.real(let one), .real(let two)):
            return one == two
        case (.integer(let whole), .real(let real)), (.real(let real), .integer(let whole)):
            // Settings never need to compare a whole number beyond 64 bits with
            // a fraction; such a pair counts as different.
            guard let value = whole.intValue, let exact = Int(exactly: real) else { return false }
            return value == exact
        default:
            return false
        }
    }
}

private struct Checker {
    var found: [SchemaProblem] = []

    private mutating func add(_ path: [SettingsPathPart], _ rule: SettingsRule, _ text: String) {
        found.append(SchemaProblem(path: path, rule: rule, text: text))
    }

    private static func shown(_ value: JSONValue) -> String {
        PythonText.shorten(PythonText.json(value))
    }

    // MARK: Keywords

    private static let plainTypes = [
        "boolean": "true or false, without quotes",
        "integer": "a whole number, without quotes or a decimal point",
        "string": "text in double quotes",
        "object": "a section in { }",
        "array": "a list in [ ]",
    ]

    private static func isType(_ value: JSONValue, _ type: String) -> Bool {
        switch (type, value) {
        case ("boolean", .bool), ("integer", .integer), ("string", .string),
            ("object", .object), ("array", .array):
            return true
        default:
            return false
        }
    }

    /// The `type` keyword. Returns whether the value has the type.
    private mutating func type(_ value: JSONValue, _ type: String, _ path: [SettingsPathPart])
        -> Bool
    {
        if Self.isType(value, type) { return true }
        add(path, .type, "should be \(Self.plainTypes[type] ?? type), but is \(Self.shown(value))")
        return false
    }

    private mutating func oneOf(_ value: JSONValue, _ choices: [String], _ path: [SettingsPathPart])
    {
        if choices.contains(where: { SettingsRules.equal(value, .string(JSONText($0))) }) { return }
        let listed = choices.map { PythonText.jsonString(JSONText($0)) }.joined(separator: ", ")
        add(path, .enumeration, "should be one of \(listed), but is \(Self.shown(value))")
    }

    /// `minimum` and `maximum`, which apply to any number, written with a decimal point or not.
    private mutating func range(
        _ value: JSONValue, _ low: Int, _ high: Int, _ path: [SettingsPathPart]
    ) {
        let inRange: Bool
        switch value {
        case .integer(let number):
            // Too long for an Int means far outside any settings range.
            inRange = number.intValue.map { (low...high).contains($0) } ?? false
        case .real(let number):
            inRange = number >= Double(low) && number <= Double(high)
        default:
            return
        }
        if !inRange {
            add(path, .range, "should be from \(low) to \(high), but is \(Self.shown(value))")
        }
    }

    /// `minLength` and `maxLength`, counted in code points. They apply only to text.
    private mutating func length(
        _ value: JSONValue, min: Int, max: Int, _ path: [SettingsPathPart]
    ) {
        guard case .string(let text) = value, text.count < min || text.count > max else { return }
        add(path, .length, "should be 1 to \(max) characters long")
    }

    /// `additionalProperties: false`, one problem naming every unknown setting.
    private mutating func unknown(
        _ members: [JSONMember], allowed: [String], _ path: [SettingsPathPart]
    ) {
        let known = Set(allowed.map(JSONText.init))
        let extras = members.map(\.key).filter { !known.contains($0) }.sorted()
        guard !extras.isEmpty else { return }
        var names = extras.prefix(5).map { PythonText.repr(PythonText.shorten($0)) }
            .joined(separator: ", ")
        if extras.count > 5 { names += ", and \(extras.count - 5) more" }
        let noun = extras.count == 1 ? "setting" : "settings"
        add(
            path, .unknownKey,
            "unknown \(noun) \(names). Check the spelling against docs/configuration.md")
    }

    /// `required`, one problem naming every missing setting.
    private mutating func required(
        _ members: [JSONMember], _ names: [String], _ path: [SettingsPathPart]
    ) {
        let present = Set(members.map(\.key))
        let missing = names.filter { !present.contains(JSONText($0)) }
        guard !missing.isEmpty else { return }
        let noun = missing.count == 1 ? "setting" : "settings"
        let listed = missing.map { PythonText.repr(JSONText($0)) }.joined(separator: ", ")
        add(path, .missing, "missing the required \(noun) \(listed)")
    }

    // MARK: The schema

    private static let topLevel = [
        "_about", "schema_version", "kill_switch", "profile", "tools", "account", "move",
        "activity", "remote", "read", "attachments",
    ]

    mutating func root(_ document: JSONValue) {
        guard type(document, "object", []), case .object(let members) = document else { return }
        unknown(members, allowed: Self.topLevel, [])
        required(members, ["schema_version", "kill_switch", "profile"], [])
        for name in Self.topLevel {
            guard let value = document[name] else { continue }
            let path: [SettingsPathPart] = [.key(name)]
            switch name {
            case "_about":
                if type(value, "string", path) { length(value, min: 0, max: 1000, path) }
            case "schema_version":
                _ = type(value, "integer", path)
                let versions = ["1", "2", "3"].map {
                    JSONValue.integer(JSONInteger(negative: false, digits: $0))
                }
                if !versions.contains(where: { SettingsRules.equal(value, $0) }) {
                    add(
                        path, .enumeration, "should be one of 1, 2, 3, but is \(Self.shown(value))")
                }
            case "kill_switch":
                _ = type(value, "boolean", path)
            case "profile":
                oneOf(value, SettingsRules.profiles, path)
            case "tools":
                tools(value, path)
            case "account":
                account(value, path)
            case "move":
                move(value, path)
            case "remote":
                remote(value, path)
            case "read":
                read(value, path)
            case "activity":
                section(value, path, ["include_subjects"]) { checker, value, path in
                    _ = checker.type(value, "boolean", path)
                }
            default:  // attachments
                section(value, path, ["download_dir"]) { checker, value, path in
                    if checker.type(value, "string", path) {
                        checker.length(value, min: 1, max: 1024, path)
                    }
                }
            }
        }
    }

    /// An object with only the named settings, each checked by `check`.
    private mutating func section(
        _ value: JSONValue, _ path: [SettingsPathPart], _ names: [String],
        check: (inout Checker, JSONValue, [SettingsPathPart]) -> Void
    ) {
        guard type(value, "object", path), case .object(let members) = value else { return }
        unknown(members, allowed: names, path)
        for name in names {
            if let child = value[name] { check(&self, child, path + [.key(name)]) }
        }
    }

    private mutating func tools(_ value: JSONValue, _ path: [SettingsPathPart]) {
        section(value, path, SettingsRules.toolNames) { checker, value, path in
            _ = checker.type(value, "boolean", path)
        }
    }

    private static let accountFields = [
        "bridge_user", "imap_host", "imap_port", "imap_security", "keychain_service",
    ]

    private mutating func account(_ value: JSONValue, _ path: [SettingsPathPart]) {
        guard type(value, "object", path), case .object(let members) = value else { return }
        unknown(members, allowed: Self.accountFields, path)
        required(members, Self.accountFields, path)
        for name in Self.accountFields {
            guard let field = value[name] else { continue }
            let fieldPath = path + [.key(name)]
            switch name {
            case "bridge_user":
                if type(field, "string", fieldPath) { length(field, min: 1, max: 320, fieldPath) }
            case "imap_host":
                oneOf(field, SettingsRules.hosts, fieldPath)
            case "imap_port":
                _ = type(field, "integer", fieldPath)
                range(field, 1, 65535, fieldPath)
            case "imap_security":
                oneOf(field, SettingsRules.securities, fieldPath)
            default:  // keychain_service
                if type(field, "string", fieldPath), case .string(let text) = field,
                    !Self.matchesKeychainPattern(text.codePoints)
                {
                    // The value isn't shown: someone who misreads this field
                    // might have pasted a password into it.
                    add(
                        fieldPath, .pattern,
                        "has characters that aren't allowed. Use letters, digits, dots, dashes, or underscores"
                    )
                }
            }
        }
    }

    /// The schema's pattern `^[A-Za-z0-9_.-]{1,64}$` as Python's `re.search`
    /// reads it: `$` also matches before one line break at the very end.
    private static func matchesKeychainPattern(_ codePoints: [UInt32]) -> Bool {
        if SettingsRules.isKeychainService(codePoints) { return true }
        return codePoints.last == 0x0A
            && SettingsRules.isKeychainService(Array(codePoints.dropLast()))
    }

    private mutating func move(_ value: JSONValue, _ path: [SettingsPathPart]) {
        section(value, path, ["blocked_folders"]) { checker, value, path in
            checker.folderList(value, path)
        }
    }

    /// `$defs/folder_list`: up to 200 different folder names of 1 to 512 characters.
    private mutating func folderList(_ value: JSONValue, _ path: [SettingsPathPart]) {
        guard type(value, "array", path), case .array(let items) = value else { return }
        if items.count > 200 { add(path, .maxItems, "has more than 200 entries") }
        if Self.hasRepeat(items) {
            add(path, .unique, "lists the same entry more than once")
        }
        for (index, item) in items.enumerated() {
            let itemPath = path + [.index(index)]
            if type(item, "string", itemPath) {
                length(item, min: 1, max: 512, itemPath)
            }
        }
    }

    private static let readFields = ["mode", "hidden_folders", "readable_folders"]

    private mutating func read(_ value: JSONValue, _ path: [SettingsPathPart]) {
        guard type(value, "object", path), case .object(let members) = value else { return }
        unknown(members, allowed: Self.readFields, path)
        required(members, ["mode"], path)
        for name in Self.readFields {
            guard let field = value[name] else { continue }
            let fieldPath = path + [.key(name)]
            if name == "mode" {
                oneOf(field, SettingsRules.readModes, fieldPath)
            } else {
                folderList(field, fieldPath)
            }
        }
    }

    private static let remoteFields = [
        "enabled", "public_url", "issuer", "allowed_subjects", "max_profile", "port",
    ]

    private mutating func remote(_ value: JSONValue, _ path: [SettingsPathPart]) {
        section(value, path, Self.remoteFields) { checker, value, path in
            switch path.last {
            case .key("enabled"):
                _ = checker.type(value, "boolean", path)
            case .key("public_url"), .key("issuer"):
                if checker.type(value, "string", path) {
                    checker.length(value, min: 1, max: 2048, path)
                }
            case .key("allowed_subjects"):
                guard checker.type(value, "array", path), case .array(let items) = value else {
                    return
                }
                if items.count > 20 { checker.add(path, .maxItems, "has more than 20 entries") }
                if Self.hasRepeat(items) {
                    checker.add(path, .unique, "lists the same entry more than once")
                }
                for (index, item) in items.enumerated() {
                    let itemPath = path + [.index(index)]
                    if checker.type(item, "string", itemPath) {
                        checker.length(item, min: 1, max: 255, itemPath)
                    }
                }
            case .key("max_profile"):
                checker.oneOf(value, SettingsRules.remoteProfiles, path)
            default:  // port
                _ = checker.type(value, "integer", path)
                checker.range(value, 1024, 65535, path)
            }
        }
    }

    /// Whether two items are equal by `SettingsRules.equal`, found by hashing a
    /// canonical form, so a long list costs no more than reading it.
    private static func hasRepeat(_ items: [JSONValue]) -> Bool {
        var seen = Set<String>()
        return items.contains { !seen.insert(canonical($0)).inserted }
    }

    /// Text that two values share exactly when `SettingsRules.equal` says they're equal.
    private static func canonical(_ value: JSONValue) -> String {
        switch value {
        case .null: return "null"
        case .bool(let flag): return flag ? "true" : "false"
        case .string(let text): return PythonText.jsonString(text)
        case .integer(let number):
            return number.intValue.map { "n\($0)" } ?? "i" + number.text
        case .real(let number):
            if let whole = Int(exactly: number) { return "n\(whole)" }
            return "r\(number.bitPattern)"
        case .array(let items):
            return "[" + items.map(canonical).joined(separator: ",") + "]"
        case .object(let members):
            let parts = members.sorted { $0.key < $1.key }.map {
                PythonText.jsonString($0.key) + ":" + canonical($0.value)
            }
            return "{" + parts.joined(separator: ",") + "}"
        }
    }
}
