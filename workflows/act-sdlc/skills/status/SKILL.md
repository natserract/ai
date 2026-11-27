---
name: status
description: Show which of the 7 SDLC phases (Planning, Analysis, Design, Development, Testing, Deployment, Maintenance) a Linear issue is in, using the local RFC under .act-sdlc/rfc/, local plans under .act-sdlc/plans/, and optional Linear metadata (read-only). Shows exit gates, task progress per repo, and the next step. Without a key, lists the local drafts. Use for /act-sdlc:status, "where is ACT-95", "what's next for this issue", or "how far are the RFC tasks".
argument-hint: "[ISSUE-KEY | linear issue URL]"
allowed-tools: Bash(node:*) Write mcp__claude_ai_Linear__get_issue mcp__claude_ai_Linear__get_document mcp__claude_ai_Linear__list_issues mcp__linear__get_issue mcp__linear__get_document mcp__linear__list_issues
---

# Where is this issue in the lifecycle?

Arguments: `$ARGUMENTS`

The phases and their exit gates are defined in `${CLAUDE_PLUGIN_ROOT}/scripts/phases.mjs`, and explained in `${CLAUDE_PLUGIN_ROOT}/docs/lifecycle.md`. This command only reads Linear: never create or update anything there. The local RFC is the source of truth.

## With an issue key or URL

1. Resolve the key. A URL contains it in `/issue/<KEY>/`. Uppercase it.
2. Optionally read the issue with `get_issue` (prefix `mcp__claude_ai_Linear__` or `mcp__linear__`), with fields `status`, `labels`, `description`, `title`, `gitBranchName`, and `documents`. Linear is optional context.
3. Prefer `.act-sdlc/rfc/<KEY>.md` for RFC content. If missing and Linear has an `RFC:` document, you may include that content in the JSON so the script can fall back (still no Linear write).
4. Local plans: if `.act-sdlc/plans/<KEY>/` has subtask files, the script treats the issue as an umbrella automatically. You do not need to pass Linear children when local plans exist.
5. Write optional Linear metadata as JSON to a temp file, then run:

   ```bash
   node "${CLAUDE_PLUGIN_ROOT}/scripts/phases.mjs" status <KEY> --linear-json /tmp/act-<KEY>.json
   ```

   Or without Linear:

   ```bash
   node "${CLAUDE_PLUGIN_ROOT}/scripts/phases.mjs" status <KEY>
   ```

   Optional JSON shape:

   ```json
   {"status": "...", "labels": ["..."], "description": "...", "title": "...", "gitBranchName": "...",
    "rfc": {"title": "RFC: ...", "content": "<markdown>", "url": "..."},
    "plan": null,
    "children": [] }
   ```

6. Show the script's output as it is, in a code block. Below it, add at most two lines:
   - If it flags a status mismatch, say that act-sdlc doesn't change Linear, and the issue can be moved by hand.
   - If the next step is an act-sdlc command, offer to run it.

## Without a key

Run `node "${CLAUDE_PLUGIN_ROOT}/scripts/phases.mjs" status`. It lists the drafts in `.act-sdlc/openspec/changes/`. Mention that `/act-sdlc:status <KEY>` gives the phase from the local RFC.

## Notes

- `[–]` is a gate that doesn't apply here, such as draft validation when there's no local draft. It never blocks.
- Testing passes when every repo with tasks has a passing line in the local RFC's `5. Verification` section, which `/act-sdlc:verify` writes.
- `○` marks a phase that was passed without being tracked.
- Task progress comes from the checklist in `.act-sdlc/rfc/<KEY>.md`, grouped by the `[repo]` tag at the start of each task.
