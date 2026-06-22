"""
capture_core.py - WDA_EXCLUDEFROMCAPTURE 绕过截图核心模块

技术原理：
  WDA_EXCLUDEFROMCAPTURE 会让窗口在常规截图 API（BitBlt/PrintWindow/DXGI/Windows.Graphics.Capture）中消失。
  本模块使用未公开 API DwmGetDxSharedSurface 获取 DWM 为该窗口合成的 DirectX 共享表面句柄，
  再用 D3D11 的 OpenSharedResource 打开该表面、复制到 staging 纹理并 Map 读取像素，
  从而绕过 WDA_EXCLUDEFROMCAPTURE 保护，得到窗口内容（不含标题栏）。

  参考实现思路来自 github.com/wongfei/wda_monitor_trick 和 github.com/TopSoftdeveloper/SetWindowDisplayAffinity-Bypass。

依赖：仅 ctypes + Pillow，无需 C++ 编译器，无需 DLL 注入。
限制：
  - 截不到窗口标题栏（DWM 共享表面不含非客户区）。
  - 窗口最小化时 DWM 不再绘制，无法截图（被遮挡/在后台仍可截）。
  - DX12 独占全屏的窗口可能黑屏（建议目标程序使用窗口模式或 DX11）。
"""
import ctypes
from ctypes import wintypes
from PIL import Image

# ==================== 常量 ====================
D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
D3D11_SDK_VERSION = 7

D3D_DRIVER_TYPE_UNKNOWN = 0
D3D_DRIVER_TYPE_HARDWARE = 1

D3D_FEATURE_LEVEL_11_0 = 0xB000
D3D_FEATURE_LEVEL_10_1 = 0xA100
D3D_FEATURE_LEVEL_10_0 = 0xA000
D3D_FEATURE_LEVEL_9_3 = 0x9300
D3D_FEATURE_LEVEL_9_2 = 0x9200
D3D_FEATURE_LEVEL_9_1 = 0x9100

D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000

DXGI_FORMAT_B8G8R8A8_UNORM = 87
D3D11_MAP_READ = 1

WDA_NONE = 0x00000000
WDA_MONITOR = 0x00000001
WDA_EXCLUDEFROMCAPTURE = 0x00000011

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# ==================== 结构体 ====================
class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

class LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_ulong), ("HighPart", ctypes.c_long)]

class DXGI_SAMPLE_DESC(ctypes.Structure):
    _fields_ = [("Count", ctypes.c_uint), ("Quality", ctypes.c_uint)]

class D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [
        ("Width", ctypes.c_uint),
        ("Height", ctypes.c_uint),
        ("MipLevels", ctypes.c_uint),
        ("ArraySize", ctypes.c_uint),
        ("Format", ctypes.c_uint),
        ("SampleDesc", DXGI_SAMPLE_DESC),
        ("Usage", ctypes.c_uint),
        ("BindFlags", ctypes.c_uint),
        ("CPUAccessFlags", ctypes.c_uint),
        ("MiscFlags", ctypes.c_uint),
    ]

class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [
        ("pData", ctypes.c_void_p),
        ("RowPitch", ctypes.c_uint),
        ("DepthPitch", ctypes.c_uint),
    ]

# ==================== IID ====================
# IID_IDXGIFactory: 7b7166ec-21c7-44ae-b21a-c9ae321ae369
# (CreateDXGIFactory1 在部分环境返回 E_NOINTERFACE，改用 CreateDXGIFactory + EnumAdapters，功能等价)
IID_IDXGIFactory = GUID(0x7B7166EC, 0x21C7, 0x44AE,
                        (ctypes.c_ubyte * 8)(0xB2, 0x1A, 0xC9, 0xAE, 0x32, 0x1A, 0xE3, 0x69))
# IID_IDXGIFactory1 (备用): 770aae78-f26f-4dba-a829-253c83d1aa39
IID_IDXGIFactory1 = GUID(0x770AAE78, 0xF26F, 0x4DBA,
                         (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xAA, 0x39))
IID_ID3D11Texture2D = GUID(0x6F15AAF2, 0xD208, 0x4E89,
                           (ctypes.c_ubyte * 8)(0x9A, 0xB4, 0x48, 0x95, 0x35, 0xD3, 0x4F, 0x9C))

# ==================== 库与函数原型 ====================
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
gdi32 = ctypes.windll.gdi32
d3d11_dll = ctypes.windll.d3d11
dxgi_dll = ctypes.windll.dxgi

