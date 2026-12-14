# 项目结构报告

基础文档工具：`tools/document_list.py`、`document_read.py`、`document_create.py`、`document_edit.py` 分别实现列出/读取/创建/编辑，共享 `tools/document_base.py`；`config/documents.json` 配置工作区；`app/capabilities.py` 从实际注册表回答工具查询。详见 [DOCUMENT_TOOLS.md](DOCUMENT_TOOLS.md)。

混合规划扩展：`app/planning.py` 负责配置与计划校验，`app/dynamic.py` 执行开放计划及观察调整，`config/planning.json` 配置上限。`app/llm.py` 优先匹配固定技能，不能完整匹配时基于工具生成计划。详见 [HYBRID_PLANNING.md](HYBRID_PLANNING.md)。

分类图扩展：`tools/classification_map.py` 是独立工具，`tools/classification_map_worker.py` 在模型环境中制图，`tools/mft_spatial_index.py` 离线核验空间索引；`validators/classification_map.py` 校验结果。现有 MFT 技能增加按需制图步骤，网页通过产物图片接口预览和下载。详见 [CLASSIFICATION_MAP.md](CLASSIFICATION_MAP.md)。

默认应用已启用 Houston 集成：`app/integrations.py` 加载 `config/integrations.json`，为 `houston-mft-test` 安装独立工具路由；`tools/registry.py` 按数据 ID 选择工具，`app/skills.py` 按数据 ID 选择流程。`config/datasets.json` 含 Houston 配对 patch 的真实索引，启用的流程是 `skills/mft_classification.json`。切换通用模型预设仍保留专用数据路由，未支持的操作不会落到模拟工具。

新增真实 MFT 接入：`tools/mft.py` 是 Agent 侧工具，`tools/mft_worker.py` 是独立模型服务，`validators/classification.py` 校验分类结果；`config/mft.worker.json` 和三个 `*.mft.example.json` 分别配置服务器与 Agent。流程在 `skills/mft_classification.example.json`，入口是 `examples/mft.py`，测试是 `tests/test_mft.py`。运行位置和接口见 [MFT_TOOL.md](MFT_TOOL.md)。

## 1. 重构目标与结果

本项目是遥感 Agent 的可运行开发示例。为方便理解，源码按职责保留九个一级目录，每个目录下直接放文件；工具和技能分别集中，每个扩展独立一个文件。根目录统一使用 `main.py` 启动服务或运行命令行任务。

架构仍是单 Agent 的规划—执行结构：对话识别需求，Agent 选择数据和技能，工具封装模型调用，结果保存为产物索引与摘要记忆。默认对话与模型为离线演示；可通过配置接入 HTTP 遥感模型和 OpenAI 兼容大模型（含 vLLM）。专有权重和真实数据库由接入方提供。

## 2. 完整源码目录

