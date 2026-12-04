# Guide: Writing a Handoff Plan for Agents

A plan document lets the next agent (or you, after a context reset) continue the work without re-deriving anything. It is a **working state document**, not a diary and not documentation.

Every plan must reference this guide near the top (see template).

---

## 1. Do you need a plan?

A plan costs effort to write and to keep true. Write one when **context loss is a real risk**:

- the work will span more than one session or more than one agent, or
- the remaining work is more than a handful of steps, or
- the state is hard to reconstruct from the repo (experiments, partial results, subtle constraints).

**Skip it** for a quick fix, a one-sitting task, or a pure lookup. A good commit message or a short note in the PR is enough.

**Scale it.** Use the *core* template (section 6) by default and treat every add-on as unnecessary until proven otherwise: include one only if it carries information the next agent would otherwise have to rediscover. An empty or filler section is worse than a missing one. For a short handoff, Summary + Next move + Exit criteria is enough; drop Open questions if there are none.

**Not sure what the next step is?** Use the *exploration variant* (end of section 6) instead of a normal Next move.

---

## 2. Principles

1. **Top-down reading order.** Summary, then next move, then everything else. A reader who stops after 30 seconds must still know where things stand and what to do.
2. **One next move, with an escape hatch.** Exactly one concrete next action, not a menu. Add a short *Reconsider if* note naming the assumption that, if false, makes this move wrong. Alternatives go under Open questions.
3. **Facts vs. beliefs.** Mark what is verified (with evidence) separately from what is hypothesized.
4. **Point, don't copy.** Reference files, commits, commands, and issues. Don't paste code, logs, or docs that exist elsewhere.
5. **Current state only.** The plan describes where things are *now*. History lives in version control. Rewrite sections when they go stale; don't append layers.
6. **Small and checkable.** Each increment and exit criterion can be verified by someone else (a command, a file, a number, a named reviewer).
7. **Short.** Target 1–2 screens for the top half. If the plan grows past ~200 lines, split details into linked files.

---

## 3. What goes in, what stays out

**Goes in**

- Goal, scope, and explicit non-goals
- Current state in a few lines
- The next move with its starting point (file, command, test, or document)
- Exit criteria and, when useful, ordered increments with verification
- Completed work, with evidence
- Decisions and the *reason* (one line each)
- Open questions, risks, blockers, each with an owner and a fallback
- Constraints the next agent could violate by accident (compat, budget, areas not to touch)
- Pointers: key files, entry points, how to build/test/run, related plans or issues

**Must NOT go in**

- **Narrative history** ("first I tried X, then Y..."). Keep only dead ends the next agent might retry, under *Rejected approaches*.
- **Pasted code, diffs, stack traces, or long logs.** Link instead.
- **Duplicates of what the repo already says** (API docs, README, code comments).
- **Unverified claims presented as fact.** Label them `[hypothesis]`.
- **Secrets, tokens, credentials, personal data.**
- **Vague to-dos** ("clean up", "look into X") with no criterion or location.
- **Speculative roadmaps** beyond the next few increments.
- **Stale status.** A wrong plan is worse than none.
- **Chat or filler** (apologies, praise, "as discussed").

---

## 4. Maintenance rules

- Update the plan **when state changes**, not at the end. If the session ended right now, the plan should already be correct.
- After finishing an increment: move it to Done with evidence, then rewrite *Summary* and *Next move*.
- Prefer editing in place over appending. Delete resolved questions.
- Record the version the plan was last verified against (commit, branch, dataset version, environment), so the reader can tell if the world has moved.
- Run the handoff checklist before handing over.
- Context fills up: when you are running low, stop and update the plan *before* doing more work. A stale plan costs the next agent a whole session; an update costs a few lines.
- A plan has one owner at a time (the `Last updated by` field); on handoff the next agent takes over. Parallel work streams get their own plan, or their own owner per section, so two agents never edit the same Next move. With an orchestrator and sub-agents, the orchestrator owns the master plan; each worker gets a short task brief (goal, Next move, exit criteria, link to the master) and reports back results and open questions, which the orchestrator merges into the master.
- If a plan has been `in progress` across several sessions with no exit criterion closer to met, or you re-read it and it no longer matches reality, set `needs-replan`. Re-read a long-lived plan end to end at the start of each new session, not just the top.

**Status values**

