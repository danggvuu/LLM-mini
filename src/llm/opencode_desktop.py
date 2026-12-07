"""Use the OpenCode Desktop server's models and credentials over its HTTP API.

V2 uses service.json and its text API. V1 uses an app-loaded discovery plugin
and a temporary session with all tools denied. Generation never launches a CLI.
"""

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import psutil
import requests

from src.utils.config import settings


class OpenCodeDesktopError(RuntimeError):
    pass


def _plugin_path():
    config_dir = os.environ.get("OPENCODE_CONFIG_DIR")
    if config_dir:
        root = Path(config_dir).expanduser()
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"
    return root / "plugins" / "notebooklm-mini.js"


def setup_desktop_bridge():
    """Install our self-contained plugin without changing OpenCode settings."""
    destination = _plugin_path()
    source = Path(__file__).with_name("notebooklm-desktop-plugin.js").read_bytes()
    try:
        if destination.is_symlink() or (destination.exists() and not destination.read_bytes().startswith(b"// NotebookLM Mini Desktop bridge (managed,")):
            raise OpenCodeDesktopError("Đã có plugin cùng tên do bạn tạo. Đổi tên plugins/notebooklm-mini.js trong cấu hình OpenCode rồi thử lại.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Publish atomically so OpenCode cannot observe a partially written
        # plugin during a concurrent app start. It contains no credentials.
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".notebooklm-mini-", delete=False) as target:
            temporary = Path(target.name)
            target.write(source)
        temporary.replace(destination)
    except OSError:
        raise OpenCodeDesktopError("Không cài được cầu nối vào thư mục cấu hình OpenCode của tài khoản này. Kiểm tra quyền ghi rồi thử lại.") from None
    finally:
        if "temporary" in locals():
            temporary.unlink(missing_ok=True)
    return {"installed": True, "plugin_path": str(destination), "restart_required": True,
            "message": "Đã cài cầu nối trên máy này. Thoát hẳn OpenCode App rồi mở lại, mở một dự án trong app và bấm Kết nối app & tải model. Chỉ cần thiết lập một lần cho mỗi tài khoản máy tính."}


def _server_url(value):
    try:
        url = urlsplit(value.strip())
        if (
            url.scheme not in {"http", "https"}
            or url.hostname not in {"localhost", "127.0.0.1", "::1"}
            or not url.port
            or url.username or url.password or url.query or url.fragment
            or url.path not in {"", "/"}
        ):
            raise ValueError()
        host = "127.0.0.1" if url.hostname == "localhost" else url.hostname
        if ":" in host:
            host = f"[{host}]"
        return f"{url.scheme}://{host}:{url.port}"
    except (ValueError, AttributeError):
        raise OpenCodeDesktopError("Nhập địa chỉ server local của OpenCode App, ví dụ http://127.0.0.1:49374. Không dùng URL API của nhà cung cấp hoặc /v1.") from None


def _registration_paths():
    configured = os.environ.get("RAG_OPENCODE_DESKTOP_SERVICE_FILE") or settings.opencode_desktop_service_file
    if configured:
        return [Path(configured).expanduser()]
    home = Path.home()
    roots = [Path(os.environ.get("XDG_STATE_HOME") or home / ".local" / "state")]
    if sys.platform == "darwin":
        app_data = home / "Library" / "Application Support"
    elif sys.platform == "win32":
        app_data = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    else:
        app_data = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    roots.extend(app_data / name for name in ("ai.opencode.desktop", "ai.opencode.desktop.beta", "ai.opencode.desktop.dev"))
    bridge = home / ".local" / "state" / "opencode" / "notebooklm-desktop.json"
    return list(dict.fromkeys([*(root / "opencode" / "service.json" for root in roots), bridge]))


def _inherited_desktop_connections():
    """A backend started from Desktop may already inherit its server password.

    Inspect only its OpenCode ancestor listeners; never scan arbitrary ports or
    read other processes' environments. Finder/Explorer launches use the plugin.
    """
    password = os.environ.get("OPENCODE_SERVER_PASSWORD")
    if os.environ.get("OPENCODE_CLIENT") != "desktop" or not password:
        return []
    registrations = []
    try:
        for process in psutil.Process().parents():
            if "opencode" not in process.name().lower():
                continue
            try:
                for connection in process.net_connections(kind="tcp"):
                    if connection.status == psutil.CONN_LISTEN and connection.laddr.ip in {"127.0.0.1", "::1"}:
                        host = "[::1]" if connection.laddr.ip == "::1" else "127.0.0.1"
                        registrations.append({"url": f"http://{host}:{connection.laddr.port}", "pid": process.pid, "password": password})
            except psutil.Error:
                continue
    except psutil.Error:
        pass
    return registrations


