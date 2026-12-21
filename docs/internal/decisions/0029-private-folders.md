# 0029: The user chooses which folders the assistant can read

Status: accepted, 2026-12-21. To be built in M4. Adds settings format 3.

## Decision

The Permissions tab gets **Folders the assistant can read**, shared by local and remote callers:

1. **All folders.** The default, as before.
2. **All except the ones chosen.** Folders inside a chosen one are hidden too. New folders are readable. All Mail, Starred, and every label are hidden, because they also show mail from hidden folders.
3. **Only the ones chosen.** Names must match exactly, so folders inside a chosen one, new folders, and renamed ones stay private. All Mail is always hidden.

Each option keeps its own list, so switching never turns a private list into an allowed one. The app asks before any change that lets the assistant read more.

## Settings

An optional `read` section holds `mode` (`all`, `all_except`, or `only`), `hidden_folders`, and `readable_folders`. A file with it needs `schema_version` 3, whether or not it also has a `remote` section. Other files keep their version, so updating changes nothing. An older server refuses every tool when it meets version 3, which is safer than ignoring the choice.

## Enforcement

- Every folder the server opens or counts goes through one check, against the folder's own entry in Bridge's list, at call time (hard rule 4). Writes check again just before they are sent.
- This covers reading, searching, threads, the original quoted in a reply or forward, flags, and both ends of a move.
- A hidden folder and one that doesn't exist get the same answer. Folder lists, `get_permissions`, and threads leave hidden folders out, and a thread says it may be incomplete.
- Saving a draft still works when Drafts is hidden, because it reads nothing.
- Repairing a damaged settings file keeps a valid `read` section. If the repair can't tell what the section said, no folder is readable until the user chooses. Resetting it to all folders would reveal private mail (hard rule 5).
- If the settings file is missing, there is nothing to keep, and every tool refuses until Setup runs again. Setup then says that the assistant will be able to read all folders, and offers the choice, before it adds the server to an AI app.

## Why

- The owner has several domains delivering to one inbox, and wants the assistant to see only the professional one. Proton's filters sort mail into folders by address.
- Option 3 is the safer one, because anything new stays private. Option 2 is easier for someone with one private folder.

## Consequences

- In option 2, the assistant can't add labels, because it can't move mail into a place it can't read.
- A renamed folder becomes readable in option 2. The app warns when a chosen folder no longer exists.
- Sent, Drafts, and Trash can hold mail from any address. The app points this out.
- The setting limits this server only. An AI with other access to the Mac isn't covered (SPEC section 6).
