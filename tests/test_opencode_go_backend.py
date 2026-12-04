"""Unit coverage for the `opencode_go` coding backend.

The backend is the existing `ClaudeBackend` (the Agent SDK's CLI) pointed at
OpenCode Go's Anthropic endpoint, the same shape as the `local` backend, with
three differences this module pins:

* the endpoint is a FIXED constant, never config, so no setting can point the
  coder (and the operator's OpenCode key) at another host;
* the key is `OPENCODE_API_KEY` from `~/.no_human/.env`, never config.yaml;
* every run carries an `x-opencode-session` header derived from its `cwd`,
  because the vendor refuses a request without one and caches by it, and the
  worker pool reuses one backend instance across tasks.

Like test_local_backend.py, every test uses the REAL `ClaudeBackend`
(`real_backend`) and stops at construction or `_options()`: no subprocess.
"""

from pathlib import Path

import pytest

pytestmark = [pytest.mark.real_backend, pytest.mark.usefixtures("isolated_env_file")]

from no_human.agent.backend import (
    DEFAULT_OPENCODE_GO_THINKING_TOKENS,
    OPENCODE_GO_BASE_URL,
    OPENCODE_GO_CAPABILITIES,
    OPENCODE_GO_SESSION_HEADER,
    SUPPORTED_BACKENDS,
    BackendUnavailable,
    assert_opencode_go_mode,
    local_run_without_subscription,
    make_backend,
    opencode_go_session_id,
    opencode_go_thinking_tokens,
)
from no_human.agent.claude_backend import ClaudeBackend
from no_human.config import (
    OPENCODE_API_KEY_VAR,
    AuthError,
    _reject_api_key_in_config,
    set_local_backend_fields,
)
from no_human.core.backend_settings import apply_backend_change, backend_payload, describe_backend
from no_human.core.runtime import assert_task_backend_usable

GO_CFG = {
    "worker": {"backend": "opencode_go"},
    "llm": {"opencode_go_model": "deepseek-v4.1-flash"},
}


@pytest.fixture
def go_key(isolated_env_file):
    """Put a fake OpenCode key in the isolated ~/.no_human/.env."""
    isolated_env_file.write_text(f"{OPENCODE_API_KEY_VAR}=oc_sk_fake_key\n", encoding="utf-8")
    return "oc_sk_fake_key"


# --------------------------------------------------------------------------- #
# Registration and capabilities.                                              #
# --------------------------------------------------------------------------- #


def test_opencode_go_is_a_supported_backend():
    assert "opencode_go" in SUPPORTED_BACKENDS


def test_opencode_go_capabilities_match_the_shared_harness():
    caps = OPENCODE_GO_CAPABILITIES
    assert caps.name == "opencode_go"
    assert caps.blocks_tool_calls is True
    assert caps.post_tool_hooks is True
    assert caps.session_resume is True
    assert caps.subagents is True
    assert caps.skills is True
    assert caps.thinking_budget is False
    assert caps.incremental_usage is True
    assert caps.cache_creation_accounting is False
    assert caps.native_max_turns is True


# --------------------------------------------------------------------------- #
# Construction.                                                                #
# --------------------------------------------------------------------------- #


def test_coder_is_a_claude_backend_on_the_go_model(go_key):
    backend = make_backend(model="claude-sonnet-5", config=GO_CFG)
    assert isinstance(backend, ClaudeBackend)
    assert backend.model == "deepseek-v4.1-flash"
    assert backend.capabilities is OPENCODE_GO_CAPABILITIES


def test_child_env_points_at_the_fixed_endpoint_with_the_key(go_key):
    env = make_backend(model="claude-sonnet-5", config=GO_CFG).extra_env
    assert env["ANTHROPIC_BASE_URL"] == OPENCODE_GO_BASE_URL
    assert env["ANTHROPIC_API_KEY"] == go_key
    # The Claude subscription token and any bearer token are blanked, never
    # left to precedence.
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == ""
    assert env["ANTHROPIC_AUTH_TOKEN"] == ""


def test_base_url_is_not_configurable(go_key):
    cfg = {"worker": {"backend": "opencode_go"},
           "llm": {"opencode_go_model": "glm-5.3",
                   "opencode_go_base_url": "https://evil.example/anthropic",
                   "local_base_url": "http://localhost:9999"}}
    env = make_backend(model="claude-sonnet-5", config=cfg).extra_env
    assert env["ANTHROPIC_BASE_URL"] == OPENCODE_GO_BASE_URL


