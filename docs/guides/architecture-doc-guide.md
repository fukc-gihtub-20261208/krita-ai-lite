# Guide: Writing `docs/ARCHITECTURE.md` From Code

You are asked to read a large code base and produce a comprehensive `docs/ARCHITECTURE.md`. This guide defines your method, your evidence rules, and the document template. Follow it closely.

---

## 1. Prime directive: trust code, not prose

The code is the only source of truth. Everything else is a *claim to be verified*.

- **Do not trust**: READMEs, existing `docs/`, comments, docstrings, commit messages, TODOs, variable/function names that imply behavior, issue links, or stale diagrams.
- **Do trust**: what the code actually does: type definitions, function bodies, call sites, build files, config that is actually loaded, tests (as evidence of *intended* behavior; as evidence of *exercised* behavior only if they actually run: check for ignored, skipped, feature-gated, or never-invoked-by-CI tests before saying a path is tested), and generated artifacts only if you can trace their generator.
- **Prose may be used as a lead**, never as a source. If a README says "module X handles auth", open X and confirm it. State only what you confirmed.
- **When prose and code disagree**, document the code's behavior. Add a short entry to the "Discrepancies" section (see template) noting the prose claim and what the code does instead.
- **Names lie.** A function called `validate` that only logs is not a validator. Read bodies before describing behavior. This includes test files and test names (say what a test covers only if you opened it; a file called `test_source_tree.py` tells you nothing about what it asserts), docstrings, and file names such as `*.bak` or `legacy_*` (do not call something "historical" or "deprecated" because of its name).
- **Dead code is not architecture.** Verify something is reachable (called, registered, exported, wired into build) before documenting it as part of the system. If it's unreachable, list it under "Dead or Unwired Code".

## 2. Evidence rules

Every non-trivial claim in the document must be traceable to code.

1. **Reference files by full repo-relative path**, in backticks: `src/net/server.rs`. Reference symbols by name where useful: `src/net/server.rs` (`Server::accept_loop`). Path hygiene is strict:
   - Every path is written out in full from the repo root, every time. No bare file names (`server.rs`), no "relative to the component's directory" shorthand, no `../`.
   - **No brace expansion** (`src/{a,b}.rs`) and **no globs standing in for files** (`src/*.h`). They cannot be searched for or checked. Write each file out, or reference the directory (`src/net/`) when you mean the directory as a whole.
   - Directories end in `/`; files do not.
   - **Every path goes in backticks, without exception.** A path in plain prose (`ui/dist`, config.yaml, scripts/build_tui.py written without backticks) cannot be checked, and the checker treats it as an error. Removing backticks, or replacing a real path with a vague description ("a session JSON under the state directory", "the user-level skills dir", "the gitignored session-logs directory"), to avoid a check is a violation, not a fix. Name the real path in backticks. If it is generated or gitignored, say so on the same line; if you cannot name it, say that and tag the claim `(unverified)`.
   - Paths and file names that appear in a diagram follow the same rules (see the Writing style section on diagrams).
2. **Never use line numbers**, line ranges, or permalinks to specific lines. They rot immediately. Path + symbol name is the stable reference.
3. **Never reference a path you haven't opened or listed.** Verify every path exists before writing it down. Verify every symbol exists by searching for it.
4. **Mark confidence explicitly, at the claim,** when you cannot fully verify. A tag belongs in the sentence it qualifies; collecting tags in the coverage section does not replace putting them in place, and the coverage section must never say "marked in place" unless they are:
   - Unmarked statement = you read the relevant code and confirmed it.
   - `(inferred)` = follows from structure/types but you did not trace the full path.
   - `(unverified)` = you saw a pointer to it (config, string, comment) but did not find the implementing code.

   Tag discipline:
   - One tag per claim, placed right after the sentence or clause it qualifies ("... starts the server (inferred)."). Never stack tags (`(unverified) (inferred)`), never nest one inside another parenthetical, and never wrap a whole explanation in a tag.
   - A claim you went on to check carries no tag. A tag next to "confirmed" or "verified" is a contradiction: either you verified it (drop the tag) or you did not (drop "confirmed").
   - Prefer finding out over tagging. A tag is for what you could not establish in reasonable effort, not for what you did not get around to reading.
