---
name: open
description: Open an issue's RFC. By default it opens your local translation in your default language (from .act-sdlc/rfc/); --en opens the English copy, --linear opens a Linear document in the browser if one exists (read-only), --print shows it in chat. Use for /act-sdlc:open, "open the RFC for ACT-95", "buka RFC ACT-95", or "show me the spec in Indonesian".
argument-hint: <ISSUE-KEY | linear issue URL> [--en] [--lang <code>] [--linear] [--print]
allowed-tools: Bash(node:*) mcp__claude_ai_Linear__get_issue mcp__claude_ai_Linear__get_document mcp__linear__get_issue mcp__linear__get_document
---

# Open an issue's RFC

Arguments: `$ARGUMENTS`

**Where each copy lives:**
- `.act-sdlc/rfc/<KEY>.md` is the English RFC (source of truth).
- `.act-sdlc/rfc/<KEY>.<lang>.md` is your translation into `translate.language`.
- Linear may still hold an older `RFC:` document; this command may read it to seed a missing local copy, but never writes to Linear.

Shorthand: `RFC` = `node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs"`.

## 1. Resolve the key and options

The argument is an issue key such as `ACT-95`, or a Linear URL containing `/issue/<KEY>/`. Uppercase the key.

Options:
- `--en`: the English RFC instead of your translation.
- `--lang <code>`: a translation into another language for this run.
- `--linear`: open the Linear document in the browser (if one exists).
- `--print`: show the document in chat instead of opening an app.

## 2. Ensure a local English RFC

1. If `.act-sdlc/rfc/<KEY>.md` exists, use it.
2. Otherwise, optionally read Linear with `get_issue` / `get_document` for an `RFC:` document and seed once:
   ```bash
   node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs" sync <KEY> <<'ACT_RFC_EOF'
   <document content, unchanged>
   ACT_RFC_EOF
   ```
3. **With `--linear`:** if a Linear document URL exists, run `RFC open-url <document url>`, report it, and stop. If there is no Linear RFC, say so and open the local file instead when present.
4. If there's no local copy and nothing to seed from, suggest `/act-sdlc:to-spec <KEY>` and stop.

## 3. Translate (unless `--en`)

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs" translate <KEY> [--lang <code>]
```

- It prints `current:` and makes no API call when the English text hasn't changed.
- It prints `skipped:` when your language is English.
- If it fails because an API key is missing, say so, point to `/act-sdlc:init`, and fall back to opening the English copy.

## 4. Open

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs" open <KEY> [--en] [--lang <code>] [--print]
```

- **Without `--print`:** the file opens in the system's default app for Markdown. Report the path in one line.
- **With `--print`:** show the printed document in chat exactly as written, without its frontmatter block. Don't summarize or re-translate it.
