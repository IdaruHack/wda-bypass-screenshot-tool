"""
截图工具后端 Flask 服务。

功能链路:
  选窗口 -> /api/capture 截图 -> /api/ocr OCR 识别 -> /api/llm DeepSeek 解读

API:
  GET  /                       -> 前端页面
  GET  /api/windows            -> 列出所有可见顶层窗口
  GET  /api/capture?hwnd=&base64= -> 截图返回 PNG 或 base64
  POST /api/ocr?hwnd=<int>     -> 对指定窗口的最新截图做 OCR（子进程调 smallult 环境）
  POST /api/llm                -> 把文本交给 DeepSeek 解读，body: {"text": "..."}
"""
import io
import os
import sys
import json
import base64
import tempfile
import subprocess
import threading
import logging
from pathlib import Path
from queue import Queue, Empty

from flask import Flask, jsonify, request, send_file, send_from_directory

import capture_core as cc

# -------- 配置加载 --------
BASE_DIR = Path(__file__).parent.resolve()
ENV_PATH = BASE_DIR / ".env"


def load_env(path):
    """简易 .env 解析（避免引入 python-dotenv 依赖）"""
    env = {}
    if not path.is_file():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


ENV = load_env(ENV_PATH)
# 同时允许系统环境变量覆盖
SMALLULT_PYTHON = os.environ.get("SMALLULT_PYTHON") or ENV.get(
    "SMALLULT_PYTHON", r"C:\Users\45910\.conda\envs\smallult\python.exe"
)
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY") or ENV.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL") or ENV.get(
    "DEEPSEEK_BASE_URL", "https://api.deepseek.com"
)
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL") or ENV.get("DEEPSEEK_MODEL", "deepseek-chat")

# OCR worker 脚本路径
OCR_WORKER = BASE_DIR / "ocr_worker.py"
# OCR 常驻服务脚本路径
OCR_SERVER = BASE_DIR / "ocr_server.py"

# 临时截图缓存（供 OCR 复用，避免重复截图）
_last_capture_path = BASE_DIR / ".last_capture.png"


