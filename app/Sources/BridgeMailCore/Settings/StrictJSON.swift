// A strict JSON parser for settings.json that reaches the same verdict as the
// server's Python parser (json.loads with duplicate keys and NaN refused), and
// reports a syntax error at the same line and column.
//
// It works on Unicode code points, as Python does, and keeps text as code
// points too, so a \u escape for half of a UTF-16 pair survives parsing and the
// settings rules can refuse it. It never recurses, so a deeply nested file
// can't overflow the stack. See shared/settings-vectors/README.md.

/// Text from a JSON document, as Unicode code points.
///
/// Unlike a Swift `String`, it can hold half of a UTF-16 pair written as a
/// `\u` escape, and two values are equal only when their code points are, as
/// in Python. (Swift's `==` on `String` treats `é` and `e` plus a combining
/// accent as equal; the server doesn't.)
struct JSONText: Hashable, Sendable, Comparable {
    var codePoints: [UInt32]

    init(codePoints: [UInt32]) {
        self.codePoints = codePoints
    }

    init(_ string: String) {
        codePoints = string.unicodeScalars.map(\.value)
    }

    /// Whether any code point is half of a UTF-16 pair.
    var hasLoneSurrogate: Bool {
        codePoints.contains { (0xD800...0xDFFF).contains($0) }
    }

    /// The text as a Swift string. Half of a pair, which a string can't hold,
    /// becomes U+FFFD; callers refuse such text before using it.
    var string: String {
        var scalars = String.UnicodeScalarView()
        for value in codePoints {
            scalars.append(Unicode.Scalar(value) ?? "\u{FFFD}")
        }
        return String(scalars)
    }

    /// Length in code points, as Python's `len` counts it.
    var count: Int { codePoints.count }

    static func < (lhs: JSONText, rhs: JSONText) -> Bool {
        lhs.codePoints.lexicographicallyPrecedes(rhs.codePoints)
    }
}

/// A whole number exactly as written, so numbers far beyond 64 bits are kept.
struct JSONInteger: Hashable, Sendable {
    /// Whether a minus sign was written. `-0` is still zero.
    var negative: Bool
    /// The digits, with no sign. JSON allows no leading zeros except `0` itself.
    var digits: String

    /// The value, when it fits in an `Int`.
    var intValue: Int? {
        guard let magnitude = Int(digits) else { return nil }
        return negative ? -magnitude : magnitude
    }

    /// The number as Python prints it: no sign on zero.
    var text: String {
        digits == "0" || !negative ? digits : "-" + digits
    }

    var isZero: Bool { digits == "0" }
}

/// One `"name": value` pair, in the order written.
struct JSONMember: Equatable, Sendable {
    var key: JSONText
    var value: JSONValue
}

/// A parsed JSON value. Objects keep their members in order.
indirect enum JSONValue: Equatable, Sendable {
    case object([JSONMember])
    case array([JSONValue])
    case string(JSONText)
    /// A number written without a decimal point or exponent.
    case integer(JSONInteger)
    /// A number written with a decimal point or exponent. `1e400` is infinity, as in Python.
    case real(Double)
    case bool(Bool)
    case null

    /// The value for `key`, if this is an object that has it.
    subscript(key: String) -> JSONValue? {
        guard case .object(let members) = self else { return nil }
        let wanted = JSONText(key)
        return members.first { $0.key == wanted }?.value
    }
}

/// Why the parser stopped, in the order the parser meets problems.
enum JSONParseProblem: Error, Equatable, Sendable {
    /// Not JSON. `line` and `column` count from 1; columns count code points.
    case syntax(line: Int, column: Int, reason: String)
    /// `NaN`, `Infinity`, or `-Infinity`.
    case constant(String)
    /// A whole number with more digits than Python will convert (4300).
    case numberTooLong
    /// A name written twice in one object, found when that object closes.
    case duplicateKey(JSONText)
    /// Nested past the parser's own limit.
    case tooDeep
}

/// The strict parser. Use `StrictJSON.parse(_:)`.
enum StrictJSON {
    /// Python refuses to convert integers with more digits than this.
    static let maxIntegerDigits = 4300
    /// Python's parser gives up somewhere near 10,000 levels. This one stops at
    /// 1,000. Any file nested past 8 levels is invalid either way; between the
    /// two limits only the kind of problem reported can differ.
    static let maxParseDepth = 1000

    /// Parse a whole document from its code points.
    static func parse(_ codePoints: [UInt32]) -> Result<JSONValue, JSONParseProblem> {
        var parser = Parser(text: codePoints)
        do {
            return .success(try parser.document())
        } catch let problem as JSONParseProblem {
            return .failure(problem)
        } catch {
            return .failure(
                .syntax(line: 1, column: 1, reason: "the file couldn't be read as JSON"))
        }
    }
}

private struct Parser {
    let text: [UInt32]
    var position = 0

    init(text: [UInt32]) {
        self.text = text
    }

    private enum Frame {
        case object(members: [JSONMember], key: JSONText)
        case array([JSONValue])
    }

