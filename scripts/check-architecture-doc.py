#!/usr/bin/env python3
"""Mechanical checks for docs/ARCHITECTURE.md (architecture-doc-guide.md, Section 7).

Usage:
    python3 scripts/check-architecture-doc.py [doc-path] [options]

    doc-path            default: docs/ARCHITECTURE.md
    --root DIR          repo root that doc paths are relative to
                        (default: git toplevel of the doc, else the cwd)
    --partial           document still being written in chunks: skip the
                        whole-document checks (missing sections, tag
                        cross-checks, top-level directory coverage)
    --from-line N       report only findings on line N or later, so a freshly
                        appended chunk can be checked on its own
    --chunk-limit BYTES largest allowed heading-delimited unit (default 25000)
    --max-kib N         warn when the whole file exceeds N KiB (default: off)
    --allow-missing RE  regex of paths that may be absent (repeatable)
    --component-limit BYTES
                        warn when one Components subsection exceeds this
                        (default 6000)
    --strict            warnings also make the exit status 1
    --errors-only       do not print warnings

Exit codes: 0 no errors (warnings only unless --strict), 1 violations, 2 usage/IO.

Severity:
  error  a mechanical certainty: path does not exist, brace expansion, glob
         standing for files, bare file name, line reference, absolute path,
         unbalanced fence, placeholder, symbol absent from the cited file,
         unlabeled generated path, tag claimed but missing, missing template
         section, secret-like string, oversize chunk.
  warn   a heuristic that needs a human look: maturity/editorial/recommendation
         wording, measured figures, version numbers, derived counts, issue/ADR
         ids, history, speculation, method narration, design critique, big code
         blocks, repeated lines, directory written without a trailing slash,
         directory-level globs, filenames and identifiers outside backticks,
         indented code blocks, private symbols or oversized lists in Public
         surface and Tests, oversized components, duplicated or grouped index
         entries, discrepancy rows that are not discrepancies.

Paths must be in backticks: a slash path outside backticks is an error (it can
not be checked, and removing backticks to avoid a check is a violation). Paths
in diagrams are verified when the diagram is in a fenced block.

What this cannot do: it cannot tell whether a claim is TRUE. It checks that
what the document points at exists and that the document follows the guide's
format and exclusion rules. Read the code for the rest.
"""

from __future__ import annotations

import argparse
import bisect
import itertools
import os
import re
import subprocess
import sys
from collections import Counter

ERROR, WARN = "error", "warn"

EXT_LIST = (
    "rs|cu|cuh|cpp|cc|c|h|hpp|toml|mk|sh|ps1|json|md|ts|tsx|js|jsx|mjs|html|css|"
    "py|jinja|j2|yaml|yml|txt|lock|go|java|kt|swift|rb|cmake|proto|sql"
)
FILE_EXT = re.compile(rf"\.(?:{EXT_LIST})$", re.IGNORECASE)
BARE_FILE = re.compile(rf"^[\w.-]+\.(?:{EXT_LIST})$", re.IGNORECASE)
NOEXT_NAMES = {"Makefile", "Containerfile", "Dockerfile", "LICENSE", "NOTICE", "CODEOWNERS"}
PATH_SHAPE = re.compile(r"^[\w.@+~-]+(?:/[\w.@+~-]+)*/?$")
GLOB_SHAPE = re.compile(r"^[\w.@+~*?-]+(?:/[\w.@+~*?-]+)*/?$")

ABS_ERR = re.compile(r"(?:^|[\s(=])(?:/home/|/Users/|/mnt/|~/|[A-Za-z]:[\\/])")
ABS_WARN = re.compile(r"^/(?:etc|usr|var|tmp|opt|root|srv|proc|sys|dev)/")

LABEL = re.compile(
    r"generated|gitignored|git-ignored|untracked|build output|build artifact|"
    r"build product|produced by|emitted|output of|created by|embedded by|"
    r"not checked in|not in the repo|local fixture|local-only|fixture-gated",
    re.IGNORECASE,
)

SECRET = [
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(
        r"(?i)\b(?:password|passwd|secret|api[_-]?key|token)\b\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']"
    ),
]
EMAIL = re.compile(r"\b[\w.+-]+@(?!example\.)[\w-]+\.[\w.-]+\b")

