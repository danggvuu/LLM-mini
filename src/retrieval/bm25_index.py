"""
RankBM25 Inverted Index â€” Táº§ng Kho Tri thá»©c
In-memory BM25 keyword search with disk persistence.
"""
import json
import logging
import pickle
import re
import os
import tempfile
import threading
from functools import wraps
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from cachetools import LRUCache
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)
from src.utils.source_scope import document_matches


def synchronized(operation):
    @wraps(operation)
    def locked(self, *args, **kwargs):
        with self._lock:
            return operation(self, *args, **kwargs)
    return locked


@dataclass
class BM25Document:
    """A document stored in the BM25 index."""
    chunk_id: str
    text: str
    metadata: Dict


class BM25Index:
    """
    RankBM25 inverted index on RAM.
    Builds index from text chunks and supports keyword search.
    Persists/loads from disk via pickle.
    """

    def __init__(self, persist_dir: Optional[Path] = None):
        self._documents: List[BM25Document] = []
        self._bm25 = None
        self._persist_dir = persist_dir
        self._lock = threading.RLock()
        if persist_dir:
            persist_dir.mkdir(parents=True, exist_ok=True)

    @property
    def is_empty(self) -> bool:
        return len(self._documents) == 0

    @property
    def size(self) -> int:
        return len(self._documents)

    def _tokenize(self, text: str) -> List[str]:
        """Simple whitespace tokenizer with lowercasing."""
        import re
        # Split on non-alphanumeric (keeping Vietnamese characters)
        tokens = re.findall(r'\w+', text.lower())
        return tokens

    @synchronized
    def build(self, documents: List[BM25Document]) -> None:
        """Build BM25 index from a list of documents."""
        from rank_bm25 import BM25Okapi

        self._documents = list(documents)
        if not documents:
            self._bm25 = None
            logger.info("BM25 index built with 0 documents (empty).")
            return

        tokenized_corpus = [self._tokenize(doc.text) for doc in documents]
        self._bm25 = BM25Okapi(tokenized_corpus)
        logger.info("BM25 index built with %d documents.", len(documents))

    @synchronized
    def add_documents(self, documents: List[BM25Document]) -> None:
        """Add documents to the index and rebuild."""
        if not documents:
            return
        by_id = {str(doc.chunk_id): doc for doc in self._documents}
        by_id.update((str(doc.chunk_id), doc) for doc in documents)
        self.build(list(by_id.values()))

    @synchronized
    def remove_document(self, filename: str) -> None:
        """Remove a specific document from the index and rebuild."""
        original_count = len(self._documents)
        target = str(filename)
        def belongs_to_file(doc: BM25Document) -> bool:
            return document_matches(doc.metadata or {}, [target])

        self._documents = [doc for doc in self._documents if not belongs_to_file(doc)]
        if len(self._documents) < original_count:
            self.build(self._documents)
            logger.info("Removed %d chunks for %s from BM25 index.", original_count - len(self._documents), filename)

    @synchronized
    def search(self, query: str, top_k: int = 15, selected_documents=None) -> List[Tuple[BM25Document, float]]:
        """Search the BM25 index. Returns list of (document, score) tuples."""
        if self._bm25 is None or not self._documents:
            return []

        tokenized_query = self._tokenize(query)
        scores = self._bm25.get_scores(tokenized_query)

        # Get top-k indices sorted by score descending
        words = set(tokenized_query)
        scored_indices = sorted(
            ((idx, max(float(score), 1e-9)) for idx, score in enumerate(scores)
             if document_matches(self._documents[idx].metadata, selected_documents)
             and words.intersection(self._tokenize(self._documents[idx].text))),
            key=lambda x: x[1], reverse=True,
        )[:top_k]

        return [
            (self._documents[idx], float(score))
            for idx, score in scored_indices
            if score > 0
        ]

    @synchronized
    def save(self) -> None:
        """Persist the index to disk."""
        if self._persist_dir is None:
            return

        index_path = self._persist_dir / "bm25_index.pkl"
        docs_path = self._persist_dir / "bm25_docs.json"

        try:
            # Save documents as JSON for portability
            docs_data = [
                {"chunk_id": d.chunk_id, "text": d.text, "metadata": d.metadata}
                for d in self._documents
            ]
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._persist_dir, delete=False) as output:
                    temporary = output.name
                    json.dump(docs_data, output, ensure_ascii=False)
                os.replace(temporary, docs_path)
                index_path.unlink(missing_ok=True)
            finally:
                if temporary and os.path.exists(temporary):
                    os.unlink(temporary)

            logger.info("BM25 index saved to %s (%d docs).", self._persist_dir, len(self._documents))
        except Exception as exc:
            logger.error("Failed to save BM25 index: %s", exc)
            raise

    @synchronized
    def load(self) -> bool:
        """Load index from disk. Returns True if successful."""
        if self._persist_dir is None:
            return False

        index_path = self._persist_dir / "bm25_index.pkl"
        docs_path = self._persist_dir / "bm25_docs.json"

        if not docs_path.exists():
            return False

        try:
            docs_data = json.loads(docs_path.read_text(encoding="utf-8"))
            self._documents = [
                BM25Document(
                    chunk_id=d["chunk_id"],
                    text=d["text"],
                    metadata=d["metadata"],
                )
                for d in docs_data
            ]

            # JSON is the sole authority; never deserialize a legacy pickle.
            self.build(self._documents)

            logger.info("BM25 index loaded from %s (%d docs).", self._persist_dir, len(self._documents))
            return True
        except Exception as exc:
            logger.error("Failed to load BM25 index: %s", exc)
            return False

    @synchronized
    def clear(self) -> None:
        """Clear the index."""
        self._documents.clear()
        self._bm25 = None
        logger.info("BM25 index cleared.")


# Module-level singletons per notebook
_indexes: LRUCache = LRUCache(maxsize=10)
_indexes_lock = threading.RLock()


def _notebook_index_dir(notebook_id: str) -> Path:
    """Resolve an index directory for a single safe notebook identifier."""
    value = str(notebook_id or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError("notebook_id must contain only letters, digits, '_' or '-'.")
    from src.utils.config import settings
    root = settings.bm25_dir.resolve()
    target = (root / value).resolve()
    if target.parent != root:
        raise ValueError("Invalid notebook index path.")
    return target

def get_bm25_index(notebook_id: str) -> BM25Index:
    """Get or create the BM25 index instance for a specific notebook."""
    global _indexes
    with _indexes_lock:
        if notebook_id not in _indexes:
            notebook_dir = _notebook_index_dir(notebook_id)
            index = BM25Index(persist_dir=notebook_dir)
            index.load()
            _indexes[notebook_id] = index
        return _indexes[notebook_id]

def delete_bm25_folder(notebook_id: str):
    """Delete the BM25 index directory and remove from memory."""
    import shutil
    global _indexes
    
    if notebook_id in _indexes:
        del _indexes[notebook_id]
        
    try:
        notebook_dir = _notebook_index_dir(notebook_id)
    except ValueError as exc:
        logger.error("Refusing unsafe BM25 folder deletion: %s", exc)
        return
    if notebook_dir.exists():
        try:
            shutil.rmtree(notebook_dir)
            logger.info("Deleted BM25 directory: %s", notebook_dir)
        except Exception as exc:
            logger.error("Failed to delete BM25 directory %s: %s", notebook_dir, exc)
