---
name: plan
description: Planning phase for a Linear issue. Triage it (ready, needs info, or too large). When it's too large, split it by default into local decision and work subtasks under .act-sdlc/plans/<KEY>/, plus a plans/<KEY>.md map. Never writes to Linear. Use for /act-sdlc:plan, "triage ACT-95", "is this issue ready", "break this issue down", "plan this epic", or before /act-sdlc:to-spec on large or unclear work.
argument-hint: <ISSUE-KEY | linear issue URL> [--no-split]
allowed-tools: Bash(node:*) Read Write Edit Glob Grep mcp__claude_ai_Linear__get_issue mcp__claude_ai_Linear__list_comments mcp__claude_ai_Linear__get_document mcp__claude_ai_Linear__list_issues mcp__claude_ai_Linear__list_issue_labels mcp__linear__get_issue mcp__linear__list_comments mcp__linear__get_document mcp__linear__list_issues mcp__linear__list_issue_labels
---

# Plan a Linear issue: triage, then split locally if it's too large

Arguments: `$ARGUMENTS`

This is phase 1 (Planning) in `${CLAUDE_PLUGIN_ROOT}/docs/lifecycle.md`. It comes before `/act-sdlc:to-spec`.

**What this command may write, and nothing else:**
- **Local only**, under `.act-sdlc/` in the current repo: `plans/<KEY>.md` and, when splitting, one file per subtask in `plans/<KEY>/`.
- **Never write to Linear.** No `save_issue`, no `save_document`, no labels, no comments, no sub-issues. Linear is read-only input.

Shorthand:
- `WORKSPACE` = `node -e "import('${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs').then(m => console.log(m.workspaceDir()))"`

## 1. Read everything

1. Resolve the key from the argument. A URL contains it in `/issue/<KEY>/`. Uppercase it.
2. Ensure the workspace exists: if `.act-sdlc/openspec/` is missing, run `node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" init`.
3. Read the issue with `get_issue` (prefix `mcp__claude_ai_Linear__` or `mcp__linear__`), with `title`, `description`, `status`, `labels`, `priority`, `team`, `project`, `parentId`, `documents`, and relations. If Linear isn't connected, triage from whatever the user pasted and say so.
4. Read its comments with `list_comments`. Comments often hold the real plan.
5. Read any existing local plan: `.act-sdlc/plans/<KEY>.md` and files under `.act-sdlc/plans/<KEY>/` (exact paths via workspace dir). Optionally read Linear `Plan:` / `RFC:` documents and Linear children for context only — never treat them as something to create or update.
6. Get the settings:
   - `node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" get plan.autoSplit`
   - `node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" get phases.lightLabels`

**Already planned?** If `.act-sdlc/plans/<KEY>.md` exists or `.act-sdlc/plans/<KEY>/` has subtask files, don't create anything new. Show the current map with `/act-sdlc:status <KEY>`, and stop. If the user wants more tickets, list what you'd add and wait for them to say yes, so local files are never duplicated.

## 2. Triage: give one verdict

Judge the issue on these points, and keep one line of reasoning for each:

| Check | Question |
| :- | :- |
| Problem | Is it clear why this matters and for whom? |
| Outcome | Is it clear what "done" looks like? Is there an "Acceptance criteria" section, or a part that is one in all but name? |
| Size | Can one RFC and one stretch of work deliver it, or does it hold several independently shippable stages? |
| Unknowns | Are there decisions or facts whose answer would change the design? |
| Type | Is it Feature, Bug, Improvement, or research? Does it need a design review (RFC)? |

Then choose exactly one verdict:
- **Ready:** the problem and outcome are clear, it fits one RFC, and no open decision changes the design. Next step: `/act-sdlc:to-spec <KEY>`.
- **Needs info:** the problem or outcome isn't clear enough to plan. Splitting won't fix that; a person has to answer questions first.
- **Too large:** the outcome is clear, but it holds several shippable stages, or decisions that must be made before parts of it can be designed.

