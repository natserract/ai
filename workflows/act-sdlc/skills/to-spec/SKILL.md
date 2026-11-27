---
name: to-spec
description: Draft the RFC for a Linear issue, covering the Analysis and Design phases (proposal, requirements with scenarios, design with a Call Graph, and repo-tagged tasks), validated with OpenSpec in .act-sdlc/, then exported as .act-sdlc/rfc/<KEY>.md. Never writes to Linear. Use for /act-sdlc:to-spec, "write the RFC for ACT-95", "spec this issue", or when /act-sdlc:status says the next step is to-spec.
argument-hint: <ISSUE-KEY | linear issue URL>
allowed-tools: Bash(node:*) Read Write Edit Glob Grep mcp__claude_ai_Linear__get_issue mcp__claude_ai_Linear__list_comments mcp__claude_ai_Linear__get_document mcp__linear__get_issue mcp__linear__list_comments mcp__linear__get_document Bash(gh:*) mcp__claude_ai_Linear__list_users mcp__claude_ai_Linear__list_issues mcp__linear__list_users mcp__linear__list_issues Bash(git remote:*)
---

# Draft the RFC for a Linear issue (local only)

Arguments: `$ARGUMENTS`

This command covers phases 2 (Analysis) and 3 (Design) in `${CLAUDE_PLUGIN_ROOT}/docs/lifecycle.md`.

**Where things live:**
- The draft is an OpenSpec change in `.act-sdlc/openspec/changes/<id>/` in the current repo.
- The canonical RFC is `.act-sdlc/rfc/<KEY>.md`.

**What act-sdlc writes to Linear:** nothing. Linear is read-only input for the source issue and comments.

Shorthand used below:
- `OPENSPEC` = `node "${CLAUDE_PLUGIN_ROOT}/scripts/openspec.mjs"` (always runs in the workspace)
- `PHASES` = `node "${CLAUDE_PLUGIN_ROOT}/scripts/phases.mjs"`
- `RFC` = `node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs"`

## 1. Read the issue

1. Resolve the key from the argument. A URL contains it in `/issue/<KEY>/`. Uppercase it.
2. Read the issue with the Linear MCP tools (prefix `mcp__claude_ai_Linear__` or `mcp__linear__`):
   - `get_issue` with `documents`
   - `list_comments`, because comments often hold the real plan
   - `get_document` for any document whose title starts with `RFC:` (context only; do not update it)
   If Linear isn't connected, continue from what the user pasted and say so; don't stop solely for a missing connector when enough context exists.
3. **If `.act-sdlc/rfc/<KEY>.md` already exists, treat it as the source of truth.** Ask the user whether to draft a revision. A revision starts from that local file (and may incorporate Linear comments). Preserve ticked tasks (`- [x]`) and any `5. Verification` section when rewriting.
4. If a Linear `RFC:` exists and there is no local RFC yet, you may seed the local copy once with `rfc.mjs sync <KEY>` from that content — still no Linear write.
5. If `.act-sdlc/issues/<KEY>.*.md` exists, read it as well. It's a translation, useful for wording only.
6. Links to other tools, such as a Notion RFC, can't be read unless that tool is connected. Mention them, and ask the user to paste the key points if they matter.

## 2. Find or create the draft

1. If `.act-sdlc/openspec/` is missing, run `node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" init`.
2. Run `PHASES status <KEY> --json`. If `draft` is set, **continue that draft**: keep what's written and fill in what's missing.
3. Otherwise, get the id with `PHASES change-id <KEY> "<gitBranchName or title>"`, then create the draft with `OPENSPEC new change <id> --description "<title>"`.

The draft lives under `.act-sdlc/`, which may be gitignored, so read and write its files by exact path.

## 3. Decide the path

- Get the light-path labels with `node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" get phases.lightLabels`. If the issue has one, use the **light path**:
  - keep the proposal short;
  - the design is one or two lines saying why no design is needed;
  - the Call Graph is numbered steps.
- Check whether Call Graphs are required with `node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" get phases.callGraph`. They are by default.
- **No observable behavior change** (a refactor, tooling, or a pure audit): set `skip_specs: true` in the draft's `.openspec.yaml` instead of inventing requirements.
- **Very large issues:** if the issue holds several independently shippable stages, point at `/act-sdlc:plan <KEY>` and any existing `.act-sdlc/plans/<KEY>/` subtasks. Prefer covering one coherent slice in this RFC; do not create Linear issues.

## 4. Find the code, across repos

One RFC can span several repositories, for example backend, frontend, and AI Service.
- Start from the current directory's repo.
- Ask the user which other local repos are involved. Read their code by path so names in the design and tasks are real.
- Use each repository's folder name as its tag, for example `[archix_cms_backend]`.

## 4a. Find the people and context

This feeds the Call Graph's **Ask** column and the **Context & people** section (see `${CLAUDE_PLUGIN_ROOT}/docs/call-graph.md`). Use real data only, and never write an email address into the RFC.

