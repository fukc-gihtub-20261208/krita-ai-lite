#!/usr/bin/env python3
"""doclint: mechanical checks for the AGENTS.md "Documentation hygiene" table
and for docs/HANDOFF.md conformance.

Usage
    doclint.py                      # lint AGENTS.md, docs/ARCHITECTURE.md, PLAN*.md, plans/**
    doclint.py PLAN_PARITY.md       # lint specific files
    doclint.py --self-test          # run the built-in fixtures (audit findings)
    doclint.py --list-rules
    doclint.py --format github|json --strict --select H4,P3 --ignore H8

Exit status: 1 if any error (or any warning with --strict), else 0.

Suppressions: see `LINT_IGNORE` (each entry carries a reason; a stale entry is reported as W1).

Notes
  * Fenced code blocks are not scanned by line rules (long ones are flagged).
  * The "Documentation hygiene" section itself is skipped (it quotes every forbidden phrase).
  * AGENTS.md forbids commit SHAs as status; the plan guide requires them as evidence refs
    (s4 Verified against, s5 Done, s6 Increments "commit <sha>"). Resolution: plans may carry
    SHAs on header lines, in Increments/Done, and after "Evidence:"/"commit"; AGENTS.md-style
    docs may not. Override with --sha-ok-sections.
"""

from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import glob
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

RULES = {
    "H1": "per-commit status, commit SHAs, test counts",
    "H2": "superseded text, errata, dated directives, milestone IDs as provenance, log-style sections",
    "H3": "debugging narrative, first-person confession, session/tooling anecdotes",
    "H4": "measurement logs: figures, counts, ledgers, numeric tables, flakes",
    "H5": "op/kernel-level spec, quoted code, upstream file:line, pasted code blocks",
    "H6": "investigation notes / external research / over-long decision entries",
    "H7": "environment snapshots: absolute paths, driver/toolchain versions, disk space",
    "H8": "work outside the non-goals list / missing non-goals",
    "H9": "duplicate IDs, two numbering schemes, open decision with no owner, duplicate headings",
    "P1": "plan size (total and top half)",
    "P2": "plan header fields, status enum, guide reference",
    "P3": "Verified against: any SHA it names resolves; it is not an enumeration (never judged stale)",
    "P4": "dangling pointers (paths, links, test ids)",
    "P5": "tooling/flake observations in Open questions need an issue",
    "P6": "Summary claims contradict the Increments table",
    "P7": "Next move / Current question shape",
    "P8": "terminal-status consistency (done / abandoned / superseded)",
    "P9": "exit criteria must be observable",
    "P10": "unfilled template placeholders",
    "S1": "secrets / personal data",
    "W1": "stale LINT_IGNORE entry",
}

CODE_SPAN = re.compile(r"(`+)(.+?)\1")
LINK = re.compile(r"\]\(([^)\s]+)\)")
FENCE = re.compile(r"^\s*(```+|~~~+)(.*)$")
HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
SEP = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
HEADER_LINE = re.compile(r"(?i)^\s*(?:[-*]\s+)?\*{0,2}(?:verified against|last updated)")
STATUS_LINE = re.compile(r"(?i)^\s*(?:[-*]\s+)?\*{0,2}status\b")
TERMINAL = re.compile(r"(?i)^(done|abandoned|superseded)")
COMMANDS = {
    "cargo",
    "xtask",
    "git",
    "rg",
    "grep",
    "python",
    "python3",
    "pytest",
    "bash",
    "sh",
    "make",
    "just",
    "nvcc",
    "ncu",
    "nsys",
    "compute-sanitizer",
    "cuobjdump",
    "pip",
    "npm",
    "ls",
    "cat",
    "diff",
    "sed",
    "awk",
    "echo",
    "rustc",
    "rustup",
    "cmake",
    "ninja",
    "docker",
    "gh",
    "find",
    "kill",
    "pkill",
    "tee",
}
SHELL_START = ("|", "2>", ">", "&&", "||")
KNOWN_EXT = {
    "md",
    "rs",
    "toml",
    "sh",
    "py",
    "cu",
    "cuh",
    "json",
    "yml",
    "yaml",
    "txt",
    "h",
    "hpp",
    "cpp",
    "c",
    "lock",
    "ptx",
    "cubin",
    "cc",
}


@dataclasses.dataclass
class Finding:
    path: str
    line: int
    rule: str
    sev: str
    msg: str


@dataclasses.dataclass
class Pat:
    rule: str
    sev: str
    rx: re.Pattern
    msg: str
    on: str = "prose"  # "prose" strips code spans/links/urls; "raw" keeps them
    skip_sec: tuple = ()
    skip_if: re.Pattern | None = None
    plan: bool | None = None  # True: plans only, False: non-plans only
    check: Callable | None = None


def P(rule, sev, pattern, msg, cs=False, **kw) -> Pat:
    return Pat(rule, sev, re.compile(pattern, 0 if cs else re.IGNORECASE), msg, **kw)


FLAKE_REF = re.compile(
    r"#\d+|/issues/|docs/(?:research|performance|adr|postmortems|reference|design|guides|runbooks|assets)/"
)
NUMW = (
    r"(?:[3-9]|[1-9]\d+|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|hundred)"
)
NOUN = (
    r"(?:tests?|arms?|mutations?|mutants?|fixtures?|records?|entry ?points?|entries|goldens?|"
    r"cases|legs|kernels|probes?|assertions?|shapes|variants)"
)
COUNT = rf"(?<![\w.#/-])({NUMW})\b(?:[\s-]+(?:`[^`]*`|[\w-]+)){{0,3}}?[\s-]+{NOUN}\b"
EXIT = ("exit criteria",)
PASS_SKIP = ("exit criteria", "done", "increments", "handoff")

