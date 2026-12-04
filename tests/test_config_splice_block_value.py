"""`_splice_llm_scalar` must replace a hand-edited BLOCK value whole.

Found migrating a real install: the operator had written
`llm.role_backends` by hand in block style (`role_backends:` then indented
`reviewer:` / `backend:` / `model:` lines). The Settings writer
(`set_role_backend` → `_splice_llm_scalar`) replaced only the header line with
a flow mapping and left the children behind, so the file no longer parsed; the
writer's reload check restored it, and the reviewer backend could not be
changed from Settings at all. RED on the pre-fix tree: the role write raised
AuthError("failed to reload after the edit").
"""

import yaml

from no_human.config import _splice_llm_scalar, load_config, set_role_backend

BLOCK_STYLE = """\
worker:
  backend: local
llm:
  local_model: coder-alt
  role_backends:
    reviewer:
      backend: local
      model: reviewer

database:
  path: ~/.no_human/no_human.db
"""


def test_a_block_value_is_replaced_with_its_children(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(BLOCK_STYLE, encoding="utf-8")
    set_role_backend("reviewer", "codex", "gpt-5.5", config_path=path)
    data = load_config(path).data
    assert data["llm"]["role_backends"] == {"reviewer": {"backend": "codex", "model": "gpt-5.5"}}
    # Neighbours survive: the sibling key, the next top-level block, the blank line.
    assert data["llm"]["local_model"] == "coder-alt"
    assert "\n\ndatabase:" in path.read_text(encoding="utf-8")


def test_a_nested_key_with_the_same_name_is_not_a_match():
    lines = [
        "llm:",
        "  moa_planning:",
        "    enabled: true",
        "  primary_model: claude-sonnet-5",
    ]
    _splice_llm_scalar(lines, "enabled", "false")
    parsed = yaml.safe_load("\n".join(lines))
    assert parsed["llm"]["moa_planning"] == {"enabled": True}
    assert parsed["llm"]["enabled"] is False


def test_a_plain_scalar_is_still_replaced_in_place():
    lines = ["llm:", "  # comment", "  primary_model: claude-sonnet-5", "  review_model: x"]
    _splice_llm_scalar(lines, "primary_model", "claude-opus-5")
    assert lines == ["llm:", "  # comment", "  primary_model: claude-opus-5", "  review_model: x"]
