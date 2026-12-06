"""Regression coverage for data preservation and ordinary user workflows."""
import asyncio
import copy
import json
import threading
from types import SimpleNamespace

import pytest
import requests
from qdrant_client import QdrantClient, models

from src.db.session_manager import SessionManager
from src.ingestion.chunking import AdaptiveChunker
from src.ingestion.embedding import LocalEmbedder
from src.ingestion.indexing import VectorStoreManager
from src.ingestion.parsers.markdown_parser import MarkdownParser
from src.ingestion.parsers.text_parser import TextParser
from src.ingestion.schema import DocumentNode, ParagraphNode
from src.retrieval import bm25_index
from src.retrieval.search_engine import SearchEngine
from src.utils.config import settings


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for field, value in {"project_root": tmp_path, "database_path": tmp_path / "app.sqlite",
                         "storage_dir": tmp_path / "qdrant", "bm25_dir": tmp_path / "bm25",
                         "upload_dir": tmp_path / "uploads"}.items():
        monkeypatch.setattr(settings, field, value)
    monkeypatch.setattr(bm25_index, '_indexes', {})
    monkeypatch.setattr(requests.sessions.Session, 'request', lambda *a, **k: pytest.fail('Unexpected network request'))


def manager():
    sm = SessionManager(str(settings.database_path))
    sm.create_notebook('audit', 'User workflow')
    return sm


def memory_store():
    store = object.__new__(VectorStoreManager)
    store.client = QdrantClient(':memory:')
    store.notebook_id = 'audit'
    store.collection_name = 'audit'
    store.embedder = SimpleNamespace(embed_query=lambda text: [1.0, 0.0],
                                     embed_documents=lambda texts: [[1.0, 0.0] for _ in texts])
    store.client.create_collection('audit', vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE))
    return store


def point(index, text, filename='source.txt', vector=None, **meta):
    return models.PointStruct(id=f'00000000-0000-0000-0000-{index:012d}', vector=vector or [1.0, 0.0],
                              payload={'content': text, 'filename': filename, 'notebook_id': 'audit', **meta})


def test_literal_text_never_opens_a_server_file(tmp_path):
    path = tmp_path / 'server-file.txt'
    path.write_text('PRIVATE_SENTINEL')
    tree = TextParser().parse(str(path))
    chunks = AdaptiveChunker().process_document(tree)
    assert chunks and 'PRIVATE_SENTINEL' not in ''.join(c.content for c in chunks)
    assert str(path) in chunks[0].content


@pytest.mark.parametrize('text', ['Thủ đô của Việt Nam là Hà Nội', '# Một tiêu đề không có đoạn văn'])
def test_short_text_and_heading_only_sources_are_indexable(text):
    assert AdaptiveChunker().process_document(MarkdownParser().parse(text))


def test_code_with_blank_lines_and_heading_comments_is_lossless():
    source = '```python\nalpha = 1\nbeta = 2\n\n# comment\ngamma = 3\n```'
    chunks = AdaptiveChunker().process_document(MarkdownParser().parse(source))
    assert len(chunks) == 1 and chunks[0].metadata['type'] == 'code'
    assert 'alpha = 1\nbeta = 2\n\n# comment\ngamma = 3' in chunks[0].content


def test_metadata_and_page_boundaries_survive_chunking():
    root = DocumentNode(metadata={'filename': 'audio.mp3', 'language': 'vi', 'notebook_id': 'audit'})
    root.add_child(ParagraphNode(content='First paragraph.', metadata={'page': 3, 'timestamp_start': 45, 'timestamp_end': 90}))
    root.add_child(ParagraphNode(content='Second paragraph.', metadata={'page': 4, 'timestamp_start': 90, 'timestamp_end': 120}))
    chunks = AdaptiveChunker().process_document(root)
    assert [c.metadata['page'] for c in chunks] == [3, 4]
    assert [c.metadata['chunk_index'] for c in chunks] == [0, 1]
    assert chunks[0].metadata['timestamp_start'] == 45
    assert chunks[1].metadata['language'] == 'vi'


def test_dense_and_keyword_filter_before_top_k():
    store = memory_store()
    try:
        points = [point(i, 'keyword ' * 5, filename='unselected.txt') for i in range(1, 31)]
        points += [point(100, 'keyword selected answer ' + 'filler ' * 500, filename='selected.txt', vector=[0.1, 0.99])]
        points += [point(i, f'unrelated {i}', filename='other.txt', vector=[0.0, 1.0]) for i in range(200, 240)]
        store.client.upsert('audit', points=points)
        bm25_index.get_bm25_index('audit').build([bm25_index.BM25Document(str(p.id), p.payload['content'], p.payload) for p in points])
        context, results = SearchEngine(store).retrieve('keyword', 'audit', selected_documents=['selected.txt'])
        assert results and all(r['metadata']['filename'] == 'selected.txt' for r in results)
        assert 'selected answer' in context
    finally:
        store.client.close()


def test_healthy_keyword_branch_survives_vector_failure(monkeypatch):
    from src.retrieval import hybrid_search
    hit = {'content': 'Exact answer.', 'score': 5, 'metadata': {'filename': 'a.txt'}}
    monkeypatch.setattr(hybrid_search, '_bm25_search', lambda *args, **kwargs: [hit])
    def broken(**kwargs):
        raise RuntimeError('Vector unavailable')
    _, results = SearchEngine(SimpleNamespace(search=broken)).retrieve('exact', 'audit')
    assert results == [hit] or results[0]['content'] == 'Exact answer.'