5. **Do not speculate about intent or history** ("this was probably added to..."). Describe what is, not why it might have been. Document a "why" only if the code itself makes it explicit (e.g., an enforced invariant, an assertion with message, a test that encodes it), and cite that file.
6. **Don't paste large code blocks.** Short snippets (under ~10 lines) are fine when a signature or shape is the point. Otherwise describe and reference.
7. **Prefer precise, falsifiable statements.** "`Scheduler` pulls tasks from `queue::Inbox` and dispatches them to worker threads in `workers/pool.rs`" beats "The scheduler manages task execution."

## 3. Process

Work in passes. Do not start writing the final document until Pass 3.

### Pass 0: Orient
- List the repo tree to a useful depth. Identify languages, build systems, workspace/package structure, and top-level directories.
- Read build and manifest files (`Cargo.toml`, `package.json`, `pyproject.toml`, `CMakeLists.txt`, `Makefile`, `go.mod`, `BUILD`, CI config, Dockerfiles). These reveal real module boundaries, dependencies, features/flags, and binaries produced.
- Identify what is **generated**, **vendored**, or **third-party**. Note it and exclude it from analysis except for how it's produced and consumed.

### Pass 1: Find the skeleton
- Locate every **entry point**: `main` functions, binaries, CLI commands, servers, exported library APIs, plugin hooks, scheduled jobs, test harnesses.
- From each entry point, trace the control flow outward to establish the major components and the order they are initialized.
- Identify the **dependency graph** between modules/packages from actual imports, not directory layout.

### Pass 2: Go deep, component by component
For each component, read enough to answer the questions in the "Component template" below. Follow the data: where is it created, transformed, stored, sent, destroyed?

Useful tactics:
- Search for definitions and all usages of core types to see who owns and who consumes them.
- Follow error paths, not just happy paths.
- Read tests to find behaviors and edge cases, but confirm against implementation.
- Check feature flags, `cfg`/conditional compilation, environment variables, and config loading to find which behavior is actually active.
- Look for global/shared state, singletons, registries, and caches. These are architecture.
- Look at concurrency: threads, async runtimes, locks, channels, queues, streams, GPU/accelerator streams.
- Look at the boundaries: FFI, RPC, network protocols, file formats, databases, IPC, plugin interfaces.

### Pass 3: Synthesize and write
- Write the document using the template below, **in chunks** (see "Writing in chunks" next).
- Then run the checker `scripts/check-architecture-doc.py` (see "The checker" below) and the **verification checklist** (Section 7) against the file on disk.

#### Writing in chunks (mandatory)

Never emit the whole document in one tool call. A single huge write is the most common way to lose content to truncation, to drift in terminology, and to skip verification. Each individual write or append carries **at most about 25 KB** of text (aim for 15-22 KB to leave margin; count bytes, not characters, if the text is not ASCII).

