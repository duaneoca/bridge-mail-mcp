# 0022: Drafts are changed by saving a new one, with guidance to delete the old

Status: accepted, 2026-12-15. No change to `settings.json` or `activity.db`, and no new tool argument.

## Context

Bridge saves every draft as a new message, so the assistant can't change a draft it has saved. Proton Mail won't move a draft to Trash; the only way to remove one is to delete it permanently. Hard rule 1 (no delete) and hard rule 3 (no move to Trash) leave the server no way to clear an old draft. When the assistant revised a draft, reply, or forward, the old ones piled up in Drafts.

## Decision

- The no-delete and no-Trash rules stay as they are.
- The `create_draft` description says that replies and forwards are drafts too, that a saved draft can't be changed or deleted here, and that the assistant should show the user the text in the chat and save only once the user is happy with it.
- To change a saved draft, the assistant saves a new one and tells the user which older draft to delete, by subject and time. Every `create_draft` result reminds it to, because the server can't tell whether a draft replaces another.
- The result has a `saved_at` field: the draft's Date header as ISO 8601 with the local offset, so the assistant has the time to name. Replies in one conversation share a subject, so the time is what tells them apart.
- The user deletes the older draft in Proton Mail.

## Why

- Deleting drafts, even only drafts the server saved, would need EXPUNGE or the `\Deleted` flag, which hard rule 1 forbids. A narrow exception would be a delete path that a bug or a hostile email could widen.
- Showing the text before saving removes most extra drafts at no cost.
- Naming the old draft by subject and time lets the user find it without the server reading or tracking drafts.

## Consequences

- This is guidance, not enforcement. An assistant may ignore it and save extra drafts, and some leftovers remain for the user to delete.
- Every `create_draft` result carries the reminder, including the first draft of a message, so the assistant has to judge whether it applies.
- The Date header is now written from the same time as `saved_at`. Its format in the message is unchanged.
