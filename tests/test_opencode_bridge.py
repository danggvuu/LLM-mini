import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.llm import opencode_bridge as bridge
from src.llm.llm_client import LLMEngine


@pytest.fixture
def cli(monkeypatch):
    monkeypatch.setattr(bridge, "find_opencode", lambda: "/fake/opencode")
    monkeypatch.setattr(bridge.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="opencode v2.3.0"))
    state = {"events": [
        {"type": "text", "part": {"text": "Answer [Source 1]"}},
        {"type": "step_finish", "part": {"reason": "stop"}},
    ], "returncode": 0, "calls": []}

    class Process:
        pid = 12345

        def __init__(self, command, **kwargs):
            self.returncode = state["returncode"]
            config = json.loads((Path(kwargs["cwd"]) / "opencode.json").read_text())
            state["calls"].append({"command": command, "kwargs": kwargs, "config": config})

        def communicate(self, input=None, timeout=None):
            state["input"] = input
            if state.get("timeout") and not state.get("stopped"):
                raise subprocess.TimeoutExpired("opencode", timeout)
            return "\n".join(json.dumps(event) for event in state["events"]), "private-key internal logs"

        def poll(self):
            return self.returncode

    monkeypatch.setattr(bridge.subprocess, "Popen", Process)
    return state


def generate(**kwargs):
    return "".join(bridge.generate_opencode(
        kwargs.pop("prompt", "Question and source material"), "System instructions", "test-model", "private-key",
        kwargs.pop("base_url", "https://gateway.test/v1"), **kwargs,
    ))


def test_cli_uses_private_workspace_stdin_and_denied_tools(cli, monkeypatch):
    monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", '{"permissions":"allow"}')
    assert generate() == "Answer [Source 1]"
    call = cli["calls"][0]
    assert "--standalone" in call["command"]
    assert "--archived" in call["command"]
    assert "private-key" not in " ".join(call["command"])
    assert "Question" not in " ".join(call["command"])
    assert cli["input"] == "Question and source material"
    assert call["kwargs"]["env"]["NOTEBOOKLM_BRIDGE_API_KEY"] == "private-key"
    assert "OPENCODE_CONFIG_CONTENT" not in call["kwargs"]["env"]
    assert "private-key" not in json.dumps(call["config"])
    assert call["config"]["agents"]["notebooklm"]["permissions"] == [{"action": "*", "resource": "*", "effect": "deny"}]
    assert {"action": "tool.use", "resource": "*", "effect": "deny"} in call["config"]["policies"]
    assert call["config"]["providers"]["notebooklm"]["models"]["selected"]["modelID"] == "test-model"
    assert not Path(call["kwargs"]["cwd"]).exists()


@pytest.mark.parametrize("suffix", ["", "/", "/responses", "/chat/completions"])
def test_cli_provider_uses_responses_package_and_normalized_base(cli, suffix):
    generate(base_url=f"https://gateway.test/prefix/v1{suffix}")
    provider = cli["calls"][0]["config"]["providers"]["notebooklm"]
    assert provider["package"] == "@opencode/ai/providers/openai-compatible/responses"
    assert provider["settings"]["baseURL"] == "https://gateway.test/prefix/v1"


@pytest.mark.parametrize("url", ["", "file:///tmp/private", "https://user:private-key@gateway.test", "https://gateway.test/v1?key=private-key", "https://gateway.test/v1/models"])
def test_invalid_endpoints_fail_without_starting_cli(cli, url):
    with pytest.raises(RuntimeError) as error:
        generate(base_url=url)
    assert "private-key" not in str(error.value)
    assert cli["calls"] == []


def test_missing_cli_has_installation_message(cli, monkeypatch):
    monkeypatch.setattr(bridge, "find_opencode", lambda: None)
    with pytest.raises(RuntimeError, match="PATH"):
        generate()


def test_old_cli_is_rejected_before_loading_unsupported_security_rules(cli, monkeypatch):
    monkeypatch.setattr(bridge.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="1.2.3"))
    with pytest.raises(RuntimeError, match="2.3"):
        generate()
    assert cli["calls"] == []


