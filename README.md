# 私人图书馆 · Private Library Skill

让有本地执行能力的 Agent，为你搭建一间能读、能查、能持续加书的私人图书馆。

沿用五场景阅读界面、八套色板和精细排版；包含书架、分层目录、版本折叠、全文搜索定位、续读、批注草稿、划词查询与增量入库。日常阅读和检索在本机完成，不需要模型 API。

![书架实拍](docs/screenshots/shelf.jpg)

![跨书对照实拍](docs/screenshots/compare.jpg)

## 安装

下载仓库 ZIP，或克隆后，将 `skills/private-library` 整个文件夹安装到你的 Agent 的 Skill 目录。不要只复制 SKILL.md，程序与样例也需要保留。

给 Agent：

> 请读取 private-library Skill，在我指定的本地空文件夹搭建私人图书馆，装入演示书，启动并验证目录、搜索、笔记和续读。不要扫描其他文件夹，不动原文件。

也可在仓库根目录直接执行：

```sh
python3 skills/private-library/scripts/init_library.py "你的书库绝对路径" --demo
python3 "你的书库绝对路径/_系统/library.py" start
```

需要 Python 3.10+、SQLite FTS5、现代浏览器。Windows 可使用 `py -3` 代替 python3。安装后 macOS 可双击「打开图书馆.command」，Windows 可双击「打开图书馆.bat」。服务只监听本机，自动寻找空闲端口。

## 平时怎么用

新书复制到书库的 `原书入库/`，运行 `python3 "书库路径/_系统/library.py" sync`，再在页面刷新目录。持续自动导入可运行同一命令的 `watch` 子命令；关闭终端或 Ctrl+C 停止。只读原文件，按文件哈希去重，失败会明确列出。

八套主题、字体字号、行距、段距、版心和栏宽可在页面调。分类/书名/作者/同义词通过书库 `_系统/metadata_overrides.json` 修改；更多说明见 [使用](skills/private-library/references/reading.md)、[维护](skills/private-library/references/operations.md)、[格式限制](skills/private-library/references/formats.md)。

## 兼容范围

Skill 使用 [Agent Skills 通用格式](https://agentskills.io/specification)。Codex、Cola、Antigravity、Claude Code、Workbench/WorkBuddy、豆包等客户端能否直接安装，取决于其 Skill 加载、本地文件和终端能力；不能仅靠一个名称保证兼容。没有 Skill 安装入口时，让有本地执行能力的 Agent 直接读取本目录 SKILL.md。纯聊天产品不够。

当前以 macOS + Python + Chrome 验证；Windows/Linux 做了兼容适配，但未在真实系统验收。EPUB/TXT 无第三方包；PDF/Kindle/OCR 按需安装额外工具。

## 示例、隐私与许可

附 10 本**原创短篇演示材料**，用于试功能，不含作者的真实藏书。商业电子书及其译本不能因购买或私人持有就随开源仓库再分发；请自行导入有权使用的书。

原书、笔记、进度、个人路径、账户和真实书目记录均不在发布包中。外部翻译/百科链接会在点击后发送所选文字，AI 提示词由用户自行决定是否发送。书库不是公网多用户服务，不要直接开放端口。

项目代码和原创示例采用 MIT；可选依赖遵循各自许可。[第三方说明](THIRD_PARTY.md)。

## 可插拔 OCR（v1.1.0）

两套本机选配：① Apple Vision 复用 macOS 框架，无额外模型下载；② Marker / MinerU 适合磁盘充裕的复杂版面需求。云端 Mistral 仅显式 `--ocr mistral` 且配置 Key 后上传。默认 auto 仅本地，不自动转云端，不做猜测式全局替换；保留原页校对侧车。[安装与运行说明](skills/private-library/references/ocr.md)。
