---
name: start
description: Development phase. Take the next open task for the current repo from the issue's approved local RFC under .act-sdlc/rfc/, implement it following the RFC's Call Graph, run its Verify step, and tick it in the local RFC checklist. One task per run by default. Never touches git branches or commits. Never writes to Linear. Use for /act-sdlc:start, "start ACT-184", "work on the next task", "implement task 2.2 of ACT-95", or when /act-sdlc:status says the next step is start.
argument-hint: <ISSUE-KEY | linear issue URL> [--task X.Y | --group N | --all] [--repo <name>] [--force]
allowed-tools: Bash Read Write Edit Glob Grep Agent Skill mcp__claude_ai_Linear__get_issue mcp__claude_ai_Linear__get_document mcp__claude_ai_Linear__list_issues mcp__linear__get_issue mcp__linear__get_document mcp__linear__list_issues
---

# Implement the next RFC task

Arguments: `$ARGUMENTS`

This is phase 4 (Development) in `${CLAUDE_PLUGIN_ROOT}/docs/lifecycle.md`. `/start` organizes the work; it doesn't own it. Any other skill can still be used while implementing.

Hard rules:
- **Git belongs to the developer.** Never create, switch, or delete branches. Never stage, commit, stash, push, or reset. Work in whatever branch and working tree you find.
- **Only one thing is written:** a checkbox tick in `.act-sdlc/rfc/<KEY>.md`, through `rfc.mjs tick … --apply`. Never write to Linear.
- **One task per run by default.**

Shorthand: `RFC` = `node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs"`.

## 1. Read the issue and its local RFC

1. Resolve the key from the argument. A URL contains it in `/issue/<KEY>/`. Uppercase it.
2. Ensure the workspace exists; if needed run `node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" init`.
3. Optionally read the Linear issue with `get_issue` for status/title (read-only). Check local umbrella first:
   - If `.act-sdlc/plans/<KEY>/` has subtask files, it's an umbrella. Don't start the parent. Run `/act-sdlc:status <KEY>` and point to the next ready local subtask.
4. Load the local RFC at `.act-sdlc/rfc/<KEY>.md` (resolve path via `workspaceDir()` / `rfc.mjs`).
   - **No local RFC:** if Linear has an `RFC:` document, you may seed once with `rfc.mjs sync <KEY>` from that content. Otherwise stop and suggest `/act-sdlc:to-spec <KEY>`.
5. **Approval check.** Prefer Linear status `In Progress`, `Ready to be Released`, or `Done/Released` when Linear is available. If Linear is unavailable, proceed when the local RFC exists and say approval is assumed out-of-band. `--force` skips the Linear status check; mention that it was skipped.

## 2. Pick the task

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs" tasks <path-to-.act-sdlc/rfc/KEY.md> --repo <repo> --json
```

- `<repo>` is `.`, meaning the current git repository's folder name, unless the user passed `--repo`. If it fails because this isn't a git repository, ask which repo tag to use.
- **Default:** the `next` task, the first open task for this repo in document order.
- **`--task X.Y`:** that task. If it's already ticked, say so and stop.
- **`--group N`:** the open tasks in the group whose heading starts with `N.`, in order.
- **`--all`:** every open task for this repo, in order.
- **No open tasks for this repo:** run `rfc.mjs tasks` without `--repo`. List the repos that still have open tasks, and stop.

## 3. Load context for this task only

From the RFC, gather only what this task needs:
- the Proposal's **Why**, in one or two lines;
- the requirement scenarios the task implements or affects;
- the Design **Decisions** that constrain it;
- the **Call Graph** nodes the task names, with their name, kind, needs, failure handling, and the **Tests:** line.

Treat tasks that are already ticked as done work. Read the code they produced in this repo before writing new code.

## 4. Classify the task

- **Human task:** an interview, a review or sign-off with people, getting access, an outside confirmation, or a decision by a person. Nothing to code.
  1. Ask the developer whether it's done, and for a short note or link as evidence.
  2. **Done:** tick it (step 7). Mention the evidence in the report; don't write it into Linear.
  3. **Not done:** report it as waiting. Then offer the next open task that doesn't depend on it. Tasks later in the same group usually do depend on it.
- **Code task:** continue.

## 5. Implement

- **Follow the Call Graph.** Use the function and type names it gives. Keep the happy path in the main body and failure handling in one place, as the node table says. Parse untrusted input only at boundary nodes. Write tests the way the **Tests:** line says, by swapping dependencies rather than reshaping the graph.
- **Skills.** Run `node "${CLAUDE_PLUGIN_ROOT}/scripts/config.mjs" get start.skills`. If it lists skills, invoke each one with the Skill tool for this task, in the listed order. Implementation skills such as `pstack:tdd` shape the work; review skills such as `code-review` run on the result before verifying. Other skills still trigger on their own, and the developer can invoke any skill at any time.
- **Divergence.** If the task can't be done as the RFC describes, stop before going further. Explain the mismatch. The fix is to update the RFC with `/act-sdlc:to-spec <KEY>`, not to drift silently.
- **Who to ask.** When you stop on a divergence or a question the RFC doesn't answer, name the people from the **Ask** column of the affected nodes, plus anyone relevant in **Context & people**. If a node has no Ask entry, run `node "${CLAUDE_PLUGIN_ROOT}/scripts/who.mjs" <file>:<symbol>` and name the top contributor and the date of their last change, never their email.
- **Scope.** Stay inside this task. Note follow-up ideas in the report; don't build them.

## 6. Verify

Run exactly what the task's `Verify:` says: the named tests, command, or observable behavior. Show the result.

- **Passes:** go to step 7.
- **Fails:** don't tick. Report what failed and what was tried, then stop.

## 7. Tick it in the local RFC

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/rfc.mjs" tick <task id> <path-to-.act-sdlc/rfc/KEY.md> --apply
```

- It prints the patch JSON; `applied` is the file path when written.
- `already: true` means it was already ticked. Skip further work for that task.
- If it errors because the line isn't unique or wasn't found, tell the user to tick it by hand in the local RFC file.
- Never call Linear `save_document`.

## 8. Continue or stop

- **Default (one task):** stop.
- **`--group N`:** move to the group's next open task, and repeat steps 3 to 7. Stop at the first failure, divergence, or unfinished human task.
- **`--all`:** handle each open task with a fresh subagent through the Agent tool, one at a time, in order.
  - Give the subagent: the task, its context from step 3, the repo path, the `start.skills` list, and these hard rules (no git actions, no Linear writes).
  - The subagent implements and verifies, then reports pass or fail.
  - This main thread does the tick (step 7) after each pass, and stops at the first failure.
  - Human tasks still come back to the developer (step 4).

## 9. Report

- The task id and title, and whether it was done, is waiting (human task), failed verify, or stopped on divergence. When stopped, say who to ask, from the Ask column.
- The files changed, and the verify result.
- Whether it was ticked in the local RFC.
- The current branch, plus a reminder that **changes are uncommitted** and git is up to the developer.
- Progress for this repo: run `rfc.mjs tasks <local-rfc> --repo <repo>` and show its output.
- The next step: `/act-sdlc:start <KEY>` for the next task. If this repo is done, name the repos with open tasks. If every task is done, say so: Testing comes next, and `/act-sdlc:status <KEY>` shows it.