@pytest.mark.parametrize("output,returncode,supported,version", [
    ("opencode v2.3.0", 0, True, "2.3.0"),
    ("2.12.1", 0, True, "2.12.1"),
    ("2.2.9", 0, False, "2.2.9"),
    ("3.0.0", 0, False, "3.0.0"),
    ("opencode v2.3.0", 1, False, "2.3.0"),
    ("private-key diagnostic output", 0, False, None),
])
def test_cli_status_reports_only_version_metadata(cli, monkeypatch, output, returncode, supported, version):
    monkeypatch.setattr(bridge.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=returncode, stdout=output))
    status = bridge.get_opencode_status()
    assert status["installed"] is True
    assert status["supported"] is supported
    assert status["version"] == version
    assert "private-key" not in json.dumps(status)
    assert cli["calls"] == []


def test_missing_cli_status_has_actionable_message_without_running_process(cli, monkeypatch):
    monkeypatch.setattr(bridge, "find_opencode", lambda: None)
    status = bridge.get_opencode_status()
    assert status["installed"] is False and status["supported"] is False
    assert "RAG_OPENCODE_BIN" in status["message"]
    assert cli["calls"] == []


def test_windows_npm_shim_is_quoted_and_uses_cmd_explicitly(monkeypatch):
    monkeypatch.setattr(bridge, "_IS_WINDOWS", True)
    monkeypatch.setenv("COMSPEC", r"C:\Windows\System32\cmd.exe")
    executable = r"C:\Users\Some User\AppData\Roaming\npm\opencode.cmd"
    command = bridge._cli_command(executable, "--standalone", "run", "--title", "NotebookLM request")
    assert command == f'"C:\\Windows\\System32\\cmd.exe" /d /s /c ""{executable}" "--standalone" "run" "--title" "NotebookLM request""'
    native_executable = r"C:\Program Files\OpenCode\opencode.exe"
    assert bridge._cli_command(native_executable, "--version") == [native_executable, "--version"]


@pytest.mark.parametrize("path", ['C:/user%NAME%/opencode.cmd', 'C:/user"/opencode.cmd'])
def test_windows_shim_does_not_expand_path_expressions(monkeypatch, path):
    monkeypatch.setattr(bridge, "_IS_WINDOWS", True)
    with pytest.raises(RuntimeError, match="RAG_OPENCODE_BIN"):
        bridge._cli_command(path, "--version")


def test_opencode_binary_can_be_configured_from_dotenv_settings(monkeypatch):
    monkeypatch.delenv("RAG_OPENCODE_BIN", raising=False)
    monkeypatch.setattr(bridge.settings, "opencode_bin", "/custom path/opencode")
    monkeypatch.setattr(bridge.shutil, "which", lambda name: name if name == "/custom path/opencode" else None)
    assert bridge.find_opencode() == "/custom path/opencode"


@pytest.mark.parametrize("events", [
    [],
    [{"type": "text", "part": {"text": "Partial answer"}}],
    [{"type": "text", "part": {"text": "Partial answer"}}, {"type": "error", "message": "private-key"}],
    [{"type": "text", "part": {"text": "Partial answer"}}, {"type": "step_finish", "part": {"reason": "length"}}],
    [{"type": "reasoning", "part": {"text": "Internal reasoning"}}, {"type": "step_finish", "part": {"reason": "stop"}}],
])
def test_incomplete_or_error_output_never_becomes_an_answer(cli, events):
    cli["events"] = events
    with pytest.raises(RuntimeError) as error:
        generate()
    assert "private-key" not in str(error.value)


def test_nonzero_exit_does_not_expose_stderr_or_return_partial_answer(cli):
    cli["returncode"] = 1
    with pytest.raises(RuntimeError) as error:
        generate()
    assert "private-key" not in str(error.value)


def test_timeout_stops_cli_and_cleans_workspace(cli, monkeypatch):
    cli["timeout"] = True
    monkeypatch.setattr(bridge, "_stop_process", lambda process: cli.update(stopped=True))
    with pytest.raises(RuntimeError, match="thời gian"):
        generate(timeout=1)
    assert cli["stopped"] is True
    assert not Path(cli["calls"][0]["kwargs"]["cwd"]).exists()


