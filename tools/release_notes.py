#!/usr/bin/env python3
"""Standardize GitHub Release notes and credit human contributors.

Release Please stays the owner of versions, tags, ``CHANGELOG.md`` and the
GitHub Release it creates. This tool only *rewrites the body of an existing
GitHub Release* into one stable layout and adds verified attribution. It never
creates or moves tags, never touches ``CHANGELOG.md`` and never republishes
anything.

Layout (empty sections are omitted)::

    ## vX.Y.Z (YYYY-MM-DD)
    Notes            (status annotations, e.g. "not published to PyPI")
    Highlights
    Breaking Changes (+ upgrade notes)
    Features / Bug Fixes / Performance / Reverts
    New Contributors (only when independently verified)
    <details> Documentation, maintenance and other changes </details>
    **Full Changelog**: compare link

Rules that keep the notes honest:

* Items are *preserved*, not invented. The source is the existing release body
  (Release Please, GitHub-generated or hand-written). Only a release whose body
  is compare-link-only is reconstructed from the commits in its compare range,
  and it says so.
* ``by @user`` is reserved for API-verified external human contributors.
  Co-author trailers are claims, not evidence. Bots and logins listed in
  ``non_human_logins`` are never credited; nothing is guessed.
* "New Contributors" excludes the owner. An external human is listed only
  when GitHub verifies no earlier commit or merged PR by that login.
* ``apply`` refuses to write when the new body drops a PR/commit reference the
  old body had, or loses a ``protected`` phrase from the config.

Stdlib-only on purpose, like the other release-gate tools. Network access goes
through the REST API (``GH_TOKEN`` in CI) behind the small ``GitHub`` protocol so
the logic is unit-testable with a fake.
"""

from __future__ import annotations

import argparse
from bisect import bisect_left
from dataclasses import dataclass, field
import difflib
import http.client
import json
import os
from pathlib import Path
import re
import sys
from time import monotonic
from typing import Protocol, TypedDict
from urllib.parse import quote, urlsplit

Json = str | int | float | bool | None | list["Json"] | dict[str, "Json"]
MARKER = "<!-- release-notes-format: v1 -->"
CONFIG_PATH = Path(".github/release-notes.json")
MAX_LINE = 20_000
MAX_BODY = 500_000

SECTION_ORDER = ("Breaking Changes", "Features", "Bug Fixes", "Performance", "Reverts")
OTHER = "Other changes"
CONVENTIONAL_SECTION = {
    "feat": "Features",
    "fix": "Bug Fixes",
    "perf": "Performance",
    "revert": "Reverts",
}
SECTION_EMOJI = {
    "Breaking Changes": "\u26a0\ufe0f ",
    "Features": "",
    "Bug Fixes": "",
    "Performance": "",
    "Reverts": "",
}

_PLUMBING_SUBJECT = re.compile(
    r"^(chore\(main\): release|(chore|docs|build)(\([^)]*\))?: (update changelog|bump version)|"
    r"bump version to|merge (pull request|branch))",
    re.IGNORECASE,
)
_CONVENTIONAL = re.compile(
    r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]*)\))?(?P<bang>!)?:\s+(?P<desc>.+)$"
)
_RP_SCOPE = re.compile(r"^\*\*(?P<scope>[^*]+):\*\*\s+(?P<desc>.+)$")
_REFERENCE_LINK = re.compile(
    r"\(\[(?:#\d+|[0-9a-fA-F]{7,40})\]\("
    r"(?P<url>https?://github\.com/[^\s()\[\]]+)\)\)"
)
_GITHUB_REF = re.compile(
    r"https?://github\.com/(?P<repo>[^/\s]+/[^/\s]+)/"
    r"(?P<kind>pull|issues|commit)/(?P<ref>[0-9a-fA-F]+)\b"
)
_REFERENCE_GROUP = re.compile(
    r"\((?P<tokens>(?:#\d+|`[0-9a-fA-F]{7,40}`)"
    r"(?:[ \t]*,[ \t]*(?:#\d+|`[0-9a-fA-F]{7,40}`))*)\)"
)
_PARSE_TOKENS = re.compile(f"(?:{_REFERENCE_LINK.pattern})|(?:{_REFERENCE_GROUP.pattern})")
# A backslash escapes only ASCII punctuation; before anything else it is a literal backslash.
_ESCAPE = r"\\[!-/:-@\[-`{-~]"
_LITERAL_BACKSLASH = r"\\(?![!-/:-@\[-`{-~])"
_LINK_TOKENS = re.compile(rf"{_ESCAPE}|`+|!?\[|\]")
_BACKTICKS = re.compile(r"`+")


def _balanced_parentheses(depth: int) -> str:
    inner = rf"(?:[^\s()\\]|{_ESCAPE}|{_LITERAL_BACKSLASH})*"
    for _ in range(depth - 1):
        inner = rf"(?:[^\s()\\]|{_ESCAPE}|{_LITERAL_BACKSLASH}|\({inner}\))*"
    return inner


def _quoted(opener: str, closer: str, excluded: str) -> str:
    return rf"{opener}(?:{_ESCAPE}|{_LITERAL_BACKSLASH}|[^\\{excluded}])*{closer}"


_DOUBLE_QUOTED = _quoted('"', '"', '"')
_SINGLE_QUOTED = _quoted("'", "'", "'")
_PARENTHESIZED = _quoted(r"\(", r"\)", "()")
# The "(destination "title")" after a link label, with CommonMark's limit of 32 nested pairs of
# parentheses. A title needs a destination before it, which is non-empty unless written "<>".
# Every alternative inside a repetition starts with a different character, so a failed attempt
# never backtracks into itself.
_LINK_TAIL = re.compile(
    r"\([ \t]*"
    rf"(?:(?:<(?:[^<>\n\\]|{_ESCAPE}|{_LITERAL_BACKSLASH})*>|(?!<)(?=[^\s)]){_balanced_parentheses(33)})"
    rf"(?:[ \t]+(?:{_DOUBLE_QUOTED}|{_SINGLE_QUOTED}|{_PARENTHESIZED}))?)?"
    r"[ \t]*\)"
)
_FULL_CHANGELOG = re.compile(r"^\*{0,2}Full Changelog\*{0,2}:.*$", re.IGNORECASE)
_OUR_TAIL = re.compile(r"by (?:@[\w\-\[\]]+)(?:, @[\w\-\[\]]+)*$")
# Lines reach this pattern right-stripped; a lazy ".+?" before "\s*$" would rescan every inner
# whitespace run, which is quadratic on an adversarial heading.
_HEADING = re.compile(r"^(?P<hashes>#{2,4})\s+(?P<text>.+)$")
# A Conventional Commits footer is "token: value" or "token #value"; a token has no spaces, so
# prose such as "Migration steps: ..." is not a trailer.
_BREAKING_FOOTER = re.compile(r"BREAKING(?: CHANGE|-CHANGE):[ \t]*(.*)")
_FOOTER_TOKEN = re.compile(r"[\w-]+(?::[ \t]| #)")


# --------------------------------------------------------------------------- model


@dataclass
class Item:
    title: str
    section: str = OTHER
    prs: list[int] = field(default_factory=list)
    shas: list[str] = field(default_factory=list)
    authors: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    key: str = ""
    desc_key: str = ""

    def line(self) -> str:
        refs = [f"#{n}" for n in dict.fromkeys(self.prs)] + [
            f"`{s}`" for s in dict.fromkeys(s[:7].lower() for s in self.shas)
        ]
        text = self.title + (f" ({', '.join(refs)})" if refs else "")
        if self.authors:
            text += " by " + ", ".join(f"@{a}" for a in self.authors)
        return "\n".join([f"- {text}", *self.extra])


@dataclass
class Parsed:
    date: str | None = None
    notes: list[str] = field(default_factory=list)
    highlights: list[str] = field(default_factory=list)
    upgrade: list[str] = field(default_factory=list)
    upgrade_title: str = ""
    items: list[Item] = field(default_factory=list)
    compare_prev: str | None = None
    legacy_new_contributors: bool = False


@dataclass
class Commit:
    sha: str
    subject: str
    message: str
    login: str | None
    login_is_bot: bool = False


class GitHubError(RuntimeError):
    """A GitHub API request failed."""


class ReleaseMetadata(TypedDict):
    tagName: str
    body: str
    publishedAt: str | None
    id: int


class GitHub(Protocol):
    def releases(self) -> list[tuple[str, str]]: ...

    def release_body(self, tag: str) -> str: ...

    def compare(self, base: str, head: str) -> list[Commit]: ...

    def pr_authors(self) -> dict[int, tuple[str, bool]]: ...

    def had_prior_contribution(self, login: str, before_tag: str) -> bool: ...

    def release_metadata(self, tag: str) -> ReleaseMetadata: ...

    def set_body(self, tag: str, body: str, original: str) -> None: ...


@dataclass
class Config:
    repo: str
    owner_login: str | None = None
    legacy_repos: list[str] = field(default_factory=list)
    non_human_logins: set[str] = field(default_factory=set)
    protected: dict[str, list[str]] = field(default_factory=dict)
    # Evidence-backed clarifications per tag: {tag: {"notes"|"highlights"|"upgrade": [lines]}}
    annotations: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> Config:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            repo=data["repo"],
            owner_login=data.get("owner_login"),
            legacy_repos=list(data.get("legacy_repos", [])),
            non_human_logins={x.lower() for x in data.get("non_human_logins", [])},
            protected={k: list(v) for k, v in data.get("protected", {}).items()},
            annotations={
                tag: {block: list(lines) for block, lines in blocks.items()}
                for tag, blocks in data.get("annotations", {}).items()
            },
        )


# --------------------------------------------------------------------------- parsing


def _normalize_heading(text: str) -> str:
    return re.sub(r"[^a-z' ]+", "", text.lower()).strip()


def _classify_heading(text: str) -> tuple[str, str | None]:
    """Return (mode, section). Modes: highlights/notes/upgrade/skip/items."""
    h = _normalize_heading(text)
    if "highlight" in h:
        return "highlights", None
    if "new contributor" in h:
        return "skip", None
    if "upgrad" in h or "migrat" in h:
        return "upgrade", None
    if (
        h in {"notes", "note", "status", "release status"}
        or h.endswith(" notes")
        and "release" not in h
    ):
        return "notes", None
    if "break" in h:
        return "items", "Breaking Changes"
    if any(k in h for k in ("feature", "added", "enhancement")) or h == "new":
        return "items", "Features"
    if "fix" in h or "bug" in h:
        return "items", "Bug Fixes"
    if "perf" in h:
        return "items", "Performance"
    if "revert" in h:
        return "items", "Reverts"
    if "doc" in h:
        return "items", "Documentation"
    return "items", None