    // MARK: Characters

    private static let quote: UInt32 = 0x22
    private static let backslash: UInt32 = 0x5C

    private func at(_ index: Int) -> UInt32? {
        index < text.count ? text[index] : nil
    }

    private static func isWhitespace(_ char: UInt32?) -> Bool {
        char == 0x20 || char == 0x09 || char == 0x0A || char == 0x0D
    }

    private func skipWhitespace(from index: Int) -> Int {
        var index = index
        while index < text.count && Self.isWhitespace(text[index]) {
            index += 1
        }
        return index
    }

    private func matches(_ word: String, at index: Int) -> Bool {
        let scalars = word.unicodeScalars.map(\.value)
        guard index + scalars.count <= text.count else { return false }
        return Array(text[index..<index + scalars.count]) == scalars
    }

    private func error(_ reason: String, at index: Int) -> JSONParseProblem {
        // Python: line = newlines before the position + 1; column = distance
        // from the last newline before it, or position + 1 if there is none.
        var line = 1
        var lastNewline = -1
        for offset in 0..<min(index, text.count) where text[offset] == 0x0A {
            line += 1
            lastNewline = offset
        }
        return .syntax(line: line, column: index - lastNewline, reason: reason)
    }

    // MARK: Document

    mutating func document() throws -> JSONValue {
        if text.first == 0xFEFF {
            throw error("Unexpected UTF-8 BOM (decode using utf-8-sig)", at: 0)
        }
        position = skipWhitespace(from: 0)
        let value = try value()
        position = skipWhitespace(from: position)
        if position != text.count {
            throw error("Extra data", at: position)
        }
        return value
    }

    /// Parse one value starting at `position`, without recursion.
    private mutating func value() throws -> JSONValue {
        var stack: [Frame] = []
        while true {
            // Start a value at `position`.
            var finished: JSONValue
            switch at(position) {
            case 0x7B:  // {
                if stack.count + 1 > StrictJSON.maxParseDepth { throw JSONParseProblem.tooDeep }
                position = skipWhitespace(from: position + 1)
                if at(position) == 0x7D {  // }
                    position += 1
                    finished = .object([])
                } else if at(position) == Self.quote {
                    let key = try memberName(quoteAt: position)
                    stack.append(.object(members: [], key: key))
                    continue
                } else {
                    throw error("Expecting property name enclosed in double quotes", at: position)
                }
            case 0x5B:  // [
                if stack.count + 1 > StrictJSON.maxParseDepth { throw JSONParseProblem.tooDeep }
                position = skipWhitespace(from: position + 1)
                if at(position) == 0x5D {  // ]
                    position += 1
                    finished = .array([])
                } else {
                    stack.append(.array([]))
                    continue
                }
            default:
                finished = try scalarValue()
            }

            // Hand the finished value to the containers holding it.
            while true {
                guard let frame = stack.popLast() else { return finished }
                switch frame {
                case .array(var values):
                    values.append(finished)
                    position = skipWhitespace(from: position)
                    let next = at(position)
                    position += 1
                    if next == 0x5D {  // ]
                        finished = .array(values)
                        continue
                    }
                    if next != 0x2C {  // ,
                        throw error("Expecting ',' delimiter", at: position - 1)
                    }
                    let comma = position - 1
                    position = skipWhitespace(from: position)
                    if at(position) == 0x5D {
                        throw error("Illegal trailing comma before end of array", at: comma)
                    }
                    stack.append(.array(values))
                case .object(var members, let key):
                    members.append(JSONMember(key: key, value: finished))
                    position = skipWhitespace(from: position)
                    let next = at(position)
                    position += 1
                    if next == 0x7D {  // }
                        try rejectDuplicates(members)
                        finished = .object(members)
                        continue
                    }
                    if next != 0x2C {
                        throw error("Expecting ',' delimiter", at: position - 1)
                    }
                    let comma = position - 1
                    position = skipWhitespace(from: position)
                    let start = at(position)
                    position += 1
                    if start != Self.quote {
                        if start == 0x7D {
                            throw error("Illegal trailing comma before end of object", at: comma)
                        }
                        throw error(
                            "Expecting property name enclosed in double quotes", at: position - 1)
                    }
                    let nextKey = try memberName(quoteAt: position - 1)
                    stack.append(.object(members: members, key: nextKey))
                }
                break
            }
        }
    }

    /// Read `"name":` and the whitespace after it, leaving `position` at the value.
    private mutating func memberName(quoteAt quote: Int) throws -> JSONText {
        let key = try string(openingQuoteAt: quote)
        position = skipWhitespace(from: position)
        if at(position) != 0x3A {  // :
            throw error("Expecting ':' delimiter", at: position)
        }
        position = skipWhitespace(from: position + 1)
        return key
    }

    private func rejectDuplicates(_ members: [JSONMember]) throws {
        var seen = Set<JSONText>()
        for member in members where !seen.insert(member.key).inserted {
            throw JSONParseProblem.duplicateKey(member.key)
        }
    }

    // MARK: Strings, numbers, and words

