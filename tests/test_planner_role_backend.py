"""`llm.role_backends.planner`: every planning session — single, trivial tier,
MoA proposers and aggregator — runs on the operator's explicit choice; without
one, planning is byte-for-byte the Claude session it always was."""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.real_backend, pytest.mark.usefixtures("isolated_env_file")]

from no_human.agent.backend import OPENCODE_GO_BASE_URL, make_backend
from no_human.agent.claude_backend import ClaudeBackend
from no_human.config import OPENCODE_API_KEY_VAR, AuthError, load_config
from no_human.core.role_backend_settings import (
    ROLE_BACKEND_ROLES,
    RoleBackendError,
    effective_role_backend,
    validate_role_backend_entries,
)

GO_PLANNER = {"backend": "opencode_go", "model": "glm-5.3"}


@pytest.fixture
def go_key(isolated_env_file):
    isolated_env_file.write_text(f"{OPENCODE_API_KEY_VAR}=oc_sk_fake_key\n", encoding="utf-8")
    return "oc_sk_fake_key"


def _cfg(planner_entry=None, **llm):
    llm_cfg = {"planner_model": "claude-opus-5", "review_model": "claude-opus-4-8",
               "utility_model": "claude-haiku-4-5", **llm}
    if planner_entry is not None:
        llm_cfg["role_backends"] = {"planner": dict(planner_entry)}
    return {"llm": llm_cfg}


class _Task:
    """Just enough of a Task for `_planner_model_for`/`_is_trivial`."""

    def __init__(self, trivial: bool):
        self.context = {"tier": "trivial"} if trivial else {}
        self.config = {}
        self.kind = "feature"


def _orch(cfg):
    from no_human.core.orchestrator import Orchestrator

    orch = Orchestrator.__new__(Orchestrator)
    orch.config = cfg
    return orch


@pytest.fixture
def trivial(monkeypatch):
    """Drive the trivial-tier branch without depending on tier heuristics."""
    state = {"value": False}
    monkeypatch.setattr("no_human.core.orchestrator._is_trivial",
                        lambda task: state["value"])
    return state


# --------------------------------------------------------------------------- #
# Which model plans.                                                          #
# --------------------------------------------------------------------------- #


def test_without_an_override_the_planner_model_is_unchanged(trivial):
    orch = _orch(_cfg())
    assert orch._planner_model_for(_Task(False)) == "claude-opus-5"


def test_without_planner_model_it_falls_back_to_review_model(trivial):
    cfg = _cfg()
    del cfg["llm"]["planner_model"]
    assert _orch(cfg)._planner_model_for(_Task(False)) == "claude-opus-4-8"


def test_without_an_override_the_trivial_tier_plans_on_utility(trivial, monkeypatch):
    trivial["value"] = True
    orch = _orch(_cfg())
    monkeypatch.setattr(type(orch), "_utility_model", lambda self: "claude-haiku-4-5")
    assert orch._planner_model_for(_Task(True)) == "claude-haiku-4-5"


@pytest.mark.parametrize("is_trivial", [False, True])
def test_an_override_wins_on_every_tier(trivial, is_trivial):
    trivial["value"] = is_trivial
    orch = _orch(_cfg(GO_PLANNER))
    assert orch._planner_model_for(_Task(is_trivial)) == "glm-5.3"


# --------------------------------------------------------------------------- #
# Which backend plans.                                                        #
# --------------------------------------------------------------------------- #


def test_without_an_override_planning_is_the_plain_claude_session():
    backend = _orch(_cfg())._planner_backend("claude-opus-5")
    assert isinstance(backend, ClaudeBackend)
    assert backend.model == "claude-opus-5"
    assert backend.extra_env == {}
    assert backend.run_env is None


def test_an_opencode_go_override_builds_the_go_session(go_key):
    backend = _orch(_cfg(GO_PLANNER))._planner_backend("glm-5.3")
    assert isinstance(backend, ClaudeBackend)
    assert backend.model == "glm-5.3"
    assert backend.extra_env["ANTHROPIC_BASE_URL"] == OPENCODE_GO_BASE_URL
    assert backend.extra_env["ANTHROPIC_MODEL"] == "glm-5.3"
    assert backend.extra_env["ANTHROPIC_API_KEY"] == go_key
    # Session ids are per role, so usage exports group planner apart.
    from pathlib import Path

    header = backend.run_env(Path("."))["ANTHROPIC_CUSTOM_HEADERS"]
    assert "nh-planner-" in header


