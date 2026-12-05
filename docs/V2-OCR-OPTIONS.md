> 2026-12-06 更新：可插拔 OCR 已合入 v1.1.0，当前操作以 [OCR 使用说明](../skills/private-library/references/ocr.md) 为准。以下保留原设计记录。

# v2 OCR 选配计划

状态：设计记录，尚未合入 v2 运行代码，v1 保持零强制新增依赖。不要把以下选配安装当成当前 v1 已支持的参数。更新于 2026-12-05。

| 选择 | 额外磁盘与下载 | 适合的资料 | 边界 |
|---|---|---|---|
| macOS Apple Vision 轻量离线 | 复用系统框架，无需额外 OCR 模型下载；编译工具、临时页和输出仍占空间，不能称总磁盘为零 | 普通扫描文字、单栏书 | 复杂公式、表格和多栏顺序需原页抽查；仅 macOS |
| Marker / MinerU 本地高精选配 | 独立 Python 环境、运行库及模型缓存通常为 GB 级；具体依所选版本与后端核算，不能保证固定 2–4 GB 足够 | 复杂版面、表格、公式、双栏 | 需完整模型和兼容硬件；“高精”不是每本都更准确，先用代表页比对 |
| Mistral OCR API 显式选配 | 不下载本地模型；保存结果仍占空间 | 用户明确允许发给第三方的文档 | 会上传文档并产生服务费用，必须逐次明确选择；无 Key 或未同意上传即停止 |

## 安装与启用设计

- Vision：v2 将提供随项目分发的 Swift 源码和本地构建入口，调用系统 Vision/PDFKit。已有编译工具时直接构建；未安装工具时先告知下载占用并征求用户选择。当前 v1 尚未随包提供该实现，不能给出虚假的一键安装承诺。
- Marker：用户主动选择后在独立虚拟环境安装 `python -m pip install marker-pdf`，核对所选版本 `marker_single --help`；模型首次下载另算。固定版本和本地模式后验证，禁用远端推理/LLM 选配，不能只凭可执行文件存在判定可用。
- MinerU：独立环境执行 `python -m pip install -U mineru` 前，按官方快速开始核对该版本 Python、平台、后端要求。先检查实际模型准备状态，再跑原创小样；不直接套用其他大版本的参数。
- Mistral：v2 才接入显式 `mistral` 选择、密钥环境变量及上传确认；密钥不写入仓库、日志或浏览器静态文件。不得在本地失败时自动转云端。

## v2 合入门槛

1. `auto` 仅探测可用本地引擎；不因环境里有 Key 就上传，不静默安装/下载。
2. OCR 在暂存目录完成，验证页覆盖、顺序、字数和段落；不做猜测式全局错字替换。
3. 保留旧书稿、稳定书目身份、人工元数据、笔记和阅读进度；检测并发编辑后停止覆盖。数据库同步验证通过后才标记 done。
4. 原书只读。开源测试只用原创样本，不含私人藏书、个人绝对路径或凭据。
5. 固定版本后分别审查代码与模型许可及商用限制，不把仓库许可证等同于模型许可证。记录环境、模型实际占用与卸载范围，不自动清缓存。

## 官方资料

- Apple Vision：[文字识别请求](https://developer.apple.com/documentation/vision/vnrecognizetextrequest)
- Marker：[仓库与安装说明](https://github.com/datalab-to/marker)、[版本记录](https://github.com/datalab-to/marker/releases)
- MinerU：[快速开始](https://github.com/opendatalab/MinerU/blob/master/docs/en/quick_start/index.md)、[模型来源](https://github.com/opendatalab/MinerU/blob/master/docs/en/usage/model_source.md)
- Mistral：[官方文档](https://docs.mistral.ai/)

本轮仅记录选配规划，不安装以上包，不下载权重，不发布 v2。