# --- DwmGetDxSharedSurface (未公开，位于 user32.dll) ---
# BOOL WINAPI DwmGetDxSharedSurface(HWND, HANDLE*, LUID*, ULONG*, ULONG*, ULONGLONG*)
_DwmGetDxSharedSurface = user32.DwmGetDxSharedSurface
_DwmGetDxSharedSurface.restype = wintypes.BOOL
_DwmGetDxSharedSurface.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.HANDLE),
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
]

# --- GetWindowDisplayAffinity ---
# BOOL GetWindowDisplayAffinity(HWND, DWORD*)
_GetWindowDisplayAffinity = user32.GetWindowDisplayAffinity
_GetWindowDisplayAffinity.restype = wintypes.BOOL
_GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

# --- CreateDXGIFactory / CreateDXGIFactory1 ---
# HRESULT CreateDXGIFactory(REFIID, void**)
_CreateDXGIFactory = dxgi_dll.CreateDXGIFactory
_CreateDXGIFactory.restype = ctypes.c_long
_CreateDXGIFactory.argtypes = [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
try:
    _CreateDXGIFactory1 = dxgi_dll.CreateDXGIFactory1
    _CreateDXGIFactory1.restype = ctypes.c_long
    _CreateDXGIFactory1.argtypes = [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
except (AttributeError, OSError):
    _CreateDXGIFactory1 = None

# --- D3D11CreateDevice ---
# HRESULT D3D11CreateDevice(IDXGIAdapter*, D3D_DRIVER_TYPE, HMODULE, UINT,
#                           D3D_FEATURE_LEVEL*, UINT, UINT,
#                           ID3D11Device**, D3D_FEATURE_LEVEL*, ID3D11DeviceContext**)
_D3D11CreateDevice = d3d11_dll.D3D11CreateDevice
_D3D11CreateDevice.restype = ctypes.c_long
_D3D11CreateDevice.argtypes = [
    ctypes.c_void_p, ctypes.c_uint, wintypes.HMODULE, ctypes.c_uint,
    ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
    ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p),
]

# --- EnumWindows / GetWindowTextW / GetClassNameW / IsWindowVisible / GetWindowRect ---
_EnumWindows = user32.EnumWindows
_IsWindowVisible = user32.IsWindowVisible
_IsWindowVisible.restype = wintypes.BOOL
_IsWindowVisible.argtypes = [wintypes.HWND]
_GetWindowTextW = user32.GetWindowTextW
_GetWindowTextW.restype = ctypes.c_int
_GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_GetWindowTextLengthW = user32.GetWindowTextLengthW
_GetWindowTextLengthW.restype = ctypes.c_int
_GetWindowTextLengthW.argtypes = [wintypes.HWND]
_GetClassNameW = user32.GetClassNameW
_GetClassNameW.restype = ctypes.c_int
_GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_GetWindowRect = user32.GetWindowRect
_GetWindowRect.restype = wintypes.BOOL
_GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_GetWindowThreadProcessId = user32.GetWindowThreadProcessId
_GetWindowThreadProcessId.restype = wintypes.DWORD
_GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_IsIconic = user32.IsIconic
_IsIconic.restype = wintypes.BOOL
_IsIconic.argtypes = [wintypes.HWND]

_OpenProcess = kernel32.OpenProcess
_OpenProcess.restype = wintypes.HANDLE
_OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_CloseHandle = kernel32.CloseHandle
_CloseHandle.restype = wintypes.BOOL
_CloseHandle.argtypes = [wintypes.HANDLE]
_QueryFullProcessImageNameW = kernel32.QueryFullProcessImageNameW
_QueryFullProcessImageNameW.restype = wintypes.BOOL
_QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]

# --- GDI 截图函数（用于不受保护的普通窗口）---
SRCCOPY = 0x00CC0020
PW_RENDERFULLCONTENT = 0x0002  # PrintWindow flag: 能截取 Chromium/Electron 内容

_CreateCompatibleDC = gdi32.CreateCompatibleDC
_CreateCompatibleDC.restype = wintypes.HDC
_CreateCompatibleDC.argtypes = [wintypes.HDC]

_DeleteDC = gdi32.DeleteDC
_DeleteDC.restype = wintypes.BOOL
_DeleteDC.argtypes = [wintypes.HDC]

_SelectObject = gdi32.SelectObject
_SelectObject.restype = wintypes.HGDIOBJ
_SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]

_DeleteObject = gdi32.DeleteObject
_DeleteObject.restype = wintypes.BOOL
_DeleteObject.argtypes = [wintypes.HGDIOBJ]