PROSE_ID = re.compile(
    r"\bADR[- ]?\d+\b|(?:GitHub|GH|PR|issue|ticket)\s*#\d+|\bP\d+-\d+\b|\bG\d gate\b|"
    r"(?<![\w&/#])#\d{2,}\b"
)
MATURITY = re.compile(
    r"\b(?:fully implemented|primary (?:host|platform)|production[- ]ready|"
    r"experimental|mature|battle[- ]tested|stable release|feature[- ]complete)\b",
    re.IGNORECASE,
)
EDITORIAL = re.compile(
    r"\b(?:a bet|deliberate\w*|by design|on purpose|the hard part|intentional\w*)\b", re.IGNORECASE
)
JUDGMENT = re.compile(
    r"\b(?:elegant\w*|messy|legacy|poorly designed|hacky|spaghetti|technical debt)\b", re.IGNORECASE
)
RECOMMEND = re.compile(r"\b(?:should|ought to|ideally|recommend\w*|best practice)\b", re.IGNORECASE)
SPECULATE = re.compile(
    r"\b(?:probably|presumably|perhaps|likely (?:added|because|to be)|might be)\b", re.IGNORECASE
)
HISTORY = re.compile(
    r"\b(?:roadmap|future work|upcoming|will be added|originally|historically|"
    r"was (?:added|removed|replaced)|used to|formerly)\b",
    re.IGNORECASE,
)
META = re.compile(
    r"\b(?:I analy[sz]ed|I read|I found|As an AI|Let me|we will see)\b", re.IGNORECASE
)
MEASURED = re.compile(
    r"\b\d[\d,.]*\s*(?:tok/s|tokens/s|req/s|MiB/s|GiB/s|GB/s|MB/s|tokens/round|ms|µs)\b"
    r"|\b\d+(?:\.\d+)?x (?:faster|slower)\b",
    re.IGNORECASE,
)
VERSION_PIN = re.compile(
    r"[\w./-]+:\d+\.\d+(?:\.\d+)?(?:-[\w.]+)?$|[≥>]=?\s*\d+\.\d+|\bv\d+\.\d+\.\d+\b"
)
NUMREF = re.compile(r"§\s*\d|\bSection \d+\b|\bsee \d+\.\s")
PLACEHOLDER = re.compile(
    r"\bTBD\b|\bFIXME\b|\bTODO\b|<Project Name>|<Component name>|<!--\s*CHUNK\s*-->"
)
LINEREF_ERR = re.compile(rf"\.(?:{EXT_LIST})(?::\d+(?:-\d+)?|#L\d+)|/blob/[0-9a-f]{{7,40}}/")
LINEREF_WARN = re.compile(r"\blines? \d+(?:\s*[-\u2013]\s*\d+)?\b", re.IGNORECASE)
TAG = re.compile(r"\((?:inferred|unverified)\)")
STACKED_TAG = re.compile(r"\((?:inferred|unverified)\)[\s*`]*\((?:inferred|unverified)\)")
NESTED_TAG = re.compile(r"\([^()\n]*\((?:inferred|unverified)\)[^()\n]*\)")
CONFIRM = re.compile(
    r"\b(?:was|were|is|are|been) (?:confirmed|verified)\b|\bconfirmed (?:by|in)\b", re.IGNORECASE
)
METHOD = re.compile(
    r"\b(?:repo-wide (?:symbol )?search|symbol search|was checked by (?:grep|search)|I (?:searched|grepped))\b",
    re.IGNORECASE,
)
CRITIQUE = re.compile(
    r"\bduplicat(?:es|ing)\b|\bprivate (?:backend|endpoint|api)\b|\bhistorical\b|\bside-effectful\b|\bworkaround\b|\bbrittle\b|\bhacky\b",
    re.IGNORECASE,
)
DERIVED_COUNT = re.compile(
    r"\b(?:holds|contains|has|ships|defines|registers|exposes)\s+\d+\s+(?:[\w-]+\s+){0,2}[\w-]+",
    re.IGNORECASE,
)
VERSION_NUM = re.compile(r"(?<![\w./-])\d+\.\d+\.\d+(?![\w/-])")
NOT_DISC = re.compile(
    r"\bnot part of the architecture\b|\bnot reproduced\b|\bTrue for\b|\bconfirmed\b|"
    r"\bbenchmarks?\b|\bbadges?\b|\bspeed tables?\b",
    re.IGNORECASE,
)
UNQ_PATH = re.compile(r"(?<![\w./@:\\-])((?:[\w.@+-]+/)+[\w.@+-]*)")
UNQ_FILE = re.compile(rf"(?<![\w./@:\\-])(\w[\w.-]*\.(?:{EXT_LIST}))(?![\w/-])", re.IGNORECASE)
UNQ_IDENT = re.compile(
    r"(?<![\w`])(?:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[a-z]+(?:_[a-z0-9]+)+)(?![\w`])"
)
DIAGRAM_LANGS = {"mermaid", "text", "txt", "ascii", ""}

