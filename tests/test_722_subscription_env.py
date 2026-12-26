"""#722 item 11: a claude child never sees a variable that moves play off the subscription.

``clean_env`` (ClaudeSession) and ``ClaudeCliClient`` used to drop only ``ANTHROPIC_API_KEY``. The
CLI also honours ``ANTHROPIC_AUTH_TOKEN`` (a bearer token, API billing), ``ANTHROPIC_BASE_URL``
(a gateway), profile and workload identity federation logins, and the cloud providers switched on
by ``CLAUDE_CODE_USE_*`` (code.claude.com/docs/en/env-vars). The subscription's own token stays.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

BILLING = {
    "ANTHROPIC_API_KEY": "x", "ANTHROPIC_AUTH_TOKEN": "x", "ANTHROPIC_BASE_URL": "http://gw",
    "ANTHROPIC_PROFILE": "work", "ANTHROPIC_FEDERATION_RULE_ID": "r",
    "ANTHROPIC_ORGANIZATION_ID": "o", "ANTHROPIC_WORKSPACE_ID": "w",
    "ANTHROPIC_AWS_API_KEY": "x", "ANTHROPIC_FOUNDRY_API_KEY": "x",
    "ANTHROPIC_FOUNDRY_AUTH_TOKEN": "x", "AWS_BEARER_TOKEN_BEDROCK": "x",
    "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_USE_VERTEX": "1", "CLAUDE_CODE_USE_FOUNDRY": "1",
    "CLAUDE_CODE_USE_MANTLE": "1", "CLAUDE_CODE_USE_ANTHROPIC_AWS": "1",
    "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD": "1",
}
KEPT = {"CLAUDE_CODE_OAUTH_TOKEN": "sub", "PATH_722_MARKER": "keep"}


@pytest.fixture
def billing_env(monkeypatch):
    for name, value in {**BILLING, **KEPT}.items():
        monkeypatch.setenv(name, value)


def test_722_clean_env_strips_every_billing_variable(billing_env):
    from hoi4_harness.agent.llm.claude_session import clean_env

    env = clean_env({"EXTRA_722": "1"})
    leaked = sorted(n for n in env if n.upper() in BILLING)
    assert leaked == []
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "sub" and env["PATH_722_MARKER"] == "keep"
    assert env["EXTRA_722"] == "1"


def test_722_cli_client_child_env_has_no_billing_variable(billing_env, tmp_path):
    from hoi4_harness.agent.llm.base import Msg
    from hoi4_harness.agent.llm.claude_cli import ClaudeCliClient

    seen = []

    def run(cmd, **kwargs):
        seen.append(kwargs["env"])
        return SimpleNamespace(returncode=0, stdout=json.dumps({"result": "ok", "is_error": False}),
                               stderr="")

    client = ClaudeCliClient(cli="claude", workdir=tmp_path, run=run)
    with client.prose():
        client.complete("sys", [Msg(role="user", text="hi")])
    assert seen
    for env in seen:
        assert sorted(n for n in env if n.upper() in BILLING) == []
        assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "sub" and env["PATH_722_MARKER"] == "keep"


def test_722_unknown_provider_switch_is_stripped_by_prefix(monkeypatch):
    from hoi4_harness.agent.llm.claude_cli import subscription_env

    env = subscription_env({"CLAUDE_CODE_USE_SOMETHING_NEW": "1", "CLAUDE_CODE_EFFORT_LEVEL": "low"})
    assert env == {"CLAUDE_CODE_EFFORT_LEVEL": "low"}