_CreateCompatibleBitmap = gdi32.CreateCompatibleBitmap
_CreateCompatibleBitmap.restype = wintypes.HBITMAP
_CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]

_BitBlt = gdi32.BitBlt
_BitBlt.restype = wintypes.BOOL
_BitBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]

_GetDIBits = gdi32.GetDIBits
_GetDIBits.restype = ctypes.c_int
_GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
]

_GetWindowDC = user32.GetWindowDC
_GetWindowDC.restype = wintypes.HDC
_GetWindowDC.argtypes = [wintypes.HWND]

_ReleaseDC = user32.ReleaseDC
_ReleaseDC.restype = ctypes.c_int
_ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]

_PrintWindow = user32.PrintWindow
_PrintWindow.restype = wintypes.BOOL
_PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]

_GetClientRect = user32.GetClientRect
_GetClientRect.restype = wintypes.BOOL
_GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]


# BITMAPINFOHEADER / BITMAPINFO（ctypes.wintypes 未提供，需自定义）
class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]

class RGBQUAD(ctypes.Structure):
    _fields_ = [("rgbBlue", ctypes.c_ubyte), ("rgbGreen", ctypes.c_ubyte),
                ("rgbRed", ctypes.c_ubyte), ("rgbReserved", ctypes.c_ubyte)]

class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", RGBQUAD * 1),
    ]


# ==================== COM 调用辅助 ====================
def _as_int(ptr):
    """将 c_void_p 对象或整数统一转为整数。"""
    if ptr is None:
        return 0
    if hasattr(ptr, "value"):
        return ptr.value if ptr.value is not None else 0
    return int(ptr)


def com_release(ptr):
    """调用 COM 对象的 Release。"""
    p = _as_int(ptr)
    if not p:
        return 0
    try:
        vtable_ptr = ctypes.cast(p, ctypes.POINTER(ctypes.c_void_p))[0]
        func_ptr = ctypes.cast(vtable_ptr, ctypes.POINTER(ctypes.c_void_p))[2]  # IUnknown::Release
        proto = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
        return proto(func_ptr)(p)
    except Exception:
        return 0


def com_call(ptr, index, restype, argtypes, *args):
    """调用 COM 对象 vtable[index] 处的方法。第一个隐含参数为 this 指针。"""
    p = _as_int(ptr)
    if not p:
        raise ValueError("com_call 收到 NULL 指针")
    vtable_ptr = ctypes.cast(p, ctypes.POINTER(ctypes.c_void_p))[0]
    func_ptr = ctypes.cast(vtable_ptr, ctypes.POINTER(ctypes.c_void_p))[index]
    if restype is None:
        proto = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, *argtypes)
    else:
        proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(func_ptr)(p, *args)


# vtable 索引（经实测校准：本机 d3d11.dll 的 ID3D11DeviceContext 方法偏移比头文件多 1）
# 注意：ID3D11Device 直接继承 IUnknown，方法从 index 3 开始
#       ID3D11DeviceContext / ID3D11Texture2D 继承 ID3D11DeviceChild（多 4 个方法），方法从 index 7 开始
#
# IDXGIFactory:   IUnknown(0-2) + IDXGIObject(3-6) + IDXGIFactory(7-11)
#   EnumAdapters = 7, Release = 2
# ID3D11Device:   IUnknown(0-2) + ID3D11Device(3-46)
#   CreateTexture2D = 5, OpenSharedResource = 28, GetImmediateContext = 40, GetDeviceRemovedReason = 39, Release = 2
# ID3D11DeviceContext: IUnknown(0-2) + ID3D11DeviceChild(3-6) + ID3D11DeviceContext(7-...)
#   Map = 14, Unmap = 15, CopyResource = 47, Release = 2
# ID3D11Texture2D: IUnknown(0-2) + ID3D11DeviceChild(3-6) + ID3D11Resource(7-9) + ID3D11Texture2D(10)
#   GetDesc = 10, Release = 2


