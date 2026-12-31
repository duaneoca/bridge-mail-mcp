# Settings test vectors

These files are the contract between the two programs that read `settings.json`: the Python server and the Swift menu bar app. Each one is a complete settings file. The Python and Swift test suites both load every file and must reach the verdict recorded in `expected.json`. See `docs/internal/decisions/0012-swift-settings-writer.md`.

- `valid/`: files the server accepts. `expected.json` gives the settings each one means: profile, kill switch, tools switched on (reserved tools such as `download_attachment` are ignored), blocked folders, subjects, whether an account is set up, the `remote` section, and the `read` section (which folders the assistant can read).
- `invalid/`: files that lock the server, so every tool refuses. `expected.json` gives the kind of problem and where it is.

The files are exact bytes, including CRLF line endings, byte order marks, and invalid UTF-8. `.gitattributes` stops git from converting them. Edit them with a script or a hex editor, not a text editor that might fix them.

All data is synthetic. Never add a real address or anything from a real mailbox.

## Kinds of problem

| Kind | Meaning | Location in `expected.json` |
|---|---|---|
| `too_large` | Over 65536 bytes | None |
| `not_utf8` | Not valid UTF-8, including overlong forms, encoded surrogates, and cut-off sequences | None |
| `syntax` | Not JSON | `line` and `column` where Python's parser stopped, both from 1. Columns count Unicode code points, not bytes. A byte order mark is a syntax error at line 1, column 1 |
| `constant` | `NaN`, `Infinity`, or `-Infinity` | None |
| `number_too_long` | A number with more than 4300 digits | None |
| `too_deep` | Objects and arrays nested more than 8 levels, counting the outermost braces as 1 | None |
| `lone_surrogate` | A `\u` escape for half of a UTF-16 pair (`\ud800` to `\udfff`) that isn't part of a correct high-then-low pair, in a value or a setting name. It isn't text, so it's treated like bytes that aren't UTF-8 | None |
| `duplicate_key` | A setting name written twice in one section | `key`, and `lines`: the line of the second copy when the name appears exactly twice in the file, and otherwise one entry per copy (up to five), so a line with two copies is listed twice. None when the name was written with an escape |
| `schema` | Valid JSON that breaks a rule in `shared/settings.schema.json` or SPEC section 3 | `problems`: every problem as a `path` and `rule` |

When a file has problems of several kinds, the first in this order wins: `too_large`, `not_utf8`, then the first problem the parser meets reading from the start, then `too_deep`, then `lone_surrogate`, then `schema`. The parser meets a `syntax`, `constant`, or `number_too_long` problem where it is written, but a `duplicate_key` only when the section holding it closes. So a duplicate in the top-level section loses to any later syntax error, while a duplicate in an inner section wins over problems after that section's closing brace. The `order-` vectors pin this. A file nested very deeply is `too_deep` wherever the parser stops.

### Schema paths and rules

A `path` names the setting with dots, as the server's messages do: `account.imap_port`, or `move.blocked_folders.1` for the second blocked folder (list positions count from 0). The empty path means the top of the file.

| Rule | Meaning |
|---|---|
| `type` | Wrong kind of value. Whole numbers must be written without a decimal point or exponent, so `1143.0`, `1e3`, and `1e400` are the wrong type; `true` is not a number and `1` is not a boolean |
| `missing` | A required setting is missing. One problem per section, however many are missing |
| `unknown_key` | A setting that doesn't exist. One problem per section, however many there are |
| `enum` | Not one of the allowed values. Case matters. For `schema_version`, not `1`, `2`, or `3` |
| `range` | A number outside its range, including whole numbers far beyond 64 bits. The range is checked for any number, so `70000.5` breaks both `type` and `range`, and `1e400`, which reads as infinity, does too |
| `length` | Text too short or too long. Lengths count Unicode code points |
| `max_items` | Too many list entries |
| `unique` | The same list entry twice |
| `pattern` | `keychain_service` isn't 1 to 64 of `A-Z a-z 0-9 . _ -`. A trailing line break counts as a bad character |
| `control_character` | `bridge_user` or an entry in `remote.allowed_subjects` has a character from U+0000 to U+001F or U+007F. Other invisible characters, such as bidi controls, are allowed and must be escaped wherever they're shown |

| `url` | `remote.public_url` or `remote.issuer` isn't, exactly: `https://`; a host of two or more labels split by `.`, each 1 to 63 of `a-z 0-9 -` (lower case only), none starting or ending with `-`, the last starting with a letter (so no IP address, no `localhost`, no trailing dot); then optionally `:` and a port of 1 to 5 digits with no leading zero, from 1 to 65535, but not `443`; then optionally a path starting with `/` made only of ASCII letters, digits, and ``._~!$&'()*+,;=:@%/-``, with no `//`, no segment that is `.` or `..`, and every `%` followed by two hex digits other than `2e` or `2E`. Nothing may follow: no `?`, no `#`, no line break. Each address has one spelling, because the server compares it exactly as text |
| `incomplete` | `remote.enabled` is `true` but `public_url` or `issuer` is missing, or `allowed_subjects` is missing or empty |
| `version` | The file has a `read` section but `schema_version` isn't `3`, or a `remote` section and no `read` section but `schema_version` isn't `2` (including when `schema_version` is missing). A version `3` file without a `read` section is valid |

`account` text rules (`pattern` on `keychain_service`, `control_character` on `bridge_user`) are checked only when the rest of `account` has no problems, so a broken `account` section reports its other problems first. `remote` text rules (`url`, then `control_character` on each subject, then `incomplete`) work the same way for the `remote` section. The `version` rule is checked only when `schema_version` has no problem of its own. These problems come after the schema's, in this order: `account`, then `remote`, then `version`.
