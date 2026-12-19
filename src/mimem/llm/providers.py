"""Building a live client from a provider name, for the CLI and the web app alike.

This lived in ``cli.py`` as a private function, which left anything else that wanted "the client
for ``--provider X``" to copy it. It is public now so the two front ends cannot drift apart about
what a provider name means.
"""

from __future__ import annotations

from collections.abc import Mapping

from mimem.llm.client import DEFAULT_MODEL, AnthropicClient, Client

#: What ``--provider`` takes. Names, not implementations: ``openai`` and ``local`` are the same
#: adapter with different defaults, because a hosted server and one on your laptop differ by a
#: base URL; ``claude-code`` runs the Claude Code CLI on the user's subscription.
PROVIDERS = ("anthropic", "openai", "local", "claude-code")


class ProviderError(RuntimeError):
    """The provider name is unknown, or its prerequisite is not running. Message is user-facing."""


def make_live_client(
    provider: str,
    model: str | None = None,
    base_url: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> Client:
    """The transport that can cost money or plan usage, chosen explicitly.

    Raises :class:`ProviderError` for a bad name or a local server that is not listening.
    A missing ``claude`` binary is not raised here: it surfaces on the first call as
    :class:`~mimem.llm.claude_code.ClaudeNotInstalledError`, which stage 6 records as a
    degradation; use :func:`mimem.llm.claude_code.status` to check ahead of time.

    ``environ`` is what ``claude`` runs with instead of this process's environment, for a token
    the web app was given. The other providers read their own keys and ignore it.
    """
    if provider == "anthropic":
        return AnthropicClient(model=model or DEFAULT_MODEL)

    if provider == "claude-code":
        from mimem.llm.claude_code import ClaudeCodeClient

        return ClaudeCodeClient(model=model, environ=environ)

    from mimem.llm.openai import LOCAL_BASE_URLS, OpenAICompatibleClient

    if provider == "openai":
        client = OpenAICompatibleClient(model=model or "gpt-4o-mini")
        if base_url:
            client.base_url = base_url.rstrip("/")
        return client

    if provider == "local":
        from mimem.llm.reach import port_open

        # Find the server the user has already started rather than asking them which one it
        # is: `mimem doctor` reports the same set, so the two agree about what "local" means.
        url = base_url or next((u for u in LOCAL_BASE_URLS.values() if port_open(u)), None)
        if url is None:
            raise ProviderError(
                "no local model server is listening. Start one (`ollama serve`), or pass "
                "--base-url. `mimem doctor` lists the ports that were checked."
            )
        return OpenAICompatibleClient(base_url=str(url), model=model or "llama3.2")

    raise ProviderError(f"unknown provider {provider!r}; available: {', '.join(PROVIDERS)}")