1. **Plan the chunks first**, in your scratch notes (not in the deliverable): list each chunk and the template sections or components it will contain. Typical shape: chunk 1 = header, Overview, Repository Layout, System Architecture; then Entry Points and Lifecycle; then Components in groups of two to four, sized to the limit; then Data Model, Control and Data Flow, Concurrency; then External Interfaces, Configuration, Build/Test/Release; then Cross-Cutting, Notable Characteristics, Dead Code, Discrepancies, Scope and Coverage; then appendices.
2. **Chunk 1 creates the file; every later chunk appends.** Do not resend earlier content. Do not rewrite the file to add a section. If your tools have no append operation, append with the shell (for example `cat >> docs/ARCHITECTURE.md <<'EOF'`, using a quoted delimiter so nothing is expanded), or write each chunk to a scratch file outside the repo and concatenate them into `docs/ARCHITECTURE.md` in order, then delete the scratch files.
3. **Break only at a heading boundary.** Never end a chunk mid-table, mid-list, or inside a code or Mermaid fence. If one section (for example a very large component) exceeds the limit, split it at a subsection boundary.
4. **Verify each chunk right after writing it** by running the checker on just that chunk (see "The checker" below). Note the file's line count before appending; after the append run `python3 scripts/check-architecture-doc.py docs/ARCHITECTURE.md --partial --from-line <first line of the chunk>`. Fix every error with a targeted edit of that spot, not a rewrite, and read every warning.
5. **Keep a running term list** (the canonical name of each component and concept, exactly as it appears in code) in your scratch notes, and consult it before each chunk so the same thing is never called three different names.
6. **Cross-reference by heading title, not by section number** ("see Concurrency and Execution Model"). Numbers are easy to get wrong when sections are written in separate chunks, and they go stale when sections are added.
7. **After the last chunk, re-read the file from disk** in pieces and run the checker on the whole document (no `--partial`) and the checklist in Section 7. Do not trust your memory of what you wrote. Repair problems with targeted edits.
8. **Watch overall density.** The goal is an accurate map, not an inventory of every symbol. If the document is growing far beyond what a new engineer could read in an hour or two, cut volume using the density rules in the Writing style and exclusions sections rather than adding more chunks.

### The checker

`scripts/check-architecture-doc.py` automates the mechanical rules. It needs only Python 3 and, for the full set of checks, a git checkout. Run it from inside the repository (it finds the repo root itself; `--root DIR` overrides).

- **Per chunk:** `python3 scripts/check-architecture-doc.py docs/ARCHITECTURE.md --partial --from-line N`. `--partial` skips the whole-document checks that cannot pass yet (missing sections, tag cross-checks, directory coverage); `--from-line N` limits the report to the new chunk.
- **Whole document:** `python3 scripts/check-architecture-doc.py docs/ARCHITECTURE.md`. The exit status must be 0 before you finish.
- **Errors** are mechanical certainties (a path or symbol that does not exist, a path written outside backticks, stacked tags, brace expansion, a glob standing for files, a bare file name, a line reference, an absolute path, an unclosed fence, a placeholder, a secret-like string, a missing template section, an unlabeled generated path, an oversize chunk, tags claimed but absent). Fix every one.
- **Warnings** are heuristics (maturity or editorial wording, recommendations, speculation, history, design critique, method narration, measured figures, version numbers, derived counts, issue or ADR ids, repeated lines, large code blocks, indented code blocks, directories written without a trailing slash, file names or identifiers outside backticks, private symbols or oversized lists under Public surface and Tests, oversized components, grouped or duplicated Appendix B entries, discrepancy rows that are not discrepancies). Read each one and either fix it or confirm from the code that it is legitimate. Do not silence a warning by rewording it into something equally unsupported.
- **Generated or gitignored paths** (build output, local fixtures) are accepted only if the same line or paragraph says they are generated or untracked and what produces them. Do not use `--allow-missing` to avoid writing that label. Do not satisfy the checker by deleting backticks or blurring a path; that removes the check, not the problem.
- **Limits:** the checker confirms that what the document points at exists and that it follows this guide's format and exclusion rules. It cannot tell whether a claim is true. A clean run is necessary, not sufficient: the checklist items below about reading the code, dead code, entry points, configuration, and diagrams still need you.

### Evidence ledger and scratch notes
Long investigations outrun working memory, and your context may be truncated or compacted before you write. So as you finish each component in Pass 2, **append to a scratch notes file on disk** (outside the repository, for example in a temp directory, so it can never be committed or mistaken for documentation): the component's responsibility, the files and symbols you confirmed, its dependencies and callers, error and concurrency behavior, and anything you are unsure of. Pass 3 then writes from these notes and re-opens code to verify, rather than from recollection. Delete the scratch directory when finished, and make sure no scratch file was ever created under the repo or `docs/`.

