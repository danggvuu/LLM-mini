"""Use the OpenCode Desktop server's models and credentials over its HTTP API.

Discovery follows @opencode/client/service: read service.json, then verify the
registered PID/version through /api/info. Never launch a CLI or change the app.
"""

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

import requests

from src.utils.config import settings


class OpenCodeDesktopError(RuntimeError):
    pass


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
    return list(dict.fromkeys(root / "opencode" / "service.json" for root in roots))


class DesktopClient:
    def __init__(self, url, token="", registration=None):
        self.url = _server_url(url)
        self.registration = registration
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers["Accept"] = "application/json"
        if token:
            self.http.auth = ("opencode", token)

    def close(self):
        self.http.close()

    def request(self, method, path, body=None, timeout=5):
        try:
            with self.http.request(
                method, self.url + path, json=body, timeout=(3, timeout),
                allow_redirects=False, stream=True,
            ) as response:
                status = response.status_code
                if status in {401, 403}:
                    raise OpenCodeDesktopError("OpenCode App từ chối kết nối. Mở lại app để tự nhận kết nối mới, hoặc nhập mật khẩu server/link ghép nối của app.")
                if status == 404:
                    raise OpenCodeDesktopError("OpenCode App chưa có API cần thiết. Cập nhật Desktop lên bản dùng server v2 có API tạo văn bản rồi kết nối lại.")
                if status != 200:
                    raise OpenCodeDesktopError(f"OpenCode App trả về HTTP {status}. Kiểm tra model, tài khoản và thông báo lỗi trong app rồi thử lại.")
                data = bytearray()
                for chunk in response.iter_content(chunk_size=65536):
                    data.extend(chunk)
                    if len(data) > 16 * 1024 * 1024:
                        raise OpenCodeDesktopError("Phản hồi OpenCode App quá lớn cho một yêu cầu.")
                try:
                    result = json.loads(data)
                except (ValueError, UnicodeError):
                    raise OpenCodeDesktopError("Địa chỉ này không trả về dữ liệu API OpenCode hợp lệ.") from None
                if not isinstance(result, dict):
                    raise OpenCodeDesktopError("Phản hồi API OpenCode App không hợp lệ.")
                return result
        except requests.Timeout:
            raise OpenCodeDesktopError("Hết thời gian chờ OpenCode App. Yêu cầu có thể vẫn đang xử lý trong app; kiểm tra trạng thái trước khi gửi lại.") from None
        except requests.RequestException:
            raise OpenCodeDesktopError("Không kết nối được OpenCode App. Mở app trên cùng máy chạy NotebookLM rồi kết nối lại.") from None

    def info(self):
        info = self.request("GET", "/api/info")
        version = info.get("version")
        pid = info.get("pid")
        if not isinstance(version, str) or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            raise OpenCodeDesktopError("Server không trả về danh tính OpenCode hợp lệ.")
        if not re.match(r"^2\.", version.lstrip("v")):
            raise OpenCodeDesktopError("Kết nối OpenCode App cần Desktop dùng server v2 có API tạo văn bản. Cập nhật app rồi thử lại.")
        if self.registration and (
            self.registration["pid"] != pid
            or self.registration.get("version") not in (None, version)
        ):
            raise OpenCodeDesktopError("Kết nối OpenCode App đã thay đổi. Mở lại app rồi kết nối lại.")
        return {"version": version, "pid": pid}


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
        client = None
        try:
            client = DesktopClient(registration["url"], registration.get("password", ""), registration)
            client.info()
            return client
        except OpenCodeDesktopError as exc:
            last_error = exc
            if client:
                client.close()
    raise last_error or OpenCodeDesktopError("Chưa tìm thấy kết nối OpenCode App. Mở Desktop dùng server v2 trên cùng tài khoản máy tính rồi bấm Kết nối app. Bản Desktop dùng server v1 cần được cập nhật.")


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


def get_desktop_status(base_url="", token=""):
    client = None
    try:
        client = connect_desktop(base_url, token)
        info = client.info()
        payload = client.request("GET", "/api/model")
        if not isinstance(payload.get("data"), list):
            raise OpenCodeDesktopError("OpenCode App chưa trả về danh sách model hợp lệ.")
        models = [row for model in payload["data"] if (row := _model_row(model))]
        default = _model_row(client.request("GET", "/api/model/default").get("data"))
        return {
            "connected": True, "ready": bool(models), "version": info["version"], "url": client.url,
            "models": models, "default_model": default["id"] if default else "",
            "message": f"Đã kết nối OpenCode App ({info['version']}), có {len(models)} model văn bản." if models else "Đã kết nối app nhưng chưa có model văn bản được bật. Thêm nhà cung cấp/model trong OpenCode App rồi tải lại.",
        }
    except OpenCodeDesktopError as exc:
        return {"connected": False, "ready": False, "models": [], "default_model": "", "message": str(exc)}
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


def generate_desktop(prompt, system_prompt="", model_name="", token="", base_url="", timeout=300):
    model = _model_ref(model_name)
    client = connect_desktop(base_url, token)
    try:
        # This stateless API uses the app's provider credentials and returns text
        # directly, without creating an agent session or executing tools.
        payload = {"prompt": f"{system_prompt}\n\n{prompt}" if system_prompt else prompt}
        if model:
            payload["model"] = model
        result = client.request("POST", "/api/experimental/generate/text", payload, timeout)
        data = result.get("data")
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