def _clean_title(raw: str) -> tuple[str, str | None, bool]:
    """Return (display title, conventional type, breaking-bang)."""
    scope_match = _RP_SCOPE.match(raw)
    if scope_match:
        return f"**{scope_match['scope']}:** {scope_match['desc']}", None, False
    conv = _CONVENTIONAL.match(raw)
    if conv and conv["type"] in {
        "feat", "fix", "perf", "revert", "docs", "refactor", "style", "test", "ci",
        "chore", "build",
    }:  # fmt: skip
        title = f"**{conv['scope']}:** {conv['desc']}" if conv["scope"] else conv["desc"]
        return title, conv["type"], bool(conv["bang"])
    return raw, None, False


def _check_size(text: str) -> None:
    if len(text) > MAX_BODY:
        raise ValueError("release body exceeds 500000 character limit")
    if any(len(line) > MAX_LINE for line in text.splitlines()):
        raise ValueError("release line exceeds 20000 character limit")


def _local_ref(url: str, cfg: Config | None) -> tuple[str, str] | None:
    match = _GITHUB_REF.fullmatch(url)
    if match is None or cfg is None:
        return None
    if match["repo"].lower() not in {r.lower() for r in [cfg.repo, *cfg.legacy_repos]}:
        return None
    kind, ref = match["kind"], match["ref"]
    if kind == "commit":
        return (kind, ref[:7].lower()) if 7 <= len(ref) <= 40 else None
    return (kind, ref) if ref.isdecimal() else None


def _link_spans(line: str) -> list[tuple[int, int]]:
    """Return the ``(start, end)`` of each inline Markdown link or image on a line.

    A forward pass reads the line the way CommonMark does. A backslash escapes ASCII
    punctuation. A code span hides the brackets inside it, found by looking up the next run of
    exactly as many backticks (the run lengths are indexed once, and a backslash inside a code
    span is literal). ``[`` or ``![`` opens and ``]`` closes a label that may nest to any depth,
    and the text after a closing ``]`` is read once as ``(destination "title")``. A link cannot
    contain a link: once one is found, the link openers below it in the same label are text.
    A link inside the description of a valid image does not change the openers outside it, but
    if the image turns out not to be one, that link counts for them as well.
    """
    openers: list[tuple[int, bool]] = []
    bases = [0]
    dead = [0]
    pending = [False]
    found: list[tuple[int, int]] = []
    runs: dict[int, list[int]] | None = None
    position = 0
    while token := _LINK_TOKENS.search(line, position):
        text = token[0]
        position = token.end()
        if text in ("[", "!["):
            openers.append((token.start(), text == "!["))
            if text == "![":
                bases.append(len(openers))
                dead.append(0)
                pending.append(False)
        elif text == "]":
            if not openers:
                continue
            start, is_image = openers.pop()
            had_link = False
            if is_image:
                bases.pop()
                dead.pop()
                had_link = pending.pop()
            index = len(openers) - bases[-1]
            usable = is_image or index >= dead[-1]
            dead[-1] = min(dead[-1], index)
            tail = _LINK_TAIL.match(line, position) if usable else None
            if tail:
                found.append((start, tail.end()))
                position = tail.end()
                if not is_image:
                    dead[-1] = index
                    pending[-1] = True
            elif had_link:
                dead[-1] = index
                pending[-1] = True
        elif text[0] == "`":
            if runs is None:
                runs = {}
                for run in _BACKTICKS.finditer(line):
                    runs.setdefault(len(run[0]), []).append(run.start())
            starts = runs.get(len(text), [])
            after = bisect_left(starts, position)
            if after < len(starts):
                position = starts[after] + len(text)
    spans: list[tuple[int, int]] = []
    for start, end in sorted(found):
        if spans and start < spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((start, end))
    return spans


def _outside_links(line: str) -> str:
    """Replace every inline link with one space, so text on either side is never joined."""
    kept: list[str] = []
    position = 0
    for start, end in _link_spans(line):
        kept += (line[position:start], " ")
        position = end
    kept.append(line[position:])
    return "".join(kept)


def _protect_links(text: str) -> str:
    """Blank every link except a Release Please ``([#N](url))`` wrapper; offsets are unchanged."""
    kept: list[str] = []
    position = 0
    for start, end in _link_spans(text):
        if start > 0 and _REFERENCE_LINK.fullmatch(text[start - 1 : end + 1]):
            continue
        kept += (text[position:start], "\x00" * (end - start))
        position = end
    kept.append(text[position:])
    return "".join(kept)


def parse_item(text: str, section: str | None, cfg: Config | None = None) -> Item:
    _check_size(text)
    prs: list[int] = []
    shas: list[str] = []
    text = text.strip()
    text = _OUR_TAIL.sub("", text).rstrip()

    def take(kind: str, ref: str) -> None:
        if kind == "commit":
            shas.append(ref[:7].lower())
        else:
            prs.append(int(ref))

    def token(match: re.Match[str]) -> str:
        if match["url"]:
            local = _local_ref(match["url"], cfg)
            if local is None:
                return match[0]
            take(*local)
            return ""
        for ref in match["tokens"].split(","):
            ref = ref.strip()
            take("pull" if ref.startswith("#") else "commit", ref.strip("#`"))
        return ""

    parts: list[str] = []
    position = 0
    for match in _PARSE_TOKENS.finditer(_protect_links(text)):
        parts += (text[position : match.start()], token(match))
        position = match.end()
    parts.append(text[position:])
    text = "".join(parts)
    before, separator, url = text.rpartition(" in ")
    local = _local_ref(url, cfg) if separator else None
    if local is not None:
        take(*local)
        text = _OUR_TAIL.sub("", before.rstrip()).rstrip()
    text = " ".join(text.split())
    title, ctype, bang = _clean_title(text)
    key = title.strip().lower()
    desc_key = re.sub(r"^\*\*[^*]+:\*\*\s+", "", title).strip().lower()
    resolved = section
    if bang:
        resolved = "Breaking Changes"
    elif resolved in (None, OTHER) and ctype:
        resolved = CONVENTIONAL_SECTION.get(ctype, OTHER)
    return Item(
        title=title,
        section=resolved or OTHER,
        prs=list(dict.fromkeys(prs)),
        shas=list(dict.fromkeys(shas)),
        key=key,
        desc_key=desc_key,
    )


def _update_fence(
    line: str, in_fence: bool, fence_char: str, fence_len: int
) -> tuple[bool, str, int]:
    if in_fence:
        if re.match(rf"^ {{0,3}}{fence_char}{{{fence_len},}}\s*$", line):
            return False, "", 0
        return True, fence_char, fence_len
    m = re.match(r"^ {0,3}(`{3,}[^`\n]*|~{3,}[^\n]*)$", line)
    if m:
        seq = re.match(r"^ {0,3}(`+|~+)", line).group(1)  # type: ignore[union-attr]
        return True, seq[0], len(seq)
    return False, "", 0


def _find_multiline_code_closer(lines: list[str], start_idx: int, bt_len: int) -> bool:
    closer = "`" * bt_len
    for next_line in lines[start_idx + 1 :]:
        n_str = next_line.strip()
        if not n_str or re.match(r"^ {0,3}#{1,6}(?:[ \t]+.*)?$", next_line.rstrip("\r\n")):
            break
        search_pos = 0
        while True:
            n_idx = next_line.find(closer, search_pos)
            if n_idx < 0:
                break
            n_cm = re.match(r"`+", next_line[n_idx:])
            run_len = len(n_cm.group(0)) if n_cm else bt_len
            if run_len == bt_len:
                return True
            search_pos = n_idx + run_len
    return False


def drop_html_comments(text: str) -> str:
    """Drop HTML comments that occur outside fenced code blocks and inline code spans."""
    if "<!--" not in text:
        return text

    lines = text.splitlines(keepends=True)
    out: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    in_comment = False
    in_code_span = False
    code_span_len = 0

    line_offset = 0
    next_closer_idx: int | None = None
    no_more_closers = False

    for idx, line in enumerate(lines):
        line_start = line_offset
        line_offset += len(line)

        if not in_fence and not in_comment and not in_code_span:
            m = re.match(r"^ {0,3}(`{3,}[^`\n]*|~{3,}[^\n]*)$", line)
            if m:
                in_fence = True
                seq = re.match(r"^ {0,3}(`+|~+)", line).group(1)  # type: ignore[union-attr]
                fence_char = seq[0]
                fence_len = len(seq)
                out.append(line)
                continue

        if in_fence:
            out.append(line)
            pat = r"^ {0,3}" + re.escape(fence_char) + "{" + str(fence_len) + ",}\\s*$"
            if re.match(pat, line):
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue

        stripped = line.strip()
        if not stripped or re.match(r"^ {0,3}#{1,6}(?:[ \t]+.*)?$", line.rstrip("\r\n")):
            in_code_span = False

        pos = 0
        line_out: list[str] = []
        while pos < len(line):
            if in_comment:
                end_idx = line.find("-->", pos)
                if end_idx >= 0:
                    in_comment = False
                    pos = end_idx + 3
                else:
                    break
            elif in_code_span:
                closer = "`" * code_span_len
                c_idx = line.find(closer, pos)
                if c_idx >= 0:
                    cm = re.match(r"`+", line[c_idx:])
                    if cm and len(cm.group(0)) == code_span_len:
                        span_end = c_idx + code_span_len
                        line_out.append(line[pos:span_end])
                        pos = span_end
                        in_code_span = False
                    else:
                        run_len = len(cm.group(0)) if cm else 1
                        line_out.append(line[pos : c_idx + run_len])
                        pos = c_idx + run_len
                else:
                    line_out.append(line[pos:])
                    break
            else:
                bt_idx = line.find("`", pos)
                cm_idx = line.find("<!--", pos)

                if bt_idx >= 0 and (cm_idx < 0 or bt_idx < cm_idx):
                    m = re.match(r"`+", line[bt_idx:])
                    bt_len = len(m.group(0))  # type: ignore[union-attr]
                    closer = "`" * bt_len

                    search_pos = bt_idx + bt_len
                    same_line_found = False
                    while True:
                        c_idx = line.find(closer, search_pos)
                        if c_idx < 0:
                            break
                        cm = re.match(r"`+", line[c_idx:])
                        run_len = len(cm.group(0)) if cm else bt_len
                        if run_len == bt_len:
                            span_end = c_idx + bt_len
                            line_out.append(line[pos:span_end])
                            pos = span_end
                            same_line_found = True
                            break
                        search_pos = c_idx + run_len

                    if same_line_found:
                        continue

                    if _find_multiline_code_closer(lines, idx, bt_len):
                        line_out.append(line[pos : bt_idx + bt_len])
                        pos = bt_idx + bt_len
                        in_code_span = True
                        code_span_len = bt_len
                    else:
                        line_out.append(line[pos : bt_idx + bt_len])
                        pos = bt_idx + bt_len
                elif cm_idx >= 0:
                    search_from = line_start + cm_idx + 4
                    if no_more_closers:
                        closer_idx = -1
                    else:
                        if next_closer_idx is not None and next_closer_idx >= search_from:
                            closer_idx = next_closer_idx
                        else:
                            closer_idx = text.find("-->", search_from)
                            if closer_idx >= 0:
                                next_closer_idx = closer_idx
                            else:
                                no_more_closers = True

                    if closer_idx >= 0:
                        line_out.append(line[pos:cm_idx])
                        pos = cm_idx + 4
                        in_comment = True
                    else:
                        line_out.append(line[pos : cm_idx + 4])
                        pos = cm_idx + 4
                else:
                    line_out.append(line[pos:])
                    break

        out.append("".join(line_out))

    return "".join(out)