WANT = [
    "Overview",
    "Repository Layout",
    "System Architecture",
    "Entry Points and Lifecycle",
    "Components",
    "Data Model and State",
    "Control and Data Flow",
    "Concurrency and Execution Model",
    "External Interfaces",
    "Configuration",
    "Build, Test, and Release",
    "Cross-Cutting Concerns",
    "Notable Characteristics",
    "Dead or Unwired Code",
    "Discrepancies Between Prose and Code",
    "Scope and Coverage",
    "Appendix A: Glossary",
    "Appendix B: File Index",
]
NUMPREFIX = re.compile(r"^\d+\.\s*")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE = re.compile(r"^\s*(```+|~~~+)\s*([\w+-]*)")
SPAN = re.compile(r"(?<!`)(`+)(?!`)((?:(?!\n[ \t]*\n).)+?)(?<!`)\1(?!`)", re.DOTALL)


def git(args, cwd):
    try:
        r = subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=120, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


class Repo:
    def __init__(self, root):
        self.root = root
        out = git(["ls-files", "-z"], root)
        self.has_git = out is not None
        self.files = set(filter(None, (out or "").split("\0")))
        self.dirs = set()
        for f in self.files:
            parts = f.split("/")
            for i in range(1, len(parts)):
                self.dirs.add("/".join(parts[:i]))
        self.lower = {p.lower(): p for p in self.files | self.dirs}
        self.top = {p.split("/")[0] for p in self.files if "/" in p}
        self._ignored = {}
        self._symhits = {}
        self._text = {}

    def abs(self, rel):
        return os.path.join(self.root, rel)

    def exists(self, rel):
        return os.path.exists(self.abs(rel))

    def isdir(self, rel):
        return os.path.isdir(self.abs(rel))

    def is_top(self, name):
        return name in self.top or self.isdir(name)

    def ignored(self, rel):
        if not self.has_git:
            return False
        if rel not in self._ignored:
            try:
                r = subprocess.run(
                    ["git", "check-ignore", "-q", "--", rel],
                    check=False,
                    cwd=self.root,
                    capture_output=True,
                    timeout=60,
                )
                self._ignored[rel] = r.returncode == 0
            except (OSError, subprocess.SubprocessError):
                self._ignored[rel] = False
        return self._ignored[rel]

    def text(self, rel):
        if rel not in self._text:
            try:
                with open(self.abs(rel), encoding="utf-8", errors="ignore") as fh:
                    self._text[rel] = fh.read()
            except OSError:
                self._text[rel] = ""
        return self._text[rel]

    def where_symbol(self, sym, exclude=""):
        if sym not in self._symhits:
            out = git(["grep", "-l", "-w", "-F", "-e", sym], self.root) if self.has_git else None
            self._symhits[sym] = [h for h in (out or "").split("\n") if h]
        return [h for h in self._symhits[sym] if h != exclude][:3]


class Report:
    def __init__(self):
        self.items = set()

    def add(self, sev, kind, line, detail):
        self.items.add((line, sev, kind, str(detail)))


def mask_fences(lines, rep):
    """Return (masked_lines, fences) where fenced lines are blanked."""
    masked, fences, open_f, diagrams = [], [], None, []
    for i, line in enumerate(lines, 1):
        m = FENCE.match(line)
        if open_f is None:
            if m:
                open_f = (m.group(1)[0], len(m.group(1)), i, m.group(2).lower())
                masked.append("")
            else:
                masked.append(line)
        else:
            ch, n, start, lang = open_f
            if m and m.group(1)[0] == ch and len(m.group(1)) >= n and not m.group(2):
                fences.append((start, lang, i - start - 1))
                open_f = None
            elif lang in DIAGRAM_LANGS:
                diagrams.append((i, line))
            masked.append("")
    if open_f is not None:
        rep.add(ERROR, "fence", open_f[2], "code fence is never closed")
    return masked, fences, diagrams


