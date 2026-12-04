from __future__ import annotations

import argparse
from pathlib import Path
import sys

import pytest

from tests.test_release_notes import CFG, FakeGitHub
from tools import release_notes as rn


def test_apply_rejects_lost_upgrade_notes(tmp_path: Path) -> None:
    # Given: a published breaking change with migration instructions absent from the source.
    source = "## v1.0.1\n\n### Breaking Changes\n\n- Require shared storage (#12)\n"
    live = source + "\n#### Upgrade Notes\n\nSet STORAGE_URL before restarting workers.\n"
    path = tmp_path / "source.md"
    path.write_text(source, encoding="utf-8")
    gh = FakeGitHub(bodies={"v1.0.1": live})
    args = argparse.Namespace(
        tag="v1.0.1", force=True, source_file=str(path), dry_run=False, backup=None
    )
    # When/Then: a forced apply refuses the deletion before writing the release.
    with pytest.raises(ValueError, match="lost upgrade"):
        rn.cmd_apply(args, CFG, gh)
    assert gh.bodies["v1.0.1"] == live


def test_apply_accepts_identical_lease_continuation(tmp_path: Path) -> None:
    # Given: unchanged instructions containing both acquisition and release words.
    body = (
        "## v1.0.1\n\n### Bug Fixes\n\n- Replace leases safely (#12)\n"
        "  Acquire a replacement lease before releasing the current lease.\n"
        "  Stop renewing the old lease after acquiring its replacement.\n"
    )
    path = tmp_path / "source.md"
    path.write_text(body, encoding="utf-8")
    gh = FakeGitHub(bodies={"v1.0.1": body})
    args = argparse.Namespace(
        tag="v1.0.1", force=True, source_file=str(path), dry_run=False, backup=None
    )
    # When: applying the same source through the live write guard.
    result = rn.cmd_apply(args, CFG, gh)
    # Then: both instructions survive the successful write.
    assert result == 0
    assert (
        rn.parse_body(gh.bodies["v1.0.1"], CFG).items[0].extra
        == rn.parse_body(body, CFG).items[0].extra
    )


@pytest.mark.parametrize("other_type", ["feat", "fix"])
def test_attribution_omits_ambiguous_or_different_type_authors(other_type: str) -> None:
    # Given: an owner fix and another author's identical description.
    gh = FakeGitHub(
        commits={
            ("v1.0.0", "v1.0.1"): [
                rn.Commit("a" * 40, "fix(native): preserve checkpoint", "", "maint"),
                rn.Commit("b" * 40, f"{other_type}(native): preserve checkpoint", "", "alice"),
            ]
        },
        veterans={"maint", "alice"},
    )
    # When: rendering an entry without explicit authorship references.
    rendered = rn.build_notes(
        "v1.0.1", "### Bug Fixes\n- **native:** preserve checkpoint\n", gh, CFG
    )
    # Then: neither a different type nor an ambiguous same-type match earns a byline.
    assert "by @alice" not in rendered


@pytest.mark.parametrize("slashes, credited", [(1, False), (2, True), (3, False)])
def test_render_handles_escaped_backticks_before_comments(slashes: int, credited: bool) -> None:
    # Given: odd backslashes escape a backtick; even backslashes leave a code opener.
    source = "### Bug Fixes\n- preserve " + "\\" * slashes + "` <!-- (#88) --> ` suffix\n"
    gh = FakeGitHub(prs={88: ("alice", False)})
    # When: rendering with independently known PR authors.
    rendered = rn.build_notes("v1.0.1", source, gh, CFG)
    # Then: only a real code span preserves the comment-shaped reference.
    assert ("(#88)" in rendered) == credited
    assert ("by @alice" in rendered) == credited


@pytest.mark.parametrize("fence", ["```python", "~~~~"])
def test_check_rejects_unclosed_notes_fence(fence: str, tmp_path: Path) -> None:
    # Given: an open fence hides a mismatched compare link.
    body = (
        "## v1.0.1\n\n### Notes\n\n" + fence + "\nexample\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v1.0.0...v9.0.0\n"
    )
    path = tmp_path / "notes.md"
    path.write_text(body, encoding="utf-8")
    # When/Then: the offline CLI rejects it, not just its section contents.
    assert rn.cmd_check(argparse.Namespace(file=str(path)), CFG) == 1


def test_render_rejects_unclosed_notes_fence() -> None:
    # Given: notes that would swallow the renderer's generated compare link.
    body = "### Notes\n\n```python\nexample\n"
    # When/Then: online rendering refuses malformed Markdown.
    with pytest.raises(ValueError, match="unclosed code fence"):
        rn.build_notes("v1.0.1", body, FakeGitHub(), CFG)


def test_check_rejects_level_two_contributor_section() -> None:
    # Given: a misplaced section after otherwise valid Notes.
    body = (
        "## v1.0.1\n\n### Notes\n\nMaintenance release.\n\n"
        "## New Contributors\n\n- @dependabot[bot] made their first contribution in #1\n"
    )
    # When: validating the entire body.
    problems = rn.check_notes(body, CFG)
    # Then: the heading cannot bypass layout or bot-credit enforcement.
    assert any("section heading must use ###" in p for p in problems)
    assert any("bot credit '@dependabot[bot]'" in p for p in problems)


@pytest.mark.parametrize("marker", ["+", "1.", "2)", "+ [ ]", "1. [ ]"])
def test_check_rejects_empty_list_markers(marker: str) -> None:
    # Given: a section whose only apparent content is an empty Markdown list item.
    body = f"## v1.0.1\n\n### Features\n\n{marker}\n"
    # When: checking section content.
    problems = rn.check_notes(body, CFG)
    # Then: all supported Markdown list marker forms are empty.
    assert any("empty section: 'Features'" in p for p in problems)


@pytest.mark.parametrize(
    "replacement",
    [
        "Do not: Set STORAGE_URL before restarting workers.",
        "```python\nif ready:\nrestart()\n```",
    ],
)
def test_upgrade_guard_rejects_embedded_or_reindented_instructions(replacement: str) -> None:
    # Given: the replacement embeds a negation or changes executable indentation.
    original = "Set STORAGE_URL before restarting workers."
    if replacement.startswith("```"):
        original = "```python\nif ready:\n    restart()\n```"
    prefix = "## v1.0.1\n### Breaking Changes\n- Require storage (#12)\n#### Upgrade Notes\n"
    # When: comparing the source replacement to the published instructions.
    problems = rn._check_source_preservation(prefix + original, prefix + replacement, "v1.0.1", CFG)
    # Then: neither a substring nor whitespace-flattened match authorizes a write.
    assert "lost upgrade instructions" in problems


def test_continuation_guard_rejects_appended_contradiction() -> None:
    # Given: the original line is retained but its opposite is appended.
    original = "### Bug Fixes\n- Configure locks (#12)\n  Disable old locks\n"
    candidate = original + "  Enable old locks\n"
    # When: checking preservation against the live release.
    problems = rn._check_source_preservation(original, candidate, "v1.0.1", CFG)
    # Then: an unchanged line does not excuse a new contradictory instruction.
    assert any("lost change item" in p for p in problems)


@pytest.mark.parametrize("footer", [False, True])
def test_attribution_handles_squash_suffix_and_breaking_footer(footer: bool) -> None:
    # Given: real squash subjects or a breaking change identified by its footer.
    owner = rn.Commit("a" * 40, "fix(native): preserve checkpoint (#11)", "", "maint")
    external = rn.Commit("b" * 40, "fix(native): preserve checkpoint", "", "alice")
    section = "Bug Fixes"
    commits = [owner, external]
    expected: list[str] = []
    if footer:
        external.message = external.subject + "\n\nBREAKING CHANGE: require shared storage"
        commits = [external]
        section = "Breaking Changes"
        expected = ["alice"]
    item = rn.parse_item("**native:** preserve checkpoint", section, CFG)
    # When: resolving attribution without explicit references on the item.
    rn.attribute(item, commits, {}, CFG)
    # Then: all matching identities count and footer-breaking authors remain eligible.
    assert item.authors == expected