class DesktopClient:
    def __init__(self, url, token="", registration=None):
        self.url = _server_url(url)
        self.registration = registration
        self.protocol = None
        self._info = None
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers["Accept"] = "application/json"
        if token:
            self.http.auth = ("opencode", token)

    def close(self):
        self.http.close()

    def request(self, method, path, body=None, timeout=5, optional=False):
        try:
            with self.http.request(
                method, self.url + path, json=body, timeout=(3, timeout),
                allow_redirects=False, stream=True,
            ) as response:
                status = response.status_code
                if status in {401, 403}:
                    raise OpenCodeDesktopError("OpenCode App từ chối kết nối. Mở lại app để tự nhận kết nối mới, hoặc nhập mật khẩu server/link ghép nối của app.")
                if status == 404:
                    if optional:
                        return None
                    raise OpenCodeDesktopError("OpenCode App chưa có API cần thiết. Cập nhật app hoặc thiết lập lại cầu nối rồi kết nối lại.")
                if status == 204:
                    return None
                if status != 200:
                    raise OpenCodeDesktopError(f"OpenCode App trả về HTTP {status}. Kiểm tra model, tài khoản và thông báo lỗi trong app rồi thử lại.")
                # V1 serves its HTML application for unknown /api/* paths.
                if optional and "text/html" in response.headers.get("Content-Type", "").lower():
                    return None
                data = bytearray()
                for chunk in response.iter_content(chunk_size=65536):
                    data.extend(chunk)
                    if len(data) > 16 * 1024 * 1024:
                        raise OpenCodeDesktopError("Phản hồi OpenCode App quá lớn cho một yêu cầu.")
                try:
                    result = json.loads(data)
                except (ValueError, UnicodeError):
                    raise OpenCodeDesktopError("Địa chỉ này không trả về dữ liệu API OpenCode hợp lệ.") from None
                if not isinstance(result, (dict, list, bool)):
                    raise OpenCodeDesktopError("Phản hồi API OpenCode App không hợp lệ.")
                return result
        except requests.Timeout:
            raise OpenCodeDesktopError("Hết thời gian chờ OpenCode App. Yêu cầu có thể vẫn đang xử lý trong app; kiểm tra trạng thái trước khi gửi lại.") from None
        except requests.RequestException:
            raise OpenCodeDesktopError("Không kết nối được OpenCode App. Mở app trên cùng máy chạy NotebookLM rồi kết nối lại.") from None

    def info(self):
        if self._info:
            return self._info
        info = self.request("GET", "/api/info", optional=True)
        if info is None:
            info = self.request("GET", "/global/health")
            if not isinstance(info, dict) or info.get("healthy") is not True or not re.match(r"^1\.", str(info.get("version", "")).lstrip("v")):
                raise OpenCodeDesktopError("Server không trả về danh tính OpenCode v1 hợp lệ.")
            version = info["version"]
            if self.registration and self.registration.get("version") not in (None, version):
                raise OpenCodeDesktopError("Kết nối OpenCode App đã thay đổi. Mở lại app rồi kết nối lại.")
            self.protocol = "v1"
            self._info = {"version": version, "protocol": "v1"}
            return self._info
        if not isinstance(info, dict):
            raise OpenCodeDesktopError("Server không trả về danh tính OpenCode hợp lệ.")
        version, pid = info.get("version"), info.get("pid")
        if not isinstance(version, str) or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            raise OpenCodeDesktopError("Server không trả về danh tính OpenCode hợp lệ.")
        if not re.match(r"^2\.", version.lstrip("v")):
            raise OpenCodeDesktopError("Phiên bản API OpenCode App chưa được hỗ trợ. Cập nhật app rồi thử lại.")
        if self.registration and (
            self.registration["pid"] != pid
            or self.registration.get("version") not in (None, version)
        ):
            raise OpenCodeDesktopError("Kết nối OpenCode App đã thay đổi. Mở lại app rồi kết nối lại.")
        self.protocol = "v2"
        self._info = {"version": version, "pid": pid, "protocol": "v2"}
        return self._info