def paragraph(lines, idx):
    """Text of the table row, or of the blank-line-bounded paragraph, around idx."""
    if lines[idx].lstrip().startswith("|"):
        return lines[idx]
    lo = idx
    while lo > 0 and lines[lo - 1].strip() and idx - lo < 8:
        lo -= 1
    hi = idx
    while hi + 1 < len(lines) and lines[hi + 1].strip() and hi - idx < 8:
        hi += 1
    return "\n".join(lines[lo : hi + 1])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Mechanical checks for docs/ARCHITECTURE.md")
    ap.add_argument("doc", nargs="?", default="docs/ARCHITECTURE.md")
    ap.add_argument("--root")
    ap.add_argument("--partial", action="store_true")
    ap.add_argument("--from-line", type=int, default=0)
    ap.add_argument("--chunk-limit", type=int, default=25000)
    ap.add_argument("--max-kib", type=int, default=0)
    ap.add_argument("--allow-missing", action="append", default=[])
    ap.add_argument("--component-limit", type=int, default=6000)
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--errors-only", action="store_true")
    args = ap.parse_args(argv)

    try:
        with open(args.doc, encoding="utf-8", errors="replace", newline="") as fh:
            text = fh.read().replace("\r\n", "\n")
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        allow = [re.compile(p) for p in args.allow_missing]
    except re.error as exc:
        print(f"error: bad --allow-missing regex: {exc}", file=sys.stderr)
        return 2

    doc_abs = os.path.abspath(args.doc)
    root = (
        args.root
        or (git(["rev-parse", "--show-toplevel"], os.path.dirname(doc_abs)) or "").strip()
        or os.getcwd()
    )
    repo = Repo(root)
    doc_rel = os.path.relpath(doc_abs, root).replace(os.sep, "/")
    rep = Report()
    lines = text.split("\n")
    masked_lines, fences, diagrams = mask_fences(lines, rep)
    masked = "\n".join(masked_lines)
    # Offsets must come from masked_lines: spans are found in `masked`, and
    # fenced lines are blanked there, so raw line lengths would drift by the
    # number of characters removed and misattribute every finding after a fence.
    offsets = [0]
    for ln in masked_lines:
        offsets.append(offsets[-1] + len(ln) + 1)

    def line_of(pos):
        return bisect.bisect_right(offsets, pos)

    header_end = 0
    for k, ln in enumerate(lines[:14], 1):
        if ln.startswith(">"):
            header_end = k

    # ---- headings, sections, units ---------------------------------------
    heads = []  # (level, normalized title, 0-based line)
    for i, ln in enumerate(masked_lines):
        m = HEADING.match(ln)
        if m:
            heads.append((len(m.group(1)), NUMPREFIX.sub("", m.group(2)).strip(), i))
    sec2 = []  # (title, start, end) for level-2 sections
    for k, (lvl, title, i) in enumerate(heads):
        if lvl == 2:
            end = next((j for (l2, _, j) in heads[k + 1 :] if l2 <= 2), len(lines))
            sec2.append((title, i, end))

    def section(name):
        return next(((s, e) for (t, s, e) in sec2 if t.lower() == name.lower()), None)

    disc = section("Discrepancies Between Prose and Code")
    scope = section("Scope and Coverage")
    layout = section("Repository Layout")

    def in_disc(idx0):
        return bool(disc and disc[0] <= idx0 < disc[1])

    # ---- chunk-size units -------------------------------------------------
    bounds = [i for (lvl, _, i) in heads if 2 <= lvl <= 4] + [len(lines)]
    if not bounds or bounds[0] != 0:
        bounds = [0] + bounds
    units = []
    comp_range = section("Components")
    for a, b in itertools.pairwise(bounds):
        size = len("\n".join(lines[a:b]).encode("utf-8"))
        title = next((t for (_, t, i) in heads if i == a), "(preamble)")
        level = next((l for (l, _, i) in heads if i == a), 0)
        units.append((size, title, a + 1))
        if (
            level == 3
            and comp_range
            and comp_range[0] < a < comp_range[1]
            and size > args.component_limit
        ):
            rep.add(
                WARN,
                "component-too-long",
                a + 1,
                f"'{title}' is {size} bytes (> {args.component_limit}); trim or split by responsibility",
            )
        if size > args.chunk_limit:
            rep.add(
                ERROR,
                "oversize-unit",
                a + 1,
                f"'{title}' is {size} bytes (> {args.chunk_limit}); cannot be written as one "
                "chunk and has no heading to split at. Add subsection headings.",
            )
    total = len(text.encode("utf-8"))
    if args.max_kib and total > args.max_kib * 1024:
        rep.add(
            WARN,
            "oversize-document",
            0,
            f"{total // 1024} KiB exceeds {args.max_kib} KiB; cut volume",
        )

    # ---- code spans: paths, braces, globs, symbols ------------------------
    spans = [
        (line_of(m.start()), re.sub(r"\s+", " ", m.group(2)).strip()) for m in SPAN.finditer(masked)
    ]

    def label_ok(ln):
        return bool(LABEL.search(paragraph(lines, ln - 1)))

    def check_missing(ln, rel, dir_token):
        if any(p.search(rel) for p in allow):
            return
        if repo.has_git:
            tracked = rel in repo.files or rel in repo.dirs
            if not tracked:
                real = repo.lower.get(rel.lower())
                if real and real != rel:
                    rep.add(ERROR, "case-mismatch", ln, f"{rel}  (actual: {real})")
                    return
        if not repo.exists(rel):
            if repo.ignored(rel + "/" if dir_token else rel):
                if not label_ok(ln):
                    rep.add(
                        ERROR,
                        "unlabeled-generated-path",
                        ln,
                        f"{rel} is absent from a clean checkout (gitignored); say what produces it",
                    )
            else:
                rep.add(ERROR, "missing-path", ln, rel)
            return
        if (
            repo.has_git
            and rel not in repo.files
            and rel not in repo.dirs
            and repo.ignored(rel + "/" if dir_token else rel)
            and not label_ok(ln)
        ):
            rep.add(
                WARN,
                "untracked-path-unlabeled",
                ln,
                f"{rel} is gitignored; say it is local/generated",
            )
        isdir = repo.isdir(rel)
        if isdir and not dir_token:
            rep.add(WARN, "dir-without-slash", ln, rel)
        elif not isdir and dir_token:
            rep.add(ERROR, "file-with-slash", ln, rel + "/")

    def check_part(ln, part, multi):
        p = part.strip().rstrip(",;:")
        if not p:
            return
        p = p.removeprefix("./")
        if p.startswith("../") or "/../" in p:
            rep.add(ERROR, "parent-relative-path", ln, p)
            return
        if p.startswith("/") or "://" in p or any(c in p for c in "<>$=()"):
            return  # route, URL, template or expression, not a repo path
        # globs
        if re.search(r"[*?]", p) and "/" in p and GLOB_SHAPE.match(p):
            last = p.rstrip("/").split("/")[-1]
            if re.search(r"[*?]", last) or (FILE_EXT.search(last) and not p.endswith("/")):
                rep.add(ERROR, "glob-as-file", ln, p)
            else:
                rep.add(WARN, "glob-directory", ln, p)
            return
        # bare file names
        if "/" not in p:
            if re.fullmatch(r"[A-Z][A-Za-z0-9]*\.js", p) and not repo.exists(p):
                return  # Node.js, Chart.js, ...
            if p.startswith(".") and not repo.exists(p):
                return  # a suffix such as .graft.json, not a file name
            if (BARE_FILE.fullmatch(p) or p in NOEXT_NAMES) and not repo.exists(p):
                rep.add(ERROR, "bare-filename", ln, f"{p}  (write the full repo-relative path)")
            return
        if not PATH_SHAPE.match(p):
            return
        first, last = p.split("/")[0], p.rstrip("/").split("/")[-1]
        file_like = p.endswith("/") or FILE_EXT.search(last) or last in NOEXT_NAMES
        if multi and not file_like:
            return
        if not (
            file_like or repo.is_top(first) or first.startswith(".") or repo.exists(p.rstrip("/"))
        ):
            return  # e.g. linux/amd64, application/json
        check_missing(ln, p.rstrip("/"), p.endswith("/"))

    for ln, tok in spans:
        if "://" in tok:
            continue
        if ABS_ERR.search(tok):
            rep.add(ERROR, "absolute-path", ln, tok)
            continue
        if ABS_WARN.match(tok):
            rep.add(WARN, "absolute-path", ln, tok)
            continue
        if (
            "::" not in tok
            and re.search(r"\{[^{}]*,[^{}]*\}", tok)
            and ("/" in tok or FILE_EXT.search(re.sub(r"\{[^{}]*\}", "", tok)))
        ):
            rep.add(ERROR, "brace-expansion", ln, tok)
            continue
        multi = " " in tok or "," in tok
        for part in re.split(r"[\s,;]+", tok) if multi else [tok]:
            check_part(ln, part, multi)
        if VERSION_PIN.search(tok) and ln > header_end and not in_disc(ln - 1):
            rep.add(WARN, "version-pin", ln, tok)
        if re.fullmatch(r"\d+\.\d+\.\d+", tok) and ln > header_end and not in_disc(ln - 1):
            rep.add(WARN, "version-number", ln, tok)

    # ---- symbol attributions ---------------------------------------------
    sym_ok = re.compile(r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*")

    def check_symbols(ln, f, syms):
        f = f.lstrip("./")
        if not repo.exists(f) or repo.isdir(f):
            return  # reported by the path pass
        body = repo.text(f)
        for sym in re.split(r"[;,]\s*", syms):
            sym = sym.strip().strip("`").strip()
            if not sym_ok.fullmatch(sym):
                continue
            last = sym.split("::")[-1]
            if len(last) <= 2:
                continue
            if not re.search(rf"(?<!\w){re.escape(last)}(?!\w)", body):
                where = repo.where_symbol(last, doc_rel)
                hint = f"  (found in: {', '.join(where)})" if where else ""
                rep.add(ERROR, "symbol-not-found", ln, f"{f}: {sym}{hint}")

    attr1 = re.compile(rf"`([\w./@+-]+\.(?:{EXT_LIST}))`\s*\(([^()\n]{{2,200}})\)")
    attr2 = re.compile(rf"`([A-Za-z_][\w:]*)`\s+(?:in|from)\s+`([\w./@+-]+\.(?:{EXT_LIST}))`")
    for m in attr1.finditer(masked):
        check_symbols(line_of(m.start()), m.group(1), m.group(2))
    for m in attr2.finditer(masked):
        check_symbols(line_of(m.start()), m.group(2), m.group(1))

    # ---- whole-text format checks ----------------------------------------
    for m in PLACEHOLDER.finditer(masked):
        rep.add(ERROR, "placeholder", line_of(m.start()), m.group(0))
    for m in LINEREF_ERR.finditer(masked):
        rep.add(ERROR, "line-reference", line_of(m.start()), m.group(0))
    for m in LINEREF_WARN.finditer(masked):
        rep.add(WARN, "line-reference", line_of(m.start()), m.group(0))
    for m in NUMREF.finditer(masked):
        rep.add(WARN, "numbered-crossref", line_of(m.start()), m.group(0))
    for pat in SECRET:
        for m in pat.finditer(text):
            rep.add(ERROR, "secret-like", line_of(m.start()), m.group(0)[:12] + "...")
    for m in EMAIL.finditer(text):
        rep.add(WARN, "email", line_of(m.start()), m.group(0))
    for start, lang, n in fences:
        if n > 12 and lang != "mermaid":
            rep.add(WARN, "large-code-block", start, f"{n} lines; describe and reference instead")

    # ---- paths outside backticks, indented blocks, diagram paths ----------
    nospan = SPAN.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), masked)
    nospan_lines = nospan.split("\n")
    for i, ln in enumerate(nospan_lines, 1):
        if not ln.strip() or re.fullmatch(r"[|\s:-]+", ln.strip()):
            continue
        flagged = []
        for m in UNQ_PATH.finditer(ln):
            tok = m.group(1).rstrip(".,;:)")
            first, last = tok.split("/")[0], tok.rstrip("/").split("/")[-1]
            if "/" in tok and (repo.is_top(first) or FILE_EXT.search(last)):
                rep.add(ERROR, "path-outside-backticks", i, tok)
                flagged.append((m.start(), m.end()))
        for m in UNQ_FILE.finditer(ln):
            tok = m.group(1)
            if re.fullmatch(r"[A-Z][A-Za-z0-9]*\.js", tok):
                continue  # Node.js, Chart.js
            rep.add(WARN, "filename-outside-backticks", i, tok)
        for m in UNQ_IDENT.finditer(ln):
            if any(a <= m.start() < b for a, b in flagged):
                continue
            rep.add(WARN, "identifier-outside-backticks", i, m.group(0))

    in_block = False
    for i, ln in enumerate(masked_lines):
        indented = bool(re.match(r"^( {4,}|\t)\S", ln))
        if in_block:
            if not ln.strip() or indented:
                continue
            in_block = False
        if indented and i > 0 and not masked_lines[i - 1].strip():
            j = i - 1
            while j >= 0 and not masked_lines[j].strip():
                j -= 1
            prev = masked_lines[j] if j >= 0 else ""
            if (
                prev
                and not re.match(r"^\s", prev)
                and not re.match(r"^\s*(?:[-*+]|\d+[.)])\s", prev)
                and not prev.startswith("|")
            ):
                in_block = True
                rep.add(
                    WARN,
                    "indented-code-block",
                    i + 1,
                    "use a fenced ```text or ```mermaid block so the paths in it can be checked",
                )

    for ln, txt in diagrams:
        for m in re.finditer(r"(?<![\w./@:\\-])((?:[\w.@+-]+/)+[\w.@+-]*)", txt):
            tok = m.group(1).rstrip(".,;:)")
            first, last = tok.split("/")[0], tok.rstrip("/").split("/")[-1]
            if repo.is_top(first) or FILE_EXT.search(last):
                check_part(ln, tok, False)

    # ---- tags: stacked, nested, contradicted ------------------------------
    for m in STACKED_TAG.finditer(masked):
        rep.add(ERROR, "stacked-tags", line_of(m.start()), m.group(0))
    for m in NESTED_TAG.finditer(masked):
        rep.add(WARN, "nested-tag", line_of(m.start()), m.group(0)[:70])
    for m in TAG.finditer(masked):
        a = max(masked.rfind(". ", 0, m.start()), masked.rfind("\n\n", 0, m.start()))
        ends = [x for x in (masked.find(". ", m.end()), masked.find("\n\n", m.end())) if x != -1]
        sent = masked[a + 1 : min(ends) if ends else len(masked)]
        if CONFIRM.search(sent):
            rep.add(
                WARN,
                "tag-contradiction",
                line_of(m.start()),
                "a claim tagged " + m.group(0) + " is also said to be confirmed",
            )

    # ---- component bullets: Public surface and Tests ----------------------
    bullets, cur = [], None
    for i, ln in enumerate(masked_lines):
        m = re.match(r"^- \*\*([^*]+)\*\*:\s*(.*)$", ln)
        if m:
            if cur:
                bullets.append(cur)
            cur = [i + 1, m.group(1).strip().lower(), m.group(2)]
        elif cur and ln.startswith("  ") and ln.strip():
            cur[2] += " " + ln.strip()
        elif cur:
            bullets.append(cur)
            cur = None
    if cur:
        bullets.append(cur)
    for ln, label, body in bullets:
        toks = [m.group(2).strip() for m in SPAN.finditer(body)]
        if label == "public surface":
            for t in toks:
                if re.fullmatch(r"_\w+", t):
                    rep.add(WARN, "private-in-public-surface", ln, t)
            if len(toks) > 12:
                rep.add(
                    WARN,
                    "public-surface-long",
                    ln,
                    f"{len(toks)} symbols; keep the few a reader must know",
                )
        elif label == "tests":
            n = sum(1 for t in toks if "/" in t and FILE_EXT.search(t))
            if n > 6:
                rep.add(
                    WARN,
                    "tests-list-long",
                    ln,
                    f"{n} test files listed; name the directory and a few representative files",
                )

    # ---- discrepancy rows that are not discrepancies ----------------------
    if disc:
        for i in range(disc[0] + 1, disc[1]):
            ln = lines[i]
            if ln.lstrip().startswith("|") and not re.fullmatch(r"[|\s:-]+", ln.strip()):
                if NOT_DISC.search(nospan_lines[i]):
                    rep.add(WARN, "not-a-discrepancy", i + 1, ln.strip()[:80])
                if MEASURED.search(nospan_lines[i]):
                    rep.add(WARN, "measured-figure", i + 1, ln.strip()[:80])

    # ---- Appendix B: grouped entries, directories, duplication ------------
    if not args.partial:
        appb = section("Appendix B: File Index")
        if appb:
            outside = "\n".join(lines[: appb[0]] + lines[appb[1] :])
            files = []
            for i in range(appb[0] + 1, appb[1]):
                ln = masked_lines[i]
                if not ln.lstrip().startswith(("-", "*")):
                    continue
                ptoks = [m.group(2).strip() for m in SPAN.finditer(ln)]
                ptoks = [t for t in ptoks if "/" in t or FILE_EXT.search(t)]
                if len(set(ptoks)) > 1:
                    rep.add(WARN, "grouped-index-entry", i + 1, "one file per entry")
                for t in ptoks:
                    if t.endswith("/"):
                        rep.add(WARN, "directory-in-file-index", i + 1, t)
                    elif repo.exists(t) and not repo.isdir(t):
                        files.append(t)
            uniq = set(files)
            if len(uniq) >= 8:
                dup = sum(1 for f in uniq if f in outside)
                if dup / len(uniq) >= 0.7:
                    rep.add(
                        WARN,
                        "appendix-duplicates-components",
                        appb[0] + 1,
                        f"{dup} of {len(uniq)} indexed files are already named elsewhere",
                    )

    # ---- prose heuristics (outside fences, code spans, Discrepancies) ----
    seen = {}
    for i, ln in enumerate(masked_lines):
        if not ln.strip() or in_disc(i):
            continue
        prose = re.sub(r"`[^`]*`", " ", ln)
        for pat, kind in (
            (PROSE_ID, "prose-identifier"),
            (MATURITY, "maturity-label"),
            (EDITORIAL, "editorial-phrasing"),
            (JUDGMENT, "quality-judgment"),
            (RECOMMEND, "recommendation"),
            (SPECULATE, "speculation"),
            (HISTORY, "history-or-roadmap"),
            (META, "meta-commentary"),
            (METHOD, "method-narration"),
            (CRITIQUE, "design-critique"),
            (DERIVED_COUNT, "derived-count"),
            (MEASURED, "measured-figure"),
        ):
            m = pat.search(prose)
            if m:
                rep.add(WARN, kind, i + 1, m.group(0))
        if i + 1 > header_end:
            mv = VERSION_NUM.search(prose)
            if mv:
                rep.add(WARN, "version-number", i + 1, mv.group(0))
        norm = re.sub(r"\s+", " ", ln.strip())
        if len(norm) >= 80 and not re.fullmatch(r"[|\s:-]+", norm):
            if norm in seen:
                rep.add(WARN, "repeated-line", i + 1, f"same as line {seen[norm]}: {norm[:50]}...")
            else:
                seen[norm] = i + 1

    # ---- whole-document checks -------------------------------------------
    if not args.partial:
        # The header carries no commit hash or tree state: a hash is stale after the next commit,
        # including the commit that adds the document. One that is present is reported, not required.
        head = "\n".join(lines[:12])
        mh = re.search(r"\bcommit\s+`[0-9a-f]{7,40}`", head)
        if mh:
            rep.add(
                WARN,
                "header-commit-hash",
                1,
                "commit hash in the header goes stale on every commit; remove it",
            )

        titles = [t for (t, _, _) in sec2]
        lowered = [t.lower() for t in titles]
        last_pos = -1
        for w in WANT:
            if w.lower() not in lowered:
                rep.add(ERROR, "missing-section", 0, w)
                continue
            pos = lowered.index(w.lower())
            if pos < last_pos:
                rep.add(WARN, "section-out-of-order", sec2[pos][1] + 1, w)
            last_pos = max(last_pos, pos)
        for t, s, e in sec2:
            if not any(x.strip() for x in lines[s + 1 : e]):
                rep.add(ERROR, "empty-section", s + 1, t)
        comp = section("Components")
        if comp and not any(lvl == 3 and comp[0] < i < comp[1] for (lvl, _, i) in heads):
            rep.add(
                WARN, "no-component-subsections", comp[0] + 1, "Components has no ### subsections"
            )

        scope_text = "\n".join(lines[scope[0] : scope[1]]) if scope else ""
        body_text = "\n".join(
            l for i, l in enumerate(masked_lines) if not (scope and scope[0] <= i < scope[1])
        )
        body_tags = set(TAG.findall(body_text))
        scope_tags = set(TAG.findall(scope_text))
        for tag in sorted(scope_tags - body_tags):
            rep.add(
                ERROR,
                "tag-only-in-coverage",
                scope[0] + 1 if scope else 0,
                f"{tag} appears in Scope and Coverage but nowhere in the body",
            )
        for tag in sorted(body_tags - scope_tags):
            rep.add(
                WARN,
                "tag-not-collected",
                scope[0] + 1 if scope else 0,
                f"{tag} used in the body but not collected in Scope and Coverage",
            )
        if (
            scope
            and re.search(r"(?:marked|tagged) (?:in place|inline)", scope_text, re.IGNORECASE)
            and not body_tags
        ):
            rep.add(
                ERROR,
                "false-in-place-claim",
                scope[0] + 1,
                "Scope claims in-place tags; the body has none",
            )

        if layout and repo.has_git:
            layout_text = "\n".join(lines[layout[0] : layout[1]])
            for d in sorted(repo.top):
                if f"{d}/" not in layout_text:
                    rep.add(
                        WARN,
                        "toplevel-dir-missing",
                        layout[0] + 1,
                        f"{d}/ is not in Repository Layout",
                    )
        if layout and repo.has_git:
            outside = "\n".join(lines[: layout[0]] + lines[layout[1] :])
            for d in sorted(repo.top):
                if f"{d}/" not in outside:
                    rep.add(
                        WARN,
                        "toplevel-dir-uncovered",
                        layout[0] + 1,
                        f"{d}/ is in Repository Layout only; no component, scope or skip note mentions it",
                    )

    # ---- report ----------------------------------------------------------
    items = sorted(i for i in rep.items if args.from_line == 0 or (i[0] >= args.from_line))
    if args.errors_only:
        items = [i for i in items if i[1] == ERROR]
    print(
        f"{args.doc}: {total} bytes, {len(lines)} lines, root {root}"
        + ("" if repo.has_git else "  (no git: case and ignore checks skipped)")
    )
    big = sorted(units, reverse=True)[:5]
    print("largest heading units: " + "; ".join(f"{t} {s}B (line {n})" for s, t, n in big))
    for line, sev, kind, detail in items:
        print(f"{args.doc}:{line}: {sev}: {kind}: {detail}")
    counts = Counter(i[1] for i in items)
    if not items:
        print("clean")
        return 0
    print(f"{counts[ERROR]} error(s), {counts[WARN]} warning(s)")
    return 1 if counts[ERROR] or (args.strict and counts[WARN]) else 0


if __name__ == "__main__":
    sys.exit(main())
