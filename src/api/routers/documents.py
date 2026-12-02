import os
import asyncio
import hashlib
import json
import re
import uuid
import weakref
from pathlib import Path
import logging
from fastapi import APIRouter, File, UploadFile, BackgroundTasks, Form, HTTPException, Request, Depends
from starlette.concurrency import run_in_threadpool

from src.ingestion.parsers.markitdown_parser import MarkItDownParser
from src.ingestion.parsers.web_parser import WebParser
from src.ingestion.chunking import AdaptiveChunker
from src.learning.doc_comparator import DocComparator
from src.learning.critique_generator import CritiqueAndActionGenerator
from src.llm.llm_client import validate_generated_text
from src.api.deps import (
    get_session_manager,
    get_embedder,
    get_vector_store,
    get_llm_engine,
    get_notebook_engines,
    resolve_llm_config,
    get_notebook_id,
    IngestTextRequest,
    CompareDocsRequest,
    StudioFilterRequest,
    select_notebook_documents,
    queue_study_guide,
)
from src.utils.config import settings

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Documents & Ingestion"])
_REPORT_LOCKS = weakref.WeakValueDictionary()

ALLOWED_UPLOAD_EXTENSIONS = {
    ".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".csv", ".txt", ".md", ".html", ".htm",
    ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".png", ".jpg", ".jpeg", ".webp", ".bmp"
}


def _validate_notebook_id(notebook_id: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", notebook_id or ""):
        raise HTTPException(status_code=400, detail="notebook_id không hợp lệ.")


def _safe_filename(filename: str) -> str:
    """Return a stable display filename without path traversal components."""
    name = Path(filename or "document").name
    name = re.sub(r"[^\w. ()-]", "_", name, flags=re.UNICODE).strip(" .")
    return name or "document"


async def _save_upload(file: UploadFile) -> tuple[str, str]:
    display_name = _safe_filename(file.filename or "document")
    suffix = Path(display_name).suffix.lower()
    if suffix not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(status_code=415, detail=f"Định dạng {suffix or '(không có phần mở rộng)'} chưa được hỗ trợ.")

    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    file_path = settings.upload_dir / f"{uuid.uuid4().hex}_{display_name}"
    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    total = 0
    try:
        with file_path.open("wb") as output:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    output.close()
                    file_path.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail=f"Tệp vượt quá giới hạn {settings.max_upload_size_mb} MB.")
                output.write(chunk)
    finally:
        await file.close()
    return display_name, str(file_path)


async def _replace_document_chunks(store, sm, notebook_id, filename, chunks, file_path=None):
    old_file_path = sm.get_document_storage_path(notebook_id, filename)
    old_records = await run_in_threadpool(store.get_document_chunk_records, notebook_id, filename)
    try:
        await run_in_threadpool(store.delete_document_chunks, notebook_id, filename)
        await run_in_threadpool(store.index_chunks, chunks)
        sm.add_document(notebook_id, filename, file_path=file_path)
    except Exception:
        try:
            await run_in_threadpool(store.delete_document_chunks, notebook_id, filename)
            if old_records:
                await run_in_threadpool(store.index_chunks, old_records)
        except Exception:
            logger.exception("Không thể khôi phục index cũ cho %s/%s", notebook_id, filename)
        raise
    if old_file_path and old_file_path != file_path:
        sm._delete_managed_upload(old_file_path)


async def _index_uploaded_file(notebook_id: str, display_filename: str, file_path: str, sm):
    """Parse and index one upload, cleaning the new file if ingestion fails."""
    committed = False
    try:
        lower_name = display_filename.lower()
        if lower_name.endswith((".mp3", ".wav", ".flac", ".ogg", ".m4a")):
            from src.ingestion.parsers.audio_parser import AudioParser
            parser = AudioParser()
        elif lower_name.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
            from src.ingestion.parsers.image_parser import ImageParser
            ollama_url = sm.get_app_settings().get("ollama_base_url", "http://localhost:11434")
            parser = ImageParser(ollama_url=ollama_url)
        else:
            parser = MarkItDownParser()

        tree = await run_in_threadpool(parser.parse, file_path)
        tree.metadata["notebook_id"] = notebook_id
        embedder = await run_in_threadpool(get_embedder)
        chunker = AdaptiveChunker(embedder=embedder)
        chunks = await run_in_threadpool(chunker.process_document, tree)
        if not chunks:
            raise HTTPException(status_code=400, detail="Không trích xuất được nội dung từ tài liệu. Vui lòng kiểm tra tệp rồi thử lại.")
        for chunk in chunks:
            chunk["metadata"]["notebook_id"] = notebook_id
            chunk["metadata"]["filename"] = display_filename

        store = await run_in_threadpool(get_vector_store)
        await _replace_document_chunks(store, sm, notebook_id, display_filename, chunks, file_path)
        committed = True
        return chunks
    except Exception:
        if not committed:
            Path(file_path).unlink(missing_ok=True)
        raise