PATS: list[Pat] = [
    # H1 per-commit status
    P(
        "H1",
        "error",
        r"\b(?:last commit|latest commit|in[- ]flight|done\s*/\s*next|commit status)\b",
        "per-commit status belongs in git log",
    ),
    P(
        "H1",
        "error",
        r"\b(?:\d+|N)\s+(?:tests?|checks?|legs?|cases|assertions?)\s+(?:are\s+|is\s+)?"
        r"(?:green|pass(?:ing|ed)?|fail(?:ing|ed)?)\b",
        "test count/status: link the gate command, never quote output",
    ),
    P("H1", "error", r"\b\d+\s*/\s*\d+\s+(?:tests?|checks?|green|passed)\b", "test count"),
    P(
        "H1",
        "warn",
        r"\b(?:tests?|suite|ci|check\.sh|clippy)\s+(?:is\s+|are\s+|now\s+)?(?:green|passing)\b",
        "pass/fail snapshot (only exit criteria may state this)",
        skip_sec=PASS_SKIP,
    ),
    # H2 superseded / history
    P(
        "H2",
        "error",
        r"\b(?:superseded|retracted|errata|erratum)\b",
        "superseded text left in place: delete it and state the current truth",
        skip_if=STATUS_LINE,
    ),
    P("H2", "warn", r"\bcorrected\b", "'corrected' marker: write the current truth once"),
    P("H2", "error", r"~~[^~\n]+~~", "strikethrough", on="raw"),
    P("H2", "error", r"<(?:s|del|strike)>", "strikethrough", on="raw"),
    P(
        "H2",
        "error",
        r"^\s*(?:[-*]\s+)?(?:\*\*)?\[?20\d\d-\d\d-\d\d\]?(?:\*\*)?\s*[:\u2013\u2014-]",
        "dated directive / log entry",
        on="raw",
    ),
    P(
        "H2",
        "warn",
        r"\b(?:as of|since|updated|edited|revised)\s+(?:on\s+)?20\d\d-\d\d-\d\d",
        "dated provenance",
        skip_if=HEADER_LINE,
    ),
    P("H2", "warn", r"\((?:milestone|phase|stage|sprint)\s+\w+\)", "milestone as provenance"),
    # H3 narrative
    P(
        "H3",
        "error",
        r"\b(?:my|our)\s+(?:bug|mistake|fault|error|confusion)\b",
        "first-person confession",
    ),
    P("H3", "error", r"\battempt\s+(?:#?\d+|one|two|three|four)\b", "attempt chronicle"),
    P("H3", "error", r"\b(?:first|then|next|finally),?\s+(?:I|we)\b", "narrative sequence"),
    P(
        "H3",
        "error",
        r"\bI\s+(?:tried|thought|assumed|realized|realised|noticed|found|fixed|broke|forgot|"
        r"misread|missed|was wrong|wrongly|mistakenly)\b",
        "first-person narrative",
    ),
    P(
        "H3",
        "warn",
        r"\bwe\s+(?:tried|thought|assumed|realized|noticed|discovered|broke)\b",
        "narrative",
    ),
    P(
        "H3",
        "warn",
        r"\b(?:turned out|it turns out|in hindsight|oops|my bad|sorry|apologi[sz]e)\b",
        "narrative",
    ),
    P(
        "H3",
        "error",
        r"\b(?:this|that|last|earlier|previous)\s+session\b|\bsession window\b|\bat the operator'?s "
        r"direction\b|\bas discussed\b|\bearlier today\b",
        "session/tooling anecdote: put it in the commit message",
    ),
    P(
        "H3",
        "warn",
        r"\b(?:defect|bug|corruption)\b[^.\n]*\b(?:shows? as|showed|manifest\w*|turned out|was caused by|caused by)\b|"
        r"\bregress(?:ed|ion)\s+(?:was|introduced)\b",
        "bug narrative: commit message + a regression test named for the property",
    ),
    P(
        "H3",
        "warn",
        r"\bhypothes[ie]s\b[^.\n]*\b(?:rejected|refuted|ruled out|disproved|was wrong)\b",
        "rejected-hypothesis chronicle",
    ),
    # H4 measurement logs (raw: figures hide in backticks)
    P(
        "H4",
        "error",
        r"(?<![\w.])[-+~\u2248<>]?\d+(?:\.\d+)?\s?%",
        "measurement figure (percent)",
        on="raw",
        skip_sec=EXIT,
    ),
    P(
        "H4",
        "error",
        r"(?<![\w.])\d+(?:\.\d+)?[eE][-+]?\d+(?![\w.])",
        "measurement figure (sci. notation)",
        on="raw",
    ),
    P(
        "H4",
        "error",
        r"(?<![\w.])\d+(?:\.\d+)?[\s-]?(?:ms|\u00b5s|\u03bcs|us|ns|GB/s|GiB/s|TB/s|MB/s|TFLOPS|"
        r"GFLOPS|tok/s|tokens/s|it/s|ulps?)\b",
        "timing/throughput/error figure",
        on="raw",
        skip_sec=EXIT,
    ),
    P(
        "H4",
        "warn",
        r"(?<![\w.])\d+(?:\.\d+)?\s?[x\u00d7](?:\s+(?:slower|faster|speedup))?(?![\w])",
        "ratio figure",
        on="raw",
        skip_sec=EXIT,
    ),
    P(
        "H4",
        "warn",
        COUNT,
        "inventory count (arms/mutations/records/...): name the thing, not how many",
        on="raw",
    ),
    P(
        "H4",
        "warn",
        r"\b(?:max|mean|rel(?:ative)?|abs(?:olute)?)[ _-]?(?:abs|rel|err(?:or)?|diff)\b",
        "error ratio",
    ),
    P(
        "H4",
        "warn",
        r"\bmutation (?:ledger|log|table)\b|\bmutants? (?:killed|survived)\b|\bfixture inventory\b",
        "ledger/inventory",
    ),
    P(
        "H4",
        "warn",
        r"\b(?:profiler|ncu|nsight)\s+(?:table|output|dump|counters?|numbers?)\b",
        "profiler output",
    ),
    P(
        "H4",
        "warn",
        r"(?<![\w/.-])(?:flak(?:e|es|y|iness)|intermittent(?:ly)?|sporadic|nondetermin\w+)(?![\w/]|\.\w)",
        "flake sighting: link an issue or a docs/research/ file",
        skip_if=FLAKE_REF,
    ),
    # H5 kernel-level spec
    P(
        "H5",
        "error",
        r"(?<![\w/.-])[\w./-]*[\w-]\.(?:cuh|cu|cpp|cc|hpp|h|c)(?::|#L)\d+(?:[-,:]\d+)*",
        "upstream file:line citation: doc comment on the kernel instead",
        on="raw",
    ),
    P(
        "H5",
        "warn",
        r"(?<![\w/.-])[\w./-]*[\w-]\.(?:rs|py|md|toml|sh):\d+",
        "file:line goes stale: point at the file",
        on="raw",
    ),
    P(
        "H5",
        "error",
        r"\b(?:mma\.sync|ldmatrix|cp\.async|wgmma|tcgen05|ld\.shared|st\.shared|bar\.sync|"
        r"shfl\.sync|cvt\.rn|ld\.global|st\.global|prmt|lop3)\b[\w.]*",
        "PTX operand-level spec",
        on="raw",
    ),
    P(
        "H5",
        "error",
        r"\b[a-z]\w*(?:\.\w+)+\.(?:[bfsu]\d+|bf16|tf32)(?:x\d)?\b",
        "PTX instruction (dotted mnemonic with type suffix)",
        on="raw",
    ),
    P("H5", "error", r"\bm\d+n\d+k\d+\b", "MMA shape / fragment spec", on="raw"),
    P(
        "H5",
        "warn",
        r"\bcp_async\w*\b|\bFULL_MASK\b|\b0x[0-9a-f]{8}\b",
        "kernel constant / mask literal",
        on="raw",
    ),
    P(
        "H5",
        "warn",
        r"\b(?:swizzles?|fragment (?:map|layout)s?|bank conflicts?|reduction order|summation order|"
        r"accumulation order)\b",
        "kernel-level spec",
    ),
    P("H5", "warn", r"\bmul_add\b|\bfma\w*\b", "operand/reduction detail"),
    P(
        "H5",
        "warn",
        r"\b(?:smem|shared[- ]memory|registers?|regs|occupancy|spills?)\b[^.|\n]*?\b\d+\b"
        r"|\b\d+\b[^.|\n]*?\b(?:smem|shared[- ]memory|registers?|regs)\b",
        "register / shared-memory count",
    ),
    # H6 research
    P(
        "H6",
        "warn",
        r"\b(?:arxiv|et al\.?|literature review|whitepaper|blog post)\b|\bthe paper\b",
        "external research: keep a one-line decision and a pointer to docs/research or an issue",
    ),
    # H7 environment
    P(
        "H7",
        "error",
        r"(?<![\w./:~-])/(?:home|Users|mnt|opt|usr|var|tmp|root|data|workspace|srv|etc|nix|run)/"
        r"[\w.@+-]+(?:/[\w.@+-]*)*",
        "absolute path of this machine",
        on="raw",
        cs=True,
    ),
    P("H7", "error", r"(?<![\w])[A-Za-z]:\\[\w\\.-]+", "absolute Windows path", on="raw"),
    P("H7", "warn", r"(?<![\w.])~/[\w.-]+", "home-relative path", on="raw"),
    P(
        "H7",
        "warn",
        r"\b(?:driver|cuda(?: toolkit)?|nvcc|cudnn|nccl|rustc|cargo|ptxas|ncu|nsight|gcc|clang|"
        r"llvm|python)\b[ \t:=@-]*v?\d+(?:\.\d+)+",
        "toolchain/driver version: xtask doctor / docs/build-toolchain.md",
        on="raw",
    ),
    P(
        "H7",
        "warn",
        r"\b\d+(?:\.\d+)?\s?(?:GB|GiB|TB|MB)\s+(?:free|available|left|used)\b|\bdisk (?:space|usage|full)\b",
        "disk snapshot",
    ),
    P(
        "H7",
        "warn",
        r"\b(?:this|my) (?:machine|box|host|workstation|laptop|dev box|node)\b",
        "environment snapshot",
        check=lambda m: bool(re.search(r"\d", m.string)),
    ),
    # S1 secrets
    P(
        "S1",
        "error",
        r"\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}|\bsk-[A-Za-z0-9_-]{20,}|\bAKIA[0-9A-Z]{16}\b|"
        r"\bxox[bp]-[\w-]+|-----BEGIN [A-Z ]*PRIVATE KEY-----",
        "secret",
        on="raw",
        cs=True,
    ),
    P("S1", "warn", r"[\w.+-]+@[\w-]+\.[\w.-]+", "email address (personal data)", on="raw"),
]

