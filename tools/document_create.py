from .document_base import DocumentTool


class DocumentCreateTool(DocumentTool):
    operation_name="document_create"
    description="在工作区创建 Markdown/TXT/JSON 文档，path 为相对路径，content 为正文；不覆盖已有文件。有上游产物时附加真实执行摘要。"