def _get_process_name(pid):
    """通过 pid 获取进程可执行文件名（用于在前端识别窗口来源）。"""
    hProcess = _OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not hProcess:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if _QueryFullProcessImageNameW(hProcess, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        _CloseHandle(hProcess)


def _get_affinity(hwnd):
    """返回窗口当前的 display affinity：0=WDA_NONE, 1=WDA_MONITOR, 0x11=WDA_EXCLUDEFROMCAPTURE。"""
    affinity = wintypes.DWORD(0)
    if _GetWindowDisplayAffinity(hwnd, ctypes.byref(affinity)):
        return affinity.value
    return 0


def enum_windows():
    """枚举所有可见、有标题的顶层窗口。

    返回 list[dict]，每个元素：
      hwnd, title, class_name, process_name, pid, affinity, protected, minimized, rect
    """
    results = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, lparam):
        if not _IsWindowVisible(hwnd):
            return True
        length = _GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        _GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if not title.strip():
            return True
        class_buf = ctypes.create_unicode_buffer(256)
        _GetClassNameW(hwnd, class_buf, 256)

        pid = wintypes.DWORD(0)
        _GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = _get_process_name(pid.value)

        rect = wintypes.RECT()
        _GetWindowRect(hwnd, ctypes.byref(rect))
        affinity = _get_affinity(hwnd)

        results.append({
            "hwnd": hwnd,
            "title": title,
            "class_name": class_buf.value,
            "process_name": proc_name,
            "pid": pid.value,
            "affinity": affinity,
            "protected": affinity != WDA_NONE,
            "minimized": bool(_IsIconic(hwnd)),
            "rect": (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top),
        })
        return True

    _EnumWindows(_cb, 0)
    # 排序：受保护窗口优先，其次按标题
    results.sort(key=lambda w: (not w["protected"], w["title"].lower()))
    return results


def _create_device():
    """创建 D3D11 设备与即时上下文，返回 (device_ptr_int, context_ptr_int)。"""
    factory = ctypes.c_void_p()
    # 优先 CreateDXGIFactory1，失败则回退 CreateDXGIFactory
    hr = -1
    if _CreateDXGIFactory1 is not None:
        hr = _CreateDXGIFactory1(ctypes.byref(IID_IDXGIFactory1), ctypes.byref(factory))
    if hr != 0 or not factory.value:
        factory = ctypes.c_void_p()
        hr = _CreateDXGIFactory(ctypes.byref(IID_IDXGIFactory), ctypes.byref(factory))
        enum_idx = 7  # IDXGIFactory::EnumAdapters
    else:
        enum_idx = 12  # IDXGIFactory1::EnumAdapters1
    if hr != 0 or not factory.value:
        raise RuntimeError(f"CreateDXGIFactory 失败: 0x{hr & 0xFFFFFFFF:08X}")
    try:
        adapter = ctypes.c_void_p()
        hr = com_call(factory, enum_idx, ctypes.c_long,
                      [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)],
                      0, ctypes.byref(adapter))
        if hr != 0 or not adapter.value:
            raise RuntimeError(f"EnumAdapters 失败: 0x{hr & 0xFFFFFFFF:08X}")
        try:
            device = ctypes.c_void_p()
            context = ctypes.c_void_p()
            feature_levels = (ctypes.c_uint * 6)(
                D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_10_1, D3D_FEATURE_LEVEL_10_0,
                D3D_FEATURE_LEVEL_9_3, D3D_FEATURE_LEVEL_9_2, D3D_FEATURE_LEVEL_9_1)
            # 指定 adapter 时 DriverType 必须为 UNKNOWN
            hr = _D3D11CreateDevice(
                adapter, D3D_DRIVER_TYPE_UNKNOWN, None,
                D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                feature_levels, 6, D3D11_SDK_VERSION,
                ctypes.byref(device), None, ctypes.byref(context))
            if hr != 0 or not device.value:
                # 回退：不指定 adapter
                hr = _D3D11CreateDevice(
                    None, D3D_DRIVER_TYPE_HARDWARE, None,
                    D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                    feature_levels, 6, D3D11_SDK_VERSION,
                    ctypes.byref(device), None, ctypes.byref(context))
                if hr != 0 or not device.value:
                    raise RuntimeError(f"D3D11CreateDevice 失败: 0x{hr & 0xFFFFFFFF:08X}")
            return device.value, context.value
        finally:
            com_release(adapter)
    finally:
        com_release(factory)


