# 地物分类图工具

默认网页输入“对 Houston 高光谱和 LiDAR 做地物分类并生成分类图”，或未指定数据时输入“地物分类并生成分类图”，会执行：检查输入 → MFT 分类 → 分类结果校验 → 生成分类图 → 分类图校验 → 汇总。只请求分类时不执行制图步骤。

## 各部件的位置

| 文件 | 执行位置与作用 |
|---|---|
| `tools/classification_map.py` | Agent 进程。独立 `rs.classification_map` 工具，读取上游分类产物的 predictionsUri，验证产物与数据一致，不重新分类 |
| `tools/classification_map_worker.py` | 服务器 FMambaBackup。加载预测和空间索引，按像素坐标着色，生成带图例 PNG 与二维标签 NPZ |
| `tools/mft_spatial_index.py` | 模型环境离线准备。通过完整 11×11×144 patch 匹配参考影像，验证归一化、填充方式、唯一坐标和标签一致性 |
| `tools/mft_worker.py` | 模型服务增加 classification_map 请求和仅按 PNG ID 读取图片的接口 |
| `validators/classification_map.py` | 校验真实结果标记、图像 ID、尺寸、绘制数与上游样本数一致、15 类图例及地图范围说明；沿用三次失败熔断 |
| `skills/mft_classification.json` | 启用的任务流程；制图步骤具有 when=classification_map_requested 条件 |
| `app/agent.py` | 根据“分类图/地物图”请求启用制图步骤，自动选择可制图数据；不支持的数据明确报错 |
| `app/llm.py` | 引导大模型选择 classification 流程，由流程内部执行制图，避免拆成缺失上游结果的独立任务 |
| `app/remote_model.py` | 读取远程 PNG，限定 PNG ID、格式与 8 MiB 大小，不接受任意客户端地址 |
| `app/application.py` | `/api/artifacts/<产物ID>/image.png` 同源图片代理，供本地和服务器网页显示 |
| `web/app.js`、`web/style.css` | 对话中的分类图预览、大图链接、PNG 下载 |
| `tests/test_classification_map.py` | 像素位置、类别颜色、NoData、错误坐标、路径约束、上游产物复用和图片读取测试 |

## 配置与产物

`config/models.mft.example.json` 声明 classification 和 classification_map；`config/tools.mft.example.json` 将新操作绑定到独立制图工具；`config/validators.mft.example.json` 控制结果校验开关。

`config/mft.worker.json` 的对应数据条目增加 spatialIndexPath，指向服务器：

```text
/media/xd132/USER_new/jjh/MFT-main/test_runs/20261211_houston/test_spatial_index.npz
```

该索引包含 coordinates（与预测顺序一致的 N×2 行列坐标）、shape（349×1905）和匹配方法信息。已核验所有 12,197 个测试样本，而非假设 patch 顺序就是像素顺序。参考影像使用逐波段 min-max 归一化，邻域验证同时处理边界零填充。

产物在服务器 `.runtime/mft-results/`：PNG 包含标题、分类图、15 类图例；同名 `.labels.npz` 中的 labels 是 349×1905 分类标签数组，0 表示 NoData，1–15 表示 Houston 类别。Agent 返回文件引用、图像 ID、尺寸和摘要，数组不会放入对话上下文。

## 范围限制

当前分类结果来自测试集，所以地图只绘制测试像素；深色背景代表未预测区域，不能当作地物类别。图像以原始影像行列位置绘制，未添加坐标参考系或仿射变换，不是 GeoTIFF，也不是完整场景逐像素分类结果。普通模拟多光谱工具只有占比统计，缺少空间预测，不能据此伪造地物分类图。

图片由现有 8101 模型服务提供，本地网页继续使用现有 SSH 隧道，无需额外图片端口。PNG 请求通过已保存产物 ID 代理，客户端不能指定服务器文件路径。

## 验证记录

2026-12-11：88 项测试全部通过。本地默认网页使用现有 DeepSeek 规划模型，输入“地物分类并生成分类图”后，自动选择 Houston 并完成四个步骤；分类图通过结果校验，网页图片接口返回 44,313 字节的 PNG，绘制 12,197 个预测像素。已检查实际图片的空间布局、标题和 15 类图例。