1. **Who wrote the code.** For each existing function or component the change touches, run this from inside its repository:
   ```bash
   node "${CLAUDE_PLUGIN_ROOT}/scripts/who.mjs" <file>:<symbol> [<file>:<symbol> ...] --json
   ```
   It returns CODEOWNERS, contributors ranked by lines in that symbol (with commits, last change, and `stale`), and recent commits with their PR numbers. If a symbol isn't found, it falls back to the whole file.
2. **Linear names.** Look up each contributor's email with `list_users(query: <email>)`, once per email, and use their `@displayName`. If there's no match, use the GitHub login: from `githubLogin`, or from the PR author in step 3.
3. **PRs.** For each PR number in the recent commits, run `gh pr view <n> --repo <owner>/<repo> --json number,title,author,mergedAt,url`. Get `<owner>/<repo>` from `git remote get-url origin`. Keep the 3 to 5 most recent across the touched code.
4. **Related issues.** Collect them from:
   - Linear keys in those PRs' titles and branch names;
   - the current issue's relations and comments;
   - a `list_issues` search on the feature's 2 or 3 key terms, keeping the most relevant.
   - local plan subtasks under `.act-sdlc/plans/<KEY>/`.

   For each related issue, note any decision this RFC must respect (local RFC title if present, else Linear document title).
5. **Domain people:** the CODEOWNERS owners, the issue's reporter, and people who made decisions in its comments or Slack threads.

Record the date you gathered this; it goes into the section.

## 5. Write the artifacts in order

The order is proposal, then specs and design, then tasks. For each artifact:

1. Run `OPENSPEC instructions <artifact> --change <id> --json`. Follow its `instruction` and `template`, and apply the workspace `rules` it returns.
2. Write the file at its `outputPath` inside `.act-sdlc/openspec/changes/<id>/`.

Rules from our workflow:
- **Proposal:** starts with `Linear: [<KEY>](<issue url>)` and keeps the issue's "why" in the team's own words.
- **Specs:** each item in the issue's acceptance criteria becomes a scenario with **WHEN**/**THEN**. Process criteria ("the RFC is approved") go into tasks instead.
- **Design:** records decisions with alternatives. Questions that would change the specs or tasks are asked now, not written down as open questions.
- **Call Graph:** when `phases.callGraph` is true, read `${CLAUDE_PLUGIN_ROOT}/docs/call-graph.md` first. Then add a `## Call Graph` section to the design:
  - a Mermaid flowchart plus node table by default;
  - a sequence diagram when the flow crosses services or repos;
  - numbered steps on the light path;
  - real function names, and a **Tests:** line at the end.
  - an **Ask** column from step 4a: who to ask for existing nodes, `owner of task X.Y` for new ones;
  - a **`### Context & people`** section right after the Call Graph, from step 4a, with sources and the as-of date.
  Run through the guide's reviewer checklist.
- **Tasks:** use `- [ ] [<repo>] N.M ...`, derived from the Call Graph nodes, leaves first. Each task says how to verify it.

## 6. Validate and export

1. Run `OPENSPEC validate <id> --strict --json`. Fix every error and run it again, for at most 3 rounds. If errors remain, show them and stop.
2. If revising an existing local RFC, merge preserved ticks and Verification into the draft tasks/design before export when needed.
3. Export the single RFC document:
   ```bash
   node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs" export <KEY> --title "<issue title>" --url "<issue url>"
   ```
   The file is `.act-sdlc/rfc/<KEY>.md`. That file is the source of truth for `/start`, `/verify`, and `/status`.

## 7. Do not publish to Linear

Never call `save_document` or `save_comment`. Ignore `rfc.publish` and `--no-publish`; publishing is disabled. The local RFC is enough.

## 8. Translate for yourself (local only)

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs" translate <KEY>
```

- It writes `.act-sdlc/rfc/<KEY>.<lang>.md`.
- It prints `skipped:` when the default language is English, and `current:` when nothing changed.
- If it fails, for example because the API key is missing, mention it with `/act-sdlc:init`. Don't fail the whole command: the RFC itself is done.

## 9. Report

- The local RFC path (`.act-sdlc/rfc/<KEY>.md`), and whether it was created or updated.
- The requirement and scenario counts, the Call Graph format and node count, and tasks per repo.
- Whether the light path or `skip_specs` was used.
- The local translation path, or why it was skipped. `/act-sdlc:open <KEY>` opens it, and `--en` opens the English copy.
- What to do next:
  1. Review the local RFC.
  2. When approved, move the Linear issue to **In Progress** if you use Linear status (optional; act-sdlc never does this for you).
  3. Run `/act-sdlc:start <KEY>` to implement tasks; ticks land in the local RFC.

Suggest `/act-sdlc:status <KEY>` to see the gates.