def test_llm_engine_routes_opencode_through_adapter(cli, monkeypatch):
    monkeypatch.setattr(LLMEngine, "_init_llama_cpp_lazy", lambda self: None)
    result = LLMEngine.test_connection("opencode", "test-model", "private-key", "https://gateway.test/v1")
    assert result["success"] is True
    assert result["reply"] == "Answer [Source 1]"


@pytest.mark.parametrize("blocked", [False, True])
def test_real_opencode_cli_with_local_responses_provider(monkeypatch, blocked, tmp_path):
    """Verify the installed CLI contract without a key or external model call."""
    import copy
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    if not bridge.find_opencode():
        pytest.skip("OpenCode CLI is not installed")
    calls = []
    outputs = []
    sentinel = tmp_path / "quoted source.txt"
    sentinel.write_text("LOCAL_FILE_MUST_NOT_BE_INCLUDED", encoding="utf-8")
    real_popen = subprocess.Popen

    def capture_popen(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        communicate = process.communicate

        def capture(*args, **kwargs):
            result = communicate(*args, **kwargs)
            outputs.append(result)
            return result

        process.communicate = capture
        return process

    monkeypatch.setattr(bridge.subprocess, "Popen", capture_popen)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"object":"list","data":[{"id":"test-model","object":"model"}]}')

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            calls.append((self.path, body))
            assert self.headers.get("Authorization") == "Bearer test-key"
            if blocked:
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":{"code":"client_not_allowed","message":"Only coding clients allowed"}}')
                return
            response = {
                "id": "resp_test", "object": "response", "created_at": 1, "model": "test-model",
                "status": "in_progress", "output": [],
            }
            message = {"id": "msg_test", "type": "message", "role": "assistant", "status": "in_progress", "content": []}
            part = {"type": "output_text", "text": "", "annotations": [], "logprobs": []}
            events = [
                {"type": "response.created", "response": copy.deepcopy(response)},
                {"type": "response.output_item.added", "output_index": 0, "item": copy.deepcopy(message)},
                {"type": "response.content_part.added", "item_id": "msg_test", "output_index": 0, "content_index": 0, "part": copy.deepcopy(part)},
                {"type": "response.output_text.delta", "item_id": "msg_test", "output_index": 0, "content_index": 0, "delta": "Bridge OK"},
            ]
            part["text"] = "Bridge OK"
            message.update(status="completed", content=[part])
            response.update(status="completed", output=[message], usage={"input_tokens": 1, "output_tokens": 2, "total_tokens": 3})
            events.extend([
                {"type": "response.output_text.done", "item_id": "msg_test", "output_index": 0, "content_index": 0, "text": "Bridge OK"},
                {"type": "response.output_item.done", "output_index": 0, "item": message},
                {"type": "response.completed", "response": response},
            ])
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for index, event in enumerate(events):
                event["sequence_number"] = index
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
            self.wfile.flush()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        def run():
            return "".join(bridge.generate_opencode(
                f"Reply with Bridge OK. Quoted source reference: @{sentinel}", "Return only the answer, without tools.", "test-model", "test-key",
                f"http://127.0.0.1:{server.server_port}/v1", timeout=30,
            ))
        if blocked:
            with pytest.raises(RuntimeError, match="client_not_allowed"):
                run()
        else:
            assert run() == "Bridge OK"
        assert len(calls) == 1 and calls[0][0] == "/v1/responses"
        assert calls[-1][1]["model"] == "test-model"
        assert not calls[-1][1].get("tools")
        assert calls[-1][1].get("tool_choice") == "none"
        assert "LOCAL_FILE_MUST_NOT_BE_INCLUDED" not in json.dumps(calls[-1][1])
        assert "CRITICAL - MAXIMUM STEPS" not in json.dumps(calls[-1][1])
        assert str(Path.cwd()) not in calls[-1][1].get("instructions", "")
    except Exception:
        pytest.fail(f"Native CLI bridge failed. Local provider requests={calls!r}; CLI output={outputs!r}", pytrace=True)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