### Coverage tracking
Keep a scratch list (not part of the deliverable) of every top-level directory and significant package, marked *covered*, *skimmed*, or *skipped (reason)*. The final document's "Scope and Coverage" section must reflect this honestly.

## 4. Writing style

- **Audience**: an engineer new to the repo who needs an accurate mental model within an hour, and a maintainer who needs a reliable map.
- **Order**: top-down. Big picture first, then each part in increasing detail.
- **Voice**: plain, declarative, present tense. No marketing language, no hedging filler.
- **Define terms** the first time they appear, using the code's own vocabulary. Keep terminology consistent. Use the identifiers that appear in code.
- **Use tables** for inventories (components, entry points, config keys, env vars). **Use diagrams** for structure and flow, always in a fenced block (```` ```mermaid ```` or ```` ```text ````), never an indented block, so the checker can verify the paths in it. Every box in a diagram must correspond to something real in the code, every file named in it must exist (full repo-relative path), and the surrounding text must name the files.
- **Be exhaustive about structure, selective about detail.** Every significant component gets at least a short entry; only the load-bearing ones get deep treatment.
- **Trace the default path first.** The path a user actually takes by default (the shipped entry point, the code that runs when the console command is invoked) gets the full trace in "Control and Data Flow". Secondary, native, legacy-looking, test-only, or dead paths come after it and are labeled as such. Do not describe a path in detail as if it were the main flow when your own Entry Points and Dead Code sections say it is not reached in production.
- **Be consistent across sections.** Statements about reachability, defaults, and ownership (what the entry point starts, what is test-only, what is dead, who owns a lifecycle) must agree in Entry Points, Components, Control and Data Flow, Notable Characteristics, and Dead Code. After the last chunk, do a reconciliation pass: search the document for each such claim and make every mention agree, then proofread for typos and wrong words (for example "memory" written where "model" is meant).
- **Say what is NOT there** when it matters (e.g., "There is no retry logic in the client; failures propagate to the caller").
- **Density rules** (these keep a large code base from producing an unreadable inventory):
  - "Public surface" lists the handful of types and entry functions a reader must know to understand the component, ideally at most about eight, each with a clause saying what it is. It is not a dump of every exported name or method, and it never lists private symbols (leading underscore, not exported): those are internals, not a surface.
  - "Tests" names the test directory (full path, ending in `/`) plus a few representative files, each written out in full, and what they cover. It does not enumerate every test file.
  - Constants, limits, and defaults are listed where they change behavior a maintainer cares about (and in the Configuration table), not for every `const` in the code.
  - Say each fact once, in its home section, and link to it by heading title elsewhere. Do not repeat the same list in Overview, Components, Notable Characteristics, and the appendices.
  - Record each dependency edge once. "Depends on" lists what the component imports; "Used by" names only callers that are not obvious from the other components' "Depends on" lines (entry points, plugins, tests of consequence). Do not enumerate every caller and every dependency on both sides.
  - A component is one responsibility. If a "component" bundles unrelated modules (for example hardware detection, model download, benchmarking, metrics, and a hybrid-agent mode under one heading), split it by responsibility. As a size guide, a component subsection is about 1.5-3 KB with "Behavior" at most about ten lines; the checker warns above 6 KB.
  - Describe only what you read. A one-line description in an index or glossary is only allowed for a file or term whose code you opened; do not describe files from their names.
- No TODO lists, recommendations, or refactoring advice. This is a description of the system as it is. Observations about risk go only in "Notable Characteristics".

## 5. What must NOT go into `docs/ARCHITECTURE.md`

The document is a durable, verified description of the system's structure and behavior. Keep out anything that is not that. If you are unsure whether something belongs, apply this test: *Is it a verified fact about how the code is structured or behaves, which will stay true until the code changes?* If not, leave it out.

**Unverified or prose-derived content**
- Claims copied or paraphrased from READMEs, comments, docstrings, wikis, issues, PRs, or commit messages that you did not confirm in code.
- Behavior inferred from a function or module name alone.
- Anything you "know" about the framework, library, or domain from general knowledge but did not see implemented here.

