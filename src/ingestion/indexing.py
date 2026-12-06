"""Persistent dense retrieval with ordered, paginated source records."""

import hashlib
import json
import logging
import os
import tempfile
import uuid
from collections import defaultdict
from qdrant_client import QdrantClient, models
from src.utils.config import settings
from src.utils.source_scope import SOURCE_FIELDS, chunk_order, document_matches

logger = logging.getLogger(__name__)


class VectorStoreManager:
    def __init__(self, embedder=None, notebook_id="default"):
        if embedder is None:
            from .embedding import LocalEmbedder
            embedder = LocalEmbedder()
        self.embedder = embedder
        self.notebook_id = notebook_id
        self.collection_name = settings.qdrant_collection
        self.vector_size = len(embedder.embed_query("dimension probe"))
        identity = getattr(embedder, "identity", {"model": getattr(embedder, "model_name", type(embedder).__name__)})
        self.embedding_identity = {**identity, "dimensions": self.vector_size}
        settings.storage_dir.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(self.collection_name.encode()).hexdigest()[:16]
        self._manifest = settings.storage_dir / f"embedding-{key}.json"
        previous = json.loads(self._manifest.read_text()) if self._manifest.exists() else {}
        self.collection_name = previous.get("collection", self.collection_name)
        self.client = QdrantClient(path=str(settings.storage_dir))
        try:
            self._init_collection()
        except Exception:
            self.client.close()
            raise

    def _init_collection(self):
        if self.client.collection_exists(self.collection_name):
            config = self.client.get_collection(self.collection_name).config.params.vectors
            previous = json.loads(self._manifest.read_text()) if self._manifest.exists() else None
            if previous:
                previous = {key: value for key, value in previous.items() if key != "collection"}
            if config.size != self.vector_size or (previous is not None and previous != self.embedding_identity):
                raise RuntimeError(
                    "Embedding model không khớp chỉ mục đã lưu. Dữ liệu cũ được giữ nguyên. "
                    "Khôi phục cấu hình embedding cũ hoặc chạy: python -m src.interfaces.cli reindex"
                )
            if previous is None:
                logger.warning("Chỉ mục cũ chưa có thông tin model; xác nhận số chiều và ghi nhận model hiện tại.")
        else:
            self.client.create_collection(self.collection_name, vectors_config=models.VectorParams(size=self.vector_size, distance=models.Distance.COSINE))
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=settings.storage_dir, encoding="utf-8", delete=False) as output:
                temporary = output.name
                json.dump({**self.embedding_identity, "collection": self.collection_name}, output)
            os.replace(temporary, self._manifest)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _filter(notebook_id=None, filenames=None):
        must = [models.FieldCondition(key="notebook_id", match=models.MatchValue(value=notebook_id))] if notebook_id else []
        if filenames is not None:
            must.append(models.Filter(should=[
                models.FieldCondition(key=key, match=models.MatchAny(any=list(filenames)))
                for key in SOURCE_FIELDS
            ]))
        return models.Filter(must=must) if must else None

    @staticmethod
    def _record(point):
        payload = point.payload or {}
        return {"chunk_id": str(point.id), "content": payload.get("content", ""),
                "metadata": {**{key: value for key, value in payload.items() if key != "content"}, "chunk_id": str(point.id)}}

    def _records(self, notebook_id=None, filenames=None):
        records, offset = [], None
        while True:
            page, offset = self.client.scroll(
                collection_name=self.collection_name, scroll_filter=self._filter(notebook_id, filenames),
                offset=offset, limit=256, with_payload=True, with_vectors=False,
            )
            records.extend(self._record(point) for point in page)
            if offset is None:
                break
        return sorted(records, key=chunk_order)

    def index_chunks(self, chunks):
        if not chunks:
            return
        texts = [chunk["content"] for chunk in chunks]
        embeddings = self.embedder.embed_documents(texts)
        if len(embeddings) != len(chunks) or any(len(vector) != getattr(self, "vector_size", len(vector)) for vector in embeddings):
            raise ValueError("Embedding trả về số lượng hoặc số chiều vector không hợp lệ.")
        points, keyword_records = [], defaultdict(list)
        from src.retrieval.bm25_index import get_bm25_index, BM25Document
        for chunk, vector in zip(chunks, embeddings):
            metadata = dict(chunk.get("metadata", {}))
            notebook_id = metadata.setdefault("notebook_id", self.notebook_id)
            chunk_id = str(chunk.get("chunk_id") or uuid.uuid4())
            # JSON round-trip rejects non-serializable metadata before any write.
            payload = json.loads(json.dumps({**metadata, "chunk_id": chunk_id, "content": str(chunk["content"])}, ensure_ascii=False))
            points.append(models.PointStruct(id=chunk_id, vector=vector, payload=payload))
            keyword_records[notebook_id].append(BM25Document(chunk_id, payload["content"], metadata))
        for start in range(0, len(points), 200):
            self.client.upsert(collection_name=self.collection_name, points=points[start:start + 200])
        for notebook_id, documents in keyword_records.items():
            index = get_bm25_index(notebook_id)
            index.add_documents(documents)
            index.save()

    def clear_all(self):
        records = self._records()
        self.client.delete_collection(self.collection_name)
        self._init_collection()
        from src.retrieval.bm25_index import delete_bm25_folder
        for notebook_id in {record['metadata'].get('notebook_id') for record in records}:
            if notebook_id:
                delete_bm25_folder(notebook_id)

    def delete_notebook_chunks(self, notebook_id):
        self.client.delete(collection_name=self.collection_name, points_selector=self._filter(notebook_id))
        from src.retrieval.bm25_index import delete_bm25_folder
        delete_bm25_folder(notebook_id)

    def delete_document_chunks(self, notebook_id, filename):
        self.client.delete(collection_name=self.collection_name, points_selector=self._filter(notebook_id, [filename]))
        from src.retrieval.bm25_index import get_bm25_index
        index = get_bm25_index(notebook_id)
        index.remove_document(filename)
        index.save()

    def search(self, query, limit=5, notebook_id=None, selected_documents=None):
        if selected_documents == []:
            return []
        response = self.client.query_points(
            collection_name=self.collection_name, query=self.embedder.embed_query(query),
            query_filter=self._filter(notebook_id or self.notebook_id, selected_documents), limit=limit,
        )
        return [{**self._record(point), "score": point.score} for point in response.points]

    def search_all(self, query, limit=20):
        response = self.client.query_points(collection_name=self.collection_name,
                                            query=self.embedder.embed_query(query), limit=limit)
        return [{**self._record(point), "score": point.score} for point in response.points]

    def get_all_chunks(self, limit=None, notebook_id=None):
        records = self._records(notebook_id or self.notebook_id)
        return records if limit is None else records[:limit]

    def get_document_chunk_records(self, notebook_id, filename, limit=None):
        # Backup callers receive every page. Read failures abort before deletion.
        records = self._records(notebook_id, [filename])
        return records if limit is None else records[:limit]

    def get_chunks_by_document(self, notebook_id, filename, limit=None):
        try:
            records = self.get_document_chunk_records(notebook_id, filename)
        except Exception:
            logger.exception("Vector source read failed; trying the notebook keyword index")
            records = []
        if not records:
            from src.retrieval.bm25_index import get_bm25_index
            index = get_bm25_index(notebook_id)
            with index._lock:
                records = sorted([{"chunk_id": doc.chunk_id, "content": doc.text, "metadata": dict(doc.metadata)}
                                  for doc in index._documents if document_matches(doc.metadata, [filename])], key=chunk_order)
        records = records if limit is None else records[:limit]
        return [record["content"] for record in records if record["content"].strip()]


