"""Packaged demo data. Reopening the demo never duplicates its chunks."""
import json
from pathlib import Path
from src.ingestion.parsers.markdown_parser import MarkdownParser
from src.ingestion.chunking import AdaptiveChunker
from .artifact_scope import artifact_scope

LAO_CAI_NOTEBOOK_ID = "lao-cai-sample"


def seed_lao_cai_preset(session_manager, vector_store, embedder):
    nb_id = LAO_CAI_NOTEBOOK_ID
    if session_manager.get_notebook(nb_id) and session_manager.get_documents(nb_id):
        return nb_id
    filename = "Giao_Duc_Dia_Phuong_Lao_Cai_Chuan.md"
    path = Path(__file__).resolve().parents[2] / "assets" / "samples" / filename
    text = path.read_text(encoding="utf-8")
    config = session_manager.get_app_settings()
    session_manager.create_notebook(nb_id, "Khám phá Lào Cai — Sổ tay minh họa", provider=config.get("default_provider", "ollama"))
    tree = MarkdownParser().parse(text, {"filename": filename, "source_file": filename, "notebook_id": nb_id})
    chunks = AdaptiveChunker(embedder=embedder).process_document(tree)
    try:
        vector_store.delete_document_chunks(nb_id, filename)
        vector_store.index_chunks(chunks)
        session_manager.add_document(nb_id, filename)
    except Exception:
        vector_store.delete_notebook_chunks(nb_id)
        session_manager.delete_notebook(nb_id)
        raise
    facts = [
        ("Fansipan thuộc dãy núi nào?", "Hoàng Liên Sơn", "Đông Triều"),
        ("Lũng Pô gắn với con sông nào?", "Sông Hồng", "Sông Hương"),
        ("Ngoài mua bán, chợ phiên có vai trò gì?", "Giao lưu cộng đồng", "Thay thế trường học"),
        ("Du lịch cộng đồng cần đi cùng điều gì?", "Bảo vệ môi trường và bản sắc", "Bỏ qua ý kiến người dân"),
        ("Khi hai nguồn khác nhau, cần làm gì?", "Đối chiếu ngày xuất bản và nguồn gốc", "Chọn ngẫu nhiên một nguồn"),
    ]
    mindmap = {"id": "root", "name": "Khám phá Lào Cai", "children": [
        {"id": "nature", "name": "Thiên nhiên", "desc": "Hoàng Liên Sơn, Fansipan, sông Hồng"},
        {"id": "culture", "name": "Văn hóa", "desc": "Chợ phiên và tri thức cộng đồng"},
        {"id": "learning", "name": "Học tập", "desc": "Đọc nguồn, trích dẫn và kiểm chứng"},
    ]}
    timeline = {"timeline": [], "outline": [
        {"title": title, "summary": description, "subsections": []}
        for title, description in [("Thiên nhiên", "Núi cao và sông ngòi"), ("Văn hóa", "Tôn trọng cộng đồng"), ("Tự học", "Kiểm chứng thông tin")]
    ]}
    from src.api.deps import resolve_llm_config
    key, provenance = artifact_scope(session_manager.get_notebook(nb_id), resolve_llm_config(session_manager.get_notebook(nb_id)), [{"filename": filename}])
    session_manager.save_study_guide(
        nb_id, "Học liệu minh họa giới thiệu thiên nhiên, văn hóa và cách tự học có kiểm chứng. Giáo viên có thể thay bằng nguồn đã thẩm định.",
        "\n\n".join(f"**{question}**\n{answer}" for question, answer, _ in facts),
        "**Du lịch cộng đồng:** Hoạt động gắn với sinh kế và bảo tồn.\n\n**Kiểm chứng:** Đối chiếu nguồn gốc và thời điểm xuất bản.",
        quiz=[{"question": question, "options": [answer, other], "answer": 0} for question, answer, other in facts],
        flashcards=[{"front": question, "back": answer} for question, answer, _ in facts],
        mindmap=mindmap, timeline_outline=timeline, provenance=provenance,
    )
    revision = session_manager.get_source_revision(nb_id)
    for tool, data in (("mindmap", mindmap), ("timeline_outline", timeline)):
        session_manager.save_studio_report(nb_id, tool, key, json.dumps(data, ensure_ascii=False), revision)
    return nb_id
