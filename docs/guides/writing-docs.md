# Writing docs

Layout, filename rules, lifecycles, and record templates for `docs/`. The rules themselves (current
truth only, pointers not copies, where a finding goes) live in `AGENTS.md`, "Documentation hygiene";
this guide holds the forms.

## Docs layout

```
docs/
  README.md        the only index: one line per subdirectory and key file
  ARCHITECTURE.md  current system design: components, boundaries, data flow
  HANDOFF.md       guide for writing handoff plans
  adr/             Architecture Decision Records
  design/          design docs / RFCs for proposed work
  guides/          how-to: task steps (setup, release, debug a failure class)
  reference/       lookup facts: config, CLI, API, schema, environment
  runbooks/        operational procedures for alerts and incidents (optional)
  postmortems/     blameless reviews of incidents, escaped defects, and
                   rule or process failures
  research/        external research, spikes, ruled-out hypotheses
  performance/     measurement records
  assets/          images and diagrams referenced by docs
```

`guides/`, `reference/`, `ARCHITECTURE.md` + `adr/` + `design/` map onto the how-to, reference, and
explanation quadrants of the Diátaxis framework; add `tutorials/` only if the project has outside
users who need a learning path. Create a directory when its first document exists; delete empty
ones. Keep `runbooks/` only for services that are operated.

| directory | holds | filename | lifecycle |
|---|---|---|---|
| `ARCHITECTURE.md`, `HANDOFF.md` | current truth | fixed names | living; edit in place, never annotate |
| `guides/`, `reference/`, `runbooks/` (if kept) | current truth | `NNNN-kebab-title.md` | living; edit in place, never annotate |
| `adr/` | one decision, with context and rejected alternatives | `NNNN-kebab-title.md` (zero-padded, never reused) | immutable except the `Status` line; reversed by a new ADR |
| `design/` | a proposal before it is built | `NNNN-kebab-title.md` | living while `Status: Proposed`; when built, move the current truth to `ARCHITECTURE.md`/`reference/`, record the decision in an ADR, and delete the design doc |
| `postmortems/`, `research/`, `performance/` | a dated record | `NNNN-kebab-title.md` | immutable; a redo is a new file |

Every file below `docs/<dir>/` takes the next free `NNNN` of its own directory (highest existing
plus one, zero-padded to four digits). Numbers are never reused, so a gap means a deleted file.

## Records

Dated records (`postmortems/`, `research/`, `performance/`) and ADRs are history by design, so the
"no history" rule in `AGENTS.md` applies to the living documents, not to them. Shared rules:

- Never edit an old record's content. The only permitted edit is a one-line header,
  `Superseded by: <filename>`, so a stale result is findable but never silently rewritten. (ADRs
  edit only their `Status` line.)
- A dated record carries its date in a `Date:` header line, the day the event or measurement
  happened, not the day it was committed. Titles are 3 to 6 words naming the subject and the
  question, not the answer. Good: `0007-parser-throughput-vs-baseline.md`. Bad:
  `0007-results.md`, `0007-parser-is-slow.md`.
- One topic per file. No index files below `docs/README.md`; `ls` is the index.
- A record states what happened or was measured. Interpretation belongs in the decision (ADR) that
  links to it.

**Measurement** (`docs/performance/`)

```markdown
# <title in words>

Date: <YYYY-MM-DD>
Question: <the one thing this measures>
Result: <one sentence with the number and its shape>

## Protocol
- Machine: <hardware, versions, clock/frequency state>
- Code: <this repo revision, and the baseline revision if compared>
- Input: <exact size and configuration, confirmed from a profile or trace>
- Cache/warm state: <cold or warm, how it is controlled>
- Timing: <warmup, repetitions, statistic, operations per sample>
- Timed region: <what is inside; what is explicitly excluded>
- Reference: <exact baseline command, same protocol, same session>

## Data
<the table or raw output>

## Confounds
<anything that differs between the sides, stated next to the number>
```

- A measurement with no Protocol section is not a measurement and is not committed.
- Compare only numbers within one file, or between files whose Protocols match on machine, input,
  cache state, timing, and timed region; otherwise re-measure the reference in the same session and
  say so.
- Adverse results get a file like any other.

**Research** (`docs/research/`)

```markdown
# <title in words>

Date: <YYYY-MM-DD>
Question: <what was being investigated>
Conclusion: <one or two sentences>

## Evidence
<what was read or run, with links to performance files and commits>

## Ruled out
<hypotheses eliminated, and how>

## Consequence
<the decision, rule, or code change this led to, with links>
```

**Postmortem** (`docs/postmortems/`; blameless: systems and decisions, not people)

```markdown
# <title in words>

Date: <YYYY-MM-DD>
Summary: <what happened and the impact, two sentences>
Status: <draft | reviewed | actions complete>
Class: <root-cause class, from AGENTS.md "Self-improvement">
Tags: <space-separated keywords, so `grep` finds a recurrence>
Recurrence of: <earlier postmortem filename, if any>

## Impact
<who or what was affected, for how long, how it was detected>

## Timeline
<timestamped events, one timezone; omit for a process failure with none>

## Root cause
<underlying and contributing causes, each confirmed or hypothesis>

## What went well / badly
<detection, response, and tooling, each as a short list>

## Action items
<each: owner and link; include the regression test and accepted risks>
```

**ADR** (`docs/adr/NNNN-kebab-title.md`)

```markdown
# NNNN: <decision as a short noun phrase>

Status: <proposed | accepted | superseded by NNNN | rejected>
Date: <YYYY-MM-DD>

## Context
<the forces at play and the constraint that forced a choice>

## Decision
<what we will do, as a rule, in one to three sentences>

## Consequences
<what becomes easier, what becomes harder, what is knowingly given up>

## Alternatives considered
<each rejected option and the reason, so it is not re-litigated>
```

## Linter

`python3 scripts/githooks.py check --all` lints `AGENTS.md` and every living doc mechanically,
including that every path, script, and link they name exists. A wrong finding is fixed in the linter
with a self-test case (`self-test`); never reword a correct sentence to appease it.
`python3 scripts/doclint.py` additionally lints `AGENTS.md`, `docs/ARCHITECTURE.md`, and plans
(`--self-test` runs its fixtures), and `python3 scripts/check-architecture-doc.py` checks
`docs/ARCHITECTURE.md` against `docs/guides/architecture-doc-guide.md`. Ignores live in the linters
(`LINT_IGNORE` in `scripts/doclint.py`, `lint_exempt_*` and `secret_allow` in `.githooks/config.toml`),
never as hints inside a document. No document carries a commit hash as provenance: a hash is stale
after the next commit. `GITHOOKS_ALLOW=<check-id>` overrides one check for one commit, for a deliberate reorganisation
only. This guide is exempt from the hygiene lint because it quotes the forbidden phrases.
