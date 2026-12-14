from .document_base import DocumentTool


class DocumentListTool(DocumentTool):
    operation_name="document_list"
    description="列出文档工作区中的 Markdown、TXT、JSON 文件（最多100项），不需要遥感数据。"
