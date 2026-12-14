# 工具发现与基础文档工具

## 为什么此前无法列出工具

原对话入口没有单独处理“你有什么工具”。规则模式会落到任务澄清，大模型模式则依赖自然语言回复。现在“有什么工具 / 有哪些工具 / 工具列表”等查询直接读取当前 ToolRegistry，显示精确 ID、名称、模拟/真实实现及专用数据范围，不调用大模型，也不把模型配置就绪当作远程连通性验证。

当前默认应用有 11 个注册项：5 个通用遥感工具、2 个 Houston 专用工具，以及 4 个基础文档工具。工具注册变化后，查询内容随注册表变化。CLI 也可使用 `/tools`，HTTP 接口为 `GET /api/tools`。

## 基础文档能力

| 工具 ID | 独立代码文件 | 能力 |
|---|---|---|
| doc.list | `tools/document_list.py` | 列出工作区文档，最多100项 |
| doc.read | `tools/document_read.py` | 分段读取 UTF-8 文档，返回内容、revision 和下载版本 |
| doc.create | `tools/document_create.py` | 创建 Markdown/TXT/JSON 文件，已有文件明确报错 |
| doc.edit | `tools/document_edit.py` | 追加文本，或替换唯一匹配文本；支持 expectedRevision 并发版本检查 |

`tools/document_base.py` 是共享文件 IO 与路径检查实现，`config/documents.json` 配置工作区、文件大小和扩展名；`app/capabilities.py` 负责工具列表查询，`app/integrations.py` 在每次应用启动和模型切换时保留这些内置工具。

这些工具是真实 Python 文件操作，不依赖遥感模型或第三方文档库。目前支持 `.md`、`.txt`、`.json`，不包含 Word、PDF 格式编辑。

## 可以直接输入

```text
你有什么工具
列出文档工作区中的文件
创建一个 demo.md 文档，内容为：# 遥感分析笔记
读取 demo.md
向 demo.md 追加一段：今天完成了 Houston 分类测试。
将 demo.md 中的“遥感分析笔记”替换成“地物分类报告”
```

文档执行请求由已配置的大模型生成工具计划；它们不需要影像，步骤 datasetIds 为 `[]`。即使页面已选择影像，文档步骤也不消费这些影像。分析任务生成报告时，文档创建步骤可以依赖分析产物，工具会附上实际执行摘要及产物 ID，避免提前编造分析结果。纯文档操作之间的依赖不会自动向正文追加工具日志。

没有启用大模型时，仍可查询工具或直接通过标准工具接口操作：

```bash
python main.py tool document_create --parameters '{"path":"demo.md","content":"# 遥感分析笔记"}'
python main.py tool document_read --parameters '{"path":"demo.md"}'
python main.py tool document_edit --parameters '{"path":"demo.md","mode":"append","text":"\n补充记录"}'
python main.py tool document_list
```

以上 JSON 引号写法适用于 Bash；Windows 推荐从网页或 CLI 连续对话输入自然语言。

## 工作区与产物

默认目录：

- 本地：`E:/project/agent-show/.runtime/documents/`
- 服务器：`/media/xd132/USER_new/jjh/agent-show/.runtime/documents/`

两边工作区独立，更新代码不会自动同步文档。工具仅接受工作区内的相对路径，不允许上级目录、绝对路径、隐藏文件或扩展名之外的文件。默认单个文件上限1 MiB，读取一次最多6000字符；JSON 写入会检查语法。

创建、读取、编辑会保存基于内容哈希的不可变版本，位于工作区内部 `.versions/`，文档列表不展示这个内部目录。网页产物提供 `/api/artifacts/<ID>/document` 下载链接，旧产物下载对应旧版本，后续修改不会改变它。

`tests/test_documents.py` 覆盖实际工具发现、无影像动态流程、读写编辑、不可变版本、路径越界、覆盖保护、版本冲突及源结果摘要传递。