```text
agent-show/
├── main.py                    # Python 统一入口
├── run.ps1                    # Windows 快捷启动
├── connect-tools.ps1          # 本地 SSH 远程工具隧道、保活重连与健康检查
├── chat.cmd                   # CMD 连续对话入口，复用 run.ps1 自动定位 Python
├── README.md                  # 项目首页：怎么启动、从哪读代码
├── pyproject.toml             # 项目名称、版本、Python 要求
├── .gitignore                 # 不提交的运行文件
│
├── app/                       # Agent 与共享后端代码，直接平铺
│   ├── __init__.py            # 包声明、版本
│   ├── application.py         # 组装所有部件与分发 API
│   ├── http_server.py         # HTTP 请求与 asyncio 事件循环
│   ├── chat.py                # 多轮对话、澄清、连续任务
│   ├── cli.py                 # 终端连续对话、会话/模型命令与中断保存
│   ├── retry.py               # 校验失败反馈重试，三次失败熔断
│   ├── agent.py               # 规划器、任务检查与执行
│   ├── http_client.py         # 共享 JSON HTTP、认证、超时和响应限额
│   ├── remote_model.py        # 远程遥感 ModelLibrary 适配器
│   ├── model_profiles.py      # 模型预设、配置检查和构建
│   ├── llm.py                 # OpenAI 兼容对话客户端和 LLMPlanner
│   ├── models.py              # 模型协议、Python 函数包装与模拟模型
│   ├── skills.py              # 技能注册与选择
│   ├── catalog.py             # 数据连接器、多源目录与时空检索
│   ├── store.py               # 消息、任务、产物和摘要记忆
│   ├── contracts.py           # 统一类型、输入输出契约、参数校验
│   └── configuration.py       # 加载模型配置和工具绑定
│
├── tools/                     # 每个工具一个 Python 文件
│   ├── __init__.py            # 对外导出常用类
│   ├── base.py                # 共享输入校验、标准化、推理与结果校验
│   ├── registry.py            # 注册、查询和执行工具
│   ├── classification.py      # 地物分类工具
│   ├── detection.py           # 目标检测工具
│   ├── change_detection.py    # 变化检测工具
│   ├── preprocessing.py       # 数据预处理工具
│   ├── time_series.py         # 时序分析工具
│   └── building_detection.py  # 可选建筑检测实现示例
│
├── validators/                # 每种结果验证器一个文件
│   ├── __init__.py            # 导出协议、异常、注册器
│   ├── base.py                # ResultValidator 协议与带详情的失败异常
│   ├── registry.py            # 加载开关和约束、按操作分发校验
│   └── detection.py           # 检测结构、类别、置信度、几何和数量约束
│
├── skills/                    # 每个技能一个 JSON 文件
│   ├── land_cover.json        # 预处理 → 地物分类
│   ├── object_detection.json  # 预处理 → 目标检测
│   ├── bi_temporal_change.json # 预处理 → 双时相变化检测
│   ├── raster_preprocess.json # 数据预处理流程
│   ├── vegetation_series.json # 预处理 → 植被时序分析
│   └── building_survey.example.json # 可选建筑调查流程，默认跳过
│
├── web/                       # 浏览器中的界面
│   ├── index.html             # 页面结构
│   ├── app.js                 # 消息发送、资源选择、状态轮询
│   └── style.css              # 页面布局、主题与窄屏样式
│
├── config/                    # 所有配置直接放这里
│   ├── model_profiles.json    # 在线 API / 本地推理 / 离线方案预设
│   ├── models.offline.example.json # 独立离线模拟组合
│   ├── models.local.example.json # 本地分类权重接入模板
│   ├── models.json            # 默认模型配置
│   ├── tools.json             # 工具与模型绑定、默认参数、超时
│   ├── validators.json        # 默认启用检测输出校验
│   ├── validators.example.json # 关闭总开关的示例配置
│   ├── datasets.json          # 模拟多源影像元数据
│   ├── models.remote.example.json # 远程遥感模型示例
│   ├── models.vllm.example.json # vLLM 规划大模型示例
│   ├── models.example.json    # 可运行的 Python 模型工厂示例配置
│   └── tools.example.json     # 建筑检测工具的完整绑定示例
│
├── examples/                  # 演示代码，不复制核心实现
│   ├── __init__.py            # 示例包声明
│   ├── remote_server.py       # 遥感模型服务端协议示例（模拟）
│   ├── demo.py                # 所有示例的统一入口
│   └── models.py              # 由配置加载的 Python 模型工厂
│
├── tests/                     # 自动化验证
│   ├── __init__.py            # 测试包声明
│   ├── test_model_profiles.py # 模型切换、缺失配置、持久化和执行中隔离
│   ├── test_remote_api.py     # 真实本地 HTTP 请求与端到端 LLM/遥感服务联调
│   ├── test_validators.py     # 约束、开关、失败阻断与配置测试
│   ├── test_agent.py          # Agent、工具、记忆、HTTP 接口测试
│   ├── test_cli.py            # 终端多轮、跨进程恢复、会话管理和中断测试
│   └── test_configuration.py  # 配置、示例、新入口及扁平目录测试
│
└── docs/                      # 两份维护文档
    ├── PROJECT_STRUCTURE.md   # 本报告：每个目录和文件是什么
    └── DEVELOPMENT.md         # 接模型、写技能、改配置的方法
```

`.runtime/` 是自动生成并忽略提交的工作数据，不属于源码层级。其中根目录保存网页会话，`cli/` 保存独立命令行状态，`evidence/` 保存以前的演示截图。大型遥感影像仍应放外部存储，这里保存引用与演示结果。

## 3. 每个目录具体负责什么

### app：后端与 Agent

这个目录只放可被复用的 Python 实现。所有模块处于同一层，不需要穿过多个目录才能找到模型或工具。