HEAD_RULES = [  # (rule, severity, regex): forbidden section kinds
    (
        "H2",
        "error",
        r"\b(?:changelog|change log|history|log|timeline|diary|journal|worklog|work log|errata)\b",
    ),
    ("H6", "error", r"\b(?:investigations?|research|session notes|scratch|notebook)\b"),
    ("H4", "error", r"\b(?:benchmarks?|measurements?)\b"),
    ("H4", "warn", r"\b(?:results|findings)\b"),
    ("H1", "warn", r"\b(?:progress|status updates?)\b"),
]
ALLOW_SPAN = [
    re.compile(r"^\[[a-z][\w -]*\]$"),  # [hypothesis], [provisional]
    re.compile(r"^/[\w.{}:-]+(?:/[\w.{}:-]+)*/?$"),  # API routes
    re.compile(
        r"^[~\u2248<>=]*\s*-?\d[\d.,]*\s*(?:%|[a-zA-Z\u00b5/]{1,6})?$"
    ),  # bare figure: H4 owns it
    re.compile(r"^<[^<>]+>$"),
    re.compile(r"^[\w.@+*-]+(?:/[\w.@+*{},-]+)*/?(?::\d+(?:[-,:]\d+)*)?$"),
    re.compile(r"^[\w:.*-]+(?:\(\))?$"),
    re.compile(r"^\w+=[\w.:/-]+$"),
    re.compile(r"^#!?\[[\w:]+(?:\([^)]*\))?\]$"),  # attributes: #[repr(C)]
    re.compile(r"^&(?:'\w+\s+)?(?:mut\s+)?[\w:]+$"),  # reference types: &str
    re.compile(r"^[\w .-]+ <[^<>@\s]+@[^<>\s]+>$"),  # "Name <email>" identity
]
CODEISH = re.compile(r"[=+*/\[\]{}();<>&|^%]|\w\.\w+\(")
ID_RX = re.compile(r"^(?:\*\*)?`?([A-Z]{1,4}-?\d+[a-z]?|\d+)`?(?:\*\*)?[.:)]?$")


class Doc:
    def __init__(self, path: Path, rel: str, text: str, args, plan: bool):
        self.path, self.rel, self.args, self.plan = path, rel, args, plan
        self.lines = text.split("\n")
        n = len(self.lines)
        self.sec = [""] * n
        self.fence = [False] * n
        self.skip = [False] * n
        self.heads: list[tuple[int, int, str]] = []
        self.fences: list[tuple[int, int]] = []
        self.findings: list[Finding] = []
        self._prose: dict[int, str] = {}
        skip_re = re.compile(args.skip_section, re.IGNORECASE) if args.skip_section else None
        in_f, f_start, cur, skip_lvl = None, 0, "", None
        for i, l in enumerate(self.lines):
            m = FENCE.match(l)
            if in_f is None and m:
                in_f, f_start = m.group(1)[:3], i
                self.fence[i] = True
            elif in_f is not None:
                self.fence[i] = True
                if l.strip().startswith(in_f):
                    self.fences.append((f_start, i))
                    in_f = None
            else:
                h = HEAD.match(l)
                if h:
                    lvl, text_ = len(h.group(1)), h.group(2)
                    if skip_lvl is not None and lvl <= skip_lvl:
                        skip_lvl = None
                    if skip_lvl is None and skip_re and skip_re.search(text_):
                        skip_lvl = lvl
                    if lvl <= 2:
                        cur = "" if lvl == 1 else text_.lower().strip()
                    self.heads.append((i, lvl, text_))
            self.sec[i] = cur
            if skip_lvl is not None:
                self.skip[i] = True
        if in_f is not None:
            self.fences.append((f_start, n - 1))

    def add(self, i: int, rule: str, sev: str, msg: str):
        self.findings.append(Finding(self.rel, i + 1, rule, sev, msg))

    def ok(self, i: int) -> bool:
        return not self.skip[i] and not self.fence[i]

    def prose(self, i: int) -> str:
        if i not in self._prose:
            l = CODE_SPAN.sub(lambda m: " " * len(m.group(0)), self.lines[i])
            l = re.sub(r"\]\([^)]*\)", "]", l)
            l = re.sub(r"https?://\S+", " ", l)
            l = re.sub(r"<!--.*?-->", " ", l)
            self._prose[i] = l
        return self._prose[i]

    def in_sec(self, rx: str) -> list[int]:
        return [i for i in range(len(self.lines)) if self.ok(i) and re.search(rx, self.sec[i])]

    def tables(self):
        out, i, n = [], 0, len(self.lines)
        while i < n:
            if self.ok(i) and self.lines[i].lstrip().startswith("|"):
                j = i
                while j < n and self.ok(j) and self.lines[j].lstrip().startswith("|"):
                    j += 1
                blk = self.lines[i:j]
                if len(blk) >= 2 and SEP.match(blk[1]):
                    hdr = [c.strip().lower() for c in split_row(blk[0])]
                    rows = [(i + 2 + k, split_row(r)) for k, r in enumerate(blk[2:])]
                    out.append(
                        dataclasses.make_dataclass("T", ["start", "header", "rows"])(i, hdr, rows)
                    )
                i = j
            else:
                i += 1
        return out

    def items(self):
        out, i, n = [], 0, len(self.lines)
        while i < n:
            if not self.ok(i) or not self.lines[i].strip():
                i += 1
                continue
            if BULLET.match(self.lines[i]):
                j = i + 1
                while (
                    j < n
                    and self.ok(j)
                    and self.lines[j].strip()
                    and not BULLET.match(self.lines[j])
                    and self.lines[j][:1] in " \t"
                ):
                    j += 1
                out.append((i, j - 1, " ".join(x.strip() for x in self.lines[i:j])))
                i = j
            else:
                out.append((i, i, self.lines[i]))
                i += 1
        return out


def split_row(line: str) -> list[str]:
    s = CODE_SPAN.sub(lambda m: m.group(0).replace("|", "\x00"), line.strip())
    s = s.strip("|") if s.startswith("|") else s
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.replace("\x00", "|").strip() for c in re.split(r"(?<!\\)\|", s)]


@dataclasses.dataclass
class Ctx:
    root: Path
    files: set
    dirs: set
    head: str | None
    git: bool
    args: argparse.Namespace


# --------------------------------------------------------------------------- pattern pass
def run_patterns(doc: Doc):
    for i in range(len(doc.lines)):
        if not doc.ok(i):
            continue
        raw, prose, sec = doc.lines[i], doc.prose(i), doc.sec[i]
        for p in PATS:
            if p.plan is True and not doc.plan:
                continue
            if p.plan is False and doc.plan:
                continue
            if p.skip_sec and any(k in sec for k in p.skip_sec):
                continue
            if p.skip_if and p.skip_if.search(raw):
                continue
            for m in p.rx.finditer(raw if p.on == "raw" else prose):
                if p.check and not p.check(m):
                    continue
                doc.add(i, p.rule, p.sev, f'{p.msg}: "{m.group(0).strip()[:50]}"')


SHA_CONTEXT = re.compile(r"(?i)(?:evidence:|verified by:?|commit)\s*`?$")


def check_shas(doc: Doc):
    ok_secs = doc.args.sha_ok_sections
    if (
        ok_secs is None
    ):  # guide s5/s6 template evidence refs as `commit <sha>`; AGENTS.md-style docs get none
        ok_secs = ["increments", "done"] if doc.plan else []
    for i in range(len(doc.lines)):
        if not doc.ok(i) or HEADER_LINE.search(doc.lines[i]):
            continue
        if any(k in doc.sec[i] for k in ok_secs):
            continue
        for m in re.finditer(r"(?<![\w/.-])[0-9a-f]{7,40}(?![\w/-]|\.\w)", doc.lines[i]):
            t = m.group(0)
            if not (re.search(r"\d", t) and re.search(r"[a-f]", t)):
                continue
            if doc.plan and SHA_CONTEXT.search(doc.lines[i][: m.start()]):
                continue  # explicit evidence pointer: "Evidence: <sha>" / "commit <sha>"
            doc.add(
                i,
                "H1",
                "error",
                f"commit SHA outside the header/evidence refs (Increments, Done, 'Evidence:'): {t}",
            )


