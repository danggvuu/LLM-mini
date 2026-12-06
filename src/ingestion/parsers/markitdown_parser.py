import os
from typing import Optional
from markitdown import MarkItDown

from ..document_tree import DocumentNode
from .markdown_parser import MarkdownParser

class MarkItDownParser:
    """Sử dụng thư viện MarkItDown (Microsoft) để parse PDF, Office, Excel, v.v. thành Document Tree."""
    
    def __init__(self):
        self.md_parser = MarkdownParser()
        self.markitdown = MarkItDown()

    def parse(self, file_path: str, source_metadata: Optional[dict] = None) -> DocumentNode:
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"Không tìm thấy file: {file_path}")
            
        meta = {"source_file": os.path.basename(file_path), "parser": "MarkItDownParser", **(source_metadata or {})}
        extension = os.path.splitext(file_path)[1].lower()
        if extension in {".md", ".txt"}:
            with open(file_path, encoding="utf-8-sig") as source:
                return self.md_parser.parse(source.read(), source_metadata=meta)
        if extension == ".pdf":
            from pypdf import PdfReader
            root = DocumentNode(metadata=meta)
            for page_number, page in enumerate(PdfReader(file_path).pages, 1):
                page_tree = self.md_parser.parse(page.extract_text() or "", {**meta, "page": page_number})
                for child in page_tree.children:
                    root.add_child(child)
            if not root.children:
                raise ValueError("PDF không có văn bản đọc được. Hãy OCR tài liệu scan trước khi nạp.")
            return root

        # Convert other document formats to Markdown before parsing the AST.
        try:
            result = self.markitdown.convert(file_path)
            raw_markdown = result.text_content
        except Exception as e:
            raise RuntimeError(f"Lỗi khi MarkItDown xử lý file {file_path}: {str(e)}")

        # 2. Xây dựng metadata
        # 3. Chuyển chuỗi Markdown thô thành Cây phân cấp (Document Tree)
        document_tree = self.md_parser.parse(raw_markdown, source_metadata=meta)
        
        return document_tree
