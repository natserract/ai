# How we work: the 7 SDLC phases

act-sdlc follows the seven phases of the software development life cycle: Planning, Analysis, Design, Development, Testing, Deployment, and Maintenance. Every issue gets **one RFC document under `.act-sdlc/rfc/`**. Linear is read-only input for the source issue; people may still move Linear status by hand.

To see where any issue stands, run:

```
/act-sdlc:status ACT-95
```

## Who writes what, and where

| | Writes | Where |
| :- | :- | :- |
| **Claude** (`/act-sdlc:plan`) | Triage map and, when splitting, local subtasks | `.act-sdlc/plans/` |
| **Claude** (`/act-sdlc:to-spec`) | The RFC draft (proposal, requirements, design with a Call Graph, tasks) and the exported RFC | `.act-sdlc/openspec/` and `.act-sdlc/rfc/` |
| **People** | Review the local RFC, tick its tasks (or let `/start` tick them), move Linear status if used | `.act-sdlc/rfc/` · Linear status (optional, by hand) |
| **Claude** (`/act-sdlc:status`) | Nothing. Reads local RFC/plans and optional Linear metadata | Reads |
| **Claude** (`/act-sdlc:start`, `/verify`) | Checklist ticks and Verification lines in the local RFC | `.act-sdlc/rfc/` |
| **Claude** (`/act-sdlc:review`) | Chosen findings as local files; optional GitHub PR comment | `.act-sdlc/review/` · GitHub |

**What act-sdlc writes to Linear:** nothing. No issues, sub-issues, labels, documents, comments, or status changes. `rfc.publish` defaults to `false` and publishing is disabled. App code stays separate from `.act-sdlc/` (gitignored by `/init`).

## The phases

| Phase | Roles | Linear status (optional) | Command | What exists afterwards | Exit gate |
| :- | :- | :- | :- | :- | :- |
| 1 Planning | Everyone | Backlog, Todo | `/act-sdlc:plan` | `.act-sdlc/plans/<KEY>.md`; for large work, local subtasks under `plans/<KEY>/` | Description with an "Acceptance criteria" section (a split issue is tracked through its local subtasks) |
| 2 Analysis | PO, PM, BA, CTO | Todo, RFC | `/act-sdlc:to-spec` | Local draft: proposal and requirements with scenarios | Requirements with scenarios written; the draft passes `openspec validate --strict` |
| 3 Design | System Architect, UX/UI Designer | RFC | `/act-sdlc:to-spec` (exports the RFC) | `.act-sdlc/rfc/<KEY>.md` with design, [Call Graph](call-graph.md), and task checklist | Local RFC with a Call Graph and a checklist, and approved (Linear In Progress when used, else local RFC present) |
| 4 Development | Front-end and Back-end Developers | In Progress | `/act-sdlc:start` | Code in each repo; ticked checklist in the local RFC | Every RFC task ticked locally |
| 5 Testing | Solutions Architect, QA Engineer, Tester, DevOps | In Progress | `/act-sdlc:verify` | Scenario tests, exploit tests, and a pass or fail line per repo in the RFC's Verification section | Every repo with tasks has a passing Verification line |
| 6 Deployment | Data Administrator, DevOps | Ready to be Released | Linear (by hand) | Release | Linear says Done/Released when you track it there |
| 7 Maintenance | Users, Testers, Support Managers | Done/Released | `/act-sdlc:review` | Production | Bugs and review findings become local files under `.act-sdlc/review/`, and can start again at Planning |

`scripts/phases.mjs` holds these rules as data. An issue is in the first phase whose exit gate isn't met. A gate marked `[–]` doesn't apply or isn't tracked yet, and never blocks.

## End to end

```
 PEOPLE / LINEAR (read)                  CLAUDE                                WHERE IT'S WRITTEN
 1. Write the issue + acceptance
    criteria
 2.                                      /act-sdlc:to-spec ACT-95
                                         read issue, comments, code (all repos)
                                         write + validate the draft           .act-sdlc/openspec/changes/act-95-…/
                                         export one RFC                       .act-sdlc/rfc/ACT-95.md
 3. Review the local RFC; optionally
    move Linear to In Progress
                                         ── a new session, any developer ──
 4.                                      read the RFC from .act-sdlc/rfc/
                                         implement task by task, per repo
 5.                                      /start ticks each task locally
 6. Release; move Linear to Done/Released
    any time: /act-sdlc:status ACT-95 → phase, gates, tasks per repo, next step
```

The local RFC is the shared memory for this repo's developers. Any Claude session that runs in the repo reads the same approved plan.

## Who to ask

Every RFC says who to ask. The Call Graph's node table has an **Ask** column, and a **Context & people** section follows the Call Graph. `/act-sdlc:to-spec` fills them in from real sources:
- CODEOWNERS and git history for each function, through `scripts/who.mjs`, which narrows blame and log to the function itself;
- the PRs that last changed the code;
- related Linear issues and their RFCs;
- the people who made decisions in the comments.