def _drop_comments_outside_fences(body: str) -> str:
    return drop_html_comments(body)


def _parse_release_date(level: int, text: str) -> str | None:
    if level != 2:
        return None
    rp = re.match(
        r"^\[?v?(\d+\.\d+\.\d+(?:[^\]\s()\d][^\]\s()]*)?)\]?"
        r"(?:\([^)]*\))?\s*(?:\((\d{4}-\d{2}-\d{2})\))?$",
        text,
    )
    return rp[2] if rp else None


def parse_body(body: str, cfg: Config | None = None) -> Parsed:
    """Split an existing release body into verbatim blocks and structured items."""
    _check_size(body)
    parsed = Parsed()
    body = _drop_comments_outside_fences(body)
    mode, section = "items", None
    verbatim_level = 0
    last: Item | None = None
    blank_before = False
    fence_char = ""
    fence_len = 0
    in_fence = False
    for line in body.splitlines():
        stripped = line.rstrip()
        after_blank, blank_before = blank_before, not stripped

        was_fence = in_fence
        in_fence, fence_char, fence_len = _update_fence(line, in_fence, fence_char, fence_len)
        if was_fence or in_fence:
            if mode in {"highlights", "notes", "upgrade"}:
                getattr(parsed, mode).append(stripped)
            elif last is not None:
                last.extra.append(stripped)
            else:
                parsed.notes.append(stripped)
            continue
        if not stripped:
            if mode in {"highlights", "notes", "upgrade"}:
                getattr(parsed, mode).append("")
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped.strip()):
            continue
        if stripped.strip().startswith(("<details", "</details")):
            mode, section, last = "items", None, None
            continue
        if _FULL_CHANGELOG.match(stripped.strip()):
            compare = re.search(r"compare/([^\s)]{1,255}?)\.\.\.", stripped)
            if compare:
                parsed.compare_prev = compare[1]
            continue
        heading = _HEADING.match(stripped)
        if heading:
            level = len(heading["hashes"])
            if mode in {"highlights", "notes", "upgrade"} and level > verbatim_level:
                target = getattr(parsed, mode)
                target.append(stripped)
                continue
            text = heading["text"]
            r_date = _parse_release_date(level, text)
            if r_date is not None:
                parsed.date = r_date
                mode, section = "items", None
                last = None
                continue
            mode, section = _classify_heading(text)
            if mode == "upgrade" and not parsed.upgrade_title:
                parsed.upgrade_title = text
            verbatim_level = level
            last = None
            continue
        if mode in {"highlights", "notes", "upgrade"}:
            getattr(parsed, mode).append(stripped)
            continue
        if mode == "skip":
            continue
        bullet = re.match(r"^[-*]\s+(?P<text>.+)$", stripped)
        if bullet:
            last = parse_item(bullet["text"], section, cfg)
            parsed.items.append(last)
        elif line.startswith((" ", "\t")) and last is not None:
            if after_blank and (not last.extra or last.extra[-1]):
                last.extra.append("")
            last.extra.append(stripped)
        else:
            parsed.notes.append(stripped)
    for block in (parsed.notes, parsed.highlights, parsed.upgrade):
        while block and not block[-1].strip():
            block.pop()
        del block[: next((i for i, text in enumerate(block) if text.strip()), len(block))]
    return parsed


# --------------------------------------------------------------------------- attribution


def _is_human(login: str | None, is_bot: bool, cfg: Config) -> bool:
    if not login or is_bot:
        return False
    low = login.lower()
    return not (low.endswith("[bot]") or low.startswith("app/") or low in cfg.non_human_logins)


def _is_external_human(login: str | None, is_bot: bool, cfg: Config) -> bool:
    """Credit verified humans other than this repository's owner."""
    return (
        login is not None
        and _is_human(login, is_bot, cfg)
        and (cfg.owner_login is None or login.lower() != cfg.owner_login.lower())
    )


def _commit_key(subject: str) -> str:
    conv = _CONVENTIONAL.match(subject)
    return (conv["desc"] if conv else subject).strip().lower()


def attribute(
    item: Item,
    commits: list[Commit],
    pr_authors: dict[int, tuple[str, bool]],
    cfg: Config,
) -> None:
    people: list[str] = []

    def add(login: str | None, is_bot: bool = False) -> None:
        if login and _is_external_human(login, is_bot, cfg) and login not in people:
            people.append(login)

    for pr in item.prs:
        known = pr_authors.get(pr)
        if known:
            add(*known)
    matched = [
        c
        for c in commits
        if any(c.sha.startswith(s) for s in item.shas)
        or any(re.search(rf"\(#{pr}\)\s*$", c.subject) for pr in item.prs)
    ]
    if not item.prs and not item.shas and item.key:
        item_scope = _extract_scope(item.title)
        exact_matches = [
            c for c in commits if _clean_title(c.subject)[0].strip().lower() == item.key
        ]
        if exact_matches:
            exact_logins = {
                c.login.lower()
                for c in exact_matches
                if c.login and _is_external_human(c.login, c.login_is_bot, cfg)
            }
            if len(exact_logins) == 1:
                eligible = [
                    c
                    for c in exact_matches
                    if c.login and _is_external_human(c.login, c.login_is_bot, cfg)
                ]
                matched += eligible[:1]
        else:
            fallback_matches = []
            for c in commits:
                c_scope = _extract_scope(_clean_title(c.subject)[0])
                if item_scope and c_scope and c_scope != item_scope:
                    continue
                if _commit_key(c.subject) == item.desc_key:
                    fallback_matches.append(c)
            fallback_logins = {
                c.login.lower()
                for c in fallback_matches
                if c.login and _is_external_human(c.login, c.login_is_bot, cfg)
            }
            if len(fallback_logins) == 1:
                eligible = [
                    c
                    for c in fallback_matches
                    if c.login and _is_external_human(c.login, c.login_is_bot, cfg)
                ]
                matched += eligible[:1]
    for commit in matched[:1]:
        if not item.prs or not people:
            add(commit.login, commit.login_is_bot)
    item.authors = people


def new_contributors(
    commits: list[Commit],
    gh: GitHub,
    prev_tag: str | None,
    cfg: Config,
    pr_authors: dict[int, tuple[str, bool]] | None = None,
) -> list[tuple[str, str]]:
    """External humans whose first merged contribution is in this range.

    ``commits`` come from the compare API in chronological order, so the first
    commit seen per login is the earliest. A login is celebrated only when GitHub
    shows no commit or merged PR by it before ``prev_tag``. Returns
    ``(login, reference)`` where the reference is ``#PR`` or a short SHA.
    """
    if prev_tag is None:
        return []
    first_seen: dict[str, str] = {}
    for commit in commits:
        if _PLUMBING_SUBJECT.match(commit.subject):
            continue
        pr = re.search(r"\(#(\d+)\)\s*$", commit.subject)
        ref = f"#{pr[1]}" if pr else commit.sha[:7]
        people: list[str] = []
        if pr and pr_authors:
            known = pr_authors.get(int(pr[1]))
            if known and _is_external_human(known[0], known[1], cfg):
                people.append(known[0])
        if commit.login and _is_external_human(commit.login, commit.login_is_bot, cfg):
            people.append(commit.login)
        for login in people:
            if login:
                first_seen.setdefault(login, ref)
    return [
        (login, ref)
        for login, ref in first_seen.items()
        if not gh.had_prior_contribution(login, prev_tag)
    ]


# --------------------------------------------------------------------------- rendering


def render(
    tag: str,
    parsed: Parsed,
    cfg: Config,
    prev_tag: str | None,
    firsts: list[tuple[str, str]],
    reconstructed_from: str | None = None,
) -> str:
    def canon(text: str) -> str:
        for old in cfg.legacy_repos:
            text = text.replace(f"github.com/{old}/", f"github.com/{cfg.repo}/")
        return text

    out: list[str] = [f"## {tag}" + (f" ({parsed.date})" if parsed.date else ""), ""]
    notes = list(parsed.notes)
    if reconstructed_from:
        notes.append(
            f"_The original release text contained only a compare link. This summary was "
            f"reconstructed from the commits in `{reconstructed_from}`._"
        )
    if notes:
        out += ["### Notes", "", *map(canon, notes), ""]
    if parsed.highlights:
        out += ["### Highlights", "", *map(canon, parsed.highlights), ""]
    by_section: dict[str, list[Item]] = {}
    for item in parsed.items:
        by_section.setdefault(item.section, []).append(item)
    for name in SECTION_ORDER:
        section_items = by_section.pop(name, [])
        if name == "Breaking Changes" and (section_items or parsed.upgrade):
            out += [f"### {SECTION_EMOJI[name]}{name}", ""]
            out += [i.line() for i in section_items]
            if parsed.upgrade:
                title = parsed.upgrade_title or "Upgrade notes"
                out += ["", f"#### {title}", "", *map(canon, parsed.upgrade)]
            out.append("")
        elif section_items:
            out += [f"### {name}", "", *(i.line() for i in section_items), ""]
    if firsts:
        out += ["### New Contributors", ""]
        for login, ref in firsts:
            out.append(f"- @{login} made their first contribution in {ref}")
        out.append("")
    rest = [i for name, group in by_section.items() for i in group]
    classified = any(
        by_section_name in SECTION_ORDER for by_section_name in (i.section for i in parsed.items)
    )
    if rest and not classified:
        out += ["### Changes", "", *(i.line() for i in rest), ""]
    elif rest:
        out += [
            f"<details><summary>Documentation, maintenance and other changes ({len(rest)})"
            "</summary>",
            "",
            *(i.line() for i in rest),
            "",
            "</details>",
            "",
        ]
    if not parsed.items and not (parsed.highlights or notes or parsed.upgrade):
        out += [
            "_No user-facing changes could be reconstructed from the release history; "
            "see the full changelog for the exact commits._",
            "",
        ]
    if prev_tag:
        out.append(f"**Full Changelog**: https://github.com/{cfg.repo}/compare/{prev_tag}...{tag}")
    out += ["", MARKER]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).rstrip() + "\n"