def _gdi_capture(hwnd):
    """使用 PrintWindow + BitBlt 截图（用于不受保护的普通窗口）。

    PrintWindow 带 PW_RENDERFULLCONTENT 标志能截取 Chromium/Electron 等应用的内容。
    """
    rect = wintypes.RECT()
    if not _GetClientRect(hwnd, ctypes.byref(rect)):
        raise RuntimeError("GetClientRect 失败")

    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 0 or h <= 0:
        raise RuntimeError(f"窗口客户区尺寸无效: {w}x{h}")

    hwnd_dc = _GetWindowDC(hwnd)
    if not hwnd_dc:
        raise RuntimeError("GetWindowDC 失败")
    try:
        mem_dc = _CreateCompatibleDC(hwnd_dc)
        if not mem_dc:
            raise RuntimeError("CreateCompatibleDC 失败")
        try:
            bitmap = _CreateCompatibleBitmap(hwnd_dc, w, h)
            if not bitmap:
                raise RuntimeError("CreateCompatibleBitmap 失败")
            old_bitmap = _SelectObject(mem_dc, bitmap)
            try:
                # 先尝试 PrintWindow (PW_RENDERFULLCONTENT=2)，能截取 Chromium/Electron 内容
                printed = _PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)
                if not printed:
                    # 回退到 BitBlt
                    ok = _BitBlt(mem_dc, 0, 0, w, h, hwnd_dc, 0, 0, SRCCOPY)
                    if not ok:
                        raise RuntimeError("BitBlt 截图失败")

                # 从 DIB 读取像素
                bmi = BITMAPINFO()
                ctypes.memset(ctypes.byref(bmi), 0, ctypes.sizeof(BITMAPINFO))
                bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
                bmi.bmiHeader.biWidth = w
                bmi.bmiHeader.biHeight = -h  # top-down，正向
                bmi.bmiHeader.biPlanes = 1
                bmi.bmiHeader.biBitCount = 32
                bmi.bmiHeader.biCompression = 0  # BI_RGB

                buf_size = w * h * 4
                pixel_buf = ctypes.create_string_buffer(buf_size)
                _GetDIBits(mem_dc, bitmap, 0, h, pixel_buf,
                           ctypes.byref(bmi), 0)  # DIB_RGB_COLORS

                image = Image.frombuffer("RGBA", (w, h), pixel_buf.raw,
                                          "raw", "BGRA", 0, 1)
                return image.copy()
            finally:
                _SelectObject(mem_dc, old_bitmap)
                _DeleteObject(bitmap)
        finally:
            _DeleteDC(mem_dc)
    finally:
        _ReleaseDC(hwnd, hwnd_dc)


def capture_window(hwnd):
    """截取指定窗口内容。

    根据窗口的 display affinity 自动选择截图方法：
      - 受保护窗口（WDA_EXCLUDEFROMCAPTURE / WDA_MONITOR）：使用 DwmGetDxSharedSurface 绕过保护
      - 普通窗口（WDA_NONE）：使用 GDI PrintWindow/BitBlt（DWM 对普通窗口可能返回空白）

    参数：
        hwnd: 窗口句柄（整数）
    返回：
        PIL.Image.Image（RGBA 模式）
    异常：
        RuntimeError：窗口最小化、截图失败时抛出
    """
    if _IsIconic(hwnd):
        raise RuntimeError("窗口处于最小化状态，DWM 不再绘制内容，无法截图。请先还原窗口。")

    affinity = _get_affinity(hwnd)
    protected = affinity != WDA_NONE

    if protected:
        # 受保护窗口：必须用 DWM 共享表面绕过
        return _dwm_capture(hwnd)
    else:
        # 普通窗口：用 GDI PrintWindow/BitBlt
        return _gdi_capture(hwnd)


