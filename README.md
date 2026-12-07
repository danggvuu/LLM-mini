# NotebookLM Mini

NotebookLM Mini là trợ lý học tập cá nhân dựa trên kiến trúc **Retrieval-Augmented Generation (RAG)**. Ứng dụng hỗ trợ mô hình local (Ollama/LM Studio) và các provider cloud tùy cấu hình. Khi dùng provider cloud hoặc nạp URL/YouTube, dữ liệu được gửi qua mạng tới dịch vụ tương ứng.

Dự án cho phép bạn tải lên tài liệu cá nhân (PDF, DOCX, PPTX, HTML...), tự động phân tích và tương tác qua:
- 💬 **Hỏi đáp siêu tốc** với trích dẫn chính xác.
- 📝 **Tóm tắt thông minh** sử dụng kỹ thuật Map-Reduce.
- 🎯 **Tạo bài trắc nghiệm (Quiz) & Flashcards** tự động để ôn tập.

---

## Chạy trên Windows

Cài **Python 3.11 trở lên** và bật tùy chọn thêm Python vào PATH, sau đó bấm đúp `run_windows.bat`. Launcher tạo `.venv`, cài các thư viện Python và mở `http://localhost:8000` sau khi backend sẵn sàng. Giữ cửa sổ launcher mở trong khi dùng ứng dụng. Không sao chép `.venv` từ macOS/Linux sang Windows.

Bản giao diện đã build nằm trong `frontend/dist`, vì vậy bình thường không cần Node.js. Nếu thư mục này bị thiếu hoặc muốn build lại sau khi sửa giao diện, cài Node.js LTS rồi chạy `run_windows.bat --rebuild`; launcher sẽ cài dependency frontend trước khi build. Dùng `--no-browser` để khởi động mà không mở trình duyệt. Nếu NotebookLM đã chạy ở cổng 8000, launcher mở lại ứng dụng hiện có.

Lệnh `manage.bat dev` cũng tự mở giao diện và bật reload backend, tương đương `run_windows.bat --reload`. Có thể kết hợp cờ, ví dụ `run_windows.bat --reload --no-browser`.

Ứng dụng mặc định **không tự chạy khi đăng nhập Windows**. Sau khi chạy launcher thành công một lần, có thể bật tính năng này trong terminal tại thư mục dự án:

```bat
manage.bat autostart on
manage.bat autostart status
manage.bat autostart off
```

`on` tạo shortcut trong Startup của tài khoản Windows hiện tại, không cần quyền admin. Khi đăng nhập, ứng dụng chạy trong cửa sổ thu nhỏ; mở `http://localhost:8000` để sử dụng. `off` gỡ shortcut cho những lần đăng nhập sau. Đóng cửa sổ launcher để dừng ứng dụng đang chạy. Nếu đổi vị trí thư mục dự án, tắt startup trước khi di chuyển và bật lại ở vị trí mới.

## Dùng model trong OpenCode App

Chọn **OpenCode App** để NotebookLM dùng model và tài khoản đã cấu hình trong **OpenCode Desktop**. Bạn gắn API key ở OpenCode App; phần kết nối Desktop của NotebookLM dùng API server của app và không chạy lệnh CLI để hỏi model.

1. Mở OpenCode Desktop trên **cùng máy và tài khoản hệ điều hành** đang chạy NotebookLM. Thêm nhà cung cấp, API key và model trong app trước.
2. Mở **Cài đặt AI → OpenCode App → Thiết lập cầu nối trên máy này**. Làm bước này một lần trên từng máy/tài khoản Windows hoặc macOS.
3. Thoát hẳn rồi mở lại OpenCode Desktop để app nạp plugin cầu nối. Mở một workspace/dự án bất kỳ trong Desktop để server khởi động.
4. Bấm **Kết nối app & tải model**. Chọn model từ danh sách hoặc để **Theo model mặc định của OpenCode App**. Mặc định này lấy từ cấu hình server, không theo lựa chọn tạm trong từng cuộc trò chuyện.
5. Bấm **Kiểm tra model qua app**, chọn **Nhà cung cấp mặc định → OpenCode App**, rồi **Lưu Cài Đặt**.
6. Tạo sổ tay mới và chọn **OpenCode App**. Trong sổ tay cũ, mở **Quản lý & Tải Mô hình AI → OpenCode App**, rồi bấm **Chọn dùng** ở model mong muốn.

