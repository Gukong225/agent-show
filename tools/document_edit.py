from .document_base import DocumentTool


class DocumentEditTool(DocumentTool):
    operation_name="document_edit"
    description="编辑工作区文档：append 追加 text，replace 用 text 替换唯一匹配的 oldText；可提供 expectedRevision 防止覆盖新版本。"
