import hashlib
import json


def artifact_scope(notebook, llm_config, documents):
    provider, model, key, base_url, _ = llm_config
    sources = sorted(doc["filename"] for doc in documents)
    digest = hashlib.sha256(json.dumps([provider, model, key, base_url, sources], ensure_ascii=False).encode()).hexdigest()
    return digest, {"sources": sources, "provider": provider, "model": model}
