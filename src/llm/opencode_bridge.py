"""Run the actual OpenCode CLI with a private, tool-free agent."""

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from src.utils.config import settings

_IS_WINDOWS = os.name == "nt"


def find_opencode():
    configured = os.environ.get("RAG_OPENCODE_BIN") or settings.opencode_bin
    executable = shutil.which(configured or "opencode")
    if executable or configured:
        return executable
    names = (".opencode/bin/opencode", ".local/bin/opencode")
    if _IS_WINDOWS:
        names = (".opencode/bin/opencode.exe", ".bun/bin/opencode.exe", "scoop/shims/opencode.exe")
    candidates = [Path.home() / name for name in names]
    if _IS_WINDOWS and os.environ.get("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"]) / "npm" / "opencode.cmd")
    for candidate in candidates:
        executable = shutil.which(str(candidate))
        if executable:
            return executable
    return None


def _cli_command(executable, *arguments):
    if not _IS_WINDOWS or Path(executable).suffix.lower() not in (".cmd", ".bat"):
        return [executable, *arguments]
    # npm installs a cmd shim on Windows. Invoke it explicitly; prompt and key
    # always travel through stdin/environment, never through this shell string.
    if any(any(char in value for char in ('"', '%', '\r', '\n')) for value in (executable, *arguments)):
        raise RuntimeError("Đường dẫn OpenCode CLI không được chứa dấu nháy kép, dấu % hoặc xuống dòng. Dùng RAG_OPENCODE_BIN trỏ tới opencode.exe.")
    command_processor = os.environ.get("COMSPEC") or str(Path(os.environ.get("SystemRoot", "C:\\Windows")) / "System32" / "cmd.exe")
    quoted_arguments = " ".join(f'"{argument}"' for argument in arguments)
    return f'"{command_processor}" /d /s /c ""{executable}" {quoted_arguments}"'