# --------------------------------------------------------------------------- orchestration


def _version_key(tag: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", tag))


def previous_tag(
    tag: str, releases: list[tuple[str, str]], parsed: Parsed | None = None
) -> str | None:
    ordered = sorted((t for t, _ in releases), key=_version_key)
    if tag in ordered and ordered.index(tag) > 0:
        return ordered[ordered.index(tag) - 1]
    return parsed.compare_prev if parsed else None


def _commit_items(commits: list[Commit]) -> list[Item]:
    items: list[Item] = []
    for commit in commits:
        if _PLUMBING_SUBJECT.match(commit.subject):
            continue
        _check_size(commit.message)
        subject = re.sub(r"\(#\d+\)$", "", commit.subject.rstrip()).rstrip()
        pr = re.search(r"\(#(\d+)\)\s*$", commit.subject)
        item = parse_item(subject, None)
        item.title = _plain_commit_text(item.title)
        item.shas = [commit.sha[:7].lower()]
        item.prs = [int(pr[1])] if pr else []
        in_breaking = False
        for line in commit.message.splitlines()[1:]:
            breaking = _BREAKING_FOOTER.match(line)
            if breaking:
                in_breaking = True
                item.section = "Breaking Changes"
                if breaking[1].strip():
                    item.extra.append("  " + _plain_commit_text(breaking[1].rstrip()))
            elif _FOOTER_TOKEN.match(line):
                in_breaking = False
            elif in_breaking and line.strip():
                item.extra.append("  " + _plain_commit_text(line.rstrip()))
            elif in_breaking and item.extra and item.extra[-1]:
                item.extra.append("")
        while item.extra and not item.extra[-1]:
            item.extra.pop()
        items.append(item)
    return items


def _drop_spans(text: str, opener: str, closer: str) -> str:
    """Delete every ``opener``...``closer`` span in one forward pass; an unclosed opener stays.

    A lazy regex such as ``<!--.*?-->`` rescans the whole tail for every unclosed opener, which
    is quadratic. Once ``find`` misses a closer, no later opener can have one, so the scan ends.
    """
    kept: list[str] = []
    position = 0
    while (start := text.find(opener, position)) >= 0:
        end = text.find(closer, start + len(opener))
        if end < 0:
            break
        kept.append(text[position:start])
        position = end + len(closer)
    kept.append(text[position:])
    return "".join(kept)


def _plain_commit_text(text: str) -> str:
    text = _drop_spans(text, "<", ">")
    text = text.replace("[", r"\[").replace("]", r"\]")
    return re.sub(r"(?<![\w`])@[A-Za-z0-9_-]+", lambda m: f"`{m[0]}`", text)


def apply_annotations(parsed: Parsed, blocks: dict[str, list[str]]) -> None:
    """Append maintainer-supplied clarifications once (re-rendering never duplicates)."""
    for name in ("notes", "highlights", "upgrade"):
        lines = blocks.get(name, [])
        target: list[str] = getattr(parsed, name)
        if lines and not any(
            target[i : i + len(lines)] == lines for i in range(len(target) - len(lines) + 1)
        ):
            target.extend(["", *lines] if target else lines)


def build_notes(
    tag: str,
    original: str,
    gh: GitHub,
    cfg: Config,
    published: str | None = None,
) -> str:
    _check_size(original)
    releases = gh.releases()
    parsed = parse_body(original, cfg)
    prev = previous_tag(tag, releases, parsed)
    if parsed.date is None and published:
        parsed.date = published[:10]
    commits = gh.compare(prev, tag) if prev else []
    reconstructed = None
    if not parsed.items and not (parsed.highlights or parsed.notes or parsed.upgrade) and commits:
        parsed.items = _commit_items(commits)
        reconstructed = f"{prev}...{tag}"
    apply_annotations(parsed, cfg.annotations.get(tag, {}))
    pr_authors = gh.pr_authors()
    for item in parsed.items:
        attribute(item, commits, pr_authors, cfg)
    firsts = new_contributors(commits, gh, prev, cfg, pr_authors)
    body = render(tag, parsed, cfg, prev, firsts, reconstructed)
    problems = verify(original, body, tag, cfg)
    if problems:
        raise ValueError(f"{tag}: refusing to produce notes: " + "; ".join(problems))
    return body


def verify(original: str, new: str, tag: str, cfg: Config) -> list[str]:
    _check_size(original)
    _check_size(new)
    problems: list[str] = []
    stripped = drop_html_comments(original)
    # Unverified "New Contributors" claims are intentionally replaced, not preserved.
    stripped = re.sub(
        r"^#{2,4}[^\n]*New Contributors[^\n]*\n(?:(?!#{2,4} |\*{0,2}Full Changelog).*\n?)*",
        "",
        stripped,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    old_prs, old_shas = _references(stripped, cfg)
    new_prs, new_shas = _references(new, cfg)
    for pr in sorted(old_prs - new_prs):
        problems.append(f"lost PR reference #{pr}")
    for sha in sorted(old_shas - new_shas):
        problems.append(f"lost commit reference {sha}")
    for phrase in cfg.protected.get(tag, []):
        if phrase not in new:
            problems.append(f"protected phrase missing: {phrase!r}")
    return sorted(set(problems))


def _references(body: str, cfg: Config) -> tuple[set[int], set[str]]:
    prs: set[int] = set()
    shas: set[str] = set()
    for match in _GITHUB_REF.finditer(body):
        local = _local_ref(match[0], cfg)
        if local is not None:
            kind, ref = local
            if kind == "commit":
                shas.add(ref)
            else:
                prs.add(int(ref))
    # Only a link's URL identifies it; its label is display text, so a foreign link labelled
    # "#12" must not stand in for local PR 12. Each link becomes a space, never nothing, so
    # "#" before a link and "12" after it cannot join into a reference.
    plain = "\n".join(_outside_links(line) for line in body.splitlines())
    prs.update(int(m[1]) for m in re.finditer(r"(?<![\w/])#(\d+)\b", plain))
    shas.update(m[1][:7].lower() for m in re.finditer(r"`([0-9a-fA-F]{7,40})`", plain))
    return prs, shas


# --------------------------------------------------------------------------- gh client


class GitHubApi:
    """GitHub REST API implementation of :class:`GitHub` (token from the environment).

    Uses ``http.client`` and an explicit ``GH_TOKEN``/``GITHUB_TOKEN`` instead of
    spawning the ``gh`` CLI, so the tool needs no subprocess. Locally:
    ``GH_TOKEN=$(gh auth token) python3 -m tools.release_notes ...``.
    """

    HOST = "api.github.com"

    def __init__(self, repo: str) -> None:
        self.repo = repo
        self._token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
        self._prs: dict[int, tuple[str, bool]] | None = None
        self._cache: dict[str, Json] = {}
        self._veterans: set[str] = set()
        self._release_cache: list[dict[str, Json]] | None = None
        self._deadline = monotonic() + 120

    def _remaining(self) -> float:
        remaining = self._deadline - monotonic()
        if remaining <= 0:
            raise GitHubError("120 second command deadline exceeded")
        return remaining

    def _request(self, method: str, path: str, payload: dict[str, Json] | None = None) -> Json:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "release-notes-tool",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        body = json.dumps(payload) if payload is not None else None
        conn = http.client.HTTPSConnection(self.HOST, timeout=min(30, self._remaining()))
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            raw = response.read().decode("utf-8")
        except (OSError, http.client.HTTPException, UnicodeError) as err:
            raise GitHubError("GitHub transport failed") from err
        finally:
            conn.close()
        self._remaining()
        if response.status not in ({200} if method == "GET" else {200, 201}):
            raise GitHubError(f"{method} {path} -> HTTP {response.status}")
        try:
            data: Json = json.loads(raw)
        except ValueError as err:
            raise GitHubError("GitHub returned invalid JSON") from err
        return data

    def _get(self, path: str) -> Json:
        self._remaining()
        if path not in self._cache:
            self._cache[path] = self._request("GET", path)
        return self._cache[path]

    def _pages(self, path: str) -> list[dict[str, Json]]:
        joiner = "&" if "?" in path else "?"
        items: list[dict[str, Json]] = []
        for page in range(1, 51):
            self._remaining()
            batch = _object_list(self._request("GET", f"{path}{joiner}per_page=100&page={page}"))
            items.extend(batch)
            if len(batch) < 100:
                return items
        raise GitHubError("GitHub pagination exceeds 50 page limit")

    def _all_releases(self) -> list[dict[str, Json]]:
        if self._release_cache is None:
            self._release_cache = self._pages(f"/repos/{self.repo}/releases")
            for release in self._release_cache:
                if type(release.get("draft")) is not bool:
                    raise GitHubError("release draft must be a boolean")
                _string(release.get("tag_name"))
                _string(release.get("published_at") or release.get("created_at"))
        return self._release_cache

    def releases(self) -> list[tuple[str, str]]:
        return [
            (_string(r.get("tag_name")), _string(r.get("published_at") or r.get("created_at")))
            for r in self._all_releases()
            if not r["draft"]
        ]

    def release_body(self, tag: str) -> str:
        return self.release_metadata(tag)["body"]

    def release_metadata(self, tag: str) -> ReleaseMetadata:
        for release in self._all_releases():
            if release["tag_name"] == tag:
                identifier = release.get("id")
                if type(identifier) is not int:
                    raise GitHubError("release id must be an integer")
                published = release.get("published_at")
                return {
                    "id": identifier,
                    "tagName": tag,
                    "body": _string(release.get("body") or ""),
                    "publishedAt": _string(published) if published is not None else None,
                }
        raise GitHubError(f"no release for {tag}")

    def compare(self, base: str, head: str) -> list[Commit]:
        commits: list[Commit] = []
        path = f"/repos/{self.repo}/compare/{quote(base, safe='')}...{quote(head, safe='')}"
        for page in range(1, 51):
            self._remaining()
            data = _object(self._get(f"{path}?per_page=100&page={page}"))
            batch = _object_list(data.get("commits"))
            for raw in batch:
                msg = _string(_object(raw.get("commit")).get("message"))
                author = _object(raw["author"]) if raw.get("author") is not None else {}
                login = author.get("login")
                commits.append(
                    Commit(
                        sha=_string(raw.get("sha")),
                        subject=msg.splitlines()[0] if msg else "",
                        message=msg,
                        login=_string(login) if login is not None else None,
                        login_is_bot=author.get("type") == "Bot",
                    )
                )
            if len(batch) < 100:
                return commits
        raise GitHubError("GitHub compare exceeds 50 page limit")

    def pr_authors(self) -> dict[int, tuple[str, bool]]:
        if self._prs is None:
            self._prs = {}
            for p in self._pages(f"/repos/{self.repo}/pulls?state=closed"):
                if "merged_at" not in p or "user" not in p:
                    raise GitHubError("PR response lacks merge or author evidence")
                if p.get("merged_at") and p.get("user"):
                    user = _object(p["user"])
                    number = p.get("number")
                    if type(number) is not int:
                        raise GitHubError("PR number must be an integer")
                    self._prs[number] = (_string(user.get("login")), user.get("type") == "Bot")
        return self._prs

    def had_prior_contribution(self, login: str, before_tag: str) -> bool:
        """True when GitHub shows an earlier contribution, or when it cannot tell.

        Failing closed means an unverifiable login is never celebrated as new.
        """
        if login in self._veterans:
            return True  # an earlier contribution is also earlier than any later tag
        try:
            ref = _object(self._get(f"/repos/{self.repo}/commits/{quote(before_tag, safe='')}"))
            committer = _object(_object(ref.get("commit")).get("committer"))
            before = _string(committer.get("date"))
            found = bool(
                _object_list(
                    self._get(
                        f"/repos/{self.repo}/commits?author={quote(login, safe='')}"
                        f"&until={quote(before, safe='')}&per_page=1"
                    )
                )
            )
            if not found:
                query = quote(
                    f"repo:{self.repo} is:pr is:merged author:{login} merged:<{before}", safe=""
                )
                result = _object(self._get(f"/search/issues?q={query}"))
                count = result.get("total_count")
                if result.get("incomplete_results") is not False or type(count) is not int:
                    return True
                if count < 0:
                    return True
                found = count > 0
        except (GitHubError, KeyError, ValueError, OSError):
            return True
        if found:
            self._veterans.add(login)
        return found

    def set_body(self, tag: str, body: str, original: str) -> None:
        _check_size(body)
        release = _object(
            self._request("GET", f"/repos/{self.repo}/releases/tags/{quote(tag, safe='')}")
        )
        if (release.get("body") or "") != original:
            raise GitHubError(
                "release body changed since the build snapshot; refusing concurrent edit"
            )
        identifier = release.get("id")
        if type(identifier) is not int:
            raise GitHubError("release id must be an integer")
        _object(self._request("PATCH", f"/repos/{self.repo}/releases/{identifier}", {"body": body}))


def _object(value: Json) -> dict[str, Json]:
    if not isinstance(value, dict):
        raise GitHubError("GitHub response must be an object")
    return value


def _object_list(value: Json) -> list[dict[str, Json]]:
    if not isinstance(value, list) or len(value) > 100:
        raise GitHubError("GitHub response must be a list of at most 100 objects")
    return [_object(item) for item in value]


def _string(value: Json) -> str:
    if not isinstance(value, str):
        raise GitHubError("GitHub response field must be a string")
    return value


# --------------------------------------------------------------------------- CLI


def _backup_tags(directory: Path) -> list[Path]:
    return sorted((p for p in directory.glob("v*.json")), key=lambda p: _version_key(p.stem))


def cmd_preview(args: argparse.Namespace, cfg: Config, gh: GitHub) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    failures = 0
    summary: list[str] = []
    for path in _backup_tags(Path(args.backup)):
        data = json.loads(path.read_text(encoding="utf-8"))
        tag = data["tagName"]
        old = data["body"] or ""
        try:
            new = build_notes(tag, old, gh, cfg, data.get("publishedAt"))
        except ValueError as err:
            failures += 1
            summary.append(f"FAIL {tag}: {err}")
            continue
        (out / f"{tag}.md").write_text(new, encoding="utf-8")
        diff = "".join(
            difflib.unified_diff(
                old.splitlines(True), new.splitlines(True), f"{tag} (current)", f"{tag} (new)"
            )
        )
        (out / f"{tag}.diff").write_text(diff, encoding="utf-8")
        credited = sorted(
            {a for m in re.findall(r"by (@[\w\-]+(?:, @[\w\-]+)*)", new) for a in m.split(", ")}
        )
        summary.append(
            f"ok   {tag}: {len(old)} -> {len(new)} chars; credits: {', '.join(credited) or '-'}"
        )
    (out / "SUMMARY.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    print("\n".join(summary))
    return 1 if failures else 0


def cmd_render(args: argparse.Namespace, cfg: Config, gh: GitHub) -> int:
    published = dict(gh.releases()).get(args.tag)
    original = (
        Path(args.body_file).read_text(encoding="utf-8")
        if args.body_file
        else gh.release_body(args.tag)
    )
    sys.stdout.write(build_notes(args.tag, original, gh, cfg, published))
    return 0


def _are_similar_changes(t1: str, t2: str, threshold: float = 0.75) -> bool:
    k1 = t1.lower().strip()
    k2 = t2.lower().strip()
    if k1 == k2:
        return True
    return difflib.SequenceMatcher(None, k1, k2).ratio() >= threshold


def _extract_scope(title: str) -> str | None:
    m = re.match(r"^\*\*([^*]+):\*\*", title)
    return m.group(1).lower() if m else None


def _desc(title: str) -> str:
    return re.sub(r"^\*\*[^*]+:\*\*\s+", "", title).strip().lower()


ALLOW_WORDS = {
    "allow",
    "allows",
    "allowed",
    "allowing",
    "permit",
    "permits",
    "permitted",
    "permitting",
    "enable",
    "enables",
    "enabled",
    "enabling",
}
FORBID_WORDS = {
    "forbid",
    "forbids",
    "forbidden",
    "forbidding",
    "prohibit",
    "prohibits",
    "prohibited",
    "prohibiting",
    "disallow",
    "disallows",
    "disallowed",
    "disallowing",
    "restrict",
    "restricts",
    "restricted",
    "restricting",
    "disable",
    "disables",
    "disabled",
    "disabling",
    "prevent",
    "prevents",
    "prevented",
    "preventing",
}
ACCEPT_WORDS = {"accept", "accepts", "accepted", "accepting"}
REJECT_WORDS = {"reject", "rejects", "rejected", "rejecting"}
INCLUDE_WORDS = {"include", "includes", "included", "including", "add", "adds", "added", "adding"}
EXCLUDE_WORDS = {
    "exclude",
    "excludes",
    "excluded",
    "excluding",
    "remove",
    "removes",
    "removed",
    "removing",
    "omit",
    "omits",
    "omitted",
    "omitting",
}
START_WORDS = {
    "start",
    "starts",
    "started",
    "starting",
    "begin",
    "begins",
    "beginning",
    "renew",
    "renews",
    "renewed",
    "renewing",
    "renewal",
    "renewals",
    "refresh",
    "refreshes",
    "refreshed",
    "refreshing",
    "acquire",
    "acquires",
    "acquired",
    "acquiring",
}
STOP_WORDS = {
    "stop",
    "stops",
    "stopped",
    "stopping",
    "end",
    "ends",
    "ended",
    "ending",
    "terminate",
    "terminates",
    "terminated",
    "terminating",
    "release",
    "releases",
    "released",
    "releasing",
}
RETAIN_WORDS = {
    "retain",
    "retains",
    "retained",
    "retaining",
    "keep",
    "keeps",
    "kept",
    "keeping",
    "preserve",
    "preserves",
    "preserved",
    "preserving",
}
DROP_WORDS = {
    "drop",
    "drops",
    "dropped",
    "dropping",
    "discard",
    "discards",
    "discarded",
    "discarding",
}
BEFORE_WORDS = {"before", "prior"}
AFTER_WORDS = {"after", "upon", "subsequent"}
CANCEL_WORDS = {
    "cancel",
    "cancels",
    "cancelled",
    "canceling",
    "cancelling",
    "cancellation",
    "abort",
    "aborts",
    "aborted",
    "aborting",
}
COMPLETE_WORDS = {
    "complete",
    "completes",
    "completed",
    "completing",
    "completion",
    "finish",
    "finishes",
    "finished",
    "finishing",
    "success",
}
RETRY_WORDS = {"retry", "retries", "retried", "retrying"}

OPPOSITE_WORD_GROUPS = [
    (ALLOW_WORDS, FORBID_WORDS),
    (ACCEPT_WORDS, REJECT_WORDS),
    (INCLUDE_WORDS, EXCLUDE_WORDS),
    (START_WORDS, STOP_WORDS),
    (RETAIN_WORDS, DROP_WORDS),
    (BEFORE_WORDS, AFTER_WORDS),
    (CANCEL_WORDS, COMPLETE_WORDS),
    (CANCEL_WORDS, RETRY_WORDS),
]

NEGATION_PATTERNS = [
    r"\bnot\b",
    r"\bno\b",
    r"\bnever\b",
    r"\bdo not\b",
    r"\bdoes not\b",
    r"\bdid not\b",
    r"\bdon't\b",
    r"\bdoesn't\b",
    r"\bdidn't\b",
    r"\bcannot\b",
    r"\bcan't\b",
    r"\bwithout\b",
]


def _has_negation(text: str) -> bool:
    return any(re.search(pat, text, re.IGNORECASE) for pat in NEGATION_PATTERNS)


def _are_contradictory(t1: str, t2: str) -> bool:
    w1 = set(re.findall(r"[a-z0-9_-]+", t1.lower()))
    w2 = set(re.findall(r"[a-z0-9_-]+", t2.lower()))
    for g1, g2 in OPPOSITE_WORD_GROUPS:
        if (w1 & g1 and w2 & g2) or (w1 & g2 and w2 & g1):
            return True
    if _has_negation(t1) != _has_negation(t2):
        return True
    neg1 = set(re.findall(r"\bnot\s+([a-z]+)\b", t1.lower()))
    neg2 = set(re.findall(r"\bnot\s+([a-z]+)\b", t2.lower()))
    if neg1 and neg2 and neg1 != neg2:
        return True
    return False


def _evidence_match(t1: str, t2: str) -> bool:
    d1 = _desc(t1)
    d2 = _desc(t2)
    if _are_contradictory(d1, d2):
        return False
    ratio = difflib.SequenceMatcher(None, d1, d2).ratio()
    if ratio >= 0.68:
        return True
    w1 = set(re.findall(r"\w{4,}", d1))
    w2 = set(re.findall(r"\w{4,}", d2))
    return len(w1 & w2) >= 3 and ratio >= 0.60


def _is_valid_consolidation(
    n_idx: int,
    orig: Item,
    o_idx: int,
    all_orig_shas: set[str],
    exact_claimed_new: dict[int, str],
    exact_matched_orig: set[int],
    orig_items: list[Item],
    unmatched_orig: list[tuple[int, Item, set[int], set[str], str | None]],
    claimed_consolidation: set[int],
) -> bool:
    if n_idx not in exact_claimed_new and n_idx not in claimed_consolidation:
        claimed_consolidation.add(n_idx)
        return True
    if n_idx in exact_claimed_new:
        exact_key = exact_claimed_new[n_idx]
        exact_origs = [orig_items[i] for i in exact_matched_orig if orig_items[i].key == exact_key]
        exact_shas: set[str] = set()
        for eo in exact_origs:
            exact_shas.update(eo.shas)
        if not all_orig_shas.issubset(exact_shas) and n_idx not in claimed_consolidation:
            claimed_consolidation.add(n_idx)
            return True
        if any(
            all_orig_shas and all_orig_shas == set(eo.shas) and bool(orig.prs) != bool(eo.prs)
            for eo in exact_origs
        ):
            return True
    if n_idx in claimed_consolidation and any(
        orig_items[prev_i].key == orig.key
        for prev_i, _, _, _, _ in unmatched_orig
        if prev_i < o_idx
    ):
        return True
    return False


def _has_extra_preservation(orig: Item, item: Item) -> bool:
    orig_extra = [line.strip() for line in orig.extra if line.strip()]
    item_extra = [line.strip() for line in item.extra if line.strip()]
    if orig_extra and not item_extra:
        return False
    item_text = " ".join(item_extra).lower()
    for line in orig_extra:
        for it_line in item_extra:
            if _are_contradictory(line, it_line):
                return False
        words = set(re.findall(r"\w{4,}", line.lower()))
        item_words = set(re.findall(r"\w{4,}", item_text))
        if words and len(words & item_words) < len(words) * 0.5:
            return False
    return True


def _check_source_preservation(original: str, new: str, tag: str, cfg: Config) -> list[str]:
    orig_items = parse_body(original, cfg).items
    new_items = parse_body(new, cfg).items
    orig_prs: set[int] = set()
    orig_shas: set[str] = set()
    for item in orig_items:
        orig_prs.update(item.prs)
        orig_shas.update(sha[:7].lower() for sha in item.shas)
        full_text = item.title + "\n" + "\n".join(item.extra)
        p, s = _references(full_text, cfg)
        orig_prs.update(p)
        orig_shas.update(s)

    new_prs: set[int] = set()
    new_shas: set[str] = set()
    for item in new_items:
        new_prs.update(item.prs)
        new_shas.update(sha[:7].lower() for sha in item.shas)
        full_text = item.title + "\n" + "\n".join(item.extra)
        p, s = _references(full_text, cfg)
        new_prs.update(p)
        new_shas.update(s)

    change_problems: list[str] = []
    for pr in sorted(orig_prs - new_prs):
        change_problems.append(f"lost change PR reference #{pr}")
    for sha in sorted(orig_shas - new_shas):
        change_problems.append(f"lost change commit reference {sha}")

    exact_matched_orig: set[int] = set()
    exact_claimed_new: dict[int, str] = {}
    for o_idx, orig in enumerate(orig_items):
        if not orig.key:
            continue
        o_prs, o_shas = _references(orig.title + "\n" + "\n".join(orig.extra), cfg)
        all_orig_prs = set(orig.prs) | o_prs
        all_orig_shas = set(orig.shas) | o_shas
        for n_idx, item in enumerate(new_items):
            if n_idx in exact_claimed_new and exact_claimed_new[n_idx] != orig.key:
                continue
            if orig.key == item.key:
                if orig.section == "Breaking Changes" and item.section != "Breaking Changes":
                    continue
                i_prs, i_shas = _references(item.title + "\n" + "\n".join(item.extra), cfg)
                all_item_prs = set(item.prs) | i_prs
                all_item_shas = set(item.shas) | i_shas
                if (
                    all_orig_prs.issubset(all_item_prs)
                    and all_orig_shas.issubset(all_item_shas)
                    and _has_extra_preservation(orig, item)
                ):
                    exact_matched_orig.add(o_idx)
                    exact_claimed_new[n_idx] = orig.key
                    break

    unmatched_orig: list[tuple[int, Item, set[int], set[str], str | None]] = []
    for o_idx, orig in enumerate(orig_items):
        if not orig.key:
            continue
        if o_idx in exact_matched_orig:
            continue
        orig_scope = _extract_scope(orig.title)
        o_prs, o_shas = _references(orig.title + "\n" + "\n".join(orig.extra), cfg)
        all_orig_prs = set(orig.prs) | o_prs
        all_orig_shas = set(orig.shas) | o_shas
        unmatched_orig.append((o_idx, orig, all_orig_prs, all_orig_shas, orig_scope))

    claimed_consolidation: set[int] = set()
    for o_idx, orig, all_orig_prs, all_orig_shas, orig_scope in unmatched_orig:
        matched = False
        for n_idx, item in enumerate(new_items):
            item_scope = _extract_scope(item.title)
            i_prs, i_shas = _references(item.title + "\n" + "\n".join(item.extra), cfg)
            all_item_prs = set(item.prs) | i_prs
            all_item_shas = set(item.shas) | i_shas

            if (
                orig.section != "Breaking Changes"
                and all_orig_shas
                and all_orig_shas.issubset(all_item_shas)
                and orig_scope == item_scope
                and all_orig_prs.issubset(all_item_prs)
                and _evidence_match(orig.title, item.title)
                and _has_extra_preservation(orig, item)
                and _is_valid_consolidation(
                    n_idx,
                    orig,
                    o_idx,
                    all_orig_shas,
                    exact_claimed_new,
                    exact_matched_orig,
                    orig_items,
                    unmatched_orig,
                    claimed_consolidation,
                )
            ):
                matched = True
                break
        if not matched:
            change_problems.append(f"lost change item {orig.title!r}")

    for phrase in cfg.protected.get(tag, []):
        if phrase not in new:
            change_problems.append(f"protected phrase missing: {phrase!r}")
    return change_problems


def cmd_apply(args: argparse.Namespace, cfg: Config, gh: GitHub) -> int:
    original = gh.release_body(args.tag)
    source_file = getattr(args, "source_file", None)
    if source_file and not args.force:
        raise ValueError("--source-file requires --force")
    if MARKER in original and not args.force:
        action = "would be skipped" if args.dry_run else "nothing to do"
        print(f"{args.tag}: already standardized; {action}")
        return 0
    published = dict(gh.releases()).get(args.tag)
    source = original
    if source_file:
        # Re-render from the pristine pre-standardization body, so a changed annotation replaces
        # the previous one instead of being appended next to it. The write is still guarded
        # against the live body, which is what set_body() compares.
        source = Path(source_file).read_text(encoding="utf-8")
    new = build_notes(args.tag, source, gh, cfg, published)
    if source_file:
        change_problems = _check_source_preservation(original, new, args.tag, cfg)
        if change_problems:
            raise ValueError(
                f"{args.tag}: candidate drops change references present in live release: "
                + "; ".join(change_problems)
            )
    if args.dry_run:
        sys.stdout.write(new)
        return 0
    if args.backup:
        directory = Path(args.backup)
        directory.mkdir(parents=True, exist_ok=True)
        metadata = gh.release_metadata(args.tag)
        metadata["body"] = original
        with (directory / f"{quote(args.tag, safe='')}.json").open("x", encoding="utf-8") as backup:
            json.dump(metadata, backup, indent=2)
    gh.set_body(args.tag, new, original)
    print(f"{args.tag}: release notes updated")
    return 0


_CANONICAL_RANKS: dict[str, int] = {
    "notes": 10,
    "highlights": 20,
    "breaking changes": 30,
    "features": 40,
    "bug fixes": 50,
    "performance": 60,
    "reverts": 70,
    "new contributors": 80,
    "changes": 90,
    "other changes": 90,
}

_SECTION_ALIASES: dict[str, str] = {
    "breaking": "breaking changes",
    "breaking change": "breaking changes",
    "added": "features",
    "feat": "features",
    "feature": "features",
    "fixes": "bug fixes",
    "fix": "bug fixes",
    "fixed": "bug fixes",
    "perf": "performance",
    "revert": "reverts",
}

_BYLINE_SPAN = re.compile(
    r"(?:^|(?<![a-zA-Z0-9]))(?:by|\*+by\*+|_+by_+)\s+([^\n]+?)(?=\s*(?:\([#0-9a-fA-F`,\s/.-]+\)|<!--|$))",
    re.IGNORECASE,
)
_USER_HANDLE = re.compile(r"@([A-Za-z0-9_/-]+(?:\[[a-zA-Z0-9_-]+\])?)", re.IGNORECASE)
_NEW_CONTRIBUTOR_PATTERN = re.compile(
    r"^[-*]\s+@(?P<login>[A-Za-z0-9_/\[\]-]+)\s+made their first contribution in\s+"
    r"(?P<ref>#\d+|`[0-9a-fA-F]{7,40}`|[0-9a-fA-F]{7,40}|"
    r"https?://github\.com/[^/\s]+/[^/\s]+/(?:pull/\d+|commit/[0-9a-fA-F]{7,40}))\s*$"
)
_PLACEHOLDER_PATTERN = re.compile(
    r"(?:<!--\s*(?:describe\b|add\b|list\b|insert\b|TODO\b|username\b|contributor\b|placeholder\b|PR\s+number\b).*?-->|"
    r"\bTODO\b|<placeholder>)",
    re.IGNORECASE,
)


def _matches_release_version(head_tag: str, release_version: str | None) -> bool:
    if release_version is None:
        return True
    clean_ver = release_version[1:] if release_version.startswith("v") else release_version
    allowed = {release_version, clean_ver, f"v{clean_ver}"}
    return head_tag in allowed


def _clean_heading(heading: str) -> str:
    cleaned = drop_html_comments(heading).strip()
    cleaned = re.sub(r"[\u2600-\u27bf\U0001f300-\U0001f9ff\ufe00-\ufe0f]", "", cleaned)
    return cleaned.strip()


def _classify_offline_heading(
    line: str,
    idx: int,
    cfg: Config,
    problems: list[str],
    release_version: str | None = None,
) -> tuple[int, str] | None:
    stripped = drop_html_comments(line).strip()
    if not stripped:
        return None
    if stripped.startswith("### "):
        title = _clean_heading(stripped[4:])
        normalized = title.lower()
        canonical = _SECTION_ALIASES.get(normalized, normalized)
        rank = _CANONICAL_RANKS.get(canonical, -1)
        return rank, title
    if stripped.startswith("<details"):
        return 90, "Documentation, maintenance and other changes"
    full_cg = re.match(r"^\*{0,2}Full Changelog:?\*{0,2}:?\s*(.*)$", stripped, re.IGNORECASE)
    if full_cg:
        target = full_cg.group(1).strip()
        has_compare = False
        link_m = re.match(r"^\[.*?\]\(\s*(?:<([^>]+)>|(\S+?))(?:\s+[\"'(].*?[\"')])?\s*\)$", target)
        if link_m:
            target = (link_m.group(1) or link_m.group(2)).strip()
        if target.startswith("http://") or target.startswith("https://"):
            try:
                parsed_url = urlsplit(target)
            except ValueError:
                parsed_url = None
            if (
                parsed_url is not None
                and parsed_url.netloc in ("github.com", "www.github.com")
                and not parsed_url.query
                and not parsed_url.fragment
            ):
                path = parsed_url.path.strip("/")
                parts = path.split("/")
                if len(parts) == 4 and parts[2] == "compare":
                    repo = f"{parts[0]}/{parts[1]}"
                    if repo == cfg.repo or repo in cfg.legacy_repos:
                        compare_str = parts[3]
                        endpoints = compare_str.split("...")
                        if len(endpoints) == 2:
                            t1, t2 = endpoints[0], endpoints[1]
                            if (
                                t1
                                and t2
                                and ".." not in t1
                                and ".." not in t2
                                and not t1.startswith(".")
                                and not t1.endswith(".")
                                and not t2.startswith(".")
                                and not t2.endswith(".")
                                and re.match(r"^[a-zA-Z0-9_.-]+$", t1)
                                and re.match(r"^[a-zA-Z0-9_.-]+$", t2)
                                and re.search(r"[a-zA-Z0-9]", t1)
                                and re.search(r"[a-zA-Z0-9]", t2)
                            ):
                                if not _matches_release_version(t2, release_version):
                                    problems.append(
                                        f"line {idx}: Full Changelog head tag '{t2}' "
                                        f"does not match release heading '{release_version}'"
                                    )
                                    return 100, "Full Changelog"
                                has_compare = True
        elif target:
            endpoints = target.split("...")
            if len(endpoints) == 2:
                t1, t2 = endpoints[0], endpoints[1]
                if (
                    t1
                    and t2
                    and ".." not in t1
                    and ".." not in t2
                    and not t1.startswith(".")
                    and not t1.endswith(".")
                    and not t2.startswith(".")
                    and not t2.endswith(".")
                    and re.match(r"^[a-zA-Z0-9_.-]+$", t1)
                    and re.match(r"^[a-zA-Z0-9_.-]+$", t2)
                    and re.search(r"[a-zA-Z0-9]", t1)
                    and re.search(r"[a-zA-Z0-9]", t2)
                ):
                    if not _matches_release_version(t2, release_version):
                        problems.append(
                            f"line {idx}: Full Changelog head tag '{t2}' "
                            f"does not match release heading '{release_version}'"
                        )
                        return 100, "Full Changelog"
                    has_compare = True
        if not has_compare:
            problems.append(f"line {idx}: empty or malformed Full Changelog link")
        return 100, "Full Changelog"
    return None


def _is_empty_section_content(lines: list[tuple[int, str]]) -> bool:
    full_text = "\n".join(line for _, line in lines)
    cleaned = drop_html_comments(full_text)
    fence_char = ""
    fence_len = 0
    in_fence = False
    for line in cleaned.splitlines():
        if not in_fence:
            m = re.match(r"^ {0,3}(`{3,}[^`\n]*|~{3,}[^\n]*)$", line)
            if m:
                in_fence = True
                seq = re.match(r"^ {0,3}(`+|~+)", line).group(1)  # type: ignore[union-attr]
                fence_char = seq[0]
                fence_len = len(seq)
                continue
            stripped = line.strip()
            if not stripped:
                continue
            if stripped in ("-", "*", "- [ ]", "* [ ]", "</details>"):
                continue
            if stripped.startswith("<summary>") and stripped.endswith("</summary>"):
                continue
            return False
        else:
            pat = r"^ {0,3}" + re.escape(fence_char) + "{" + str(fence_len) + ",}\\s*$"
            if re.match(pat, line):
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
            if line.strip():
                return False
    return True


def _check_bylines(line: str, idx: int, cfg: Config, problems: list[str]) -> None:
    non_human_lower = {b.lower() for b in cfg.non_human_logins}
    owner_lower = (cfg.owner_login or "").lower()
    for match in _BYLINE_SPAN.finditer(line):
        span_text = match.group(1)
        if not span_text:
            continue
        for raw_login in _USER_HANDLE.findall(span_text):
            login = raw_login.rstrip("_*`")
            login_lower = login.lower()
            if owner_lower and login_lower == owner_lower:
                problems.append(
                    f"line {idx}: maintainer byline '@{login}' "
                    "(owner should not be credited with byline)"
                )
            elif (
                login_lower in non_human_lower
                or login_lower.startswith("app/")
                or login_lower.endswith("[bot]")
            ):
                problems.append(
                    f"line {idx}: bot credit '@{login}' (non-human accounts must not be credited)"
                )


def _check_new_contributors(
    content: list[tuple[int, str]], line_no: int, cfg: Config, problems: list[str]
) -> None:
    non_human_lower = {b.lower() for b in cfg.non_human_logins}
    owner_lower = (cfg.owner_login or "").lower()
    full_text = "\n".join(c_line for _, c_line in content)
    cleaned_text = drop_html_comments(full_text)
    for c_idx, c_line in enumerate(cleaned_text.splitlines(), start=line_no + 1):
        stripped = c_line.strip()
        if not stripped:
            continue
        match = _NEW_CONTRIBUTOR_PATTERN.match(stripped)
        if not match:
            problems.append(
                f"line {c_idx}: malformed New Contributors entry "
                "(expected '- @login made their first contribution in #PR or `SHA`')"
            )
        else:
            c_login = match.group("login")
            c_lower = c_login.lower()
            if owner_lower and c_lower == owner_lower:
                problems.append(
                    f"line {c_idx}: maintainer '@{c_login}' in New Contributors "
                    "(owner must not appear in New Contributors)"
                )
            elif (
                c_lower in non_human_lower
                or c_lower.startswith("app/")
                or c_lower.endswith("[bot]")
            ):
                problems.append(
                    f"line {c_idx}: bot credit '@{c_login}' in New Contributors "
                    "(non-human accounts must not appear in New Contributors)"
                )
            ref = match.group("ref")
            if ref.startswith("http://") or ref.startswith("https://"):
                try:
                    parsed_ref = urlsplit(ref)
                except ValueError:
                    parsed_ref = None
                if parsed_ref is not None:
                    path = parsed_ref.path.strip("/")
                    parts = path.split("/")
                    repo = f"{parts[0]}/{parts[1]}" if len(parts) >= 2 else ""
                    if repo != cfg.repo and repo not in cfg.legacy_repos:
                        problems.append(
                            f"line {c_idx}: foreign repository reference in "
                            f"New Contributors: {ref!r}"
                        )


def _check_subsections(content: list[tuple[int, str]], problems: list[str]) -> None:
    full_text = "\n".join(c_line for _, c_line in content)
    cleaned_text = drop_html_comments(full_text)
    sub_title: str | None = None
    sub_idx: int = 0
    has_content = False
    fence_char = ""
    fence_len = 0
    in_fence = False

    for c_idx, c_line in enumerate(cleaned_text.splitlines(), start=1):
        if not in_fence:
            m = re.match(r"^ {0,3}(`{3,}[^`\n]*|~{3,}[^\n]*)$", c_line)
            if m:
                in_fence = True
                seq = re.match(r"^ {0,3}(`+|~+)", c_line).group(1)  # type: ignore[union-attr]
                fence_char = seq[0]
                fence_len = len(seq)
                continue

            c_stripped = c_line.strip()
            if c_stripped.startswith("#### "):
                if sub_title is not None and not has_content:
                    problems.append(f"line {sub_idx}: empty subsection: {sub_title!r}")
                sub_title = c_stripped[5:].strip()
                sub_idx = c_idx
                has_content = False
                continue

            if (
                sub_title is not None
                and c_stripped
                and c_stripped not in ("-", "*", "- [ ]", "* [ ]")
            ):
                has_content = True
        else:
            pat = r"^ {0,3}" + re.escape(fence_char) + "{" + str(fence_len) + ",}\\s*$"
            if re.match(pat, c_line):
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
            if sub_title is not None and c_line.strip():
                has_content = True

    if sub_title is not None and not has_content:
        problems.append(f"line {sub_idx}: empty subsection: {sub_title!r}")


def _validate_sections(
    sections: list[tuple[str, int, int, list[tuple[int, str]]]],
    cfg: Config,
    problems: list[str],
) -> None:
    seen_ranks: dict[int, int] = {}
    highest_rank = 0
    for title, rank, line_no, content in sections:
        if rank == -1:
            problems.append(f"line {line_no}: unknown section header: {title!r}")
            continue
        if rank in seen_ranks:
            problems.append(f"line {line_no}: duplicate section: {title!r}")
        elif rank < highest_rank:
            problems.append(f"line {line_no}: out-of-order section: {title!r}")
        seen_ranks[rank] = line_no
        highest_rank = max(highest_rank, rank)

        if title != "Full Changelog" and _is_empty_section_content(content):
            problems.append(f"line {line_no}: empty section: {title!r}")

        _check_subsections(content, problems)

        normalized_title = _clean_heading(title).lower()
        if normalized_title == "new contributors":
            _check_new_contributors(content, line_no, cfg, problems)


def check_notes(body: str, cfg: Config) -> list[str]:
    _check_size(body)
    if not body.strip():
        return ["empty release notes body"]
    problems: list[str] = []

    for idx, line in enumerate(body.splitlines(), start=1):
        placeholder = _PLACEHOLDER_PATTERN.search(line)
        if placeholder:
            problems.append(f"line {idx}: unedited placeholder: {placeholder.group()!r}")

    cleaned_body = drop_html_comments(body)
    lines = cleaned_body.splitlines()
    sections: list[tuple[str, int, int, list[tuple[int, str]]]] = []
    current_title: str | None = None
    current_rank: int = -1
    current_line_no: int = 0
    current_content: list[tuple[int, str]] = []

    def flush_section() -> None:
        if current_title is not None:
            sections.append((current_title, current_rank, current_line_no, list(current_content)))

    has_version_heading: bool = False
    release_version: str | None = None
    fence_char: str = ""
    fence_len: int = 0
    in_fence: bool = False

    for idx, line in enumerate(lines, start=1):
        if not in_fence:
            m = re.match(r"^ {0,3}(`{3,}[^`\n]*|~{3,}[^\n]*)$", line)
            if m:
                in_fence = True
                seq = re.match(r"^ {0,3}(`+|~+)", line).group(1)  # type: ignore[union-attr]
                fence_char = seq[0]
                fence_len = len(seq)
                if current_title is not None:
                    current_content.append((idx, line))
                continue
        else:
            if current_title is not None:
                current_content.append((idx, line))
            pat = r"^ {0,3}" + re.escape(fence_char) + "{" + str(fence_len) + ",}\\s*$"
            if re.match(pat, line):
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue

        stripped = line.strip()
        if not stripped:
            if current_title is not None:
                current_content.append((idx, line))
            continue

        if re.match(r"^ {0,3}##\s+", line):
            m = re.match(
                r"^ {0,3}##\s+\[?(v?\d+\.\d+\.\d+(?:[a-zA-Z0-9_.-]+)?)\]?"
                r"(?:\([^)]*\))?\s*(?:\([^)]*\))?\s*$",
                line,
            )
            if m:
                has_version_heading = True
                release_version = m.group(1)
            flush_section()
            current_title = None
            current_rank = -1
            current_line_no = idx
            current_content = []
            continue

        if not re.match(r"^ {4,}", line):
            classified = _classify_offline_heading(line, idx, cfg, problems, release_version)
            if classified is not None:
                flush_section()
                rank, title = classified
                current_title = title
                current_rank = rank
                current_line_no = idx
                current_content = []
                continue

        if current_title is not None:
            current_content.append((idx, line))

        _check_bylines(line, idx, cfg, problems)

    flush_section()

    content_sections = [s for s in sections if s[0] != "Full Changelog"]
    if not has_version_heading:
        problems.append("missing release version heading (e.g. '## v1.0.0')")
    if not content_sections:
        problems.append("missing release content sections")

    _validate_sections(sections, cfg, problems)

    def _problem_sort_key(item: str) -> tuple[int, str]:
        m = re.match(r"^line\s+(\d+):", item)
        return (int(m.group(1)) if m else 0, item)

    return sorted(set(problems), key=_problem_sort_key)


def generate_template(
    tag: str,
    cfg: Config,
    prev_tag: str | None = None,
    date: str | None = None,
    sections: list[str] | None = None,
) -> str:
    requested = [s.strip().lower() for s in sections] if sections else ["features", "fixes"]
    section_map = {
        "notes": 10,
        "highlights": 20,
        "breaking": 30,
        "breaking changes": 30,
        "features": 40,
        "bug fixes": 50,
        "fixes": 50,
        "performance": 60,
        "perf": 60,
        "reverts": 70,
        "new contributors": 80,
        "contributors": 80,
    }
    ordered_keys = sorted(
        {s for s in requested if s in section_map},
        key=lambda s: section_map[s],
    )
    seen_ranks: set[int] = set()
    deduped_keys: list[str] = []
    for k in ordered_keys:
        r = section_map[k]
        if r not in seen_ranks:
            seen_ranks.add(r)
            deduped_keys.append(k)

    lines: list[str] = [f"## {tag}" + (f" ({date})" if date else ""), ""]

    for k in deduped_keys:
        r = section_map[k]
        if r == 10:
            lines += [
                "### Notes",
                "",
                "<!-- add status annotations or operational notes here -->",
                "",
            ]
        elif r == 20:
            lines += [
                "### Highlights",
                "",
                "<!-- describe brief user-facing summary, only if warranted -->",
                "",
            ]
        elif r == 30:
            lines += [
                "### \u26a0\ufe0f Breaking Changes",
                "",
                "- <!-- describe breaking change and affected users --> (#<!-- PR number -->)",
                "",
                "#### Upgrade notes",
                "",
                "<!-- describe migration instructions here -->",
                "",
            ]
        elif r == 40:
            lines += [
                "### Features",
                "",
                "- **scope:** <!-- describe new feature --> (#<!-- PR number -->)",
                "",
            ]
        elif r == 50:
            lines += [
                "### Bug Fixes",
                "",
                "- **scope:** <!-- describe bug fix --> (#<!-- PR number -->)",
                "",
            ]
        elif r == 60:
            lines += [
                "### Performance",
                "",
                "- **scope:** <!-- describe performance improvement --> (#<!-- PR number -->)",
                "",
            ]
        elif r == 70:
            lines += [
                "### Reverts",
                "",
                "- **scope:** <!-- describe reverted change --> (#<!-- PR number -->)",
                "",
            ]
        elif r == 80:
            lines += [
                "### New Contributors",
                "",
                "- @<!-- username --> made their first contribution in #<!-- PR number -->",
                "",
            ]

    if prev_tag:
        lines += [
            f"**Full Changelog**: https://github.com/{cfg.repo}/compare/{prev_tag}...{tag}",
            "",
        ]

    return "\n".join(lines).rstrip() + "\n"


def cmd_check(args: argparse.Namespace, cfg: Config) -> int:
    if getattr(args, "file", None):
        body = Path(args.file).read_text(encoding="utf-8")
    else:
        body = sys.stdin.read()
    problems = check_notes(body, cfg)
    if problems:
        for p in problems:
            print(f"release notes: {p}", file=sys.stderr)
        return 1
    print("release notes: OK")
    return 0


def cmd_template(args: argparse.Namespace, cfg: Config) -> int:
    sections: list[str] = []
    if getattr(args, "sections", None):
        sections.extend(s.strip().lower() for s in args.sections.split(",") if s.strip())
    if getattr(args, "highlights", False):
        sections.append("highlights")
    if getattr(args, "breaking", False):
        sections.append("breaking")
    if getattr(args, "features", False):
        sections.append("features")
    if getattr(args, "fixes", False):
        sections.append("fixes")
    if getattr(args, "perf", False):
        sections.append("perf")
    if getattr(args, "contributors", False):
        sections.append("contributors")
    if getattr(args, "notes", False):
        sections.append("notes")

    template = generate_template(
        tag=args.tag,
        cfg=cfg,
        prev_tag=getattr(args, "prev_tag", None),
        date=getattr(args, "date", None),
        sections=sections or None,
    )
    sys.stdout.write(template)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--config", default=str(CONFIG_PATH))
    sub = parser.add_subparsers(dest="command", required=True)
    p_prev = sub.add_parser("preview", help="render every backed-up release into --out")
    p_prev.add_argument("--backup", required=True, help="dir of vX.Y.Z.json release dumps")
    p_prev.add_argument("--out", required=True)
    p_render = sub.add_parser("render", help="print standardized notes for one tag")
    p_render.add_argument("tag")
    p_render.add_argument("--body-file")
    p_apply = sub.add_parser("apply", help="rewrite one GitHub Release body (idempotent)")
    p_apply.add_argument("tag")
    p_apply.add_argument("--dry-run", action="store_true")
    p_apply.add_argument("--force", action="store_true", help="re-render even if already done")
    p_apply.add_argument(
        "--source-file",
        help="re-render from this original body (use with --force) instead of the live body",
    )
    p_apply.add_argument("--backup", help="dir to save the previous body before editing")

    p_check = sub.add_parser("check", help="validate release notes markdown offline")
    p_check.add_argument(
        "--file", help="path to release notes markdown file (reads stdin if omitted)"
    )

    p_template = sub.add_parser("template", help="generate release notes template offline")
    p_template.add_argument("--tag", required=True, help="release tag, e.g. v0.14.3")
    p_template.add_argument("--prev-tag", help="previous release tag for compare link")
    p_template.add_argument("--date", help="release date (YYYY-MM-DD)")
    p_template.add_argument(
        "--sections", help="comma-separated list of sections (e.g. features,fixes)"
    )
    p_template.add_argument("--highlights", action="store_true", help="include Highlights section")
    p_template.add_argument(
        "--breaking", action="store_true", help="include Breaking Changes section"
    )
    p_template.add_argument("--features", action="store_true", help="include Features section")
    p_template.add_argument("--fixes", action="store_true", help="include Bug Fixes section")
    p_template.add_argument("--perf", action="store_true", help="include Performance section")
    p_template.add_argument(
        "--contributors", action="store_true", help="include New Contributors section"
    )
    p_template.add_argument("--notes", action="store_true", help="include Notes section")

    args = parser.parse_args(argv)
    cfg = Config.load(Path(args.config))
    if args.command == "check":
        return cmd_check(args, cfg)
    if args.command == "template":
        return cmd_template(args, cfg)
    gh = GitHubApi(cfg.repo)
    handler = {"preview": cmd_preview, "render": cmd_render, "apply": cmd_apply}[args.command]
    try:
        return handler(args, cfg, gh)
    except (GitHubError, ValueError, OSError) as err:
        print(f"release notes: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
