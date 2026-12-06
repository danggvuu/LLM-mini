"""CLI using the same notebook ingestion and model configuration as the web UI."""
import asyncio
import uuid
from pathlib import Path
import typer
from rich.console import Console
from rich.markdown import Markdown

app = typer.Typer(help="NotebookLM Mini — add files, ask questions and rebuild embeddings")
console = Console()


@app.command()
def add(source: str, notebook_id: str = "default"):
    from src.api.deps import get_session_manager
    from src.api.routers.documents import _index_uploaded_file, _replace_document_chunks, ALLOWED_UPLOAD_EXTENSIONS
    from src.ingestion.parsers.web_parser import WebParser
    from src.ingestion.chunking import AdaptiveChunker
    from src.api.deps import get_vector_store
    from src.utils.config import settings
    import shutil
    sm = get_session_manager()
    sm.create_notebook(notebook_id, notebook_id)
    async def ingest():
        if source.startswith(("http://", "https://")):
            tree = WebParser().parse(source)
            filename = tree.metadata.get('title', source)
            tree.metadata.update(notebook_id=notebook_id, filename=filename)
            chunks = AdaptiveChunker().process_document(tree)
            if not chunks:
                raise ValueError("Không trích xuất được nội dung.")
            await _replace_document_chunks(get_vector_store(), sm, notebook_id, filename, chunks)
        else:
            path = Path(source)
            if path.suffix.lower() not in ALLOWED_UPLOAD_EXTENSIONS:
                raise ValueError("Định dạng chưa được hỗ trợ.")
            settings.upload_dir.mkdir(parents=True, exist_ok=True)
            target = settings.upload_dir / f"{uuid.uuid4().hex}_{path.name}"
            shutil.copyfile(path, target)
            chunks = await _index_uploaded_file(notebook_id, path.name, str(target), sm)
        return len(chunks)
    console.print(f"Đã nạp {asyncio.run(ingest())} đoạn vào {notebook_id}.")


@app.command()
def ask(question: str, notebook_id: str = "default"):
    from src.api.deps import get_session_manager, get_notebook_engines
    notebook = get_session_manager().get_notebook(notebook_id)
    if not notebook:
        raise typer.BadParameter("Sổ tay không tồn tại. Dùng lệnh add trước.")
    engines = get_notebook_engines(notebook_id)
    context, _ = engines['search'].retrieve(question, notebook_id)
    prompt = engines['llm'].build_rag_prompt(question, context)
    console.print(Markdown(engines['llm'].generate_text(prompt, **engines['llm_kwargs'])))


@app.command()
def reindex():
    """Rebuild dense embeddings into a new collection, preserving the old collection."""
    from src.ingestion.indexing import reindex_embeddings
    count = reindex_embeddings()
    console.print(f"Đã chuyển {count} đoạn sang chỉ mục embedding mới. Bản cũ vẫn được giữ.")


if __name__ == '__main__':
    app()
