from agent.utils.model import make_model, provider_model_kwargs


def test_make_model_openrouter_builds_chatopenrouter(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-key")
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)

    from langchain_openrouter import ChatOpenRouter

    model = make_model("openrouter:z-ai/glm-5.2", max_tokens=16_000)
    assert isinstance(model, ChatOpenRouter)
    assert model.model_name == "z-ai/glm-5.2"


def test_make_model_openrouter_respects_base_url(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-key")
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://proxy.test/api/v1")

    model = make_model("openrouter:z-ai/glm-5.2")
    assert "proxy.test/api/v1" in str(model.openrouter_api_base)


def test_make_model_openai_still_uses_responses_ws(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai")
    model = make_model("openai:gpt-5.5", max_tokens=16_000)
    # The existing OpenAI path is unchanged: Responses WebSocket base + responses API.
    assert "api.openai.com" in str(getattr(model, "openai_api_base", ""))


def test_provider_model_kwargs_openrouter_is_minimal() -> None:
    kwargs = provider_model_kwargs("openrouter:z-ai/glm-5.2", "high", max_tokens=16_000)
    assert kwargs == {"max_tokens": 16_000}