| Status | Use when |
|--------|----------|
| `not started` | Plan exists, no work yet |
| `in progress` | Work is moving and the plan is valid |
| `blocked` | Cannot proceed until something outside the agent's control changes (name it) |
| `needs-replan` | The goal, constraints, or key assumptions changed enough that the structure no longer fits. Say what changed in Summary, and replan before doing more work |
| `done` / `abandoned` / `superseded by <link>` | End states (section 5) |

---

## 5. Definition of "plan is done"

A plan is done when its **exit criteria are met and verified**, and the plan itself has been closed out. "I ran out of things to do" or "the last increment is checked off" is not enough.

**Write the exit criteria when you first create the plan, before any work begins** (not merely near the top of the document; their position in the file is separate). Phrase them as observable conditions that someone else can check:

- Behavior: "test suite green, including the new `foo_*` tests"
- Performance: "benchmark X within 5% of baseline, measured with `<command>`"
- Integration: "merged to the main branch, CI green, no open review comments"
- Scope: "old module removed, no remaining references (search for `old_name` is empty)"
- Non-code work: "analysis reproduces from `<script/notebook>`; reviewer `<name>` signed off"

Weak criteria to avoid: "works well", "cleaned up", "mostly finished", anything only the author can judge.

**Feasibility unknown?** Don't invent metrics. Mark the criteria `[provisional]`, make the first increment the discovery that firms them up, and replace them once, with a one-line note, when it is done. For research or exploration, the criterion can be the answer you need ("decide between A and B, with findings written up and reviewed by `<name>`").

**Qualitative work** (design, writing, research) has no test suite. Use an artifact plus an explicit acceptance statement or a named reviewer's sign-off. A written criterion ("covers cases X, Y, Z; reviewer approved") is fine; a made-up number is not.

**A plan ends in exactly one of these states:**

| State | Meaning | What to do |
|-------|---------|------------|
| `done` | All exit criteria met, with evidence | Close out (below) |
| `abandoned` | Stopped on purpose; goal no longer wanted or not feasible | One line on why, plus what was learned that matters |
| `superseded` | Replaced by another plan | Link to the new plan; stop updating this one |

**Closing out a done plan:**

1. Verify every exit criterion and record the evidence.
2. Set Status to `done` and write the final Summary: what was delivered, in 2–3 lines.
3. Move leftover work out: file each item as an issue or a new plan and link it. No unowned to-dos stay in a done plan.
4. Resolve or transfer every open question and risk.
5. Archive or delete the file per the repo's convention. Never leave a done plan looking active.

**Partial completion is not done.** If the goal is met but follow-ups remain, the plan is done and the follow-ups are new work. If the goal is not met, the plan stays `in progress`, `blocked`, or `needs-replan`, with an accurate Next move.

**Valuable subset, then stop.** If a useful part was delivered and the rest is deliberately dropped, either (a) amend the exit criteria on purpose, note why in one line, and close as `done`, or (b) close as `abandoned` and list what *was* delivered. Don't quietly mark it `done` against criteria that were never met.

---

## 6. Template

Copy from below into `PLAN.md` (or `plans/<topic>.md`). **Core sections are required. Add-ons are optional; include one only if it earns its place.**

The commands in examples are placeholders; use whatever verification fits your environment (tests, a script, a query, a checklist, a named reviewer).

### Core template

```markdown
# Plan: <short title>

> Follows `docs/HANDOFF.md`.

- **Status:** <not started | in progress | blocked | needs-replan | done | abandoned | superseded by <link>>
- **Last updated:** <date> by <agent/person>
- **Verified against:** <commit/branch, dataset version, or environment state>
- **Goal in one line:** <what the whole task achieves>

## Summary
<3–5 lines. Where things stand right now, what works, what doesn't,
and the single biggest risk or blocker. No history.>

## Next move
**Do this next:** <one concrete action>

- Start at: `<file/path>` / `<command>` / `<test or document>`
- Done when: <observable criterion>
- Watch out for: <the trap most likely to bite here>
- Reconsider if: <the assumption that, if false, makes this move wrong>
- Stop if: <optional; effort or cost limit, e.g. "more than 2 hours" or "needs a new dependency">

## Exit criteria
The plan is done when ALL of these hold. Fill these in when the plan is created,
before work begins; change them later only deliberately and note why.

- [ ] <observable condition, with the check that verifies it>
- [ ] <observable condition>
- [ ] Leftover work moved to issues/new plans; no unowned todos remain

## Open questions and risks
| Item | Type | How to resolve | Owner / fallback | Blocks |
|------|------|----------------|------------------|--------|
| <question> | question / risk / blocker | <experiment, person, doc> | <who>; if no answer by <when>, <default action> | <increment/step> |

Unverified beliefs: mark inline as `[hypothesis]`.
If the owner is a human or another agent who may not respond, the fallback must be something you can do alone. If even the fallback fails, set the plan to `blocked` and name who must unblock it.
```

