"""Line-independent identities for exact reviewed Python statements."""

from __future__ import annotations

import ast
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from io import StringIO
import json
import tokenize

from tools.security_report import EvidenceError


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    source: str
    occurrence: int


@dataclass(frozen=True, slots=True)
class Statement:
    start: int
    end: int
    identity: SourceIdentity


def normalize_tokens(tokens: list[tokenize.TokenInfo]) -> str:
    """Preserve exact token text, including literal whitespace, but discard layout/comments."""
    ignored = {
        tokenize.ENCODING,
        tokenize.ENDMARKER,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.NEWLINE,
        tokenize.NL,
        tokenize.COMMENT,
    }
    strings = [token.string for token in tokens if token.type not in ignored]
    if not strings:
        raise EvidenceError("empty statement")
    return json.dumps(strings, ensure_ascii=True, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class SourceInventory:
    statements: tuple[Statement, ...]
    suppressions: tuple[tuple[str, SourceIdentity], ...]

    def at_line(self, line: int) -> SourceIdentity:
        candidates = [s for s in self.statements if s.start <= line <= s.end]
        if not candidates:
            raise EvidenceError("finding has no statement")
        closest = min(candidates, key=lambda s: (s.end - s.start, -s.start))
        if sum(s.start == closest.start and s.end == closest.end for s in candidates) != 1:
            raise EvidenceError("ambiguous finding statement")
        return closest.identity


def source_inventory(source: str) -> SourceInventory:
    """Index all statements (not only findings) and every nosec comment in source order."""
    tree = ast.parse(source)
    tokens = list(tokenize.generate_tokens(StringIO(source).readline))
    starts = [token.start for token in tokens]
    lines = source.splitlines()
    nodes = sorted(
        (node for node in ast.walk(tree) if isinstance(node, (ast.stmt, ast.ExceptHandler))),
        key=lambda node: (node.lineno, node.col_offset),
    )
    occurrences: Counter[str] = Counter()
    statements: list[Statement] = []
    for node in nodes:
        if node.end_lineno is None or node.end_col_offset is None:
            raise EvidenceError("statement has no source extent")
        # AST columns count UTF-8 bytes, whereas tokenize columns count characters.
        start = (node.lineno, len(lines[node.lineno - 1].encode()[: node.col_offset].decode()))
        end = (
            node.end_lineno,
            len(lines[node.end_lineno - 1].encode()[: node.end_col_offset].decode()),
        )
        normalized = normalize_tokens(tokens[bisect_left(starts, start) : bisect_left(starts, end)])
        occurrences[normalized] += 1
        statements.append(
            Statement(
                node.lineno, node.end_lineno, SourceIdentity(normalized, occurrences[normalized])
            )
        )
    inventory = SourceInventory(tuple(statements), ())
    suppressions: list[tuple[str, SourceIdentity]] = []
    for token in tokens:
        if token.type == tokenize.COMMENT and "nosec" in token.string:
            # Pin the comment itself as well as its entire statement. Changing/removing a
            # suppression must not be hidden by scanner options or another approval.
            suppressions.append((token.string, inventory.at_line(token.start[0])))
    return SourceInventory(tuple(statements), tuple(suppressions))
