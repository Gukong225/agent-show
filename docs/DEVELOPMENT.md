# 开发说明

结构和文件用途见 [项目结构报告](PROJECT_STRUCTURE.md)。以下命令在项目根目录执行，要求 Python 3.11+，源码运行不需要安装第三方依赖。

## 1. 启动与命令行

### CLI 连续多轮对话

运行 `python -B -X utf8 main.py chat` 进入持续输入模式。每次输入一行，等待本轮规划与工具执行完成后输出回复，再接收下一条消息。会话 ID 会在进入与退出时显示，沿用数据和任务记忆与网页相同。

Windows CMD 可直接使用 `chat.cmd`，PowerShell 可使用 `.\chat.cmd` 或 `.\run.ps1 -Chat`。启动器自动定位 Python，避免系统的 WindowsApps python.exe 占位程序导致无输出退出。`chat.cmd -SessionId <ID>` 继续旧会话；`chat.cmd -ModelsConfig config/models.vllm.example.json` 使用指定配置。CLI 在原终端显示 `你>` 提示符，不会打开新的图形对话框。

| 命令 | 行为 |
| --- | --- |
| /help | 查看全部命令 |
| /session、/history | 查看当前会话 ID 或历史消息 |
| /new | 新建会话，保留原会话 |
| /use ID | 切回已有会话 |
| /models | 查看配置方案及准备状态 |
| /model 规划ID 工具ID | 手动切换，例如 /model deepseek demo；下一轮生效 |
| /exit、/quit | 保存退出 |

跨进程继续：`python -B -X utf8 main.py chat --session-id <ID>`，须使用原来的 --data-dir。默认存储 .runtime/cli，与网页 .runtime 分开；请不要让两个进程共用同一状态目录。全局 --models-config 等选项仍放 chat 前面。终端命令不会写进对话消息，也不会发送给大模型。

EOF 退出；Windows 通常是 Ctrl+Z 后回车。Ctrl+C 在推理中中断时标记当前未完成轮次并保存；同步模型或 HTTP 工作线程仍可能等到其自身超时才结束。普通请求错误显示原因后可继续输入，不清空已有对话。聊天输出是可读文本，产物给出本地 JSON 文件位置；带消息的 `chat "消息"` 保持单次 JSON 输出。默认仍为规则/模拟方案，真实大模型使用启动配置或 /model 选择，认证错误不静默降级。

```powershell
.\run.ps1
python -B -X utf8 main.py --port 3001
python -B -X utf8 main.py tools
python -B -X utf8 main.py run classification --datasets optical-2024-10
python -B -X utf8 main.py tool detection --datasets optical-2024-10
python -B -X utf8 main.py chat "对秋季光学影像做分类"
```

serve 可省略。配置路径、端口、数据目录等全局选项放子命令前；操作参数放在 run/tool 后。命令行对话通过 `chat "消息" --session-id <id>` 延续会话。

```powershell
python -B -X utf8 main.py --models-config config/models.example.json run classification --datasets optical-2024-10
python -B -X utf8 main.py --skills-config skills/building_survey.example.json --port 3001
```

`run.ps1` 也支持 -Port、-DataDir、-ModelsConfig、-ToolsConfig、-SkillsConfig。网页与 CLI 默认使用不同状态文件，不要让多个进程指定同一个 --data-dir。

## 2. 模型、工具与技能的关系

```text
models.json：模型 A 是哪个库，权重/设备/版本是什么
tools.json：分类工具使用模型 A，默认参数是什么
skills/land_cover.json：分类任务先预处理，再调用分类工具
```

模型和工具加载器在 `app/configuration.py`，技能目录加载器在 `app/skills.py`。通过 `Application(tools=...)` 或 `Application(skills=...)` 也可直接注入对象，但不能同时传对应配置路径。

### 模型配置字段

| 字段 | 行为 |
| --- | --- |
| schemaVersion | 顶层当前必须为 1.0 |
| id、version | 唯一模型标识和版本，进入结果来源信息 |
| provider | mock 使用合成库；python_factory 加载本地工厂；http_api 调用远程遥感模型 |
| enabled | 允许被工具绑定；未启用时不会加载工厂 |
| mode | mock / real，必须与工厂返回的库一致 |
| operations | 声明支持的操作，绑定和执行时检查 |
| device | 传给工厂，是否使用 CUDA 由实际 SDK 决定 |
| weightsPath | 相对模型配置文件所在目录解析，由工厂读取/检查 |
| factory | 如 examples.models:create_model，接收 ModelSettings，返回模型库 |
| options | 传给工厂的 SDK 专用配置，由接入方解释 |