Giữ OpenCode App mở khi dùng model. Adapter hỗ trợ Desktop server v1 và v2. Với server v1 (bao gồm Desktop 1.19.5), plugin tạo đăng ký local trong `~/.local/state/opencode/notebooklm-desktop.json`; server v2 sử dụng đăng ký `service.json` của OpenCode. Plugin không đọc hoặc xuất API key nhà cung cấp. Khi dùng server v1, mỗi câu hỏi chạy trong phiên OpenCode tạm riêng, mọi tool bị tắt, rồi phiên đó được xóa.

NotebookLM đọc đăng ký local mỗi lần dùng nên địa chỉ và mật khẩu server được làm mới sau khi Desktop khởi động lại. Mỗi máy cần có OpenCode Desktop riêng, cấu hình tài khoản/key trên máy đó và thiết lập cầu nối một lần; NotebookLM và OpenCode phải chạy dưới cùng tài khoản hệ điều hành. Các cài đặt và sổ tay của hai bản NotebookLM cũng độc lập. Nếu bản app cung cấp địa chỉ server và mật khẩu hoặc link ghép nối local, mở **Kết nối thủ công** và nhập thông tin đó. Đây là mật khẩu kết nối app, không phải API key của nhà cung cấp.

Cấu hình tùy chọn trong `.env`:

```dotenv
RAG_LLM_PROVIDER=opencode_desktop
# Để trống để tự tìm kết nối và dùng model mặc định của OpenCode App:
RAG_OPENCODE_DESKTOP_URL=
RAG_OPENCODE_DESKTOP_MODEL=
RAG_OPENCODE_DESKTOP_TOKEN=
# Nếu Desktop dùng thư mục state riêng, chỉ rõ đường dẫn đăng ký:
# RAG_OPENCODE_DESKTOP_SERVICE_FILE=C:/Users/your-user/.local/state/opencode/service.json
```

Kết quả được trả về sau khi app tạo xong văn bản. Thay đổi model/API key trong OpenCode App áp dụng cho các yêu cầu tiếp theo; bấm tải lại danh sách model nếu vừa thêm hoặc bật model.

## Tùy chọn OpenCode CLI đã có

Ứng dụng gọi **OpenCode CLI thật** trên máy chạy backend. Adapter hiện hỗ trợ CLI **2.3+ thuộc nhánh 2.x** và endpoint upstream có **Responses API**.