def check_headings(doc: Doc):
    for i, _lvl, text in doc.heads:
        if doc.skip[i]:
            continue
        for rule, sev, rx in HEAD_RULES:
            if re.search(rx, text, re.IGNORECASE):
                doc.add(i, rule, sev, f'forbidden section kind: "{text}"')
                break
    seen: dict[str, int] = {}
    for i, lvl, text in doc.heads:
        if doc.skip[i] or lvl != 2:
            continue
        k = text.lower()
        if k in seen:
            doc.add(i, "H9", "error", f'duplicate heading "{text}" (first at line {seen[k] + 1})')
        seen.setdefault(k, i)
    lines_seen: dict[str, int] = {}
    for i in range(len(doc.lines)):
        l = doc.lines[i].strip()
        if not doc.ok(i) or len(l) < 30 or l.startswith(("|", "#")):
            continue
        if l in lines_seen:
            doc.add(i, "H9", "warn", f"line duplicates line {lines_seen[l] + 1}")
        else:
            lines_seen[l] = i


def check_code_spans(doc: Doc):
    for i in range(len(doc.lines)):
        if not doc.ok(i):
            continue
        for m in CODE_SPAN.finditer(doc.lines[i]):
            s = m.group(2).strip()
            if len(s) < 3 or any(a.match(s) for a in ALLOW_SPAN):
                continue
            tok = s.split()[0]
            if (
                tok in COMMANDS
                or tok.startswith(("./", "../", "-") + SHELL_START)
                or ("/" in tok and not CODEISH.search(tok[1:]) and " " in s)
            ):
                continue
            if CODEISH.search(s):
                doc.add(
                    i,
                    "H5",
                    "warn",
                    f"quoted code/expression (use a doc comment + pointer): `{s[:40]}`",
                )


def check_fences(doc: Doc):
    for a, b in doc.fences:
        if doc.skip[a]:
            continue
        if b - a - 1 > doc.args.max_fence:
            doc.add(
                a,
                "H5",
                "warn",
                f"fenced block of {b - a - 1} lines: link instead of pasting code/logs",
            )


NUMCELL = re.compile(
    r"^[~\u2248<>]?\s*-?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?\s*"
    r"(?:%|ms|\u00b5s|us|ns|x|\u00d7|GB/s|TB/s|ulps?|tok/s)?$"
)


def check_numeric_tables(doc: Doc):
    for t in doc.tables():
        num_rows = 0
        for _i, cells in t.rows:
            nums = [c for c in cells if NUMCELL.match(c.replace("*", "").replace("`", "").strip())]
            if len(nums) >= 2:
                num_rows += 1
        if num_rows >= 3:
            doc.add(
                t.start,
                "H4",
                "warn",
                f"numeric table ({num_rows} rows): measurement logs go to docs/performance/",
            )


def check_long_items(doc: Doc):
    for a, _b, text in doc.items():
        if not BULLET.match(doc.lines[a]):
            continue
        limit = 80 if re.search(r"decisions|rejected|done", doc.sec[a]) else 150
        words = len(text.split())
        if words > limit:
            doc.add(
                a,
                "H6",
                "warn",
                f"{words}-word entry (> {limit}): one line + pointer; notes go to docs/research/",
            )


def check_urls(doc: Doc):
    for i in range(len(doc.lines)):
        if not doc.ok(i):
            continue
        for m in re.finditer(r"https?://[^\s)>\]]+", doc.lines[i]):
            u = m.group(0)
            if "/issues/" in u or "/pull/" in u or any(d in u for d in doc.args.allow_domain):
                continue
            doc.add(
                i,
                "H6",
                "warn",
                f"external link (research belongs in docs/research/ or an issue): {u[:60]}",
            )


def check_milestones(doc: Doc):
    if doc.plan or not doc.args.milestone_re:
        return
    rx = re.compile(doc.args.milestone_re)
    for i in range(len(doc.lines)):
        if doc.ok(i):
            for m in rx.finditer(doc.prose(i)):
                doc.add(i, "H2", "warn", f"milestone ID as provenance: {m.group(0)}")


NG_ALLOWED_CUE = re.compile(
    r"(?i)\b(?:other than|except|only|allowed|supported|beyond|besides|apart from)\b"
)


def check_nongoals(doc: Doc):
    region: set[int] = set()
    found = False
    for i, lvl, text in doc.heads:
        if doc.skip[i] or not re.search(r"non-?goals?", text, re.IGNORECASE):
            continue
        found = True
        j = i + 1
        while j < len(doc.lines) and not (
            (m := HEAD.match(doc.lines[j])) and len(m.group(1)) <= lvl
        ):
            region.add(j)
            j += 1
    items = doc.items()
    for a, b, text in items:
        if re.search(r"(?i)non-?goals?\b\s*\**\s*[.:]", text):
            found = True
            region.update(range(a, b + 1))
    if not found:
        doc.add(
            0,
            "H8",
            "warn",
            "no explicit Non-goals list (needed to judge 'work outside the non-goals')",
        )
        return
    toks = set()
    for a, _b, text in items:
        if a not in region or NG_ALLOWED_CUE.search(text):
            continue  # "any API other than X": X is the allowed set, not a non-goal
        for m in CODE_SPAN.finditer(text):
            s_ = m.group(2).strip()
            if len(s_) >= 4 and re.match(r"^[\w:./*-]+$", s_) and not s_.lower().endswith(".md"):
                toks.add(s_)
    if not doc.plan or not toks:
        return
    for i in doc.in_sec(r"increments|next move|exit criteria|^done|summary|current question"):
        if i in region:
            continue
        for t in toks:
            if t in doc.lines[i]:
                doc.add(i, "H8", "warn", f"mentions non-goal `{t}`")


def check_ids_and_owners(doc: Doc):
    sites: dict[str, list[int]] = {}
    flagged: set[int] = set()
    for t in doc.tables():
        first, seen = [], {}
        for idx, cells in t.rows:
            m = ID_RX.match(cells[0].strip()) if cells else None
            if m:
                first.append((idx, m.group(1)))
        for idx, v in first:
            if v in seen:
                doc.add(idx, "H9", "error", f"duplicate ID {v} (also line {seen[v] + 1})")
                flagged.add(idx)
            else:
                seen[v] = idx
                if not v.isdigit():
                    sites.setdefault(v, []).append(idx)
        kinds = set()
        for _, v in first:
            if v.isdigit():
                kinds.add("#")
            elif m := re.match(r"[A-Z]+", v):
                kinds.add(m.group(0))
        if len(kinds) > 1:
            doc.add(
                first[0][0],
                "H9",
                "error",
                "two numbering schemes in one table: " + ", ".join(sorted(kinds)),
            )
        owner = [k for k, h in enumerate(t.header) if "owner" in h]
        if owner and re.search(r"open|risk", doc.sec[t.start]):
            for idx, cells in t.rows:
                c = cells[owner[0]].strip() if owner[0] < len(cells) else ""
                if re.fullmatch(r"(?i)|tbd|\?+|n/?a|none|-+|\u2014|\u2013|unknown|todo", c):
                    doc.add(idx, "H9", "error", "open item with no owner")
        elif not owner and re.search(r"open|risk", doc.sec[t.start]):
            doc.add(t.start, "H9", "warn", "open-questions table has no Owner column")
    for i in range(len(doc.lines)):
        if not doc.ok(i):
            continue
        m = re.match(r"^#{2,6}\s+\**`?([A-Z]{1,4}-?\d+[a-z]?)\b", doc.lines[i]) or re.match(
            r"^\s*[-*]\s+\*\*`?([A-Z]{1,4}-?\d+[a-z]?)\b", doc.lines[i]
        )
        if m:
            sites.setdefault(m.group(1), []).append(i)
    for v, ss in sites.items():
        for idx in ss[1:]:
            if idx not in flagged:
                doc.add(idx, "H9", "error", f"duplicate ID {v} (first defined at line {ss[0] + 1})")
    open_rx = re.compile(
        r"(?i)\b(?:open decision|tbd|to be decided|undecided|decide later|unresolved|needs? a decision)\b"
    )
    owner_rx = re.compile(
        r"(?i)\b(?:owner|owned by|assigned to|decide by)\b|@\w+|\bissue\b|#\d+|/issues/"
    )
    for a, _b, text in doc.items():
        if HEAD.match(doc.lines[a]):
            continue
        if open_rx.search(text) and not owner_rx.search(text):
            doc.add(a, "H9", "error", "open decision without an owner or issue")


