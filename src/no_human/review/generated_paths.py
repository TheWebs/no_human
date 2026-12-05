"""Operator-declared generated files, summarised instead of patched in review.

A target repository can carry files that a command writes and CI byte-checks:
an ORM's migration snapshots, an OpenAPI contract generated from the code, a
lockfile. Their patches are large and carry nothing for a reviewer to judge,
yet they compete for the same `_DIFF_CAP` as the hand-written code. When they
push the diff over the cap, `budget_diff` cuts real files, the coverage guard
(`diff_coverage.InspectionTracker`) requires the reviewer to open every cut
path, and a reviewer that skips one reaches no verdict at all.

`review.generated_paths` (config.yaml) lists git glob pathspecs for such files.
A changed file that matches one is left out of the patch and of the full-file
context, and listed instead in a short section with its line counts. It is
never a cut path, so the coverage guard never requires it. The reviewer can
still open it with its tools; nothing hides that it changed.

Empty or absent → no pathspec, no extra git call: byte-identical to before.

Only the operator decides what is generated. The list lives in the operator's
config, never in the reviewed repository, so a coder cannot exempt its own
files from review by committing a setting.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Iterable

__all__ = [
    "exclude_pathspecs",
    "generated_changes",
    "generated_paths_from_config",
    "render_generated_section",
]

_GIT_FLAGS = ["--no-color", "--no-ext-diff", "--no-textconv"]


def generated_paths_from_config(data: dict[str, Any]) -> tuple[str, ...]:
    """Read `review.generated_paths`. Fails closed on a malformed value: a
    typo must not silently turn into "nothing is generated" or, worse, into a
    pattern nobody meant."""
    review = data.get("review") or {}
    raw = review.get("generated_paths")
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(
            isinstance(p, str) and p.strip() for p in raw):
        raise ValueError(
            "review.generated_paths must be a list of non-empty glob strings, "
            f"got {raw!r}")
    patterns = tuple(p.strip() for p in raw)
    for p in patterns:
        if p.startswith(":") or p.startswith("/"):
            raise ValueError(
                f"review.generated_paths entry {p!r} must be a repo-relative "
                "glob (no leading ':' or '/')")
    return patterns


def exclude_pathspecs(patterns: Iterable[str]) -> list[str]:
    """Pathspec arguments that keep everything except the generated files."""
    patterns = list(patterns)
    if not patterns:
        return []
    return ["--", ".", *(f":(exclude,glob){p}" for p in patterns)]


def generated_changes(
    repo_path: Path, before: str, after: str, patterns: Iterable[str],
) -> list[tuple[str, str, str]]:
    """`(path, added, deleted)` for each changed file matching a pattern.
    Counts are strings because git reports `-` for a binary file."""
    patterns = list(patterns)
    if not patterns:
        return []
    from ..vcs.git import _git_subprocess_env

    proc = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "diff", f"{before}..{after}",
         "--numstat", *_GIT_FLAGS, "--",
         *(f":(glob){p}" for p in patterns)],
        cwd=repo_path, capture_output=True, text=True,
        env=_git_subprocess_env("diff"),
    )
    entries: list[tuple[str, str, str]] = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            added, deleted, path = parts
            entries.append((path, added, deleted))
    return entries


def render_generated_section(entries: list[tuple[str, str, str]]) -> str:
    """The note that replaces the generated patches in the review diff."""
    if not entries:
        return ""
    rows = "\n".join(f"  {path} (+{added} -{deleted})"
                     for path, added, deleted in entries)
    return (
        "\n[Generated files — patch not shown. The operator declared these "
        "paths as generated (review.generated_paths): a command writes them "
        "and CI checks them against the source. You are not required to open "
        "them; open one only if a finding depends on its contents.]\n"
        f"{rows}\n"
    )
