from types import SimpleNamespace

from src.retrieval import hybrid_search
from src.retrieval.search_engine import SearchEngine


def test_hybrid_global_search_fuses_vector_and_notebook_bm25(monkeypatch):
    class Index:
        def __init__(self, documents):
            self.documents = documents

        def search(self, _query, top_k):
            return self.documents[:top_k]

    def document(notebook_id, chunk_id, text, score):
        item = SimpleNamespace(
            chunk_id=chunk_id,
            text=text,
            metadata={"notebook_id": notebook_id, "filename": f"{notebook_id}.txt"},
        )
        return item, score

    indexes = {
        "first": Index([document("first", "shared-id", "first shared text", 4), document("first", "first-only", "first-only text", 2)]),
        "second": Index([document("second", "shared-id", "second shared text", 3)]),
    }
    monkeypatch.setattr(hybrid_search, "get_bm25_index", indexes.__getitem__)
    vector_store = SimpleNamespace(search_all=lambda _query, limit: [
        {"content": "first shared text", "score": 0.9, "metadata": {"notebook_id": "first", "chunk_id": "shared-id"}},
    ][:limit])

    results = hybrid_search.HybridSearcher(vector_store).search_all("shared", ["first", "second"], k=5)

    assert [result["metadata"]["notebook_id"] for result in results] == ["first", "second", "first"]
    assert [result["content"] for result in results] == ["first shared text", "second shared text", "first-only text"]


def test_search_engine_global_search_filters_orphaned_notebook_results():
    engine = object.__new__(SearchEngine)
    engine.hybrid_searcher = SimpleNamespace(search_all=lambda **_kwargs: [
        {"content": "Known", "metadata": {"notebook_id": "known"}},
        {"content": "Orphaned", "metadata": {"notebook_id": "deleted"}},
    ])
    engine.reranker = SimpleNamespace(rerank=lambda _query, chunks, top_k: chunks[:top_k])

    results = engine.search_all("query", ["known"], top_k=5)

    assert [item["content"] for item in results] == ["Known"]
