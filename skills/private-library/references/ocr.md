# OCR 选配（v1.1.0）

默认 EPUB/TXT 无第三方依赖；文字 PDF 复用已有解析器或 macOS PDFKit。扫描件默认 auto 只选本机 MinerU > Marker > Vision；没有引擎即报错。环境中的云端 Key 不改变此规则。

## 方案一：macOS Apple Vision 轻量离线

无需下载 OCR 模型，使用系统 Vision/PDFKit。已有 Swift 编译工具时运行：

```sh
python3 "书库路径/_系统/build_vision.py"
python3 "书库路径/_系统/ingest_books.py" "书籍.pdf" --ocr vision
python3 "书库路径/_系统/build_index.py"
```

编译工具、二进制、临时页与输出仍占空间，不是总磁盘零占用。未装编译工具时由用户决定是否安装。适合普通单栏扫描；复杂公式、表格及多栏需原页核对。

## 方案二：Marker / MinerU 本地版面解析

用户主动选择后，在独立虚拟环境安装 `marker-pdf` 或 `mineru`，激活该环境后运行导入命令。依赖与模型通常需要 GB 级空间，首次运行可能下载模型；请先按官方文档准备并核对缓存、硬件及代码和模型各自许可。

```sh
python3 -m venv .ocr-venv
. .ocr-venv/bin/activate
python -m pip install marker-pdf
# 或安装 mineru；不要同时安装不需要的引擎
python "书库路径/_系统/ingest_books.py" "书籍.pdf" --ocr marker
```

MinerU 使用 `--ocr mineru`，固定本地 `pipeline` 后端；不兼容版本报错，不猜参数重试。Marker 调用 `marker_single` 默认本地模式，不开启 use_llm，不接受远端配置参数。命令可发现不代表模型已就绪；先用自己的代表页验证。第三方引擎代码及用户环境不属于本工具的网络沙箱。

## 云端 Mistral：仅显式开启

仅在用户同意把该文档发给 Mistral 后，配置环境变量 `MISTRAL_API_KEY` 并逐次传 `--ocr mistral`。密钥不要写入文件或日志。请求会上传原 PDF 并可能收费；auto 或本地失败绝不转云端。

```sh
python3 "书库路径/_系统/ingest_books.py" "允许上传的书籍.pdf" --ocr mistral
python3 "书库路径/_系统/build_index.py"
```

`--ocr none` 禁止 OCR。已有书默认跳过；重跑前备份并核对人工编辑，不要随意 `--force`。不做猜测式全局错字替换；保留原书与 `body-corrections.json` 原页校对侧车。OCR 输出仍需抽查，不等于逐字校订。

官方来源：[Apple Vision](https://developer.apple.com/documentation/vision/vnrecognizetextrequest)、[Marker](https://github.com/datalab-to/marker)、[MinerU](https://github.com/opendatalab/MinerU)、[Mistral OCR](https://docs.mistral.ai/capabilities/document_ai/basic_ocr)。

验证边界：自动化验证路由、隐私守卫和安装升级；本机实测 Vision。未安装大型引擎、未调用付费 Mistral，不宣称完成三者真实模型验收。