People appear as Linear @mentions or GitHub logins, with the date of their last change. Emails never appear.

When `/act-sdlc:start` stops on a question, it names who to ask, and every `/act-sdlc:review` finding says who to involve. See [call-graph.md](call-graph.md#context--people).

## Planning: triage, then split locally

`/act-sdlc:plan ACT-95` is the first step for any issue. It reads the issue, its comments, and existing local plans, then gives one verdict:

| Verdict | Means | What happens |
| :- | :- | :- |
| **Ready** | Clear problem and outcome, fits one RFC | Local plan file; next: `/act-sdlc:to-spec` |
| **Needs info** | The problem or outcome isn't clear yet | Local plan file; the questions to ask are listed in chat (nothing is posted to Linear) |
| **Too large** | Several shippable stages, or decisions that must come first | Split by default into local subtasks under `.act-sdlc/plans/<KEY>/`, plus `plans/<KEY>.md` |

When it splits, it creates two kinds of local tickets:
- **Decision tickets** (`Decide: …`): a question whose answer changes the design.
- **Work tickets:** vertical slices that each ship alone, each with its own acceptance criteria.

The parent then becomes an **umbrella**: `/act-sdlc:status ACT-95` shows progress across its local subtasks and names the next one with no open blockers. Each slice goes through Analysis → Design → … on its own with `/act-sdlc:to-spec`.

Pass `--no-split`, or set `plan.autoSplit` to `false`, to get the proposed map in chat without creating subtask files. Running `/act-sdlc:plan` again on an already split issue never creates duplicate files.

## Development: /start

`/act-sdlc:start ACT-184`, run inside a repository, takes the next open task tagged with that repository from the local RFC. Approved means Linear is In Progress or later when available, or the local RFC exists. It then:

1. loads only the context that task needs: the Why, the relevant scenarios, the decisions, and the Call Graph nodes it names;
2. implements it, following the Call Graph;
3. runs the task's `Verify:`, then ticks the task in `.act-sdlc/rfc/<KEY>.md`. If the verify fails, nothing is ticked.

**One task per run** by default. `--task 2.2`, `--group 3`, or `--all` do more. Because progress lives in the local checklist, anyone can continue in a new session with `/act-sdlc:start` again.

**Human tasks** aren't coded. `/start` asks whether the task is done and ticks it if so.

**Skills stay yours.** `/start` doesn't replace them.

**Git stays yours.** `/start` never creates or switches branches, and never commits or pushes.

## Testing: /verify

`/act-sdlc:verify ACT-95`, run in each repository once its tasks are ticked, checks that repository's part of the change against the local RFC and records one line per repository in the RFC's **5. Verification** section.

Like `/start`, `/verify` never touches git or Linear. The tests it adds are left uncommitted.

## Reviewing a PR: /review

`/act-sdlc:review` reviews someone's pull request. It reads everything from GitHub and never checks out or edits app code.

The report comes to chat first. Then it asks:
- **Post the review on the PR?** Comment-only, never approve or request changes.
- **Which findings should be saved locally?** Written under `.act-sdlc/review/<owner-repo-n>/`. Never creates Linear issues.

## The RFC in your language

The English RFC lives at `.act-sdlc/rfc/<KEY>.md`. `/act-sdlc:to-spec` also translates it into your default language (`translate.language`) as `.act-sdlc/rfc/<KEY>.<lang>.md`.

```
/act-sdlc:open ACT-95            # your translation
/act-sdlc:open ACT-95 --print    # the same, shown in chat
/act-sdlc:open ACT-95 --en       # the English copy
/act-sdlc:open ACT-95 --linear   # Linear document in the browser, if one exists
```

## One RFC, several repositories

One RFC covers all repos involved. Each **task** starts with its repository: `- [ ] [archix_cms_backend] 1.1 …`. `/act-sdlc:status` shows progress per repository.

## The light path

Issues with a light-path label (`Small Size` by default) get a short proposal, a one-line design, and a Call Graph as numbered steps. Issues that change no observable behavior set `skip_specs` instead of inventing requirements.

## Revising an RFC

To revise, run `/act-sdlc:to-spec ACT-95` again. It starts from the current local RFC, keeps ticked tasks and Verification when possible, and rewrites `.act-sdlc/rfc/<KEY>.md`.

## What exists today and what comes next

| Phase | Today | Next |
| :- | :- | :- |
| Planning | `/act-sdlc:plan` (triage + local split) | – |
| Analysis, Design | `/act-sdlc:to-spec`, `/act-sdlc:translate-issue` | `/prototype` for one unclear logic or UI question |
| Development | `/act-sdlc:start` (one task at a time, ticked locally) | `/handoff` |
| Testing | `/act-sdlc:verify` (scenarios, Call Graph, code review, security review) | – |
| Deployment | Gate read from Linear when provided | – |
| Maintenance | `/act-sdlc:review` (findings → `.act-sdlc/review/`) | `/report-bug` |
