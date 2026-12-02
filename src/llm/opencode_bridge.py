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


def find_opencode():
    configured = os.environ.get("RAG_OPENCODE_BIN")
    executable = shutil.which(configured or "opencode")
    if executable or configured:
        return executable
    for name in (".opencode/bin/opencode", ".local/bin/opencode"):
        candidate = Path.home() / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _stop_process(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True, timeout=10, check=False,
        )
    else:
        os.killpg(process.pid, signal.SIGKILL)


def generate_opencode(prompt, system_prompt, model_name, api_key, base_url, timeout=300):
    executable = find_opencode()
    if not executable:
        raise RuntimeError("Chưa tìm thấy OpenCode CLI. Cài OpenCode 2.3 trở lên trên máy chạy backend và thêm vào PATH, hoặc đặt RAG_OPENCODE_BIN.")
    model_name = (model_name or "").strip()
    if not model_name or len(model_name) > 200 or any(ord(char) < 32 for char in model_name):
        raise RuntimeError("Nhập Model ID hợp lệ cho OpenCode CLI, ví dụ gpt-6.1-sol.")
    url = urlsplit((base_url or "").strip().rstrip("/"))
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
    try:
        version = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("Không chạy được OpenCode CLI. Kiểm tra bản cài trên máy chạy backend.") from None
    match = re.search(r"\bv?(\d+)\.(\d+)\.(\d+)", version.stdout)
    if version.returncode or not match or int(match[1]) != 2 or int(match[2]) < 3:
        raise RuntimeError("Adapter này cần OpenCode CLI phiên bản 2.3 trở lên thuộc nhánh 2.x để áp dụng đúng cấu hình và quyền công cụ.")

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
                "body": {"store": False, "tool_choice": "none"},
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
        command = [executable, "--standalone", "run", "--format", "json", "--agent", "notebooklm", "--model", "notebooklm/selected", "--title", "NotebookLM request", "--archived"]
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
        if process.returncode:
            raise RuntimeError(f"OpenCode CLI kết thúc với mã lỗi {process.returncode}. Kiểm tra model, endpoint và quyền truy cập của nhà cung cấp trong ứng dụng.")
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
                raise RuntimeError("OpenCode CLI báo lỗi khi gọi model. Kiểm tra key, endpoint, Model ID hoặc quyền sử dụng client tại nhà cung cấp.")
            if event.get("type") == "text":
                text = (event.get("part") or {}).get("text")
                if isinstance(text, str) and text:
                    texts.append(text)
            if event.get("type") == "step_finish":
                reason = (event.get("part") or {}).get("reason")
                if reason in ("stop", "end_turn"):
                    completed = True
        if not completed or not texts:
            raise RuntimeError("OpenCode CLI chưa trả về câu trả lời văn bản hoàn tất. Kiểm tra cấu hình hoặc phiên bản CLI.")
        yield "".join(texts)
