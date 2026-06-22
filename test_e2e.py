"""
端到端测试：
1. 启动一个受 WDA_EXCLUDEFROMCAPTURE 保护的测试窗口
2. 通过 HTTP API (/api/windows) 枚举窗口，找到测试窗口
3. 通过 HTTP API (/api/capture) 截图该窗口
4. 验证截图内容非黑（绕过保护成功）
5. 顺便测试一个普通窗口的截图
"""
import ctypes
import threading
import time
import sys
import tkinter as tk
import urllib.request
import urllib.parse
import json
import io
from PIL import Image, ImageStat

user32 = ctypes.windll.user32
user32.SetWindowDisplayAffinity.restype = ctypes.c_long
user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint32]

WDA_EXCLUDEFROMCAPTURE = 0x11
BASE_URL = "http://127.0.0.1:8765"

_state = {"hwnd": None, "thread": None, "stop": False, "tk": None}


def _run_tk():
    root = tk.Tk()
    root.title("E2E 受保护窗口测试")
    root.geometry("600x400+200+200")
    root.configure(bg="white")

    canvas = tk.Canvas(root, bg="white", highlightthickness=0)
    canvas.pack(fill=tk.BOTH, expand=True)
    canvas.create_rectangle(20, 20, 200, 200, fill="red", outline="")
    canvas.create_rectangle(220, 20, 400, 200, fill="lime", outline="")
    canvas.create_rectangle(420, 20, 580, 200, fill="blue", outline="")
    canvas.create_text(300, 300, text="WDA_EXCLUDEFROMCAPTURE E2E",
                       fill="black", font=("Arial", 18, "bold"))

    def on_map(event):
        if _state["hwnd"] is None:
            hwnd = root.winfo_id()
            top = user32.GetAncestor(hwnd, 2) or user32.GetParent(hwnd)
            _state["hwnd"] = top
            user32.SetWindowDisplayAffinity(top, WDA_EXCLUDEFROMCAPTURE)

    root.bind("<Map>", on_map)
    _state["tk"] = root

    def check_stop():
        if _state["stop"]:
            root.destroy()
            return
        root.after(200, check_stop)
    root.after(200, check_stop)
    root.mainloop()


def start_protected():
    t = threading.Thread(target=_run_tk, daemon=True)
    _state["thread"] = t
    t.start()
    for _ in range(50):
        if _state["hwnd"]:
            time.sleep(1.5)
            return _state["hwnd"]
        time.sleep(0.1)
    return _state["hwnd"]


def stop_protected():
    _state["stop"] = True
    if _state["thread"]:
        _state["thread"].join(timeout=3)


def http_get(url):
    with urllib.request.urlopen(url, timeout=30) as resp:
        data = resp.read()
        ctype = resp.headers.get("Content-Type", "")
        return data, ctype


