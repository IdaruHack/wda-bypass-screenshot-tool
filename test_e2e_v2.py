"""
端到端测试 v2：截图 -> 弹窗 -> OCR -> DeepSeek 链路。
跳过实际窗口截图，直接用准备好的 ocr_test_image.png 验证 OCR + LLM 链路。
"""
import sys
import os
import json
import time
import urllib.request
import urllib.error

BASE_URL = "http://127.0.0.1:8765"
TEST_IMG = os.path.join(os.path.dirname(__file__), "ocr_test_image.png")


def http_get(url):
    with urllib.request.urlopen(url, timeout=30) as resp:
        return resp.read(), resp.headers.get("Content-Type", "")


def http_post_json(url, payload):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    print("=" * 60)
    print("端到端测试 v2 (OCR + DeepSeek 链路)")
    print("=" * 60)

    # 1. 检查后端
    print("\n[1/4] 检查后端服务...")
    try:
        body, _ = http_get(f"{BASE_URL}/api/config")
        cfg = json.loads(body)
        print(f"  smallult_ok = {cfg['smallult_ok']}")
        print(f"  ocr_worker_ok = {cfg['ocr_worker_ok']}")
        print(f"  deepseek_configured = {cfg['deepseek_configured']}")
    except Exception as e:
        print(f"  ❌ 后端不可达: {e}")
        sys.exit(1)

    # 2. 把测试图复制到 .last_capture.png（模拟刚截的图）
    print("\n[2/4] 准备 OCR 测试图...")
    last_cap = os.path.join(os.path.dirname(__file__), ".last_capture.png")
    import shutil
    shutil.copy(TEST_IMG, last_cap)
    print(f"  测试图已复制到: {last_cap}")

    # 3. 调用 /api/ocr
    print("\n[3/4] 调用 /api/ocr (PaddleOCR)...")
    print("  (首次运行需下载模型，可能要 1-2 分钟...)")
    t0 = time.time()
    try:
        req = urllib.request.Request(f"{BASE_URL}/api/ocr", method="POST")
        with urllib.request.urlopen(req, timeout=300) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        elapsed = time.time() - t0
        print(f"  耗时: {elapsed:.1f}s")
        if not data.get("ok"):
            print(f"  ❌ OCR 失败: {data.get('error', '')[:300]}")
            if "stderr" in data:
                print(f"     stderr: {data['stderr'][:300]}")
            sys.exit(1)

        lines = data.get("lines", [])
        print(f"  ✅ OCR 成功! 识别到 {data.get('count', 0)} 行")
        print(f"  完整文本:\n{data.get('text', '')}")
        print(f"\n  各行详情:")
        for i, l in enumerate(lines[:10]):
            print(f"    [{i}] conf={l['conf']:.2f}  {l['text']}")

    except urllib.error.HTTPError as e:
        print(f"  ❌ HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:300]}")
        sys.exit(1)
    except Exception as e:
        print(f"  ❌ 异常: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

    # 4. 调用 /api/llm
    print("\n[4/4] 调用 /api/llm (DeepSeek)...")
    ocr_text = data.get("text", "")
    if not ocr_text.strip():
        print("  ⚠️ OCR 无文本，跳过 LLM 测试")
        return

    try:
        result = http_post_json(f"{BASE_URL}/api/llm", {"text": ocr_text})
        if result.get("ok"):
            print(f"  ✅ DeepSeek 解读成功! 模型: {result.get('model')}")
            print(f"\n  解读内容:\n{result.get('content', '')}")
        else:
            print(f"  ⚠️ DeepSeek 未成功 (可能 API Key 未配置):")
            print(f"     error: {result.get('error', '')}")
            print(f"     content: {result.get('content', '')[:200]}")
    except Exception as e:
        print(f"  ❌ 异常: {e}")

    print("\n" + "=" * 60)
    print("端到端测试完成")
    print("=" * 60)


if __name__ == "__main__":
    main()
