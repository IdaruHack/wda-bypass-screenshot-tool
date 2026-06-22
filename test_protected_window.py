"""
创建一个设置 WDA_EXCLUDEFROMCAPTURE 保护的测试窗口（用 Tkinter 实现）。
窗口内绘制彩色内容，便于验证截图是否成功（非黑图像）。
"""
import ctypes
import threading
import time
import sys
import tkinter as tk

from capture_core import capture_window, enum_windows

user32 = ctypes.windll.user32
user32.SetWindowDisplayAffinity.restype = ctypes.c_long
user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
user32.GetWindowDisplayAffinity.restype = ctypes.c_long
user32.GetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]

WDA_EXCLUDEFROMCAPTURE = 0x11

_state = {"hwnd": None, "tk": None, "thread": None, "stop": False}


def _run_tk():
    root = tk.Tk()
    root.title("WDA_EXCLUDEFROMCAPTURE 测试窗口")
    root.geometry("700x500+100+100")

    # Draw colored rectangles using canvases / frames
    canvas = tk.Canvas(root, bg="white", highlightthickness=0)
    canvas.pack(fill=tk.BOTH, expand=True)

    # Red / Green / Blue rectangles
    canvas.create_rectangle(20, 20, 220, 220, fill="red", outline="")
    canvas.create_rectangle(240, 20, 440, 220, fill="green", outline="")
    canvas.create_rectangle(460, 20, 660, 220, fill="blue", outline="")
    canvas.create_rectangle(20, 240, 660, 460, fill="white", outline="")
    canvas.create_text(350, 350, text="WDA_EXCLUDEFROMCAPTURE TEST",
                       fill="black", font=("Arial", 20, "bold"))

    def on_map(event):
        if _state["hwnd"] is None:
            hwnd = ctypes.c_void_p(root.winfo_id())
            # The winfo_id() returns the child window id; we need top-level
            # Use GetParent to get the actual top-level HWND
            top_hwnd = user32.GetAncestor(hwnd.value if hasattr(hwnd, "value") else hwnd, 2)  # GA_ROOT = 2
            if not top_hwnd:
                top_hwnd = user32.GetParent(hwnd.value if hasattr(hwnd, "value") else hwnd)
            _state["hwnd"] = top_hwnd if top_hwnd else hwnd.value if hasattr(hwnd, "value") else hwnd
            print(f"Tk 窗口 HWND = 0x{_state['hwnd']:08X}")

            hr = user32.SetWindowDisplayAffinity(_state["hwnd"], WDA_EXCLUDEFROMCAPTURE)
            print(f"SetWindowDisplayAffinity hr=0x{hr & 0xFFFFFFFF:08X}")

            cur = ctypes.c_uint32(0)
            user32.GetWindowDisplayAffinity(_state["hwnd"], ctypes.byref(cur))
            print(f"当前 affinity = 0x{cur.value:08X} (期望 0x00000011)")

    root.bind("<Map>", on_map)

    _state["tk"] = root

    def check_stop():
        if _state["stop"]:
            root.destroy()
            return
        root.after(200, check_stop)
    root.after(200, check_stop)

    root.mainloop()


def start_protected_window():
    t = threading.Thread(target=_run_tk, daemon=True)
    _state["thread"] = t
    t.start()
    for _ in range(50):
        if _state["hwnd"]:
            # Give the window extra time to render & DWM to compose
            time.sleep(1.5)
            return _state["hwnd"]
        time.sleep(0.1)
    return _state["hwnd"]


def stop_protected_window():
    _state["stop"] = True
    if _state["thread"]:
        _state["thread"].join(timeout=3)


if __name__ == "__main__":
    print("=== 启动受 WDA_EXCLUDEFROMCAPTURE 保护的测试窗口 ===")
    hwnd = start_protected_window()
    if not hwnd:
        print("启动失败")
        sys.exit(1)

    # 触发一次重绘以确保 DWM 有内容
    user32.InvalidateRect(hwnd, None, True)
    user32.UpdateWindow(hwnd)
    time.sleep(1.0)

    # 检查 enum_windows
    print("\n=== 检查 enum_windows 是否识别为受保护窗口 ===")
    found = None
    for w in enum_windows():
        # tk 窗口的 HWND 与 enum_windows 报告的应该一致
        if w["hwnd"] == hwnd:
            found = w
            break
    if found:
        print(f"  标题: {found['title']}")
        print(f"  protected = {found['protected']}")
        print(f"  affinity  = 0x{found['affinity']:08X}")
    else:
        print(f"  enum_windows 未找到该窗口 (hwnd=0x{hwnd:08X})")
        # Print all top-level windows for diagnosis
        print("  当前枚举到的窗口列表（前10个）:")
        for i, w in enumerate(enum_windows()[:10]):
            print(f"    [{i}] 0x{w['hwnd']:08X} {w['title']!r}")

    # 尝试截图
    print("\n=== 尝试用 capture_core 截图该受保护窗口 ===")
    try:
        img = capture_window(hwnd)
        if img is None:
            print("  截图失败：返回 None")
        else:
            out_path = "test_protected.png"
            img.save(out_path)
            print(f"  截图成功！尺寸: {img.size} 已保存: {out_path}")

            from PIL import ImageStat
            stat = ImageStat.Stat(img)
            print(f"  像素均值 RGBA: {[round(x, 2) for x in stat.mean]}")
            extrema = img.getextrema()
            print(f"  各通道范围: {extrema}")

            r_avg, g_avg, b_avg, _ = stat.mean
            if r_avg > 5 or g_avg > 5 or b_avg > 5:
                print("\n  ✅ 绕过成功：图像包含非黑内容（识别到彩色矩形）")
            else:
                print("\n  ❌ 绕过失败：图像为黑屏，WDA_EXCLUDEFROMCAPTURE 仍生效")
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"  截图异常: {e}")

    print("\n=== 关闭测试窗口 ===")
    stop_protected_window()
    print("完成")