| 文件 | 核心类 / 方法 | 职责与执行位置 |
| --- | --- | --- |
| application.py | Application、route | 启动时创建 Store、Catalog、Tools、Skills、Agent、Chat；事件循环中分发 API |
| http_server.py | Runtime、Handler、respond | 主线程启动 HTTP 服务；请求线程读取请求并转交专用事件循环 |
| chat.py | ChatService.send / execute | 识别数据查询、结果解释和任务；串行执行连续任务，失败时保存待补充目标 |
| cli.py | console | 单一 asyncio 事件循环中逐轮读取输入、调用同一会话、等待后台执行完成并输出答复，保存历史 |
| agent.py | Planner、RulePlanner、Agent.submit / execute | 构建上下文、调用规划器、验证技能和数据、运行工具步骤、记录状态 |
| retry.py | execute_validated、MAX_ATTEMPTS | 单次工具调用内按校验原因重试，累计三次失败熔断；通过回调记录每次尝试 |
| http_client.py | JSONClient | 在线程内发送有界 HTTP JSON 请求，事件循环等待；环境变量认证，不跟随重定向 |
| remote_model.py | RemoteModelLibrary | 发送 ModelInput 与重试反馈，转换远程 ModelPrediction |
| model_profiles.py | ModelProfiles | 读取可信模型预设，检查环境变量/权重，构建候选模型；不自动联网探测 |
| llm.py | LLMClient、LLMPlanner | 发送元数据/摘要，生成中文回复或受限 JSON 任务计划，解释实际工具摘要 |
| models.py | ModelLibrary、CallableModelLibrary、MockModelLibrary | 模型统一接口；同步 Python 模型函数在工作线程执行；默认模拟结果 |
| skills.py | SkillRegistry | 从 JSON 加载、注册和选择版本化流程 |
| catalog.py | DataConnector、DataCatalog、MockDataConnector | 统一管理元数据，按时间、空间、模态检索，按 ID 解析引用 |
| store.py | Store.session / artifact / remember | 保存消息、任务、产物、索引和成功摘要；重启标记中断任务 |
| contracts.py | DatasetRef、ToolRequest、ModelInput、ToolResult 等 | 统一 Python 类型、请求字段与参数 Schema，执行边界校验 |
| configuration.py | ModelSettings、load_tools | 读取本地模型配置，加载模型工厂，构建工具绑定与默认参数 |
| __init__.py | __version__ | 包声明与版本信息，无独立分析逻辑 |

### tools：独立工具实现

`base.py` 保存共享校验和调用链，`registry.py` 保存注册与执行逻辑，另外五个文件分别实现五种能力的工具类。新增已有能力的实现时，新建文件并在 `config/tools.json` 填写 factory，例如 `tools.building_detection:BuildingDetectionTool`，不必将实现挤进共享大文件。配置加载时创建实例，任务执行时在后端事件循环调用；同步模型函数转到工作线程。

`building_detection.py` 是可运行的扩展示例，默认未启用，配合 `config/tools.example.json` 切换。每种 operation 当前绑定一个工具。新操作类型还需扩展契约、校验和规划规则，不能仅新增文件。

### validators：模型结果验证器

`base.py` 定义 ResultValidator 协议和 OutputValidationError；`detection.py` 实现检测结果约束；`registry.py` 读取 config/validators.json 的总开关、单项开关和约束。后续验证器每种能力独立一个文件，在 registry.py 的 VALIDATORS 中注册。

执行位置在 Python 后端事件循环内：tools/registry.py 调用模型工具后先执行验证器，再返回结果。app/agent.py 记录步骤的 validation 与校验事件，随后才保存产物。校验失败结果不保存，由 app/retry.py 将错误反馈给模型并重试；首次调用在内最多三次，三次均失败才停止后续流程并熔断。直接工具 API 在熔断后返回带全部校验详情的 HTTP 422。通过或跳过的报告保存在产物与索引中；失败详情保存在 run.steps 中。网页任务卡可展开“模型结果校验”。

直接调用低层工具类 execute 不包含业务验证阶段，应用应通过 ToolRegistry.execute 调用。当前仅有 detection 专用验证器，支持 Point/Polygon 的结构与顶点范围检查，不判断真实检测精度或几何拓扑。

### skills：独立流程定义

每个 JSON 定义一个具体任务：目标 goal、适用情形 whenToUse、交付要求 deliverables、限制 limitations，以及带名称和参数的顺序步骤。`app/skills.py` 启动时扫描并校验；`app/agent.py` 按顺序执行 validate_inputs（元数据检查）、tool（调用工具）、summarize（汇总任务报告）。以 `.example.json` 结尾的文件默认跳过，显式指定文件时可启用。

默认任务包括土地覆盖调查、建筑与船舶清查、两期变化调查、多源影像入库前整理和植被季节变化调查。它们共享五类工具能力，但用任务步骤组织工作。每一步的名称、参数、状态与结果保存在 run.steps，汇总报告保存在 run.report；浏览器显示步骤名称与报告。技能按顺序执行；工具内部支持校验反馈重试，三次失败熔断后停止流程。尚不支持技能条件分支、循环或任意错误重试。