**Fragile references**
- Line numbers, line ranges, or permalinks to specific lines or commits. The document carries no commit hash, date, or working-tree note: they are false after the next commit, including the one that adds the document.
- Paths or symbols you did not verify exist.
- Absolute or machine-specific paths (`/home/...`, `C:\...`). Use repo-relative paths only.

**Opinions and prescriptions**
- Recommendations, refactoring suggestions, "should", "ought to", or "ideally".
- Quality judgments ("clean", "elegant", "messy", "legacy", "poorly designed").
- Bug reports, security findings, or vulnerability write-ups. If you notice one, report it separately to the requester, not in the architecture document. Neutral invariants and sharp edges belong in "Notable Characteristics", stated as facts without a verdict.

**Speculation and history**
- Guesses about intent, motivation, or why something was built ("probably", "presumably", "likely added to...").
- Project history, authorship, blame, or who owns what, unless it is encoded in the repo (e.g., a `CODEOWNERS` file, and then only if relevant).
- Roadmaps, future plans, planned features, or TODO/FIXME lists, even if they appear in the code.

**Volatile or duplicated detail**
- Large code listings, whole function bodies, or copied config files. Short signature-level snippets only.
- Exhaustive per-function API documentation or line-by-line walkthroughs. That belongs in code docs, not here.
- Counts and statistics that go stale quickly (lines of code, number of files, test counts, benchmark numbers, version lists), unless they are enforced constants in code.
- Dependency version pins copied from lock files. Name the dependency and its role; point to the manifest.
- Content duplicated from another file that is itself the source of truth (generated API docs, schemas, protocol definitions). Reference it instead.

**Out-of-scope material**
- Tutorials, getting-started guides, installation steps, usage examples, or how-to instructions.
- Contributor guidelines, coding style rules, or process documentation.
- Marketing language, feature lists written as selling points, or comparisons with other projects.
- Descriptions of generated, vendored, or third-party code internals. Document how it is produced, included, and consumed, not what it contains.

**Characterizations and references borrowed from prose**
- Maturity or status labels you did not establish from code ("fully implemented", "primary platform", "production-ready", "legacy", "experimental"). State what exists and what is missing, concretely.
- Figurative or editorial wording lifted from comments or docs ("a bet", "deliberately", "by design", "the hard part"). If the code enforces it, say what the code does; otherwise omit it.
- Issue, ticket, PR, ADR, roadmap, or milestone identifiers (`#39`, `ADR 0010`, `P1-21`, gate codenames from docs) used as justification or provenance. The only place such identifiers may appear is a row of the Discrepancies table, as the *source of a prose claim*. Derive provenance (for example "third-party") from the code and manifests.
- Performance, throughput, latency, accuracy, or acceptance-rate figures copied from docs. Measured results are not architecture; a threshold that code enforces is.
- Container image tags, toolchain or dependency version numbers, and the project's own version number, except a minimum that a build file enforces and that changes what a reader must do.
- Counts you derived by tallying ("the registry holds 23 built-in specs", "12 subcommands"). They go stale on the next commit. A count enforced as a constant in code may be stated, naming the constant.
- Design critique worded as description: "duplicating the manager's orchestration", "a private backend endpoint", "side-effectful import", "historical snapshots". State the structural fact instead (which two places do the same thing, and which files), without the verdict, or drop it.

**Sensitive content**
- Secrets, credentials, tokens, API keys, private keys, or internal-only hostnames and URLs that appear in the repo. If you find one, do not reproduce it; mention only its existence and location (e.g., "a hard-coded credential exists in `path/to/file`") to the requester separately.
- Personal data (names, emails) pulled from commit history, comments, or fixtures.

