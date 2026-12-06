"""
Hybrid Search — Tầng Truy xuất Lai
Chạy song song Semantic (Qdrant) và Keyword (BM25),
sau đó kết hợp kết quả bằng Reciprocal Rank Fusion (RRF).
"""
import logging
import hashlib
from typing import List, Dict, Any
from concurrent.futures import ThreadPoolExecutor

from ..utils.config import settings
from ..ingestion.indexing import VectorStoreManager
from .bm25_index import get_bm25_index

logger = logging.getLogger(__name__)

RRF_K = 60

def _semantic_search(
    query: str,
    k: int,
    notebook_id: str,
    vector_store: VectorStoreManager,
    selected_documents=None,
) -> List[Dict[str, Any]]:
    return vector_store.search(query=query, limit=k, notebook_id=notebook_id,
                               **({"selected_documents": selected_documents} if selected_documents is not None else {}))

def _bm25_search(query: str, k: int, notebook_id: str, selected_documents=None) -> List[Dict[str, Any]]:
    bm25_index = get_bm25_index(notebook_id)

    if bm25_index.is_empty:
        return []

    results = bm25_index.search(query, top_k=k, **({"selected_documents": selected_documents} if selected_documents is not None else {}))

    formatted_results = []
    for doc, score in results:
        meta = dict(doc.metadata or {})
        meta["chunk_id"] = doc.chunk_id
        formatted_results.append({
            "score": float(score),
            "content": doc.text,
            "metadata": meta
        })
    return formatted_results

def _reciprocal_rank_fusion(
    semantic_results: List[Dict[str, Any]],
    bm25_results: List[Dict[str, Any]],
    k: int = RRF_K,
) -> List[Dict[str, Any]]:
    """
    Kết hợp kết quả bằng Reciprocal Rank Fusion (RRF).
    RRF_score(d) = Σ 1 / (k + rank_i(d))
    """
    rrf_scores = {}
    chunk_map = {}

    def get_chunk_id(chunk):
        meta_id = chunk.get("metadata", {}).get("chunk_id")
        if meta_id:
            return str(meta_id)
        content_bytes = chunk.get("content", "").encode("utf-8", errors="ignore")
        return hashlib.md5(content_bytes).hexdigest()

    for rank, chunk in enumerate(semantic_results, start=1):
        cid = get_chunk_id(chunk)
        rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (k + rank)
        if cid not in chunk_map:
            chunk_map[cid] = chunk

    for rank, chunk in enumerate(bm25_results, start=1):
        cid = get_chunk_id(chunk)
        rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (k + rank)
        if cid not in chunk_map:
            chunk_map[cid] = chunk

    sorted_ids = sorted(rrf_scores.keys(), key=lambda cid: rrf_scores[cid], reverse=True)

    fused = []
    for cid in sorted_ids:
        chunk = chunk_map[cid].copy()
        chunk["score"] = rrf_scores[cid]
        fused.append(chunk)

    return fused


def _chunk_key(chunk: Dict[str, Any]) -> str:
    metadata = chunk.get("metadata", {})
    chunk_id = metadata.get("chunk_id") or hashlib.md5(
        chunk.get("content", "").encode("utf-8", errors="ignore")
    ).hexdigest()
    return f"{metadata.get('notebook_id', '')}:{chunk_id}"

class HybridSearcher:
    def __init__(self, vector_store: VectorStoreManager):
        self.vector_store = vector_store

    def search(
        self,
        query: str,
        k: int = 15,
        notebook_id: str = "default",
        selected_documents=None,
    ) -> List[Dict[str, Any]]:
        search_k = k or settings.hybrid_initial_k
        if selected_documents == []:
            return []

        with ThreadPoolExecutor(max_workers=2) as executor:
            semantic_future = executor.submit(
                _semantic_search, query, search_k, notebook_id, self.vector_store,
                **({"selected_documents": selected_documents} if selected_documents is not None else {}),
            )
            bm25_future = executor.submit(
                _bm25_search, query, settings.bm25_top_k, notebook_id,
                **({"selected_documents": selected_documents} if selected_documents is not None else {}),
            )

            outcomes = []
            errors = []
            for name, future in (("vector", semantic_future), ("BM25", bm25_future)):
                try:
                    outcomes.append(future.result())
                except Exception as exc:
                    logger.warning("%s search unavailable: %s", name, exc)
                    errors.append(exc)
                    outcomes.append([])
            if len(errors) == 2:
                raise RuntimeError("Không thể truy xuất nguồn. Kiểm tra chỉ mục rồi thử lại.") from errors[0]
            semantic_results, bm25_results = outcomes

        return _reciprocal_rank_fusion(semantic_results, bm25_results)

    def search_all(
        self,
        query: str,
        notebook_ids: List[str],
        k: int = 20,
    ) -> List[Dict[str, Any]]:
        """Fuse one collection-wide vector search with each notebook's BM25 ranking."""
        scores = {}
        chunk_map = {}

        try:
            semantic_results = self.vector_store.search_all(query, limit=k)
        except Exception as exc:
            logger.warning("Collection-wide vector search failed: %s", exc)
            semantic_results = []

        for rank, chunk in enumerate(semantic_results, start=1):
            key = _chunk_key(chunk)
            scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank)
            chunk_map.setdefault(key, chunk)

        for notebook_id in notebook_ids:
            try:
                index = get_bm25_index(notebook_id)
                for rank, (document, score) in enumerate(index.search(query, top_k=k), start=1):
                    metadata = dict(document.metadata or {})
                    metadata.setdefault("notebook_id", notebook_id)
                    metadata.setdefault("chunk_id", document.chunk_id)
                    chunk = {"score": float(score), "content": document.text, "metadata": metadata}
                    key = _chunk_key(chunk)
                    scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank)
                    chunk_map.setdefault(key, chunk)
            except Exception as exc:
                logger.warning("BM25 search failed for notebook %s: %s", notebook_id, exc)

        return [
            {**chunk_map[key], "score": score}
            for key, score in sorted(scores.items(), key=lambda item: item[1], reverse=True)
        ]