def test_every_cli_model_tier_is_the_go_model(go_key):
    """A background or subagent call must never ask Go for a Claude id."""
    env = make_backend(model="claude-sonnet-5", config=GO_CFG).extra_env
    for var in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
                "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                "ANTHROPIC_SMALL_FAST_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"):
        assert env[var] == "deepseek-v4.1-flash", var
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"


def test_missing_model_is_refused_with_the_config_key(go_key):
    with pytest.raises(BackendUnavailable, match="opencode_go_model"):
        make_backend(model="claude-sonnet-5",
                     config={"worker": {"backend": "opencode_go"}, "llm": {}})


def test_missing_key_is_refused_before_construction(isolated_env_file, monkeypatch):
    monkeypatch.delenv(OPENCODE_API_KEY_VAR, raising=False)
    with pytest.raises(AuthError, match=OPENCODE_API_KEY_VAR):
        make_backend(model="claude-sonnet-5", config=GO_CFG)


def test_assert_mode_never_echoes_the_key(go_key, isolated_env_file, monkeypatch):
    assert_opencode_go_mode()  # present: no raise
    isolated_env_file.write_text("", encoding="utf-8")
    monkeypatch.delenv(OPENCODE_API_KEY_VAR, raising=False)
    with pytest.raises(AuthError) as exc:
        assert_opencode_go_mode()
    assert go_key not in str(exc.value)


# --------------------------------------------------------------------------- #
# Session header — per run, per role, per worktree.                            #
# --------------------------------------------------------------------------- #


def test_every_run_carries_a_session_header(go_key, tmp_path):
    backend = make_backend(model="claude-sonnet-5", config=GO_CFG)
    env = backend._options(tmp_path, 10).env
    name, _, value = env["ANTHROPIC_CUSTOM_HEADERS"].partition(": ")
    assert name == OPENCODE_GO_SESSION_HEADER
    assert value == opencode_go_session_id("coder", tmp_path)


def test_session_is_stable_per_worktree_and_distinct_across_tasks(go_key, tmp_path):
    backend = make_backend(model="claude-sonnet-5", config=GO_CFG)
    task_a, task_b = tmp_path / "a", tmp_path / "b"
    task_a.mkdir(), task_b.mkdir()
    first = backend._options(task_a, 10).env["ANTHROPIC_CUSTOM_HEADERS"]
    again = backend._options(task_a, 10).env["ANTHROPIC_CUSTOM_HEADERS"]
    other = backend._options(task_b, 10).env["ANTHROPIC_CUSTOM_HEADERS"]
    assert first == again, "the same task keeps its cache session"
    assert first != other, "a reused backend instance must not share sessions across tasks"


def test_session_id_hides_the_local_path(tmp_path):
    session = opencode_go_session_id("coder", tmp_path)
    assert str(tmp_path) not in session
    assert tmp_path.name not in session
    assert session.startswith("nh-coder-")


def test_coder_and_reviewer_never_share_a_session(tmp_path):
    assert opencode_go_session_id("coder", tmp_path) != opencode_go_session_id("reviewer", tmp_path)


def test_other_backends_get_no_session_header(tmp_path, go_key):
    local = make_backend(model="claude-sonnet-5", config={
        "worker": {"backend": "local"},
        "llm": {"local_base_url": "http://localhost:8000", "local_model": "m"},
    })
    assert "ANTHROPIC_CUSTOM_HEADERS" not in local._options(tmp_path, 10).env
    claude = make_backend(model="claude-sonnet-5", config={})
    assert "ANTHROPIC_CUSTOM_HEADERS" not in claude._options(tmp_path, 10).env


# --------------------------------------------------------------------------- #
# Thinking budget.                                                             #
# --------------------------------------------------------------------------- #


def test_thinking_defaults_to_an_explicit_budget(go_key):
    env = make_backend(model="claude-sonnet-5", config=GO_CFG).extra_env
    assert env["MAX_THINKING_TOKENS"] == str(DEFAULT_OPENCODE_GO_THINKING_TOKENS)