def reindex_embeddings():
    from .embedding import LocalEmbedder
    embedder = LocalEmbedder()
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    base = settings.qdrant_collection
    key = hashlib.sha256(base.encode()).hexdigest()[:16]
    manifest = settings.storage_dir / f"embedding-{key}.json"
    previous = json.loads(manifest.read_text()) if manifest.exists() else {}
    client = QdrantClient(path=str(settings.storage_dir))
    destination = f"{base}__{uuid.uuid4().hex[:12]}"
    temporary = None
    try:
        store = object.__new__(VectorStoreManager)
        store.client, store.collection_name = client, previous.get('collection', base)
        records = store._records()
        dimensions = len(embedder.embed_query('dimension probe'))
        client.create_collection(destination, vectors_config=models.VectorParams(size=dimensions, distance=models.Distance.COSINE))
        for start in range(0, len(records), 100):
            batch = records[start:start + 100]
            vectors = embedder.embed_documents([record['content'] for record in batch])
            points = [models.PointStruct(id=record['chunk_id'], vector=vector,
                                        payload={**record['metadata'], 'content': record['content'], 'chunk_id': record['chunk_id']})
                      for record, vector in zip(batch, vectors)]
            client.upsert(destination, points=points)
        with tempfile.NamedTemporaryFile(mode='w', dir=settings.storage_dir, encoding='utf-8', delete=False) as output:
            temporary = output.name
            json.dump({**embedder.identity, 'dimensions': dimensions, 'collection': destination}, output)
        os.replace(temporary, manifest)
        return len(records)
    except BaseException:
        if client.collection_exists(destination):
            client.delete_collection(destination)
        raise
    finally:
        client.close()
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
