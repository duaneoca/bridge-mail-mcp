import Testing

@testable import BridgeMailCore

struct StrictJSONTests {
    private func parse(_ text: String) -> Result<JSONValue, JSONParseProblem> {
        StrictJSON.parse(text.unicodeScalars.map(\.value))
    }

    private func syntaxPosition(_ text: String) -> [Int]? {
        if case .failure(.syntax(let line, let column, _)) = parse(text) { return [line, column] }
        return nil
    }

    // Positions taken from Python 3.13's json.loads on the same text: [line, column].
    static let syntaxCases: [(String, [Int])] = [
        ("\"\\x\"", [1, 2]), ("\"\\u12\"", [1, 3]), ("\"\\u1234", [1, 3]), ("\"a\nb\"", [1, 3]),
        ("\"abc", [1, 1]), ("\"ab\\", [1, 1]), ("-", [1, 1]), ("01", [1, 2]), ("1.", [1, 2]),
        ("1e+", [1, 2]), (".5", [1, 1]), ("[1,]", [1, 3]), ("{\"a\":1,}", [1, 7]),
        ("{\"a\" 1}", [1, 6]), ("{,}", [1, 2]), ("{\"a\":}", [1, 6]), ("[1 2]", [1, 4]),
        (" ", [1, 2]), ("", [1, 1]), ("\u{FEFF}{}", [1, 1]), ("True", [1, 1]),
        ("\"\\ud800\\u12\"", [1, 9]), ("{\"a\":1} \n x", [2, 2]), ("{\"a\":1", [1, 7]),
        ("{", [1, 2]), ("{\"a\":1,", [1, 8]), ("[1,,2]", [1, 4]), ("\u{0C}{}", [1, 1]),
        ("{} \u{0B}", [1, 4]),
    ]

    @Test(arguments: syntaxCases)
    func syntaxErrorsMatchPython(text: String, position: [Int]) {
        #expect(syntaxPosition(text) == position, "\(text.debugDescription)")
    }

    @Test func constantsAreRefusedWhereTheParserMeetsThem() {
        #expect(parse("[-Infinityx]") == .failure(.constant("-Infinity")))
        #expect(parse("NaN") == .failure(.constant("NaN")))
    }

    @Test func longIntegersAreRefusedButLongFractionsAreNot() {
        #expect(parse(String(repeating: "1", count: 4301)) == .failure(.numberTooLong))
        #expect(throws: Never.self) { try parse("-" + String(repeating: "1", count: 4300)).get() }
        #expect(throws: Never.self) { try parse(String(repeating: "1", count: 4301) + ".0").get() }
    }

    @Test func deepNestingStopsWithoutOverflowingTheStack() {
        let text = String(repeating: "[", count: 100_000)
        #expect(parse(text) == .failure(.tooDeep))
    }

    @Test func surrogatePairEscapesJoinAndLoneHalvesSurvive() throws {
        guard case .string(let pair) = try parse("\"\\ud83d\\ude00\"").get() else {
            Issue.record("not a string")
            return
        }
        #expect(pair.codePoints == [0x1F600])
        guard case .string(let lone) = try parse("\"\\udc00\\ud800x\"").get() else {
            Issue.record("not a string")
            return
        }
        #expect(lone.codePoints == [0xDC00, 0xD800, 0x78])
        #expect(lone.hasLoneSurrogate)
    }

    @Test func duplicatesCompareCodePointsNotCanonicalEquivalence() {
        // Swift's String == treats these as equal; Python and the file don't.
        #expect(throws: Never.self) { try parse("{\"\u{E9}\":1,\"e\u{301}\":2}").get() }
        #expect(parse("{\"a\":1,\"\\u0061\":2}") == .failure(.duplicateKey(JSONText("a"))))
    }
}