# --------------------------------------------------------------------------- pointers (P4) and git (P3)
def as_path(s: str) -> str | None:
    s = s.strip()
    if (
        not s
        or " " in s
        or re.match(r"^[a-z]+://", s)
        or s.startswith(("#", "mailto:", "/", "~", "-"))
    ):
        return None
    s = re.sub(r"#.*$", "", s)
    s = re.sub(r":\d+(?:[-,:]\d+)*$", "", s)
    if re.search(r"[<>*{}$|?\\\"'=,;()\[\]]", s) or "::" in s or not s:
        return None
    s = s.removeprefix("./")
    ext = re.search(r"\.([A-Za-z][A-Za-z0-9]{0,4})$", s)
    if "/" in s:
        return s.rstrip("/") if (ext or s.endswith("/")) else None
    return s if ext and ext.group(1).lower() in KNOWN_EXT else None


def resolve(ctx: Ctx, doc: Doc, p: str) -> list[str]:
    if (ctx.root / p).exists():
        return [p]
    if (doc.path.parent / p).exists():
        return [os.path.relpath(doc.path.parent / p, ctx.root).replace(os.sep, "/")]
    suffix = "/" + p
    hits = [f for f in ctx.files if f == p or f.endswith(suffix)]
    return hits or [d for d in ctx.dirs if d == p or d.endswith(suffix)]


def path_refs(doc: Doc):
    for i in range(len(doc.lines)):
        if not doc.ok(i):
            continue
        cands = [m.group(2) for m in CODE_SPAN.finditer(doc.lines[i])] + LINK.findall(doc.lines[i])
        for c in cands:
            p = as_path(c)
            if p:
                yield i, p


def check_pointers(doc: Doc, ctx: Ctx):
    seen = set()
    for i, p in path_refs(doc):
        if (i, p) in seen:
            continue
        seen.add((i, p))
        if not resolve(ctx, doc, p):
            sev = "error" if "/" in p else "warn"
            doc.add(i, "P4", sev, f"dangling pointer: {p}")
    pre = ctx.args.test_id_prefix
    if pre and any(re.search(rf"(^|/)tests/{re.escape(pre)}\d+_", f) for f in ctx.files):
        done = set()
        for i in range(len(doc.lines)):
            if not doc.ok(i):
                continue
            for m in re.finditer(rf"\b{re.escape(pre)}\d{{1,3}}\b", doc.lines[i]):
                t = m.group(0)
                if t in done:
                    continue
                done.add(t)
                if not any(re.search(rf"(^|/)tests/{t}_", f) for f in ctx.files):
                    doc.add(i, "P4", "warn", f"test id {t} matches no tests/{t}_* file")


