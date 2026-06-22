"""
OCR 子进程脚本 - 由后端 app.py 通过 subprocess 调用。

用法:
  python ocr_worker.py <image_path>

输出 JSON 到 stdout:
  {"ok": true, "text": "...", "lines": [{"text": "...", "conf": 0.95}, ...]}
  {"ok": false, "error": "..."}

使用 PaddleOCR（中文识别最佳）。模型首次加载会下载到 ~/.paddleocr。
兼容 PaddleOCR 2.x 和 3.x 两个大版本的 API。
"""
import sys
import os
import json


def main():
    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "error": "缺少图片路径参数"}, ensure_ascii=False))
        sys.exit(1)

    image_path = sys.argv[1]
    if not os.path.isfile(image_path):
        print(json.dumps({"ok": False, "error": f"图片不存在: {image_path}"}, ensure_ascii=False))
        sys.exit(1)

    try:
        from paddleocr import PaddleOCR
    except ImportError as e:
        print(json.dumps({
            "ok": False,
            "error": f"PaddleOCR 未安装: {e}. 请在 smallult 环境执行: pip install paddlepaddle paddleocr"
        }, ensure_ascii=False))
        sys.exit(2)

    lines = []
    full_text_parts = []

    # 禁用 PIR 执行器和 mkldnn，规避 paddlepaddle 3.3.x 的 onednn 兼容性 bug
    # 错误: NotImplementedError: ConvertPirAttribute2RuntimeAttribute not support
    os.environ["FLAGS_enable_pir_in_executor"] = "0"
    os.environ["FLAGS_use_mkldnn"] = "0"

    try:
        # 尝试 PaddleOCR 3.x API（推荐）
        # 3.x 中 use_angle_cls / show_log 已弃用，改用 use_textline_orientation 等
        # 3.x 用 predict() 代替 ocr()
        try:
            ocr = PaddleOCR(
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                lang="ch",
                enable_mkldnn=False,
            )
            result = ocr.predict(image_path)

            for res in result:
                # 3.x: res 是 OCRResult 对象，有 .json 属性
                # res.json 格式: {'res': {'rec_texts': [...], 'rec_scores': [...], ...}}
                if hasattr(res, "json"):
                    data = res.json
                    # 3.x 实际数据嵌套在 'res' 键下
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

            # 用 ensure_ascii=True 避免 subprocess 中文编码问题
            print(json.dumps({
                "ok": True,
                "text": "\n".join(full_text_parts),
                "lines": lines,
                "count": len(lines),
                "api": "3.x",
            }, ensure_ascii=True))
            return

        except (TypeError, AttributeError) as e3:
            # 3.x API 不适用，回退到 2.x
            # 2.x: PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
            #      result = ocr.ocr(img, cls=True)
            #      result = [[ [poly, (text, score)], ... ]]
            import traceback
            traceback.print_exc(file=sys.stderr)
            sys.stderr.write(f"[fallback to 2.x] 3.x API 失败: {e3}\n")

            ocr = PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
            result = ocr.ocr(image_path, cls=True)

            if result:
                for page in result:
                    if not page:
                        continue
                    # 2.x: page 是 list of [poly, (text, score)]
                    if isinstance(page, list):
                        for line in page:
                            if isinstance(line, (list, tuple)) and len(line) >= 2:
                                rec = line[1]
                                if isinstance(rec, (list, tuple)) and len(rec) >= 2:
                                    t = (rec[0] or "").strip()
                                    s = float(rec[1])
                                    if t:
                                        lines.append({"text": t, "conf": s})
                                        full_text_parts.append(t)
                    # 3.x dict 格式（备选）
                    elif isinstance(page, dict):
                        texts = page.get("rec_texts", []) or []
                        scores = page.get("rec_scores", []) or []
                        for t, s in zip(texts, scores):
                            t = (t or "").strip() if isinstance(t, str) else str(t).strip()
                            if t:
                                lines.append({"text": t, "conf": float(s)})
                                full_text_parts.append(t)

            print(json.dumps({
                "ok": True,
                "text": "\n".join(full_text_parts),
                "lines": lines,
                "count": len(lines),
                "api": "2.x",
            }, ensure_ascii=False))

    except Exception as e:
        import traceback
        print(json.dumps({
            "ok": False,
            "error": f"{type(e).__name__}: {e}",
            "traceback": traceback.format_exc(),
        }, ensure_ascii=False))
        sys.exit(3)


if __name__ == "__main__":
    main()