def test_source_chunks_are_sorted_by_document_order():
    store = memory_store()
    try:
        store.client.upsert('audit', points=[point(30, 'FIRST', chunk_index=0), point(10, 'SECOND', chunk_index=1), point(20, 'THIRD', chunk_index=2)])
        assert store.get_chunks_by_document('audit', 'source.txt') == ['FIRST', 'SECOND', 'THIRD']
    finally:
        store.client.close()


def test_replacement_rolls_back_every_page_of_a_large_source(monkeypatch):
    from src.api.routers.documents import _replace_document_chunks
    store, sm = memory_store(), manager()
    sm.add_document('audit', 'source.txt')
    try:
        store.client.upsert('audit', points=[point(i, f'Original {i}', chunk_index=i) for i in range(1, 1003)])
        index = store.index_chunks
        first = True
        def fail_once(chunks):
            nonlocal first
            if first:
                first = False
                raise RuntimeError('Simulated failure')
            return index(chunks)
        monkeypatch.setattr(store, 'index_chunks', fail_once)
        with pytest.raises(RuntimeError, match='Simulated failure'):
            asyncio.run(_replace_document_chunks(store, sm, 'audit', 'source.txt', [{'content': 'Replacement', 'metadata': {}}]))
        assert store.client.count('audit', exact=True).count == 1002
    finally:
        store.client.close()


def test_concurrent_replacements_are_serialized():
    from src.api.routers.documents import _replace_document_chunks
    sm = manager()
    records = []
    def remove(*args):
        records.clear()
    store = SimpleNamespace(get_document_chunk_records=lambda *args: copy.deepcopy(records),
                            delete_document_chunks=remove, index_chunks=lambda chunks: records.extend(copy.deepcopy(chunks)))
    async def replace():
        await asyncio.gather(*[_replace_document_chunks(store, sm, 'audit', 'same.txt', [
            {'content': text, 'metadata': {'notebook_id': 'audit', 'filename': 'same.txt'}}]) for text in ('FIRST', 'SECOND')])
    asyncio.run(replace())
    assert len(records) == 1 and len(sm.get_documents('audit')) == 1


def test_embedding_mismatch_rejected_before_any_write():
    def embedder(dim):
        return SimpleNamespace(embed_query=lambda text: [1.0] * dim, identity={'model': f'model-{dim}'})
    old = VectorStoreManager(embedder=embedder(2))
    old.client.close()
    with pytest.raises(RuntimeError, match='không khớp'):
        VectorStoreManager(embedder=embedder(3))


def test_encoding_failure_does_not_switch_embedding_algorithms():
    embedder = object.__new__(LocalEmbedder)
    embedder.model = SimpleNamespace(encode=lambda *a, **k: (_ for _ in ()).throw(RuntimeError('GPU unavailable')))
    with pytest.raises(RuntimeError, match='embedding'):
        embedder.embed_query('query')


def test_failed_url_is_an_error_not_a_source(monkeypatch):
    from src.ingestion.parsers import web_parser
    monkeypatch.setattr(web_parser, 'validate_public_http_url', lambda url: url)
    monkeypatch.setattr(web_parser.WebParser, '_parse_website', lambda *a: (_ for _ in ()).throw(RuntimeError('404')))
    with pytest.raises(RuntimeError, match='404'):
        web_parser.WebParser().parse('https://public.example/missing')


def test_cleared_environment_key_stays_cleared(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    sm = manager()
    assert sm.get_app_settings()['openai_api_key'] == 'test-key'
    sm.save_app_settings({'openai_api_key': ''})
    assert sm.get_app_settings()['openai_api_key'] == ''


def test_dotenv_defaults_apply_to_fresh_database(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('RAG_LLM_PROVIDER', raising=False)
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    (tmp_path / '.env').write_text('RAG_LLM_PROVIDER=groq\nGROQ_API_KEY=test-only-key\n')
    actual = manager().get_app_settings()
    assert actual['default_provider'] == 'groq' and actual['groq_api_key'] == 'test-only-key'


def test_ollama_partial_stream_raises_and_closes(monkeypatch):
    from src.llm.llm_client import LLMEngine
    closed = []
    def lines(**kwargs):
        yield json.dumps({'message': {'content': 'Partial'}})
        raise requests.exceptions.ReadTimeout('Interrupted')
    monkeypatch.setattr(requests, 'post', lambda *a, **k: SimpleNamespace(status_code=200, iter_lines=lines, close=lambda: closed.append(True)))
    with pytest.raises(RuntimeError, match='stream'):
        LLMEngine().generate_text('prompt', provider='ollama')
    assert closed


def test_map_reduce_covers_tail_without_silent_truncation():
    from src.learning.context import condense_context
    prompts = []
    class Model:
        def generate(self, prompt, **kwargs):
            prompts.append(prompt)
            yield 'TAIL_MARKER' if 'TAIL_MARKER' in prompt else 'Concise summary'
    result = condense_context(Model(), 'x' * 17000 + 'TAIL_MARKER', {}, max_chars=8000)
    assert 'TAIL_MARKER' in result and len(prompts) == 3


def test_empty_bm25_reload_has_no_stale_pickle(tmp_path):
    index = bm25_index.BM25Index(tmp_path)
    index.add_documents([bm25_index.BM25Document('one', 'first content', {'filename': 'a'})])
    index.save()
    index.remove_document('a')
    index.save()
    assert not (tmp_path / 'bm25_index.pkl').exists()
    loaded = bm25_index.BM25Index(tmp_path)
    assert loaded.load() and loaded.search('first') == [] and loaded._bm25 is None
