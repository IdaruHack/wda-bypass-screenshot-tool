"""直接调用 ocr_worker.py 测试 OCR 是否工作（绕过 HTTP）。"""
import subprocess
import json
import os
import time

SMALLULT_PY = r"C:\Users\45910\.conda\envs\smallult\python.exe"
WORKER = os.path.join(os.path.dirname(__file__), "ocr_worker.py")
IMG = os.path.join(os.path.dirname(__file__), "ocr_test_image.png")

print(f"Python: {SMALLULT_PY}")
print(f"Worker: {WORKER}")
print(f"Image:  {IMG}")
print(f"Image exists: {os.path.isfile(IMG)}")
print()

print("运行 OCR（首次会下载模型，可能要 1-3 分钟）...")
t0 = time.time()
proc = subprocess.run(
    [SMALLULT_PY, WORKER, IMG],
    capture_output=True,
    text=True,
    encoding="utf-8",
    errors="replace",
    timeout=300,
    cwd=os.path.dirname(__file__),
)
elapsed = time.time() - t0
print(f"耗时: {elapsed:.1f}s, returncode={proc.returncode}")
print()
print("=== STDOUT ===")
print(proc.stdout[:3000])
print()
print("=== STDERR (前 1000 字符) ===")
print(proc.stderr[:1000])