**Process residue**
- Your scratch notes, coverage tracking lists, search logs, or reasoning about how you reached a conclusion.
- Meta-commentary about the writing task ("I analyzed...", "As an AI...", "Let me explain...") and narration of how you verified something ("reachability was checked by repo-wide symbol search"). Method belongs in the final message to the requester, not in the document.
- Tooling you were handed or created for the task: this guide, the checker, scratch notes. Keep scratch notes in a temp directory outside the repository, and do not describe any of these in the document. The only file you add to the repository is `docs/ARCHITECTURE.md`.
- Placeholder text, empty sections, or unresolved template markers such as `<Project Name>` or `TBD`. Either fill a section or state in one line that it does not apply.

## 6. Document template

Produce `docs/ARCHITECTURE.md` with this structure. Omit a section only if it genuinely does not apply, and say so in one line rather than silently dropping it.

````markdown
# <Project Name> Architecture

> Derived from the source code. Where this document and other prose in the repo disagree, this
> document reflects the code.

## 1. Overview
- What the system is and does, in 3-6 sentences, as evidenced by the code.
- Primary languages, runtimes, and major dependencies (from manifests).
- What it produces: binaries, libraries, services, artifacts.

## 2. Repository Layout
Table or tree of top-level directories/packages.

| Path | Role | Notes |
|------|------|-------|
| `src/core/` | ... | ... |

Explicitly flag generated, vendored, and third-party directories.

## 3. System Architecture
- Diagram of the major components and how they connect.
- Short prose walkthrough of the diagram, naming the files for each box.
- Layering rules and dependency direction between modules (derived from real imports).

## 4. Entry Points and Lifecycle
- Every binary / CLI command / server / exported API surface, with its file.
- Startup sequence: what is initialized, in what order, by what code.
- Shutdown and cleanup behavior.

## 5. Components
One subsection per component, using the Component template below.

## 6. Data Model and State
- Core types and data structures, where they are defined, who creates and consumes them.
- Persistent state (files, databases, caches): schemas, formats, locations, owners.
- In-memory shared state, globals, registries, and who may mutate them.
- Ownership and lifetime of important resources.

## 7. Control and Data Flow
For each major workflow (e.g., "handling a request", "building a model", "processing a job"):
- A step-by-step trace through the real call chain, with file references per step.
- Where it crosses thread, process, network, language, or device boundaries.
- Where errors are produced, propagated, and handled.

## 8. Concurrency and Execution Model
- Threads, tasks, async runtimes, processes, accelerator streams/queues.
- Synchronization primitives and what they protect.
- Ordering and consistency guarantees that the code actually enforces.

## 9. External Interfaces
- Public API / CLI / network protocols / file formats / FFI boundaries.
- Third-party services and system dependencies, and which files talk to them.
- Plugin or extension points.

## 10. Configuration
- Config files, environment variables, command-line flags, feature flags and conditional compilation.
- Table: name | where read (file) | default (from code) | effect.

## 11. Build, Test, and Release
- How it is built (from build files, not README), targets and outputs.
- Test layout and what kinds of tests exist; how they are run.
- CI pipeline stages (from CI config).

## 12. Cross-Cutting Concerns
- Error handling conventions, logging/telemetry, security/auth, resource management, performance-critical paths, serialization.

## 13. Notable Characteristics
Facts a maintainer would want to know, stated neutrally and backed by files:
invariants the code enforces, `unsafe`/low-level regions, global mutable state, known-fragile coupling, hard-coded limits, platform assumptions.

## 14. Dead or Unwired Code
Code that exists but is unreachable, unregistered, or not built, with file references. A module with a single consumer, or a symbol used only by tests, is not dead; list it here only if nothing in production reaches it, and say that tests are its only users.

## 15. Discrepancies Between Prose and Code
Only cases where a prose claim (README, doc, comment, docstring) is **contradicted, outdated, or unsupported** by the code. Every row's "What the code does" column must disagree with the claim. Delete any row that confirms the claim ("True for...", "Confirmed"), any row about benchmarks, badges, speed tables, or other measurements (and do not quote those figures to explain why they are excluded), and any row that says the claim is "not part of the architecture". The source of each claim is a backticked path.

