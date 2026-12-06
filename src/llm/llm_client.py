import os
import json
import time
import requests
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Generator, Optional, Dict, Any, List
from src.utils.config import settings

logger = logging.getLogger(__name__)

_LOCAL_SCAN_CACHE: Dict[str, Any] = {"key": None, "at": 0.0, "data": None}
_LOCAL_SCAN_LOCK = threading.Lock()
_LOCAL_SCAN_TTL_SECONDS = 5.0


def validate_generated_text(text: str) -> str:
    text = text.strip()
    if not text or text.startswith(("\u26a0", "Lỗi hệ thống:")):
        raise RuntimeError(text or "Dịch vụ AI không trả về nội dung. Vui lòng thử lại hoặc kiểm tra cấu hình mô hình.")
    return text


class LLMEngine:
    """
    Universal Multi-Provider LLM Engine.
    Hỗ trợ:
    - 9Router AI Gateway (Single endpoint proxy cho 60+ providers)
    - Local AI (Ollama, LM Studio, vLLM, LocalAI)
    - Cloud AI (Gemini, OpenAI, Groq, OpenRouter, Custom Endpoint).
    """

    DEFAULT_MODELS = {
        "9router": "kr/claude-sonnet-4.5",
        "ollama": "qwen2.5:3b",
        "lm_studio": "local-model",
        "gemini": "gemini-2.5-flash",
        "openai": "gpt-4o-mini",
        "groq": "llama-3.3-70b-versatile",
        "openrouter": "deepseek/deepseek-r1",
        "custom": "default"
    }

    CLOUD_BASE_URLS = {
        "openai": "https://api.openai.com/v1",
        "groq": "https://api.groq.com/openai/v1",
        "openrouter": "https://openrouter.ai/api/v1",
        "9router": "http://localhost:20128/v1"
    }

    def __init__(
        self, 
        provider: Optional[str] = None, 
        model_name: Optional[str] = None, 
        api_key: Optional[str] = None, 
        base_url: Optional[str] = None
    ):
        self.provider = provider
        self.model_name = model_name
        self.api_key = api_key
        self.base_url = base_url
        self.default_ollama_url = "http://localhost:11434"
        self.default_lm_studio_url = "http://localhost:1234/v1"
        self.default_9router_url = "http://localhost:20128/v1"
        self.llm_cpp = None
        self._hf_pipeline = None

    def _init_llama_cpp_lazy(self):
        """Khởi tạo llama_cpp nếu có model GGUF sẵn trong thư mục models mà không chặn khởi động."""
        models_dir = os.path.join(os.getcwd(), "models")
        if os.path.exists(models_dir):
            gguf_files = [f for f in os.listdir(models_dir) if f.endswith(".gguf")]
            if gguf_files:
                try:
                    from llama_cpp import Llama
                    model_path = os.path.join(models_dir, gguf_files[0])
                    self.llm_cpp = Llama(model_path=model_path, n_ctx=4096, verbose=False)
                    logger.info(f"Loaded Llama.cpp model: {gguf_files[0]}")
                except Exception as e:
                    logger.debug(f"Không thể khởi tạo llama_cpp: {e}")

    @staticmethod
    def get_available_local_models(
        ollama_url: str = "http://localhost:11434", 
        lm_studio_url: str = "http://localhost:1234/v1",
        router9_url: str = "http://localhost:20128/v1",
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """Tự động quét các mô hình và Gateway đang chạy (9Router, Ollama, LM Studio)."""
        import time

        cache_key = (ollama_url, lm_studio_url, router9_url)
        now = time.monotonic()
        with _LOCAL_SCAN_LOCK:
            if (
                not force_refresh
                and _LOCAL_SCAN_CACHE["key"] == cache_key
                and _LOCAL_SCAN_CACHE["data"] is not None
                and now - _LOCAL_SCAN_CACHE["at"] < _LOCAL_SCAN_TTL_SECONDS
            ):
                return _LOCAL_SCAN_CACHE["data"]

        result = {
            "router9": {
                "available": False,
                "models": [],
                "error": None
            },
            "ollama": {
                "available": False,
                "models": [],
                "error": None
            },
            "lm_studio": {
                "available": False,
                "models": [],
                "error": None
            }
        }

        def scan_router9():
            try:
                r9_base = router9_url.rstrip("/")
                res = requests.get(f"{r9_base}/models", timeout=0.8)
                if res.status_code == 200:
                    data = res.json()
                    return True, [m.get("id") for m in data.get("data", [])], None
                return False, [], f"HTTP {res.status_code}"
            except Exception as e:
                return False, [], str(e)

        def scan_ollama():
            candidates = [ollama_url]
            if "localhost" in ollama_url:
                candidates.append("http://127.0.0.1:11434")
            elif "127.0.0.1" in ollama_url:
                candidates.append("http://localhost:11434")
            last_error = None
            for candidate in candidates:
                try:
                    res = requests.get(f"{candidate.rstrip('/')}/api/tags", timeout=0.8)
                    if res.status_code == 200:
                        data = res.json()
                        models = [{
                            "name": m.get("name"),
                            "model": m.get("model"),
                            "size_gb": round(m.get("size", 0) / (1024 ** 3), 2),
                            "details": m.get("details", {})
                        } for m in data.get("models", [])]
                        return True, models, candidate, None
                    last_error = f"HTTP {res.status_code}"
                except Exception as e:
                    last_error = str(e)
            return False, [], None, last_error

        def scan_lm_studio():
            try:
                res = requests.get(f"{lm_studio_url.rstrip('/')}/models", timeout=0.8)
                if res.status_code == 200:
                    return True, [m.get("id") for m in res.json().get("data", [])], None
                return False, [], f"HTTP {res.status_code}"
            except Exception as e:
                return False, [], str(e)

        with ThreadPoolExecutor(max_workers=3) as executor:
            r9_future = executor.submit(scan_router9)
            ollama_future = executor.submit(scan_ollama)
            lm_future = executor.submit(scan_lm_studio)
            r9 = r9_future.result()
            ollama = ollama_future.result()
            lm = lm_future.result()

        result["router9"].update(available=r9[0], models=r9[1], error=r9[2])
        result["ollama"].update(available=ollama[0], models=ollama[1], active_url=ollama[2], error=ollama[3])
        result["lm_studio"].update(available=lm[0], models=lm[1], error=lm[2])

        # 4. Quét GGUF trong thư mục models/
        models_dir = os.path.join(os.getcwd(), "models")
        if os.path.exists(models_dir):
            ggufs = [f for f in os.listdir(models_dir) if f.endswith(".gguf")]
            if ggufs:
                result["gguf_local"] = {
                    "available": True,
                    "models": ggufs
                }

        with _LOCAL_SCAN_LOCK:
            _LOCAL_SCAN_CACHE.update(key=cache_key, at=time.monotonic(), data=result)
        return result

    @staticmethod
    def pull_ollama_model(model_name: str, base_url: str = "http://127.0.0.1:11434"):
        """Tải mô hình Ollama và yield từng bước tiến trình JSON."""
        candidate_urls = [base_url, "http://127.0.0.1:11434", "http://localhost:11434"]
        target_url = None
        for cand in candidate_urls:
            try:
                r = requests.get(f"{cand.rstrip('/')}/api/tags", timeout=1.0)
                if r.status_code == 200:
                    target_url = cand.rstrip('/')
                    break
            except Exception:
                continue
        if not target_url:
            target_url = "http://127.0.0.1:11434"

        try:
            with requests.post(f"{target_url}/api/pull", json={"name": model_name, "stream": True}, stream=True, timeout=1800) as resp:
                if resp.status_code != 200:
                    yield {"status": "error", "message": f"Ollama lỗi {resp.status_code}: {resp.text}"}
                    return
                for line in resp.iter_lines(decode_unicode=True):
                    if line:
                        try:
                            data = json.loads(line)
                            yield data
                        except Exception:
                            pass
        except Exception as e:
            yield {"status": "error", "message": str(e)}

    @classmethod
    def test_connection(cls, provider: str, model_name: str = "", api_key: str = "", base_url: str = "") -> Dict[str, Any]:
        """Kiểm tra xem kết nối tới Model/Provider có hoạt động tốt không."""
        start_time = time.time()
        provider = (provider or "ollama").lower()
        test_prompt = "Trả lời đúng 1 chữ: OK"

        # Nếu provider là ollama mà url bị dính port khác
        if provider == "ollama":
            if not base_url or "20128" in base_url or "1234" in base_url or "openai" in base_url:
                base_url = "http://127.0.0.1:11434"

        try:
            engine = cls()
            chunks = list(engine.generate(
                prompt=test_prompt,
                system_prompt="Bạn là bot kiểm tra kết nối.",
                provider=provider,
                model_name=model_name,
                api_key=api_key,
                base_url=base_url
            ))
            response_text = validate_generated_text("".join(chunks))
            latency = int((time.time() - start_time) * 1000)

            if response_text.startswith("⚠️") or "lỗi" in response_text.lower():
                return {
                    "success": False,
                    "message": response_text,
                    "latency_ms": latency
                }

            return {
                "success": True,
                "message": f"Kết nối thành công! Phản hồi ({latency}ms): {response_text[:40]}",
                "latency_ms": latency,
                "reply": response_text
            }
        except Exception as e:
            return {
                "success": False,
                "message": f"Lỗi kết nối: {str(e)}",
                "latency_ms": int((time.time() - start_time) * 1000)
            }

    def generate(
        self,
        prompt: str,
        system_prompt: str = "",
        is_private: bool = True,
        gemini_api_key: Optional[str] = None,
        provider: Optional[str] = None,
        model_name: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None
    ) -> Generator[str, None, None]:
        """
        Tạo phản hồi dạng Stream hỗ trợ đa nền tảng (9Router, Ollama, Gemini, OpenAI, Groq...).
        """
        actual_provider = (provider or self.provider or "").lower()
        if not actual_provider:
            if not is_private and (api_key or self.api_key or gemini_api_key):
                actual_provider = "gemini"
            else:
                actual_provider = "ollama"

        actual_key = api_key or self.api_key or gemini_api_key or ""
        actual_model = model_name or self.model_name or self.DEFAULT_MODELS.get(actual_provider, "")
        if actual_provider == "9router" and (not actual_model or actual_model.lower() == "default"):
            actual_model = "kr/claude-sonnet-4.5"

        actual_base_url = base_url or self.base_url

        if actual_provider == "opencode_desktop":
            from src.llm.opencode_desktop import generate_desktop
            yield from generate_desktop(prompt, system_prompt, actual_model, actual_key, actual_base_url or "")
            return

        if actual_provider == "opencode":
            from src.llm.opencode_bridge import generate_opencode
            yield from generate_opencode(prompt, system_prompt, actual_model, actual_key, actual_base_url)
            return

        if actual_provider == "hf_local":
            if self._hf_pipeline is None:
                from transformers import pipeline
                self._hf_pipeline = pipeline(
                    "text-generation", model=actual_model if actual_model and actual_model != "default" else settings.hf_model,
                    device=settings.hf_device, model_kwargs={"local_files_only": not settings.allow_model_download},
                )
            output = self._hf_pipeline(
                [{"role": "system", "content": system_prompt}, {"role": "user", "content": prompt}],
                max_new_tokens=settings.hf_max_new_tokens, return_full_text=False,
                do_sample=settings.llm_temperature > 0,
            )
            yield validate_generated_text(output[0]["generated_text"])
            return

        # 1. Xử lý Ollama Local
        if actual_provider == "ollama":
            url = (actual_base_url or self.default_ollama_url).rstrip("/")
            candidate_urls = [url]
            if "localhost" in url:
                candidate_urls.append(url.replace("localhost", "127.0.0.1"))
            elif "127.0.0.1" in url:
                candidate_urls.append(url.replace("127.0.0.1", "localhost"))

            model = actual_model or "qwen2.5:3b"
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt}
                ],
                "stream": True,
                "options": {"temperature": settings.llm_temperature},
            }

            resp = None
            last_err = None
            for cand_url in candidate_urls:
                try:
                    resp = requests.post(f"{cand_url}/api/chat", json=payload, stream=True, timeout=(10, 180))
                    if resp.status_code == 200:
                        url = cand_url
                        break
                    else:
                        last_err = f"Ollama trả về mã lỗi {resp.status_code}: {resp.text}"
                        resp.close()
                except requests.exceptions.ConnectionError as ce:
                    last_err = ce
                    continue
                except Exception as e:
                    last_err = e
                    break

            if resp is None or resp.status_code != 200:
                if isinstance(last_err, requests.exceptions.ConnectionError) or (resp is None and "Connection refused" in str(last_err)):
                    raise RuntimeError(
                        f"⚠️ **Không thể kết nối tới Ollama tại `{url}`!**\n\n"
                        "1. Hãy chắc chắn ứng dụng **Ollama** đã được bật trên máy tính của bạn.\n"
                        "2. Mở ứng dụng Ollama hoặc chạy lệnh trong terminal: `ollama run " + model + "`.\n"
                        "3. Bạn có thể bấm nút **Gợi ý & Tải Model** hoặc chuyển sang 9Router Gateway ở góc trên."
                    )
                raise RuntimeError(f"Lỗi kết nối Ollama: {str(last_err)}")

            try:
                completed = False
                emitted = False
                for line in resp.iter_lines(decode_unicode=True):
                    if line:
                        data = json.loads(line)
                        if data.get("error"):
                            raise RuntimeError(str(data["error"]))
                        msg = data.get("message", {})
                        if msg.get("content"):
                            emitted = True
                            yield msg["content"]
                        if data.get("done"):
                            completed = True
                            break
                if not completed or not emitted:
                    raise RuntimeError("Ollama chưa trả về câu trả lời hoàn tất. Vui lòng thử lại.")
                return
            except Exception as e:
                raise RuntimeError(f"Lỗi đọc luồng stream từ Ollama: {str(e)}") from e
            finally:
                resp.close()


        # 2. Xử lý Google Gemini
        if actual_provider == "gemini":
            if not actual_key:
                yield "⚠️ Vui lòng cung cấp Google Gemini API Key trong phần Cài đặt hoặc khi tạo Sổ tay."
                return
            
            model = actual_model or "gemini-2.5-flash"
            try:
                rest_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?key={actual_key}&alt=sse"
                headers = {"Content-Type": "application/json"}
                body = {
                    "contents": [{"parts": [{"text": (system_prompt + "\n\n" + prompt) if system_prompt else prompt}]}]
                }
                with requests.post(rest_url, headers=headers, json=body, stream=True, timeout=60) as resp:
                    if resp.status_code != 200:
                        raise RuntimeError(f"Lỗi Gemini API ({resp.status_code}): {resp.text.replace(actual_key, '[REDACTED]')}")
                    completed = False
                    emitted = False
                    for line in resp.iter_lines():
                        if line:
                            line_str = line.decode('utf-8')
                            if line_str.startswith("data: "):
                                data_str = line_str[6:]
                                try:
                                    data = json.loads(data_str)
                                    candidates = data.get("candidates", [])
                                    if candidates:
                                        parts = candidates[0].get("content", {}).get("parts", [])
                                        for part in parts:
                                            if "text" in part:
                                                emitted = True
                                                yield part["text"]
                                        if candidates[0].get("finishReason") == "STOP":
                                            completed = True
                                except ValueError as exc:
                                    raise RuntimeError("Gemini trả về stream không hợp lệ.") from exc
                    if not completed or not emitted:
                        raise RuntimeError("Gemini chưa trả về câu trả lời hoàn tất.")
                return
            except Exception as e:
                raise RuntimeError(str(e).replace(actual_key, "[REDACTED]")) from None

        # 3. Xử lý các Provider dạng OpenAI-Compatible (9Router, OpenAI, Groq, OpenRouter, LM Studio, vLLM, Custom)
        endpoint_url = actual_base_url
        if not endpoint_url:
            if actual_provider == "9router":
                endpoint_url = self.default_9router_url
            elif actual_provider in self.CLOUD_BASE_URLS:
                endpoint_url = self.CLOUD_BASE_URLS[actual_provider]
            elif actual_provider in ["lm_studio", "local_ai"]:
                endpoint_url = self.default_lm_studio_url
            else:
                endpoint_url = "http://localhost:1234/v1"

        endpoint_url = endpoint_url.strip().rstrip("/")
        use_responses = endpoint_url.endswith("/responses")
        if not use_responses and not endpoint_url.endswith("/chat/completions"):
            endpoint_url += "/chat/completions"

        headers = {"Content-Type": "application/json"}
        if actual_key:
            headers["Authorization"] = f"Bearer {actual_key}"

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        try:
            for attempt in range(2):
                payload = {
                    "model": actual_model or ("claude-3-5-sonnet" if actual_provider == "9router" else "gpt-4o-mini"),
                    "stream": True,
                }
                if use_responses:
                    payload.update(
                        instructions=system_prompt,
                        input=[{"role": "user", "content": [{"type": "input_text", "text": prompt}]}],
                        store=False,
                    )
                else:
                    payload["messages"] = messages

                with requests.post(endpoint_url, headers=headers, json=payload, stream=True, timeout=60) as resp:
                    if resp.status_code != 200:
                        try:
                            error = resp.json().get("error", {})
                        except (ValueError, AttributeError):
                            error = {}
                        # Retry only an explicit protocol rejection, never auth or model errors.
                        if (
                            attempt == 0 and not use_responses
                            and resp.status_code == 400 and isinstance(error, dict)
                            and error.get("code") == "chat_completions_disabled"
                        ):
                            endpoint_url = endpoint_url[:-len("/chat/completions")] + "/responses"
                            use_responses = True
                            continue
                        if (
                            resp.status_code == 403 and isinstance(error, dict)
                            and error.get("code") == "client_not_allowed"
                        ):
                            raise RuntimeError(
                                "⚠️ Nhà cung cấp từ chối NotebookLM Mini (403, client_not_allowed). "
                                "Dịch vụ này chỉ cho phép một số ứng dụng lập trình và không hỗ trợ "
                                "ứng dụng chat bên thứ ba hoặc gọi API trực tiếp. "
                                "Đổi Base URL hay chuyển sang Responses API không gỡ được giới hạn này. "
                                "Hãy liên hệ nhà cung cấp để được cấp quyền dùng NotebookLM Mini, "
                                "hoặc chọn dịch vụ API cho phép tích hợp ứng dụng."
                            )
                        error_text = resp.text.replace(actual_key, "[REDACTED]") if actual_key else resp.text
                        raise RuntimeError(f"Lỗi từ {actual_provider.upper()} ({resp.status_code}): {error_text}")

                    emitted_text = False
                    completed = False
                    for line in resp.iter_lines():
                        if not line:
                            continue
                        line_str = line.decode("utf-8") if isinstance(line, bytes) else line
                        if not line_str.startswith("data:"):
                            continue
                        chunk_str = line_str[5:].strip()
                        if chunk_str == "[DONE]":
                            completed = True
                            break
                        try:
                            chunk_data = json.loads(chunk_str)
                        except ValueError:
                            raise RuntimeError("API trả về dữ liệu stream không hợp lệ.")

                        if use_responses:
                            event_type = chunk_data.get("type", "")
                            if event_type in ("response.output_text.delta", "response.refusal.delta"):
                                content = chunk_data.get("delta", "")
                                if content:
                                    emitted_text = True
                                    yield content
                            elif event_type == "response.completed":
                                if not emitted_text:
                                    for item in (chunk_data.get("response") or {}).get("output", []):
                                        if item.get("type") != "message":
                                            continue
                                        for part in item.get("content", []):
                                            content = part.get("text") if part.get("type") == "output_text" else part.get("refusal")
                                            if content:
                                                emitted_text = True
                                                yield content
                                if not emitted_text:
                                    raise RuntimeError("Responses API không trả về nội dung văn bản.")
                                return
                            elif event_type in ("error", "response.failed", "response.incomplete"):
                                response_data = chunk_data.get("response") or {}
                                error = response_data.get("error") or chunk_data.get("error") or {}
                                message = error.get("message") if isinstance(error, dict) else str(error)
                                reason = (response_data.get("incomplete_details") or {}).get("reason")
                                raise RuntimeError(message or chunk_data.get("message") or reason or f"Responses API: {event_type}")
                        else:
                            choices = chunk_data.get("choices", [])
                            if choices:
                                content = choices[0].get("delta", {}).get("content", "")
                                if content:
                                    emitted_text = True
                                    yield content
                                finish = choices[0].get("finish_reason")
                                if finish in {"length", "content_filter", "tool_calls"}:
                                    raise RuntimeError(f"Câu trả lời chưa hoàn tất ({finish}).")
                                if finish == "stop":
                                    completed = True
                    if use_responses:
                        raise RuntimeError("Luồng Responses API bị ngắt trước khi phản hồi hoàn tất.")
                    if not completed or not emitted_text:
                        raise RuntimeError("Luồng Chat Completions bị ngắt hoặc không có nội dung.")
                    return
        except requests.exceptions.ConnectionError:
            provider_display = "9Router" if actual_provider == "9router" else actual_provider.upper()
            message = f"⚠️ Không thể kết nối tới {provider_display} tại `{endpoint_url}`. Vui lòng kiểm tra lại dịch vụ đã bật chưa."
            raise RuntimeError(message) from None
        except Exception as e:
            error_text = str(e).replace(actual_key, "[REDACTED]") if actual_key else str(e)
            message = f"⚠️ Đã có lỗi xảy ra khi gọi {actual_provider}: {error_text}"
            raise RuntimeError(message) from None

    def build_rag_prompt(
        self, 
        query: str, 
        context: str, 
        chat_history: Optional[List[Dict[str, Any]]] = None,
        document_names: Optional[List[str]] = None
    ) -> str:
        """
        Tạo Prompt hoàn chỉnh cho RAG kèm danh sách tài liệu, lịch sử hội thoại và hướng dẫn Grounding thông minh.
        """
        history_block = ""
        if chat_history:
            formatted_turns = []
            for m in chat_history[-6:]:
                role_label = "Người dùng" if m.get("role") == "user" else "Trợ lý"
                content_snip = (m.get("content") or "")[:600]
                if content_snip.strip():
                    formatted_turns.append(f"- {role_label}: {content_snip}")
            if formatted_turns:
                history_block = (
                    "LỊCH SỬ HỘI THOẠI GẦN ĐÂY (Dùng để hiểu ngữ cảnh nếu câu hỏi mang tính nối tiếp):\n"
                    + "\n".join(formatted_turns)
                    + "\n\n"
                )

        docs_header = ""
        if document_names and len(document_names) > 0:
            doc_items = "\n".join([f"  • {name}" for name in document_names])
            docs_header = f"CÁC TÀI LIỆU HIỆN CÓ TRONG SỔ TAY:\n{doc_items}\n\n"

        return (
            f"Bạn là NotebookLM Mini, một trợ lý học tập và nghiên cứu AI thông minh, chuẩn xác, đáng tin cậy.\n\n"
            f"{docs_header}"
            f"CÁC ĐOẠN TRÍCH TỪ TÀI LIỆU NGUỒN CỦA SỔ TAY:\n"
            f"==================================================\n"
            f"{context}\n"
            f"==================================================\n\n"
            f"{history_block}"
            f"QUY TẮC PHÂN TÍCH VÀ TRẢ LỜI (NOTEBOOKLM RAG GROUNDING):\n"
            f"1. HIỂU ĐÚNG ĐẠI TỪ CỦA NGƯỜI DÙNG:\n"
            f"   - Khi người dùng dùng các từ như: 'file', 'tệp', 'tài liệu', 'văn bản', 'trong này', 'sổ tay', 'bài này':\n"
            f"     Người dùng đang ám chỉ CHÍNH CÁC TÀI LIỆU NGUỒN [Source X] được nạp vào sổ tay ở trên!\n"
            f"   - TUYỆT ĐỐI KHÔNG coi 'file' là một từ khóa hay đối tượng riêng biệt cần tìm trong văn bản!\n"
            f"2. ĐỐI VỚI CÂU HỎI TỔNG QUAN / TÓM TẮT (Ví dụ: 'trong file có gì?', 'tài liệu nói về gì?', 'tóm tắt nội dung', 'cho biết nội dung'):\n"
            f"   - Đây là câu hỏi tổng hợp kiến thức cốt lõi của sổ tay. Bạn PHẢI TỔNG HỢP VÀ TRẢ LỜI NGAY LẬP TỨC một cách chi tiết và có cấu trúc rõ ràng.\n"
            f"   - Hãy điểm qua từng tài liệu: Nêu rõ tên tài liệu, chủ đề trọng tâm, các phần nội dung chính, yêu cầu hoặc kết luận nổi bật dựa trên các đoạn trích [Source X].\n"
            f"   - Trình bày dạng danh sách gạch đầu dòng rõ ràng, dễ đọc, và gắn nhãn [Source X] tương ứng.\n"
            f"   - TUYỆT ĐỐI KHÔNG từ chối trả lời hoặc nói rằng tài liệu không đề cập đến 'file'!\n"
            f"3. ĐỐI VỚI CÂU HỎI CHI TIẾT:\n"
            f"   - Bám sát sự thật có trong các đoạn trích [Source X]. Không tự bịa đặt số liệu hay tên riêng.\n"
            f"   - Gắn nhãn trích dẫn [Source 1], [Source 2]... ở cuối mỗi thông tin hoặc luận điểm lấy từ nguồn.\n"
            f"4. KHI NÀO MỚI NÓI 'Tài liệu không đề cập...':\n"
            f"   - CHỈ từ chối khi người dùng hỏi một kiến thức/sự kiện cụ thể HOÀN TOÀN KHÔNG CÓ trong tài liệu và KHÔNG PHẢI là câu hỏi tổng quan về tài liệu (ví dụ: tài liệu là đề thi hay tin tuyển dụng nhưng người dùng hỏi công thức làm bánh pizza, hỏi tỷ số bóng đá hôm nay).\n"
            f"5. NGÔN NGỮ VÀ VĂN PHONG:\n"
            f"   - Bắt buộc trả lời bằng TIẾNG VIỆT tự nhiên, cấu trúc danh sách gạch đầu dòng rõ ràng, mạch lạc (trừ khi người dùng chủ động hỏi bằng ngôn ngữ khác).\n\n"
            f"Câu hỏi của người dùng: {query}\n"
            f"Trả lời:"
        )

    def generate_text(self, prompt: str, **kwargs) -> str:
        """Trả về toàn bộ văn bản phản hồi dạng chuỗi (Non-streaming)."""
        chunks = self.generate(prompt, **kwargs)
        if isinstance(chunks, str):
            return chunks
        return "".join(chunks).strip()
