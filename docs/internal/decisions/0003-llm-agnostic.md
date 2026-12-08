# 0003: Stay LLM-agnostic

Status: accepted, 2026-12-07

## Decision

bridge-mail-mcp is a standard MCP server that works with any MCP client. Nothing in the server depends on a specific AI vendor or client.

## Why

The owner uses Claude, but other people who install this may use other assistants. Following the MCP standard, and the MCP authorization spec for remote access, keeps the project useful to all of them.

## Consequences

- Tool names, descriptions, results, and logs say "the assistant," never a product name.
- Client-specific instructions (Claude Desktop, Claude connectors) live in labeled sections of the docs as worked examples, next to a generic "any MCP client" section.
- The menu bar app's client status and config merge (M2, M4) are written per client, with Claude Desktop first.
- Remote access (M3) follows the MCP authorization spec rather than any one vendor's connector rules. Vendor quirks are documented, not built in.
- Verification uses MCP Inspector, a vendor-neutral client, as well as Claude Desktop.
