import Foundation

/// One folder Bridge lists, as `bridge-mail-mcp app folders` describes it.
/// The server decides what each mode does with it (policy.can_read), so the
/// app never has its own copy of that rule.
public struct ListedFolder: Sendable, Equatable {
    /// The name exactly as Bridge lists it.
    public let name: String
    /// Whether it holds mail. Folders that only hold other folders don't.
    public let selectable: Bool
    /// Readable in "all but" mode unless the user hides it. False for All
    /// Mail, Starred, and labels, which that mode always hides.
    public let inAllExcept: Bool
    /// Readable in "only" mode if the user chooses it. False for All Mail.
    public let inOnly: Bool

    /// A folder as the server describes it.
    public init(name: String, selectable: Bool, inAllExcept: Bool, inOnly: Bool) {
        self.name = name
        self.selectable = selectable
        self.inAllExcept = inAllExcept
        self.inOnly = inOnly
    }

    /// Whether the user can choose it in `mode`: hiding it in "all but"
    /// mode, or allowing it in "only" mode. Folders the mode always hides,
    /// and in "only" mode folders that hold no mail, can't be chosen.
    public func canChoose(in mode: ReadMode) -> Bool {
        switch mode {
        case .all: return false
        case .allExcept: return inAllExcept
        case .only: return inOnly && selectable
        }
    }

    /// Whether choosing it in "only" mode shows copies of mail from other
    /// folders: Starred and labels, which "all but" mode always hides.
    public var showsCopies: Bool { inOnly && !inAllExcept }
}

/// What `app folders` found.
public struct FolderListing: Sendable, Equatable {
    /// Every folder, in Bridge's order.
    public let folders: [ListedFolder]
    /// Whether Bridge had more folders than the server lists.
    public let more: Bool

    /// A listing as the server answers it.
    public init(folders: [ListedFolder], more: Bool) {
        self.folders = folders
        self.more = more
    }
}

/// The private folders rules the app needs, compared as the server compares
/// (decision 0029). Names are compared by Unicode scalars, as Python compares
/// text: Swift's `==` treats some differently written names as equal.
public enum PrivateFolders {
    /// Whether two names are the same text, as Python's `==` says.
    public static func same(_ one: String, _ other: String) -> Bool {
        one.unicodeScalars.elementsEqual(other.unicodeScalars)
    }

    /// INBOX in any ASCII case, as `policy.is_inbox` says.
    static func isInbox(_ name: String) -> Bool {
        name.unicodeScalars.allSatisfy(\.isASCII) && name.uppercased() == "INBOX"
    }

    /// The list `mode` keeps. "All folders" keeps none.
    public static func chosen(_ read: ReadSettings?, mode: ReadMode) -> [String] {
        switch mode {
        case .all: return []
        case .allExcept: return read?.hiddenFolders ?? []
        case .only: return read?.readableFolders ?? []
        }
    }

    /// Whether `name` is on `list` as `policy.can_read` matches it: "only"
    /// mode matches the exact name (INBOX in any ASCII case); "all but" mode
    /// matches by normalized path parts, so `folders/personal` written by
    /// hand still counts as Bridge's `Folders/Personal`.
    public static func contains(_ list: [String], _ name: String, mode: ReadMode) -> Bool {
        switch mode {
        case .all: return false
        case .only: return list.contains { same($0, name) || (isInbox($0) && isInbox(name)) }
        case .allExcept:
            let parts = Self.parts(name)
            return list.contains { entry in
                guard !same(entry, name) else { return true }
                guard let parts, let entryParts = Self.parts(entry) else { return false }
                return entryParts.count == parts.count && startsWith(parts, entryParts)
            }
        }
    }

    /// A name's normalized path parts, as `policy` splits them. Nil when it
    /// has a character the server's Unicode doesn't assign: macOS might
    /// normalize it differently, so such a name only matches exactly.
    static func parts(_ name: String) -> [String]? {
        if name.unicodeScalars.contains(where: BlockedFolders.isUnassigned) { return nil }
        return BlockedFolders.segments(BlockedFolders.normalize(name))
    }