def _dwm_capture(hwnd):
    """通过 DwmGetDxSharedSurface 截图（绕过 WDA_EXCLUDEFROMCAPTURE，用于受保护窗口）。"""
    device_ptr, context_ptr = _create_device()
    shared_texture = 0
    staging_texture = 0
    try:
        # 1. DwmGetDxSharedSurface 获取 DWM 共享表面句柄
        phSurface = wintypes.HANDLE()
        ok = _DwmGetDxSharedSurface(hwnd, ctypes.byref(phSurface), None, None, None, None)
        if not ok or not phSurface.value:
            raise RuntimeError("DwmGetDxSharedSurface 返回失败：窗口可能无绘制内容或句柄无效。")
        shared_handle = phSurface.value

        # 2. ID3D11Device::OpenSharedResource(handle, IID, &texture) = vtable[28]
        shared_texture = ctypes.c_void_p()
        hr = com_call(device_ptr, 28, ctypes.c_long,
                      [wintypes.HANDLE, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
                      shared_handle, ctypes.byref(IID_ID3D11Texture2D), ctypes.byref(shared_texture))
        if hr != 0 or not shared_texture.value:
            raise RuntimeError(f"OpenSharedResource 失败: 0x{hr & 0xFFFFFFFF:08X}")
        shared_ptr = shared_texture.value

        # 3. ID3D11Texture2D::GetDesc(&desc) = vtable[10]
        desc = D3D11_TEXTURE2D_DESC()
        com_call(shared_ptr, 10, None,
                 [ctypes.POINTER(D3D11_TEXTURE2D_DESC)], ctypes.byref(desc))
        width, height = desc.Width, desc.Height
        if width == 0 or height == 0:
            raise RuntimeError(f"共享表面尺寸异常: {width}x{height}")

        # 4. 创建 staging 纹理（CPU 可读）
        staging_desc = D3D11_TEXTURE2D_DESC()
        staging_desc.Width = width
        staging_desc.Height = height
        staging_desc.MipLevels = 1
        staging_desc.ArraySize = 1
        staging_desc.Format = desc.Format if desc.Format else DXGI_FORMAT_B8G8R8A8_UNORM
        staging_desc.SampleDesc = DXGI_SAMPLE_DESC(1, 0)
        staging_desc.Usage = D3D11_USAGE_STAGING
        staging_desc.BindFlags = 0
        staging_desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ
        staging_desc.MiscFlags = 0

        staging_texture = ctypes.c_void_p()
        # ID3D11Device::CreateTexture2D(&desc, NULL, &texture) = vtable[5]
        hr = com_call(device_ptr, 5, ctypes.c_long,
                      [ctypes.POINTER(D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                      ctypes.byref(staging_desc), None, ctypes.byref(staging_texture))
        if hr != 0 or not staging_texture.value:
            raise RuntimeError(f"CreateTexture2D(staging) 失败: 0x{hr & 0xFFFFFFFF:08X}")
        staging_ptr = staging_texture.value

        # 5. ID3D11DeviceContext::CopyResource(dst, src) = vtable[47]
        com_call(context_ptr, 47, None,
                 [ctypes.c_void_p, ctypes.c_void_p], staging_ptr, shared_ptr)

        # 6. ID3D11DeviceContext::Map(resource, 0, MAP_READ, 0, &mapped) = vtable[14]
        mapped = D3D11_MAPPED_SUBRESOURCE()
        hr = com_call(context_ptr, 14, ctypes.c_long,
                      [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
                       ctypes.POINTER(D3D11_MAPPED_SUBRESOURCE)],
                      staging_ptr, 0, D3D11_MAP_READ, 0, ctypes.byref(mapped))
        if hr != 0:
            raise RuntimeError(f"Map 失败: 0x{hr & 0xFFFFFFFF:08X}")

        try:
            # 7. 读取像素数据（BGRA）
            row_pitch = mapped.RowPitch
            buf_size = row_pitch * height
            data = ctypes.string_at(mapped.pData, buf_size)
            # PIL raw 解码器 'BGRA' 对应内存中的 B,G,R,A 字节序，输出 RGBA 模式
            image = Image.frombuffer("RGBA", (width, height), data,
                                     "raw", "BGRA", row_pitch, 1)
            # 复制一份，避免持有原始 buffer 引用（buffer 在 Unmap 后失效）
            image = image.copy()
        finally:
            # ID3D11DeviceContext::Unmap(resource, 0) = vtable[15]
            com_call(context_ptr, 15, None,
                     [ctypes.c_void_p, ctypes.c_uint], staging_ptr, 0)

        return image
    finally:
        if staging_texture:
            com_release(staging_texture)
        if shared_texture:
            com_release(shared_texture)
        com_release(context_ptr)
        com_release(device_ptr)


def capture_window_bytes(hwnd, fmt="PNG"):
    """截取窗口并返回 (bytes, width, height, mime)。fmt 支持 PNG / JPEG / BMP。"""
    img = capture_window(hwnd)
    from io import BytesIO
    bio = BytesIO()
    if fmt.upper() == "JPEG":
        # JPEG 不支持 alpha，转 RGB
        img.convert("RGB").save(bio, format="JPEG", quality=92)
        mime = "image/jpeg"
    elif fmt.upper() == "BMP":
        img.save(bio, format="BMP")
        mime = "image/bmp"
    else:
        img.save(bio, format="PNG")
        mime = "image/png"
    return bio.getvalue(), img.width, img.height, mime


if __name__ == "__main__":
    # 简单自测：枚举窗口并打印
    print("=== 窗口列表 ===")
    for w in enum_windows():
        flag = "🔒受保护" if w["protected"] else "  普通 "
        print(f"  {flag} hwnd={w['hwnd']:#010x} pid={w['pid']:<8} {w['process_name']:<20} | {w['title']}")
