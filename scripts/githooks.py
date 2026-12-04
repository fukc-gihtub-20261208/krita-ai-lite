#!/usr/bin/env python3
"""Git hooks that enforce the mechanically checkable rules of AGENTS.md.

    python3 scripts/githooks.py install            once per clone
    python3 scripts/githooks.py check --all        audit the whole tree (CI)
    python3 scripts/githooks.py check --base REF   audit a branch against REF (CI)
    python3 scripts/githooks.py self-test          unit tests of the pure checks

Hooks (shims live in .githooks/):
  pre-commit  checks the staged change
  commit-msg  Conventional Commit subject, author identity
  pre-push    re-checks every pushed commit (so `commit --no-verify` does not
              slip through), blocks force-push and deletion of protected
              branches, then runs the gate command

Config: .githooks/config.toml (optional; every key has a default below).

Override: GITHOOKS_ALLOW=<check-id>[,<check-id>] downgrades those errors to
warnings for one invocation, e.g. a deliberate docs reorganisation:
    GITHOOKS_ALLOW=immutable,docs-layout git commit ...
Secrets, message, author, push, gate and conflict checks cannot be overridden.
A false-positive secret is waived in the linter config, never in the document:
`secret_allow` in .githooks/config.toml lists regexes matched against the added line.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import os
import posixpath
import re
import shlex
import string
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11: config file is ignored
    tomllib = None

ZERO = "0" * 40
ROOT = Path(".")

DEFAULTS: dict = {
    # AGENTS.md budgets. Total lines, and per-section lines for the sections
    # that grow. Over budget means: demote, do not raise the number.
    "agents_max_lines": 300,
    "agents_nested_max_lines": 150,
    # Some agent tools silently truncate instruction files (Codex at 32 KiB); lower for stricter tools.
    "agents_max_bytes": 32768,
    "where_to_look_max_rows": 15,
    "section_budgets": {
        "Boundaries": 40,
        "Conventions": 45,
        "Test design": 40,
        "Working protocol": 60,
        "Self-improvement": 60,
        "Gotchas": 30,
    },
    # Documents linted against the hygiene table (AGENTS.md at any depth too).
    "living_docs": [
        "docs/ARCHITECTURE.md",
        "docs/design/*.md",
        "docs/guides/*.md",
        "docs/reference/*.md",
        "docs/runbooks/*.md",
    ],
    # Documents that describe the rules and so quote the forbidden words; the hygiene lint skips them.
    "lint_exempt_files": ["docs/guides/writing-docs.md"],
    # Sections that describe the rules and so quote the forbidden words.
    "lint_exempt_sections": ["Documentation hygiene", "Editing this file"],
    # docs/ layout.
    "docs_dirs": [
        "adr",
        "design",
        "guides",
        "reference",
        "runbooks",
        "postmortems",
        "research",
        "performance",
        "assets",
    ],
    "docs_root_files": ["README.md", "ARCHITECTURE.md", "HANDOFF.md"],
    # Commits.
    "commit_types": ["feat", "fix", "docs", "refactor", "test", "chore"],
    "subject_max": 72,
    "author": "",  # e.g. "opencode <opencode@local>"; empty disables
    # Push.
    "protected_branches": ["main", "master"],
    "gate_command": [],  # e.g. ["./scripts/check.sh"]; run by pre-push
    # Files.
    "max_file_kb": 2048,
    "forbidden_paths": ["*.log", ".env", ".env.*", "*.pem", "id_rsa*"],
    # Regexes (matched against an added line) for known false-positive secrets. Waivers live here,
    # never as hints inside the documents or sources they apply to.
    "secret_allow": [],
}

# dir under docs/ -> record kind. These directories are history by design.
IMMUTABLE = {"adr": "adr", "postmortems": "dated", "research": "dated", "performance": "dated"}
NON_OVERRIDABLE = {"secrets", "message", "author", "push", "gate", "conflict"}


# --------------------------------------------------------------------------
# findings and git plumbing
# --------------------------------------------------------------------------


@dataclass
class Finding:
    check: str
    path: str
    msg: str
    severity: str = "error"
    line: int = 0

    def __str__(self) -> str:
        loc = self.path + (f":{self.line}" if self.line else "")
        return f"{self.severity}[{self.check}] {loc + ': ' if loc else ''}{self.msg}"


def run(*args: str, input: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        input=input,
        check=False,
        capture_output=True,
        text=True,
        errors="replace",
        cwd=ROOT,
    )


def git(*args: str, input: str | None = None) -> str:
    r = run(*args, input=input)
    if r.returncode:
        raise SystemExit(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def git_ok(*args: str) -> bool:
    return run(*args).returncode == 0


_empty_tree: str | None = None


def empty_tree() -> str:
    global _empty_tree
    if _empty_tree is None:
        _empty_tree = git("hash-object", "-t", "tree", "--stdin", input="").strip()
    return _empty_tree


def spec(rev: str, path: str) -> str:
    return f":{path}" if rev == "INDEX" else f"{rev}:{path}"


def show(rev: str, path: str) -> str | None:
    r = run("show", spec(rev, path))
    return r.stdout if r.returncode == 0 else None


def blob_size(rev: str, path: str) -> int:
    r = run("cat-file", "-s", spec(rev, path))
    return int(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip().isdigit() else 0


def diff_args(old: str, new: str) -> list[str]:
    return ["--cached", old] if new == "INDEX" else [old, new]


def diff_changes(old: str, new: str) -> list[tuple[str, str]]:
    toks = git("diff", "--name-status", "--no-renames", "-z", *diff_args(old, new)).split("\0")
    return [(toks[i][0], toks[i + 1]) for i in range(0, len(toks) - 1, 2)]


def added_lines(old: str, new: str):
    """Yield (path, lineno, text) for every added line."""
    path, ln, in_header = None, 0, False
    for line in git("diff", "-U0", "--no-renames", "--no-color", *diff_args(old, new)).splitlines():
        if line.startswith("diff --git"):
            in_header, path = True, None
        elif in_header:
            if line.startswith("+++ "):
                p = line[4:].split("\t")[0]
                path = None if p == "/dev/null" else (p.removeprefix("b/"))
            elif line.startswith("@@"):
                in_header = False
                m = re.match(r"@@ -\S+ \+(\d+)", line)
                ln = int(m.group(1)) if m else 0
        elif line.startswith("@@"):
            m = re.match(r"@@ -\S+ \+(\d+)", line)
            ln = int(m.group(1)) if m else 0
        elif line.startswith("+"):
            if path:
                yield path, ln, line[1:]
            ln += 1


_tree_cache: dict[str, tuple[set[str], set[str]]] = {}


def tree(rev: str) -> tuple[set[str], set[str]]:
    """(files, directories) of a tree, from the index or a revision."""
    if rev not in _tree_cache:
        out = (
            git("ls-files", "-z")
            if rev == "INDEX"
            else git("ls-tree", "-r", "--name-only", "-z", rev)
        )
        files = {p for p in out.split("\0") if p}
        dirs = {posixpath.dirname(p) for p in files}
        for d in list(dirs):
            while d:
                dirs.add(d)
                d = posixpath.dirname(d)
        _tree_cache[rev] = (files, dirs)
    return _tree_cache[rev]


# --------------------------------------------------------------------------
# markdown scanning
# --------------------------------------------------------------------------


@dataclass
class Ctx:
    fence: bool = False
    lang: str = ""
    comment: bool = False
    h2: str = ""


def scan(text: str):
    """Yield (lineno, line, Ctx), tracking fences, HTML comments and the current H2."""
    fence, lang, comment, h2 = False, "", False, ""
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if fence:
            yield i, line, Ctx(True, lang, False, h2)
            if s.startswith("```"):
                fence = False
            continue
        if comment:
            yield i, line, Ctx(False, "", True, h2)
            if "-->" in line:
                comment = False
            continue
        if s.startswith("```"):
            fence, lang = True, s[3:].strip().lower()
            yield i, line, Ctx(True, lang, False, h2)
            continue
        if "<!--" in line and "-->" not in line:
            comment = True
            yield i, line, Ctx(False, "", True, h2)
            continue
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if m and len(m.group(1)) <= 2:
            h2 = m.group(2) if len(m.group(1)) == 2 else ""
        yield i, line, Ctx(False, "", False, h2)


def mask_code(line: str) -> str:
    return re.sub(r"`[^`]*`", lambda m: " " * len(m.group()), line)


def section_key(title: str) -> str:
    return re.sub(r"\s*\((core|optional)[^)]*\)\s*$", "", title).strip()


def section_sizes(text: str) -> dict[str, int]:
    """Line count of every heading's section (heading to next heading of same or higher level)."""
    heads: list[tuple[int, str, int]] = []
    for i, line, ctx in scan(text):
        if ctx.fence or ctx.comment:
            continue
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if m:
            heads.append((len(m.group(1)), section_key(m.group(2)), i))
    total = len(text.splitlines())
    sizes: dict[str, int] = {}
    for idx, (lvl, key, start) in enumerate(heads):
        end = total + 1
        for lvl2, _, start2 in heads[idx + 1 :]:
            if lvl2 <= lvl:
                end = start2
                break
        sizes[key] = end - start
    return sizes