    /// Whether `parts` begins with `prefix`, each part compared by scalars,
    /// as Python compares: NFKC and case folding don't always give NFC, so
    /// Swift's `==` could call two parts equal that the server doesn't.
    static func startsWith(_ parts: [String], _ prefix: [String]) -> Bool {
        prefix.count <= parts.count && zip(parts, prefix).allSatisfy { same($0, $1) }
    }

    /// The hidden folder that `name` is inside, so it is hidden too.
    /// Compared as `policy.can_read` compares, by normalized path parts.
    /// Nil if none. (Another spelling of `name` itself is `contains`.)
    public static func hiddenBy(_ name: String, hidden: [String]) -> String? {
        guard let parts = parts(name) else { return nil }
        return hidden.first { folder in
            guard let hiddenParts = Self.parts(folder) else { return false }
            return parts.count > hiddenParts.count && startsWith(parts, hiddenParts)
        }
    }

    /// Chosen names that match no folder Bridge lists, as `contains`
    /// matches, in the list's order. Only meaningful when the listing is
    /// complete.
    public static func missing(_ chosen: [String], listing: FolderListing, mode: ReadMode)
        -> [String]
    {
        chosen.filter { name in
            !listing.folders.contains { contains([name], $0.name, mode: mode) }
        }
    }

    /// The names a change from `old` to `new` would let the assistant read:
    /// folders no longer hidden in "all but" mode, folders newly allowed in
    /// "only" mode.
    public static func widened(from old: [String], to new: [String], mode: ReadMode) -> [String] {
        switch mode {
        case .all: return []
        case .allExcept: return old.filter { name in !new.contains { same($0, name) } }
        case .only: return new.filter { name in !old.contains { same($0, name) } }
        }
    }

    /// Whether switching modes can let the assistant read more. Leaving
    /// "all folders" never can; any other switch may, depending on the lists.
    public static func modeChangeWidens(from old: ReadMode, to new: ReadMode) -> Bool {
        old != .all && old != new
    }

    /// Change the list `mode` keeps: remove `removed` and add `added`,
    /// comparing exactly, to the settings as they are on disk. Only that
    /// list changes, so an edit made meanwhile elsewhere is kept.
    public static func apply(
        adding added: [String], removing removed: [String], mode: ReadMode,
        to settings: inout Settings
    ) {
        guard mode != .all else { return }
        var read = settings.read ?? ReadSettings(mode: .all)
        var list = chosen(read, mode: mode)
        list.removeAll { name in removed.contains { same($0, name) } }
        for name in added where !list.contains(where: { same($0, name) }) {
            list.append(name)
        }
        switch mode {
        case .all: break
        case .allExcept: read.hiddenFolders = list
        case .only: read.readableFolders = list
        }
        settings.read = read
    }

    /// Switch modes, keeping both lists. Choosing "all folders" with no read
    /// section changes nothing, so the file keeps its version.
    ///
    /// `expected` is the mode the user saw. If the file says another, the
    /// question asked was about the wrong change, so nothing is saved.
    public static func setMode(
        _ mode: ReadMode, from expected: ReadMode, in settings: inout Settings
    ) throws {
        guard (settings.read?.mode ?? .all) == expected else { throw ReadChangeError.changed }
        if settings.read == nil, mode == .all { return }
        var read = settings.read ?? ReadSettings(mode: mode)
        read.mode = mode
        settings.read = read
    }
}

/// Why a private folders change wasn't saved.
public enum ReadChangeError: Error, Equatable, Sendable {
    /// The settings changed since the user looked, so what they were asked no longer applies.
    case changed

    /// What to show the user.
    public var message: String {
        "Which folders the assistant can read changed meanwhile, so nothing was saved. "
            + "Look at the choice again."
    }
}
