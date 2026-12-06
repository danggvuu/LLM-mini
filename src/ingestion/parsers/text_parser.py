import os
from typing import Optional

from ..document_tree import DocumentNode, HeadingNode, ParagraphNode

class TextParser:
    """Parser xử lý văn bản thô (TXT file hoặc chuỗi) bằng phương pháp Heuristics."""

    def __init__(self):
        pass

    def _is_heading(self, line: str) -> bool:
        """Kiểm tra xem một dòng có vẻ là tiêu đề hay không."""
        # Nếu dòng ngắn (< 100 ký tự) và viết hoa toàn bộ hoặc không kết thúc bằng dấu chấm câu
        if len(line) < 100 and (line.isupper() or line[-1] not in ['.', '!', '?']):
            return True
        return False

    def parse_file(self, path: str, source_metadata: Optional[dict] = None) -> DocumentNode:
        """Explicit filesystem entry point, used only for a selected local file."""
        with open(path, 'r', encoding='utf-8-sig') as source:
            return self.parse_text(source.read(), {"source_file": os.path.basename(path), **(source_metadata or {})})

    def parse(self, text: str, source_metadata: Optional[dict] = None) -> DocumentNode:
        """Parse literal text. Request content is never interpreted as a path."""
        return self.parse_text(text, source_metadata)

    def parse_text(self, text_content: str, source_metadata: Optional[dict] = None) -> DocumentNode:
        meta = dict(source_metadata or {})
        meta.setdefault("source_file", meta.get("filename", "Raw Text"))
        meta["parser"] = "TextParser"

        # Khởi tạo Document Tree
        doc_node = DocumentNode(metadata=meta)
        
        # Tách văn bản thành các khối dựa vào dòng trống
        blocks = text_content.replace('\r\n', '\n').replace('\r', '\n').split('\n\n')

        for block in blocks:
            block = block.strip()
            if not block:
                continue

            # Phân loại khối
            if '\n' not in block and block.isupper() and len(block) < 100 and len(blocks) > 1:
                # Là tiêu đề
                doc_node.add_child(HeadingNode(level=2, content=block))
            else:
                # Là đoạn văn thông thường
                # Xóa bớt các dấu ngắt dòng không cần thiết bên trong đoạn
                clean_paragraph = " ".join(block.split())
                doc_node.add_child(ParagraphNode(content=clean_paragraph))

        return doc_node
