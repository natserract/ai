# Configuration

act-sdlc keeps settings in your profile and work artifacts in the current repo:

```
~/.config/act-sdlc/         # your profile ($XDG_CONFIG_HOME/act-sdlc)
  config.json               # your settings
  .env                      # your API keys (permissions 600)

<git-root>/.act-sdlc/       # workspace ($ACT_HOME to move it); gitignored by /init
  openspec/                 # RFC drafts, validated with OpenSpec
    config.yaml             # rules every draft follows (Call Graph Planning by default)
    changes/<id>/           # one draft per issue
  rfc/<KEY>.md              # English RFCs (source of truth)
  rfc/<KEY>.<lang>.md       # your translations
  issues/<KEY>.<lang>.md    # issue translations
  plans/<KEY>.md            # triage / split map
  plans/<KEY>/<slug>.md     # local subtasks
  review/<pr>/findings.md   # review findings
```

Linear is **read-only**. The local RFC under `.act-sdlc/rfc/` is the source of truth. See [lifecycle.md](lifecycle.md).

- `/act-sdlc:init` creates the workspace (and appends `.act-sdlc/` to the repo `.gitignore` if needed) and sets up the translation API key in `.env`.
- `/act-sdlc:config set …` writes `config.json`.

If you still have data in `~/.act/` from an older version, copy it into this repo's `.act-sdlc/` manually.

## Which setting wins

For each key, the first one that's set wins:

| # | Source | Example |
| :- | :- | :- |
| 1 | Command flag | `--lang in` |
| 2 | Env var | `SDLC_TRANSLATE_LANG=in claude` |
| 3 | Your profile | `/act-sdlc:config set translate.language in` |
| 4 | Built-in default | `id` |

To see every key, its value, and where it came from, run:

```
/act-sdlc:config show
```

## Keys

| Key | Default | Env var | Meaning |
| :- | :- | :- | :- |
| `translate.language` | `id` | `SDLC_TRANSLATE_LANG` | Target language as a country code. See [the language list](translation.md#choose-a-language) |
| `translate.provider` | `gemini` | `SDLC_TRANSLATE_PROVIDER` | `gemini`, `claude`, `openai`, or `openrouter` |
| `translate.model` | empty | `SDLC_TRANSLATE_MODEL` | Model ID override. Empty uses the provider's default. Required for `openai` and `openrouter` |
| `translate.auto` | `false` | `SDLC_AUTO_TRANSLATE` | Translate automatically when a prompt contains a Linear issue URL |
| `phases.lightLabels` | `Small Size` | `SDLC_LIGHT_LABELS` | Comma-separated Linear labels whose issues take the [light path](lifecycle.md#the-light-path) |
| `phases.callGraph` | `true` | `SDLC_CALL_GRAPH` | Full-path RFCs must have a [Call Graph](call-graph.md). `false` drops the `/status` gate |
| `start.skills` | empty | `SDLC_START_SKILLS` | Comma-separated skills `/start` invokes for every code task, in order: implementation skills first, review skills last. Example: `pstack:tdd,code-review` |
| `plan.autoSplit` | `true` | `SDLC_PLAN_AUTO_SPLIT` | `/plan` writes decision and work subtasks under `.act-sdlc/plans/<KEY>/` when an issue is too large. `false` shows the proposed map in chat only |
| `rfc.publish` | `false` | `SDLC_RFC_PUBLISH` | Legacy flag; Linear writes are disabled. RFCs stay under `.act-sdlc/rfc/` |

`set` rejects unknown keys and invalid values. If `config.json` contains an unknown key, `show` prints a warning and the key is ignored.

API keys are not settings: they belong in your profile `.env`. See [Set up an API key](translation.md#set-up-an-api-key).

## Team conventions

Settings stay in each developer's profile. Draft rules live in `.act-sdlc/openspec/config.yaml` per repo (often gitignored). To share conventions, share the `rules:` / `context:` snippet.

## The config script

`/act-sdlc:config` wraps `scripts/config.mjs`:

```bash
node <plugin>/scripts/config.mjs show
node <plugin>/scripts/config.mjs get translate.language
node <plugin>/scripts/config.mjs set translate.language in
node <plugin>/scripts/config.mjs unset translate.language
node <plugin>/scripts/config.mjs init        # create <git-root>/.act-sdlc/
```