def connect_desktop(base_url="", token=""):
    if base_url:
        client = DesktopClient(base_url, token)
        try:
            client.info()
            return client
        except BaseException:
            client.close()
            raise
    last_error = None
    registrations = []
    for path in _registration_paths():
        try:
            with path.open("rb") as source:
                raw = source.read(16385)
            if len(raw) > 16384:
                continue
            registration = json.loads(raw)
            if (
                not isinstance(registration, dict)
                or not isinstance(registration.get("pid"), int)
                or isinstance(registration["pid"], bool) or registration["pid"] <= 0
                or not isinstance(registration.get("url"), str)
                or not isinstance(registration.get("password", ""), str)
            ):
                continue
        except (OSError, ValueError, UnicodeError):
            continue
        registrations.append(registration)
    registrations.extend(_inherited_desktop_connections())
    for registration in registrations:
        client = None
        try:
            client = DesktopClient(registration["url"], registration.get("password", ""), registration)
            client.info()
            return client
        except OpenCodeDesktopError as exc:
            last_error = exc
            if client:
                client.close()
    raise last_error or OpenCodeDesktopError("Chưa tìm thấy kết nối OpenCode App. Bấm Thiết lập kết nối trên máy này, sau đó thoát hẳn và mở lại Desktop, mở một dự án rồi bấm Kết nối app.")


def _model_row(model):
    if not isinstance(model, dict) or model.get("enabled") is not True or model.get("type", "chat") != "chat":
        return None
    provider, model_id = model.get("providerID"), model.get("id")
    if not isinstance(provider, str) or not isinstance(model_id, str) or not provider or not model_id:
        return None
    if any(ord(char) < 32 for char in provider + model_id) or len(provider + model_id) > 400:
        return None
    capabilities = model.get("capabilities") or {}
    if not isinstance(capabilities, dict) or not isinstance(capabilities.get("output"), list) or "text" not in capabilities["output"]:
        return None
    # The API model may carry provider settings, headers and keys. Only these
    # display fields cross NotebookLM's API boundary.
    return {"id": f"{provider}/{model_id}", "name": str(model.get("name") or model_id), "provider": provider}


def _v1_models(client):
    payload = client.request("GET", "/config/providers", timeout=20)
    if not isinstance(payload, dict) or not isinstance(payload.get("providers"), list):
        raise OpenCodeDesktopError("OpenCode App chưa trả về danh sách model hợp lệ.")
    models = []
    for provider in payload["providers"]:
        if not isinstance(provider, dict) or not isinstance(provider.get("models"), dict):
            continue
        for model in provider["models"].values():
            if not isinstance(model, dict):
                continue
            capabilities = model.get("capabilities")
            output = capabilities.get("output", {}) if isinstance(capabilities, dict) else {}
            if not isinstance(output, dict) or output.get("text") is not True:
                continue
            row = _model_row({"id": model.get("id"), "providerID": provider.get("id"), "name": model.get("name"),
                              "enabled": True, "capabilities": {"output": ["text"]}})
            if row:
                models.append(row)
    config = client.request("GET", "/config")
    selected = config.get("model", "") if isinstance(config, dict) else ""
    return models, selected if selected in {row["id"] for row in models} else ""


def get_desktop_status(base_url="", token=""):
    client = None
    try:
        client = connect_desktop(base_url, token)
        info = client.info()
        if client.protocol == "v1":
            models, default_model = _v1_models(client)
        else:
            payload = client.request("GET", "/api/model")
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                raise OpenCodeDesktopError("OpenCode App chưa trả về danh sách model hợp lệ.")
            models = [row for model in payload["data"] if (row := _model_row(model))]
            default = _model_row(client.request("GET", "/api/model/default").get("data"))
            default_model = default["id"] if default else ""
        return {
            "connected": True, "ready": bool(models), "version": info["version"], "protocol": client.protocol, "url": client.url,
            "models": models, "default_model": default_model,
            "message": f"Đã kết nối OpenCode App ({info['version']}), có {len(models)} model văn bản." if models else "Đã kết nối app nhưng chưa có model văn bản được bật. Thêm nhà cung cấp/model trong OpenCode App rồi tải lại.",
        }
    except OpenCodeDesktopError as exc:
        return {"connected": False, "ready": False, "models": [], "default_model": "", "setup_available": True, "message": str(exc)}
    finally:
        if client:
            client.close()