# --------------------------------------------------------------------------
# pure checks (unit-tested by self-test)
# --------------------------------------------------------------------------

SUPERSEDED = re.compile(r"^Superseded by: [\w.\-]+\.md\s*$")
ADR_STATUS = re.compile(r"^(proposed|accepted|rejected|superseded by \d{4})$", re.IGNORECASE)
DATED = re.compile(r"^(\d{4})-(\d{2})-(\d{2})_([a-z0-9]+(?:_[a-z0-9]+)*)\.md$")
ADR_NAME = re.compile(r"^(\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
KEBAB = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def judge_dated_edit(old: str, new: str) -> str | None:
    """A dated record may gain exactly one `Superseded by: <file>.md` line near the top."""
    o, n = old.splitlines(), new.splitlines()
    if len(n) != len(o) + 1:
        return "dated records are immutable; the only permitted edit is adding one 'Superseded by: <file>.md' line"
    ins = next((i for i in range(len(n)) if n[:i] == o[:i] and n[i + 1 :] == o[i:]), None)
    if ins is None:
        return "dated records are immutable; the only permitted edit is adding one 'Superseded by: <file>.md' line"
    if not SUPERSEDED.match(n[ins]):
        return f"the added line must read 'Superseded by: <file>.md', got {n[ins]!r}"
    if ins > 4:
        return "the 'Superseded by:' header must sit in the first 5 lines"
    if any(SUPERSEDED.match(line) for line in o):
        return "record is already marked superseded"
    return None


def judge_adr_edit(old: str, new: str) -> str | None:
    """An ADR may change only its Status line, to a valid status."""
    o, n = old.splitlines(), new.splitlines()
    if len(o) != len(n):
        return "ADRs are immutable except the Status line; supersede with a new ADR instead"
    diff = [i for i in range(len(o)) if o[i] != n[i]]
    if not diff:
        return None
    if len(diff) > 1 or not (o[diff[0]].startswith("Status:") and n[diff[0]].startswith("Status:")):
        return "ADRs are immutable except the Status line; supersede with a new ADR instead"
    value = n[diff[0]].split(":", 1)[1].strip()
    if not ADR_STATUS.match(value):
        return f"invalid ADR status {value!r} (proposed | accepted | rejected | superseded by NNNN)"
    return None


def validate_name(dirname: str, parts: list[str], today: dt.date) -> list[str]:
    """Filename rules for a new file under docs/<dirname>/. `parts` is the path below docs/<dirname>/."""
    errs: list[str] = []
    fname = parts[-1]
    if dirname in IMMUTABLE:
        if len(parts) != 1:
            errs.append("records are flat: no subdirectories")
        if not fname.endswith(".md"):
            errs.append("records are single markdown files; put raw data inline or in assets/")
            return errs
    if dirname == "assets":
        return errs
    if not fname.endswith(".md"):
        errs.append("docs are markdown; images and other files go in docs/assets/")
        return errs
    if fname.lower() in ("readme.md", "index.md"):
        errs.append("no index files below docs/README.md; `ls` is the index")
        return errs
    if IMMUTABLE.get(dirname) == "dated":
        m = DATED.match(fname)
        if not m:
            errs.append("name must be YYYY-MM-DD_snake_case_title.md")
            return errs
        try:
            d = dt.date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return errs + [f"{m[1]}-{m[2]}-{m[3]} is not a valid date"]
        if d > today + dt.timedelta(days=1):
            errs.append("date is in the future; use the day the event or measurement happened")
        words = m[4].split("_")
        if not 3 <= len(words) <= 6:
            errs.append(
                f"title has {len(words)} words; use 3 to 6 naming the subject and the question"
            )
    elif dirname == "adr":
        if not ADR_NAME.match(fname):
            errs.append("name must be NNNN-kebab-title.md (zero-padded number)")
    else:
        for seg in parts[:-1] + [fname[:-3]]:
            if not KEBAB.match(seg):
                errs.append(f"{seg!r} must be kebab-case")
    return errs


def _placeholder(s: str) -> bool:
    s = s.strip()
    return not s or bool(re.fullmatch(r"<[^<>]*>", s)) or s.upper() in ("TODO", "TBD")


# `optional` sections may be omitted; when present they must be in order and filled.
SPECS = {
    "performance": {
        "keys": ["Question", "Result"],
        "sections": ["Protocol", "Data", "Confounds"],
        "protocol": [
            "Machine",
            "Code",
            "Input",
            "Cache/warm state",
            "Timing",
            "Timed region",
            "Reference",
        ],
    },
    "research": {
        "keys": ["Question", "Conclusion"],
        "sections": ["Evidence", "Ruled out", "Consequence"],
    },
    "postmortems": {
        "keys": ["Summary", "Status", "Class", "Tags"],
        "sections": ["Impact", "Timeline", "Root cause", "What went well / badly", "Action items"],
        "optional": ["Timeline"],  # a rule or process failure has no operational timeline
    },
    "adr": {
        "keys": ["Status", "Date"],
        "sections": ["Context", "Decision", "Consequences", "Alternatives considered"],
    },
    "design": {"keys": ["Status"], "sections": []},
}
POSTMORTEM_STATUS = {"draft", "reviewed", "actions complete"}
# Root-cause classes of AGENTS.md "Self-improvement"; a repeated class means a missing mechanism.
POSTMORTEM_CLASSES = {
    "missing-rule",
    "ignored-rule",
    "ambiguous",
    "no-tool",
    "no-knowledge",
    "fragile-design",
    "bug",
}


def header_keys(text: str) -> dict[str, str]:
    """`Key: value` lines before the first '## ' section (fences ignored)."""
    keys: dict[str, str] = {}
    for line in text.splitlines():
        if re.match(r"^##\s", line):
            break
        m = re.match(r"^([A-Z][\w /]*):\s*(.*)$", line)
        if m and m[1] not in keys:
            keys[m[1]] = m[2]
    return keys


def validate_record(dirname: str, fname: str, text: str) -> list[str]:
    """Template conformance of a record: required keys, sections in order, no placeholders."""
    sp = SPECS.get(dirname)
    if sp is None:
        return []
    errs: list[str] = []
    pre: list[str] = []
    secs: dict[str, list[str]] = {}
    order: list[str] = []
    cur, fence = None, False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            cur = m.group(1)
            order.append(cur)
            secs[cur] = []
        elif cur is None:
            pre.append(line)
        else:
            secs[cur].append(line)
    if not pre or not pre[0].startswith("# "):
        errs.append("first line must be a '# Title' heading")
    keys: dict[str, str] = {}
    for line in pre:
        m = re.match(r"^([A-Z][\w /]*):\s*(.*)$", line)
        if m and m[1] not in keys:
            keys[m[1]] = m[2]
    for k in sp["keys"]:
        if k not in keys or _placeholder(keys[k]):
            errs.append(f"missing or unfilled '{k}:' line before the first section")
    idx = []
    for name in sp["sections"]:
        if name not in secs:
            if name not in sp.get("optional", []):
                errs.append(f"missing section '## {name}'")
            continue
        idx.append(order.index(name))
        if all(_placeholder(x) for x in secs[name]):
            errs.append(f"section '## {name}' is empty or unfilled")
    if idx != sorted(idx):
        errs.append("sections are out of order; follow the template")
    for key in sp.get("protocol", []):
        found = [
            re.match(rf"^\s*-\s*{re.escape(key)}:\s*(.*)$", x) for x in secs.get("Protocol", [])
        ]
        vals = [m[1] for m in found if m]
        if not vals or _placeholder(vals[0]):
            errs.append(
                f"Protocol is missing or has an unfilled '{key}'; a measurement without it is not a measurement"
            )
    status = keys.get("Status", "").strip()
    if dirname == "design" and status and status.lower() != "proposed":
        errs.append(
            "design docs carry 'Status: Proposed'; when built, move the truth to architecture/reference, record an ADR, delete the doc"
        )
    if dirname == "postmortems":
        if status and status.lower() not in POSTMORTEM_STATUS:
            errs.append(f"postmortem Status must be one of {sorted(POSTMORTEM_STATUS)}")
        cls = keys.get("Class", "").strip()
        if cls and not _placeholder(cls) and cls not in POSTMORTEM_CLASSES:
            errs.append(f"postmortem Class must be one of {sorted(POSTMORTEM_CLASSES)}")
    if dirname == "adr":
        if status and not ADR_STATUS.match(status):
            errs.append(
                f"invalid ADR status {status!r} (proposed | accepted | rejected | superseded by NNNN)"
            )
        d = keys.get("Date", "")
        if d and not _placeholder(d):
            try:
                dt.date.fromisoformat(d.strip())
            except ValueError:
                errs.append("ADR Date must be YYYY-MM-DD")
        m = re.match(r"^# (\d{4}): \S", pre[0]) if pre else None
        n = ADR_NAME.match(fname)
        if not m:
            errs.append("ADR title must read '# NNNN: <decision>'")
        elif n and m[1] != n[1]:
            errs.append(f"ADR title number {m[1]} does not match filename number {n[1]}")
    return errs


def check_recurrence(text: str, files: set[str]) -> list[str]:
    """A postmortem's optional 'Recurrence of:' must name an existing earlier postmortem (or be absent / none)."""
    v = header_keys(text).get("Recurrence of", "").strip()
    if _placeholder(v) or v.lower() in ("none", "n/a"):
        return []
    if not DATED.match(v):
        return [
            f"'Recurrence of:' must name a postmortem file YYYY-MM-DD_snake_title.md, got {v!r}"
        ]
    if f"docs/postmortems/{v}" not in files:
        return [f"'Recurrence of:' target {v} does not exist in docs/postmortems/"]
    return []


SHA_RX = re.compile(r"\b[0-9a-f]{7,40}\b")
SHA_OK_LINE = re.compile(
    r"^\s*(Verified against|Evidence)\b|Verify with|\bcommit\s+[0-9a-f]{7}", re.IGNORECASE
)
PLACEHOLDER_RX = re.compile(r"<(?!https?:|mailto:|!--|/)[A-Za-z][^<>\n]{2,}>")


@dataclass
class Rule:
    id: str
    rx: re.Pattern
    msg: str
    sev: str = "error"
    skip_if: re.Pattern | None = None


RULES = [
    Rule(
        "superseded",
        re.compile(r"\b(superseded|corrected|retracted|errata|erratum)\b", re.IGNORECASE),
        "annotated history: delete the stale text and write the current truth once (history is `git log -p`)",
    ),
    Rule(
        "strikethrough",
        re.compile(r"~~[^~]+~~"),
        "strikethrough is annotation: delete the stale text",
    ),
    Rule(
        "status",
        re.compile(
            r"\b(last commit|\d+\s+tests?\s+(pass|passing|green)|tests? (are )?green)\b",
            re.IGNORECASE,
        ),
        "per-commit status belongs in `git log` / CI output; link the gate command instead",
    ),
    Rule(
        "narrative",
        re.compile(r"\b(my (bug|mistake|fault)|attempt \d+)\b", re.IGNORECASE),
        "debugging narrative belongs in the fix's commit message plus a regression test",
    ),
    Rule(
        "volatile",
        re.compile(r"\b(currently|at the moment|as of (now|today)|nowadays)\b", re.IGNORECASE),
        "volatile phrasing; state only facts that stay true",
        "warning",
    ),
    Rule(
        "machine-path",
        re.compile(r"(?<![\w.~])/(home|Users|mnt|opt|srv)/[\w.\-]+|\b[A-Za-z]:\\Users\\"),
        "absolute machine path; environment snapshots belong in doctor output",
        "warning",
    ),
    Rule(
        "measurement",
        re.compile(r"\b\d+(\.\d+)?\s?[x\u00d7](?!\w)"),
        "looks like a measurement; link its docs/performance/ record",
        "warning",
        skip_if=re.compile(r"docs/performance/"),
    ),
]


def lint_text(path: str, text: str, cfg: dict, is_agents: bool = False) -> list[Finding]:
    """Documentation-hygiene lint. Skips fences, HTML comments, and rule-describing sections."""
    out: list[Finding] = []
    exempt = tuple(cfg["lint_exempt_sections"])
    for ln, line, ctx in scan(text):
        if ctx.fence or ctx.comment or (ctx.h2 and ctx.h2.startswith(exempt)):
            continue
        masked = mask_code(line)
        for r in RULES:
            if r.rx.search(masked) and not (r.skip_if and r.skip_if.search(line)):
                out.append(Finding("hygiene", path, f"{r.id}: {r.msg}", r.sev, ln))
        for m in SHA_RX.finditer(line):
            tok = m.group()
            if not (re.search(r"\d", tok) and re.search(r"[a-f]", tok)):
                continue
            if path.startswith("docs/design/") and SHA_OK_LINE.search(line):
                continue
            out.append(
                Finding(
                    "hygiene",
                    path,
                    f"sha: commit SHA {tok[:12]} as provenance; use `git log`/`git blame` or cite the test",
                    "error",
                    ln,
                )
            )
            break
        if is_agents and PLACEHOLDER_RX.search(masked):
            out.append(Finding("template", path, "unfilled <placeholder>", "error", ln))
    return out


def check_agents_budget(path: str, text: str, cfg: dict) -> list[Finding]:
    nested = posixpath.dirname(path) != ""
    cap = cfg["agents_nested_max_lines"] if nested else cfg["agents_max_lines"]
    n = len(text.splitlines())
    out: list[Finding] = []
    triage = (
        "triage in order: delete rules a tool now enforces; delete rules whose cause is gone; merge duplicates; "
        "move area-scoped rules to a nested AGENTS.md; move procedures to docs/guides/, lookup facts to docs/reference/, "
        "per-module specs to doc comments + tests; leave a one-line pointer under 'Where to look'"
    )
    if n > cap:
        out.append(Finding("budget", path, f"{n} lines exceeds the {cap}-line budget; {triage}"))
    elif n > cap * 0.9:
        out.append(
            Finding(
                "budget",
                path,
                f"{n} of {cap} lines: near budget; one rule in means one out",
                "warning",
            )
        )
    nbytes = len(text.encode("utf-8"))
    if nbytes > cfg["agents_max_bytes"]:
        out.append(
            Finding(
                "budget",
                path,
                f"{nbytes} bytes exceeds agents_max_bytes={cfg['agents_max_bytes']}; tools that truncate instruction files drop the end of the file silently",
            )
        )
    rows = where_to_look_rows(text)
    if rows > cfg["where_to_look_max_rows"]:
        out.append(
            Finding(
                "budget",
                path,
                f"'Where to look' has {rows} rows, max {cfg['where_to_look_max_rows']}; link fewer, higher-value docs and index the rest from docs/README.md or a nested AGENTS.md",
            )
        )
    sizes = section_sizes(text)
    for key, cap_s in cfg["section_budgets"].items():
        if sizes.get(key, 0) > cap_s:
            out.append(
                Finding(
                    "budget",
                    path,
                    f"section '{key}' is {sizes[key]} lines, budget {cap_s}; {triage}",
                )
            )
    return out


def where_to_look_rows(text: str) -> int:
    lines = text.splitlines()
    start, level = None, 0
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+Where to look\b", line)
        if m:
            start, level = i, len(m.group(1))
            break
    if start is None:
        return 0
    rows = 0
    for line in lines[start + 1 :]:
        m = re.match(r"^(#{1,6})\s", line)
        if m and len(m.group(1)) <= level:
            break
        rows += line.lstrip().startswith("|")
    return max(rows - 2, 0)  # header and separator


def link_targets(path: str, text: str) -> set[str]:
    """Repo paths a markdown file points at, via links or backticked paths."""
    out: set[str] = set()
    base = posixpath.dirname(path)
    for _, line, ctx in scan(text):
        if ctx.fence or ctx.comment:
            continue
        for m in re.finditer(r"\]\(([^)\s#?]+)", line):
            t = m.group(1)
            if not re.match(r"^[a-z][a-z0-9+.\-]*:", t, re.IGNORECASE):
                out.add(posixpath.normpath(posixpath.join(base, t)))
        for m in re.finditer(r"`([^`\s]+)`", line):
            t = m.group(1).rstrip("/")
            out.add(posixpath.normpath(t))
            out.add(posixpath.normpath(posixpath.join(base, t)))
    return out


def looks_like_path(tok: str) -> bool:
    if not re.fullmatch(r"\.?/?[\w.\-]+(/[\w.\-]+)+/?", tok) or tok.startswith(("/", "~", "-")):
        return False
    last = tok.rstrip("/").rsplit("/", 1)[-1]
    return tok.endswith("/") or "." in last or tok.startswith("./")


def check_agent_paths(
    path: str, text: str, files: set[str], dirs: set[str], cfg: dict
) -> list[Finding]:
    """Every repo path or script named in AGENTS.md must exist (stale references are how these files rot)."""
    out: list[Finding] = []
    base = posixpath.dirname(path)
    exempt = tuple(cfg["lint_exempt_sections"])

    def exists(tok: str) -> bool:
        for cand in {
            posixpath.normpath(tok.rstrip("/")),
            posixpath.normpath(posixpath.join(base, tok.rstrip("/"))),
        }:
            if cand in files or cand in dirs:
                return True
        return False

    for ln, line, ctx in scan(text):
        if ctx.comment or (ctx.h2 and ctx.h2.startswith(exempt)):
            continue
        if ctx.fence:
            if ctx.lang in ("sh", "bash", "shell", "console") and not line.strip().startswith(
                "```"
            ):
                try:
                    toks = shlex.split(line.split(" #")[0])
                except ValueError:
                    continue
                for tok in toks:
                    if re.search(r"[<>*{}$|=]", tok) or tok.startswith("-"):
                        continue
                    if (
                        ("/" in tok or tok.endswith((".py", ".sh")))
                        and looks_like_path(tok.lstrip("./") and tok)
                        and not exists(tok)
                    ):
                        out.append(
                            Finding(
                                "paths", path, f"command references missing file {tok}", "error", ln
                            )
                        )
                        break
            continue
        for m in re.finditer(r"`([^`\s]+)`", line):
            tok = m.group(1)
            if looks_like_path(tok) and not exists(tok):
                sev = "warning" if tok.endswith("/") else "error"
                out.append(
                    Finding(
                        "paths",
                        path,
                        f"references missing {'directory' if tok.endswith('/') else 'file'} {tok}",
                        sev,
                        ln,
                    )
                )
    return out


def check_links(path: str, text: str, files: set[str], dirs: set[str]) -> list[Finding]:
    out: list[Finding] = []
    for ln, line, ctx in scan(text):
        if ctx.fence or ctx.comment:
            continue
        for m in re.finditer(r"\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", mask_code(line)):
            t = m.group(1)
            if re.match(r"^[a-z][a-z0-9+.\-]*:", t, re.IGNORECASE) or t.startswith("#"):
                continue
            t = re.split(r"[#?]", t, 1)[0]
            if not t:
                continue
            target = (
                posixpath.normpath(t.lstrip("/"))
                if t.startswith("/")
                else posixpath.normpath(posixpath.join(posixpath.dirname(path), t))
            )
            if target.startswith(".."):
                out.append(Finding("links", path, f"link {t} escapes the repository", "error", ln))
            elif target not in files and target not in dirs:
                out.append(Finding("links", path, f"broken link {t}", "error", ln))
    return out


SECRET_RX = [
    re.compile(r"-----BEGIN (RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"(?i)(api[_\-]?key|secret|token|passwd|password)\s*[:=]\s*['\"][^'\"\s]{12,}['\"]"),
]


def check_message(cfg: dict, msg: str, push: bool = False) -> list[Finding]:
    lines = [ln for ln in msg.splitlines() if not ln.startswith("#")]
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return [Finding("message", "", "empty commit message")]
    subj = lines[0]
    if re.match(r"^(fixup|squash|amend)! ", subj):
        return (
            [
                Finding(
                    "message",
                    "",
                    "fixup!/squash!/amend! commit must be autosquashed before pushing",
                )
            ]
            if push
            else []
        )
    if re.match(r"^(Merge|Revert) ", subj):
        return []
    out: list[Finding] = []
    types = "|".join(re.escape(t) for t in cfg["commit_types"])
    if not re.match(rf"^(?:{types})(?:\([a-z0-9._/,\-]+\))?!?: \S", subj):
        out.append(
            Finding(
                "message",
                "",
                f"subject must be '<type>(scope)?: <summary>' with type in {cfg['commit_types']}: {subj!r}",
            )
        )
    if len(subj) > cfg["subject_max"]:
        out.append(
            Finding(
                "message", "", f"subject is {len(subj)} chars; keep it under {cfg['subject_max']}"
            )
        )
    if subj.endswith("."):
        out.append(Finding("message", "", "subject must not end with a period"))
    if len(lines) > 1 and lines[1].strip():
        out.append(Finding("message", "", "second line must be blank"))
    if push and re.match(r"^(wip|tmp|todo)\b", subj, re.IGNORECASE):
        out.append(
            Finding("message", "", "WIP commit: one increment per commit, leaving the tree green")
        )
    return out


# --------------------------------------------------------------------------
# change-set check (shared by pre-commit, pre-push, CI)
# --------------------------------------------------------------------------


def is_agents(path: str) -> bool:
    return posixpath.basename(path) == "AGENTS.md"


def is_living(path: str, cfg: dict) -> bool:
    return is_agents(path) or any(fnmatch.fnmatch(path, p) for p in cfg["living_docs"])


def check_range(cfg: dict, old: str, new: str) -> list[Finding]:
    """Check the change old -> new. `new` is a revision or "INDEX"; `old` a revision or the empty tree."""
    out: list[Finding] = []
    changes = diff_changes(old, new)
    files, dirs = tree(new)
    today = dt.date.today()

    for st, path in changes:
        parts = path.split("/")
        base = parts[-1]

        if st != "D":
            if any(
                fnmatch.fnmatch(path, p) or fnmatch.fnmatch(base, p) for p in cfg["forbidden_paths"]
            ):
                out.append(
                    Finding("forbidden-path", path, "must not be committed (logs, env files, keys)")
                )
            kb = blob_size(new, path) / 1024
            if kb > cfg["max_file_kb"]:
                out.append(
                    Finding(
                        "size",
                        path,
                        f"{kb:.0f} KB exceeds {cfg['max_file_kb']} KB; store large artifacts outside git",
                    )
                )

        if parts[0] == "docs":
            out += check_docs_change(cfg, st, path, parts, old, new, files, today)

        if st == "D":
            continue
        text = show(new, path) if path.endswith(".md") else None
        if text is None:
            continue
        if is_agents(path):
            if "TEMPLATE INSTRUCTIONS" in text:
                out.append(
                    Finding(
                        "template",
                        path,
                        "template instructions are still present; fill the template and delete the comment block",
                    )
                )
            out += check_agents_budget(path, text, cfg)
            out += check_agent_paths(path, text, files, dirs, cfg)
        if is_living(path, cfg) and path not in cfg["lint_exempt_files"]:
            out += lint_text(path, text, cfg, is_agents(path))
        if parts[0] == "docs" or is_agents(path):
            out += check_links(path, text, files, dirs)

    added_living = [
        p
        for s, p in changes
        if s == "A" and p.endswith(".md") and is_living(p, cfg) and not is_agents(p)
    ]
    if added_living:
        out += check_orphans(cfg, new, files, added_living)
    if any(p.startswith("docs/") for _, p in changes):
        out += check_docs_index(cfg, new, files)
        if any(p.startswith("docs/adr/") for s, p in changes if s == "A"):
            out += check_adr_numbers(files)

    for path, ln, line in added_lines(old, new):
        if re.match(r"^(<{7}|>{7})( |$)", line):
            out.append(Finding("conflict", path, "merge conflict marker", "error", ln))
        out += secret_findings(cfg, line, path, ln)
    return out


def secret_findings(cfg: dict, line: str, path: str = "", ln: int = 0) -> list[Finding]:
    if any(re.search(rx, line) for rx in cfg["secret_allow"]) or not any(
        rx.search(line) for rx in SECRET_RX
    ):
        return []
    return [
        Finding(
            "secrets",
            path,
            "looks like a secret or credential (waive a false positive via secret_allow in .githooks/config.toml)",
            "error",
            ln,
        )
    ]


def check_docs_change(cfg, st, path, parts, old, new, files, today) -> list[Finding]:
    out: list[Finding] = []
    if len(parts) == 2:
        if st == "A" and parts[1] not in cfg["docs_root_files"]:
            out.append(
                Finding(
                    "docs-layout",
                    path,
                    f"files directly under docs/ must be one of {cfg['docs_root_files']}; use a subdirectory",
                )
            )
        return out
    d = parts[1]
    if d not in cfg["docs_dirs"]:
        if st == "A":
            out.append(
                Finding(
                    "docs-layout",
                    path,
                    f"unknown docs directory '{d}'; known: {cfg['docs_dirs']} (extend docs_dirs deliberately)",
                )
            )
        return out
    kind = IMMUTABLE.get(d)
    if kind:
        if st in ("D", "T"):
            out.append(
                Finding(
                    "immutable",
                    path,
                    "records are never deleted or retyped; supersede with a new record",
                )
            )
        elif st == "M":
            before, after = show(old, path), show(new, path)
            if before is not None and after is not None:
                msg = (
                    judge_adr_edit(before, after)
                    if kind == "adr"
                    else judge_dated_edit(before, after)
                )
                if msg:
                    out.append(Finding("immutable", path, msg))
                else:
                    out += check_supersession(path, kind, before, after, files)
    if st == "A" or (st == "M" and d == "design"):
        if st == "A":
            for e in validate_name(d, parts[2:], today):
                out.append(
                    Finding(
                        "docs-layout" if re.search(r"flat|markdown|index", e) else "docs-naming",
                        path,
                        e,
                    )
                )
        text = show(new, path)
        if (
            text is not None
            and path.endswith(".md")
            and posixpath.basename(path).lower() not in ("readme.md", "index.md")
        ):
            for e in validate_record(d, parts[-1], text):
                out.append(Finding("docs-structure", path, e))
            if d == "postmortems":
                for e in check_recurrence(text, files):
                    out.append(Finding("docs-structure", path, e))
            if kind:
                out += check_supersession(path, kind, "", text, files)
    return out


def check_supersession(
    path: str, kind: str, before: str, after: str, files: set[str]
) -> list[Finding]:
    out: list[Finding] = []
    for line in after.splitlines():
        m = re.match(r"^Superseded by: ([\w.\-]+\.md)\s*$", line)
        if m and posixpath.join(posixpath.dirname(path), m[1]) not in files:
            out.append(
                Finding(
                    "docs-structure",
                    path,
                    f"'Superseded by' target {m[1]} does not exist in the same directory",
                )
            )
        m = re.match(r"^Status:\s*superseded by (\d{4})\s*$", line, re.IGNORECASE)
        if m and not any(f.startswith(f"docs/adr/{m[1]}-") for f in files):
            out.append(Finding("docs-structure", path, f"superseding ADR {m[1]} does not exist"))
    return out


def check_orphans(cfg: dict, new: str, files: set[str], added: list[str]) -> list[Finding]:
    """New living docs must be reachable by links from AGENTS.md or docs/README.md (transitively)."""
    seeds = [p for p in files if is_agents(p)] + (
        ["docs/README.md"] if "docs/README.md" in files else []
    )
    seen, queue = set(seeds), list(seeds)
    while queue:
        p = queue.pop()
        text = show(new, p)
        if text is None:
            continue
        for tgt in link_targets(p, text):
            if tgt in files and tgt.endswith(".md") and tgt not in seen:
                seen.add(tgt)
                queue.append(tgt)
    return [
        Finding(
            "docs-orphan",
            p,
            "not linked from AGENTS.md, docs/README.md, or any doc reachable from them; unlinked docs are rarely found",
            "warning",
        )
        for p in added
        if p not in seen
    ]


def check_docs_index(cfg: dict, new: str, files: set[str]) -> list[Finding]:
    readme = show(new, "docs/README.md")
    if readme is None:
        return [Finding("docs-index", "docs/README.md", "missing: docs/ needs its one index")]
    out: list[Finding] = []
    present = {f.split("/")[1] for f in files if f.startswith("docs/") and f.count("/") >= 2}
    for d in sorted(present):
        if f"{d}/" not in readme:
            out.append(
                Finding(
                    "docs-index",
                    "docs/README.md",
                    f"does not list '{d}/'; the index must name every docs subdirectory",
                )
            )
    return out


def check_adr_numbers(files: set[str]) -> list[Finding]:
    nums: dict[str, list[str]] = {}
    for f in files:
        m = re.match(r"^docs/adr/(\d{4})-", f)
        if m:
            nums.setdefault(m[1], []).append(f)
    out = [
        Finding("docs-naming", fs[0], f"ADR number {n} is used by {len(fs)} files")
        for n, fs in nums.items()
        if len(fs) > 1
    ]
    ints = sorted(int(n) for n in nums)
    if ints and ints != list(range(ints[0], ints[0] + len(ints))):
        out.append(
            Finding(
                "docs-naming",
                "docs/adr",
                "ADR numbers have a gap; numbers are never reused, so a gap means a deleted ADR",
                "warning",
            )
        )
    return out


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------


def report(findings: list[Finding]) -> int:
    allow = {x.strip() for x in os.environ.get("GITHOOKS_ALLOW", "").split(",") if x.strip()}
    errors = 0
    for f in findings:
        if f.severity == "error" and f.check in allow and f.check not in NON_OVERRIDABLE:
            f = Finding(
                f.check, f.path, f.msg + " (overridden by GITHOOKS_ALLOW)", "warning", f.line
            )
        print(f, file=sys.stderr)
        errors += f.severity == "error"
    if errors:
        print(
            f"\n{errors} error(s). Fix the cause; do not bypass with --no-verify unless the human asked.",
            file=sys.stderr,
        )
    return 1 if errors else 0


def head_or_empty() -> str:
    return "HEAD" if git_ok("rev-parse", "--verify", "-q", "HEAD") else empty_tree()


def cmd_pre_commit(cfg: dict) -> int:
    return report(check_range(cfg, head_or_empty(), "INDEX"))


def author_findings(cfg: dict, ident: str, where: str) -> list[Finding]:
    want = cfg["author"]
    if want and ident.strip() != want:
        return [Finding("author", where, f"author is {ident.strip()!r}, expected {want!r}")]
    return []


def cmd_commit_msg(cfg: dict, msg_file: str) -> int:
    findings = check_message(cfg, Path(msg_file).read_text(errors="replace"))
    ident = git("var", "GIT_AUTHOR_IDENT").strip()
    findings += author_findings(cfg, re.sub(r"\s+\d+\s+[+-]\d{4}$", "", ident), "")
    return report(findings)


def commit_findings(cfg: dict, sha: str) -> list[Finding]:
    out = [
        Finding(f.check, sha[:10], f.msg, f.severity)
        for f in check_message(cfg, git("log", "-1", "--format=%B", sha), push=True)
    ]
    an, ae = git("log", "-1", "--format=%an%x00%ae", sha).strip().split("\0")
    return out + author_findings(cfg, f"{an} <{ae}>", sha[:10])


def cmd_pre_push(cfg: dict, remote: str) -> int:
    findings: list[Finding] = []
    head = git("rev-parse", "HEAD").strip()
    pushing_head = False
    for raw in sys.stdin:
        p = raw.split()
        if len(p) != 4 or not p[2].startswith("refs/heads/"):
            continue
        _, lsha, rref, rsha = p
        branch = rref[len("refs/heads/") :]
        protected = branch in cfg["protected_branches"]
        if lsha == ZERO:
            if protected:
                findings.append(Finding("push", "", f"deleting protected branch {branch}"))
            continue
        base: str | None = None
        commits: list[str]
        if rsha != ZERO and git_ok("cat-file", "-e", rsha):
            if git_ok("merge-base", "--is-ancestor", rsha, lsha):
                base = rsha
            else:
                findings.append(
                    Finding(
                        "push",
                        "",
                        f"non-fast-forward push to {branch} (force-push)",
                        "error" if protected else "warning",
                    )
                )
                mb = run("merge-base", rsha, lsha).stdout.strip()
                base = mb or empty_tree()
            commits = git("rev-list", "--reverse", f"{base}..{lsha}").split()
        else:
            commits = git("rev-list", "--reverse", lsha, "--not", f"--remotes={remote}").split()
            base = empty_tree()
            if commits and git_ok("rev-parse", "--verify", "-q", f"{commits[0]}^"):
                base = git("rev-parse", f"{commits[0]}^").strip()
        for c in commits:
            findings += commit_findings(cfg, c)
        if commits:
            findings += check_range(cfg, base or empty_tree(), lsha)
        pushing_head = pushing_head or lsha == head
    rc = report(findings)
    if rc:
        return rc
    if cfg["gate_command"]:
        if not pushing_head:
            print(
                "warning[gate] gate not run: the pushed commit is not the checked-out HEAD",
                file=sys.stderr,
            )
        elif subprocess.call(cfg["gate_command"], cwd=ROOT):
            print(
                "error[gate] the gate failed; the pushed commit must leave the tree green",
                file=sys.stderr,
            )
            return 1
    return 0


def cmd_check(cfg: dict, args: list[str]) -> int:
    if "--all" in args:
        return report(check_range(cfg, empty_tree(), "HEAD"))
    base = args[args.index("--base") + 1] if "--base" in args else "origin/main"
    mb = git("merge-base", base, "HEAD").strip()
    findings: list[Finding] = []
    for c in git("rev-list", "--reverse", f"{mb}..HEAD").split():
        findings += commit_findings(cfg, c)
    findings += check_range(cfg, mb, "HEAD")
    return report(findings)


def cmd_install() -> int:
    git("config", "core.hooksPath", ".githooks")
    for name in ("pre-commit", "commit-msg", "pre-push"):
        p = ROOT / ".githooks" / name
        if p.exists():
            p.chmod(p.stat().st_mode | 0o111)
    print("hooks installed (core.hooksPath = .githooks)")
    return 0


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    p = ROOT / ".githooks" / "config.toml"
    if p.exists():
        if tomllib is None:
            print("warning: .githooks/config.toml ignored (needs Python 3.11+)", file=sys.stderr)
        else:
            cfg.update(tomllib.loads(p.read_text()))
    return cfg


# --------------------------------------------------------------------------
# self-test: the pure checks, each with a case that must fail and one that must pass
# --------------------------------------------------------------------------


def self_test() -> int:
    cfg = dict(DEFAULTS)
    old = "# T\n\nQuestion: q\nResult: r\n"
    assert judge_dated_edit(old, old) is not None
    assert judge_dated_edit(old, old.replace("r\n", "x\n")) is not None
    assert judge_dated_edit(old, old + "more\n") is not None
    assert (
        judge_dated_edit(
            old, "# T\nSuperseded by: 2026-10-12_new_thing_here.md\n\nQuestion: q\nResult: r\n"
        )
        is None
    )
    assert judge_dated_edit(old, "# T\nSuperseded by: x\n\nQuestion: q\nResult: r\n") is not None
    assert (
        judge_dated_edit(old + "a\nb\nc\n", old + "a\nb\nc\nSuperseded by: a.md\n") is not None
    )  # not near the top
    adr = "# 0001: x\n\nStatus: accepted\nDate: 2026-10-12\n\n## Context\nc\n"
    assert judge_adr_edit(adr, adr) is None
    assert judge_adr_edit(adr, adr.replace("accepted", "superseded by 0002")) is None
    assert judge_adr_edit(adr, adr.replace("accepted", "bogus")) is not None
    assert judge_adr_edit(adr, adr.replace("\nc\n", "\nd\n")) is not None
    today = dt.date(2026, 10, 12)
    assert (
        validate_name("performance", ["2026-10-10_parser_throughput_vs_baseline.md"], today) == []
    )
    assert validate_name("performance", ["2026-10-10_results.md"], today)
    assert validate_name("performance", ["2026-13-10_a_b_c.md"], today)
    assert validate_name("performance", ["2027-01-01_a_b_c.md"], today)
    assert validate_name("research", ["notes.md"], today)
    assert validate_name("adr", ["0007-use-postgres.md"], today) == []
    assert validate_name("adr", ["7-use-postgres.md"], today)
    assert validate_name("guides", ["Setup.md"], today)
    assert validate_name("guides", ["setup-local.md"], today) == []
    assert validate_name("guides", ["README.md"], today)
    assert validate_name("performance", ["x.csv"], today)
    perf = (
        "# t\n\nQuestion: q\nResult: r\n\n## Protocol\n- Machine: m\n- Code: c\n- Input: i\n"
        "- Cache/warm state: w\n- Timing: t\n- Timed region: r\n- Reference: r\n\n## Data\nd\n\n## Confounds\nc\n"
    )
    assert validate_record("performance", "x.md", perf) == []
    assert validate_record("performance", "x.md", perf.replace("- Timing: t\n", ""))
    assert validate_record("performance", "x.md", perf.replace("- Code: c", "- Code: <rev>"))
    assert validate_record(
        "performance",
        "x.md",
        perf.replace("## Data\nd\n\n## Confounds\nc\n", "## Confounds\nc\n\n## Data\nd\n"),
    )
    assert (
        validate_record(
            "adr",
            "0001-x.md",
            adr + "\n## Decision\nd\n\n## Consequences\nc\n\n## Alternatives considered\na\n",
        )
        == []
    )
    assert validate_record(
        "adr",
        "0002-x.md",
        adr + "\n## Decision\nd\n\n## Consequences\nc\n\n## Alternatives considered\na\n",
    )
    assert validate_record("design", "x.md", "# d\n\nStatus: Proposed\n") == []
    assert validate_record("design", "x.md", "# d\n\nStatus: Implemented\n")
    # postmortems: Class and Tags required, Timeline optional, Recurrence of validated against existing files
    pm = (
        "# t\n\nSummary: s\nStatus: draft\nClass: bug\nTags: gofmt ci\n\n## Impact\ni\n\n## Timeline\nt\n\n"
        "## Root cause\nr\n\n## What went well / badly\nw\n\n## Action items\na\n"
    )
    no_timeline = pm.replace("## Timeline\nt\n\n", "")
    assert validate_record("postmortems", "x.md", pm) == []
    assert validate_record("postmortems", "x.md", no_timeline) == []
    assert validate_record(
        "postmortems", "x.md", pm.replace("## Timeline\nt\n", "## Timeline\n<events>\n")
    )  # present means filled
    assert validate_record("postmortems", "x.md", pm.replace("Class: bug\n", ""))
    assert validate_record("postmortems", "x.md", pm.replace("Class: bug", "Class: sloppy"))
    assert validate_record(
        "postmortems", "x.md", pm.replace("Class: bug", "Class: <missing-rule | bug>")
    )
    assert validate_record("postmortems", "x.md", pm.replace("Tags: gofmt ci\n", ""))
    assert validate_record("postmortems", "x.md", pm.replace("Tags: gofmt ci", "Tags: <keywords>"))
    assert validate_record("postmortems", "x.md", pm.replace("Status: draft", "Status: done"))
    assert validate_record(
        "postmortems",
        "x.md",
        no_timeline.replace(
            "## Impact\ni\n\n## Root cause\nr\n", "## Root cause\nr\n\n## Impact\ni\n"
        ),
    )
    assert validate_record(
        "postmortems", "x.md", pm.replace("## Impact\ni\n\n", "")
    )  # required sections stay required
    prior = "2026-10-01_forgot_gofmt_before_commit.md"
    pm_files = {f"docs/postmortems/{prior}"}
    assert check_recurrence(pm, pm_files) == []
    assert (
        check_recurrence(
            pm.replace("Tags: gofmt ci\n", f"Tags: gofmt ci\nRecurrence of: {prior}\n"), pm_files
        )
        == []
    )
    assert check_recurrence(
        pm.replace("Tags: gofmt ci\n", f"Tags: gofmt ci\nRecurrence of: {prior}\n"), set()
    )
    assert check_recurrence(
        pm.replace("Tags: gofmt ci\n", "Tags: gofmt ci\nRecurrence of: notes.md\n"), pm_files
    )
    assert (
        check_recurrence(
            pm.replace("Tags: gofmt ci\n", "Tags: gofmt ci\nRecurrence of: none\n"), pm_files
        )
        == []
    )
    assert (
        check_recurrence(
            pm.replace(
                "Tags: gofmt ci\n", "Tags: gofmt ci\nRecurrence of: <earlier file, if any>\n"
            ),
            pm_files,
        )
        == []
    )
    bad = lint_text("AGENTS.md", "Fixed in abc1234f.\nSuperseded rule.\n~~old~~\n13x slower\n", cfg)
    assert {f.msg.split(":")[0] for f in bad} >= {
        "sha",
        "superseded",
        "strikethrough",
        "measurement",
    }
    assert lint_text("AGENTS.md", "`abc1234f` is code\n", cfg)  # SHAs are caught inside code spans
    assert not lint_text("AGENTS.md", "```\nSuperseded abc1234f\n```\n", cfg)
    assert not lint_text("AGENTS.md", "## Documentation hygiene\nSuperseded, Corrected\n", cfg)
    assert lint_text("AGENTS.md", "Superseded <!-- lint-ignore: quoting the rule -->\n", cfg)
    assert lint_text("docs/design/p.md", "Fixed in abc1234f.\n", cfg)
    assert not lint_text("docs/design/p.md", "Verified against abc1234f\n", cfg)
    assert lint_text("AGENTS.md", "fill <your thing here> now\n", cfg, True)
    assert not lint_text("AGENTS.md", "fill `<your thing here>` now\n", cfg, True)
    assert check_message(cfg, "feat: add parser\n") == []
    assert check_message(cfg, "feat(core)!: add parser\n\nbody\n") == []
    assert check_message(cfg, "chore(agent): add check\n") == []
    assert check_message(cfg, "Added parser\n")
    assert check_message(cfg, "Feat: add parser\n")
    assert check_message(cfg, "feat: add parser.\n")
    assert check_message(cfg, "feat: add parser\nbody\n")
    assert check_message(cfg, "fixup! feat: x\n") == [] and check_message(
        cfg, "fixup! feat: x\n", push=True
    )
    assert check_message(cfg, "Merge branch 'x'\n") == []
    big = "# A\n" + "\n".join(f"line {i}" for i in range(400)) + "\n"
    assert [f for f in check_agents_budget("AGENTS.md", big, cfg) if f.severity == "error"]
    assert not check_agents_budget("AGENTS.md", "# A\nshort\n", cfg)
    gotchas = "# A\n## Gotchas (core)\n" + "\n".join("row" for _ in range(40)) + "\n## Next\nx\n"
    assert any("Gotchas" in f.msg for f in check_agents_budget("AGENTS.md", gotchas, cfg))
    selfimp = (
        "# A\n## Self-improvement (core)\n"
        + "\n".join("rule" for _ in range(80))
        + "\n## Next\nx\n"
    )
    assert any("Self-improvement" in f.msg for f in check_agents_budget("AGENTS.md", selfimp, cfg))
    assert not any(
        "Self-improvement" in f.msg
        for f in check_agents_budget("AGENTS.md", "# A\n## Self-improvement (core)\nok\n", cfg)
    )
    wl = "## Layout\n### Where to look\n| a | b |\n|---|---|\n" + "| x | y |\n" * 16 + "## Next\n"
    assert where_to_look_rows(wl) == 16
    assert any("Where to look" in f.msg for f in check_agents_budget("AGENTS.md", wl, cfg))
    assert any("bytes" in f.msg for f in check_agents_budget("AGENTS.md", "x" * 40000, cfg))
    assert link_targets("docs/README.md", "[g](guides/a.md) `docs/b.md` ```\n`c.md`\n```\n") >= {
        "docs/guides/a.md",
        "docs/b.md",
    }
    assert "docs/c.md" not in link_targets("docs/README.md", "```\n`c.md`\n```\n")
    files = {"scripts/check.sh", "docs/README.md"}
    dirs = {"scripts", "docs"}
    assert not check_agent_paths("AGENTS.md", "run `./scripts/check.sh`\n", files, dirs, cfg)
    assert check_agent_paths("AGENTS.md", "run `./scripts/gone.sh`\n", files, dirs, cfg)
    assert check_agent_paths(
        "AGENTS.md", "```sh\n./scripts/gone.sh   # gate\n```\n", files, dirs, cfg
    )
    assert not check_agent_paths(
        "AGENTS.md", "see `CI/CD` and `docs/<dir>/x.md`\n", files, dirs, cfg
    )
    assert check_links("docs/a.md", "[x](missing.md)\n", files, dirs)
    assert not check_links(
        "docs/a.md", "[x](README.md) [y](https://e.com) [z](#top)\n", files, dirs
    )
    fake = (
        "tok" + "en = " + chr(34) + "example-value-" + string.digits + chr(34)
    )  # built at runtime: not a literal secret
    assert secret_findings(cfg, fake)
    assert not secret_findings(dict(cfg, secret_allow=["example-value"]), fake)
    print("self-test ok")
    return 0


def main(argv: list[str]) -> int:
    global ROOT
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[1] == "self-test":
        return self_test()
    ROOT = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    cfg = load_config()
    cmd = argv[1]
    if cmd == "install":
        return cmd_install()
    if cmd == "pre-commit":
        return cmd_pre_commit(cfg)
    if cmd == "commit-msg":
        return cmd_commit_msg(cfg, argv[2])
    if cmd == "pre-push":
        return cmd_pre_push(cfg, argv[2] if len(argv) > 2 else "origin")
    if cmd == "check":
        return cmd_check(cfg, argv[2:])
    print(f"unknown command {cmd!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