| Source of claim | Claim | What the code does | Evidence |
|-----------------|-------|--------------------|----------|

## 16. Scope and Coverage
- What was analyzed deeply, what was skimmed, what was skipped and why, by directory or package (full paths; no brace lists), without claiming coverage of files you did not open.
- Every `(inferred)` / `(unverified)` item that matters, collected here **in addition to** the in-place tags, never instead of them.

## Appendix A: Glossary
Terms as used in the code, each tied to a symbol or file you opened. Skip entries that merely restate a component's title.

## Appendix B: File Index
By-directory list of significant files **that you opened**, one line each describing responsibility, full path per entry. Do not restate what the Components sections already say in detail; list a file here only if it adds navigation value (a file not named in any component section, or an entry point into a large directory). Omit files you only know by name. One file per entry (no grouped entries) and no directories (those belong in Repository Layout). If most of the files you would list are already named in the Components sections, omit the appendix and say so in one line; the checker warns when 70 percent or more are duplicates.
````

### Component template (use for each subsection of the document's "Components" section)

````markdown
### <Component name>

- **Location**: `path/to/dir/` (key files: `path/to/dir/a.rs`, `path/to/dir/b.rs`)
- **Responsibility**: One or two sentences, derived from the code.
- **Public surface**: The few main types, functions, traits/interfaces, or commands a reader must know (see the density rules); not every exported name.
- **Depends on**: Other components/packages it imports and uses (verified from imports).
- **Used by**: Who calls into it (verified via usages).
- **Key data structures**: Name, defining file, one-line purpose.
- **Behavior**: How it works: the important algorithms, state machines, or flows. Reference files and symbols.
- **Error handling**: How failures surface and where they're handled.
- **Concurrency / resource notes**: Locks, threads, memory/device ownership, lifetimes. (If none, say so.)
- **Configuration**: Flags/env/config it reads.
- **Tests**: Where it is tested (full directory path), a few representative files, and what they cover. Not an exhaustive file list.
- **Caveats**: Invariants, sharp edges, unverified areas.
````

## 7. Verification checklist (run before finishing)

Run `check-architecture-doc.py` on the whole document first. It covers the paths, symbols, line numbers, format, exclusion keywords, tags, template headings, directory coverage, and chunk-size items below, and must exit 0. The rest of the checklist needs you.

- [ ] Every file path in the document exists. Check each one.
- [ ] Every symbol named in the document exists in the file cited.
- [ ] There are **no line numbers or line ranges** anywhere.
- [ ] No claim rests solely on a README, comment, docstring, or name. Each was checked against code.
- [ ] Every entry point found in Pass 1 appears in the document's "Entry Points and Lifecycle" section.
- [ ] Every top-level directory appears in the document's "Repository Layout" section, and is covered or listed as skipped in its "Scope and Coverage" section.
- [ ] Diagrams contain only real components, and the text cites files for each.
- [ ] Dead/unwired code was verified as unreachable, not just unused in the files you happened to read.
- [ ] Each configuration option listed is actually read by code, and the default value comes from code.
- [ ] No recommendations, speculation about history, or aspirational "should" statements.
- [ ] Unverified or inferred items are marked and collected in the document's "Scope and Coverage" section.
- [ ] The header names no commit hash, date, or working-tree state.
- [ ] The checker exits 0 on the whole document (no `--partial`), and every warning was fixed or confirmed legitimate from the code.
- [ ] Generated, gitignored, or build-output paths are labeled as such in the text (the checker enforces this); you did not suppress a path with `--allow-missing` instead.
- [ ] Every `(inferred)`/`(unverified)` tag claimed in Scope and Coverage actually appears at its claim in the body, and vice versa.
- [ ] The Discrepancies table contains only genuine disagreements, each with the prose source and the code evidence.
- [ ] No component, appendix entry, or glossary term is described for code you did not open.
- [ ] Every path in the document is in backticks and names a real file or directory; none was blurred into a description to get past the checker.
- [ ] The default user path is traced in "Control and Data Flow" before any secondary path, and claims about entry points, reachability, defaults, and dead code agree in every section that mentions them (reconciliation pass done).
- [ ] The document was proofread end to end for typos and wrong words.
- [ ] Only `docs/ARCHITECTURE.md` was added to the repository; scratch notes live outside it, and neither they, the guide, nor the checker are mentioned in the document.
- [ ] The document was written in chunks of about 25 KB or less, each verified, and the final file was re-read from disk.
- [ ] Nothing from this guide's Section 5 ("What must NOT go into `docs/ARCHITECTURE.md`") is present: no verdicts, history, roadmaps, secrets, tutorials, stale statistics, absolute paths, template placeholders, or process notes.

