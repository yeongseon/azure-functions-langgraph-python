"""Exact static exceptions, adapted from the reviewed sibling evidence contract."""

from dataclasses import dataclass
from datetime import date
import json
import re

from tools.security_report import JSON, EvidenceError, identifier, integer, mapping, sequence, text
from tools.security_source import SourceIdentity


@dataclass(frozen=True, slots=True)
class ExceptionRule:
    id: str
    file: str
    identity: SourceIdentity
    comment: str = ""


def parse_exceptions(raw: str, today: date) -> tuple[ExceptionRule, ...]:
    parsed: JSON = json.loads(raw)
    rules: list[ExceptionRule] = []
    for entry in sequence(parsed):
        item = mapping(entry)
        text(item["reason"])
        text(item["owner"])
        added = date.fromisoformat(text(item["added"]))
        expires = date.fromisoformat(text(item["expires"]))
        if not 0 < (expires - added).days <= 90 or added > today or expires <= today:
            raise EvidenceError("invalid exception validity window")
        if item["kind"] != "reviewed-static":
            raise EvidenceError("invalid exception kind")
        if "line" in item or not re.fullmatch(r"B\d{3}", text(item["id"])):
            raise EvidenceError("invalid static identity")
        rule = ExceptionRule(
            identifier(item["id"]),
            identifier(item["file"]),
            SourceIdentity(text(item["source"]), integer(item["occurrence"])),
            text(item["comment"]) if "comment" in item else "",
        )
        if (
            any((r.id, r.file, r.identity) == (rule.id, rule.file, rule.identity) for r in rules)
            or rule.identity.occurrence == 0
        ):
            raise EvidenceError("duplicate or invalid exception")
        rules.append(rule)
    return tuple(rules)
