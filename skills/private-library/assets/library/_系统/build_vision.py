"""Build optional Apple Vision helper using existing local Xcode tools."""
import pathlib, shutil, subprocess, sys
root = pathlib.Path(__file__).resolve().parent
if sys.platform != "darwin" or not shutil.which("swiftc"):
    raise SystemExit("需要 macOS 与已安装的 Swift 编译工具；不会自动安装或下载。")
out = root / ".tools/pdf-ocr"
out.parent.mkdir(exist_ok=True)
subprocess.run(["swiftc", "-O", str(root / "pdf_ocr.swift"), "-o", str(out)], check=True)
print(out)