# -------- OCR 常驻进程管理 --------
class OcrDaemon:
    """管理常驻 OCR 子进程，避免每次请求重新加载模型。"""

    def __init__(self, python_exe, server_script, cwd):
        self.python_exe = python_exe
        self.server_script = server_script
        self.cwd = cwd
        self.proc = None
        self.lock = threading.Lock()
        self.start_lock = threading.Lock()

    def start(self, timeout=120):
        """启动 OCR 常驻进程并等待模型加载完成。"""
        with self.start_lock:
            if self.proc and self.proc.poll() is None:
                return True  # 已在运行

            if not os.path.isfile(self.python_exe):
                log.error("smallult python 不存在: %s", self.python_exe)
                return False
            if not self.server_script.is_file():
                log.error("ocr_server.py 不存在: %s", self.server_script)
                return False

            log.info("启动 OCR 常驻进程...")
            self.proc = subprocess.Popen(
                [self.python_exe, str(self.server_script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,  # 行缓冲
                cwd=str(self.cwd),
            )

            # 等待 "ready" 事件（跳过加载期间的 event 行）
            import select as _select  # noqa
            ready = False
            import time as _time
            t0 = _time.time()
            while _time.time() - t0 < timeout:
                line = self.proc.stdout.readline()
                if not line:
                    if self.proc.poll() is not None:
                        err = self.proc.stderr.read()
                        log.error("OCR 进程启动失败: %s", err[:500])
                        return False
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ev = msg.get("event")
                if ev == "ready":
                    ready = True
                    log.info("OCR 常驻进程就绪 (耗时 %.1fs)", _time.time() - t0)
                    break
                elif ev == "fatal":
                    log.error("OCR 进程致命错误: %s", msg.get("error", ""))
                    self.proc = None
                    return False
                elif ev in ("loading_model", "model_ready"):
                    log.info("OCR: %s", msg.get("msg", ""))

            if not ready:
                log.error("OCR 进程启动超时")
                self.stop()
                return False
            return True

    def ocr(self, image_path, max_side=1280, timeout=60):
        """发送 OCR 请求并等待结果。"""
        with self.lock:
            if not self.proc or self.proc.poll() is not None:
                # 进程未启动或已退出，重启
                if not self.start():
                    return {"ok": False, "error": "OCR 进程启动失败"}

            req = json.dumps({
                "cmd": "ocr",
                "image_path": str(image_path),
                "max_side": max_side,
            }, ensure_ascii=False)
            try:
                self.proc.stdin.write(req + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                # 进程已死，重启并重试一次
                log.warning("OCR 进程管道断开，重启: %s", e)
                self.stop()
                if not self.start():
                    return {"ok": False, "error": "OCR 进程重启失败"}
                try:
                    self.proc.stdin.write(req + "\n")
                    self.proc.stdin.flush()
                except Exception as e2:
                    return {"ok": False, "error": f"OCR 请求发送失败: {e2}"}

            # 读取结果行（跳过 event 行）
            import time as _time
            t0 = _time.time()
            while _time.time() - t0 < timeout:
                line = self.proc.stdout.readline()
                if not line:
                    if self.proc.poll() is not None:
                        err = self.proc.stderr.read()
                        return {"ok": False, "error": f"OCR 进程意外退出: {err[:300]}"}
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("event"):
                    # 跳过事件通知
                    continue
                return msg

            return {"ok": False, "error": f"OCR 超时（>{timeout}s）"}

    def stop(self):
        if self.proc:
            try:
                self.proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                self.proc.stdin.flush()
                self.proc.wait(timeout=3)
            except Exception:
                pass
            try:
                self.proc.kill()
            except Exception:
                pass
            self.proc = None


# 全局 OCR 守护进程
ocr_daemon = OcrDaemon(SMALLULT_PYTHON, OCR_SERVER, BASE_DIR)

# -------- Flask 应用 --------
app = Flask(__name__, static_folder="static", static_url_path="/static")

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("screenshot_tool")


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/windows")
def api_windows():
    try:
        windows = cc.enum_windows()
        out = []
        for w in windows:
            out.append({
                "hwnd": w["hwnd"],
                "hwnd_hex": f"0x{w['hwnd']:08X}",
                "title": w["title"],
                "class_name": w["class_name"],
                "process_name": w["process_name"],
                "pid": w["pid"],
                "affinity": w["affinity"],
                "affinity_hex": f"0x{w['affinity']:08X}",
                "protected": w["protected"],
                "minimized": w["minimized"],
                "rect": w["rect"],
            })
        return jsonify({"ok": True, "count": len(out), "windows": out})
    except Exception as e:
        log.exception("枚举窗口失败")
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/capture")
def api_capture():
    hwnd_str = request.args.get("hwnd", "")
    if not hwnd_str:
        return jsonify({"ok": False, "error": "缺少 hwnd 参数"}), 400
    try:
        hwnd = int(hwnd_str, 0)
    except ValueError:
        return jsonify({"ok": False, "error": f"hwnd 参数无效: {hwnd_str}"}), 400

    as_base64 = request.args.get("base64", "0") in ("1", "true", "yes")

    try:
        img = cc.capture_window(hwnd)
        if img is None:
            return jsonify({"ok": False,
                            "error": "截图失败：窗口可能已最小化或无内容"}), 500
    except Exception as e:
        log.exception("截图异常 hwnd=%s", hwnd_str)
        return jsonify({"ok": False, "error": str(e)}), 500

    # 保存到磁盘缓存（供 OCR 复用）
    try:
        img.save(_last_capture_path, format="PNG")
    except Exception as e:
        log.warning("缓存截图失败: %s", e)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    size = img.size

    if as_base64:
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return jsonify({
            "ok": True,
            "width": size[0],
            "height": size[1],
            "image": f"data:image/png;base64,{b64}",
        })

    return send_file(buf, mimetype="image/png",
                     as_attachment=True,
                     download_name=f"capture_{hwnd:08X}.png")


@app.route("/api/ocr", methods=["POST"])
def api_ocr():
    """对最近一次截图做 OCR（若指定 hwnd 则先重新截图）。

    优化:
    1. 使用常驻 OCR 进程（模型只加载一次，省 ~10s）
    2. 截图 resize 到最大边 1280 再送 OCR（省推理时间）
    """
    hwnd_str = request.args.get("hwnd", "")
    max_side = int(request.args.get("max_side", "1280"))

    # 若指定 hwnd，先重新截图确保内容最新
    if hwnd_str:
        try:
            hwnd = int(hwnd_str, 0)
            img = cc.capture_window(hwnd)
            if img is None:
                return jsonify({"ok": False, "error": "截图失败，无法 OCR"}), 500
            img.save(_last_capture_path, format="PNG")
        except Exception as e:
            log.exception("OCR 前截图失败 hwnd=%s", hwnd_str)
            return jsonify({"ok": False, "error": f"截图失败: {e}"}), 500

    if not _last_capture_path.is_file():
        return jsonify({"ok": False, "error": "无截图可识别，请先截图"}), 400

    # 调用常驻 OCR 进程
    result = ocr_daemon.ocr(_last_capture_path, max_side=max_side, timeout=60)
    return jsonify(result)


@app.route("/api/llm", methods=["POST"])
def api_llm():
    """把 OCR 文本交给 DeepSeek 解读。

    body: {"text": "...", "qtype": "general|single|multi"}
      - general: 通用解读（默认）
      - single:  单选题，加单选题专属 prompt
      - multi:   多选题，加多选题专属 prompt
    """
    try:
        body = request.get_json(force=True, silent=True) or {}
    except Exception:
        body = {}
    text = (body.get("text") or "").strip()
    qtype = (body.get("qtype") or "general").strip()
    if qtype not in ("general", "single", "multi"):
        qtype = "general"

    if not text:
        return jsonify({"ok": False, "error": "无文本可解读"}), 400

    if not DEEPSEEK_API_KEY:
        return jsonify({
            "ok": False,
            "error": "DEEPSEEK_API_KEY 未配置，请在 .env 中填入",
            "content": "（API Key 未配置，无法调用 DeepSeek。请在 screenshot_tool/.env 文件中填入 DEEPSEEK_API_KEY 后重启服务。）",
        }), 200  # 返回 200 让前端能展示提示

    # 调用 DeepSeek Chat API（OpenAI 兼容格式）
    import urllib.request
    import urllib.error

    # 根据题型构造前置 prompt（放在最前面，后面接 OCR 文本）
    if qtype == "single":
        prefix = (
            "下面是一道【单选题】的 OCR 识别内容（可能包含题干和若干选项 A/B/C/D）。\n"
            "请按以下步骤作答：\n"
            "1. 还原题目：整理题干与所有选项，修正 OCR 可能的错别字。\n"
            "2. 分析每个选项：判断对错并简述理由。\n"
            "3. 给出唯一正确答案：在末尾用 **【答案】X** 的格式明确标注。\n"
            "若信息不足或无法判断，请说明原因。\n\n"
        )
    elif qtype == "multi":
        prefix = (
            "下面是一道【多选题】的 OCR 识别内容（可能包含题干和若干选项 A/B/C/D/E）。\n"
            "请按以下步骤作答：\n"
            "1. 还原题目：整理题干与所有选项，修正 OCR 可能的错别字。\n"
            "2. 分析每个选项：判断对错并简述理由。\n"
            "3. 给出所有正确答案：在末尾用 **【答案】X、Y、Z** 的格式明确标注全部正确选项。\n"
            "注意：多选题可能有多个正确答案，请逐一判断，不要遗漏。\n\n"
        )
    else:
        prefix = (
            "以下是从一张截图中通过 OCR 识别出的文字内容。"
            "请基于这些文字，简洁地总结其核心信息、识别可能的来源（如聊天/网页/代码/文档），"
            "并提取关键要点。若文字不完整或有错别字，请合理推测。\n\n"
        )

    prompt = (
        f"{prefix}"
        f"OCR 文本：\n{text}\n\n"
        "请用中文回答，使用 Markdown 列表结构。"
    )

    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {"role": "system", "content": "你是一个截图内容分析助手，擅长解读 OCR 文本。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.3,
        "max_tokens": 1200,
        "stream": False,
    }

    req = urllib.request.Request(
        f"{DEEPSEEK_BASE_URL.rstrip('/')}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        return jsonify({"ok": True, "content": content, "model": DEEPSEEK_MODEL})
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        log.error("DeepSeek HTTP %s: %s", e.code, err_body[:500])
        return jsonify({"ok": False, "error": f"DeepSeek HTTP {e.code}: {err_body[:300]}"}), 500
    except Exception as e:
        log.exception("DeepSeek 调用异常")
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/config")
def api_config():
    """返回当前配置（脱敏），便于前端诊断。"""
    daemon_running = bool(ocr_daemon.proc and ocr_daemon.proc.poll() is None)
    return jsonify({
        "ok": True,
        "smallult_python": SMALLULT_PYTHON,
        "smallult_ok": os.path.isfile(SMALLULT_PYTHON),
        "deepseek_configured": bool(DEEPSEEK_API_KEY),
        "deepseek_model": DEEPSEEK_MODEL,
        "deepseek_base_url": DEEPSEEK_BASE_URL,
        "ocr_server_ok": OCR_SERVER.is_file(),
        "ocr_daemon_running": daemon_running,
    })


@app.route("/api/ocr/preload", methods=["POST"])
def api_ocr_preload():
    """预加载 OCR 模型（启动常驻进程）。"""
    if not ocr_daemon.start(timeout=180):
        return jsonify({"ok": False, "error": "OCR 守护进程启动失败"}), 500
    return jsonify({"ok": True, "msg": "OCR 模型已预加载"})


@app.errorhandler(404)
def not_found(e):
    return jsonify({"ok": False, "error": "Not Found"}), 404


def main():
    host = "0.0.0.0"
    port = 8765
    log.info("=" * 60)
    log.info("截图服务启动")
    log.info("  本地:   http://127.0.0.1:%d/", port)
    log.info("  局域网: http://<本机IP>:%d/", port)
    log.info("  smallult python: %s (存在: %s)", SMALLULT_PYTHON, os.path.isfile(SMALLULT_PYTHON))
    log.info("  DeepSeek API Key: %s", "已配置" if DEEPSEEK_API_KEY else "未配置（.env 留空）")
    log.info("  DeepSeek Model: %s", DEEPSEEK_MODEL)
    log.info("  OCR 模式: 常驻进程（首次请求自动启动，约 10s 加载模型）")
    log.info("  OCR resize: 最大边 1280（可通过 max_side 参数调整）")
    log.info("=" * 60)

    # 后台预加载 OCR 模型（不阻塞 Flask 启动）
    def _preload():
        try:
            ocr_daemon.start(timeout=180)
        except Exception as e:
            log.warning("OCR 预加载失败（不影响服务启动）: %s", e)
    threading.Thread(target=_preload, daemon=True).start()

    try:
        app.run(host=host, port=port, debug=False, threaded=True)
    finally:
        ocr_daemon.stop()


if __name__ == "__main__":
    main()
