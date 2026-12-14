"""Answer capability questions from the registry rather than model recollection."""
import re


def is_tool_question(text):
    question=re.search(r"(?:有什么|有啥|有哪些|调用哪些|使用哪些|列出|展示|查看|支持什么|支持哪些|可用).*工具|工具(?:列表|清单|有哪些|有什么)|what.*tools|list.*tools|^\s*tools\s*$",text,re.I)
    action=re.search(r"创建|新建|写入|编辑|追加|替换|执行|运行|生成|保存",text)
    return bool(question and not action)


def describe_tools(registry):
    tools=registry.list()
    lines=["当前实际注册了 %d 个工具："%len(tools)]
    for label,document in (("遥感工具",False),("基础文档工具",True)):
        lines.append("\n"+label+"：")
        for tool in tools:
            if tool["operation"].startswith("document_") != document:continue
            mode="模拟实现" if tool["mode"]=="mock" else "真实实现"
            scope="；适用数据："+"、".join(tool["datasetIds"]) if tool.get("datasetIds") else ""
            lines.append("• %s（%s）：%s%s"%(tool["name"],tool["id"],mode,scope))
    lines.append("\n文档支持列出、读取、创建、追加和精确替换，默认位于项目的 .runtime/documents/，支持 .md、.txt、.json，不需要选择影像。远程模型连通性由实际调用验证。")
    return "\n".join(lines)
