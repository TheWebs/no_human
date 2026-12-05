"""`review.generated_paths`: operator-declared generated files leave the review
patch and the coverage guard, and are listed with line counts instead."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from no_human.review import reviewer as reviewer_mod
from no_human.review.generated_paths import (
    exclude_pathspecs,
    generated_changes,
    generated_paths_from_config,
    render_generated_section,
)

SNAPSHOT = "src/infra/db/migrations/meta/0011_snapshot.json"
CONTRACT = "contract/openapi.json"
CODE = "src/modules/worlds/battle-end.handler.ts"
PATTERNS = ("src/infra/db/migrations/meta/*.json", "contract/openapi.json")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout


def _write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path, CODE, "export const a = 1;\n")
    _write(tmp_path, "README.md", "x\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    # A change whose generated part alone is over the review diff cap.
    _write(tmp_path, CODE, "".join(
        f"export const line{i} = {i};\n" for i in range(400)))
    _write(tmp_path, SNAPSHOT, "".join(
        f'  "column_{i}": {{ "type": "text", "notNull": true }},\n'
        for i in range(2000)))
    _write(tmp_path, CONTRACT, '{"openapi": "3.0.0"}\n')
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "change")
    return tmp_path


def test_without_patterns_the_generated_file_pushes_code_out_of_the_diff(repo):
    _diff, total, cut = reviewer_mod._git_diff(repo, "HEAD~1", "HEAD")
    assert total > reviewer_mod._DIFF_CAP
    assert cut, "the oversized snapshot must force a cut in the baseline"


def test_generated_files_leave_the_patch_and_the_cut_paths(repo):
    diff, total, cut = reviewer_mod._git_diff(repo, "HEAD~1", "HEAD", PATTERNS)
    assert total < reviewer_mod._DIFF_CAP
    assert cut == []
    assert f"diff --git a/{SNAPSHOT}" not in diff
    assert f"diff --git a/{CONTRACT}" not in diff
    assert f"diff --git a/{CODE}" in diff
    assert "export const line399 = 399;" in diff


def test_generated_files_are_listed_with_their_line_counts(repo):
    diff, _total, _cut = reviewer_mod._git_diff(repo, "HEAD~1", "HEAD", PATTERNS)
    assert "Generated files — patch not shown" in diff
    assert f"{SNAPSHOT} (+2000 -0)" in diff
    assert f"{CONTRACT} (+1 -0)" in diff


def test_no_patterns_is_byte_identical_to_before(repo):
    assert exclude_pathspecs(()) == []
    assert generated_changes(repo, "HEAD~1", "HEAD", ()) == []
    assert render_generated_section([]) == ""
    assert (reviewer_mod._git_diff(repo, "HEAD~1", "HEAD")
            == reviewer_mod._git_diff(repo, "HEAD~1", "HEAD", ()))


def test_a_pattern_matching_nothing_changes_nothing(repo):
    baseline = reviewer_mod._git_diff(repo, "HEAD~1", "HEAD")
    assert reviewer_mod._git_diff(
        repo, "HEAD~1", "HEAD", ("docs/never/*.md",)) == baseline


def test_star_does_not_cross_directories(repo):
    entries = generated_changes(repo, "HEAD~1", "HEAD", ("src/*.json",))
    assert entries == []


def test_full_file_context_skips_generated_files(repo):
    skip = frozenset(p for p, _a, _d in generated_changes(
        repo, "HEAD~1", "HEAD", PATTERNS))
    block, omitted = reviewer_mod._full_file_context(
        repo, "HEAD~1", "HEAD", skip=skip)
    assert SNAPSHOT not in block and SNAPSHOT not in omitted
    assert CONTRACT not in block and CONTRACT not in omitted
    assert f"--- {CODE} (full text @ HEAD) ---" in block


def test_gate_diff_leaves_generated_files_out_of_diff_and_context(repo):
    reviewer = reviewer_mod.AdversarialReviewer(
        backend=object(), generated_paths=PATTERNS)
    diff, _total, cut, full_files, omitted = reviewer._gate_diff(
        repo, "HEAD~1", "HEAD")
    assert cut == []
    assert f"diff --git a/{SNAPSHOT}" not in diff
    assert SNAPSHOT not in full_files and SNAPSHOT not in omitted


@pytest.mark.parametrize("data,expected", [
    ({}, ()),
    ({"review": {}}, ()),
    ({"review": {"generated_paths": None}}, ()),
    ({"review": {"generated_paths": []}}, ()),
    ({"review": {"generated_paths": [" contract/openapi.json "]}},
     ("contract/openapi.json",)),
])
def test_config_values_that_parse(data, expected):
    assert generated_paths_from_config(data) == expected


@pytest.mark.parametrize("value", [
    "contract/openapi.json",
    ["ok/*.json", ""],
    ["ok/*.json", 3],
    [":(exclude)src"],
    ["/abs/path.json"],
])
def test_malformed_config_fails_closed(value):
    with pytest.raises(ValueError):
        generated_paths_from_config({"review": {"generated_paths": value}})


def test_from_config_threads_the_patterns_to_the_reviewer():
    data = {"review": {"generated_paths": list(PATTERNS)}}
    reviewer = reviewer_mod.AdversarialReviewer.from_config(
        data, backend=object())
    assert reviewer._generated_paths == PATTERNS


def test_from_config_without_the_key_keeps_no_patterns():
    reviewer = reviewer_mod.AdversarialReviewer.from_config({}, backend=object())
    assert reviewer._generated_paths == ()


# --- review.diff_cap_chars -------------------------------------------------

from no_human.review.diff_cap import (  # noqa: E402
    MAX_DIFF_CAP,
    MIN_DIFF_CAP,
    diff_cap_from_config,
)


def test_without_the_key_the_cap_is_the_default():
    assert diff_cap_from_config({}) is None
    reviewer = reviewer_mod.AdversarialReviewer.from_config({}, backend=object())
    assert reviewer._diff_cap is None


@pytest.mark.parametrize("value", [
    "150000", 150000.0, True, MIN_DIFF_CAP - 1, MAX_DIFF_CAP + 1, -5,
])
def test_malformed_cap_fails_closed(value):
    with pytest.raises(ValueError):
        diff_cap_from_config({"review": {"diff_cap_chars": value}})


def test_a_larger_cap_shows_the_whole_diff_without_cuts(repo):
    _d, total, cut = reviewer_mod._git_diff(repo, "HEAD~1", "HEAD")
    assert cut and total < 150_000
    reviewer = reviewer_mod.AdversarialReviewer.from_config(
        {"review": {"diff_cap_chars": 150_000}}, backend=object())
    assert reviewer._diff_cap == 150_000
    diff, _total, cut, _full, _omitted = reviewer._gate_diff(
        repo, "HEAD~1", "HEAD")
    assert cut == []
    assert f"diff --git a/{SNAPSHOT}" in diff


def test_cap_and_generated_paths_together(repo):
    reviewer = reviewer_mod.AdversarialReviewer.from_config(
        {"review": {"diff_cap_chars": 20_000,
                    "generated_paths": list(PATTERNS)}},
        backend=object())
    diff, _total, cut, _full, _omitted = reviewer._gate_diff(
        repo, "HEAD~1", "HEAD")
    assert SNAPSHOT not in cut
    assert "Generated files — patch not shown" in diff


def test_a_reviewer_without_a_cap_follows_the_module_default(repo, monkeypatch):
    monkeypatch.setattr(reviewer_mod, "_DIFF_CAP", 1_500)
    reviewer = reviewer_mod.AdversarialReviewer(backend=object())
    _diff, _total, cut, _full, _omitted = reviewer._gate_diff(
        repo, "HEAD~1", "HEAD")
    assert CODE in cut
