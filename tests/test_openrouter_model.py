import pytest

from agent.utils.model import make_model, provider_model_kwargs


def test_make_model_openrouter_builds_chatopenrouter(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-key")
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)

    from langchain_openrouter import ChatOpenRouter

    model = make_model("openrouter:deepseek/deepseek-v4.1-flash", max_tokens=16_000)
    assert isinstance(model, ChatOpenRouter)
    assert model.model_name == "deepseek/deepseek-v4.1-flash"


def test_make_model_openrouter_respects_base_url(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-key")
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://proxy.test/api/v1")

    model = make_model("openrouter:deepseek/deepseek-v4.1-flash")
    assert "proxy.test/api/v1" in str(model.openrouter_api_base)


def test_make_model_openai_still_uses_responses_ws(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai")
    model = make_model("openai:gpt-5.5", max_tokens=16_000)
    # The existing OpenAI path is unchanged: Responses WebSocket base + responses API.
    assert "api.openai.com" in str(getattr(model, "openai_api_base", ""))


def test_provider_model_kwargs_openrouter_is_minimal() -> None:
    kwargs = provider_model_kwargs(
        "openrouter:deepseek/deepseek-v4.1-flash", "high", max_tokens=16_000
    )
    assert kwargs == {"max_tokens": 16_000}


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("streaming", [False, True])
def test_coding_model_does_not_retry_provider_failures(
    monkeypatch, asynchronous, streaming
):
    import asyncio

    import httpx
    from openrouter.errors import ServiceUnavailableResponseError

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://coding.test/api/v1")
    requests = []

    def unavailable(request):
        requests.append(request)
        assert len(requests) == 1, "coding SDK repeated an unaccounted request"
        assert request.url.host == "coding.test"
        import json

        payload = json.loads(request.content)
        assert payload["provider"]["allow_fallbacks"] is False
        assert payload["provider"]["require_parameters"] is True
        assert payload["model"] == "deepseek/deepseek-v4.1-flash"
        assert "models" not in payload
        return httpx.Response(
            503,
            json={"error": {"message": "fixture unavailable", "code": 503}},
            request=request,
        )

    def send(self, request, **kwargs):
        return unavailable(request)

    async def send_async(self, request, **kwargs):
        return unavailable(request)

    monkeypatch.setattr(httpx.Client, "send", send)
    monkeypatch.setattr(httpx.AsyncClient, "send", send_async)
    model = make_model("openrouter:deepseek/deepseek-v4.1-flash")

    async def invoke():
        if streaming:
            async for _ in model.astream("fixture"):
                pytest.fail("failed request returned output")
        else:
            await model.ainvoke("fixture")

    with pytest.raises(ServiceUnavailableResponseError):
        if asynchronous:
            asyncio.run(invoke())
        elif streaming:
            list(model.stream("fixture"))
        else:
            model.invoke("fixture")
    assert len(requests) == 1