def test_an_opencode_go_override_without_a_key_is_refused():
    with pytest.raises(AuthError, match=OPENCODE_API_KEY_VAR):
        _orch(_cfg(GO_PLANNER))._planner_backend("glm-5.3")


def test_a_reviewer_override_does_not_move_the_planner(go_key):
    cfg = {"llm": {"role_backends": {"reviewer": dict(GO_PLANNER)}}}
    backend = _orch(cfg)._planner_backend("claude-opus-5")
    assert backend.extra_env == {}


def test_make_backend_honours_the_planner_entry(go_key):
    backend = make_backend(model="ignored", config=_cfg(GO_PLANNER),
                           role="planner", readonly=True)
    assert backend.model == "glm-5.3"
    assert backend.readonly is True


# --------------------------------------------------------------------------- #
# Settings: validation, effective value, config load.                         #
# --------------------------------------------------------------------------- #


def test_planner_is_a_role_backend_role():
    assert "planner" in ROLE_BACKEND_ROLES


def test_effective_planner_default_reads_planner_model():
    eff = effective_role_backend(_cfg(), "planner")
    assert eff == {"backend": "claude", "model": "claude-opus-5", "is_default": True}


def test_effective_planner_default_falls_back_to_review_model():
    cfg = _cfg()
    del cfg["llm"]["planner_model"]
    assert effective_role_backend(cfg, "planner")["model"] == "claude-opus-4-8"


def test_effective_planner_explicit_choice():
    eff = effective_role_backend(_cfg(GO_PLANNER), "planner")
    assert eff == {"backend": "opencode_go", "model": "glm-5.3", "is_default": False}


def test_validate_accepts_a_planner_on_opencode_go(go_key):
    out = validate_role_backend_entries({"planner": dict(GO_PLANNER)}, on_disk_cfg=_cfg())
    assert out == {"planner": GO_PLANNER}


def test_validate_refuses_a_planner_on_opencode_go_without_a_key():
    with pytest.raises(RoleBackendError):
        validate_role_backend_entries({"planner": dict(GO_PLANNER)}, on_disk_cfg=_cfg())


def test_validate_refuses_a_still_pinned_role():
    with pytest.raises(RoleBackendError, match="supervisor"):
        validate_role_backend_entries({"supervisor": dict(GO_PLANNER)}, on_disk_cfg=_cfg())


def test_load_config_accepts_a_planner_entry(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "llm:\n  role_backends:\n    planner: {backend: opencode_go, model: glm-5.3}\n",
        encoding="utf-8")
    data = load_config(path).data
    assert data["llm"]["role_backends"]["planner"] == GO_PLANNER


# --------------------------------------------------------------------------- #
# Disclosure.                                                                  #
# --------------------------------------------------------------------------- #


def _emitted_models(cfg, monkeypatch):
    events = []
    orch = _orch(cfg)
    orch.reviewer = None
    monkeypatch.setattr("no_human.core.orchestrator.active_auth_profile", lambda: None)
    monkeypatch.setattr(type(orch), "emit",
                        lambda self, kind, text, **kw: events.append({"kind": kind, **kw}))
    orch._emit_models({"planner": "x"})
    return events[-1]


def test_models_event_discloses_a_planner_override(monkeypatch):
    event = _emitted_models(_cfg(GO_PLANNER), monkeypatch)
    assert event["role_backends"]["planner"] == GO_PLANNER


def test_models_event_has_no_planner_disclosure_by_default(monkeypatch):
    event = _emitted_models(_cfg(), monkeypatch)
    assert "role_backends" not in event


def test_validate_judges_availability_with_the_roles_own_model(go_key):
    """The coder may run elsewhere (no global `opencode_go_model`): the role's
    entry carries its model, and that is what availability is checked with."""
    cfg = _cfg()
    assert "opencode_go_model" not in cfg["llm"]
    out = validate_role_backend_entries({"reviewer": dict(GO_PLANNER)}, on_disk_cfg=cfg)
    assert out == {"reviewer": GO_PLANNER}
