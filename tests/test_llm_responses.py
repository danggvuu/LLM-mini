import json

import pytest
import requests

from src.llm.llm_client import LLMEngine


class ProviderResponse:
    def __init__(self, events=(), status=200, body=None):
        self.status_code = status
        self.events = events
        self.body = body
        self.text = json.dumps(body) if body is not None else ""
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def json(self):
        return self.body

    def iter_lines(self):
        yield b": keepalive"
        for event in self.events:
            if isinstance(event, Exception):
                raise event
            if isinstance(event, bytes):
                yield event
            else:
                yield f"event: {event.get('type', 'message')}".encode()
                yield f"data: {json.dumps(event, ensure_ascii=False)}".encode()
            yield b""


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(LLMEngine, "_init_llama_cpp_lazy", lambda self: None)
    calls = []
    responses = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        assert responses, "Unexpected extra provider request"
        return responses.pop(0)

    monkeypatch.setattr("src.llm.llm_client.requests.post", post)
    return calls, responses


def completed(text="OK"):
    return {"type": "response.completed", "response": {
        "status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": text},
        ]}],
    }}


@pytest.mark.parametrize("base_url", ["https://gateway.test/v1/responses", " https://gateway.test/v1/responses/ "])
def test_explicit_responses_endpoint_streams_text_and_preserves_prompt(provider, base_url):
    calls, responses = provider
    response = ProviderResponse([
        {"type": "response.created", "response": {"status": "in_progress"}},
        {"type": "response.reasoning_summary_text.delta", "delta": "Do not expose reasoning"},
        {"type": "response.output_text.delta", "delta": "Xin "},
        {"type": "response.output_text.delta", "delta": "chào"},
        {"type": "response.output_text.done", "text": "Xin chào"},
        completed("Xin chào"),
    ])
    responses.append(response)
    result = list(LLMEngine().generate(
        "Question with [Source 1]", system_prompt="Use sources", provider="custom",
        model_name="test-model", base_url=base_url, api_key="test-only-key",
    ))
    assert result == ["Xin ", "chào"]
    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == "https://gateway.test/v1/responses"
    assert kwargs["json"] == {
        "model": "test-model", "instructions": "Use sources", "stream": True, "store": False,
        "input": [{"role": "user", "content": [{"type": "input_text", "text": "Question with [Source 1]"}]}],
    }
    assert kwargs["headers"]["Authorization"] == "Bearer test-only-key"
    assert kwargs["stream"] is True
    assert response.closed


@pytest.mark.parametrize("provider_name", ["custom", "openai"])
@pytest.mark.parametrize("suffix", ["", "/", "/chat/completions"])
def test_disabled_chat_completions_retries_responses_once_on_same_gateway(provider, provider_name, suffix):
    calls, responses = provider
    rejected = ProviderResponse(status=400, body={"error": {
        "code": "chat_completions_disabled", "message": "Use /v1/responses",
    }})
    responses.extend([rejected, ProviderResponse([
        {"type": "response.output_text.delta", "delta": "OK"}, completed(),
    ])])
    assert LLMEngine().generate_text(
        "Question", system_prompt="Instructions", provider=provider_name,
        model_name="test-model", base_url=f"https://gateway.test/prefix/v1{suffix}", api_key="test-only-key",
    ) == "OK"
    assert [url for url, _ in calls] == [
        "https://gateway.test/prefix/v1/chat/completions", "https://gateway.test/prefix/v1/responses",
    ]
    assert calls[0][1]["json"]["messages"] == [
        {"role": "system", "content": "Instructions"}, {"role": "user", "content": "Question"},
    ]
    assert calls[0][1]["headers"] == calls[1][1]["headers"]
    assert "messages" not in calls[1][1]["json"]
    assert rejected.closed


def test_chat_completions_existing_payload_and_stream_are_preserved(provider):
    calls, responses = provider
    responses.append(ProviderResponse([
        {"choices": [{"delta": {"role": "assistant"}}]},
        b'data:{"choices":[{"delta":{"content":"OK"}}]}',
        b"data: [DONE]",
    ]))
    assert LLMEngine().generate_text("Question", provider="openai", model_name="test-model") == "OK"
    assert len(calls) == 1
    assert calls[0][0] == "https://api.openai.com/v1/chat/completions"
    assert calls[0][1]["json"] == {
        "model": "test-model", "messages": [{"role": "user", "content": "Question"}], "stream": True,
    }


@pytest.mark.parametrize("status,body", [
    (401, {"error": {"code": "invalid_api_key", "message": "Invalid test-only-key"}}),
    (400, {"error": {"code": "model_not_found"}}),
    (404, {"error": {"code": "not_found"}}),
    (429, {"error": {"code": "rate_limit_exceeded"}}),
    (500, "upstream unavailable"),
])
def test_other_http_errors_are_not_retried_or_sent_to_another_provider(provider, status, body):
    calls, responses = provider
    responses.append(ProviderResponse(status=status, body=body))
    result = LLMEngine.test_connection(
        "custom", "test-model", api_key="test-only-key", base_url="https://gateway.test/v1",
    )
    assert result["success"] is False
    assert str(status) in result["message"]
    assert "test-only-key" not in result["message"]
    assert len(calls) == 1