def _model_ref(value):
    if not value or value == "default":
        return None
    if not isinstance(value, str) or len(value) > 400 or any(ord(char) < 32 for char in value):
        raise OpenCodeDesktopError("Chọn model từ danh sách OpenCode App.")
    provider, separator, model = value.partition("/")
    model, variant_separator, variant = model.partition("#")
    if not separator or not provider or not model or (variant_separator and not variant):
        raise OpenCodeDesktopError("Model của OpenCode App có dạng provider/model. Bấm Kết nối app để chọn model chính xác.")
    return {"providerID": provider, "id": model, **({"variant": variant} if variant_separator else {})}


def _generate_v1(client, prompt, system_prompt, model, timeout):
    # Prefer the dedicated study agent installed by our plugin. Manual server
    # connections can still use a built-in agent with the same denied tools.
    agents = client.request("GET", "/agent")
    agent = "notebooklm-mini" if isinstance(agents, list) and any(isinstance(item, dict) and item.get("name") == "notebooklm-mini" for item in agents) else "build"
    if model is None:
        _, default_model = _v1_models(client)
        model = _model_ref(default_model)
    session = client.request("POST", "/session", {"title": "NotebookLM Mini", "permission": [{"permission": "*", "pattern": "*", "action": "deny"}]}, timeout=20)
    session_id = session.get("id") if isinstance(session, dict) else None
    if not isinstance(session_id, str) or not re.fullmatch(r"ses_[A-Za-z0-9_-]+", session_id):
        raise OpenCodeDesktopError("OpenCode App không tạo được phiên trả lời riêng cho NotebookLM.")
    path = f"/session/{session_id}"
    try:
        payload = {"agent": agent, "parts": [{"type": "text", "text": prompt}], "tools": {"*": False},
                   "system": system_prompt or "Answer the supplied study question directly. Do not use tools."}
        if model:
            payload["model"] = {"providerID": model["providerID"], "modelID": model["id"]}
            if "variant" in model:
                payload["variant"] = model["variant"]
        result = client.request("POST", path + "/message", payload, timeout)
        if not isinstance(result, dict) or not isinstance(result.get("info"), dict) or result["info"].get("error"):
            raise OpenCodeDesktopError("Model trong OpenCode App chưa trả lời được. Kiểm tra key, hạn mức và model trong app rồi thử lại.")
        parts = result.get("parts")
        if not isinstance(parts, list):
            raise OpenCodeDesktopError("OpenCode App không trả về câu trả lời văn bản hợp lệ.")
        return "".join(part["text"] for part in parts if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str) and not part.get("ignored"))
    finally:
        # Only touch the new session owned by this request. Abort first so a
        # timed-out generation cannot keep running after its history is removed.
        for method, route in (("POST", path + "/abort"), ("DELETE", path)):
            try:
                client.request(method, route, timeout=5)
            except OpenCodeDesktopError:
                pass


def generate_desktop(prompt, system_prompt="", model_name="", token="", base_url="", timeout=300):
    model = _model_ref(model_name)
    client = connect_desktop(base_url, token)
    try:
        if client.protocol == "v1":
            text = _generate_v1(client, prompt, system_prompt, model, timeout)
        else:
            payload = {"prompt": f"{system_prompt}\n\n{prompt}" if system_prompt else prompt}
            if model:
                payload["model"] = model
            result = client.request("POST", "/api/experimental/generate/text", payload, timeout)
            data = result.get("data") if isinstance(result, dict) else None
            text = data.get("text") if isinstance(data, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise OpenCodeDesktopError("OpenCode App không trả về câu trả lời văn bản. Kiểm tra model đang chọn trong app.")
        yield text
    finally:
        client.close()


def redeem_pairing_link(link):
    try:
        url = urlsplit(link.strip())
        match = re.fullmatch(r"/auth/connect/([A-Za-z0-9_-]{8,256})", url.path)
        if not match or url.query or url.fragment or url.username or url.password:
            raise ValueError()
        base = _server_url(f"{url.scheme}://{url.netloc}")
    except (ValueError, AttributeError):
        raise OpenCodeDesktopError("Dán link ghép nối local của OpenCode App có dạng http://127.0.0.1:PORT/auth/connect/…") from None
    client = DesktopClient(base)
    try:
        result = client.request("GET", url.path)
        token = result.get("token")
        if not isinstance(token, str) or not token or len(token) > 4096:
            raise OpenCodeDesktopError("Link ghép nối không còn hợp lệ. Lấy link mới trong OpenCode App rồi thử lại.")
        return base, token
    finally:
        client.close()