def main():
    print("=" * 60)
    print("端到端测试开始")
    print("=" * 60)

    # 1. 检查后端服务
    print("\n[1/6] 检查后端服务...")
    try:
        body, _ = http_get(f"{BASE_URL}/api/windows")
        data = json.loads(body)
        if not data.get("ok"):
            raise RuntimeError("服务返回 ok=false")
        print(f"  ✅ 后端服务正常, 当前 {data['count']} 个窗口")
    except Exception as e:
        print(f"  ❌ 后端服务不可达: {e}")
        print("  请先启动: python app.py")
        sys.exit(1)

    # 2. 启动受保护窗口
    print("\n[2/6] 启动受 WDA_EXCLUDEFROMCAPTURE 保护的测试窗口...")
    hwnd = start_protected()
    if not hwnd:
        print("  ❌ 启动测试窗口失败")
        sys.exit(1)
    print(f"  ✅ 测试窗口 hwnd = 0x{hwnd:08X}")
    time.sleep(1.0)
    user32.InvalidateRect(hwnd, None, True)
    user32.UpdateWindow(hwnd)
    time.sleep(0.8)

    # 3. 通过 API 枚举并找到测试窗口
    print("\n[3/6] 通过 /api/windows 找到测试窗口...")
    body, _ = http_get(f"{BASE_URL}/api/windows")
    data = json.loads(body)
    target = None
    for w in data["windows"]:
        if w["hwnd"] == hwnd:
            target = w
            break
    if not target:
        print(f"  ❌ API 未找到 hwnd=0x{hwnd:08X} 的窗口")
        sys.exit(1)
    print(f"  ✅ 找到窗口: {target['title']!r}")
    print(f"     protected = {target['protected']}, affinity = {target['affinity_hex']}")

    # 4. 通过 API 截图该受保护窗口
    print("\n[4/6] 通过 /api/capture 截图受保护窗口...")
    url = f"{BASE_URL}/api/capture?hwnd={hwnd}"
    body, ctype = http_get(url)
    print(f"  Content-Type: {ctype}, 大小: {len(body)} bytes")
    if ctype != "image/png":
        print(f"  ❌ 期望 image/png, 实际 {ctype}")
        print(f"  响应: {body[:300]}")
        sys.exit(1)

    img = Image.open(io.BytesIO(body))
    out_path = "e2e_protected_capture.png"
    img.save(out_path)
    stat = ImageStat.Stat(img)
    print(f"  ✅ 截图成功! 尺寸: {img.size}, 已保存: {out_path}")
    print(f"     RGBA 均值: {[round(x, 2) for x in stat.mean]}")
    print(f"     通道范围: {img.getextrema()}")

    r, g, b, _ = stat.mean
    if r > 5 or g > 5 or b > 5:
        print("  ✅✅ 绕过 WDA_EXCLUDEFROMCAPTURE 成功！图像包含非黑内容")
    else:
        print("  ❌ 绕过失败：图像为黑屏")

    # 5. 测试 base64 模式
    print("\n[5/6] 测试 base64 模式 /api/capture?hwnd=...&base64=1 ...")
    url_b64 = f"{BASE_URL}/api/capture?hwnd={hwnd}&base64=1"
    body_b64, ctype_b64 = http_get(url_b64)
    data_b64 = json.loads(body_b64)
    if not data_b64.get("ok"):
        print(f"  ❌ base64 模式失败: {data_b64}")
    else:
        print(f"  ✅ base64 模式正常, width={data_b64['width']}, height={data_b64['height']}")
        print(f"     image 字段长度: {len(data_b64['image'])} 字符")

    # 6. 测试一个普通窗口（取列表里第一个非受保护的可见窗口）
    print("\n[6/6] 顺便测试一个普通窗口截图...")
    plain = None
    for w in data["windows"]:
        if not w["protected"] and not w["minimized"] and w["title"]:
            plain = w
            break
    if plain:
        url_plain = f"{BASE_URL}/api/capture?hwnd={plain['hwnd']}"
        try:
            body_plain, ctype_plain = http_get(url_plain)
            if ctype_plain == "image/png":
                img_plain = Image.open(io.BytesIO(body_plain))
                stat_plain = ImageStat.Stat(img_plain)
                print(f"  ✅ 普通窗口 {plain['title']!r} 截图成功, 尺寸 {img_plain.size}")
                print(f"     RGBA 均值: {[round(x, 2) for x in stat_plain.mean]}")
            else:
                print(f"  ❌ 普通窗口截图返回类型异常: {ctype_plain}")
        except Exception as e:
            print(f"  ⚠️ 普通窗口截图失败（可能窗口已关闭）: {e}")
    else:
        print("  (跳过：未找到合适的普通窗口)")

    # 关闭测试窗口
    print("\n[清理] 关闭测试窗口...")
    stop_protected()

    print("\n" + "=" * 60)
    print("端到端测试完成")
    print("=" * 60)


if __name__ == "__main__":
    main()
