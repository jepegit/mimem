"""The claude-code provider: the CLI is replaced by an injected runner, never run for real.

No test here starts ``claude`` or touches the network. The one fake-executable test uses a
Python script and is skipped on Windows, where a script cannot be put on PATH as `claude`.
"""

from __future__ import annotations

import base64
import json
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from mimem.llm import (
    Cached,
    ClaudeCodeClient,
    LLMRefusedError,
    LLMUnavailableError,
    Request,
    make_live_client,
)
from mimem.llm.claude_code import (
    ClaudeInvalidTokenError,
    ClaudeNotInstalledError,
    ClaudeNotLoggedInError,
    ClaudeUsageLimitError,
    Completed,
    clean_env,
    status,
)
from mimem.llm.cost import Ledger, budget_unit
from mimem.llm.reach import State, probe


class Out(BaseModel):
    answer: str


def _request(**kw: object) -> Request:
    return Request(
        task="gloss",
        system="sys",
        document="doc",
        instruction="do it",
        schema=Out,
        **kw,  # type: ignore[arg-type]
    )


def _envelope(**fields: object) -> str:
    return json.dumps({"type": "result", "is_error": False, "result": "", **fields})


class Fake:
    """A runner that replays ``Completed`` results and records every call."""

    def __init__(self, *results: Completed) -> None:
        self.results = list(results)
        self.calls: list[tuple[list[str], str, dict[str, str]]] = []

    def __call__(self, argv: list[str], stdin: str, env: object, timeout: float) -> Completed:
        self.calls.append((argv, stdin, dict(env)))  # type: ignore[call-overload]
        return self.results.pop(0)


def _client(fake: Fake, **kw: object) -> ClaudeCodeClient:
    return ClaudeCodeClient(binary="/bin/claude", runner=fake, environ={}, **kw)  # type: ignore[arg-type]


def test_structured_output_is_preferred() -> None:
    fake = Fake(Completed(0, _envelope(structured_output={"answer": "yes"}, result="ignored text")))
    response = _client(fake).complete(_request())
    assert isinstance(response.data, Out) and response.data.answer == "yes"
    argv, stdin, _ = fake.calls[0]
    assert argv[:4] == ["/bin/claude", "-p", "--output-format", "json"]
    assert argv[argv.index("--tools") + 1] == ""  # tools off: the CLI only answers
    assert json.loads(argv[argv.index("--json-schema") + 1])["properties"]["answer"]
    assert "--model" not in argv  # nothing explicit, so the CLI picks
    assert "=== INSTRUCTIONS ===" in stdin and "=== SOURCE DOCUMENT" in stdin and "do it" in stdin
    assert response.attempts == 1 and response.schema_retries == 0


def test_model_only_when_explicit() -> None:
    fake = Fake(Completed(0, _envelope(structured_output={"answer": "x"})))
    _client(fake, model="sonnet").complete(_request())
    argv = fake.calls[0][0]
    assert argv[argv.index("--model") + 1] == "sonnet"


def test_result_text_fallback_strips_fences() -> None:
    fake = Fake(Completed(0, _envelope(result='```json\n{"answer": "fenced"}\n```')))
    response = _client(fake).complete(_request())
    assert isinstance(response.data, Out) and response.data.answer == "fenced"
    assert len(fake.calls) == 1


def test_falls_back_to_prompted_json_when_flag_rejected() -> None:
    fake = Fake(
        Completed(1, "", "error: unknown option '--json-schema'"),
        Completed(0, _envelope(result='{"answer": "prompted"}')),
    )
    response = _client(fake).complete(_request())
    assert isinstance(response.data, Out) and response.data.answer == "prompted"
    assert "--json-schema" not in fake.calls[1][0]
    assert '"answer"' in fake.calls[1][1]  # the schema is in the prompt
    assert response.attempts == 2 and response.schema_retries == 1


def test_one_retry_then_refused() -> None:
    bad = Completed(0, _envelope(result="not json at all"))
    fake = Fake(bad, bad, bad)
    client = _client(fake)
    with pytest.raises(LLMRefusedError):
        client.complete(_request())
    assert len(fake.calls) == 3  # structured + prompted + one retry
    assert "did not match" in fake.calls[2][1] or "JSON" in fake.calls[2][1]
    assert client.schema_retries == 2


def test_schema_mismatch_retries_with_the_error() -> None:
    fake = Fake(
        Completed(0, _envelope(structured_output={"wrong": 1})),
        Completed(0, _envelope(result='{"wrong": 1}')),
        Completed(0, _envelope(result='{"answer": "ok"}')),
    )
    response = _client(fake).complete(_request())
    assert isinstance(response.data, Out) and response.data.answer == "ok"
    assert "previous reply did not match" in fake.calls[2][1]


