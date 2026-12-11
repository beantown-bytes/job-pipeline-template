"""Audit an exported template tree for personal data (scripts/export-template.sh runs it; GitHub #17).

  python scripts/export_audit.py <tree> --deny <deny list>    # "audit ok: N files", or one line per problem

Every file is read as UTF-8 text, line by line. A binary or non-UTF-8 file fails, because it can't be read.
On each line:
1. The allowed public strings are blanked out, whole and case-sensitive. They are read from
   docs/decisions/template.md (the backticked strings in its "allows exactly these strings" sentence), so
   that record stays the one list. A deny term elsewhere on the same line still fails.
2. **Deny terms** (the deny list, one per line, `#` comments) fail when they match case-insensitively as a
   whole word: no letter or digit may touch an end of the term that is itself a letter or digit. So "Ann"
   doesn't match "Annual", and "/opt/" matches anywhere. File paths are checked too.
3. **Email addresses** fail, except two kinds, by definition of the pattern rather than by allow list:
   documentation domains (example.com/.net/.org and their subdomains, *.example, *.test, *.invalid,
   *.localhost), and git remote syntax, which isn't an address (a URL's user part `://name@`, an SSH remote
   `git@host:`). Only those parts are skipped; step 2 still checks the whole line.
4. **US phone numbers** fail, except 555-0100 to 555-0199, which are reserved for fiction.

Exit codes: 0 clean; 1 problems found, each printed as `path:line: kind "match"`; 64 usage. Standard library
only.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys
from dataclasses import dataclass
from typing import Iterable, List, Optional

DECISION_RECORD = pathlib.Path(__file__).resolve().parent.parent / "docs" / "decisions" / "template.md"


def load_allowed(record: pathlib.Path = DECISION_RECORD) -> tuple[str, ...]:
    """The backticked strings in the record's "allows exactly these strings: ..." sentence; () if there's none."""
    try:
        text = record.read_text(encoding="utf-8")
    except OSError:
        return ()
    start = text.find("allows exactly")
    end = text.find("Any other personal term", start)
    return tuple(re.findall(r"`([^`]+)`", text[start:end])) if 0 <= start < end else ()


ALLOWED = load_allowed()

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
DOC_DOMAINS = ("example.com", "example.net", "example.org")
DOC_TLDS = (".example", ".test", ".invalid", ".localhost")
URL_USER = re.compile(r"(?<=://)[^/\s@'\"<>]+@")       # https://name@host, ssh://git@host
SSH_REMOTE = re.compile(r"\bgit@(?=[A-Za-z0-9.-]+:)")  # git@host:owner/repo (SSH remote)
PHONE = re.compile(r"(?<![\d-])(?:\+?1[-. ]?)?\(?(\d{3})\)?[-. ]?(\d{3})[-. ](\d{4})(?![\d-])")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int          # 0 for the file path itself or an unreadable file
    kind: str          # deny | email | phone | binary
    match: str

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {self.kind} \"{self.match}\"" if self.match else f"{where}: {self.kind}"


def load_deny(path: pathlib.Path) -> List[str]:
    """One term per line; `#` starts a comment."""
    terms = (raw.split("#", 1)[0].strip() for raw in path.read_text(encoding="utf-8").splitlines())
    return [t for t in terms if t]


def deny_pattern(term: str) -> re.Pattern:
    """`term` case-insensitively, with no letter or digit touching an end that is a letter or digit."""
    before = r"(?<![A-Za-z0-9])" if term[0].isalnum() else ""
    after = r"(?![A-Za-z0-9])" if term[-1].isalnum() else ""
    return re.compile(before + re.escape(term) + after, re.IGNORECASE)


def blank(text: str, pattern: re.Pattern) -> str:
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


def without_allowed(line: str) -> str:
    for s in ALLOWED:
        line = line.replace(s, " " * len(s))
    return line


def is_doc_domain(domain: str) -> bool:
    d = domain.lower()
    return any(d == x or d.endswith("." + x) for x in DOC_DOMAINS) or d.endswith(DOC_TLDS)


def check_line(line: str, deny: Iterable[re.Pattern]) -> List[tuple[str, str]]:
    """(kind, match) for every problem on one line."""
    out = []
    text = without_allowed(line)
    for p in deny:
        out += [("deny", m.group(0)) for m in p.finditer(text)]
    addresses = blank(blank(text, URL_USER), SSH_REMOTE)
    out += [("email", m.group(0)) for m in EMAIL.finditer(addresses) if not is_doc_domain(m.group(1))]
    out += [("phone", m.group(0)) for m in PHONE.finditer(text) if not (m.group(2) == "555" and
                                                                        m.group(3).startswith("01"))]
    return out


def audit(root: pathlib.Path, deny_terms: Iterable[str]) -> tuple[List[Finding], int]:
    """(problems, files checked) for every file under `root`."""
    deny = [deny_pattern(t) for t in deny_terms]
    findings: List[Finding] = []
    files = sorted(p for p in root.rglob("*") if p.is_file())
    for f in files:
        rel = f.relative_to(root).as_posix()
        findings += [Finding(rel, 0, "deny in path", m.group(0)) for p in deny for m in p.finditer(rel)]
        data = f.read_bytes()
        try:
            if b"\0" in data:
                raise UnicodeDecodeError("utf-8", data, 0, 1, "NUL byte")
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            findings.append(Finding(rel, 0, "binary or not UTF-8: can't audit", ""))
            continue
        for n, line in enumerate(text.splitlines(), 1):
            findings += [Finding(rel, n, kind, match) for kind, match in check_line(line, deny)]
    return findings, len(files)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):   # exit 64 for usage, as the other scripts do
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        sys.exit(64)


def main(argv: Optional[list[str]] = None) -> int:
    ap = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tree", type=pathlib.Path, help="the exported folder")
    ap.add_argument("--deny", type=pathlib.Path, required=True, help="the deny list (user/export-deny.txt)")
    args = ap.parse_args(argv)
    if not args.tree.is_dir():
        ap.error(f"not a folder: {args.tree}")
    if not ALLOWED:
        print(f"can't read the allowed strings from {DECISION_RECORD}", file=sys.stderr)
        return 1
    if not args.deny.is_file():
        print(f"missing deny list: {args.deny}", file=sys.stderr)
        return 1
    terms = load_deny(args.deny)
    if not terms:
        print(f"the deny list is empty: {args.deny}", file=sys.stderr)
        return 1
    findings, count = audit(args.tree, terms)
    for f in findings:
        print(f)
    if findings:
        print(f"audit failed: {len(findings)} problem(s) in {count} files")
        return 1
    print(f"audit ok: {count} files, {len(terms)} deny terms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
