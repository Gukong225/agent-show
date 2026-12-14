# MFT 模型工具接入

现已支持“地物分类并生成分类图”：独立工具读取真实预测及已验证空间索引，生成网页可预览、可下载的分类图。代码位置、输入输出与测试像素范围见 [CLASSIFICATION_MAP.md](CLASSIFICATION_MAP.md)。

真实 Houston 高光谱与 LiDAR 融合分类。默认网页、CLI 与 Agent 均已注册 Houston 数据及专用技能。`config/integrations.json` 将 `houston-mft-test` 路由到 MFT，普通数据仍调用通用模型；切换模型预设也保留这条数据路由。专用示例入口仍可使用。

网页刷新后，在数据目录中选择 `houston-mft-test`，或在新对话直接输入“对 Houston 高光谱和 LiDAR 做分类”。若已选中其他数据，请先清空选择。本地网页需要 SSH 隧道连接服务器 8101 端口；服务器网页直接连接本机模型服务。服务不可达会明确报错，不降级为模拟分类。

默认集成的代码位置：`app/integrations.py` 安装数据专用路由，`tools/registry.py` 按数据选择工具，`app/skills.py` 按数据选择技能，`config/datasets.json` 保存 Houston 索引与中英文别名，`skills/mft_classification.json` 是启用的专用流程。`app/chat.py` 和 `app/agent.py` 支持别名匹配，`web/app.js` 区分真实配对 patch 与模拟影像。

## 代码位置与执行环境

| 文件 | 职责 / 执行位置 |
|---|---|
| `tools/mft.py` | Agent / Python 3.11；校验配对数据索引、固定标签与预处理约束 |
| `tools/mft_worker.py` | 模型服务器 / FMambaBackup / Python 3.8；读 MAT → 融合推理 → 保存预测 |
| `app/remote_model.py` | Agent；沿用标准 ModelInput → HTTP → ModelPrediction |
| `config/mft.worker.json` | 模型源代码、state_dict 权重、GPU、batchSize、产物路径、数据索引白名单 |
| `config/models.mft.example.json` | Agent 的 HTTP 模型地址、ID、版本和超时 |
| `config/tools.mft.example.json` | classification → MFT 工具绑定 |
| `config/validators.mft.example.json` | 全局/单项校验开关及约束 |
| `validators/classification.py` | Agent；校验类别、占比、计数、指标与预测文件引用 |
| `skills/mft_classification.example.json` | 检查索引 → 配对融合分类 → 汇总报告 |
| `examples/mft.py` | 注入真实 patch 索引，提供工具、Agent、连续对话入口 |
| `tests/test_mft.py` | 输入限制、校验重试恢复及三次熔断测试 |

执行链：入口 → 技能 → MFT 工具 → HTTP 模型服务 → 结果校验 → `app/retry.py` → `app/store.py`。数据和权重只在模型服务器读取，上下文只保存索引与摘要。源码均直接放在原有一级目录中。

## 服务器启动与调用

### 本地连接故障排查（2026-12-14）

本次故障是本地 SSH 隧道未运行：网页 3000 正常、服务器 8101 `/health` 正常，但本地 8101 无监听，导致 `MODEL_API_CONNECTION_ERROR`。服务器服务只监听回环地址，启动本地 Agent 不会自动建立 SSH 隧道。

在**本地 Windows 项目根目录**另开一个 PowerShell：

```powershell
powershell -ExecutionPolicy Bypass -File .\connect-tools.ps1
```

保持该终端打开，脚本使用本地 SSH 密钥转发 8101，启用连接保活，断线后每 5 秒重连；Ctrl+C 停止。已经连接且 MFT 健康时直接返回，不重复创建隧道。这是手动启动脚本，没有注册开机自启。私钥默认 `$env:USERPROFILE\.ssh\sacvft_server_ed25519`，可用 `-KeyPath` 修改；首次连接需预先通过正常 SSH 核对并信任服务器主机密钥。

另一个本地终端检查：

```powershell
powershell -ExecutionPolicy Bypass -File .\connect-tools.ps1 -Check
```

若隧道已连通但健康检查仍失败，在**服务器**执行 `curl http://127.0.0.1:8101/health`，再检查模型服务日志。分类与分类图均通过同一个 8101 端口调用。无需修改规划大模型的 API Key，也无需把模型服务暴露到公网。更改 `-LocalPort` 时须同步修改 `config/models.mft.example.json` 的 endpoint。