新增技能复制示例成普通 JSON、修改唯一 ID 即可；多个同操作技能按 priority 降序选择（默认 0），同优先级按文件名加载顺序选择。修改后重启。`--skills-config` 可指定替代目录或单个文件。

### web：用户看得见的部分

这个目录只处理交互与显示，不做遥感模型推理。`app.js` 向 Python API 发消息、读取历史、轮询后台任务，并渲染步骤和产物。新增界面交互改这里；模型算法不要放进浏览器。

### config：不改程序就能调整的部分

模型、工具绑定和数据配置分开；技能流程放在 skills/，避免一个文件混杂全部设置。

| 配置 | 回答的问题 |
| --- | --- |
| models.json | 有哪些模型，版本是什么，设备/权重/工厂怎么设置？ |
| tools.json | 每种工具用哪个模型，默认参数和超时是多少？ |
| datasets.json | 数据在哪里、属于哪个源、何时采集、有哪些波段？ |
| models.example.json | 如何把分类切换为自己的 Python 模型库？ |
| tools.example.json | 如何切换到独立建筑检测工具实现？ |

`.example.json` 是可直接使用的示例配置，不是自动叠加到默认文件上的补丁。切换通过启动参数实现，修改后需要重启。

### examples：只负责演示怎么扩展

统一运行 `python -B -X utf8 -m examples.demo all`；将 all 改成下表名称可单独运行。

| 示例名 | demo.py 中的函数 | 演示内容 |
| --- | --- | --- |
| tools | tools_demo | 直接构造标准输入，调用五类工具 |
| skills | skills_demo | 加载建筑调查技能，执行预处理 → 检测 |
| models | models_demo | 从模型示例配置加载 Python 工厂 |
| data | data_demo | 增加一个离线数据源并统一检索 |
| memory | memory_demo | 先分类，再通过记忆沿用春季影像检测 |
| planner | planner_demo | 注入自定义规划器，保留服务端校验 |
| function | function_demo | 直接把同步 predict 函数包装成分类工具 |

`examples/models.py` 中的 create_model(settings) 是工厂入口，由配置加载，不单独启动。示例状态使用临时目录，不修改网页对话。

### tests：验证功能和结构

`test_agent.py` 关注五类流程、输入限制、时空一致性、模型包装、上下文、失败恢复与 HTTP 行为。`test_configuration.py` 关注配置加载、工厂、参数覆盖、全部示例、main.py 命令入口及目录扁平约束。测试写临时目录。

运行：`python -B -X utf8 -m unittest discover -s tests -v`。

### docs：只保留两份文档

本报告解释项目如何组织。`DEVELOPMENT.md` 解释如何修改。原来的函数行号清单、配置说明、示例说明不再拆成多个文件，减少查找与重复维护。

## 4. 入口与调用链

```text
main.py / run.ps1
  → app.application.Application（组装）
  → app.http_server.Runtime（启动网页）

web/app.js 发起 POST /api/chat
  → application.py（路由）
  → chat.py（识别并组织任务）
  → agent.py（规划、检查、执行技能）
      ├─ catalog.py：取数据引用
      ├─ skills.py：选择流程
      └─ tools/registry.py → tools/具体工具.py → tools/base.py：标准化输入并调用模型
          → models.py / examples.models.create_model
          → app/retry.py → validators/registry.py → detection.py
            └─ 校验失败 → 携带原因重调模型；三次失败熔断
  → store.py（保存产物和摘要）
  → web/app.js（轮询并展示）
```

多任务与技能内部步骤是两层顺序执行：例如“先分类再检测”是两个 Agent 任务，每个任务又包含“预处理 → 专用工具”。当前不会自动把分类掩膜作为检测输入。

## 5. 数据与记忆放在哪里

规划上下文只接收元数据与摘要：最多 100 条候选数据、最近 5 条成功任务记忆、最近 6 条消息各 500 字符片段，并检查 24,000 字节预算。完整影像和详细工具 payload 不进入规划上下文。

网页历史与产物仍保留在 `.runtime/state.json` 和 `.runtime/<id>.json`。命令行使用 `.runtime/cli/` 下独立文件；这是同一个运行目录下的不同状态库，不是共用同一状态文件。旧 `.runtime-cli` 已迁入该位置；以前的截图移到 `.runtime/evidence/`，避免占用源码文档目录。

## 6. 重构前后对应关系

