# Terra Agent · 遥感对话 Demo

直接询问“你有什么工具”可查看实际注册列表；已提供 Markdown/TXT/JSON 文档列出、读取、创建和编辑工具。用法与代码位置见 [DOCUMENT_TOOLS.md](docs/DOCUMENT_TOOLS.md)。

支持技能优先的混合规划：已有技能完整覆盖的任务执行固定流程，未覆盖的组合由大模型规划已注册工具，并观察结果、按需调整剩余步骤。配置与代码位置见 [HYBRID_PLANNING.md](docs/HYBRID_PLANNING.md)。

默认网页与 CLI 已接入真实 MFT 高光谱/LiDAR 融合分类工具，数据目录可选择 `houston-mft-test`，也可输入“对 Houston 高光谱和 LiDAR 做分类”。模型服务运行在服务器的 `FMambaBackup` 环境；本地调用需连接 SSH 隧道。配置、代码位置与命令见 [MFT_TOOL.md](docs/MFT_TOOL.md)。

一个容易阅读和二次开发的 Python 遥感 Agent 项目。目录只分一层：**后端 app、工具 tools、验证器 validators、技能 skills、界面 web、配置 config、示例 examples、测试 tests、文档 docs**。

后端无需第三方运行依赖，要求 Python 3.11+。默认使用规则路由、模拟遥感模型和模拟数据；也可配置真实 HTTP 遥感模型服务，以及 OpenAI 兼容的对话/规划大模型（含 vLLM）。

## 先运行

### 直接访问服务器网页

在服务器项目根目录运行 `./.venv/bin/python -B -X utf8 main.py --host 10.193.230.174 --port 3000`，本地浏览器打开 `http://10.193.230.174:3000/`。前端页面、对话 API 和产物下载均由服务器提供，模型工具仍连接服务器的 `127.0.0.1:8101`，无需本地模型隧道。服务器 3000 端口须允许所用内网/VPN 访问；Demo 尚无登录认证，仅用于受信任网络。默认不传 `--host` 时仍只监听本机。Windows 可用 `run.ps1 -BindAddress <内网IP>` 指定监听地址。

使用服务器真实 Houston 工具时，在本地另开终端执行 `powershell -ExecutionPolicy Bypass -File .\connect-tools.ps1` 并保持打开；检查连接用相同命令加 `-Check`。启动网页不会自动建立 SSH 隧道。

在项目根目录执行：

```powershell
.\run.ps1
```

也可使用自己的 Python：

```powershell
python -B -X utf8 main.py
```

打开 <http://127.0.0.1:3000/>，输入“先对秋季光学影像做分类，再做目标检测”。其他例子包括“有哪些可用数据？”、“对春季和秋季做变化检测”、“对全部光学影像做 NDVI 时序分析”和“沿用上次数据做预处理”。

## 再看结构

```text
agent-show/
├── main.py       # 统一入口：网页服务 / 命令行
├── run.ps1       # Windows 快捷启动，自动选择 Python
├── app/          # 后端，所有模块同一层
├── tools/        # 一个工具一个 Python 文件，共享基类与注册器
├── validators/   # 独立结果验证器
├── skills/       # 一个技能一个 JSON 文件
├── web/          # 浏览器界面
├── config/       # 默认配置与示例配置
├── examples/     # 一个演示入口 + 一个模型工厂
├── tests/        # 自动化测试
├── docs/         # 项目结构报告与开发说明
└── .runtime/     # 自动生成的历史、产物和命令行状态
```

完整说明见 **[项目结构报告](docs/PROJECT_STRUCTURE.md)**，包括每个目录与文件的职责、运行位置、调用顺序及重构前后对应关系。接模型、改参数和写技能见 [开发说明](docs/DEVELOPMENT.md)。

推荐阅读顺序：`main.py → app/application.py → app/chat.py → app/agent.py → tools/base.py → app/models.py`。

## 统一入口

```powershell
# 网页服务，serve 可省略
python -B -X utf8 main.py serve

# 查看工具
python -B -X utf8 main.py tools

# 执行一个 Agent 任务
python -B -X utf8 main.py run change_detection --datasets optical-2024-04 optical-2024-10

# 直接调用工具
python -B -X utf8 main.py tool detection --datasets optical-2024-10

# 命令行对话
python -B -X utf8 main.py chat "对秋季光学影像做分类"

# 连续多轮对话（在同一个会话中持续输入）
python -B -X utf8 main.py chat
```

`--port`、`--data-dir`、`--models-config`、`--tools-config`、`--skills-config` 放在子命令前。网页状态默认保存在 `.runtime/`，命令行状态在 `.runtime/cli/`，两者文件互相独立。不要让多个进程共用同一状态目录。

## 示例与测试

```powershell
# 运行全部示例
python -B -X utf8 -m examples.demo all

# 单独运行工具、技能或模型示例
python -B -X utf8 -m examples.demo tools
python -B -X utf8 -m examples.demo skills
python -B -X utf8 -m examples.demo models

# data / memory / planner / function 也可以单独运行
python -B -X utf8 -m unittest discover -s tests -v
```

使用配置中的 Python 工厂模型启动：

```powershell
python -B -X utf8 main.py --models-config config/models.example.json
```

仅使用建筑调查示例技能启动：

```powershell
python -B -X utf8 main.py --skills-config skills/building_survey.example.json
```

配置修改后重启生效。`-B` 用于避免生成 `__pycache__`；`-X utf8` 用于 Windows 中文输出。运行不需要 pip 安装，打包时还需处理 web/config 资源位置。