def test_responses_http_error_does_not_retry_chat_or_another_responses_request(provider):
    calls, responses = provider
    responses.append(ProviderResponse(status=400, body={"error": {"code": "chat_completions_disabled"}}))
    assert LLMEngine.test_connection("custom", base_url="https://gateway.test/v1/responses")["success"] is False
    assert len(calls) == 1


@pytest.mark.parametrize("suffix", ["", "/responses"])
def test_client_restriction_explains_provider_policy_without_retrying(provider, suffix):
    calls, responses = provider
    rejected = ProviderResponse(status=403, body={"error": {
        "code": "client_not_allowed", "type": "permission_error", "message": "Blocked test-only-key",
    }})
    responses.append(rejected)
    result = LLMEngine.test_connection(
        "custom", "test-model", api_key="test-only-key", base_url=f"https://gateway.test/v1{suffix}",
    )
    assert result["success"] is False
    assert "403, client_not_allowed" in result["message"]
    assert "NotebookLM Mini" in result["message"]
    assert "Responses API" in result["message"]
    assert "test-only-key" not in result["message"]
    assert len(calls) == 1
    assert rejected.closed


def test_unrelated_permission_error_keeps_provider_details(provider):
    calls, responses = provider
    responses.append(ProviderResponse(status=403, body={"error": {"code": "model_access_denied"}}))
    result = LLMEngine.test_connection("custom", base_url="https://gateway.test/v1/responses")
    assert result["success"] is False
    assert "model_access_denied" in result["message"]
    assert "client_not_allowed" not in result["message"]
    assert len(calls) == 1


def test_responses_failure_after_fallback_stops_after_two_requests(provider):
    calls, responses = provider
    responses.extend([
        ProviderResponse(status=400, body={"error": {"code": "chat_completions_disabled"}}),
        ProviderResponse(status=401, body={"error": {"code": "invalid_api_key"}}),
    ])
    assert LLMEngine.test_connection("custom", base_url="https://gateway.test/v1")["success"] is False
    assert len(calls) == 2


def test_completed_response_without_deltas_uses_final_message_text(provider):
    _, responses = provider
    responses.append(ProviderResponse([completed()]))
    result = LLMEngine.test_connection("custom", base_url="https://gateway.test/v1/responses")
    assert result["success"] is True
    assert result["reply"] == "OK"


def test_responses_refusal_is_shown_without_duplicate_final_output(provider):
    _, responses = provider
    responses.append(ProviderResponse([
        {"type": "response.refusal.delta", "delta": "Cannot answer"}, completed("Cannot answer"),
    ]))
    assert LLMEngine().generate_text("Question", provider="custom", base_url="https://gateway.test/v1/responses") == "Cannot answer"


@pytest.mark.parametrize("failure", [
    {"type": "error", "message": "Provider failed: test-only-key"},
    {"type": "response.failed", "response": {"error": {"message": "Provider failed: test-only-key"}}},
    {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}},
    b"data: invalid-json",
    requests.exceptions.ReadTimeout("Timed out: test-only-key"),
    requests.exceptions.ConnectionError("Disconnected"),
])
def test_responses_failure_never_returns_partial_text_as_success(provider, failure):
    _, responses = provider
    events = [{"type": "response.output_text.delta", "delta": "Partial answer"}, failure]
    responses.extend([ProviderResponse(events), ProviderResponse(events)])
    kwargs = {"provider": "custom", "base_url": "https://gateway.test/v1/responses", "api_key": "test-only-key"}
    with pytest.raises(RuntimeError) as error:
        LLMEngine().generate_text("Question", **kwargs)
    assert "test-only-key" not in str(error.value)
    result = LLMEngine.test_connection(**kwargs)
    assert result["success"] is False
    assert "test-only-key" not in result["message"]


@pytest.mark.parametrize("ending", [[], [b"data: [DONE]"]])
def test_responses_eof_without_completed_is_an_error(provider, ending):
    _, responses = provider
    responses.append(ProviderResponse([{"type": "response.output_text.delta", "delta": "Partial"}, *ending]))
    result = LLMEngine.test_connection("custom", base_url="https://gateway.test/v1/responses")
    assert result["success"] is False


@pytest.mark.parametrize("events", [[], [completed("")]])
def test_empty_response_is_not_a_successful_connection(provider, events):
    _, responses = provider
    responses.append(ProviderResponse(events))
    assert LLMEngine.test_connection("custom", base_url="https://gateway.test/v1/responses")["success"] is False


def test_empty_chat_completions_is_not_a_successful_connection(provider):
    _, responses = provider
    responses.append(ProviderResponse([b"data: [DONE]"]))
    assert LLMEngine.test_connection("custom", base_url="https://gateway.test/v1")["success"] is False
