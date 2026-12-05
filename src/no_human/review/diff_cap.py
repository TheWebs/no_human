"""`review.diff_cap_chars`: the operator's size for the gate's review diff.

The gate reviewer sees the task's diff bounded at `reviewer._DIFF_CAP`
(60K chars, sized for a 200K-token context). Past it, `budget_diff` cuts the
largest patches and the coverage guard requires the reviewer to open each cut
file with its tools; a reviewer model that skips one reaches no verdict. A
reviewer on a model with a much larger context can simply be shown more.

Absent → the module default, byte-identical to before. The value is bounded on
both sides and a malformed one fails the reviewer's construction rather than
silently falling back: a typo must not quietly decide how much code is shown.
Only the gate's primary diff uses it; linked repositories, the diff-override
path and the no-tool angle passes keep their own caps.
"""

from __future__ import annotations

from typing import Any

__all__ = ["MAX_DIFF_CAP", "MIN_DIFF_CAP", "diff_cap_from_config"]

MIN_DIFF_CAP = 20_000
MAX_DIFF_CAP = 1_000_000


def diff_cap_from_config(data: dict[str, Any]) -> int | None:
    """None when absent: the caller then uses the module default at call
    time, so nothing changes for an operator who never set the key."""
    review = data.get("review") or {}
    raw = review.get("diff_cap_chars")
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(
            f"review.diff_cap_chars must be an integer, got {raw!r}")
    if not MIN_DIFF_CAP <= raw <= MAX_DIFF_CAP:
        raise ValueError(
            f"review.diff_cap_chars must be between {MIN_DIFF_CAP:,} and "
            f"{MAX_DIFF_CAP:,}, got {raw:,}")
    return raw