@router.get("/api/notebooks/{notebook_id}/documents")
def get_documents(notebook_id: str):
    _validate_notebook_id(notebook_id)
    sm = get_session_manager()
    return sm.get_documents(notebook_id)

@router.delete("/api/notebooks/{notebook_id}/documents")
def delete_document(notebook_id: str, filename: str):
    _validate_notebook_id(notebook_id)
    sm = get_session_manager()
    if not sm.get_notebook(notebook_id):
        raise HTTPException(status_code=404, detail="Notebook not found")
    store = get_vector_store()
    store.delete_document_chunks(notebook_id, filename)
    sm.delete_document(notebook_id, filename)
    return {"status": "success"}

@router.get("/api/notebooks/{notebook_id}/documents/preview")
def preview_document(notebook_id: str, filename: str):
    _validate_notebook_id(notebook_id)
    """Trích xuất và xem trước nội dung văn bản thô cùng số chunk của tài liệu."""
    sm = get_session_manager()
    notebook = sm.get_notebook(notebook_id)
    if not notebook:
        raise HTTPException(status_code=404, detail="Notebook not found")
    
    store = get_vector_store()
    from qdrant_client.http.models import Filter, FieldCondition, MatchValue
    try:
        res, _ = store.client.scroll(
            collection_name=store.collection_name,
            scroll_filter=Filter(
                must=[
                    FieldCondition(key="notebook_id", match=MatchValue(value=notebook_id))
                ],
                should=[
                    FieldCondition(key="filename", match=MatchValue(value=filename)),
                    FieldCondition(key="source_file", match=MatchValue(value=filename)),
                    FieldCondition(key="title", match=MatchValue(value=filename)),
                    FieldCondition(key="source_url", match=MatchValue(value=filename))
                ]
            ),
            limit=50,
            with_payload=True
        )
        chunks = [p.payload.get("content", "") for p in res if p.payload]
        total_chars = sum(len(c) for c in chunks)
        preview_text = "\n\n--- [Đoạn phân đoạn] ---\n\n".join(chunks[:15])
        return {
            "filename": filename,
            "chunk_count": len(chunks),
            "character_count": total_chars,
            "preview_text": preview_text or "Chưa tìm thấy đoạn trích xuất văn bản."
        }
    except Exception as e:
        logger.error(f"Lỗi preview document: {e}")
        return {
            "filename": filename,
            "chunk_count": 0,
            "character_count": 0,
            "preview_text": f"Không thể tải nội dung xem trước: {e}"
        }

