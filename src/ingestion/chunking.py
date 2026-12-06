from typing import List, Dict, Any, Union
from dataclasses import dataclass, field
import re
import uuid

from src.ingestion.schema import (
    DocumentNode, NodeType, HeadingNode, ParagraphNode, TableNode, CodeBlockNode
)
from src.utils.logger import logger
from src.utils.config import settings


@dataclass
class Chunk:
    """Đại diện cho 1 đoạn dữ liệu hoàn chỉnh sẵn sàng đem đi Embedding."""
    chunk_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    content: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __getitem__(self, item):
        if item == "content":
            return self.content
        elif item == "metadata":
            return self.metadata
        elif item == "chunk_id":
            return self.chunk_id
        raise KeyError(item)

    def get(self, item, default=None):
        if item == "content":
            return self.content
        elif item == "metadata":
            return self.metadata
        elif item == "chunk_id":
            return self.chunk_id
        return default


class RecursiveCharacterChunker:
    """Chia văn bản dựa trên số lượng ký tự đệ quy (Nhanh, cho CPU)."""
    def __init__(self, chunk_size: int = 1000, chunk_overlap: int = 150):
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def chunk_text(self, text: str) -> List[str]:
        words = text.split(' ')
        chunks = []
        current_chunk = []
        current_length = 0
        
        for word in words:
            word_len = len(word) + 1
            if current_length + word_len > self.chunk_size and current_length > 0:
                chunks.append(" ".join(current_chunk))
                overlap_words = []
                overlap_length = 0
                for w in reversed(current_chunk):
                    if overlap_length + len(w) + 1 <= self.chunk_overlap:
                        overlap_words.insert(0, w)
                        overlap_length += len(w) + 1
                    else:
                        break
                current_chunk = overlap_words
                current_length = overlap_length

            current_chunk.append(word)
            current_length += word_len
            
        if current_chunk:
            chunks.append(" ".join(current_chunk))
        return chunks


class AdaptiveChunker:
    """
    Hệ thống phân mảnh thông minh (Context-Aware + Buffer Merging):
    - Gom các Paragraph ngắn / List items liền kề trong cùng 1 Heading lại với nhau.
    - Bảo toàn nguyên vẹn Bảng (Table) và Khối Code (CodeBlock).
    - Tự động đính kèm Breadcrumbs (Ngữ cảnh tiêu đề cha) vào đầu mỗi Chunk.
    """
    def __init__(self, chunk_size=None, chunk_overlap=None, min_chunk_length: int = 40, embedder=None):
        self.chunk_size = chunk_size or settings.chunk_size
        self.chunk_overlap = min(settings.chunk_overlap, self.chunk_size - 1) if chunk_overlap is None else chunk_overlap
        if not 0 <= self.chunk_overlap < self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size.")
        self.min_chunk_length = min_chunk_length
        self.embedder = embedder

    def chunk_text(self, text: str) -> List[str]:
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        return RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size, chunk_overlap=self.chunk_overlap,
            separators=["\n\n", "\n", ". ", " ", ""],
        ).split_text(text)

    def process_document(self, doc_tree: DocumentNode) -> List[Chunk]:
        logger.info(f"Bắt đầu phân mảnh tài liệu (Adaptive Buffer): {getattr(doc_tree, 'title', 'Tài liệu')}")
        chunks: List[Chunk] = []
        base_meta = dict(doc_tree.metadata)
        base_meta.setdefault("source", base_meta.get("filename") or base_meta.get("source_file") or doc_tree.title)
        base_meta.setdefault("notebook_id", "default")
        base_meta.setdefault("document_id", str(uuid.uuid4()))

        def traverse(node, current_breadcrumbs, inherited):
            metadata = {**inherited, **node.metadata}
            breadcrumbs = list(current_breadcrumbs)
            if isinstance(node, HeadingNode) and node.content:
                breadcrumbs.append(node.content.strip())

            context_prefix = " > ".join(breadcrumbs)
            prefix_str = f"[{context_prefix}]\n" if context_prefix else ""

            # Bộ đệm gom các ParagraphNode liên tiếp trong cùng một cấp node
            paragraph_buffer = []

            def emit(text, meta, kind="text", split=True):
                for part in (self.chunk_text(text) if split else [text]):
                    if part.strip():
                        chunks.append(Chunk(content=f"{prefix_str}{part}", metadata={
                            **meta, "type": kind, "breadcrumbs": context_prefix,
                        }))

            def flush_paragraph_buffer():
                nonlocal paragraph_buffer
                if not paragraph_buffer:
                    return
                merged_text = "\n".join(text for text, _ in paragraph_buffer).strip()
                merged_meta = dict(paragraph_buffer[0][1])
                starts = [meta["timestamp_start"] for _, meta in paragraph_buffer if isinstance(meta.get("timestamp_start"), (int, float))]
                ends = [meta["timestamp_end"] for _, meta in paragraph_buffer if isinstance(meta.get("timestamp_end"), (int, float))]
                if starts:
                    merged_meta["timestamp_start"] = min(starts)
                if ends:
                    merged_meta["timestamp_end"] = max(ends)
                paragraph_buffer = []
                emit(merged_text, merged_meta)

            # Nếu bản thân node gốc là Paragraph/Table/Code (trường hợp không có Heading bọc ngoài)
            if isinstance(node, ParagraphNode) and node.content.strip():
                emit(node.content.strip(), metadata)

            elif isinstance(node, TableNode):
                table_content = getattr(node, "markdown", None) or node.content
                if table_content and table_content.strip():
                    emit(f"Bảng dữ liệu:\n{table_content}", metadata, "table", split=False)

            elif isinstance(node, CodeBlockNode) and node.content.strip():
                lang = getattr(node, "language", "text")
                emit(f"```{lang}\n{node.content}\n```", {**metadata, "code_language": lang}, "code", split=False)
            elif isinstance(node, HeadingNode) and not node.children:
                emit(node.content.strip(), metadata)

            # Duyệt qua các node con và gộp các ParagraphNode liên tiếp
            for child in getattr(node, "children", []):
                if isinstance(child, ParagraphNode):
                    text = child.content.strip()
                    if not text:
                        continue
                    child_meta = {**metadata, **child.metadata}
                    current_len = sum(len(value) for value, _ in paragraph_buffer)
                    if paragraph_buffer and (current_len + len(text) + 1 > self.chunk_size or child_meta.get("page") != paragraph_buffer[-1][1].get("page")):
                        flush_paragraph_buffer()
                    paragraph_buffer.append((text, child_meta))
                else:
                    # Gặp Heading mới, Table hoặc CodeBlock thì xả buffer hiện tại trước
                    flush_paragraph_buffer()
                    traverse(child, breadcrumbs, metadata)

            flush_paragraph_buffer()

        traverse(doc_tree, [], base_meta)
        for index, chunk in enumerate(chunks):
            chunk.metadata["chunk_index"] = index
        logger.info(f"Hoàn tất phân mảnh! Tổng số Chunks tạo ra: {len(chunks)}")
        return chunks