def test_apply_rejects_unclosed_annotation_fence() -> None:
    # Given: an annotation introduces malformed Markdown after source parsing.
    cfg = rn.Config(repo="acme/pkg", annotations={"v1.0.1": {"notes": ["```sh", "echo example"]}})
    body = "### Bug Fixes\n- Correct parsing (#12)\n"
    gh = FakeGitHub(bodies={"v1.0.1": body})
    args = argparse.Namespace(
        tag="v1.0.1", force=False, source_file=None, dry_run=False, backup=None
    )
    # When/Then: the rendered candidate fails before the API write.
    with pytest.raises(ValueError, match="unclosed code fence"):
        rn.cmd_apply(args, cfg, gh)
    assert gh.bodies["v1.0.1"] == body


def test_offline_check_accepts_clean_patch_release() -> None:
    # Given: a valid patch release with bug fixes and no owner byline
    body = (
        "## v1.0.1 (2026-02-02)\n\n"
        "### Bug Fixes\n\n"
        "- **cli:** fix option parsing (#12)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v1.0.0...v1.0.1\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: no problems are detected
    assert problems == []


def test_upgrade_guard_preserves_blank_line_normalization_but_rejects_additions() -> None:
    # Given: equivalent blank lines or newly contradictory upgrade instructions.
    prefix = "### Breaking Changes\n- Require storage (#12)\n#### Upgrade Notes\n"
    original = prefix + "Disable old locks\n\n\nRestart workers\n"
    normalized = prefix + "Disable old locks\n\nRestart workers\n"
    # When/Then: blank-line collapse is allowed but extra upgrade commands are not.
    assert rn._check_source_preservation(original, normalized, "v1.0.1", CFG) == []
    assert "lost upgrade instructions" in rn._check_source_preservation(
        original, normalized + "Enable old locks\n", "v1.0.1", CFG
    )


def test_continuation_guard_rejects_reordered_shell_commands() -> None:
    # Given: reordered commands change the final lock state.
    prefix = "### Bug Fixes\n- Configure locks (#12)\n  ```sh\n"
    original = prefix + "  disable locks\n  enable locks\n  ```\n"
    replacement = prefix + "  enable locks\n  disable locks\n  ```\n"
    # When/Then: preservation includes command order.
    assert any(
        "lost change item" in p
        for p in rn._check_source_preservation(original, replacement, "v1.0.1", CFG)
    )


def test_render_accepts_list_nested_fence_closer() -> None:
    # Given: a fence within a list item with a more-indented closing marker.
    source = "### Bug Fixes\n- Example (#12)\n  ```sh\n  echo ready\n    ```\n"
    # When: rendering the existing valid Markdown.
    result = rn.build_notes("v1.0.1", source, FakeGitHub(), CFG)
    # Then: the snippet survives without an unclosed-fence error.
    assert "echo ready" in result


def test_check_validates_tab_separated_contributor_heading() -> None:
    # Given: an ATX heading separated by a tab rather than a space.
    body = (
        "## v1.0.1\n###\tNew Contributors\n- @dependabot[bot] made their first contribution in #1\n"
    )
    # When: checking attribution.
    problems = rn.check_notes(body, CFG)
    # Then: a valid Markdown separator cannot conceal bot credits.
    assert any("bot credit" in p for p in problems)


def test_offline_check_rejects_maintainer_byline() -> None:
    # Given: release notes with maintainer byline
    body = (
        "## v1.0.1 (2026-02-02)\n\n### Bug Fixes\n\n- **cli:** fix option parsing (#12) by @maint\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: maintainer byline is reported with line number
    assert len(problems) == 1
    assert "maintainer byline '@maint'" in problems[0]
    assert "line 5:" in problems[0]


def test_offline_check_rejects_bot_credits() -> None:
    # Given: release notes with bot credit in items and New Contributors
    body = (
        "## v1.0.1 (2026-02-02)\n\n"
        "### Bug Fixes\n\n"
        "- **deps:** bump pkg (#14) by @agent-bot-user\n\n"
        "### New Contributors\n\n"
        "- @dependabot[bot] made their first contribution in #15\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: both bot credits are flagged
    assert any("bot credit '@agent-bot-user'" in p for p in problems)
    assert any("bot credit '@dependabot[bot]'" in p for p in problems)


def test_offline_check_accepts_external_contributor_and_first_time_celebration() -> None:
    # Given: valid external contributor credit and first-time celebration
    body = (
        "## v1.0.1 (2026-02-02)\n\n"
        "### Features\n\n"
        "- **api:** add streaming helper (#20) by @newbie\n\n"
        "### New Contributors\n\n"
        "- @newbie made their first contribution in #20\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v1.0.0...v1.0.1\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: valid notes are approved
    assert problems == []


def test_offline_check_rejects_maintainer_in_new_contributors() -> None:
    # Given: maintainer improperly listed in New Contributors
    body = (
        "## v1.0.1 (2026-02-02)\n\n"
        "### Features\n\n"
        "- **api:** add feature (#20)\n\n"
        "### New Contributors\n\n"
        "- @maint made their first contribution in #20\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: owner in New Contributors is rejected
    assert any("maintainer '@maint' in New Contributors" in p for p in problems)


def test_offline_check_rejects_malformed_new_contributors_entry() -> None:
    # Given: non-standard text in New Contributors
    body = "## v1.0.1 (2026-02-02)\n\n### New Contributors\n\n- Thanks @alice for helping out!\n"
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: malformed entry is flagged
    assert any("malformed New Contributors entry" in p for p in problems)


def test_offline_check_rejects_out_of_order_sections() -> None:
    # Given: Bug Fixes before Features
    body = (
        "## v1.0.1 (2026-02-02)\n\n"
        "### Bug Fixes\n\n"
        "- fix bug (#1)\n\n"
        "### Features\n\n"
        "- add feature (#2)\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: out-of-order section is flagged
    assert any("out-of-order section: 'Features'" in p for p in problems)


def test_offline_check_rejects_duplicate_section() -> None:
    # Given: repeated Features section
    body = (
        "## v1.0.1 (2026-02-02)\n\n"
        "### Features\n\n"
        "- feature 1 (#1)\n\n"
        "### Features\n\n"
        "- feature 2 (#2)\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: duplicate section is flagged
    assert any("duplicate section: 'Features'" in p for p in problems)


def test_offline_check_rejects_empty_sections() -> None:
    # Given: empty Features section followed by Bug Fixes
    body = "## v1.0.1 (2026-02-02)\n\n### Features\n\n### Bug Fixes\n\n- fix bug (#1)\n"
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: empty section is flagged
    assert any("empty section: 'Features'" in p for p in problems)


def test_offline_check_rejects_unedited_placeholders() -> None:
    # Given: release notes containing template placeholder
    body = (
        "## v1.0.1 (2026-02-02)\n\n"
        "### Features\n\n"
        "- **scope:** <!-- describe new feature --> (#123)\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: unedited placeholder is flagged
    assert any("unedited placeholder" in p for p in problems)


def test_offline_check_accepts_renderer_outputs() -> None:
    # Given: renderer output from build_notes
    gh = FakeGitHub(prs={12: ("maint", False)})
    body_patch = rn.build_notes("v1.0.1", "### Bug Fixes\n- fix (#12)\n", gh, CFG)
    # When: validated with offline check
    problems = rn.check_notes(body_patch, CFG)
    # Then: generated notes pass check
    assert problems == []


def test_template_generation_default_and_custom_options() -> None:
    # Given: requests for default template and explicit sections
    default_tpl = rn.generate_template("v1.2.0", CFG, prev_tag="v1.1.0")
    custom_tpl = rn.generate_template(
        "v2.0.0",
        CFG,
        prev_tag="v1.2.0",
        date="2026-03-01",
        sections=["breaking", "contributors", "highlights"],
    )
    # Then: default template contains features and fixes in order
    assert "### Features" in default_tpl
    assert "### Bug Fixes" in default_tpl
    assert default_tpl.index("### Features") < default_tpl.index("### Bug Fixes")
    assert "v1.1.0...v1.2.0" in default_tpl

    # Then: custom template contains requested sections in canonical order
    assert "### Highlights" in custom_tpl
    assert "### \u26a0\ufe0f Breaking Changes" in custom_tpl
    assert "### New Contributors" in custom_tpl
    assert custom_tpl.index("### Highlights") < custom_tpl.index(
        "### \u26a0\ufe0f Breaking Changes"
    )
    assert custom_tpl.index("Breaking Changes") < custom_tpl.index("### New Contributors")
    assert "2026-03-01" in custom_tpl


def test_cmd_check_via_file_and_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    # Given: valid file and invalid stdin text
    valid_file = Path(__file__).resolve().parents[1] / "docs/release-notes-v0.13.0.md"
    real_cfg = rn.Config.load(Path(__file__).resolve().parents[1] / ".github/release-notes.json")
    args_file = argparse.Namespace(file=str(valid_file))
    # When: running cmd_check on file
    ret_file = rn.cmd_check(args_file, real_cfg)
    # Then: returns 0
    assert ret_file == 0

    # Given: invalid text piped to stdin
    monkeypatch.setattr(
        sys,
        "stdin",
        type("FakeStdin", (), {"read": lambda self: "### Features\n- x by @maint\n"})(),
    )
    args_stdin = argparse.Namespace(file=None)
    # When: running cmd_check on stdin
    ret_stdin = rn.cmd_check(args_stdin, CFG)
    # Then: returns 1
    assert ret_stdin == 1


def test_cmd_template_writes_to_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    # Given: CLI template arguments
    args = argparse.Namespace(
        tag="v1.0.2",
        prev_tag="v1.0.1",
        date="2026-02-15",
        sections="features,fixes",
        highlights=False,
        breaking=False,
        features=False,
        fixes=False,
        perf=False,
        contributors=False,
        notes=False,
    )
    # When: executing cmd_template
    ret = rn.cmd_template(args, CFG)
    # Then: exit code 0 and template output printed
    assert ret == 0
    out = capsys.readouterr().out
    assert "## v1.0.2 (2026-02-15)" in out
    assert "### Features" in out
    assert "### Bug Fixes" in out


def test_main_offline_dispatch_never_instantiates_github_api(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Given: GitHubApi is monkeypatched to fail if ever called
    def boom(*args: object, **kwargs: object) -> object:
        raise AssertionError("GitHubApi should not be instantiated for offline commands")

    monkeypatch.setattr(rn, "GitHubApi", boom)

    valid_file = Path(__file__).resolve().parents[1] / "docs/release-notes-v0.13.0.md"
    cfg_file = Path(__file__).resolve().parents[1] / ".github/release-notes.json"

    # When: invoking main with check and template subcommands
    ret_check = rn.main(["--config", str(cfg_file), "check", "--file", str(valid_file)])
    ret_template = rn.main(
        ["--config", str(cfg_file), "template", "--tag", "v1.0.0", "--prev-tag", "v0.9.0"]
    )

    # Then: both complete successfully without touching GitHubApi
    assert ret_check == 0
    assert ret_template == 0
    captured = capsys.readouterr()
    assert "release notes: OK" in captured.out
    assert "## v1.0.0" in captured.out


def test_offline_check_rejects_empty_body() -> None:
    # Given: completely empty body or whitespace
    # When: validated with offline check
    # Then: empty release notes body is reported
    assert rn.check_notes("", CFG) == ["empty release notes body"]
    assert rn.check_notes("   \n\n  ", CFG) == ["empty release notes body"]


def test_offline_check_rejects_bare_full_changelog() -> None:
    # Given: release notes with bare compare heading missing link
    body = "## v1.0.0\n\n### Features\n\n- a (#1)\n\n**Full Changelog**:\n"
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: malformed compare link is flagged
    assert any("empty or malformed Full Changelog link" in p for p in problems)


def test_offline_check_rejects_empty_subsection() -> None:
    # Given: release notes with empty upgrade subsection
    body = (
        "## v1.0.0\n\n"
        "### ⚠️ Breaking Changes\n\n"
        "- a (#1)\n\n"
        "#### Upgrade notes\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: empty subsection is flagged
    assert any("empty subsection: 'Upgrade notes'" in p for p in problems)


def test_offline_check_ignores_headings_inside_code_fences() -> None:
    # Given: markdown code fence containing level 3 heading
    body = (
        "## v1.0.0\n\n"
        "### ⚠️ Breaking Changes\n\n"
        "- a (#1)\n\n"
        "#### Upgrade notes\n\n"
        "Use this snippet:\n\n"
        "```markdown\n"
        "### Example\n"
        "```\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: heading inside code fence is not mistaken for a section
    assert problems == []


def test_offline_check_rejects_invalid_ref_in_new_contributors() -> None:
    # Given: New Contributors entry with non-reference target
    body = (
        "## v1.0.0\n\n"
        "### New Contributors\n\n"
        "- @someone made their first contribution in banana\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: malformed entry is flagged
    assert any("malformed New Contributors entry" in p for p in problems)


def test_template_piped_to_check_catches_all_placeholders() -> None:
    # Given: template generated for contributors and breaking changes
    tpl = rn.generate_template(
        "v0.15.0", CFG, prev_tag="v0.14.3", sections=["contributors", "breaking", "features"]
    )
    # When: unedited template is checked
    problems = rn.check_notes(tpl, CFG)
    # Then: unedited placeholders are caught
    assert any("unedited placeholder" in p for p in problems)


def test_v0_13_0_curated_draft_validates_cleanly() -> None:
    # Given: curated v0.13.0 draft file
    draft_path = Path(__file__).resolve().parents[1] / "docs/release-notes-v0.13.0.md"
    assert draft_path.is_file()
    content = draft_path.read_text(encoding="utf-8")
    real_cfg = rn.Config.load(Path(__file__).resolve().parents[1] / ".github/release-notes.json")

    # When: validated against repo config
    problems = rn.check_notes(content, real_cfg)

    # Then: draft passes with zero problems and retains protected phrases
    assert problems == []
    for phrase in real_cfg.protected.get("v0.13.0", []):
        assert phrase in content


def test_offline_check_handles_nested_code_fences() -> None:
    # Given: a four-backtick fence enclosing triple-backtick lines
    body = (
        "## v1.0.0\n\n"
        "### ⚠️ Breaking Changes\n\n"
        "- a (#1)\n\n"
        "#### Upgrade notes\n\n"
        "````markdown\n"
        "```python\n"
        "### Sample inside code\n"
        "```\n"
        "````\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: heading inside four-backtick fence is ignored
    assert problems == []


def test_offline_check_rejects_empty_code_fence_in_subsection() -> None:
    # Given: subsection containing only an empty code fence
    body = (
        "## v1.0.0\n\n"
        "### ⚠️ Breaking Changes\n\n"
        "- a (#1)\n\n"
        "#### Upgrade notes\n\n"
        "```markdown\n"
        "```\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: empty subsection is flagged
    assert any("empty subsection: 'Upgrade notes'" in p for p in problems)


def test_offline_check_rejects_malformed_changelog_url() -> None:
    # Given: Full Changelog link pointing to non-compare URL
    body = "## v1.0.0\n\n### Features\n\n- a (#1)\n\n**Full Changelog**: https://example.com/\n"
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: non-compare URL is flagged
    assert any("empty or malformed Full Changelog link" in p for p in problems)


def test_offline_check_accepts_valid_refs_in_new_contributors() -> None:
    # Given: New Contributors with PR, short SHA, backticked SHA, and full PR URL
    body = (
        "## v1.0.0\n\n"
        "### New Contributors\n\n"
        "- @user1 made their first contribution in #10\n"
        "- @user2 made their first contribution in abcdef1\n"
        "- @user3 made their first contribution in `1234567`\n"
        "- @user4 made their first contribution in https://github.com/acme/pkg/pull/40\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: all valid reference formats are accepted
    assert problems == []


def test_v0_13_0_draft_preserves_all_historical_references() -> None:
    # Given: the published 0.13.0 section in CHANGELOG.md and the curated draft
    changelog = (Path(__file__).resolve().parents[1] / "CHANGELOG.md").read_text(encoding="utf-8")
    start = changelog.index("## [0.13.0]")
    end = changelog.index("## [0.12.2]")
    live_section = changelog[start:end]

    draft_path = Path(__file__).resolve().parents[1] / "docs/release-notes-v0.13.0.md"
    draft_content = draft_path.read_text(encoding="utf-8")
    real_cfg = rn.Config.load(Path(__file__).resolve().parents[1] / ".github/release-notes.json")

    # When: verifying reference preservation from the live section to the draft
    lost = rn.verify(live_section, draft_content, "v0.13.0", real_cfg)

    # Then: no references from the live release are lost
    assert lost == []


def test_offline_check_ignores_ordinary_comments() -> None:
    # Given: release notes with an ordinary comment that contains letters 'PR'
    body = (
        "## v1.0.0\n\n"
        "### Features\n\n"
        "<!-- Provides additional context. -->\n"
        "- a (#1)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: ordinary comment is not flagged as a placeholder
    assert problems == []


def test_offline_check_full_changelog_colon_styles() -> None:
    # Given: compare link with colon inside asterisks
    valid_internal_colon = (
        "## v1.0.0\n\n### Features\n\n- a (#1)\n\n**Full Changelog:** v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems_valid = rn.check_notes(valid_internal_colon, CFG)
    # Then: passes check
    assert problems_valid == []

    # Given: link with compare in label but non-compare destination
    invalid_dest = (
        "## v1.0.0\n\n"
        "### Features\n\n"
        "- a (#1)\n\n"
        "**Full Changelog**: [v0.9.0...v1.0.0](https://example.com/)\n"
    )
    # When: validated with offline check
    problems_invalid = rn.check_notes(invalid_dest, CFG)
    # Then: flagged as malformed compare link
    assert any("empty or malformed Full Changelog link" in p for p in problems_invalid)


def test_offline_check_rejects_empty_top_level_section_with_fence() -> None:
    # Given: section containing only an empty code fence
    body = (
        "## v1.0.0\n\n"
        "### Features\n\n"
        "```markdown\n"
        "```\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: section is flagged as empty
    assert any("empty section: 'Features'" in p for p in problems)


def test_offline_check_ignores_fenced_subsections() -> None:
    # Given: subsection containing fenced markdown sample with a level 4 heading
    body = (
        "## v1.0.0\n\n"
        "### ⚠️ Breaking Changes\n\n"
        "- a (#1)\n\n"
        "#### Upgrade notes\n\n"
        "```markdown\n"
        "#### Example\n"
        "```\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: fenced heading is not treated as a separate subsection
    assert problems == []


def test_offline_check_rejects_mixed_pseudo_fence() -> None:
    # Given: mixed backtick-tilde line that is not a valid fence
    body = (
        "## v1.0.0\n\n"
        "### Features\n\n"
        "``~\n"
        "- Work by @maint\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: maintainer byline is detected because fence was not opened
    assert any("maintainer byline '@maint'" in p for p in problems)


def test_offline_check_rejects_multiline_html_comment_as_empty_section() -> None:
    # Given: section containing only a multiline HTML comment
    body = (
        "## v1.0.0\n\n"
        "### Features\n\n"
        "<!--\n"
        "Some multiline\n"
        "comment text\n"
        "-->\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: section is flagged as empty
    assert any("empty section: 'Features'" in p for p in problems)


def test_offline_check_rejects_query_param_compare_url() -> None:
    # Given: Full Changelog link with compare only in query parameter
    body = (
        "## v1.0.0\n\n"
        "### Features\n\n"
        "- a (#1)\n\n"
        "**Full Changelog**: https://example.com/?compare=v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: flagged as malformed compare link
    assert any("empty or malformed Full Changelog link" in p for p in problems)


def test_cmd_apply_source_file_allows_annotation_replacement_without_dropping_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given: live release body having an annotation reference and change items
    live_body = (
        "## v1.0.0\n\n"
        "### Notes\n\n"
        "See #914 for obsolete details.\n\n"
        "### Features\n\n"
        "- important feature (#10, `abcdef1`)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    source_clean = (
        "## v1.0.0\n\n"
        "### Notes\n\n"
        "Replaced annotation.\n\n"
        "### Features\n\n"
        "- important feature (#10, `abcdef1`)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    source_dropped_change = (
        "## v1.0.0\n\n"
        "### Notes\n\n"
        "Replaced annotation.\n\n"
        "### Features\n\n"
        "- important feature (`abcdef1`)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    cfg = rn.Config(repo="acme/pkg", owner_login="maint", non_human_logins=set(), protected={})
    gh = FakeGitHub(bodies={"v1.0.0": live_body})

    # When: source file replaces annotation while keeping change references
    args_clean = argparse.Namespace(
        tag="v1.0.0", force=True, source_file=None, dry_run=True, backup=None
    )
    monkeypatch.setattr(Path, "read_text", lambda self, encoding="utf-8": source_clean)
    args_clean.source_file = "dummy.md"
    res_clean = rn.cmd_apply(args_clean, cfg, gh)

    # Then: annotation replacement succeeds without complaint about #914
    assert res_clean == 0

    # When: source file drops change reference #10
    args_dropped = argparse.Namespace(
        tag="v1.0.0", force=True, source_file="dummy.md", dry_run=True, backup=None
    )
    monkeypatch.setattr(Path, "read_text", lambda self, encoding="utf-8": source_dropped_change)
    with pytest.raises(
        ValueError,
        match="drops change references present in live release: lost change PR reference #10",
    ):
        rn.cmd_apply(args_dropped, cfg, gh)

    # When: change item is moved into Notes instead of staying a change item
    source_moved_to_notes = (
        "## v1.0.0\n\n"
        "### Notes\n\n"
        "Moved feature (#10, `abcdef1`) to notes.\n\n"
        "### Features\n\n"
        "- unrelated feature (#11)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    args_moved = argparse.Namespace(
        tag="v1.0.0", force=True, source_file="dummy.md", dry_run=True, backup=None
    )
    monkeypatch.setattr(Path, "read_text", lambda self, encoding="utf-8": source_moved_to_notes)
    with pytest.raises(
        ValueError,
        match="drops change references present in live release: lost change PR reference #10",
    ):
        rn.cmd_apply(args_moved, cfg, gh)


def test_offline_check_rejects_uppercase_byline_and_app_logins() -> None:
    # Given: capitalized By and app/ prefix accounts
    cfg_owner = rn.Config(
        repo="acme/pkg", owner_login="maint", non_human_logins=set(), protected={}
    )
    body_capital_by = "## v1.0.0\n\n### Features\n\n- a (#1) By @maint\n"
    body_app_byline = "## v1.0.0\n\n### Features\n\n- a (#1) by @app/dependabot\n"
    body_app_contrib = (
        "## v1.0.0\n\n"
        "### New Contributors\n\n"
        "- @app/dependabot made their first contribution in #1\n"
    )

    # When: validated with offline check
    prob_by = rn.check_notes(body_capital_by, cfg_owner)
    prob_app_by = rn.check_notes(body_app_byline, cfg_owner)
    prob_app_nc = rn.check_notes(body_app_contrib, cfg_owner)

    # Then: all are rejected
    assert any("maintainer byline '@maint'" in p for p in prob_by)
    assert any("bot credit '@app/dependabot'" in p for p in prob_app_by)
    assert any("bot credit '@app/dependabot'" in p for p in prob_app_nc)


def test_offline_check_rejects_dots_only_compare_target() -> None:
    # Given: Full Changelog target consisting only of dots
    body = "## v1.0.0\n\n### Features\n\n- a (#1)\n\n**Full Changelog**: ......\n"
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: flagged as malformed compare link
    assert any("empty or malformed Full Changelog link" in p for p in problems)


def test_offline_check_ignores_fence_inside_multiline_html_comment() -> None:
    # Given: backtick fence inside a multiline HTML comment followed by maintainer byline
    body = (
        "## v1.0.0\n\n"
        "### Features\n\n"
        "<!--\n"
        "```\n"
        "some comment\n"
        "-->\n"
        "- Change by @maint\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: validated with offline check
    problems = rn.check_notes(body, CFG)
    # Then: maintainer byline after comment is detected
    assert any("maintainer byline '@maint'" in p for p in problems)


def test_offline_check_oxford_comma_byline() -> None:
    # Given: byline using Oxford comma ', and @maint'
    body = (
        "## v1.0.0\n\n"
        "### Features\n\n"
        "- Some change by @alice, and @maint\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: checked
    problems = rn.check_notes(body, CFG)
    # Then: maintainer in Oxford comma position is caught
    assert any("maintainer byline '@maint'" in p for p in problems)


def test_parse_body_preserves_content_after_comment_opener_in_fence() -> None:
    # Given: release body with a literal <!-- inside a code block
    body = (
        "## v1.0.0\n\n"
        "### Notes\n\n"
        "```xml\n"
        "<!-- literal comment in doc example -->\n"
        "```\n\n"
        "### Features\n\n"
        "- preserved feature (#1)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: parsed
    parsed = rn.parse_body(body, CFG)
    # Then: subsequent section and items are retained
    assert any("preserved feature" in item.title for item in parsed.items)


def test_offline_check_empty_section_with_multiline_comment_containing_backticks() -> None:
    # Given: Notes section containing only a multiline comment with backticks
    body = (
        "## v1.0.0\n\n"
        "### Notes\n\n"
        "<!--\n"
        "```python\n"
        "print('hello')\n"
        "```\n"
        "-->\n\n"
        "### Features\n\n"
        "#### Subsection\n\n"
        "<!--\n"
        "```python\n"
        "sub comment\n"
        "```\n"
        "-->\n\n"
        "#### Active Subsection\n\n"
        "- actual feature (#1)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    # When: checked
    problems = rn.check_notes(body, CFG)
    # Then: empty Notes and empty Subsection are caught
    assert any("empty section: 'Notes'" in p for p in problems)
    assert any("empty subsection: 'Subsection'" in p for p in problems)


def test_offline_check_rejects_invalid_changelog_urls() -> None:
    # Given: Full Changelog URLs with query or fragment or invalid endpoints
    body_query = "## v1.0.0\n\n### Features\n\n- a (#1)\n\n**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0?diff=unified\n"
    body_fragment = "## v1.0.0\n\n### Features\n\n- a (#1)\n\n**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0#diff\n"

    # When: checked
    prob_q = rn.check_notes(body_query, CFG)
    prob_f = rn.check_notes(body_fragment, CFG)

    # Then: both rejected
    assert any("empty or malformed Full Changelog link" in p for p in prob_q)
    assert any("empty or malformed Full Changelog link" in p for p in prob_f)


def test_cmd_apply_rejects_dropping_distinct_item_sharing_sha_and_breaking_demotion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_body = (
        "## v1.0.0\n\n"
        "### Breaking Changes\n\n"
        "- Drop legacy API (#5, `1111111`)\n\n"
        "### Bug Fixes\n\n"
        "- Fix shutdown deadlock (#10, `abcdef1`)\n"
        "- Fix log formatting (#10, `abcdef1`)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    gh = FakeGitHub(bodies={"v1.0.0": live_body})
    cfg = rn.Config(repo="acme/pkg", owner_login="maint", non_human_logins=set(), protected={})

    source_dropped_distinct_item = (
        "## v1.0.0\n\n"
        "### Breaking Changes\n\n"
        "- Drop legacy API (#5, `1111111`)\n\n"
        "### Bug Fixes\n\n"
        "- Fix log formatting (#10, `abcdef1`)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    args = argparse.Namespace(
        tag="v1.0.0", force=True, source_file="dummy.md", dry_run=True, backup=None
    )
    monkeypatch.setattr(
        Path, "read_text", lambda self, encoding="utf-8": source_dropped_distinct_item
    )
    err_match1 = (
        "drops change references present in live release: lost change item 'Fix shutdown deadlock'"
    )
    with pytest.raises(ValueError, match=err_match1):
        rn.cmd_apply(args, cfg, gh)

    source_demoted_breaking = (
        "## v1.0.0\n\n"
        "### Bug Fixes\n\n"
        "- Drop legacy API (#5, `1111111`)\n"
        "- Fix shutdown deadlock (#10, `abcdef1`)\n"
        "- Fix log formatting (#10, `abcdef1`)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    monkeypatch.setattr(Path, "read_text", lambda self, encoding="utf-8": source_demoted_breaking)
    err_match2 = (
        "drops change references present in live release: lost change item 'Drop legacy API'"
    )
    with pytest.raises(ValueError, match=err_match2):
        rn.cmd_apply(args, cfg, gh)


def test_offline_check_rejects_missing_layout_and_wrong_repo_compare() -> None:
    # Given: release body with no headings and another with an unrelated compare repo
    body_missing = "anything without headings"
    body_wrong_repo = (
        "## v1.0.0\n\n"
        "### Bug Fixes\n\n"
        "- Fix a bug (#1)\n\n"
        "**Full Changelog**: https://example.com/unrelated/project/compare/v0.9.0...v1.0.0\n"
    )

    # When: checked
    prob_missing = rn.check_notes(body_missing, CFG)
    prob_wrong = rn.check_notes(body_wrong_repo, CFG)

    # Then: layout deficiencies and invalid repo compare target are caught
    assert any("missing release version heading" in p for p in prob_missing)
    assert any("missing release content sections" in p for p in prob_missing)
    assert any("empty or malformed Full Changelog link" in p for p in prob_wrong)


def test_offline_check_ignores_maintainer_inside_comment_and_multiline_nc_comments() -> None:
    # Given: maintainer handle inside an HTML comment and a multiline comment in New Contributors
    body = (
        "## v1.0.0\n\n"
        "### Bug Fixes\n\n"
        "- Fix a bug. <!-- credited by @maint -->\n\n"
        "### New Contributors\n\n"
        "<!-- explanation\n"
        "with two lines -->\n"
        "- @newbie made their first contribution in #1\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )

    # When: checked
    problems = rn.check_notes(body, CFG)

    # Then: no spurious byline or malformed new contributor errors are raised
    assert problems == []


def test_parse_body_inline_code_comment_marker_preserves_subsequent_items() -> None:
    # Given: a release note using inline backticks around comment marker
    body = (
        "## v1.0.0\n\n"
        "### Notes\n\n"
        "Use `<!--` when customizing the release.\n\n"
        "### Bug Fixes\n\n"
        "- Fix a bug (#2)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )

    # When: parsed
    parsed = rn.parse_body(body, CFG)

    # Then: subsequent bug fix is preserved
    assert len(parsed.items) == 1
    assert parsed.items[0].title == "Fix a bug"
    assert parsed.items[0].prs == [2]


def test_multiline_code_span_with_comment_marker_and_verify() -> None:
    # Given: code span split across lines containing comment marker and subsequent bug fix
    body = (
        "### Features\n\n"
        "- Document the `custom\n"
        "  <!-- marker\n"
        "  token`.\n\n"
        "### Bug Fixes\n\n"
        "- Handle reload (#1)\n\n"
        "<!-- editorial comment -->\n"
    )
    # When: built and verified
    clean_cfg = rn.Config(
        repo="acme/pkg", owner_login="maint", non_human_logins=set(), protected={}
    )
    new = rn.build_notes("v1.0.0", body, FakeGitHub(), clean_cfg)
    problems = rn.verify(body, new, "v1.0.0", clean_cfg)

    # Then: verification succeeds and bug fix is retained
    assert problems == []
    assert "Handle reload" in new


def test_offline_check_rejects_non_version_heading_and_empty_sections() -> None:
    # Given: non-version heading, compare-only body, and whitespace-only code block in notes
    body_nonversion = (
        "## Upgrade guide\n\n"
        "### Bug Fixes\n\n"
        "- Fixed retries (#1)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    body_compare_only = (
        "## v1.0.0\n\n**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    body_ws_fence = (
        "## v1.0.0\n\n"
        "### Notes\n\n"
        "~~~\n\n"
        "~~~\n\n"
        "### Bug Fixes\n\n"
        "- Fixed retries (#1)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )

    # When: checked
    prob_nv = rn.check_notes(body_nonversion, CFG)
    prob_co = rn.check_notes(body_compare_only, CFG)
    prob_ws = rn.check_notes(body_ws_fence, CFG)

    # Then: each layout defect is identified
    assert any("missing release version heading" in p for p in prob_nv)
    assert any("missing release content sections" in p for p in prob_co)
    assert any("empty section: 'Notes'" in p for p in prob_ws)


def test_offline_check_rejects_invalid_compare_routes_and_foreign_contributors() -> None:
    # Given: compare URL with /repos/ REST prefix, 6 dots, and foreign repo contributor ref
    body_rest = (
        "## v1.0.0\n\n"
        "### Bug Fixes\n\n"
        "- Fixed retries (#1)\n\n"
        "**Full Changelog**: https://github.com/repos/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    body_six_dots = (
        "## v1.0.0\n\n"
        "### Bug Fixes\n\n"
        "- Fixed retries (#1)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0......v1.0.0\n"
    )
    body_foreign_contrib = (
        "## v1.0.0\n\n"
        "### Bug Fixes\n\n"
        "- Fixed retries (#1)\n\n"
        "### New Contributors\n\n"
        "- @alice made their first contribution in https://github.com/other/repo/pull/99\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )

    # When: checked
    prob_rest = rn.check_notes(body_rest, CFG)
    prob_dots = rn.check_notes(body_six_dots, CFG)
    prob_foreign = rn.check_notes(body_foreign_contrib, CFG)

    # Then: invalid compare formats and foreign contributor links are rejected
    assert any("empty or malformed Full Changelog link" in p for p in prob_rest)
    assert any("empty or malformed Full Changelog link" in p for p in prob_dots)
    assert any("foreign repository reference in New Contributors" in p for p in prob_foreign)


def test_cmd_apply_rejects_scope_loss_and_breaking_swap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given: old release bodies with scopes and breaking/nonbreaking changes
    cfg = rn.Config(repo="acme/pkg", owner_login="maint", non_human_logins=set(), protected={})

    old_scope = (
        "## v1.0.0\n\n"
        "### Breaking Changes\n\n"
        "- **native:** enforce configuration (#740)\n"
        "- **platform:** enforce configuration (#740)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    new_scope_loss = (
        "## v1.0.0\n\n"
        "### Breaking Changes\n\n"
        "- **native:** enforce configuration (#740)\n"
        "- **native:** enforce configuration (#740)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    gh_scope = FakeGitHub(bodies={"v1.0.0": old_scope})
    args_scope = argparse.Namespace(
        tag="v1.0.0", force=True, source_file="dummy.md", dry_run=True, backup=None
    )
    monkeypatch.setattr(Path, "read_text", lambda self, encoding="utf-8": new_scope_loss)
    with pytest.raises(
        ValueError,
        match="drops change references present in live release: "
        r"lost change item '\*\*platform:\*\* enforce configuration'",
    ):
        rn.cmd_apply(args_scope, cfg, gh_scope)

    old_swap = (
        "## v1.0.0\n\n"
        "### Breaking Changes\n\n"
        "- Disable legacy Azure Blob support for stale checkpoints (#740)\n\n"
        "### Bug Fixes\n\n"
        "- Disable legacy Azure Blob support for new checkpoints (#740)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    new_swapped = (
        "## v1.0.0\n\n"
        "### Breaking Changes\n\n"
        "- Disable legacy Azure Blob support for new checkpoints (#740)\n\n"
        "### Bug Fixes\n\n"
        "- Disable legacy Azure Blob support for stale checkpoints (#740)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v0.9.0...v1.0.0\n"
    )
    gh_swap = FakeGitHub(bodies={"v1.0.0": old_swap})
    args_swap = argparse.Namespace(
        tag="v1.0.0", force=True, source_file="dummy.md", dry_run=True, backup=None
    )
    monkeypatch.setattr(Path, "read_text", lambda self, encoding="utf-8": new_swapped)
    with pytest.raises(
        ValueError,
        match="drops change references present in live release: "
        "lost change item 'Disable legacy Azure Blob support for stale checkpoints'",
    ):
        rn.cmd_apply(args_swap, cfg, gh_swap)


def test_cmd_apply_rejects_swapped_continuation_references_and_unrelated_rewrites(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given: release bodies with continuation references and scoped entries
    cfg = rn.Config(repo="acme/pkg", owner_login="maint", non_human_logins=set(), protected={})
    prefix = "## v1.2.3\n\n### Bug Fixes\n\n"

    orig_cont = prefix + "- Fix alpha\n  See #879\n- Fix beta\n  See #880\n"
    cand_cont = prefix + "- Fix alpha\n  See #880\n- Fix beta\n  See #879\n"
    gh_cont = FakeGitHub(bodies={"v1.2.3": orig_cont})
    args_cont = argparse.Namespace(
        tag="v1.2.3", force=True, source_file="dummy.md", dry_run=True, backup=None
    )
    monkeypatch.setattr(Path, "read_text", lambda self, encoding="utf-8": cand_cont)
    err_cont = "drops change references present in live release: lost change item 'Fix alpha'"
    with pytest.raises(ValueError, match=err_cont):
        rn.cmd_apply(args_cont, cfg, gh_cont)

    orig_rewrite = prefix + "- **streaming:** flush buffered events (`abcdef0`)\n"
    cand_rewrite = prefix + "- **streaming:** delete every request (#879, `abcdef0`)\n"
    gh_rewrite = FakeGitHub(bodies={"v1.2.3": orig_rewrite})
    args_rewrite = argparse.Namespace(
        tag="v1.2.3", force=True, source_file="dummy.md", dry_run=True, backup=None
    )
    monkeypatch.setattr(Path, "read_text", lambda self, encoding="utf-8": cand_rewrite)
    with pytest.raises(
        ValueError,
        match="drops change references present in live release: "
        r"lost change item '\*\*streaming:\*\* flush buffered events'",
    ):
        rn.cmd_apply(args_rewrite, cfg, gh_rewrite)


def test_attribute_prefers_scoped_commit_over_conflicting_scope_commit() -> None:
    # Given: scoped item and commits with matching and conflicting scopes
    cfg = rn.Config(repo="acme/pkg", owner_login="maint", non_human_logins=set(), protected={})
    item = rn.parse_item("**streaming:** flush buffered events", "Bug Fixes", cfg)
    commits = [
        rn.Commit("a" * 40, "fix(platform): flush buffered events", "msg", "alice"),
        rn.Commit("b" * 40, "fix(streaming): flush buffered events", "msg", "bob"),
    ]

    # When: attributing item authors
    rn.attribute(item, commits, {}, cfg)

    # Then: Bob (matching scope) is credited and Alice (conflicting scope) is excluded
    assert item.authors == ["bob"]


def test_offline_check_rejects_different_compare_head_tag() -> None:
    # Given: release heading v1.2.3 with comparison ending in vv1.2.3 or v5.0.0
    body_double_v = (
        "## v1.2.3\n\n"
        "### Bug Fixes\n\n"
        "- Fixed buffering (#1)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v1.0.0...vv1.2.3\n"
    )
    body_v5 = (
        "## v1.2.3\n\n"
        "### Bug Fixes\n\n"
        "- Fixed buffering (#1)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v1.0.0...v5.0.0\n"
    )

    # When: checked
    prob_double_v = rn.check_notes(body_double_v, CFG)
    prob_v5 = rn.check_notes(body_v5, CFG)

    # Then: head tags not matching release heading are rejected
    assert any("does not match release heading 'v1.2.3'" in p for p in prob_double_v)
    assert any("does not match release heading 'v1.2.3'" in p for p in prob_v5)


def test_parse_body_preserves_preamble_fenced_code_block() -> None:
    # Given: release body with a standalone fenced code block in preamble
    body = (
        "## v1.2.3 (2026-01-01)\n\n"
        "```text\n"
        "Important migration command\n"
        "```\n\n"
        "### Bug Fixes\n\n"
        "- Fixed buffering (#1)\n\n"
        "**Full Changelog**: https://github.com/acme/pkg/compare/v1.0.0...v1.2.3\n"
    )

    # When: parsed
    parsed = rn.parse_body(body, CFG)

    # Then: preamble fenced code block is preserved in notes
    assert any("Important migration command" in note for note in parsed.notes)


def test_cmd_apply_v0_13_0_dry_run_against_published_body_snapshot() -> None:
    # Given: the exact published v0.13.0 release body snapshot and curated reference draft
    live_v0_13_0 = (
        "## v0.13.0 (2026-11-06)\n\n"
        "> **Upgrading from 0.12.x?** This release has three breaking changes. "
        "Read the [upgrade notes](#upgrade-notes-added-after-release) below before upgrading.\n\n"
        "### ⚠️ Breaking Changes\n\n"
        "- **streaming:** enforce native client configuration admission policy "
        "([#770](https://github.com/yeongseon/azure-functions-langgraph-python/issues/770))\n"
        "- **platform:** require shared thread stores with scale-out guards "
        "([#742](https://github.com/yeongseon/azure-functions-langgraph-python/issues/742))\n"
        "- **native:** restrict client configuration before run admission "
        "([#740](https://github.com/yeongseon/azure-functions-langgraph-python/issues/740))\n\n"
        "### Upgrade notes (added after release)\n\n"
        "0.13.0 contains three breaking changes. Each one fails loudly (an HTTP 400 or a "
        "startup `RuntimeError`) instead of changing behavior silently. Code samples, the full "
        "list of behavior changes and the opt-in additions are in [Adapter Reference, "
        "Upgrading](https://github.com/yeongseon/azure-functions-langgraph-python/"
        "blob/v0.13.0/docs/adapter-reference.md#upgrading).\n\n"
        "**Breaking**\n\n"
        "- **Classic native configuration (#740).** `LangGraphApp` native invoke and stream "
        "routes accept only `config.configurable`, and only `thread_id` by default. Anything "
        "else returns a sanitized HTTP 400 before authorization, locking or graph execution. "
        "Bind trusted defaults with `graph.with_config(...)`, and allow application fields "
        'explicitly with `app.register(graph, "agent", '
        'allowed_configurable_keys=frozenset({"locale"}))`.\n'
        "- **True-stream configuration (#770).** `StreamingLangGraphApp` invoke and stream "
        "apply the same admission policy, with the same migration.\n"
        "- **Platform needs a shared thread store (#742).** With `platform_compat=True`, "
        "setting `AZFUNC_LANGGRAPH_LOCK_BACKEND` to anything other than `inprocess` now also "
        "makes `app.function_app` raise `RuntimeError` while the thread store is still the "
        "default `InMemoryThreadStore`. Assign a shared store such as `AzureTableThreadStore` "
        "to `app.thread_store` before accessing `app.function_app`, or unset both guard "
        "variables for local development.\n\n"
        "**Behavior changes to check:** native `RUN` authorization is now enforced (#722); "
        "non-dictionary buffered-stream events are plain JSON, so JSON-decode each `data:` "
        "frame (#731); Azure Table can store chunked JSON, so upgrade every reader before "
        "any writer (#728); `COSMOS_DISABLE_SSL` is honored only for loopback endpoints (#721).\n\n"
        "**A limit that is unchanged:** Blob marker leases do not fence checkpoint writes "
        "after lease loss. The evidence and the decision are in [DESIGN.md, section 15]"
        "(https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/"
        "DESIGN.md#15-blob-stale-writer-decision-record-765).\n\n"
        "### Features\n\n"
        "- **service-bus:** add explicit session-aware thread routing "
        "([#754](https://github.com/yeongseon/azure-functions-langgraph-python/issues/754)) "
        "([079fd07](https://github.com/yeongseon/azure-functions-langgraph-python/commit/079fd07a7d20658a3dae39246d95c4af1b9e443c))\n"
        "- **service-bus:** guard opt-in session-exclusive topology "
        "([#757](https://github.com/yeongseon/azure-functions-langgraph-python/issues/757)) "
        "([c73ab52](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c73ab5200fa4580b515bfaa98e8be6ad57e0aaa4))\n"
        "- **streaming:** add an authorization hook to true-stream routes "
        "([#782](https://github.com/yeongseon/azure-functions-langgraph-python/issues/782)) "
        "([b9eb29e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/b9eb29e1e2bad22a5eb0e8aeec10d9db482e10d4))\n\n"
        "### Bug Fixes\n\n"
        "- **auth:** enforce RUN authorization on native invoke and stream routes "
        "([#722](https://github.com/yeongseon/azure-functions-langgraph-python/issues/722)) "
        "([176b67b](https://github.com/yeongseon/azure-functions-langgraph-python/commit/176b67b98ac20a4dd80d307f76271ae0f608fbe3))\n"
        "- **blob:** preserve pending-write replay order by task path "
        "([#741](https://github.com/yeongseon/azure-functions-langgraph-python/issues/741)) "
        "([e970581](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e9705819a00ab3463a8dc578997b79019255441b))\n"
        "- **checkpoint:** recover committed state after hint publication failure "
        "([#771](https://github.com/yeongseon/azure-functions-langgraph-python/issues/771)) "
        "([fad1d23](https://github.com/yeongseon/azure-functions-langgraph-python/commit/fad1d23b403b2d6fc87b6adf7bdbdec65b4ec5ea))\n"
        "- **cosmos:** close displaced emulator client before replacement "
        "([4eff495](https://github.com/yeongseon/azure-functions-langgraph-python/commit/4eff4958e7a42c6f8351a0b7c69a046c327b1630))\n"
        "- **cosmos:** close displaced emulator clients "
        "([#755](https://github.com/yeongseon/azure-functions-langgraph-python/issues/755)) "
        "([4eff495](https://github.com/yeongseon/azure-functions-langgraph-python/commit/4eff4958e7a42c6f8351a0b7c69a046c327b1630))\n"
        "- **cosmos:** honor COSMOS_DISABLE_SSL only for loopback endpoints "
        "([#721](https://github.com/yeongseon/azure-functions-langgraph-python/issues/721)) "
        "([dae81a0](https://github.com/yeongseon/azure-functions-langgraph-python/commit/dae81a0239b5b582536ba47afd99bcae7e132a33))\n"
        "- **durable:** honor automatic async-only graph detection "
        "([#676](https://github.com/yeongseon/azure-functions-langgraph-python/issues/676)) "
        "([041cd2c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "041cd2cd80fa58422e5d3313dcb944e610c77152)), "
        "closes [#653](https://github.com/yeongseon/azure-functions-langgraph-python/issues/653)\n"
        "- **durable:** propagate host cancellation after cleanup "
        "([#751](https://github.com/yeongseon/azure-functions-langgraph-python/issues/751)) "
        "([c1c04c3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c1c04c3e884ab429aa9e05733762245afb29394c))\n"
        "- **durable:** propagate host cancellation after observer cleanup "
        "([c1c04c3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c1c04c3e884ab429aa9e05733762245afb29394c))\n"
        "- **durable:** serialize graph results before returning activity output "
        "([#727](https://github.com/yeongseon/azure-functions-langgraph-python/issues/727)) "
        "([e460be9](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e460be936af4fdefd498f99e22535b2a6dc05b29))\n"
        "- **locks:** keep owner bookkeeping atomic when handing off an in-process lock "
        "([#663](https://github.com/yeongseon/azure-functions-langgraph-python/issues/663)) "
        "([4c42e4f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "4c42e4fed2b17179c3c207d11623a37ce4188ccb)), "
        "closes [#641](https://github.com/yeongseon/azure-functions-langgraph-python/issues/641)\n"
        "- **locks:** make duplicate in-process releases atomic with token validation "
        "([#724](https://github.com/yeongseon/azure-functions-langgraph-python/issues/724)) "
        "([7e293f9](https://github.com/yeongseon/azure-functions-langgraph-python/commit/7e293f966d073bfa81b63c93e93410324e40be06))\n"
        "- **locks:** release leases acquired concurrently with close "
        "([#665](https://github.com/yeongseon/azure-functions-langgraph-python/issues/665)) "
        "([062cb41](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "062cb41ae95caf59cf2884ea81120ed8e5db2901)), "
        "closes [#642](https://github.com/yeongseon/azure-functions-langgraph-python/issues/642)\n"
        "- **native:** include async stream construction in failure boundary "
        "([2f87d22](https://github.com/yeongseon/azure-functions-langgraph-python/commit/2f87d22a737f99984a2f4bbb07ba9beefcab7e32))\n"
        "- **native:** preserve structured non-dict stream events in SSE JSON "
        "([#731](https://github.com/yeongseon/azure-functions-langgraph-python/issues/731)) "
        "([042a98d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/042a98d54e0454df72da8ac5f91ee4b001d0df9d))\n"
        "- **native:** restrict client configuration before run admission "
        "([#740](https://github.com/yeongseon/azure-functions-langgraph-python/issues/740)) "
        "([72e5315](https://github.com/yeongseon/azure-functions-langgraph-python/commit/72e53158eea27cf778e1220d8047567e2738d9eb))\n"
        "- **native:** sanitize decoder recursion before run admission "
        "([#748](https://github.com/yeongseon/azure-functions-langgraph-python/issues/748)) "
        "([0e1543c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/0e1543ce708a45659f34f8f26d021f153b0877e4))\n"
        "- **native:** sanitize immediate async stream construction failures "
        "([#753](https://github.com/yeongseon/azure-functions-langgraph-python/issues/753)) "
        "([2f87d22](https://github.com/yeongseon/azure-functions-langgraph-python/commit/2f87d22a737f99984a2f4bbb07ba9beefcab7e32))\n"
        "- **native:** serialize invoke outputs before reporting completion "
        "([#730](https://github.com/yeongseon/azure-functions-langgraph-python/issues/730)) "
        "([c49068d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c49068d5b44b6ab9177cc8103bffcda20cf87605))\n"
        "- **observability:** track overlapping spans independently of caller request IDs "
        "([#677](https://github.com/yeongseon/azure-functions-langgraph-python/issues/677)) "
        "([e92df35](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "e92df35e9208ee67e1fe67c23be4c164e79adbc5)), "
        "closes [#654](https://github.com/yeongseon/azure-functions-langgraph-python/issues/654)\n"
        "- **openapi:** convert immutable route parameters at the companion-package boundary "
        "([#678](https://github.com/yeongseon/azure-functions-langgraph-python/issues/678)) "
        "([6969c18](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "6969c1861c6da7812d0223c941609e5c3794d0e3)), "
        "closes [#655](https://github.com/yeongseon/azure-functions-langgraph-python/issues/655)\n"
        "- **platform:** bound run-lock renewal worker shutdown "
        "([#773](https://github.com/yeongseon/azure-functions-langgraph-python/issues/773)) "
        "([f717e21](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f717e21e8d8321568e071a0675d59958a587fdad))\n"
        "- **platform:** honor supported RunCreate context and metadata fields "
        "([#672](https://github.com/yeongseon/azure-functions-langgraph-python/issues/672)) "
        "([2335299](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "2335299d243fba27c225904552b074ba3a245631)), "
        "closes [#649](https://github.com/yeongseon/azure-functions-langgraph-python/issues/649)\n"
        "- **platform:** propagate state-update run-lock release failures "
        "([#769](https://github.com/yeongseon/azure-functions-langgraph-python/issues/769)) "
        "([f32c822](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f32c822d4f7722808adb448db9a7a7ac27dfdfcf))\n"
        "- **platform:** release both locks when pre-execution setup fails "
        "([#723](https://github.com/yeongseon/azure-functions-langgraph-python/issues/723)) "
        "([18048e6](https://github.com/yeongseon/azure-functions-langgraph-python/commit/18048e6369a8884d7f6add1782d7748da7556cce))\n"
        "- **platform:** release both locks when run setup fails "
        "([3f70c48](https://github.com/yeongseon/azure-functions-langgraph-python/commit/3f70c4804e58fdff0fbe107ed6bb9aa0aa88cdb5))\n"
        "- **platform:** release both locks when run setup fails "
        "([18048e6](https://github.com/yeongseon/azure-functions-langgraph-python/commit/18048e6369a8884d7f6add1782d7748da7556cce))\n"
        "- **platform:** require shared thread stores with scale-out guards "
        "([#742](https://github.com/yeongseon/azure-functions-langgraph-python/issues/742)) "
        "([8ed54bd](https://github.com/yeongseon/azure-functions-langgraph-python/commit/8ed54bdba73c5abde3beabed8164914f58e6ff8a))\n"
        "- **platform:** serialize state updates with active graph runs "
        "([#680](https://github.com/yeongseon/azure-functions-langgraph-python/issues/680)) "
        "([9b7b0fe](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "9b7b0feb66c9d578c2a12c2d997f32a8f863aa5f)), "
        "closes [#657](https://github.com/yeongseon/azure-functions-langgraph-python/issues/657)\n"
        "- **platform:** surface Azure Table run-lock renewal worker failures "
        "([#729](https://github.com/yeongseon/azure-functions-langgraph-python/issues/729)) "
        "([32597ed](https://github.com/yeongseon/azure-functions-langgraph-python/commit/32597ed96e8eca798146788f943a2764fea2cc9b))\n"
        "- **platform:** validate configurable before acquiring run locks "
        "([#671](https://github.com/yeongseon/azure-functions-langgraph-python/issues/671)) "
        "([c046c3f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "c046c3fc39fcff0f4b5d719ec52f1f164f1caf74)), "
        "closes [#648](https://github.com/yeongseon/azure-functions-langgraph-python/issues/648)\n"
        "- **postgres:** forward None to disable prepared statements "
        "([#666](https://github.com/yeongseon/azure-functions-langgraph-python/issues/666)) "
        "([03fcc8d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "03fcc8d930b93cc139a96446f4a9fa2dd6414bd0)), "
        "closes [#643](https://github.com/yeongseon/azure-functions-langgraph-python/issues/643)\n"
        "- **runtime:** retain thread ownership until cancelled synchronous invokes finish "
        "([#675](https://github.com/yeongseon/azure-functions-langgraph-python/issues/675)) "
        "([5acb9fe](https://github.com/yeongseon/azure-functions-langgraph-python/commit/5acb9fe174621aa2014dc1086bf9d231a12ea804))\n"
        "- **service-bus:** annotate the trigger handlers with the real message type "
        "([#798](https://github.com/yeongseon/azure-functions-langgraph-python/issues/798)) "
        "([17eec0c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/17eec0cd7487761dcfb865e992a259f1a0205513))\n"
        "- **service-bus:** bound lock-contention waiting before broker redelivery "
        "([#726](https://github.com/yeongseon/azure-functions-langgraph-python/issues/726)) "
        "([e4f6ee3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e4f6ee3f7e794ce91f4b89b604c28a4921954ffc))\n"
        "- **stores:** respect Azure Table property limits and retain release failures "
        "([#728](https://github.com/yeongseon/azure-functions-langgraph-python/issues/728)) "
        "([9060ec3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/9060ec3be4de3c7e0ed4e4a4386a3af9b31ff056))\n"
        "- **stores:** retain in-memory run ownership during renewal and updates "
        "([#662](https://github.com/yeongseon/azure-functions-langgraph-python/issues/662)) "
        "([51c4cba](https://github.com/yeongseon/azure-functions-langgraph-python/commit/51c4cbaa8564941849c3d7bbb156dae6483be962))\n"
        "- **stores:** retry owner-fenced Azure Table run-lock release CAS "
        "([#725](https://github.com/yeongseon/azure-functions-langgraph-python/issues/725)) "
        "([1820d1a](https://github.com/yeongseon/azure-functions-langgraph-python/commit/1820d1afb0efa21bf685d224915d10cc27da71f1))\n"
        "- **stream:** finish buffered async iterator cleanup before releasing the thread lock "
        "([#673](https://github.com/yeongseon/azure-functions-langgraph-python/issues/673)) "
        "([b9019cd](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "b9019cd5024eadd0367a77f160b887a627561233)), "
        "closes [#650](https://github.com/yeongseon/azure-functions-langgraph-python/issues/650)\n"
        "- **streaming:** bind resource ownership to transport execution "
        "([#756](https://github.com/yeongseon/azure-functions-langgraph-python/issues/756)) "
        "([dbfd67c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/dbfd67c3d4050e7704c1924b2585c9b4bdfad2c9))\n"
        "- **streaming:** close observer spans on terminal-yield and invoke cancellation "
        "([#732](https://github.com/yeongseon/azure-functions-langgraph-python/issues/732)) "
        "([ef72421](https://github.com/yeongseon/azure-functions-langgraph-python/commit/ef72421ff1259700c17314eecb3147be19d96372))\n"
        "- **streaming:** enforce native client configuration admission policy "
        "([#770](https://github.com/yeongseon/azure-functions-langgraph-python/issues/770)) "
        "([7bf241c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/7bf241c0b1893ef9c1dbc8eedccdefc113315e3a))\n"
        "- **streaming:** release thread locks when iterator cleanup fails "
        "([#679](https://github.com/yeongseon/azure-functions-langgraph-python/issues/679)) "
        "([6a779c1](https://github.com/yeongseon/azure-functions-langgraph-python/commit/"
        "6a779c14989a3fe5942dba242c5359c8c9810af0)), "
        "closes [#656](https://github.com/yeongseon/azure-functions-langgraph-python/issues/656)\n"
        "- **streaming:** retain tokens acquired after request cancellation "
        "([#674](https://github.com/yeongseon/azure-functions-langgraph-python/issues/674)) "
        "([24e9f7e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/24e9f7ec8e0626fef975489fa6c11bce0a83b343))\n\n"
        "**Full Changelog**: https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.12.2...v0.13.0\n"
    )
    gh = FakeGitHub(bodies={"v0.13.0": live_v0_13_0})
    real_cfg = rn.Config.load(Path(__file__).resolve().parents[1] / ".github/release-notes.json")
    draft_file = str(Path(__file__).resolve().parents[1] / "docs/release-notes-v0.13.0.md")

    # When: running cmd_apply dry-run
    args = argparse.Namespace(
        tag="v0.13.0", force=True, source_file=draft_file, dry_run=True, backup=None
    )
    res = rn.cmd_apply(args, real_cfg, gh)

    # Then: dry-run succeeds with zero lost items or unverified drops
    assert res == 0