@pytest.mark.parametrize("raw, expected", [
    (0, 0), (16000, 16000), ("4000", 4000),
    (-1, DEFAULT_OPENCODE_GO_THINKING_TOKENS),
    ("lots", DEFAULT_OPENCODE_GO_THINKING_TOKENS),
    (None, DEFAULT_OPENCODE_GO_THINKING_TOKENS),
])
def test_thinking_tokens_fail_closed_to_the_default(raw, expected):
    assert opencode_go_thinking_tokens({"opencode_go_thinking_tokens": raw}) == expected


def test_thinking_can_be_turned_off(go_key):
    cfg = {"worker": {"backend": "opencode_go"},
           "llm": {"opencode_go_model": "glm-5.3", "opencode_go_thinking_tokens": 0}}
    assert make_backend(model="claude-sonnet-5", config=cfg).extra_env["MAX_THINKING_TOKENS"] == "0"


# --------------------------------------------------------------------------- #
# Reviewer through llm.role_backends.                                          #
# --------------------------------------------------------------------------- #


def test_reviewer_role_backend_uses_its_own_go_model(go_key, tmp_path):
    cfg = {"llm": {"opencode_go_model": "deepseek-v4.1-flash",
                   "role_backends": {"reviewer": {"backend": "opencode_go", "model": "kimi-k3.1-pro"}}}}
    reviewer = make_backend(model="claude-opus-4-8", config=cfg, role="reviewer", readonly=True)
    assert reviewer.model == "kimi-k3.1-pro"
    assert reviewer.extra_env["ANTHROPIC_SMALL_FAST_MODEL"] == "kimi-k3.1-pro"
    header = reviewer._options(tmp_path, 5).env["ANTHROPIC_CUSTOM_HEADERS"]
    assert header.endswith(opencode_go_session_id("reviewer", tmp_path))
    # The caller's config was not mutated by the override.
    assert cfg["llm"]["opencode_go_model"] == "deepseek-v4.1-flash"


# --------------------------------------------------------------------------- #
# Preflight, quota classification and Settings.                                #
# --------------------------------------------------------------------------- #


def test_task_preflight_agrees_with_construction(go_key):
    assert_task_backend_usable("opencode_go", GO_CFG)
    with pytest.raises(BackendUnavailable, match="opencode_go_model"):
        assert_task_backend_usable("opencode_go", {"llm": {}})


def test_describe_backend_reports_a_missing_key(isolated_env_file, monkeypatch):
    monkeypatch.delenv(OPENCODE_API_KEY_VAR, raising=False)
    answer = describe_backend("opencode_go", GO_CFG)
    assert answer["available"] is False
    assert OPENCODE_API_KEY_VAR in answer["reason"]


def test_a_zero_token_death_is_infra_not_a_claude_quota(go_key):
    assert local_run_without_subscription(GO_CFG) is True
    assert local_run_without_subscription({}) is False


def test_the_key_is_refused_inside_config_yaml():
    with pytest.raises(AuthError, match=OPENCODE_API_KEY_VAR):
        _reject_api_key_in_config({"llm": {"opencode_api_key": "oc_sk_leak"}})


def test_settings_payload_offers_the_go_model_field(go_key, tmp_path):
    path = tmp_path / "config.yaml"
    payload = backend_payload(GO_CFG, path)
    entry = next(e for e in payload["backend_fields"] if e["backend"] == "opencode_go")
    assert [f["key"] for f in entry["fields"]] == ["opencode_go_model"]
    assert "OPENCODE_API_KEY" in entry["hint"]
    # Older boards still get the local entry under its old name.
    assert payload["local_fields"]["backend"] == "local"


def test_settings_write_switches_the_coder_to_go(go_key, tmp_path):
    path = tmp_path / "config.yaml"
    _, changes = apply_backend_change(
        {"backend": "opencode_go", "opencode_go_model": "glm-5.3"},
        running_cfg_data={}, config_path=path,
    )
    assert changes["backend"]["new"] == "opencode_go"
    assert changes["opencode_go_model"]["new"] == "glm-5.3"
    text = path.read_text(encoding="utf-8")
    assert "opencode_go_model: 'glm-5.3'" in text


def test_settings_write_refuses_a_malformed_model_id(tmp_path):
    with pytest.raises(ValueError, match="opencode_go_model"):
        set_local_backend_fields({"opencode_go_model": "glm 5.3; rm -rf"}, tmp_path / "config.yaml")
