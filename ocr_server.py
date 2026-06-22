"""
OCR 常驻服务（常驻进程模式）。

工作方式:
  1. 启动时加载 PaddleOCR 模型一次（约 10s）
  2. 主循环从 stdin 读取 JSON 请求: {"image_path": "...", "max_side": 1280}
  3. 处理后输出 JSON 到 stdout: {"ok": true, "text": "...", "lines": [...]}
  4. 收到 {"cmd": "quit"} 时退出

由 app.py 通过 subprocess.Popen 启动，保持常驻，避免每次重新加载模型。
"""
import sys
import os
import json

# 禁用 PIR 执行器和 mkldnn，规避 paddlepaddle 3.x 的兼容性 bug
os.environ["FLAGS_enable_pir_in_executor"] = "0"
os.environ["FLAGS_enable_pir_api"] = "0"
os.environ["FLAGS_use_mkldnn"] = "0"
# 禁用新 IR 后端，回退到旧执行器
os.environ["FLAGS_enable_new_ir_in_executor"] = "0"

# 强制 UTF-8 输出（Windows 默认 GBK 会乱码）
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def load_ocr():
    """加载 PaddleOCR 模型（只执行一次）"""
    import paddle
    from paddleocr import PaddleOCR

    # 检测 GPU 可用性
    cuda_available = paddle.is_compiled_with_cuda()
    device = paddle.device.get_device()
    print(json.dumps({
        "event": "loading_model",
        "msg": f"正在加载 PaddleOCR 模型... (device={device}, cuda={cuda_available})",
        "cuda": cuda_available,
        "device": device,
    }, ensure_ascii=False), flush=True)

    kwargs = dict(
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        lang="ch",
    )
    if cuda_available:
        # GPU 推理：指定 device，关闭 mkldnn（CPU 专用）
        kwargs["device"] = "gpu:0"
        kwargs["enable_mkldnn"] = False
    else:
        # CPU 推理：关闭 PIR/mkldnn 规避 bug
        kwargs["enable_mkldnn"] = False

    ocr = PaddleOCR(**kwargs)
    print(json.dumps({
        "event": "model_ready",
        "msg": f"模型加载完成 (device={device})",
        "cuda": cuda_available,
    }, ensure_ascii=False), flush=True)
    return ocr


def run_ocr(ocr, image_path, max_side=1280):
    """对图片做 OCR，可选 resize 降分辨率加速"""
    from PIL import Image
    import io

    if not os.path.isfile(image_path):
        return {"ok": False, "error": f"图片不存在: {image_path}"}

    # resize 降分辨率（文字识别不需要原始分辨率）
    img = Image.open(image_path)
    w, h = img.size
    scale = 1.0
    if max(w, h) > max_side:
        scale = max_side / max(w, h)
        new_size = (int(w * scale), int(h * scale))
        img = img.resize(new_size, Image.LANCZOS)

    # PaddleOCR 3.x predict() 接受文件路径或 numpy 数组
    # 用 numpy 数组避免写临时文件
    import numpy as np
    img_rgb = img.convert("RGB")
    img_array = np.array(img_rgb)

    result = ocr.predict(img_array)

    lines = []
    full_text_parts = []

    for res in result:
        if hasattr(res, "json"):
            data = res.json
            if isinstance(data, dict) and "res" in data:
                data = data["res"]
        elif isinstance(res, dict):
            data = res
            if "res" in data:
                data = data["res"]
        else:
            data = dict(res) if res else {}

        texts = data.get("rec_texts", []) or []
        scores = data.get("rec_scores", []) or []
        for t, s in zip(texts, scores):
            t = (t or "").strip() if isinstance(t, str) else str(t).strip()
            if t:
                lines.append({"text": t, "conf": float(s)})
                full_text_parts.append(t)

    return {
        "ok": True,
        "text": "\n".join(full_text_parts),
        "lines": lines,
        "count": len(lines),
        "original_size": [w, h],
        "ocr_size": [int(w * scale), int(h * scale)],
        "scale": round(scale, 3),
    }


def main():
    # 1. 加载模型
    try:
        ocr = load_ocr()
    except Exception as e:
        import traceback
        print(json.dumps({
            "event": "fatal",
            "ok": False,
            "error": f"模型加载失败: {e}",
            "traceback": traceback.format_exc(),
        }, ensure_ascii=False), flush=True)
        sys.exit(1)

    # 2. 主循环：从 stdin 读请求
    print(json.dumps({"event": "ready", "msg": "OCR 服务就绪，等待请求"}, ensure_ascii=False), flush=True)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            print(json.dumps({"ok": False, "error": f"请求 JSON 解析失败: {e}"}, ensure_ascii=False), flush=True)
            continue

        cmd = req.get("cmd")
        if cmd == "quit":
            print(json.dumps({"event": "quit", "msg": "OCR 服务退出"}, ensure_ascii=False), flush=True)
            break

        if cmd != "ocr":
            print(json.dumps({"ok": False, "error": f"未知命令: {cmd}"}, ensure_ascii=False), flush=True)
            continue

        image_path = req.get("image_path", "")
        max_side = req.get("max_side", 1280)

        try:
            result = run_ocr(ocr, image_path, max_side)
            print(json.dumps(result, ensure_ascii=True), flush=True)
        except Exception as e:
            import traceback
            print(json.dumps({
                "ok": False,
                "error": f"{type(e).__name__}: {e}",
                "traceback": traceback.format_exc(),
            }, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