def git(ctx_root: Path, *a: str) -> tuple[int, str]:
    try:
        r = subprocess.run(
            ["git", "-C", str(ctx_root), *a],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return r.returncode, r.stdout.strip()
    except Exception:
        return 127, ""


def check_verified_against(doc: Doc, ctx: Ctx):
    """`Verified against` is a free-form statement (commit, branch, dataset, environment: HANDOFF.md s4).

    It is never judged stale: any commit, including one that only edits docs, would make a SHA
    "behind", and the reader decides whether the world has moved. Only a SHA that names no commit at
    all is reported, as a warning (a shallow clone or rewritten history cannot tell a fabricated hash
    from a missing one, so it is not an error), and the enumeration-of-legs smell stays.
    """
    idx = [
        i
        for i in range(len(doc.lines))
        if doc.ok(i)
        and re.match(r"(?i)^\s*(?:[-*]\s+)?\*{0,2}verified against:?\*{0,2}:?", doc.lines[i])
    ]
    if not idx:
        return
    i = idx[0]
    val = re.sub(
        r"(?i)^\s*(?:[-*]\s+)?\*{0,2}verified against:?\*{0,2}:?", "", doc.lines[i]
    ).strip()
    if len(val) > 240 or val.count(";") >= 2 or val.count(",") >= 4:
        doc.add(
            i,
            "P3",
            "warn",
            "Verified against enumerates legs: one version + the gate command is enough",
        )
    if not ctx.git or not ctx.head:
        return
    _, shallow = git(ctx.root, "rev-parse", "--is-shallow-repository")
    if shallow == "true":
        return
    for sha in (
        t
        for t in re.findall(r"(?<![\w/.-])[0-9a-f]{7,40}(?![\w/-]|\.\w)", val)
        if re.search(r"\d", t)
    ):
        rc, _ = git(ctx.root, "cat-file", "-e", f"{sha}^{{commit}}")
        if rc != 0:
            doc.add(i, "P3", "warn", f"{sha} does not resolve to a commit")


# --------------------------------------------------------------------------- plan-guide rules
HDR_KEYS = ("status", "last updated", "verified against", "goal in one line")
STATUS_OK = re.compile(
    r"(?i)^(not started|in progress|blocked|needs-replan|done|abandoned|superseded by\b)"
)
NEXT_LABELS = ("start at", "done when", "watch out for", "reconsider if")
EXPL_LABELS = (
    "hypotheses",
    "cheapest experiment",
    "what would change my mind",
    "time-box",
    "start at",
)


def is_done_cell(c: str) -> bool:
    c = c.lower()
    return bool(re.match(r"\W*done\b", c)) and not re.search(
        r"unmeasured|partial|except|\bbut\b|\bnot\b", c
    )


def check_plan(doc: Doc, ctx: Ctx):
    n = len(doc.lines)
    a = doc.args
    eff = n
    while eff and not doc.lines[eff - 1].strip():
        eff -= 1
    if eff > a.max_lines:
        doc.add(
            0,
            "P1",
            "warn",
            f"{eff} lines > ~{a.max_lines}: guide says split details into linked files (soft target)",
        )
    top = next(
        (
            i
            for i, lvl, t in doc.heads
            if lvl == 2
            and re.match(
                r"(?i)(scope|increments|done|decisions|rejected|how to work|handoff|closing)", t
            )
        ),
        n,
    )
    if top > a.max_top:
        doc.add(
            0,
            "P1",
            "warn",
            f"top half is {top} lines (> {a.max_top}): Summary/Next move must fit 1-2 screens",
        )
    hdr = [i for i in range(n) if doc.ok(i) and doc.sec[i] == ""]
    status_val = ""
    for key in HDR_KEYS:
        hits = [i for i in hdr if re.match(rf"(?i)^\s*(?:[-*]\s+)?\*{{0,2}}{key}\b", doc.lines[i])]
        if not hits:
            doc.add(0, "P2", "error", f"missing header field: {key}")
        for j in hits[1:]:
            doc.add(j, "P2", "error", f"duplicate header field: {key}")
        if key == "status" and hits:
            status_val = re.sub(
                r"(?i)^\s*(?:[-*]\s+)?\*{0,2}status:?\*{0,2}:?\s*", "", doc.lines[hits[0]]
            )
            status_val = status_val.strip("*` <>")
            if not STATUS_OK.match(status_val):
                doc.add(
                    hits[0], "P2", "error", f'status not in the allowed set: "{status_val[:30]}"'
                )
    if "docs/HANDOFF.md" not in "\n".join(doc.lines[:15]):
        doc.add(0, "P2", "error", "plan must reference docs/HANDOFF.md near the top")
    terminal = bool(TERMINAL.match(status_val))
    check_verified_against(doc, ctx)

    nm, cq, ex = (
        doc.in_sec(r"^next move"),
        doc.in_sec(r"^current question"),
        doc.in_sec(r"^exit criteria"),
    )
    if not terminal:
        if nm and cq:
            doc.add(nm[0], "P7", "error", "both Next move and Current question: pick one")
        elif not nm and not cq:
            doc.add(0, "P7", "error", "no Next move (or Current question for an exploration plan)")
    if nm:
        body = "\n".join(doc.lines[i] for i in nm).lower()
        if body.count("do this next:") != 1:
            doc.add(nm[0], "P7", "error", "Next move needs exactly one 'Do this next:'")
        for lab in NEXT_LABELS:
            if lab not in body:
                doc.add(nm[0], "P7", "error", f"Next move missing '{lab}'")
    if cq:
        body = "\n".join(doc.lines[i] for i in cq).lower()
        for lab in EXPL_LABELS:
            if lab not in body:
                doc.add(cq[0], "P7", "error", f"Current question missing '{lab}'")
        if body.count("[hypothesis]") < 2:
            doc.add(cq[0], "P7", "warn", "exploration needs at least two [hypothesis] items")

    boxes = [
        (s, t)
        for s, _e, t in doc.items()
        if s in set(ex) and re.match(r"^\s*[-*]\s+\[[ xX]\]", doc.lines[s])
    ]
    if not ex:
        doc.add(0, "P9", "error", "missing Exit criteria section")
    elif not boxes:
        doc.add(ex[0], "P9", "error", "Exit criteria has no checkbox items")
    for s, t in boxes:
        if not (
            CODE_SPAN.search(t)
            or LINK.search(t)
            or re.search(r"(?i)review|sign(?:ed)?[- ]?off|approv", t)
        ):
            doc.add(s, "P9", "warn", "exit criterion names no command, path, link or reviewer")
    for i in ex:
        for m in re.finditer(
            r"(?i)\b(?:works? well|looks? good|cleaned? up|mostly (?:done|finished|works)|"
            r"good enough|should work)\b",
            doc.prose(i),
        ):
            doc.add(i, "P9", "error", f"weak exit criterion: {m.group(0)}")
    if (
        boxes
        and all(re.match(r"^\s*[-*]\s+\[[xX]\]", doc.lines[s]) for s, _ in boxes)
        and not terminal
    ):
        doc.add(
            0, "P8", "warn", "all exit criteria ticked but status is not done: close the plan out"
        )

    for i in doc.in_sec(r"open questions|risks"):
        l = doc.lines[i]
        if (
            re.search(
                r"(?i)\b(?:unmeasured|flak\w*|exceeds? (?:the )?(?:session|window|time)|time ?outs?|racecheck|"
                r"intermittent)\b",
                l,
            )
            and not (FLAKE_REF.search(l) or re.search(r"\bissue\s+\S+", l))
            and not HEAD.match(l)
        ):
            doc.add(i, "P5", "error", "tooling/flake observation needs an issue link")

    status_tables = [t for t in doc.tables() if any("status" in h for h in t.header)]
    stat_map: dict[str, str] = {}
    for t in status_tables:
        col = next(k for k, h in enumerate(t.header) if "status" in h)
        for idx, cells in t.rows:
            if len(cells) > col and re.fullmatch(r"[A-Za-z]+\d+[a-z]?", cells[0].strip("*` ")):
                stat_map[cells[0].strip("*` ")] = cells[col]
                if (
                    terminal
                    and status_val.lower().startswith("done")
                    and not is_done_cell(cells[col])
                ):
                    doc.add(idx, "P8", "error", f"plan is done but {cells[0]} is not done")
    sm = doc.in_sec(r"^summary")
    if sm and stat_map:
        text = " ".join(doc.lines[i].strip() for i in sm if not HEAD.match(doc.lines[i]))
        for sent in re.split(r"(?<=[.;])\s+", text):
            if not re.search(
                r"(?i)\b(?:landed|done|complete[d]?|merged|shipped|finished|green|matches|works)\b",
                sent,
            ):
                continue
            if re.search(
                r"(?i)\b(?:not|unmeasured|unverified|pending|partial(?:ly)?|yet|except|incomplete|red|"
                r"blocked|failing|in progress|todo)\b",
                sent,
            ):
                continue
            for iid, st in stat_map.items():
                if re.search(rf"(?<![\w]){re.escape(iid)}(?![\w])", sent) and not is_done_cell(st):
                    doc.add(
                        sm[0],
                        "P6",
                        "error",
                        f'Summary says {iid} landed/done but Increments says "{st[:40]}"',
                    )
    if terminal and status_val.lower().startswith("done"):
        for i in ex:
            if re.match(r"^\s*[-*]\s+\[ \]", doc.lines[i]):
                doc.add(i, "P8", "error", "plan is done but an exit criterion is unchecked")
        for t in doc.tables():
            if re.search(r"open|risk", doc.sec[t.start]) and t.rows:
                doc.add(t.start, "P8", "error", "plan is done but Open questions still has rows")
    if status_val.lower().startswith("superseded") and not (
        LINK.search(status_val) or re.search(r"\S+\.md", status_val)
    ):
        doc.add(0, "P8", "error", "superseded status needs a link to the new plan")

    for i in range(n):
        if doc.ok(i) and not HEAD.match(doc.lines[i]):
            for m in re.finditer(
                r"<(?!/?(?:br|details|summary|code|kbd|sub|sup|a|img|p|b|i|em|strong|ul|ol|li|table|"
                r"tr|td|th|pre|span|div)\b)(?:[A-Za-z][^<>\n]{1,60}|\.\.\.)>",
                doc.prose(i),
            ):
                doc.add(i, "P10", "error", f"unfilled template placeholder: {m.group(0)}")


# --------------------------------------------------------------------------- driver
def lint(doc: Doc, ctx: Ctx) -> list[Finding]:
    run_patterns(doc)
    for fn in (
        check_shas,
        check_headings,
        check_code_spans,
        check_fences,
        check_numeric_tables,
        check_long_items,
        check_urls,
        check_milestones,
        check_nongoals,
        check_ids_and_owners,
    ):
        fn(doc)
    check_pointers(doc, ctx)
    if doc.plan:
        check_plan(doc, ctx)
    a = doc.args
    sel = set(a.select.split(",")) if a.select else None
    ign = set(filter(None, a.ignore.split(",")))
    out, seen = [], set()
    for f in doc.findings:
        key = (f.line, f.rule, f.msg)
        if key in seen or f.rule in ign or (sel and f.rule not in sel):
            continue
        seen.add(key)
        out.append(f)
    return sorted(out, key=lambda f: (f.line, f.rule))


def build_ctx(root: Path, args) -> Ctx:
    rc, out = git(root, "ls-files", "--cached", "--others", "--exclude-standard")
    if rc == 0 and out:
        files = set(out.splitlines())
        have_git = True
    else:
        have_git, files = False, set()
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d not in {".git", "target", "node_modules", ".venv"}]
            files.update(
                os.path.relpath(os.path.join(dp, f), root).replace(os.sep, "/") for f in fn
            )
    dirs = set()
    for f in files:
        parts = f.split("/")[:-1]
        dirs.update("/".join(parts[:k]) for k in range(1, len(parts) + 1))
    head = git(root, "rev-parse", "HEAD")[1] if have_git else None
    return Ctx(root, files, dirs, head or None, have_git, args)


def is_plan_doc(rel: str, text: str, args) -> bool:
    if args.plan:
        return True
    base = os.path.basename(rel)
    if fnmatch.fnmatch(base, "PLAN*.md") or "/plans/" in "/" + rel:
        return True
    m = re.search(r"^#\s+(.*)$", text, re.MULTILINE)
    return bool(m and m.group(1).lower().startswith("plan"))


DEFAULT_GLOBS = [
    "AGENTS.md",
    "docs/ARCHITECTURE.md",
    "PLAN*.md",
    "plans/**/*.md",
    "docs/plans/**/*.md",
    "docs/design/**/*.md",
    "docs/**/*DESIGN*.md",
]
DEFAULT_EXCLUDE = [
    "docs/performance/*",
    "docs/research/*",
    "docs/adr/*",
    "docs/design/*",
    "docs/guides/*",
    "docs/reference/*",
    "docs/runbooks/*",
    "docs/postmortems/*",
]


# Findings that are correct sentences in the document. Keyed by (file, rule, message), so an
# entry covers every identical finding in that file and survives line shifts. An entry that
# matches nothing is reported as W1.
LINT_IGNORE: dict[tuple[str, str, str], str] = {
    # example:
    #    ("AGENTS.md", "H7", 'absolute path of this machine: "/mnt/xpg/work/ninfer"'):
    #        "the oracle checkout is a contract fact; xtask resolves the same path",
}


