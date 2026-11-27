---
name: init
description: Set up act-sdlc for this repo: create <git-root>/.act-sdlc/ (RFC drafts, plans, review findings, translations) and ensure the translation API key in ~/.config/act-sdlc/.env. Use for /act-sdlc:init, "set up act-sdlc", "setup act-sdlc", "set my Gemini key", or when the workspace or API key is missing.
argument-hint: "[provider] [KEY=VALUE]"
allowed-tools: Bash(node:*)
---

# Set up act-sdlc (workspace + translation key)

Arguments: `$ARGUMENTS`

This command does two things: creates the repo workspace, then checks (and if needed sets up) the translation API key. API keys live in `~/.config/act-sdlc/.env` (under `$XDG_CONFIG_HOME` if set). Keys exported in the shell take precedence over that file.

## 1. Create the workspace

Run from the app repository:

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" init
```

It creates whichever parts are missing, and never overwrites anything:

```
<git-root>/.act-sdlc/     # workspace ($ACT_HOME to move it); added to .gitignore
  openspec/
    config.yaml           # OpenSpec context and rules; starts with act-sdlc's Call Graph rules
    changes/<id>/         # RFC drafts, one per issue (from /act-sdlc:to-spec)
  rfc/<KEY>.md            # English RFCs (source of truth)
  rfc/<KEY>.<lang>.md     # your translations
  issues/<KEY>.<lang>.md  # issue translations
  plans/<KEY>.md          # triage / split map
  plans/<KEY>/<slug>.md   # local subtasks when /plan splits
  review/<pr>/findings.md # review findings (never Linear issues)
```

The workspace is created with a pinned OpenSpec CLI run through `npx`, with OpenSpec's own slash commands turned off. The first run downloads the CLI, which can take a moment.

Settings and API keys stay in `~/.config/act-sdlc/`. Linear is read-only input; act-sdlc never creates Linear issues or documents.

If you still have drafts in `~/.act/` from an older version, copy them into this repo's `.act-sdlc/` manually if you need them.

## 2. Translation API key

Show current key status:

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs" --status
```

The provider to set up is the one named in the arguments. Without one, use the configured provider:

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" get translate.provider
```

### If its key is already set

Verify it:

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs" --check --provider <provider>
```

Report the result and continue to Finish.

### If its key is missing

If the arguments contain `NAME=VALUE`, the user chose to give the key in chat. Save and verify it:

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs" --set NAME=VALUE
```

Then tell them the key is now in this conversation's transcript, so they may want to rotate it later.

Otherwise, don't ask for the key in chat. Give the user these two options and wait:

1. **Recommended:** in a separate terminal, run the interactive setup. It hides the key as they paste it and verifies it:
   ```
   node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs"
   ```
2. Or create `~/.config/act-sdlc/.env` (template: `${CLAUDE_PLUGIN_ROOT}/.env.example`) and fill in the key's line, e.g. `GEMINI_API_KEY=...`.

Tell them where to get a key: Gemini at https://aistudio.google.com/apikey, Claude at https://console.anthropic.com, OpenAI at https://platform.openai.com/api-keys, and OpenRouter at https://openrouter.ai/keys.

When they say they're done, run the check above.

Translation is optional. If the user only wants RFC/plan/start/verify and skips the key, say so and continue; `/translate-issue` and RFC translation will need the key later.

## 3. Finish

- List what was created for the workspace, or say it was already set up.
- Say that the `rules:` block in `.act-sdlc/openspec/config.yaml` is theirs to edit. It holds act-sdlc's Call Graph Planning defaults; see `${CLAUDE_PLUGIN_ROOT}/docs/call-graph.md`. A `context:` block there can hold constraints every RFC should respect, such as the stack.
- Report API key status (ok, skipped, or still missing).
- If the key check passed: `/act-sdlc:translate-issue ACT-130` works with no restart. To turn auto-translate on: `/act-sdlc:config set translate.auto true`.
- Next: `/act-sdlc:to-spec <KEY>` (or `/act-sdlc:plan <KEY>` first for large work).
- If the current repo still has a `.act/` folder from an earlier version of act-sdlc, say it's no longer used and can be deleted.