    private mutating func scalarValue() throws -> JSONValue {
        let start = position
        switch at(start) {
        case Self.quote:
            return .string(try string(openingQuoteAt: start))
        case 0x6E where matches("null", at: start):
            position += 4
            return .null
        case 0x74 where matches("true", at: start):
            position += 4
            return .bool(true)
        case 0x66 where matches("false", at: start):
            position += 5
            return .bool(false)
        case 0x4E where matches("NaN", at: start):
            throw JSONParseProblem.constant("NaN")
        case 0x49 where matches("Infinity", at: start):
            throw JSONParseProblem.constant("Infinity")
        case 0x2D where matches("-Infinity", at: start):
            throw JSONParseProblem.constant("-Infinity")
        default:
            return try number()
        }
    }

    private static func isDigit(_ char: UInt32?) -> Bool {
        guard let char else { return false }
        return (0x30...0x39).contains(char)
    }

    private mutating func number() throws -> JSONValue {
        let start = position
        var index = start
        let negative = at(index) == 0x2D
        if negative { index += 1 }
        let digitsStart = index
        if let first = at(index), (0x31...0x39).contains(first) {
            while Self.isDigit(at(index)) { index += 1 }
        } else if at(index) == 0x30 {
            index += 1
        } else {
            throw error("Expecting value", at: start)
        }
        let digitsEnd = index
        var isReal = false
        if at(index) == 0x2E && Self.isDigit(at(index + 1)) {  // .
            index += 2
            while Self.isDigit(at(index)) { index += 1 }
            isReal = true
        }
        if at(index) == 0x65 || at(index) == 0x45 {  // e or E
            var exponent = index + 1
            if at(exponent) == 0x2B || at(exponent) == 0x2D { exponent += 1 }
            if Self.isDigit(at(exponent)) {
                while Self.isDigit(at(exponent)) { exponent += 1 }
                index = exponent
                isReal = true
            }
        }
        position = index
        if isReal {
            let literal = String(decoding: text[start..<index].map { UInt8($0) }, as: UTF8.self)
            // Python's float() turns overflow into infinity and underflow into zero.
            return .real(Double(literal) ?? (negative ? -.infinity : .infinity))
        }
        if digitsEnd - digitsStart > StrictJSON.maxIntegerDigits {
            throw JSONParseProblem.numberTooLong
        }
        let digits = String(
            decoding: text[digitsStart..<digitsEnd].map { UInt8($0) }, as: UTF8.self)
        return .integer(JSONInteger(negative: negative, digits: digits))
    }

    private static let simpleEscapes: [UInt32: UInt32] = [
        0x22: 0x22, 0x5C: 0x5C, 0x2F: 0x2F,  // " \ /
        0x62: 0x08, 0x66: 0x0C, 0x6E: 0x0A, 0x72: 0x0D, 0x74: 0x09,  // b f n r t
    ]

    /// Four hex digits starting at `index`, or nil.
    private func hex4(at index: Int) -> UInt32? {
        guard index + 4 <= text.count else { return nil }
        var value: UInt32 = 0
        for char in text[index..<index + 4] {
            let digit: UInt32
            switch char {
            case 0x30...0x39: digit = char - 0x30
            case 0x41...0x46: digit = char - 0x41 + 10
            case 0x61...0x66: digit = char - 0x61 + 10
            default: return nil
            }
            value = value << 4 | digit
        }
        return value
    }

    /// Read a string, following CPython's scanner for where each error is reported.
    private mutating func string(openingQuoteAt begin: Int) throws -> JSONText {
        var result: [UInt32] = []
        var index = begin + 1
        while true {
            guard let char = at(index) else {
                throw error("Unterminated string starting at", at: begin)
            }
            if char == Self.quote {
                position = index + 1
                return JSONText(codePoints: result)
            }
            if char <= 0x1F {
                throw error("Invalid control character at", at: index)
            }
            if char != Self.backslash {
                result.append(char)
                index += 1
                continue
            }
            guard let escape = at(index + 1) else {
                throw error("Unterminated string starting at", at: begin)
            }
            if escape != 0x75 {  // not u
                guard let replacement = Self.simpleEscapes[escape] else {
                    throw error("Invalid \\escape", at: index)
                }
                result.append(replacement)
                index += 2
                continue
            }
            // \uXXXX. CPython also needs a character after the four digits.
            let letterU = index + 1
            var end = letterU + 5
            guard end < text.count, var value = hex4(at: letterU + 1) else {
                throw error("Invalid \\uXXXX escape", at: letterU)
            }
            if (0xD800...0xDBFF).contains(value) && end + 6 < text.count
                && text[end] == Self.backslash && text[end + 1] == 0x75
            {
                guard let low = hex4(at: end + 2) else {
                    throw error("Invalid \\uXXXX escape", at: end + 1)
                }
                if (0xDC00...0xDFFF).contains(low) {
                    value = 0x10000 + ((value - 0xD800) << 10 | (low - 0xDC00))
                    end += 6
                }
            }
            result.append(value)
            index = end
        }
    }
}