### Add-on sections (include when relevant)

```markdown
## Scope and constraints
- **In scope:** <...>
- **Non-goals:** <...>
- **Constraints:** <compat, budget, API stability, areas not to touch>

## Increments
Ordered; each small enough to finish and verify on its own. Use when there are
more than ~3 steps. Leave work in "Later" until it is actually next; don't
break it down speculatively.

| # | Increment | Status | Verify with |
|---|-----------|--------|-------------|
| 1 | <what> | done | `<check>` / commit `<sha>` |
| 2 | <what> | in progress | `<check>` |
| 3 | <what> | todo | `<check>` |

Later (not yet broken down): <one line>

## Done
Evidence, not prose: a commit, test, measurement, artifact, or named reviewer's sign-off.
- <Item> — commit/PR/artifact `<ref>`; verified by `<check>` (<result>)

## Decisions
- <Decision> — because <reason>. (Revisit if <condition>.)

## Rejected approaches
Only what the next agent might be tempted to retry. Minimum: what was tried,
what failed, and why a retry is unlikely to work. If the failure was subtle,
add what to look for, and link the evidence instead of pasting it.
- <Approach> — <what happened>; <why not to retry>. Evidence: <link/path>

## How to work in this area
- **Build / test / run:** `<commands>`
- **Key files:** `<path>` (<role>)
- **Related:** <issues, other plans, docs>

## Handoff checklist (scan; don't fill every box)
- [ ] Summary and Next move match the current state
- [ ] Done items have evidence; "Verified against" is current
- [ ] Working state is stated (clean / uncommitted changes in `<paths>`)
- [ ] No pasted logs or code, stale items, or secrets; hypotheses are labeled
- [ ] Checks the repo provides for plans (linter, CI) pass, and any waiver has a reason
- [ ] Plan re-read end to end after those pass; they don't judge accuracy or whether the Next move is right

## Closing checklist (only when ending the plan)
- [ ] Exit criteria verified with evidence (or amended on purpose, with a reason)
- [ ] Status and final Summary set; follow-ups filed; open questions resolved or transferred; file archived
- [ ] Checks the repo provides for plans (linter, CI) pass, and any waiver has a reason
- [ ] Plan re-read end to end after those pass; they don't judge accuracy or whether the Next move is right
```

### Exploration variant

Use when the right next step is not yet knowable (debugging an unknown cause, a research spike, an open design question). Replace *Next move* with the block below. Exit criteria then describe the *decision or answer you need*, not a finished deliverable.

```markdown
## Current question
<The one question this exploration must answer.>

- **Hypotheses:** `[hypothesis]` A: <...> / B: <...>
- **Cheapest experiment that tells them apart:** <what to run or check, and what result favors each>
- **What would change my mind:** <observation that kills the leading hypothesis>
- **Time-box:** <budget, e.g. "2 hours" or "3 experiments"; when spent, record findings and either narrow the question or switch to the core template>
- **Start at:** `<file/command>`
```

Once the question is answered, convert the plan to the core template and delete the exploration block.

---

## 7. Short filled example (for calibration)

```markdown
## Summary
Parser rewrite is 2 of 4 increments done. Tokenizer and AST types are
merged and tested. Expression parsing is half done; operator precedence
is wrong for unary minus. Main risk: error-message format must stay
compatible with the CLI snapshot tests.

## Next move
**Do this next:** fix unary-minus precedence in `parse_expr`.
- Start at: `src/parser/expr.rs`, failing test `unary_minus_binds_tighter`
- Done when: `cargo test parser::expr` is green and snapshot tests unchanged
- Watch out for: don't reorder the precedence table; other tests assume its layout
- Reconsider if: the snapshot tests turn out to encode the old (wrong) precedence; then ask the owner before changing them
```

Note what it leaves out: no account of how the bug was found, no code, no log excerpt.