| 原位置 | 新位置 / 处理方式 |
| --- | --- |
| terra_agent/ | app/，后端模块同层 |
| terra_agent/models/base.py、mock.py | 合并为 app/models.py |
| app/tools.py、旧工具模块 | tools/ 下基类、注册器、每个专用工具独立文件 |
| config/skills.json、config/skills.example.json | skills/ 下每个技能独立文件 |
| public/ | web/ |
| server.py、terra_agent/cli.py | 合并为 main.py |
| config/examples/ | 示例配置直接放 config/，名称带 .example.json |
| examples/ 多个独立演示入口 | 合并为 examples/demo.py，模型工厂单独在 examples/models.py |
| scripts/ | 移除代码行号清单生成器与空目录 |
| docs/ 多份说明 | 合并为项目结构报告和开发说明 |
| docs/screenshots/ | 移到 .runtime/evidence/，保留已有图片 |
| src/、test/ | 移除已无内容的旧版目录 |
| __pycache__/ | 清理；启动和文档命令使用 -B 避免生成 |
| .runtime-cli/ | 移到 .runtime/cli/，保留命令行历史 |

共享后端导入路径以 `app.` 开头，工具导入路径以 `tools.` 开头，工厂示例改为 `examples.models:create_model`。如果维护了项目外的自定义接入代码，也需要更新旧的包导入路径。

## 7. 想改什么，去哪里

| 目标 | 首先看哪里 |
| --- | --- |
| 修改聊天页面 | web/index.html、app.js、style.css |
| 修改对话规则与追问 | app/chat.py |
| 更换规划器或调整执行机制 | app/agent.py |
| 增加模型配置或更换设备/权重 | config/models.json、app/configuration.py |
| 接入专有 Python 模型库 | app/models.py 的接口、examples/models.py 的工厂示例 |
| 改工具默认阈值 | config/tools.json，注意技能参数可能覆盖 |
| 增加工具实现 | tools/ 下新文件、config/tools.json 的 factory |
| 增加或修改处理流程 | skills/ 下新 JSON、app/skills.py 的目录加载器 |
| 接真实遥感数据库 | app/catalog.py 的 DataConnector |
| 改记忆与持久化 | app/store.py、agent.py 中的上下文构建 |
| 查看标准输入输出和参数限制 | app/contracts.py |

真实栅格 IO、配准、张量构建和 GPU 推理仍应位于模型工作器，当前配置与包装器不代表这些计算已经实现。

## 8. 本地和远程模型的执行位置

| 组件 | 执行位置与数据流 |
| --- | --- |
| 规则或 LLMPlanner | Agent 所在 Python 后端；LLMPlanner 通过 HTTP 请求配置的模型服务器 |
| vLLM | 用户的 GPU 服务器，加载聊天模型权重，提供 /v1/chat/completions |
| RemoteModelLibrary | Agent 后端，将标准输入与 retry_context 序列化后发送 /predict |
| 遥感模型服务 | 用户的模型服务器，读取可访问 URI、加载遥感权重、执行计算、写出产物 |
| 验证、重试、三次熔断 | Agent 后端，校验服务端结果，通过后才保存索引 |

LLM 聊天请求在后台任务中处理，前端收到 202 后轮询；未启用 llm 时保留规则对话。API 出错明确报告，不静默切回规则规划。模型摘要解释失败时保留已完成分析和原始摘要，并标明解释错误。服务配置修改后重启生效。

## 9. 手动模型切换的代码位置

| 位置 | 职责 |
| --- | --- |
| config/model_profiles.json | planners 和 tools 两组预设，在线 / 本地 / 演示分类，环境变量引用与配置文件路径 |
| app/model_profiles.py | 加载并检查预设，返回配置状态；构建所选 LLMClient 和 ToolRegistry |
| app/application.py | GET /api/models、POST /api/models/select；原子切换运行组件，维护旧执行器以完成运行中任务 |
| app/agent.py、app/chat.py | 给新任务与消息记录 modelSelection；旧实例继续绑定旧模型 |
| app/store.py | 将选中的两个预设 ID 存入 .runtime/state.json 的 modelSelection；CLI 在独立状态目录保存 |
| web/index.html、app.js、style.css | 右上角切换按钮、选择弹窗、待配置原因与应用状态 |
| tests/test_model_profiles.py | 验证切换成功、失败不变、密钥不泄漏、恢复与执行中任务隔离 |

切换后共享原来的 Store、Catalog 和 SkillRegistry，创建新的 Agent/ChatService，保留仍有任务的旧实例。会话忙碌状态跨实例检查，避免同一会话因切换绕过串行限制。选择对当前服务全局生效；每个任务记录当时的方案 ID，页面不回写历史产物。预设或密钥准备失败时不更改当前方案。重启恢复失败则明确提示，使用本次启动配置。