def test_api_keys_are_removed_from_the_subprocess_env() -> None:
    environ = {
        "ANTHROPIC_API_KEY": "sk-ant-secret",
        "ANTHROPIC_AUTH_TOKEN": "tok",
        "CLAUDE_CODE_OAUTH_TOKEN": "keep-me",
        "PATH": "/usr/bin",
    }
    fake = Fake(Completed(0, _envelope(structured_output={"answer": "x"})))
    ClaudeCodeClient(binary="/bin/claude", runner=fake, environ=environ).complete(_request())
    env = fake.calls[0][2]
    assert "ANTHROPIC_API_KEY" not in env and "ANTHROPIC_AUTH_TOKEN" not in env
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "keep-me" and env["PATH"] == "/usr/bin"
    assert "ANTHROPIC_API_KEY" not in clean_env()  # also against the real environment


#: What every streamed call prints before its result, whatever the result is.
_EVENTS = '{"type": "system"}\n{"type": "rate_limit_event"}\n'


def test_a_picture_is_sent_as_a_stream_message_with_tools_still_off() -> None:
    fake = Fake(Completed(0, _EVENTS + _envelope(structured_output={"answer": "a plot"})))
    response = _client(fake).complete(_request(images=(b"png",)))
    assert isinstance(response.data, Out) and response.data.answer == "a plot"
    argv, stdin, _ = fake.calls[0]
    assert argv[argv.index("--input-format") + 1] == "stream-json"
    assert argv[argv.index("--tools") + 1] == ""
    text, image = json.loads(stdin)["message"]["content"]
    assert "do it" in text["text"]
    assert base64.b64decode(image["source"]["data"]) == b"png"


def test_a_stream_that_dies_is_not_mistaken_for_the_usage_limit() -> None:
    """Every stream holds a ``rate_limit_event``; reading it as the limit ended all later calls."""
    died = Completed(1, _EVENTS)
    with pytest.raises(LLMRefusedError):
        _client(Fake(died, died, died)).complete(_request(images=(b"png",)))


def test_missing_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mimem.llm.claude_code.shutil.which", lambda name: None)
    with pytest.raises(ClaudeNotInstalledError) as info:
        ClaudeCodeClient(runner=Fake()).complete(_request())
    assert isinstance(info.value, LLMUnavailableError) and "npm install" in info.value.fix


def test_not_logged_in_is_not_an_invalid_token() -> None:
    login = _client(Fake(Completed(1, _envelope(is_error=True, result="Not logged in"))))
    with pytest.raises(ClaudeNotLoggedInError):
        login.complete(_request())
    token = _client(
        Fake(Completed(1, _envelope(is_error=True, result="API Error: 401 Invalid bearer token")))
    )
    with pytest.raises(ClaudeInvalidTokenError) as info:
        token.complete(_request())
    assert "setup-token" in info.value.fix


def test_usage_limit_and_it_is_remembered() -> None:
    fake = Fake(Completed(1, _envelope(is_error=True, result="Claude usage limit reached")))
    client = _client(fake)
    for _ in range(2):
        with pytest.raises(ClaudeUsageLimitError):
            client.complete(_request())
    assert len(fake.calls) == 1  # the second call did not start another process


def test_timeout() -> None:
    def runner(*_: object) -> Completed:
        raise subprocess.TimeoutExpired("claude", 1)

    with pytest.raises(LLMUnavailableError, match="did not answer"):
        ClaudeCodeClient(binary="/bin/claude", runner=runner, timeout=1).complete(_request())


@pytest.mark.skipif(sys.platform == "win32", reason="a script cannot be named `claude` on Windows")
def test_a_fake_claude_script_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "claude"
    script.write_text(
        f"#!{sys.executable}\nimport json, sys\nsys.stdin.read()\n"
        "print(json.dumps({'type': 'result', 'is_error': False, 'result': '',"
        " 'structured_output': {'answer': 'from script'}}))\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:{__import__('os').environ['PATH']}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-matter")
    response = ClaudeCodeClient().complete(_request())
    assert isinstance(response.data, Out) and response.data.answer == "from script"


# -- doctor ------------------------------------------------------------------------------------


def _auth(payload: object, code: int = 0) -> Fake:
    return Fake(Completed(code, json.dumps(payload)))