恢复隧道后，本地网页 API 实测任务 `dc6617d3-93e5-4f8f-9c80-05ab2181752c` 全部四步成功：检查配对索引、真实 MFT 推理、分类图、报告；12,197 个样本、15 类，分类及制图结果校验均首次通过，`synthetic=false`。脚本语法与 `-Check` 健康检查通过。

模型服务启动一次即可，已经运行时不用重复启动：

```bash
cd /media/xd132/USER_new/jjh/agent-show
/home/xd132/anaconda3/envs/FMambaBackup/bin/python -B -u \
  tools/mft_worker.py --config config/mft.worker.json --port 8101
```

另一个终端运行 Agent 自己的 Python 3.11：

```bash
cd /media/xd132/USER_new/jjh/agent-show
curl http://127.0.0.1:8101/health
./.venv/bin/python -B -X utf8 -m examples.mft tool
./.venv/bin/python -B -X utf8 -m examples.mft agent
./.venv/bin/python -B -X utf8 -m examples.mft chat
```

最后一个命令进入连续对话，可输入“对 Houston 高光谱和 LiDAR 做分类”。专用实例默认关闭规划大模型，规则规划器也能执行真实工具。

模型服务仅监听 `127.0.0.1:8101`，串行执行 GPU 推理。本机 Agent 连接服务器时可建立 SSH 隧道，然后使用相同的本机 HTTP 地址：

```powershell
ssh -i "$env:USERPROFILE\.ssh\sacvft_server_ed25519" -p 22 -N -L 8101:127.0.0.1:8101 xd132@10.193.230.174
```

## 输入输出约定

输入一个 `DatasetRef`，URI 为 `mft://houston-test`。服务器只按配置白名单解析 URI，客户端不能指定任意文件路径。

| 数据 | 格式 |
|---|---|
| HSI | MAT 的 `Data`，float32、`(N,11,11,144)` |
| LiDAR | MAT 的 `Data`，float32、`(N,11,11,1)`，与 HSI 同序配准 |
| 真值，可选 | MAT 的 `Data`，N 个 1–15 整数，仅用于指标计算 |
| 类别 | Houston 固定 15 类，见 `tools/mft.py` 中 HOUSTON_CLASSES |
| 预处理 | patch 已按训练约定准备；拒绝重复归一化、缩放或波段重排 |

worker 从 `net_params_MFT.pkl` 加载 state_dict，不反序列化旧整模型 `.pt`。原 `MFT.py` 导入即训练，因此仅通过 AST 编译其中的模型类。源文件必须是维护者信任且与权重匹配的版本；更换架构时需同时调整 worker 构造参数。

输出 `synthetic=False`，payload 包含 sampleCount、15 类 count/fraction、predictionsUri；有真值时附加 OA、AA、Kappa（为比率，Kappa 可为负）。预测保存在服务器 `.runtime/mft-results/*.npz`，键 predictions、标签 1–15。file:// 引用指向模型服务器，不自动下载到浏览器或本机。

分类校验失败会携带原因反馈重试，三次失败熔断。确定性推理无法靠重试自动提高精度；HTTP、输入格式和 SDK 错误沿用原有快速失败行为。修改验证器配置的全局或单项 enabled 可以关闭结果校验；必要的输入和张量结构检查仍执行。

## 新增数据与限制

在 worker 配置 datasets 中新增 URI 与配对文件路径，再在数据目录连接器中注册相同 URI。没有真值时移除 labelsPath，仍可分类。其他类别、波段数或训练集的权重需另配模型实现，不能只改权重路径。

目前只处理已准备的 patch，支持测试像素分类图；不实现原始 GeoTIFF 切块、归一化、LiDAR 配准或完整场景地理配准制图。样本占比不是区域面积占比。示例索引中日期、范围和分辨率含明确说明的占位元数据，不能用于时空分析；生产接入应补齐真实元数据与逐样本坐标。

## 已执行的验证

2026-12-11：本地 83 项测试通过。服务器 FMambaBackup 的真实 HTTP 工具调用通过分类校验，完整 Agent 流程三个步骤全部成功。当前 state_dict 在 Houston 的 12,197 个测试样本上：OA 87.6281%、AA 89.0163%、Kappa 0.865663，与原 Iter2 指标一致。

已启动服务的日志是 `.runtime/mft-worker.log`，PID 文件是 `.runtime/mft-worker.pid`；工具调用结果在 `.runtime/mft-tool-result.json`，Agent 结果在 `.runtime/mft-agent-result.json`。这是当前进程的后台运行，不是开机自启配置。