def apply_ignores(findings, linted, args, table=None):
    table = LINT_IGNORE if table is None else table
    used, kept = set(), []
    for f in findings:
        k = (f.path, f.rule, f.msg)
        if k in table:
            used.add(k)
        else:
            kept.append(f)
    # Under --select/--ignore the findings are pre-filtered, so "unused" would be a false alarm.
    if not args.select and not args.ignore:
        for k in table:
            if k[0] in linted and k not in used:
                kept.append(
                    Finding(k[0], 0, "W1", "warn", f"stale LINT_IGNORE entry [{k[1]}]: {k[2][:60]}")
                )
    return kept


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("paths", nargs="*")
    p.add_argument("--root", help="repo root (default: git toplevel or cwd)")
    p.add_argument("--plan", action="store_true", help="treat every file as a plan")
    p.add_argument("--select", default="", help="comma-separated rule ids to run")
    p.add_argument("--ignore", default="", help="comma-separated rule ids to skip")
    p.add_argument("--strict", action="store_true", help="warnings fail the run")
    p.add_argument("--format", choices=["text", "github", "json"], default="text")
    p.add_argument("--max-lines", type=int, default=200)
    p.add_argument(
        "--max-top", type=int, default=100, help="max lines before the first non-core H2"
    )
    p.add_argument("--max-fence", type=int, default=8)
    p.add_argument(
        "--skip-section",
        default=r"^documentation hygiene$",
        help="regex of headings whose section is skipped",
    )
    p.add_argument(
        "--sha-ok-sections",
        action="append",
        default=None,
        help="section-name substring where SHAs are allowed (default: increments, done in plans; none elsewhere)",
    )
    p.add_argument("--allow-domain", action="append", default=[])
    p.add_argument(
        "--milestone-re",
        default=r"\b[GMP]\d+[a-z]?\b",
        help="milestone-ID regex for non-plan docs ('' = off)",
    )
    p.add_argument(
        "--test-id-prefix",
        default="k",
        help="test id prefix, e.g. k -> k27 -> tests/k27_*.rs ('' = off)",
    )
    p.add_argument("--exclude", action="append", default=list(DEFAULT_EXCLUDE))
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--list-rules", action="store_true")
    return p


def discover(root: Path, args) -> list[Path]:
    found: list[Path] = []
    for g in DEFAULT_GLOBS:
        found += [Path(x) for x in glob.glob(str(root / g), recursive=True)]
    out = []
    for f in sorted(set(found)):
        rel = os.path.relpath(f, root).replace(os.sep, "/")
        if f.is_file() and not any(fnmatch.fnmatch(rel, e) for e in args.exclude):
            out.append(f)
    return out


# --------------------------------------------------------------------------- self-test
CONFORMING = """# Plan: demo

> Follows `docs/HANDOFF.md`.

- **Status:** in progress
- **Last updated:** 2026-10-11 by agent
- **Verified against:** `b480644`
- **Goal in one line:** port the kernel

## Summary
G1 landed. G2 in progress.

## Next move
**Do this next:** fix the thing.

- Start at: `real/file.rs`
- Done when: `cargo test foo` is green
- Watch out for: the table layout
- Reconsider if: the test is wrong

## Exit criteria
- [ ] `./scripts/check.sh` is green at the commit that closes the plan
- [ ] Leftover work moved to issues; `gh issue list` shows no unowned todos

## Increments
| # | Increment | Status | Verify with |
|---|-----------|--------|-------------|
| G1 | parser | done | `cargo test parser` |
| G2 | emitter | in progress | `cargo test emit` |

## Scope and constraints
- **Non-goals:** rewriting `legacy.rs`
"""

SELF_TESTS = [
    # (label, text, plan, must_fire, must_not_fire)
    (
        "conforming plan has no errors",
        CONFORMING,
        True,
        set(),
        {
            "H1",
            "H2",
            "H3",
            "H4",
            "H5",
            "H6",
            "H7",
            "H9",
            "P1",
            "P2",
            "P3",
            "P4",
            "P5",
            "P6",
            "P7",
            "P8",
            "P9",
            "P10",
            "S1",
        },
    ),
    (
        "L7: SHA outside header + this-session legs",
        "- built on top of `2df5ad4` this session\n",
        False,
        {"H1", "H3"},
        set(),
    ),
    (
        "L85/L160/L155: counts",
        "- done for the SwiGLU tiles (16 frozen records in `k22`) plus five gate-only mutants\n",
        False,
        {"H4"},
        set(),
    ),
    ("L110: arm count", "- CUDA C++ island transcription + five gate arms\n", False, {"H4"}, set()),
    (
        "L237: kernel count",
        "- Generating the eight `#[kernel]` entry points\n",
        False,
        {"H4"},
        set(),
    ),
    (
        "design fact tiles is not a count",
        "- all four `DV` tiles, with mutations\n",
        False,
        set(),
        {"H4"},
    ),
    (
        "L188-192: figures (incl. in backticks)",
        "- measured: 99.038% at `T=13`; `1.739e-1`, ~46 ms at 16 CTAs\n",
        False,
        {"H4"},
        set(),
    ),
    ("L270: ratio", "- the oxide is 13x slower than upstream\n", False, {"H4"}, set()),
    ("L185: upstream file:line", "- see `nvfp4_a4_mma.cuh:114`, `:241`\n", False, {"H5"}, set()),
    (
        "L214: quoted code",
        "- `x[t*C64 + c64]` and `(-p).mul_add(x, v)` and `Col{ptr = out + row, stride = rows}`\n",
        False,
        {"H5"},
        set(),
    ),
    (
        "pointers and commands are fine",
        "- run `cargo test parser::expr` or `xtask ptx-gate`; see `oxide/gdn_chunked.rs`\n",
        False,
        set(),
        {"H5"},
    ),
    (
        "L239: PTX operands",
        "- `cp_async_wait_group` and mma.sync.m16n8k16 operands\n",
        False,
        {"H5"},
        set(),
    ),
    (
        "L186: bug narrative",
        "- my bug: attempt 3 omitted the stage base, then I fixed it\n",
        False,
        {"H3"},
        set(),
    ),
    (
        "H2: superseded/strike/dated",
        "- ~~old~~ Superseded by X\n- 2026-10-11: did a thing\n",
        False,
        {"H2"},
        set(),
    ),
    (
        "H7: env snapshot",
        "- repo at /home/me/ninfer, driver 575.57, 40 GB free\n",
        False,
        {"H7"},
        set(),
    ),
    ("H6: log-style heading", "## Investigation notes\n", False, {"H6"}, set()),
    (
        "H9: duplicate id and mixed schemes",
        "| ID | x |\n|---|---|\n| G1 | a |\n| G1 | b |\n| 2 | c |\n",
        False,
        {"H9"},
        set(),
    ),
    ("H9: open decision with no owner", "- open decision: which layout\n", False, {"H9"}, set()),
    (
        "H9: open decision with owner is fine",
        "- open decision: which layout (owner: sam)\n",
        False,
        set(),
        {"H9"},
    ),
    (
        "P2: duplicate Goal block",
        CONFORMING.replace(
            "- **Goal in one line:** port the kernel",
            "- **Goal in one line:** port the kernel\n- **Goal in one line:** port the kernel",
        ),
        True,
        {"P2"},
        set(),
    ),
    (
        "P4: dangling docs/ARCHITECTURE.md",
        "See `docs/ARCHITECTURE.md` and `real/file.rs`.\n",
        False,
        {"P4"},
        set(),
    ),
    (
        "P5: flake without issue",
        "## Open questions and risks\n| Item | Owner |\n|---|---|\n| racecheck unmeasured | sam |\n",
        True,
        {"P5"},
        set(),
    ),
    (
        "P6: summary vs table",
        CONFORMING.replace("G1 landed. G2 in progress.", "The launcher have landed (G1, G2)."),
        True,
        {"P6"},
        set(),
    ),
    ("P7: no next move", CONFORMING.replace("## Next move", "## Misc"), True, {"P7"}, set()),
    (
        "P10: placeholder",
        CONFORMING.replace("port the kernel", "<what the task achieves>"),
        True,
        {"P10"},
        set(),
    ),
    (
        "P9: weak criterion",
        CONFORMING.replace("`./scripts/check.sh` is green", "it works well"),
        True,
        {"P9"},
        set(),
    ),
    # --- false positives reported against PLAN_PARITY.md (must stay silent) ---
    (
        "FP: [hypothesis] marker is not code",
        "- Unverified beliefs: mark inline as `[hypothesis]`\n",
        False,
        set(),
        {"H5"},
    ),
    (
        "FP: API routes are not code",
        "- Only `/health`, `/v1/models`, `/v1/chat/completions`.\n",
        False,
        set(),
        {"H5"},
    ),
    ("FP: bare figure is H4 only", "- gate threshold `99.5%`\n", False, {"H4"}, {"H5"}),
    (
        "FP: flake with a research pointer",
        "- contention flake, see docs/research/k18_argmax_mutation_flake.md\n",
        False,
        set(),
        {"H4"},
    ),
    ("flake without any pointer", "- this test is flaky in CI\n", False, {"H4"}, set()),
    (
        "FP: 'defect' as a constraint",
        "- the layout defect G6b's arms exist to catch\n",
        False,
        set(),
        {"H3"},
    ),
    (
        "bug story still flagged",
        "- a scale corruption that shows as uncorrelated outputs\n",
        False,
        {"H3"},
        set(),
    ),
    (
        "FP: 'this machine' constraint",
        "- neither card fits on this machine\n",
        False,
        set(),
        {"H7"},
    ),
    ("this machine + number", "- this machine has 2 GPUs\n", False, {"H7"}, set()),
    (
        "plan: SHA in Done is an evidence ref",
        CONFORMING + "\n## Done\n- parser - commit `abc1234`\n",
        True,
        set(),
        {"H1"},
    ),
    (
        "plan: SHA after Evidence:",
        CONFORMING + "\n## Rejected approaches\n- X - failed. Evidence: `abc1234`\n",
        True,
        set(),
        {"H1"},
    ),
    (
        "plan: SHA in Summary still flagged",
        CONFORMING.replace("G1 landed.", "G1 landed in abc1234."),
        True,
        {"H1"},
        set(),
    ),
    ("non-plan: SHA in Done still flagged", "## Done\n- thing `abc1234`\n", False, {"H1"}, set()),
    (
        "FP: allowed-set and source doc are not non-goals",
        CONFORMING.replace(
            "rewriting `legacy.rs`", "any API other than `/health`, per `AGENTS.md`"
        ).replace("G1 landed.", "G1 landed; serves `/health` per `AGENTS.md`."),
        True,
        set(),
        {"H8"},
    ),
    (
        "non-goal mentioned in Summary",
        CONFORMING.replace("G1 landed.", "G1 landed; touched `legacy.rs`."),
        True,
        {"H8"},
        set(),
    ),
    (
        "hygiene section is skipped",
        "## Documentation hygiene\n- Superseded, attempt 3, my bug\n",
        False,
        set(),
        {"H2", "H3"},
    ),
    (
        "FP: '**Non-goals.**' sentence form is the list",
        "# Contract\n\n**Non-goals.** Not ported: tensor parallelism; `MoE`; `mtp`.\n",
        False,
        set(),
        {"H8"},
    ),
    (
        "FP: shell fragments and find are commands",
        "- `2>&1 | tee build.log`, then `| head`; never `find /`\n",
        False,
        set(),
        {"H5"},
    ),
    (
        "FP: attribute, reference type, author identity",
        "- `#[repr(C)]`, `&str`, author `opencode <opencode@local>`\n",
        False,
        set(),
        {"H5"},
    ),
    (
        "PTX mnemonics outside the allowlist",
        "- `redux.sync.min.f32x2` and `fma.rn.bf16x2`\n",
        False,
        {"H5"},
        set(),
    ),
    (
        "FP: file names with dots are not PTX",
        "- see `docs/build-toolchain.md` and `rust-toolchain.toml`\n",
        False,
        set(),
        {"H5"},
    ),
]


