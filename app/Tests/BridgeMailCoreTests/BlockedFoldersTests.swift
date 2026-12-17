import Foundation
import Testing

@testable import BridgeMailCore

@Suite struct BlockedFoldersTests {
    struct Vector: Decodable {
        let name: String
        let normalized: String
        let always_blocked: Bool
    }

    static func vectors() throws -> [Vector] {
        struct File: Decodable { let names: [Vector] }
        let url = Vectors.repoRoot.appendingPathComponent("shared/folder-names.json")
        return try JSONDecoder().decode(File.self, from: Data(contentsOf: url)).names
    }

    @Test func theCaseFoldingTableIsWhole() {
        #expect(BlockedFolders.caseFolding.count > 1400)
        #expect(BlockedFolders.casefold("\u{1E9E}\u{FB03}\u{1F0}") == "ssffij\u{30C}")
    }

    @Test func everySharedVectorMatchesTheServer() throws {
        let vectors = try Self.vectors()
        #expect(vectors.count >= 40)
        for vector in vectors {
            let normalized = BlockedFolders.normalize(vector.name)
            #expect(
                normalized.unicodeScalars.elementsEqual(vector.normalized.unicodeScalars),
                "\(vector.name.unicodeScalars.map { String($0.value, radix: 16) })")
            #expect(BlockedFolders.isAlwaysBlocked(vector.name) == vector.always_blocked)
        }
    }

    @Test func addingChecksEachRule() throws {
        #expect(try BlockedFolders.adding("  Folders/Receipts ", to: []) == ["Folders/Receipts"])
        let errors: [(String, [String], BlockedFolderError)] = [
            ("   ", [], .empty),
            (String(repeating: "x", count: 513), [], .tooLong),
            ("a\u{7}b", [], .controlCharacter),
            ("Folders/Trash", [], .alwaysBlocked),
            ("FOLDERS/RECEIPTS/", ["Folders/Receipts"], .alreadyBlocked),
            ("new", (0..<200).map { "f\($0)" }, .tooMany),
        ]
        for (name, list, error) in errors {
            #expect(throws: error) { try BlockedFolders.adding(name, to: list) }
        }
        #expect(try BlockedFolders.adding(String(repeating: "x", count: 512), to: []).count == 1)
    }

    @Test func namesTheServerCouldNeverMatchAreRefused() throws {
        for name in ["/", ".", "/Folders/Receipts", "Folders//Receipts", "a/./b"] {
            #expect(throws: BlockedFolderError.emptyPart) {
                try BlockedFolders.adding(name, to: [])
            }
        }
        // Outlined letters that newer Unicode folds to plain ones, and the server's doesn't.
        if BlockedFolders.pythonUnicodeVersion < "16" {
            #expect(throws: BlockedFolderError.unknownCharacter) {
                try BlockedFolders.adding("\u{1CCD6}\u{1CCD7}", to: [])
            }
        }
        #expect(BlockedFolders.isUnassigned(Unicode.Scalar(0x0378)!) == true)
        #expect(BlockedFolders.isUnassigned("a") == false)
    }

    @Test func theListShowsInvisibleCharacters() {
        #expect(BlockedFolders.display("Receipts\u{FE0F}") == "Receipts\\ufe0f")
        #expect(BlockedFolders.display("Folders/Receipts") == "Folders/Receipts")
    }

    @Test func removingMatchesTheEntryExactly() {
        let list = ["caf\u{e9}", "cafe\u{301}", "Other"]
        #expect(BlockedFolders.removing("cafe\u{301}", from: list) == ["caf\u{e9}", "Other"])
    }

    /// These are troubleshooting headings, so a change needs the docs changed too.
    @Test func messagesNameTheList() {
        #expect(BlockedFolderError.alreadyBlocked.message == "That folder is already on the list")
        #expect(BlockedFolderError.tooMany.message == "The list can have at most 200 folders")
        #expect(
            BlockedFolderError.alwaysBlocked.message == "Trash and Spam are always on this list")
    }
}