def test_status_states(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mimem.llm.claude_code.shutil.which", lambda name: None)
    assert status(environ={}).state is State.NOT_INSTALLED

    out = status(binary="/bin/claude", runner=_auth({"loggedIn": False}), environ={})
    assert out.state is State.NOT_LOGGED_IN and "claude auth login" in out.fix

    out = status(
        binary="/bin/claude", runner=_auth({"loggedIn": True, "authMethod": "oauth"}), environ={}
    )
    assert out.state is State.CONFIGURED and out.ok

    garbage = Fake(Completed(1, "boom"))
    assert status(binary="/bin/claude", runner=garbage, environ={}).state is State.FAILED


def test_status_auth_check_runs_without_api_key() -> None:
    fake = _auth({"loggedIn": True})
    status(binary="/bin/claude", runner=fake, environ={"ANTHROPIC_API_KEY": "k"})
    argv, _, env = fake.calls[0]
    assert argv[1:] == ["auth", "status", "--json"] and "ANTHROPIC_API_KEY" not in env


def test_oauth_token_counts_as_configured_without_asking() -> None:
    fake = Fake()
    out = status(binary="/bin/claude", runner=fake, environ={"CLAUDE_CODE_OAUTH_TOKEN": "t"})
    assert out.state is State.CONFIGURED and "CLAUDE_CODE_OAUTH_TOKEN" in out.detail
    assert fake.calls == []


def test_live_probe_reports_login_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    from mimem.llm.reach import Check

    fake = Fake(
        Completed(1, _envelope(is_error=True, result="API Error: 401 Invalid bearer token"))
    )
    monkeypatch.setattr(
        "mimem.llm.claude_code.run_subprocess",
        lambda *a: fake(*a),  # type: ignore[no-untyped-call]
    )
    monkeypatch.setattr("mimem.llm.claude_code.shutil.which", lambda name: "/bin/claude")
    monkeypatch.setattr(
        "mimem.llm.claude_code.ClaudeCodeClient.__init__",
        lambda self, model=None, environ=None: _init(self, model, fake),
    )
    check = Check("text generation", "claude-code", State.CONFIGURED, "")
    out = probe(check)
    assert out.state is State.NOT_LOGGED_IN and "bearer" in out.detail.lower()


def _init(self: ClaudeCodeClient, model: str | None, fake: Fake) -> None:
    self.model, self.binary, self.timeout = model, "/bin/claude", 5.0
    self._runner, self._environ, self.schema_retries, self._fatal = fake, {}, 0, None


def test_survey_has_a_claude_code_row() -> None:
    from mimem.llm.reach import survey

    assert any(c.name == "claude-code" for c in survey())


# -- budget and manifest -----------------------------------------------------------------------


def test_budget_is_a_call_count() -> None:
    fake = Fake(Completed(0, _envelope(structured_output={"answer": "x"})))
    client = _client(fake)
    assert budget_unit(client) == "calls"
    assert budget_unit(Cached(inner=client, directory=Path())) == "calls"
    ledger = Ledger(cap=2, unit="calls")
    ledger.check(ledger.upcoming(_request()))
    ledger.record(client.complete(_request()), "gloss")
    ledger.check(1)  # 1 used + 1 upcoming = 2, allowed
    ledger.calls = 2
    from mimem.llm.cost import BudgetExceededError

    with pytest.raises(BudgetExceededError, match="call"):
        ledger.check(1)
    assert ledger.by_task["gloss"]["calls"] == 1


def test_provider_is_constructible_by_name() -> None:
    assert isinstance(make_live_client("claude-code", "sonnet"), ClaudeCodeClient)


def test_elaboration_records_per_task_stats(tmp_path: Path) -> None:
    from mimem.render.artefacts import _elaboration_manifest

    class Report:
        ledger = Ledger(cap=3, unit="calls")

    Report.ledger.record(
        _client(Fake(Completed(0, _envelope(structured_output={"answer": "x"})))).complete(
            _request()
        ),
        "gloss",
    )
    cost = _elaboration_manifest(Report())["cost"]
    assert cost["unit"] == "calls" and cost["by_task"]["gloss"]["calls"] == 1
    assert "seconds" in cost["by_task"]["gloss"] and "schema_retries" in cost["by_task"]["gloss"]


def test_budget_counts_calls_through_elaborate(sample_doc: object, study: object) -> None:
    """End to end: with a calls-unit provider, ``budget=2`` stops after two calls, not dollars."""
    from worked_example import ANSWERS  # type: ignore[import-not-found]

    from mimem.concepts import build as build_registry
    from mimem.config import Listener
    from mimem.elaborate import elaborate
    from mimem.llm import ScriptedClient
    from mimem.llm.cost import BudgetExceededError

    class SubscriptionLike(ScriptedClient):
        budget_unit = "calls"

        def complete(self, request: Request):  # type: ignore[no-untyped-def]
            response = super().complete(request)
            response.source = "live"
            response.seconds = 1.5
            return response

    client = SubscriptionLike(dict(ANSWERS))  # type: ignore[arg-type]
    registry = build_registry(sample_doc, Listener())  # type: ignore[arg-type]
    with pytest.raises(BudgetExceededError, match="call"):
        elaborate(sample_doc, registry, study, Listener(), client, budget=2)  # type: ignore[arg-type]
    assert len(client.calls) == 2