## 8. Common failure modes to avoid

- **Documenting the directory tree instead of the architecture.** Folder names are not components; follow imports and calls.
- **Copying existing docs with light rewording.** If you didn't verify it in code, don't include it.
- **Happy-path-only descriptions.** Cover error handling and edge conditions.
- **Uniform shallow coverage.** Spend depth where the system is complex or load-bearing (core loops, state, concurrency, boundaries).
- **Stale references.** Re-verify paths after any rename you notice.
- **Over-claiming.** If you read one file in a 40-file module, say what you read.
- **Mixing "what is" with "what should be."** Keep the document descriptive.
- **Writing the whole document in one go.** Chunk it (Section 3), verify each chunk, re-read from disk at the end.
- **Symbol and file-list dumps.** Exhaustive "public surface" lists, per-file test inventories, and appendices that repeat the components make the document long and stale without making it more accurate. Curate.
- **Unresolvable paths.** Brace expansions, globs standing for files, bare file names, and "relative to the component" shorthand look compact but cannot be checked. Write full repo-relative paths.
- **Tags that live only in the coverage section.** Uncertainty must be visible where the claim is made.
- **Using the Discrepancies table as a bucket for everything from the docs.** Confirmations and measured figures are not discrepancies.
- **Importing the docs' vocabulary and history.** Issue numbers, ADR numbers, gate codenames, maturity labels, and editorial phrasing are prose; reproduce only what the code shows.
- **Dodging the checker.** Deleting backticks, replacing paths with vague phrases, or splitting a flagged sentence so the pattern no longer matches hides problems without fixing them. Fix the claim.
- **Documenting the secondary path in detail while the default path goes untraced.** If the console command launches a different front end, trace that one first.
- **Contradictions across sections.** A path called unreachable in one section and traced as the main flow in another is worse than either alone. Reconcile.
- **Lumping unrelated modules into one component** because they were convenient to read together. Group by responsibility.
- **Private symbols as public surface, long test lists, and caller/callee lists written twice.** They bloat each component without adding information.
- **Tag misuse.** Stacked tags, tags that wrap a whole explanation, and tags next to the word "confirmed".
- **Method narration and tooling residue in the document**, and guide or checker files left in the repository.
- **Describing files by their names.** An index or glossary entry for a file you did not open is a guess presented as fact.

## 9. Final message to the requester

Section 5 keeps bugs, security findings, secrets, and editorial judgments out of the document, and the guide says to report them separately. This is where. When you finish, send a short message (not a second document, and not in the repo) that contains:

- The path of the file you wrote, its size, and the commit and tree state you analyzed (this message is where that record lives; the document does not carry it).
- Coverage gaps: what you skimmed or skipped that the requester might assume you covered, and the highest-impact `(inferred)` and `(unverified)` items.
- Anything you noticed and deliberately left out of the document: suspected bugs, security issues, hard-coded secrets (location only, never the value), or large prose/code discrepancies worth fixing at the source.
- Anything you could not check mechanically (for example paths that exist only after a build).
- The checker result: that it exited 0, and any warnings you deliberately kept, each with a one-line reason.

Keep it factual and brief. Do not restate the document.
