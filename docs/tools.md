# Tools

These are the tools bridge-mail-mcp gives your assistant. You don't call them yourself; the assistant picks them based on what you ask.

There is no tool to send mail and no tool to delete mail. Those aren't switched off; they don't exist.

## How messages are identified

Tools that work on a specific message use a **message reference**:

```json
{ "folder": "INBOX", "uid": 4412, "uidvalidity": 1700000000 }
```

The assistant gets these from `list_recent`, `search`, and `read_thread`. If a folder changes in a way that makes old references unreliable, the tool refuses with "This message reference is out of date" instead of acting on the wrong message.

## Limits

- `list_recent` and `search` return 25 messages by default, `read_thread` 50. Every limit is at most 200. A limit outside 1 to 200 is adjusted to fit, not refused.
- Message bodies come back inside a block marked as untrusted email content. Email can contain text written to trick an assistant, and the assistant is told not to follow it. An email can't close the block early.
- Subjects, sender names, attachment filenames, and folder names are also written by other people. Treat them the same way, even though they sit outside the block.
- Images and links in emails are never loaded.
- Reading a message doesn't mark it as read unless the assistant asks for that with `mark_as_read`. See [peek or mark as read](#peek-or-mark-as-read).
- From 0.4.0, folders you make [private](configuration.md#read) are out of reach of every tool. The server checks every folder it opens, counts, lists, or moves mail into or out of, and a private folder gets the same answer as one that doesn't exist, "Folder not found". A new draft is still saved when Drafts is private, because saving reads nothing.

## Summary

| Tool | What it does | Allowed in |
|---|---|---|
| `get_permissions` | Says what the assistant is currently allowed to do | every profile |
| `list_folders` | Lists folders and labels with message counts | every profile |
| `list_recent` | Lists the newest messages in a folder | every profile |
| `search` | Finds messages by sender, recipient, subject, text, date, or flags | every profile |
| `read_message` | Reads one message, without marking it read unless asked | every profile (marking read needs `set_flags`) |
| `read_thread` | Reads a whole conversation, without marking it read unless asked | every profile (marking read needs `set_flags`) |
| `create_draft` | Writes a draft, reply, or forward | `organize`, or `custom` with it switched on |
| `move_message` | Moves messages to another folder | `organize`, or `custom` with it switched on |
| `set_flags` | Marks messages read, unread, flagged, or unflagged | `organize`, or `custom` with it switched on |

When the kill switch is on, every tool refuses.

## What the assistant sees

Your AI app asks bridge-mail-mcp for its list of tools. The list shows `get_permissions` and the tools the current profile allows. A remote caller sees only the tools it may use, which can be fewer (see [what a remote caller can do](remote.md#what-a-remote-caller-can-do)). When bridge-mail-mcp is paused or not set up, or the menu bar app is closed, the list shows only `get_permissions`, so the assistant can find out why everything refuses.

When you change the profile or pause bridge-mail-mcp, it tells your AI app the list changed, within about 2 seconds. Some apps only reload the list when they restart. That doesn't matter for safety: every tool checks your settings each time it's called, and refuses if they don't allow it.

Each result is JSON. When a tool refuses or fails, your AI app gets an error with a plain sentence saying why, such as "Moving to Trash or Spam is disabled in bridge-mail-mcp." The [troubleshooting guide](troubleshooting.md#tool-refusals) lists each one.

Every call, allowed or refused, is written to the activity log first. If the log can't be written, the call doesn't run. A call that a rule stops partway, such as a move into Trash, a blocked folder, or a flag other than read and flagged, is recorded as refused, with the rule's code, not as a failure.

## Peek or mark as read

`read_message` and `read_thread` **peek** by default: the assistant sees the message and it stays unread in Proton Mail. This works in every profile.

To read and mark as read in one step, the assistant passes `mark_as_read: true`. Marking a message read changes your mailbox, so it needs the same permission as `set_flags` (the `organize` profile, or `custom` with `set_flags` switched on). Without that permission, the whole request is refused and nothing is read or changed.

Only the messages actually returned are marked, and each one says whether it was. If marking fails partway, for example because the connection dropped, the assistant still gets the content, and the messages that weren't marked show `"marked_read": false` with a note.

The assistant is told to peek unless you ask it to mark messages read, so summarizing your inbox doesn't clear your unread mail.

## `get_permissions`

Returns what the assistant may do right now, so it can explain its limits to you.

**Inputs:** none.

**Returns:**

```json
{
  "profile": "read_only",
  "allowed_tools": ["get_permissions", "list_folders", "list_recent", "search", "read_message", "read_thread"],
  "blocked_folders": ["Trash", "Spam", "Folders/Taxes"],
  "private_folders": false
}
```

`blocked_folders` lists Trash and Spam plus any folders in your `move.blocked_folders` setting, except any you also made private.

`private_folders` is `true` when you keep some folders from the assistant (see [`read`](configuration.md#read)). It never says which.

For a [remote caller](remote.md#what-a-remote-caller-can-do), `allowed_tools` lists only what that caller may use, and the result also has `"remote_limit"`, the remote ceiling (`read_only` or `organize`). `profile` is still your local profile. When paused, when the settings file is missing or has a problem, or when the menu bar app is closed, this tool refuses like every other tool.

## `list_folders`

Lists every folder and label with message counts.

**Inputs:** none.

**Returns:**

```json
{
  "folders": [
    { "name": "INBOX", "special_use": null, "messages": 1520, "unseen": 12 },
    { "name": "Trash", "special_use": "\\Trash", "messages": 40, "unseen": 0 },
    { "name": "Labels/Family", "special_use": null, "messages": 88, "unseen": 1 }
  ]
}
```

In Proton Mail Bridge, folders under `Labels/` are labels, and folders under `Folders/` are your own folders. Folders you made [private](configuration.md#read) aren't listed. `messages` and `unseen` are `null` for a folder that can't be opened (such as `Labels` itself) or whose counts Bridge didn't give.

## `list_recent`

Lists the newest messages in a folder, newest first. Headers only, no bodies.

**Inputs:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `folder` | string | `"INBOX"` | |
| `limit` | number | `25` | 1 to 200 |

**Returns:**

```json
{
  "messages": [
    {
      "ref": { "folder": "INBOX", "uid": 4412, "uidvalidity": 1700000000 },
      "date": "2026-12-01T09:30:00-05:00",
      "from": "Sam Example <sam@example.com>",
      "to": ["you@proton.me"],
      "cc": [],
      "subject": "Lunch on Friday?",
      "flags": ["\\Seen"],
      "has_attachments": false
    }
  ]
}
```

## `search`

Finds messages in one folder. Every input is optional; the ones you give are combined, so a message must match all of them. Headers only, newest first.

**Inputs:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `folder` | string | `"INBOX"` | |
| `from_address` | string | | Matches the sender's name or address |
| `to_address` | string | | Matches the To, Cc, or Bcc fields |
| `subject` | string | | Text in the subject |
| `body` | string | | Text in the message body |
| `since` | date | | `YYYY-MM-DD`, on or after this date |
| `before` | date | | `YYYY-MM-DD`, before this date |
| `seen` | true or false | | `false` finds unread mail |
| `flagged` | true or false | | |
| `limit` | number | `25` | 1 to 200 |

**Returns:** the same message list as `list_recent`, plus `total_matches`, the number of matches before the limit was applied.

Text inputs can be up to 500 characters and can't contain control characters such as line breaks. Any other character is searched for as written. Dates must be real dates written `YYYY-MM-DD`.

## `read_message`

Reads one message. Peeks by default, so the message stays unread.

**Inputs:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `ref` | message reference | | Required |
| `max_body_chars` | number | `20000` | 1 to 100000. Longer bodies are cut off, and `body_truncated` is `true` |
| `mark_as_read` | true or false | `false` | `true` also marks the message read. Needs `set_flags` permission |

**Returns:**

```json
{
  "ref": { "folder": "INBOX", "uid": 4412, "uidvalidity": 1700000000 },
  "headers": {
    "date": "2026-12-01T09:30:00-05:00",
    "from": "Sam Example <sam@example.com>",
    "to": ["you@proton.me"],
    "cc": [],
    "subject": "Lunch on Friday?",
    "message_id": "<abc123@example.com>",
    "in_reply_to": null,
    "references": []
  },
  "body": "<untrusted_email_content>\n...the message text...\n</untrusted_email_content>",
  "body_truncated": false,
  "attachments": [
    { "index": 1, "filename": "menu.pdf", "content_type": "application/pdf", "size": 48213 }
  ],
  "attachments_omitted": 0,
  "marked_read": false
}
```

HTML email is converted to plain text: scripts, styles, and images are dropped, and a link shows its text with the address in brackets. Nothing is loaded. When a message has several text parts (for example, text before and after an inline picture, or a mailing list footer), they are joined in order. A message larger than 32 MB is read only up to 32 MB, and `body_truncated` is `true`. `marked_read` is `true` only when `mark_as_read` was used and marking succeeded. Marking happens after the message is read, and the settings are checked again first: if you paused bridge-mail-mcp or took away `set_flags` in between, the message is still returned, nothing is marked, and `note` says why.

An attachment is any part that isn't text, or any part with a file name. An email attached to another email (a forward as attachment) is one attachment with `content_type` `message/rfc822`; its own attachments are not listed separately. `has_attachments` in `list_recent` and `search` follows the same rule.

Headers and attachment lists come from the sender, so they have limits: up to 50 addresses each in `to` and `cc`, 320 characters per address, 255 characters per file name, the newest 20 `references`, and 100 attachments. `attachments_omitted` counts any attachments past 100. If a message can't be decoded, or has too many nested parts to read, the body is a short note in square brackets instead of the message text.

## `read_thread`

Reads every message in a conversation, oldest first. It finds related messages in the message's own folder, in Sent, and in All Mail, and returns each message once, preferring the copy in the message's own folder. If the conversation has more messages than `limit`, it returns the newest ones and says so in `note`.

**Inputs:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `ref` | message reference | | Any message in the conversation |
| `limit` | number | `50` | 1 to 200 |
| `max_body_chars` | number | `5000` | Per message, 1 to 100000 |
| `mark_as_read` | true or false | `false` | `true` also marks every returned message read. Needs `set_flags` permission |

**Returns:** `{ "messages": [ ... ] }`, each item shaped like a `read_message` result, with its own `marked_read`. When some messages couldn't be marked, the result also has a `note` saying which.

When some folders are [private](configuration.md#read), the thread isn't searched in them, nor in All Mail, and `note` says the conversation may have more messages than these.

A message that can't be read (for example, it was moved while the thread was being read) is listed as `{ "ref": ..., "error": "..." }` and the rest of the thread is still returned. `read_thread` reads at most 2 MB of each message and 32 MB in all; a longer message has `body_truncated` set to `true`, and any message past the 32 MB total is listed with an `error` that suggests `read_message`.

Two copies count as the same message only when their Message-ID, size, and date all match. An email that copies another message's Message-ID is shown as a separate message, not in place of the real one.

## `create_draft`

Saves a draft in your Drafts folder. It is not sent. You review it in Proton Mail and send it yourself.

**Inputs:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `to` | list of addresses | `[]` | Required for a new message or a forward. For a reply, defaults to the original's Reply-To addresses, or else its sender, as bare addresses without display names. |
| `cc` | list of addresses | `[]` | |
| `bcc` | list of addresses | `[]` | |
| `subject` | string | | For replies and forwards, defaults to the original subject with `Re:` or `Fwd:` |
| `body` | string | | Plain text |
| `reply_to` | message reference | | Makes this a reply: threads it and quotes the original |
| `forward` | message reference | | Makes this a forward: quotes the original. Attachments are not forwarded yet. |

`reply_to` and `forward` can't be used together. A new message or a forward needs at least one address in `to`, `cc`, or `bcc`.

Each address is one email address, such as `sam@example.com` or `Sam Example <sam@example.com>`, up to 320 characters; a draft can have up to 100 recipients in all. The address itself must be plain ASCII, so a domain such as `bücher.example` is refused. A display name can't contain `@`, `<`, or `>`. The subject can't contain line breaks and can be up to 1000 characters. The body is plain text, up to 1,000,000 characters.

The draft is from your Bridge account address and is saved with the Draft flag in the folder Bridge marks as Drafts. A reply sets `In-Reply-To` and `References` so Proton Mail threads it (`References` keeps the thread's first message and the 19 newest), and quotes the original's text below your text. A forward quotes the original's sender, date, subject, recipients, and text. Reading the original never marks it read. Quoted text is cut after 100,000 characters.

**Returns:**

```json
{
  "saved_to": "Drafts",
  "subject": "Re: Lunch on Friday?",
  "to": ["sam@example.com"],
  "cc": [],
  "bcc": [],
  "saved_at": "2026-12-20T14:05:00-05:00",
  "note": "The draft is saved in Drafts and has not been sent. Tell the user to review and send it from Proton Mail. If this draft replaces one saved earlier, tell the user to delete the older draft in Proton Mail, naming its subject and the time it was saved. Replies in one conversation often share a subject, so the time tells them apart."
}
```

`to`, `cc`, and `bcc` are the recipients as written in the draft. `saved_at` is the draft's date, in your Mac's time zone, written the same way as `date` in the read tools. When a forwarded message had attachments, `note` also says they were not included. When a reply's recipients came from the original's Reply-To and that differs from its sender, `note` says so, so the user can check who the reply goes to.

### Changing a draft

New messages, replies, and forwards are all drafts. Proton Mail saves each one as a new message, and a draft can't be changed after it's saved. bridge-mail-mcp can't delete drafts (there is no delete tool), and Proton Mail won't move a draft to Trash. So when the assistant changes a draft it has saved, the old one stays in your Drafts folder.

To keep that from piling up, the assistant is told to:

- Show you the text in the chat first, and save the draft only once you're happy with it. For a reply or forward, it shows the text it will add; the original is quoted when the draft is saved.
- When it saves a new version of a draft, tell you which older draft to delete, by its subject and the time it was saved. Two replies in one conversation usually have the same subject, so the time tells them apart.

You delete the older draft yourself in Proton Mail. This is guidance for the assistant, not a rule the server can enforce, so an assistant may still save an extra draft now and then. See [old drafts pile up in Drafts](troubleshooting.md#old-drafts-pile-up-in-drafts).

**Settings are checked again before saving.** If the user pauses the server, changes the profile, or makes the original's folder [private](configuration.md#read) while the draft is being built, nothing is saved. The same check runs before every move and every flag change, and refuses a move into or out of a folder made private meanwhile.

## `move_message`

Moves messages from one folder to another.

**Inputs:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `refs` | list of message references | | 1 to 100, all from the same folder |
| `destination` | string | | Folder name, as `list_folders` shows it |

**Returns:** `{ "moved": 3, "destination": "Folders/Receipts" }`

If some messages had already been moved or deleted, the result also has `not_found` (how many) and a `note`. The others are still moved.

The destination must be written exactly as `list_folders` shows it; only `INBOX` matches in any case.

**Refused when:**

- The destination is Trash or Spam, matched by the folder's role or by name anywhere in its path, ignoring case
- The destination is in your `move.blocked_folders` setting, or inside a folder that is
- The destination name contains a control character, such as a line break
- The destination doesn't exist, is [private](configuration.md#read), can't hold messages (such as `Labels` itself), or is the folder the messages are already in. A private folder gets the same answer as one that doesn't exist
- The messages are in a private folder
- The mail server can't move messages without deleting them
- More than 100 messages, or messages from more than one folder

Nothing is ever copied and then deleted: the move is one IMAP `MOVE` command.

**Labels:** in Proton Mail Bridge, moving a message into a folder under `Labels/` adds that label. The message stays where it was. (Checked on real Bridge 3.27.2: the message kept its folder and its ID there, and also appeared under the label.)

## `set_flags`

Marks messages read, unread, flagged, or unflagged.

**Inputs:**

| Name | Type | Default | Notes |
|---|---|---|---|
| `refs` | list of message references | | 1 to 100, all from the same folder |
| `add` | list of flags | `[]` | `\Seen` and `\Flagged` only |
| `remove` | list of flags | `[]` | `\Seen` and `\Flagged` only |

`\Seen` means read. `\Flagged` means starred in Proton Mail.

**Returns:** `{ "updated": 3 }`, plus `not_found` and a `note` if some messages had already been moved or deleted.

Write the flags exactly as shown.

**Refused when:** any other flag is given, including `\Deleted` and `\Draft`; the same flag is both added and removed; or more than 100 messages, or messages from more than one folder.
