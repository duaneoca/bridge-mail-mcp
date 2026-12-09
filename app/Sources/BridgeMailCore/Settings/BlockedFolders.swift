import Foundation

/// Why a blocked folder wasn't added. Each message is in docs/troubleshooting.md.
public enum BlockedFolderError: Error, Equatable, Sendable {
    /// The name is empty or only spaces.
    case empty
    /// Over the settings file's limit of 512 characters.
    case tooLong
    /// The name has a control character, which no folder name can have.
    case controlCharacter
    /// The list already has 200 folders.
    case tooMany
    /// The same folder, as the server compares names, is already listed.
    case alreadyBlocked
    /// Trash and Spam are blocked whatever the settings say.
    case alwaysBlocked

    /// What to show the user.
    public var message: String {
        switch self {
        case .empty: return "Enter a folder name"
        case .tooLong: return "Folder names can be at most 512 characters"
        case .controlCharacter: return "Folder names can't contain control characters"
        case .tooMany: return "You can block at most 200 folders"
        case .alreadyBlocked: return "That folder is already blocked"
        case .alwaysBlocked: return "Trash and Spam are always blocked"
        }
    }
}

/// Folder names compared the way the server compares them (policy.py), so
/// the app agrees with the server about duplicates and about Trash and Spam.
/// `shared/folder-names.json` holds cases both sides are tested against.
public enum BlockedFolders {
    /// Names blocked whatever the settings say, after normalizing.
    static let alwaysBlockedNames: Set<String> = [
        "trash", "spam", "junk", "bin", "deleted", "deleted items", "deleted messages",
        "junk email", "junk e-mail",
    ]

    /// The most folders the settings file allows.
    public static let maxCount = 200
    /// The longest name the settings file allows, in code points.
    public static let maxLength = 512

    /// Python's `normalize_folder_name`: NFKC, full case folding, spaces
    /// trimmed, trailing `/` and `.` removed, spaces trimmed again.
    public static func normalize(_ name: String) -> String {
        let folded = casefold(name.precomposedStringWithCompatibilityMapping)
        let trimmed = strip(Array(folded.unicodeScalars))
        var end = trimmed.endIndex
        while end > trimmed.startIndex, trimmed[end - 1] == "/" || trimmed[end - 1] == "." {
            end -= 1
        }
        return string(strip(Array(trimmed[..<end])))
    }

    /// Whether any part of the folder's path is Trash, Spam, or another name
    /// the server always blocks.
    public static func isAlwaysBlocked(_ name: String) -> Bool {
        let normalized = normalize(name)
        if alwaysBlockedNames.contains(normalized) { return true }
        return segments(normalized).contains { alwaysBlockedNames.contains($0) }
    }

    /// The list with `name` added, trimmed of spaces at either end.
    public static func adding(_ name: String, to list: [String]) throws -> [String] {
        let trimmed = string(strip(Array(name.unicodeScalars)))
        if trimmed.isEmpty { throw BlockedFolderError.empty }
        if trimmed.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) {
            throw BlockedFolderError.controlCharacter
        }
        if trimmed.unicodeScalars.count > maxLength { throw BlockedFolderError.tooLong }
        if isAlwaysBlocked(trimmed) { throw BlockedFolderError.alwaysBlocked }
        let wanted = normalize(trimmed)
        if list.contains(where: { normalize($0) == wanted }) {
            throw BlockedFolderError.alreadyBlocked
        }
        if list.count >= maxCount { throw BlockedFolderError.tooMany }
        return list + [trimmed]
    }

    /// The list without `name`, compared exactly: the app removes the entry
    /// the user picked, as written in the file.
    public static func removing(_ name: String, from list: [String]) -> [String] {
        list.filter { !$0.unicodeScalars.elementsEqual(name.unicodeScalars) }
    }

    // MARK: Python's text rules

    /// Python's `str.casefold`, from the table made from Python's own (CaseFolding.swift).
    static func casefold(_ text: String) -> String {
        var out = String.UnicodeScalarView()
        for scalar in text.unicodeScalars {
            if let folded = caseFolding[scalar.value] {
                out.append(contentsOf: folded)
            } else {
                out.append(scalar)
            }
        }
        return String(out)
    }

    /// `caseFoldingTable`, parsed once.
    static let caseFolding: [UInt32: [Unicode.Scalar]] = {
        var table: [UInt32: [Unicode.Scalar]] = [:]
        for line in caseFoldingTable.split(separator: "\n") {
            let values = line.split(separator: " ").compactMap { UInt32($0, radix: 16) }
            guard let code = values.first else { continue }
            table[code] = values.dropFirst().compactMap(Unicode.Scalar.init)
        }
        return table
    }()

    /// Python's `str.isspace`: Unicode White_Space, plus the separators 0x1C to 0x1F.
    static func isSpace(_ scalar: Unicode.Scalar) -> Bool {
        scalar.properties.isWhitespace || (0x1C...0x1F).contains(scalar.value)
    }

    private static func strip(_ scalars: [Unicode.Scalar]) -> ArraySlice<Unicode.Scalar> {
        var slice = scalars[...]
        while let first = slice.first, isSpace(first) { slice = slice.dropFirst() }
        while let last = slice.last, isSpace(last) { slice = slice.dropLast() }
        return slice
    }

    private static func string<S: Sequence<Unicode.Scalar>>(_ scalars: S) -> String {
        var view = String.UnicodeScalarView()
        view.append(contentsOf: scalars)
        return String(view)
    }

    private static func segments(_ normalized: String) -> [String] {
        normalized.unicodeScalars.split(
            omittingEmptySubsequences: false, whereSeparator: { $0 == "/" || $0 == "." }
        ).map { string(strip(Array($0))) }
    }
}