默认 `models.json` 含禁用的真实模型模板；`models.example.json` 是可运行的合成工厂示例。llm 段可配置 openai_compatible，启用后接入对话和规划；完整说明见第 11 节。

配置只支持可信的本地开发文件，HTTP/聊天不能指定工厂。apiKeyEnv 只记录环境变量名称，框架不会自动加载 .env；工厂可使用 os.environ 读取密钥，禁止把密钥写进配置或产物。相同模型 ID 会复用一个库实例，真实 SDK 的锁和 GPU 资源由模型库管理。

### 工具参数覆盖顺序

内置默认值 → tools.json 中 parameters → 本次 ToolRequest.parameters。技能执行时最后一项来自 skills/*.json 的对应步骤，所以修改工具默认阈值后，应检查技能是否显式覆盖。

工具 timeoutSeconds 同时受 Agent/Application 的 tool_timeout 外层约束，默认外层为 120 秒，实际取较短时间。修改配置后重启生效，没有热加载。

## 3. 标准模型输入输出

类型位于 `app/contracts.py`，处理逻辑位于 `tools/base.py`：

```text
DatasetRef（影像元数据与 URI）
 → ToolRequest（操作、数据、参数、上游产物）
 → RemoteSensingTool.prepare
 → ModelInput（有序 RasterInput、参数与来源）
 → ModelLibrary.predict
 → ModelPrediction
 → ToolResult（摘要、payload、provenance）
```

RasterInput 声明波段顺序、时相角色、tile_size、float32、CHW/NCHW、normalize、scale、offset。实际读取、重排、分块、归一化、推理和大文件输出要在模型库/工作器中实现。工具不会自动创建 NumPy 张量或启用 GPU。

通用参数：tileSize 整数 32–4096，bandOrder 为实际存在且不重复的波段，normalize 为布尔值，scale/offset 为有限数字。分类参数为 classes，检测为 targetClasses/confidenceThreshold，变化为 changeType，时序为 index/aggregation。未知参数、类型和范围均被拒绝。

单景分类/检测只支持光学；变化检测要求两景；时序要求至少三景并具有 red/nir；多时相须有不同时间以及相同 CRS、分辨率、范围和波段。预处理接受 1–20 景多源输入。这里是元数据检查，不是真实配准。

上游预处理输出 URI 会按数据 ID 传给下游。如果真实预处理改变网格、波段或数值尺度，还必须扩展输出元数据与传递校验，不能只替换 URI。

## 4. 接入 Python 模型库

可运行样例在 `examples/models.py`：

```python
from app.contracts import ModelInput, ModelPrediction
from app.models import CallableModelLibrary

def create_model(settings):
    # 在这里加载你的 SDK 和权重。
    def predict(inputs: ModelInput) -> ModelPrediction:
        # 在这里读取影像、执行模型、写出结果。
        raise NotImplementedError("返回真实 ModelPrediction")
    return CallableModelLibrary(
        predict, model_id=settings.id, version=settings.version, mode="real"
    )
```

真实输出包含摘要、统计或文件 URI、synthetic=False。随附示例始终使用 synthetic=True。结果不能含 NaN/Inf 或不可 JSON 序列化对象，大数组应保存到外部存储。

同步 predict 通过工作线程执行，仍与 API 处于同一进程。需要独立 GPU 进程或队列时，实现异步 ModelLibrary.predict 并调用外部工作器。asyncio 超时不能强制终止同步线程，SDK 本身需要超时/取消机制。

## 5. 新增技能、数据连接器和规划器

- 技能：在 `skills/` 下每个 JSON 文件定义一个技能。具体新增步骤见下一节；当前执行顺序流程。
- 数据：实现 app/catalog.py 的 DataConnector，提供异步 search(query) 和 resolve(id)，返回 DatasetRef；不要返回影像字节。示例见 examples/demo.py 的 SurveyConnector。
- 规划：实现 app/agent.py 的 Planner，通过 Application(planner=...) 注入。示例见 examples/demo.py 的 ExamplePlanner。未启用 llm 时对话仍为规则识别；启用配置时由 LLMPlanner 同时处理对话和规划，不能再注入另一个 planner。

## 6. API 和状态

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | /api/health | 版本、运行时、规划器 |
| GET | /api/datasets | 时间、空间、来源、模态检索 |
| GET | /api/tools、/api/skills、/api/schema | 工具、技能与契约 |
| POST | /api/chat | 多轮对话，202，后台执行 |
| POST | /api/runs | 单次 Agent 任务，202 |
| POST | /api/tools/execute | 直接调用工具并保存产物，200 |
| GET | /api/runs、/api/runs/:id | 最近任务或任务详情 |
| GET | /api/sessions、/api/sessions/:id | 历史会话或消息记忆 |
| GET | /api/artifacts/:id | 详细产物 |

任务请求示例：`{"prompt":"做变化检测","operation":"change_detection","datasetIds":["optical-2024-04","optical-2024-10"]}`。对话请求用 message 字段，可附 sessionId。直接工具请求只需 operation/datasetIds/parameters。

请求文本最多 2,000 字符、最多 20 个唯一数据 ID、请求体最多 64 KiB。JSON 使用 Content-Length，同源浏览器写入。任务状态 queued → running → succeeded/failed，助手状态 running → completed/failed；同会话执行时新提交返回 409。失败保留前置产物，不写成功记忆；重启标记中断，不自动重放。

本地标准库服务与 JSON 存储用于开发演示。生产系统还需鉴权、ASGI、持久队列、数据库、对象存储、并发控制和清理策略。默认配置未连接真实模型或数据库；HTTP 遥感模型和 OpenAI 兼容大模型已提供可配置接口。

## 7. 按文件新增工具与技能

### 新增工具实现

每个工具独立放在 `tools/`，不需要修改共享注册器或 `tools/__init__.py` 才能由配置加载。以现有 detection 能力增加建筑检测实现为例：

1. 新建 `tools/building_detection.py`，定义 `BuildingDetectionTool`，继承 `DetectionTool`。随附文件可直接参考，统一接收 model、default_parameters、timeout_seconds。
2. 在 `config/tools.json` 的 detection 绑定将 factory 改为 `tools.building_detection:BuildingDetectionTool`，model 指向已配置模型 ID。parameters 会覆盖类中的默认值。
3. 重启服务。`GET /api/tools` 的 implementation 字段可查看实际加载的模块与类。

配套完整配置是 `config/tools.example.json`，可通过 `--tools-config` 切换。默认注册表每个 operation 只绑定一个实现，换 factory 表示替换该能力实现；当前不支持同时按多个工具 ID 动态选择。模型连接、权重和设备仍放在 models.json。

### 新增技能流程

1. 复制 `skills/building_survey.example.json` 为 `skills/my_building_survey.json`。
2. 修改 id（全局唯一）、name、description、version、goal、whenToUse、deliverables、limitations 和 steps。每个步骤写 id、type、title；tool 步骤额外指定 operation 和 parameters，参数直接跟随这一次调用。
3. 若想优先使用该流程，添加 `"priority": 10`；默认值为 0。同操作按 priority 降序选择，同优先级按文件名排序后的加载顺序选择。当前不按自然语言语义选择多个同类技能。
4. 重启后扫描 `skills/*.json`，每个文件须为一个对象。`.example.json` 不参与目录扫描。重复 ID、无效 JSON 和不支持的参数会阻止启动并报错。

`--skills-config` 支持指定另一个技能目录或单个 JSON 文件，表示替换默认技能集合，非叠加。显式文件可加载 `.example.json`；旧版单文件列表仍兼容。

### 新增全新能力类型

目录扩展机制支持已有操作的实现与组合。若新增当前五种以外的操作，例如超分辨率，还需依次扩展 `app/contracts.py` 的操作与参数契约、`tools/base.py` 的输入约束、新工具文件、模型声明与 config/tools.json 绑定、对应技能文件，以及 `app/chat.py` / `app/agent.py` 中的识别和规划规则；界面有固定展示时也要同步调整。不要只新增文件就认为系统能自动识别全新能力。

## 8. Skill 应围绕具体任务编写

Tool 提供单步能力，例如目标检测；Skill 描述一次完整任务，例如建筑目标调查。默认技能已经改为土地覆盖调查、建筑与船舶清查、两期变化调查、多源影像入库前整理、植被季节变化调查。工具的参数说明仍在工具 Schema 中。

建筑调查示例 `skills/building_survey.example.json` 的执行顺序：

1. 检查调查影像的输入数量、模态与元数据约束。
2. 调用 preprocessing 准备检测输入，下游读取其输出引用。
3. 调用 detection，仅选择 building，阈值为 0.9。
4. 汇总数据 ID、各工具摘要、产物 ID 与限制说明，保存到任务的 report 字段。

步骤类型由 `app/agent.py` 执行：

| type | 实际行为 |
| --- | --- |
| validate_inputs | 执行已有元数据约束检查，记录检查结果；不检查影像像素质量 |
| tool | 调用 operation 对应工具，使用本步骤 parameters，保存产物 |
| summarize | 汇总已有工具摘要与引用，生成任务 report；不调用新模型，也不做额外统计推断 |

goal、whenToUse、deliverables 和 limitations 表达任务意图、适用情形、交付要求与限制；这些字段不能自行执行算法。真正执行的是 steps 中受支持的步骤。旧版字符串 steps 和顶层按 operation 分组的 parameters 仍兼容，新格式优先使用步骤内参数。

failurePolicy 当前仅接受 stop：工具内部先处理校验反馈重试，三次校验失败熔断，或发生其他执行错误后，停止后续步骤并保留已有产物。当前没有技能条件分支、循环或语义技能选择。要加“云量过高换一景”“无目标则降低阈值重试”等流程，需先实现对应检查工具和分支执行器，再加入可执行步骤，不能只写在 description 中。

任务报告随 `/api/runs/:id` 返回并持久化，页面可展开查看，报告中的大结果仍通过产物引用访问。示例模型仍为模拟；报告不会将模拟检测当成真实调查结论。

## 9. 可开关的模型结果验证器

调用链固定为 `ToolRegistry.execute → app.retry.execute_validated → tool.execute（基础契约检查）→ ValidatorRegistry.validate`；校验通过后才保存产物和执行后续步骤，校验失败则进入反馈重试。验证器是工具执行中的结果校验阶段，技能无需重复声明。Agent、CLI tool/run 和 HTTP 工具接口均使用注册器；直接调用低层 tool.execute 仅执行基础契约检查。

默认配置为 config/validators.json，关闭示例为 config/validators.example.json。顶层 enabled=false 关闭所有业务验证器；validators 中对应条目的 enabled=false 只关闭该项。两者都为 true 时执行。未配置的操作返回 skipped/not_configured；当前只实现 detection，其他能力保留基础检查。

| 检测约束 | 含义 |
| --- | --- |
| minConfidence | 与本次工具 confidenceThreshold 取较大值，输出置信度还须 ≤1 |
| allowedClasses | 与本次 targetClasses 取交集，输出标签须在交集中 |
| minTargets / maxTargets | 目标数量上下限，默认允许零目标，不强制模型找到目标 |
| withinInputBounds | 是否要求几何顶点在输入影像 WGS84 bbox 内 |

还检查 FeatureCollection/features、Feature/properties、有限数值、EPSG:4326 输出坐标系、Point/Polygon 二维经纬度。Polygon 环至少四点且闭合。DatasetRef.bbox 始终为 WGS84 范围，crs 表示栅格本身坐标系。当前不接受 MultiPolygon、像素坐标或仅 bbox 输出，需由适配器转换。不评估真实检测精度，不验证几何拓扑，不做重投影。

通过或跳过的报告保存在 ToolResult.validation、产物 JSON、产物索引与 run.steps。单次校验失败抛出 OUTPUT_VALIDATION_FAILED，由重试执行器捕获；累计三次失败后抛出 VALIDATION_CIRCUIT_OPEN，当前步骤失败、后续步骤停止；保留前置产物，异常结果不保存、不写成功记忆、不生成后续报告。独立工具 API 返回 HTTP 422，error.validation 含详情，错误列表最多保留 20 条。页面可展开查看各阶段状态与失败原因。

关闭开关仅跳过业务约束；ModelPrediction/ToolResult 类型、JSON、NaN/Inf 等基础契约仍检查。即使关闭也不接受非法配置。修改配置后重启，聊天和 HTTP 请求不能临时关闭开关。

```powershell
# 默认启用检测结果校验
python -B -X utf8 main.py
# 切换关闭总开关的完整配置
python -B -X utf8 main.py --validators-config config/validators.example.json
# 演示严格约束拦截和关闭后跳过
python -B -X utf8 -m examples.demo validators
```

run.ps1 对应参数为 -ValidatorsConfig，Application 为 validators_config，load_tools 为 validators_path。注入 ToolRegistry 时，在其 validators 参数注入 ValidatorRegistry；不能同时向 Application 传 tools 对象和验证器配置路径。

新增验证器：在 validators/ 新建独立 Python 文件，实现 base.py 的 ResultValidator 协议（id、operation、validate）；在 registry.py 的 VALIDATORS 映射注册，在配置中加入该操作的 enabled 与 constraints。validate 返回 status、errors 等有限 JSON 报告，failed 时注册器统一抛异常。各验证器负责自身配置校验，不能修改模型结果，目录保持单层。

## 10. 校验反馈重试与三次失败熔断

`app/retry.py` 独立负责重试，MAX_ATTEMPTS 固定为 3，包含首次调用，即最多重试两次。每次结果都重新验证，一次通过即继续。校验阈值、目标类别、输入数据及原始请求参数在重试时不放宽或改写。

模型适配器通过 `ModelInput.retry_context` 接收 attempt、maxAttempts、previousFailures 和 instruction。previousFailures 含此前每次尝试的校验报告与具体错误，不包含失败影像或完整输出 payload。工具从内部 ToolRequest 复制此字段，不接受网页/HTTP 临时改写重试次数或反馈。适配器可读取错误来修正输出；框架不会自动编写修复算法。默认模拟模型不使用反馈，固定错误会重复失败并触发熔断。

```python
async def predict(inputs):
    feedback = inputs.retry_context.get('previousFailures', [])
    # 按 SDK 能力使用 feedback 中的 validation.errors 修正生成/推理过程。
    # 原约束保持不变；返回正常 ModelPrediction，再由框架重新校验。
```

熔断范围为当前工具调用，不是全局禁用模型。第三次仍校验失败后返回 VALIDATION_CIRCUIT_OPEN；错误消息给出三次失败与最后原因，validation.attempts 包含每次原因，circuitState=open。新任务从第 1 次开始，不受前一任务计数影响。通过或跳过时 circuitState=closed，attemptCount 给出实际调用次数。

开启校验时才可能触发此重试。校验关闭/未配置时只调用一次并记录 skipped；基础契约错误、SDK 异常、超时不属于验证器反馈，直接停止，不自动重试。工具 timeoutSeconds 与 Agent 外层超时约束整个重试过程，重试不会重置总时间预算。到时取消后不再启动下一次；同步 SDK 线程仍须由 SDK 自行支持取消，框架不能强制结束线程。

Agent 通过 on_attempt 回调实时保存 run.steps[].attempts 和 model_attempt 事件，网页展示每次尝试状态、错误与熔断结果。结果通过后才持久化正式产物及成功记忆，前三次失败不会生成多份产物；失败原因记录仍会保留。重启不重放未完成尝试。

运行 `python -B -X utf8 -m examples.demo validators`：依次演示严格阈值三次失败熔断、关闭校验跳过、适配器读取反馈后第二次修正成功。

## 11. 远程遥感 API 与本地部署的规划大模型

### A. 遥感模型服务器：models[].provider=http_api

示例配置 config/models.remote.example.json 中，两项默认模型都改为 http_api，工具绑定的 ID 保持不变。单个条目示例：

```json
{
  "id": "demo-core", "provider": "http_api", "enabled": true,
  "mode": "real", "version": "server-model-v1",
  "operations": ["detection"], "device": "server", "weightsPath": null,
  "options": {
    "endpoint": "http://模型服务器:8100/predict",
    "apiKeyEnv": "TERRA_MODEL_API_KEY", "timeoutSeconds": 60
  }
}
```

operations 必须包含 tools.json 绑定所需能力；只提供 detection 的服务器应单独新增模型并只更换 detection 绑定，其他模型保留原配置。endpoint 是完整推理地址，不自动追加路径。认证使用 Authorization: Bearer，从指定环境变量读取；无认证的内网调试服务 apiKeyEnv=null。http_api 不指定本地权重，权重和 GPU 设备由服务器管理。

POST 请求为 `{model, modelVersion, input}`。input 直接对应 app/contracts.py 的 ModelInput，字段使用 Python snake_case：operation、run_id、rasters、parameters、upstream_artifact_ids、interface_version、retry_context。rasters 包含 dataset_id、uri、bbox、crs、band_order、role、tile_size 等标准输入声明。bbox 是 WGS84 范围，crs 是栅格网格坐标系。

响应固定为：

```json
{
  "summary": "检测完成：1 个建筑目标",
  "payload": {
    "type": "FeatureCollection", "coordinateReferenceSystem": "EPSG:4326",
    "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [121.15,31.15]},
                  "properties": {"class": "building", "confidence": 0.92}}]
  },
  "synthetic": false
}
```

真实模型设置 synthetic=false，协议示例服务始终返回 true。app/remote_model.py 适配响应，再走原有验证器和三次失败熔断。服务端读取 input.retry_context.previousFailures 使用校验原因修正输出；HTTP/认证/网络错误与非法响应格式直接失败，不混入业务验证重试。

examples/remote_server.py 可单独启动，predict(body) 是替换为实际 SDK/权重推理的位置；当前调用 MockModelLibrary，仅验证协议。服务端必须能访问 uri：Agent 本机盘符、mock:// URI 不代表服务器可读，真实使用需配置对象存储 URI 或双方可访问的挂载。处理后的 URI 同样须可被后续模型服务器读取。大影像和大结果不通过 HTTP JSON 传输。

### B. 对话与规划：llm.provider=openai_compatible

config/models.vllm.example.json 是完整模板：llm.enabled=true，baseUrl 指向服务器的 `/v1`，model 与服务公开名称一致，后端自动追加 `/chat/completions`。apiKeyEnv=null 表示不加认证；配置变量名但没设置变量会启动失败，不会偷偷使用模拟模型。

服务器启动示意（在具备 vLLM 环境的 GPU 服务器执行，模型路径替换为自己的）：

```bash
vllm serve /models/your-instruct-model --host 0.0.0.0 --port 8000 --served-model-name remote-sensing-planner --api-key YOUR_SERVER_KEY
```

Agent 机器配置 baseUrl 为 `http://服务器IP:8000/v1`，model 为 remote-sensing-planner，然后执行：

```powershell
$env:TERRA_LLM_API_KEY = "与服务器一致的密钥"
python -B -X utf8 main.py --models-config config/models.vllm.example.json
```

vLLM 模型需支持聊天模板与中文 JSON 指令。jsonMode=true 请求 response_format=json_object；若服务不支持该选项可设 false，此时仍必须返回严格 JSON。maxOutputTokens 控制输出长度，tokenParameter 默认 max_tokens，可改 max_completion_tokens；temperature 可为 null 以省略该参数。当前为非流式 Chat Completions，未实现 Responses API、模型原生 function calling 或任意远程代码执行。

LLMPlanner 生成 `{kind, reply, operations, datasetIds}`；聊天支持问答与至多五个顺序操作。后台检查操作白名单、数据 ID、用户显式选择，再交给 Agent 现有输入约束与技能执行器。不让模型直接执行代码、修改校验开关或扩大权限。技能仍按 operation/priority 选取。/api/runs 对显式操作和数据直接执行，对缺少数据的请求使用 LLM 规划；复杂多任务使用聊天接口。

LLM 只收到最多100条数据元数据、技能定义、最近5条成功记忆和6条消息各500字片段，受24,000字节预算约束；不传影像字节和完整结果 payload。当前消息保存在本地，LLM API 无远端会话依赖。任务完成后仅将结果摘要给模型解释；解释失败时明确显示错误并保留原始摘要。API 规划错误不会静默回退为规则结果。

### C. 组合使用与故障定位

要同时调用远程遥感和 vLLM，将 vLLM 模板的 llm 段复制到远程模型配置，修改各自地址后用 --models-config 启动。默认 models.json 保持离线可运行。GET /api/health 返回实际 planner、llm.enabled/model；页面连接状态显示模型名称。

共享传输在 app/http_client.py：工作线程发送有超时的 JSON HTTP 请求，不跟随重定向；请求最多256 KiB、响应最多1 MiB，异常不回显服务响应体或密钥。密钥支持配置中的 apiKey 或 apiKeyEnv 环境变量；不自动加载 .env，不写入运行状态或返回给页面。HTTP 可用于内网自建部署；跨非可信网络应配置 HTTPS。取消等待不能强杀同步 HTTP 线程，服务器需结合 run_id/attempt 自行管理幂等与取消。

本地测试：`python -B -X utf8 -m unittest tests.test_remote_api -v`，启动真实回环 HTTP 服务，验证远程推理、重试反馈、LLM 规划/执行/解释、认证、无效计划和故障处理。此测试不表示已访问你的 GPU 或 vLLM 实例。

协议依据：[vLLM OpenAI-Compatible Server](https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/)、[OpenAI JSON 输出说明](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=chat)。

## 12. 在线与离线模型预设、手动切换

右上角“切换模型”打开弹窗，分别选择规划与遥感工具方案后应用。模型切换是服务全局设置，不是按会话选择。新任务使用新实例，旧任务继续使用旧模型，校验与重试过程中不会改换实例。正在执行的同一会话仍返回 SESSION_BUSY。任务与消息保存 modelSelection，历史结果不因切换改变。

### 预设与准备工作

| 规划预设 | 启用前准备 |
| --- | --- |
| rules | 无，规则规划，无大模型 |
| openai | OPENAI_API_KEY、TERRA_OPENAI_MODEL（可访问的 Chat Completions 模型名） |
| deepseek | DEEPSEEK_API_KEY；默认 deepseek-flash，可按服务权限改预设 |
| qwen | DASHSCOPE_API_KEY、TERRA_QWEN_BASE_URL（所在工作空间的兼容 /v1 地址）、TERRA_QWEN_MODEL |
| vllm | TERRA_VLLM_URL（含 /v1）、TERRA_VLLM_MODEL；先启动服务器 |
| ollama | TERRA_OLLAMA_MODEL；先下载对应模型并启动本机 11434 服务 |
| lmstudio | TERRA_LMSTUDIO_MODEL；先加载模型并启动本机 1234 服务 |
| custom | TERRA_CUSTOM_URL、TERRA_CUSTOM_MODEL、TERRA_CUSTOM_API_KEY |

本地服务默认 apiKeyEnv=null；开启认证后在预设 llm 中改为实际密钥变量名。通义千问的地址与模型名由接入方填写，避免把不同地域或工作空间混用。选择页面只显示缺失变量名称，不显示变量值。

| 遥感预设 | 实际行为 |
| --- | --- |
| demo | models.offline.example.json，独立模拟模型组合，无需网络 |
| python-demo | models.example.json，本地函数包装演示，仍为模拟输出 |
| remote | models.remote.example.json，调用配置的 /predict，需先启动服务 |
| local-weights | models.local.example.json，本地分类权重模板；其余能力保持模拟 |

local-weights 默认待配置：需提供 weights/classifier.pt 或修改 weightsPath，并实现 factory 指向的 Python 包。项目不自带该权重或框架代码，不会将模板伪装成已部署模型。本地大模型通过 vLLM/Ollama/LM Studio 的服务推理，不由 Agent 加载其权重。启动配置 startup 选项恢复本次进程最初加载的模型。

### 预设配置格式与扩展

config/model_profiles.json 的 planners 每项为 id/name/category/description/llm；tools 每项为 id/name/category/description/modelsConfig。category 为 online/local/demo。ID 唯一且不能使用保留值 startup。新增预设直接加一个条目即可，不需要新增后端分支。

llm 与 models.json 中的同名段格式相同；字段值写为 `$ENV:变量名` 时，选择前从当前后端进程环境读取，缺少则显示待配置。apiKeyEnv 仍填密钥变量名称；密钥明文填 apiKey。modelsConfig 指向项目内可信配置文件，浏览器只提交预设 ID，不能提交地址、路径、工厂或密钥。模型预设文件修改后需重启；切换已加载的预设不需重启。PowerShell 新设置环境变量后，需要从该窗口重启后端，已有进程看不到其他窗口新变量。

```powershell
$env:TERRA_VLLM_URL = "http://服务器IP:8000/v1"
$env:TERRA_VLLM_MODEL = "remote-sensing-planner"
.\run.ps1
```

配置就绪仅表示本地检查通过，没有联网健康探测、模型下载、启动进程或推理计费。首次实际调用才能确认连通性、模型权限和 JSON 输出支持；失败时明确报告，不自动使用其他模型。

### API、原子性与持久化

GET /api/models 返回 selection、planners、tools、scope、notice，每项含 configReady 与 status。POST /api/models/select 请求固定为 `{"plannerId":"rules","toolsId":"demo"}`。后端先在工作线程构建候选模型并校验技能所需工具，再持久化选择，最后替换执行器；任意准备失败保留原方案。没有额外创建一个 Store，所以不会将运行中任务误标成进程中断。

成功选择只保存两个 ID 至 Store.state.modelSelection，不保存密钥。重启尝试恢复；若配置缺失或密钥不可用，回到本次启动配置并在接口及弹窗 notice 明确提示。旧执行器在任务完成后可释放；进程关闭会等待各保留执行器完成。要清除选择，可在页面应用 startup/startup。

预设接口依据：[DeepSeek](https://api-docs.deepseek.com/)、[通义千问兼容接口](https://help.aliyun.com/en/model-studio/compatibility-of-openai-with-dashscope)、[LM Studio](https://lmstudio.ai/docs/developer/core/server)、[vLLM](https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/)。供应商模型名可在预设中调整。

## 13. 在 config 中填写 API Key

模型预设已支持自动刷新：保存 model_profiles.json 后，关闭并重新打开“切换模型”面板即可重新读取，无需重启。应用方案前也会重新检查文件变化；正在运行的模型实例不会被文件编辑替换，需手动应用新方案。若文件 JSON 无效，保留原模型，显示配置错误。

网页预设使用 config/model_profiles.json；找到 planners 中对应供应商的 llm，在 `"apiKey": ""` 中填密钥即可。在线预设已给出地址、模型名、温度、输出长度、超时与 JSON 模式，无需再设置模型名/地址环境变量。模型名和地域地址仍可按自己的账号权限修改。重启服务后在右上角切换到该预设。

密钥优先级：非空 apiKey → apiKeyEnv 指定的环境变量。apiKey 为空且 apiKeyEnv 非空时，缺少环境变量会显示待配置，不会发送无认证请求。无认证的本地服务将 apiKey 留空、apiKeyEnv=null；有认证时可直接填 apiKey。

| 预设 ID | 已填写的模型 | Base URL |
| --- | --- | --- |
| openai | gpt-4.1-mini | https://api.openai.com/v1 |
| deepseek | deepseek-flash | https://api.deepseek.com |
| qwen | qwen-plus | https://dashscope.aliyuncs.com/compatible-mode/v1 |
| vllm | remote-sensing-planner（与 served-model-name 一致） | http://127.0.0.1:8000/v1 |
| ollama | qwen3:8b（需已下载） | http://127.0.0.1:11434/v1 |
| lmstudio | your-loaded-model（需改为已加载模型 ID） | http://127.0.0.1:1234/v1 |
| custom | your-model-id（需修改） | http://127.0.0.1:8000/v1 |

API Key 仅用作 HTTP Authorization，不发送到页面、不写入任务与选择状态、不进入 LLM 消息体；配置文件本身包含用户填写的密钥。LLMClient 不将 apiKey 保存在可序列化的配置摘要中。远程遥感模型 options 也支持同样的 apiKey 优先级。

前面第12节的环境变量表对应可选的 `$ENV:` 引用方式；当前默认预设已改为直接填写值，只有密钥环境变量作为备选保留。

预设依据：[OpenAI GPT-4.1 mini](https://developers.openai.com/api/docs/models/gpt-4.1-mini)、[通义千问](https://help.aliyun.com/en/model-studio/use-bailian-in-langchain)、[DeepSeek](https://api-docs.deepseek.com/)。
