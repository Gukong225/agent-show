from .document_base import DocumentTool


class DocumentReadTool(DocumentTool):
    operation_name="document_read"
    description="按相对路径读取 UTF-8 文档，支持 offset/limit 分段读取，返回内容摘录与 revision；不需要遥感数据。"
