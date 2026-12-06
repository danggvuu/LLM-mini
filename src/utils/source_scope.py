"""Source matching shared by dense, keyword and learning retrieval."""


SOURCE_FIELDS = ("filename", "source_file", "title", "source", "source_url")


def document_matches(metadata, selected_documents):
    if selected_documents is None:
        return True
    selected = set(selected_documents)
    # The display filename is authoritative for sources ingested by this API.
    if metadata.get("filename"):
        return metadata["filename"] in selected
    for key in SOURCE_FIELDS[1:]:
        value = str(metadata.get(key) or "")
        if value and (value in selected or value.replace('\\', '/').rsplit('/', 1)[-1] in selected):
            return True
    return False


def chunk_order(record):
    metadata = record.get("metadata", {})
    def number(key, default):
        value = metadata.get(key)
        return value if isinstance(value, (int, float)) else default
    return (str(metadata.get("filename") or metadata.get("source_file") or ""),
            number("chunk_index", float('inf')), number("page", 0),
            number("timestamp_start", 0), str(record.get("chunk_id", "")))
