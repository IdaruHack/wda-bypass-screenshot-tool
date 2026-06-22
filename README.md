# 截图工具 · 绕过 WDA_EXCLUDEFROMCAPTURE

支持对设置了 `WDA_EXCLUDEFROMCAPTURE` 保护的窗口进行截图，集成本地 OCR（PaddleOCR）和 DeepSeek 解读。

## 核心特性

- 🪟 **窗口截图**：绕过 `WDA_EXCLUDEFROMCAPTURE` / `WDA_MONITOR` 保护
- 📸 **快捷键**：`Ctrl+Alt+S` 触发截图
- 🔤 **本地 OCR**：PaddleOCR（PP-OCRv6，中文最佳）
- 🤖 **DeepSeek 解读**：截图 + OCR 后自动调用 DeepSeek 解读内容
- 🖥️ **前后端分离**：Flask 后端 + 单页前端

## 技术原理

### 绕过 WDA_EXCLUDEFROMCAPTURE

`WDA_EXCLUDEFROMCAPTURE` 会让窗口在常规截图 API（BitBlt/PrintWindow/DXGI/Windows.Graphics.Capture）中消失。本工具使用未公开 API `DwmGetDxSharedSurface` 获取 DWM 为该窗口合成的 DirectX 共享表面句柄，再用 D3D11 的 `OpenSharedResource` 打开该表面、复制到 staging 纹理并 `Map` 读取像素，从而绕过保护。

### 截图分流

| 窗口类型 | 截图方法 |
|---------|---------|
| 受保护（WDA_EXCLUDEFROMCAPTURE / WDA_MONITOR） | DwmGetDxSharedSurface + D3D11 |
| 普通（WDA_NONE） | GDI PrintWindow(PW_RENDERFULLCONTENT) + BitBlt |

## 项目结构

```
screenshot_tool/
├── app.py              # Flask 后端
├── capture_core.py     # 截图核心模块（DWM + GDI 分流）
├── ocr_server.py       # OCR 常驻服务
├── ocr_worker.py       # OCR 一次性 worker（fallback）
├── static/
│   ├── index.html      # 前端单页
│   ├── style.css
│   └── app.js
├── .env.example        # 环境变量模板
└── .gitignore
```

## 依赖

### 主程序
- Python 3.10+
- flask
- pillow
- ctypes（标准库）

### OCR（独立 anaconda 环境）
- paddlepaddle==3.3.1
- paddleocr

## 配置

复制 `.env.example` 为 `.env`，按需填写：

```bash
SMALLULT_PYTHON=C:\Users\<user>\.conda\envs\smallult\python.exe
DEEPSEEK_API_KEY=          # 留空则跳过 DeepSeek 解读
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
```

## 启动

```bash
cd screenshot_tool
python app.py
# 访问 http://127.0.0.1:8765/
```

## 使用

1. 打开网页，左侧窗口列表选择目标窗口
2. 点击"📸 截图"按钮或按 `Ctrl+Alt+S`
3. 截图自动触发 OCR → DeepSeek 解读

## 限制

- 截不到窗口标题栏（DWM 共享表面不含非客户区）
- 窗口最小化时无法截图（DWM 不再绘制）
- DX12 独占全屏窗口可能黑屏

## 参考

- [wongfei/wda_monitor_trick](https://github.com/wongfei/wda_monitor_trick)
- [TopSoftdeveloper/SetWindowDisplayAffinity-Bypass](https://github.com/TopSoftdeveloper/SetWindowDisplayAffinity-Bypass)