## 3. Record the triage locally (Ready / Needs info)

For **Ready** or **Needs info**, write (or update) `.act-sdlc/plans/<KEY>.md` with:

```markdown
## Verdict

<Ready|Needs info>, because <one or two sentences>. Triage notes:
- **Problem:** …
- **Outcome:** …
- **Size:** …
- **Unknowns:** …
- **Type:** …

## How to proceed

<Ready: `/act-sdlc:to-spec <KEY>` · Needs info: the specific questions to answer>
```

Do **not** add Linear labels. Suggested labels may be listed in the report only.

## 4. Split, when the verdict is Too large

Skip creating subtask files if the user passed `--no-split` or `plan.autoSplit` is `false`. In that case, show the proposed map from step 4.1 in chat, still write the verdict into `plans/<KEY>.md` without a `plans/<KEY>/` directory, and stop.

Otherwise split without asking. The team chose this. Everything stays local.

### 4.1 Design the map

Use two kinds of local tickets:
- **Decision tickets:** one question whose answer changes the design or scope. Title them `Decide: <question>`. Their file holds a **Who decides or knows** line (names or @mentions, never emails), context linking the parent key, options, evidence, and acceptance criteria: *the decision and its reasoning are recorded in this ticket's RFC.*
- **Work tickets:** vertical slices that can each be shipped and verified alone, in delivery order. Each holds context, scope, repositories, and an `## Acceptance criteria` section.

Rules for the map:
- **Blocking edges:** a decision blocks the work that depends on its answer, and a slice blocks the slices built on it. There are no cycles.
- **Size:** 3 to 8 tickets.
- **Source:** keep what the issue and comments already decided; don't reopen settled decisions.
- **Local ids:** slug ids like `decide-vendor`, `work-ingest` — not Linear issue keys.

### 4.2 Write the local subtasks

Create directory `.act-sdlc/plans/<KEY>/`. For each ticket, write `<slug>.md` with YAML frontmatter and a body:

```markdown
---
id: <slug>
kind: decision|work
title: <title>
blockedBy: [<slug>, ...]
labels: [<suggested label names>]
status: open
---

## Context

Parent: <KEY>

…

## Acceptance criteria

- …
```

Create them in blocking order in the map document; file order does not matter.

### 4.3 Write the Plan document

Write `.act-sdlc/plans/<KEY>.md`:

````markdown
## Verdict

Too large, because <one or two sentences>. Triage notes:
- **Problem:** …
- **Outcome:** …
- **Size:** …
- **Unknowns:** …

## Map

```mermaid
flowchart LR
  T1{{decide-vendor Decide: …}} --> T3[work-slice …]
  T2[work-other …] --> T3
```

Decision tickets use `{{…}}` nodes; work tickets use `[…]`. Arrows point from the blocker to what it unblocks.

| Ticket | Kind | Title | Blocked by | Labels |
| :- | :- | :- | :- | :- |
| decide-vendor | Decision | Decide: … | – | RFC |

## How to proceed

Pick the first ticket with no open blockers. Run `/act-sdlc:to-spec <KEY>/<slug>` for work tickets (or `/act-sdlc:to-spec <KEY>` once a single slice is chosen and documented). `/act-sdlc:status <KEY>` shows progress across local subtasks.

## Open questions

Questions for people that no ticket answers yet, if any.
````

## 5. Report

- The verdict, with the triage notes as one line each.
- Paths written under `.act-sdlc/plans/`.
- **Ready:** next, `/act-sdlc:to-spec <KEY>`.
- **Needs info:** the specific questions to ask (in chat only; nothing is posted to Linear).
- **Too large:**
  - the local subtasks as a short list, with id, kind, title, and blocked-by;
  - the Plan file path;
  - the first ticket to pick up;
  - `/act-sdlc:status <KEY>`.