连续 CLI 对话支持 `/exit` 退出、`/new` 新建、`/session` 查看会话 ID、`/history` 查看历史、`/use <会话ID>` 继续旧会话。退出后可运行 `python -B -X utf8 main.py chat --session-id <会话ID>` 恢复。`/models` 查看模型预设，`/model rules demo` 切到离线模式。带消息的 chat 仍返回单次 JSON，兼容现有脚本。

Windows CMD 推荐执行 `chat.cmd`，PowerShell 执行 `.\chat.cmd` 或 `.\run.ps1 -Chat`。启动器会自动选择可用的 Python，跳过 WindowsApps 占位程序。界面直接显示在当前终端，看到 `你>` 后输入消息，不会弹出窗口。恢复会话用 `chat.cmd -SessionId <ID>`；可附 `-ModelsConfig`、`-DataDir` 等参数。

## 新增工具与技能

- 工具：在 `tools/` 新建 Python 文件，继承 `RemoteSensingTool` 或已有专用工具，在 `config/tools.json` 的对应绑定填写 `factory: "tools.模块名:类名"`。建筑检测示例为 `tools/building_detection.py`，配套 `config/tools.example.json`。
- 技能：在 `skills/` 新建单个 JSON 对象文件，定义步骤及参数，重启后自动加载。`.example.json` 默认跳过；可复制成普通 `.json` 启用，注意更换唯一 ID。同操作多个技能按 priority 从高到低选择，默认 0。

Skill 围绕任务编写，例如“建筑目标调查”：检查输入 → 准备影像 → 筛选高置信度建筑 → 汇总报告。每一步写明类型、名称和参数，由 Agent 顺序执行；Tool 则提供其中的单步能力。具体格式见开发说明第 8 节。

运行新增工具和技能的配套示例：

```powershell
python -B -X utf8 main.py --tools-config config/tools.example.json --skills-config skills/building_survey.example.json run detection --datasets optical-2024-10
```

这里新增的是已有 detection 能力的实现；新增全新操作类型还需扩展契约、输入校验和规划规则，详见开发说明。

## 模型结果校验

执行链为：模型调用 → 基础输出检查 → 可选业务验证器 → 保存产物 → 后续步骤。默认检测约束在 config/validators.json，实现位于 validators/detection.py。校验失败会携带原因重试，首次在内最多三次；三次失败后熔断停止，不保存异常结果、不生成完成报告。

顶层 enabled 为总开关，每条 validators[].enabled 为单项开关。修改后重启；关闭时记录 skipped，基础格式检查仍执行。页面任务卡可展开校验详情。运行示例：`python -B -X utf8 -m examples.demo validators`。完整说明见开发说明第 9 节。

结果反馈重试由 app/retry.py 实现，模型适配器从 ModelInput.retry_context 读取错误。页面可查看三次尝试记录及熔断原因；新增任务重新计数。详见开发说明第 10 节。

## 连接模型服务器

遥感小模型与规划大模型分开配置，均在 config/models.json 中：models 数组的 http_api 调用专有模型 /predict；llm 的 openai_compatible 调用 /v1/chat/completions。前者是标准遥感输入输出协议，后者兼容 vLLM。

```powershell
# 窗口一：运行遥感模型 HTTP 协议示例（模拟推理）
python -B -X utf8 -m examples.remote_server --port 8100
# 窗口二：使用远程 HTTP 模型启动网页
python -B -X utf8 main.py --models-config config/models.remote.example.json
```

接 vLLM 时，修改 config/models.vllm.example.json 的 llm.baseUrl 为服务器的 /v1 地址，model 填 vLLM 的 served-model-name，apiKeyEnv 填密钥环境变量名；未启用认证的自建服务可填 null。设置密钥后运行：

```powershell
$env:TERRA_LLM_API_KEY = "你的服务密钥"
python -B -X utf8 main.py --models-config config/models.vllm.example.json
```

示例分别展示两种接法；要同时启用，将 vLLM 的 llm 段复制到远程模型配置。完整请求、服务端示例和执行位置见开发说明第 11 节。当前默认服务仍为离线演示，真实服务器地址由接入方填写。

## 手动切换模型

页面右上角点击“切换模型”，分别选择“对话与规划模型”和“遥感工具模型”，点击“应用模型方案”立即生效，无需重启。设置对当前服务所有对话生效，只影响新任务；正在执行的任务保留原方案。

预设位于 config/model_profiles.json：在线 OpenAI / DeepSeek / 通义千问 / 自定义兼容 API，本地或内网 vLLM / Ollama / LM Studio，离线规则规划；遥感工具可选离线模拟、本地 Python 工厂演示、远程 HTTP、本地分类权重模板。

待配置项会列出缺少的环境变量或权重并禁用应用。配置就绪不代表在线服务已连通，切换不发送推理请求；实际使用出错明确报告。模型不会自动下载或启动。密钥从后端环境变量读，不填写到网页。

新增预设只需编辑 config/model_profiles.json，重启后加载；本地权重接入修改 config/models.local.example.json。完整字段、环境变量和持久化行为见开发说明第 12 节。

## 直接填写大模型配置

网页模型切换的配置在 config/model_profiles.json 的 planners[].llm：OpenAI、DeepSeek、通义千问已预填地址、模型名与参数，直接填写对应 apiKey，再重启服务并在页面选择方案。自建 vLLM、Ollama、LM Studio 也预填了本机地址和示例模型名，需与实际部署一致。

非空 apiKey 优先使用；留空则读取 apiKeyEnv 指定的环境变量。无认证的本地服务 apiKey 留空且 apiKeyEnv=null。config/models.json 的 llm 是启动配置，与网页预设分开；两处现均支持 apiKey。