def provenance_self_test(args) -> int:
    """`Verified against` must never go stale because of later commits, doc-only or not."""
    import tempfile

    def sh(root, *a):
        subprocess.run(
            ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *a],
            check=True,
            capture_output=True,
        )

    bad = 0
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        sh(root, "init", "-q")
        (root / "a.rs").write_text("fn a() {}\n")
        sh(root, "add", "-A")
        sh(root, "commit", "-q", "-m", "chore: a")
        sha = git(root, "rev-parse", "--short=10", "HEAD")[1]
        (root / "a.rs").write_text("fn a() { 1; }\n")
        sh(root, "commit", "-qam", "chore: change a referenced file")
        plan = CONFORMING.replace("`b480644`", f"`{sha}`").replace("`real/file.rs`", "`a.rs`")
        cases = [
            (
                "no stale error after a referenced file changed",
                plan,
                lambda f: not [x for x in f if x.rule == "P3"],
            ),
            (
                "free-form Verified against is accepted",
                plan.replace(f"`{sha}`", "branch main, dataset v2"),
                lambda f: not [x for x in f if x.rule == "P3"],
            ),
            (
                "unknown SHA is a warning, not an error",
                plan.replace(f"`{sha}`", "`deadbeef0`"),
                lambda f: [x.sev for x in f if x.rule == "P3"] == ["warn"],
            ),
        ]
        ctx = build_ctx(root, args)
        for label, text, ok in cases:
            found = lint(Doc(root / "T.md", "T.md", text, args, True), ctx)
            if ok(found):
                print(f"ok   P3: {label}")
            else:
                bad += 1
                print(
                    f"FAIL P3: {label}: {[(x.rule, x.sev, x.msg) for x in found if x.rule == 'P3']}"
                )
    return bad


def self_test() -> int:
    args = build_parser().parse_args([])
    # Hermetic: a root that cannot exist on disk, so fixtures never resolve a pointer against
    # the real working tree (docs/ARCHITECTURE.md exists in this repo; the P4 fixture needs it to
    # be absent from the fixture's file set, not from the machine).
    root = Path("<selftest-root>")
    ctx = Ctx(
        root,
        {
            "real/file.rs",
            "docs/HANDOFF.md",
            "scripts/check.sh",
            "oxide/gdn_chunked.rs",
            "legacy.rs",
        },
        set(),
        None,
        False,
        args,
    )
    bad = 0
    for label, text, plan, must, must_not in SELF_TESTS:
        doc = Doc(root / "T.md", "T.md", text, args, plan)
        rules = {f.rule for f in lint(doc, ctx)}
        miss, extra = must - rules, must_not & rules
        if miss or extra:
            bad += 1
            print(f"FAIL {label}: missing={sorted(miss)} unexpected={sorted(extra)}")
            for f in lint(Doc(root / "T.md", "T.md", text, args, plan), ctx):
                print(f"     {f.line}: [{f.rule}] {f.msg}")
        else:
            print(f"ok   {label}")

    tbl = {("T.md", "H5", "m1"): "r", ("T.md", "H5", "gone"): "r"}
    fs = [Finding("T.md", 1, "H5", "warn", "m1"), Finding("T.md", 2, "H5", "warn", "other")]
    out = apply_ignores(fs, {"T.md"}, args, tbl)
    want = ["other", "stale LINT_IGNORE entry [H5]: gone"]
    if [f.msg for f in out] != want:
        bad += 1
        print(f"FAIL ignore table: {[f.msg for f in out]}")
    else:
        print("ok   ignore table suppresses matches and reports stale entries")

    bad += provenance_self_test(args)

    if not all(r.strip() for r in LINT_IGNORE.values()):
        bad += 1
        print("FAIL LINT_IGNORE entry without a reason")
    else:
        print("ok   every LINT_IGNORE entry has a reason")

    print(f"{bad} self-test failure(s)" if bad else "all self-tests passed")
    return 1 if bad else 0


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.list_rules:
        for k, v in RULES.items():
            print(f"{k:4} {v}")
        return 0
    if args.self_test:
        return self_test()
    if args.root:
        root = Path(args.root).resolve()
    else:
        rc, top = git(Path.cwd(), "rev-parse", "--show-toplevel")
        root = Path(top) if rc == 0 and top else Path.cwd()
    ctx = build_ctx(root, args)
    paths = [Path(p).resolve() for p in args.paths] if args.paths else discover(root, args)
    if not paths:
        print("doclint: no documents found", file=sys.stderr)
        return 0
    all_f: list[Finding] = []
    linted: set[str] = set()
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8")
        except OSError as e:
            print(f"doclint: {p}: {e}", file=sys.stderr)
            return 2
        try:
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            linted.add(rel)
        except ValueError:
            rel = str(p)
        all_f += lint(Doc(p, rel, text, args, is_plan_doc(rel, text, args)), ctx)

    all_f = apply_ignores(all_f, linted, args)

    if args.format == "json":
        print(json.dumps([dataclasses.asdict(f) for f in all_f], indent=2))
    else:
        for f in all_f:
            if args.format == "github":
                lvl = "error" if f.sev == "error" else "warning"
                print(f"::{lvl} file={f.path},line={f.line}::[{f.rule}] {f.msg}")
            else:
                print(f"{f.path}:{f.line}: {f.sev} [{f.rule}] {f.msg}")
        e = sum(f.sev == "error" for f in all_f)
        print(
            f"\n{e} error(s), {len(all_f) - e} warning(s) in {len(paths)} file(s)", file=sys.stderr
        )
    bad = any(f.sev == "error" or (args.strict and f.sev == "warn") for f in all_f)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