1. Cài [OpenCode CLI](https://opencode.ai/docs/) trên máy chạy backend. Kiểm tra bằng `opencode --version`.
2. Trong ứng dụng, mở **Cài đặt → OpenCode CLI**. Mục này hiển thị phiên bản CLI được tìm thấy.
3. Nhập **Base URL của nhà cung cấp** (ví dụ `https://gateway.example/v1`), **Model ID upstream nguyên gốc** và **API key**. Có thể nhập URL kết thúc bằng `/responses`; không nhập `/models`.
4. Bấm **Kiểm tra OpenCode CLI** để gửi một câu hỏi thử qua CLI. Khi có phản hồi thành công, chọn **OpenCode CLI** làm nhà cung cấp mặc định và lưu.
5. Tạo sổ tay mới với **OpenCode CLI**. Với sổ tay cũ, mở **Quản lý & Tải Mô hình AI → Thêm model tùy chỉnh**, chọn **OpenCode CLI**, nhập model và Base URL rồi **Lưu model & chọn dùng**. Có thể để trống key để dùng key đã lưu ở Cài đặt NotebookLM.

Cũng có thể nhập cấu hình vào `.env`:

```dotenv
RAG_LLM_PROVIDER=opencode
RAG_OPENCODE_BASE_URL=https://gateway.example/v1
RAG_OPENCODE_MODEL=your-upstream-model-id
RAG_OPENCODE_API_KEY=your-api-key
# Nếu CLI không có trong PATH, bỏ dấu # và sửa đường dẫn:
# RAG_OPENCODE_BIN=C:/Users/your-user/AppData/Roaming/npm/opencode.cmd
```

Khởi động lại backend sau khi sửa `.env` hoặc cài CLI. Cài đặt đã lưu trong ứng dụng được ưu tiên hơn các giá trị mặc định từ `.env`. Key nhập ở mục OpenCode được lưu trong Cài đặt NotebookLM; bridge dùng workspace tạm cho mỗi yêu cầu. Kết quả được hiển thị sau khi CLI trả lời xong. Nút kiểm tra bản cài chỉ xác nhận CLI; nút kiểm tra kết nối mới xác nhận endpoint, key và model có hoạt động cùng nhau.

## Chạy bằng Docker

```bash
docker compose up --build
```

Mở `http://localhost:8000`. Compose chỉ publish cổng trên loopback của máy host; không đổi thành `0.0.0.0` nếu chưa cấu hình bảo vệ truy cập. Ollama phải chạy trên máy host để Docker kết nối qua `host.docker.internal:11434`. Nếu model embedding chưa có trong cache, mặc định ứng dụng không tải model âm thầm; bật `RAG_ALLOW_MODEL_DOWNLOAD=true` nếu muốn tải và lưu cache trong `model_cache/`.

Kết nối OpenCode App tự tìm server local dưới cùng tài khoản hệ điều hành; nên chạy NotebookLM trực tiếp trên máy Desktop cho chế độ này. Docker image mặc định chưa kèm OpenCode CLI cho tùy chọn CLI riêng.

## Chạy khi phát triển

Backend:

```bash
python -m pip install -r requirements.txt
uvicorn src.api.api:app --reload --port 8000
```

Frontend trong terminal khác:

```bash
cd frontend
npm install
npm run dev
```

Vite proxy các request `/api` tới `http://127.0.0.1:8000`.

## Kiểm tra

```bash
pytest -q
python -m compileall -q src tests
cd frontend && npm run lint && npm run build
```

## Cấu hình

Sao chép `.env.example` thành `.env` nếu cần tùy chỉnh. File upload giới hạn mặc định 100 MB (`RAG_MAX_UPLOAD_SIZE_MB`); loại file được kiểm tra trước khi parse. API bind vào loopback theo mặc định và CORS chỉ cho UI local. Muốn truy cập từ máy khác cần tự cấu hình reverse proxy/xác thực; không expose cổng API trực tiếp. Embedding model không tự tải khi thiếu trừ khi bật `RAG_ALLOW_MODEL_DOWNLOAD=true`. Whisper là tùy chọn vì cài đặt nó kéo theo PyTorch lớn: cài bằng `python -m pip install -r requirements-audio.txt` nếu cần phiên âm audio. OCR ảnh ngoài Docker cần Tesseract executable.

API keys được giữ trong SQLite cục bộ để tương thích với các notebook hiện có; database chưa mã hóa at-rest. Không chia sẻ hoặc đưa `storage/notebooks.db` vào bản sao lưu không bảo vệ.

## Tính năng

- Chat với nguồn tài liệu và streaming trả lời kèm citations.
- Hybrid retrieval gồm Qdrant semantic search và BM25; reranker tùy chọn.
- Nạp PDF, Office, văn bản, bảng tính, ảnh, audio, URL và transcript YouTube (tùy parser/dependency).
- Tạo study guide, summary, quiz, flashcard/SRS, mindmap, timeline, podcast, so sánh tài liệu và ghi chú.
- Chọn mô hình local hoặc cloud trong cài đặt. Các model Hugging Face thiếu trong cache không tự tải trừ khi bật `RAG_ALLOW_MODEL_DOWNLOAD=true`.

---

## 📖 HƯỚNG DẪN SỬ DỤNG CHI TIẾT

### Yêu cầu cấu hình máy

Tài nguyên cần thiết phụ thuộc vào model local được chọn. Model cloud cần kết nối mạng và API key. Có thể chạy ứng dụng local mà không tải model mới nếu embedding/LLM cần thiết đã có trong cache hoặc dịch vụ local đang chạy.

---

### Cách thao tác trên web

#### Bước 1: Tạo thẻ làm việc (Notebook)
- Ngay khi vào màn hình chính, gõ tên cho Thẻ (Ví dụ: *Luật Kinh Tế* hoặc *Giáo trình AI*) và ấn **+ Tạo Thẻ Mới**.
- Hệ thống hỗ trợ nhiều Thẻ (Notebook) độc lập. Dữ liệu Thẻ này không bị lẫn vào Thẻ kia.

#### Bước 2: Tải tài liệu lên
- Bấm vào tên Thẻ bạn vừa tạo.
- Ở cột menu bên tay trái, tìm khu vực **Nguồn (Tài liệu đã nạp)**.
- Kéo thả file PDF, DOCX, hoặc PPTX vào ô tải lên. Hệ thống sẽ mất vài giây để đọc, cắt nhỏ và phân tích nội dung lưu vào não bộ.

#### Bước 3: Tương tác với tài liệu
Ở giữa màn hình có 4 tab tính năng chính:

1. **💬 Hỏi đáp (Chat):**
   - Đặt bất kỳ câu hỏi nào liên quan đến tài liệu.
   - AI sẽ mất khoảng 4-8 giây để "đọc tài liệu" (xoay vòng tròn) và sau đó sẽ gõ chữ trả lời cực nhanh. Cuối câu trả lời sẽ có trích dẫn nguồn cụ thể (Trích từ file nào).
   
2. **📝 Tóm tắt:**
   - Ấn một nút, AI sẽ tự động đọc lướt toàn bộ tài liệu bạn đã tải lên, tóm tắt các ý chính và gạch đầu dòng những điểm quan trọng nhất.

3. **🧠 Trắc nghiệm (Quiz):**
   - AI sẽ tự động soi tài liệu và tạo ra 1 bộ câu hỏi trắc nghiệm A-B-C-D. Bạn có thể tự test kiến thức của mình và xem đáp án giải thích ngay bên dưới.

4. **⚡ Flashcards:**
   - Tạo ra các thẻ lật (Mặt trước câu hỏi - Mặt sau khái niệm) để bạn học thuộc lòng từ vựng hoặc khái niệm nhanh chóng.

---

### Xử lý lỗi thường gặp

- **Lỗi Terminal báo "Connection refused" / "Lỗi từ Backend":** 
  Kiểm tra backend ở cổng 8000 còn chạy không. Với Docker, xem log bằng `docker compose logs -f`.
  
- **Lần đầu khởi động chậm?**
  Model embedding có thể cần được tải vào RAM/VRAM. Cần cài và khởi động model provider đã chọn (ví dụ Ollama) trước khi chat.
  
- **Trình duyệt không tự mở?**
  Mở `http://localhost:8000` khi chạy Docker hoặc địa chỉ Vite được in ra khi chạy frontend dev server.

---

## Kiến trúc

```text
┌─────────────────────────────────────────────────────────────────────┐
│  Tầng Giao diện & Định tuyến API                                    │
│  ┌──────────────────────┐  ┌──────────────────────────────────┐     │
│  │  React/Vite UI       │◄─►│  FastAPI Backend (SSE Support)  │     │
│  └──────────────────────┘  └──────────┬───────────────────────┘     │
└───────────────────────────────────────┬─────────────────────────────┘
                                        ▼
┌─────────────────────────────────────────────────────────────────────┐
│  Tầng Trí Tuệ Nhân Tạo (Local AI Engine)                            │
│  ┌──────────────────────┐  ┌──────────────────────────────────┐     │
│  │ Local / Cloud LLM    │  │ Ollama, LM Studio, API providers │     │
│  │ Provider configurable│  │ Cloud requires network/API key   │     │
│  └──────────┬───────────┘  └──────────────────────────────────┘     │
└─────────────┼───────────────────────────────────────────────────────┘
              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  Tầng Xử lý Dữ liệu & RAG Pipeline                                  │
│  ┌────────────────┐  ┌───────────────┐  ┌──────────────────────┐    │
│  │ MarkItDown     │─►│ Hybrid Search │─►│ Cross-Encoder        │    │
│  │ Parser (OCR)   │  │ (Qdrant+BM25) │  │ Reranker (BGE-m3)    │    │
│  └────────────────┘  └───────────────┘  └──────────────────────┘    │
└─────────────────────────────────────────────────────────────────────┘
```

Bạn có thể thay đổi cách hệ thống hoạt động thông qua file `.env` ẩn:
- `RAG_LLM_TEMPERATURE`: Khuyên dùng 0.4 - 0.6.
- `RAG_HYBRID_INITIAL_K` và `RAG_HYBRID_RERANK_K`: Số đoạn văn lấy ra, giảm xuống sẽ đẩy nhanh tốc độ đọc.

---
Ứng dụng có thêm giao diện Streamlit legacy trong `src/interfaces/ui.py`; giao diện React là SPA được phục vụ trong cấu hình Docker.
