"""Markdown AST parsing that preserves fenced code, lists and tables."""

from markdown_it import MarkdownIt
from ..document_tree import DocumentNode, HeadingNode, ParagraphNode, CodeBlockNode, TableNode


class MarkdownParser:
    def parse(self, markdown_text: str, source_metadata: dict = None) -> DocumentNode:
        root = DocumentNode(metadata=source_metadata or {})
        lines = markdown_text.splitlines(keepends=True)
        tokens = MarkdownIt('commonmark').enable('table').parse(markdown_text)
        parents = [root]
        consumed_until = -1
        for i, token in enumerate(tokens):
            if not token.map or token.map[0] < consumed_until:
                continue
            start, end = token.map
            if token.type == 'heading_open':
                content = tokens[i + 1].content
                node = HeadingNode(level=int(token.tag[1:]), content=content)
                while len(parents) > 1 and parents[-1].level >= node.level:
                    parents.pop()
                parents[-1].add_child(node)
                parents.append(node)
            elif token.type in {'fence', 'code_block'}:
                parents[-1].add_child(CodeBlockNode(language=token.info.strip() or 'text', code=token.content.rstrip('\n')))
            elif token.type == 'table_open':
                parents[-1].add_child(TableNode(markdown_table=''.join(lines[start:end]).strip()))
            elif token.type in {'paragraph_open', 'bullet_list_open', 'ordered_list_open', 'blockquote_open', 'html_block'}:
                parents[-1].add_child(ParagraphNode(content=''.join(lines[start:end]).strip()))
            else:
                continue
            consumed_until = end
        return root
