# 格式与边界

Python 3.10+ 和 SQLite FTS5 为基础。EPUB/TXT 标准库可用；PDF 文字层按本机已安装的 PyMuPDF、pypdf、pdftotext、macOS PDFKit 提取。可在独立虚拟环境 `python3 -m pip install pypdf` 安装文字 PDF 支持。PyMuPDF 还支持原页渲染，采用 AGPL/商业双许可，按其许可使用；本仓库不捆绑第三方二进制。

Kindle AZW3/MOBI 及扩展格式通过用户自行安装的 Calibre ebook-convert 转译；不绕过 DRM，不保证损坏/加密文件可读。Calibre 使用 GPLv3，本仓库只调用本机程序。

图片扫描 PDF 必须先用本地 OCR 工具生成另存副本，再导入；不要覆盖原书。混合页面、竖排、脚注、诗歌、表格和公式需原页校对，不能用文本存在来证明全书完整。PDF 重排只改善可抽取文字的可读性，不会补回漏识别内容。没有可靠目录时按页或顺序分节，不强行猜分册。

跨 Agent：采用标准 SKILL.md + 相对资源路径；支持 Skill 的产品按自己的安装入口加载完整文件夹，不支持自动发现但有本地执行的 Agent 可直接读取 SKILL.md。仅聊天、没有本地文件/终端的产品无法独立安装。当前 macOS 本机验证，其余操作系统和各 Agent 客户端不能标为已经实测。

参考：
- https://agentskills.io/specification
- https://docs.python.org/3/library/sqlite3.html
- https://pypdf.readthedocs.io/en/stable/
- https://pymupdf.readthedocs.io/en/latest/about.html
- https://manual.calibre-ebook.com/generated/en/ebook-convert.html
