from __future__ import annotations

from dataclasses import dataclass

import pytest


@dataclass
class _ExecuteResult:
    output: str = ""
    exit_code: int = 0
    truncated: bool = False


class _FakeSandboxBackend:
    def __init__(self, *, sandbox_id: str = "sandbox-123") -> None:
        self.id = sandbox_id
        self.commands: list[str] = []
        self._responses: list[_ExecuteResult] = []

    def queue_response(self, response: _ExecuteResult) -> None:
        self._responses.append(response)

    def execute(self, command: str, *, timeout: int | None = None) -> _ExecuteResult:
        del timeout
        self.commands.append(command)
        if self._responses:
            return self._responses.pop(0)
        return _ExecuteResult()


def test_agent_sandbox_bootstrap_loads_token_into_in_memory_credential_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Token must never be written to a plain-text file on disk.

    The new flow loads the GitHub App installation token into ``git
    credential-cache--daemon`` (in-process memory only, served via a unix
    socket on demand). The wrapper for ``gh`` reads from the same cache so
    ``gh`` never persists the token to ``~/.config/gh/hosts.yml`` either.
    """
    monkeypatch.setenv("SANDBOX_TYPE", "agent_sandbox")
    backend = _FakeSandboxBackend()

    from agent.utils.sandbox_github_auth import configure_github_network_access

    configure_github_network_access(backend, "ghs_install")

    commands = backend.commands
    # Configures the in-memory credential cache, not the on-disk store.
    assert any("credential.helper" in cmd and "cache --timeout=" in cmd for cmd in commands)
    assert not any("credential.helper store" in cmd for cmd in commands)
    # Token gets fed via stdin into `git credential approve`; nothing writes
    # to ``~/.git-credentials``.
    assert any("git credential approve" in cmd for cmd in commands)
    assert not any('> "$HOME/.git-credentials"' in cmd for cmd in commands)
    # Any pre-existing on-disk credentials are explicitly cleared so an
    # earlier run on the same sandbox can't leave the token behind.
    assert any("rm -f " in cmd and ".git-credentials" in cmd for cmd in commands)
    # gh-secure wrapper installed so ``gh`` can fetch credentials from the
    # cache without writing to ``~/.config/gh/hosts.yml``.
    assert any("/usr/local/bin/gh-secure" in cmd for cmd in commands)
    assert not any("export " in cmd for cmd in commands)


def test_agent_sandbox_bootstrap_raises_runtime_error_with_command_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SANDBOX_TYPE", "agent_sandbox")
    backend = _FakeSandboxBackend()
    backend.queue_response(_ExecuteResult())
    backend.queue_response(_ExecuteResult(output="permission denied", exit_code=1))

    from agent.utils.sandbox_github_auth import configure_github_network_access

    with pytest.raises(RuntimeError, match="permission denied"):
        configure_github_network_access(backend, "ghs_install")