@router.post("/api/ingest/url")
async def ingest_url(background_tasks: BackgroundTasks, notebook_id: str = Form(...), url: str = Form(...)):
    """Nạp dữ liệu từ URL hoặc Video YouTube."""
    sm = get_session_manager()
    _validate_notebook_id(notebook_id)
    if not sm.get_notebook(notebook_id):
        raise HTTPException(status_code=404, detail="Notebook not found")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="URL phải bắt đầu bằng http:// hoặc https://.")
    parser = WebParser()
    try:
        tree = await run_in_threadpool(parser.parse, url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    tree.metadata["notebook_id"] = notebook_id
    
    filename = tree.metadata.get("title", url)
    embedder = await run_in_threadpool(get_embedder)
    chunker = AdaptiveChunker(embedder=embedder)
    chunks = await run_in_threadpool(chunker.process_document, tree)
    if not chunks:
        raise HTTPException(status_code=400, detail="Không trích xuất được nội dung từ nguồn này.")
    
    for chunk in chunks:
        chunk["metadata"]["notebook_id"] = notebook_id
        chunk["metadata"]["filename"] = filename
    
    store = await run_in_threadpool(get_vector_store)
    await _replace_document_chunks(store, sm, notebook_id, filename, chunks)
    
    queue_study_guide(background_tasks, sm, notebook_id)
    
    return {"status": "success", "chunks_indexed": len(chunks)}

@router.post("/api/ingest/upload")
async def upload_file(
    background_tasks: BackgroundTasks,
    notebook_id: str = Form(...), 
    file: UploadFile = File(...)
):
    sm = get_session_manager()
    _validate_notebook_id(notebook_id)
    if not sm.get_notebook(notebook_id):
        raise HTTPException(status_code=404, detail="Notebook not found")
    display_filename, file_path = await _save_upload(file)
    chunks = await _index_uploaded_file(notebook_id, display_filename, file_path, sm)
    
    queue_study_guide(background_tasks, sm, notebook_id)
    
    return {"status": "success", "filename": display_filename, "chunks_indexed": len(chunks)}

@router.post("/api/ingest/text")
async def ingest_raw_text(background_tasks: BackgroundTasks, req: IngestTextRequest):
    """Nạp dữ liệu trực tiếp từ văn bản/ghi chú người dùng dán vào (Copy-Paste Text)."""
    if not req.text or not req.text.strip():
        raise HTTPException(status_code=400, detail="Nội dung văn bản không được để trống.")
    
    sm = get_session_manager()
    notebook = sm.get_notebook(req.notebook_id)
    if not notebook:
        raise HTTPException(status_code=404, detail="Notebook not found")

    from src.ingestion.parsers.text_parser import TextParser
    parser = TextParser()
    doc_title = (req.title.strip() if req.title and req.title.strip() else f"Ghi chú văn bản ({len(req.text)} ký tự)")
    if not doc_title.endswith(".txt") and not doc_title.endswith(".md"):
        doc_title += ".txt"

    tree = parser.parse(req.text, source_metadata={"filename": doc_title, "notebook_id": req.notebook_id})
    embedder = await run_in_threadpool(get_embedder)
    chunker = AdaptiveChunker(embedder=embedder)
    chunks = await run_in_threadpool(chunker.process_document, tree)
    if not chunks:
        raise HTTPException(status_code=400, detail="Văn bản quá ngắn hoặc không có nội dung để lập chỉ mục.")

    for chunk in chunks:
        chunk["metadata"]["notebook_id"] = req.notebook_id
        chunk["metadata"]["filename"] = doc_title

    store = await run_in_threadpool(get_vector_store)
    await _replace_document_chunks(store, sm, req.notebook_id, doc_title, chunks)

    queue_study_guide(background_tasks, sm, req.notebook_id)

    return {"status": "success", "filename": doc_title, "chunks_indexed": len(chunks)}

@router.post("/api/notebooks/{notebook_id}/documents/compare")
async def compare_documents_endpoint(notebook_id: str, req: CompareDocsRequest):
    """So sánh và đối chiếu nội dung giữa 2 hoặc nhiều tài liệu."""
    sm = get_session_manager()
    notebook = sm.get_notebook(notebook_id)
    if not notebook:
        raise HTTPException(status_code=404, detail="Notebook not found")
        
    if len(set(req.filenames)) < 2:
        raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất 2 tài liệu để so sánh.")
    select_notebook_documents(sm, notebook_id, req.filenames)

    try:
        vs = await run_in_threadpool(get_vector_store)
        docs_data = []
        for fname in req.filenames:
            chunks = await run_in_threadpool(vs.get_chunks_by_document, notebook_id, fname)
            text = "\n".join(chunks[:20])
            if not text.strip():
                raise ValueError(f"Không tìm thấy nội dung trong nguồn {fname}. Vui lòng nạp lại tài liệu.")
            docs_data.append({"filename": fname, "text": text})

        provider, model_name, api_key, base_url, is_private = resolve_llm_config(notebook)
        llm = get_llm_engine()
        comparator = DocComparator(llm, sm)
        comparison_markdown = await run_in_threadpool(
            comparator.compare,
            notebook_id=notebook_id,
            docs_data=docs_data,
            focus_topic=req.focus_topic or "",
            is_private=is_private,
            provider=provider,
            model_name=model_name,
            api_key=api_key,
            base_url=base_url
        )
        return {"status": "success", "comparison": comparison_markdown, "filenames": req.filenames}
    except Exception as e:
        logger.error(f"Lỗi so sánh tài liệu: {e}")
        raise HTTPException(status_code=400, detail=f"Không thể so sánh tài liệu: {str(e)}")

@router.get("/api/documents/chunks")
@router.get("/api/notebooks/{notebook_id}/documents/chunks")
async def get_document_chunks(
    source: str,
    notebook_id: str = Depends(get_notebook_id),
    request: Request = None
):
    """Xem toàn bộ các đoạn (chunks) đã bóc tách của 1 tài liệu cụ thể."""
    target_nb = notebook_id
    if (not target_nb or target_nb == "default") and request:
        if request.query_params.get("notebook_id"):
            target_nb = request.query_params.get("notebook_id")
        elif request.headers.get("x-notebook-id"):
            target_nb = request.headers.get("x-notebook-id")
    _validate_notebook_id(target_nb)
    if not get_session_manager().get_notebook(target_nb):
        raise HTTPException(status_code=404, detail="Notebook not found")
    engines = await run_in_threadpool(get_notebook_engines, target_nb)
    all_chunks = await run_in_threadpool(engines["store"].get_all_chunks, limit=500, notebook_id=target_nb)
    matched = [
        {
            "chunk_id": c.get("chunk_id", ""),
            "content": c.get("content", ""),
            "page": c.get("metadata", {}).get("page", 1),
            "breadcrumbs": c.get("metadata", {}).get("breadcrumbs", ""),
            "type": c.get("metadata", {}).get("type", "text")
        }
        for c in all_chunks
        if c.get("metadata", {}).get("source") == source
        or c.get("metadata", {}).get("filename") == source
        or c.get("metadata", {}).get("source_file") == source
        or c.get("metadata", {}).get("title") == source
    ]
    if not matched:
        raw_chunks = await run_in_threadpool(engines["store"].get_chunks_by_document, target_nb, source, limit=500)
        matched = [
            {
                "chunk_id": f"fb-{i}",
                "content": rc,
                "page": 1,
                "breadcrumbs": "",
                "type": "text"
            }
            for i, rc in enumerate(raw_chunks)
        ]
    return {"source": source, "total_chunks": len(matched), "chunks": matched}

async def _create_studio_report(tool, req, notebook_id, request):
    target_nb = req.notebook_id or notebook_id
    if (not target_nb or target_nb == "default") and request:
        if request.query_params.get("notebook_id"):
            target_nb = request.query_params.get("notebook_id")
        elif request.headers.get("x-notebook-id"):
            target_nb = request.headers.get("x-notebook-id")
    _validate_notebook_id(target_nb)
    sm = get_session_manager()
    lock_key = (asyncio.get_running_loop(), sm.db_path, target_nb, tool)
    lock = _REPORT_LOCKS.setdefault(lock_key, asyncio.Lock())
    async with lock:
        notebook = sm.get_notebook(target_nb)
        if not notebook:
            raise HTTPException(status_code=404, detail="Notebook not found")
        selected = sorted(set(req.selected_documents)) if req.selected_documents is not None else None
        docs = select_notebook_documents(sm, target_nb, selected if selected is not None else ([req.source_filter] if req.source_filter else None))
        source_filter = req.source_filter or (selected[0] if selected and len(selected) == 1 else None)
        revision = sm.get_source_revision(target_nb)
        provider, model_name, api_key, base_url, is_private = resolve_llm_config(notebook)
        # Store only a digest of the configuration, never credentials. A cache
        # hit does not initialize the vector store, embedder or LLM engines.
        cache_key = hashlib.sha256(json.dumps({
            "version": 1, "revision": revision, "sources": sorted(doc["filename"] for doc in docs),
            "selection": selected, "source_filter": source_filter,
            "model": [provider, model_name, base_url, api_key, is_private],
        }, sort_keys=True).encode("utf-8")).hexdigest()
        if not req.force_regenerate:
            cached = sm.get_studio_report(target_nb, tool, cache_key)
            if cached:
                return {**cached, "cached": True}
        llm = await run_in_threadpool(get_llm_engine)
        store = await run_in_threadpool(get_vector_store)
        generator = CritiqueAndActionGenerator(llm, store, sm, notebook_id=target_nb)
        operation = generator.generate_critique if tool == "critique" else generator.generate_action_plan
        try:
            result = await run_in_threadpool(
                operation, source_filter=source_filter, selected_documents=selected,
                provider=provider, model_name=model_name, api_key=api_key, base_url=base_url, is_private=is_private,
            )
            if result.get("error"):
                raise HTTPException(status_code=400, detail=result["error"])
            content = validate_generated_text(result.get("content", ""))
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        saved = sm.save_studio_report(target_nb, tool, cache_key, content, revision)
        if not saved:
            raise HTTPException(status_code=409, detail="Nguồn tài liệu đã thay đổi. Vui lòng mở lại báo cáo.")
        return {**saved, "cached": False}


@router.post("/api/studio/critique")
@router.post("/api/notebooks/{notebook_id}/studio/critique")
async def create_critique(
    req: StudioFilterRequest = StudioFilterRequest(),
    notebook_id: str = Depends(get_notebook_id),
    request: Request = None
):
    """Mở báo cáo đã lưu hoặc tạo phản biện mới khi cần."""
    return await _create_studio_report("critique", req, notebook_id, request)

@router.post("/api/studio/action-plan")
@router.post("/api/notebooks/{notebook_id}/studio/action-plan")
async def create_action_plan(
    req: StudioFilterRequest = StudioFilterRequest(),
    notebook_id: str = Depends(get_notebook_id),
    request: Request = None
):
    """Mở kế hoạch đã lưu hoặc tạo kế hoạch mới khi cần."""
    return await _create_studio_report("action_plan", req, notebook_id, request)