def get_opencode_status():
    """Check CLI discovery/version without making a model request or reading keys."""
    executable = find_opencode()
    result = {"installed": bool(executable), "supported": False, "version": None}
    if not executable:
        return {**result, "message": "Chưa tìm thấy OpenCode CLI. Cài trên máy chạy backend, thêm vào PATH hoặc đặt RAG_OPENCODE_BIN trong .env, rồi khởi động lại ứng dụng."}
    try:
        version = subprocess.run(_cli_command(executable, "--version"), capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        return {**result, "message": "Không chạy được OpenCode CLI. Kiểm tra PATH hoặc RAG_OPENCODE_BIN trên máy chạy backend."}
    match = re.search(r"\bv?(\d+)\.(\d+)\.(\d+)", version.stdout)
    if match:
        result["version"] = ".".join(match.groups())
    result["supported"] = bool(not version.returncode and match and int(match[1]) == 2 and int(match[2]) >= 3)
    result["message"] = (
        f"Đã tìm thấy OpenCode CLI {result['version']}. Dùng nút Kiểm tra OpenCode CLI để xác nhận key và model."
        if result["supported"] else "Adapter cần OpenCode CLI 2.3 trở lên thuộc nhánh 2.x. Kiểm tra phiên bản bằng opencode --version."
    )
    return result


def _stop_process(process):
    if os.name == "nt":
        if process.poll() is None:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True, timeout=10, check=False,
                )
            finally:
                if process.poll() is None:
                    process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def generate_opencode(prompt, system_prompt, model_name, api_key, base_url, timeout=300):
    model_name = (model_name or "").strip()
    if not model_name or len(model_name) > 200 or any(ord(char) < 32 for char in model_name):
        raise RuntimeError("Nhập Model ID hợp lệ cho OpenCode CLI, ví dụ gpt-6.1-sol.")
    try:
        url = urlsplit((base_url or "").strip().rstrip("/"))
    except ValueError:
        raise RuntimeError("Base URL của OpenCode CLI không hợp lệ.") from None
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise RuntimeError("OpenCode CLI cần Base URL HTTP(S) của nhà cung cấp, không chứa key hay query string.")
    path = url.path.rstrip("/")
    for suffix in ("/responses", "/chat/completions"):
        if path.endswith(suffix):
            path = path[:-len(suffix)]
            break
    if path.endswith("/models"):
        raise RuntimeError("Base URL không được kết thúc bằng /models. Dùng địa chỉ API gốc, thường kết thúc bằng /v1.")
    endpoint = urlunsplit((url.scheme, url.netloc, path, "", ""))
    status = get_opencode_status()
    if not status["supported"]:
        raise RuntimeError(status["message"])
    executable = find_opencode()

    with tempfile.TemporaryDirectory(prefix="notebooklm-opencode-") as directory:
        root = Path(directory)
        workspace = root / "workspace"
        workspace.mkdir()
        environment = {key: value for key, value in os.environ.items() if not key.startswith("OPENCODE_")}
        for name in ("CONFIG", "DATA", "STATE", "CACHE"):
            location = root / name.lower()
            location.mkdir()
            environment[f"XDG_{name}_HOME"] = str(location)
        environment.update(
            OPENCODE_DB=str(root / "session.sqlite"),
            NOTEBOOKLM_BRIDGE_API_KEY=api_key or "",
            NO_COLOR="1",
            PWD=str(workspace),
        )
        config = {
            "$schema": "https://opencode.ai/config.json",
            "model": "notebooklm/selected",
            "default_agent": "notebooklm",
            "update": "disable",
            "snapshots": False,
            "permissions": [{"action": "*", "resource": "*", "effect": "deny"}],
            "policies": [
                {"action": action, "resource": "*", "effect": "deny"}
                for action in ("tool.use", "mcp.use", "skill.use", "plugin.use", "websearch.use")
            ] + [
                {"action": "provider.use", "resource": "*", "effect": "deny"},
                {"action": "provider.use", "resource": "notebooklm", "effect": "allow"},
            ],
            "agents": {"notebooklm": {
                "mode": "primary", "description": "Answer supplied NotebookLM source material without tools",
                "system": system_prompt or "Answer the user's question using only the supplied context. Do not use tools.",
                "steps": 2,
                "permissions": [{"action": "*", "resource": "*", "effect": "deny"}],
            }},
            "providers": {"notebooklm": {
                "name": "NotebookLM endpoint",
                "env": ["NOTEBOOKLM_BRIDGE_API_KEY"],
                "package": "@opencode/ai/providers/openai-compatible/responses",
                "settings": {"baseURL": endpoint, "apiKey": "{env:NOTEBOOKLM_BRIDGE_API_KEY}", "timeout": timeout * 1000},
                "body": {"store": False, "tools": [], "tool_choice": "none"},
                "models": {"selected": {
                    "modelID": model_name, "name": model_name,
                    "capabilities": {"tools": False, "input": ["text"], "output": ["text"]},
                }},
            }},
        }
        config_dir = root / "config" / "opencode"
        config_dir.mkdir()
        for destination in (config_dir / "opencode.json", workspace / "opencode.json"):
            destination.write_text(json.dumps(config), encoding="utf-8")
        command = _cli_command(executable, "--standalone", "run", "--format", "json", "--agent", "notebooklm", "--model", "notebooklm/selected", "--title", "NotebookLM request", "--archived")
        try:
            process = subprocess.Popen(
                command, cwd=str(workspace), env=environment,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", start_new_session=os.name != "nt",
            )
        except OSError:
            raise RuntimeError("Không thể khởi chạy OpenCode CLI. Kiểm tra PATH và quyền thực thi.") from None
        try:
            output, _ = process.communicate(input=prompt, timeout=timeout)
        except subprocess.TimeoutExpired:
            _stop_process(process)
            process.communicate()
            raise RuntimeError("OpenCode CLI hết thời gian chờ. Không có phản hồi hoàn tất để lưu.") from None
        except BaseException:
            _stop_process(process)
            process.communicate()
            raise
        texts = []
        completed = False
        for line in output.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "error":
                error = event.get("error") or {}
                if not isinstance(error, dict):
                    error = {}
                try:
                    details = json.loads((error.get("response") or {}).get("body") or "{}")
                    provider_error = details.get("error") or {}
                except (ValueError, AttributeError, TypeError):
                    provider_error = {}
                if isinstance(provider_error, dict) and provider_error.get("code") == "client_not_allowed":
                    raise RuntimeError("Nhà cung cấp vẫn từ chối OpenCode CLI (403, client_not_allowed). Cần được nhà cung cấp cấp quyền cho cách tích hợp này.")
                if error.get("status") in (401, 403):
                    raise RuntimeError(f"OpenCode CLI bị nhà cung cấp từ chối ({error['status']}). Kiểm tra API key và quyền truy cập của tài khoản.")
                raise RuntimeError("OpenCode CLI báo lỗi khi gọi model. Kiểm tra key, endpoint, Model ID hoặc quyền sử dụng client tại nhà cung cấp.")
            if event.get("type") == "text":
                text = (event.get("part") or {}).get("text")
                if isinstance(text, str) and text:
                    texts.append(text)
            if event.get("type") == "step_finish":
                reason = (event.get("part") or {}).get("reason")
                if reason in ("stop", "end_turn"):
                    completed = True
        if process.returncode:
            raise RuntimeError(f"OpenCode CLI kết thúc với mã lỗi {process.returncode}. Kiểm tra model, endpoint và quyền truy cập của nhà cung cấp trong ứng dụng.")
        if not completed or not texts:
            raise RuntimeError("OpenCode CLI chưa trả về câu trả lời văn bản hoàn tất. Kiểm tra cấu hình hoặc phiên bản CLI.")
        yield "".join(texts)
