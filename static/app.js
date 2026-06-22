// 截图工具前端逻辑
// 布局：左上窗口列表 | 左下 OCR | 右侧 DeepSeek | 左下角小图预览弹窗
(function () {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => document.querySelectorAll(sel);

  const state = {
    windows: [],
    selectedHwnd: null,
    lastImageUrl: null,
    lastHwnd: null,
    qtype: "general",  // 题型：general | single | multi
  };

  // -------- 工具函数 --------
  function toast(msg, type = "") {
    const el = $("#toast");
    el.textContent = msg;
    el.className = "toast" + (type ? " " + type : "");
    el.style.display = "block";
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { el.style.display = "none"; }, 2500);
  }

  function escapeHtml(s) {
    if (s == null) return "";
    return String(s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function affinityBadge(w) {
    const badges = [];
    if (w.protected) {
      badges.push('<span class="badge badge-protected">🔒</span>');
    } else if (w.affinity === 1) {
      badges.push('<span class="badge badge-monitor">👁</span>');
    }
    if (w.minimized) {
      badges.push('<span class="badge badge-min">最小化</span>');
    }
    return badges.join(" ");
  }

  function winIcon(w) {
    if (w.protected) return "🔒";
    if (w.minimized) return "📉";
    return "🪟";
  }

  function setStatus(id, type, text) {
    const el = $("#" + id);
    if (!el) return;
    el.className = "status-tag status-" + type;
    el.textContent = text;
  }

  // -------- 渲染窗口列表 --------
  function renderWindowList() {
    const filterProtected = $("#filter-protected").checked;
    const filterVisible = $("#filter-visible").checked;
    const search = $("#search").value.trim().toLowerCase();

    let list = state.windows.slice();
    if (filterProtected) list = list.filter(w => w.protected);
    if (filterVisible) list = list.filter(w => !w.minimized);
    if (search) {
      list = list.filter(w =>
        (w.title || "").toLowerCase().includes(search) ||
        (w.process_name || "").toLowerCase().includes(search)
      );
    }

    const container = $("#window-list");
    if (list.length === 0) {
      container.innerHTML = '<div class="loading">无匹配窗口</div>';
      return;
    }

    container.innerHTML = list.map(w => `
      <div class="win-item ${w.protected ? "protected" : ""} ${state.selectedHwnd === w.hwnd ? "active" : ""}"
           data-hwnd="${w.hwnd}">
        <div class="win-icon">${winIcon(w)}</div>
        <div class="win-info">
          <div class="win-title" title="${escapeHtml(w.title)}">
            ${escapeHtml(w.title || "(无标题)")}
          </div>
          <div class="win-sub">
            <span>${escapeHtml(w.process_name)} · ${w.pid}</span>
            ${affinityBadge(w)}
          </div>
        </div>
      </div>
    `).join("");

    $$(".win-item").forEach(el => {
      el.addEventListener("click", () => {
        const hwnd = parseInt(el.dataset.hwnd, 10);
        selectWindow(hwnd);
      });
    });
  }

  // -------- 加载窗口列表 --------
  async function loadWindows() {
    const container = $("#window-list");
    container.innerHTML = '<div class="loading">正在枚举窗口...</div>';
    const refreshBtns = $$(".btn-refresh");
    refreshBtns.forEach(b => b.classList.add("loading"));

    try {
      const resp = await fetch("/api/windows");
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || "枚举失败");
      state.windows = data.windows || [];
      renderWindowList();
      toast(`已加载 ${data.count} 个窗口`, "success");
    } catch (e) {
      container.innerHTML = `<div class="loading" style="color:#dc2626">加载失败：${escapeHtml(e.message)}</div>`;
      toast("加载失败: " + e.message, "error");
    } finally {
      refreshBtns.forEach(b => b.classList.remove("loading"));
    }
  }

  // -------- 选择窗口（仅选中，不自动截图）--------
  function selectWindow(hwnd) {
    state.selectedHwnd = hwnd;
    $$(".win-item").forEach(el => {
      el.classList.toggle("active", parseInt(el.dataset.hwnd, 10) === hwnd);
    });
    const win = state.windows.find(w => w.hwnd === hwnd);
    if (win) {
      toast(`已选中: ${win.title || win.process_name}`, "");
    }
  }

  // -------- 触发截图 --------
  // 流程：截图 → 左下角小图预览 → 自动 OCR（左下区） → 自动 DeepSeek（右区）
  async function triggerCapture() {
    if (state.selectedHwnd == null) {
      toast("请先在左上选择一个窗口", "error");
      return;
    }
    const hwnd = state.selectedHwnd;
    const win = state.windows.find(w => w.hwnd === hwnd);

    // 1. 打开左下角小图预览弹窗
    openPopup(win ? win.title : "");
    $("#popup-image-area").innerHTML = '<div class="loading"><span class="spinner"></span>截图中...</div>';

    // 2. 重置 OCR / LLM 区域
    setStatus("ocr-status", "pending", "待识别");
    setStatus("llm-status", "pending", "待解读");
    $("#ocr-area").innerHTML = '<div class="loading"><span class="spinner"></span>等待截图完成...</div>';
    $("#llm-area").innerHTML = '<div class="loading">等待 OCR 完成...</div>';

    // 3. 截图
    try {
      const resp = await fetch(`/api/capture?hwnd=${hwnd}&base64=1`);
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || "截图失败");

      const url = data.image;
      state.lastImageUrl = url;
      state.lastHwnd = hwnd;

      $("#popup-image-area").innerHTML = `<img src="${url}" alt="截图" title="点击查看大图" />`;
      toast("截图完成，开始 OCR...", "success");

      // 4. 自动触发 OCR
      runOCR(hwnd);
    } catch (e) {
      $("#popup-image-area").innerHTML = `<div style="color:#dc2626;padding:14px;text-align:center">⚠️ 截图失败<br><small>${escapeHtml(e.message)}</small></div>`;
      toast("截图失败: " + e.message, "error");
    }
  }

  // -------- OCR 识别 --------
  async function runOCR(hwnd) {
    setStatus("ocr-status", "running", "识别中");
    $("#ocr-area").innerHTML = '<div class="loading"><span class="spinner"></span>PaddleOCR 识别中...</div>';

    try {
      const resp = await fetch(`/api/ocr?hwnd=${hwnd}`, { method: "POST" });
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || "OCR 失败");

      const lines = data.lines || [];
      const fullText = data.text || "";

      if (lines.length === 0) {
        $("#ocr-area").innerHTML = '<div class="loading">未识别到文字内容</div>';
        setStatus("ocr-status", "success", "无文字");
      } else {
        $("#ocr-area").innerHTML = lines.map(l =>
          `<div class="ocr-line">
            <span class="ocr-text">${escapeHtml(l.text)}</span>
            <span class="ocr-conf">${(l.conf * 100).toFixed(0)}%</span>
          </div>`
        ).join("");
        setStatus("ocr-status", "success", `${lines.length} 行`);
      }

      toast("OCR 完成，调用 DeepSeek...", "success");

      // 5. 自动触发 DeepSeek
      runDeepSeek(fullText);
    } catch (e) {
      $("#ocr-area").innerHTML = `<div style="color:#dc2626;padding:14px">OCR 失败：${escapeHtml(e.message)}</div>`;
      setStatus("ocr-status", "error", "失败");
      toast("OCR 失败: " + e.message, "error");
    }
  }

  // -------- DeepSeek 解读 --------
  async function runDeepSeek(ocrText) {
    if (!ocrText || !ocrText.trim()) {
      $("#llm-area").innerHTML = '<div class="loading">无 OCR 文本，跳过解读</div>';
      setStatus("llm-status", "success", "跳过");
      return;
    }

    setStatus("llm-status", "running", "解读中");
    $("#llm-area").innerHTML = '<div class="loading"><span class="spinner"></span>调用 DeepSeek 中...</div>';

    try {
      const resp = await fetch("/api/llm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: ocrText, qtype: state.qtype }),
      });
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || "DeepSeek 调用失败");

      // 简单 Markdown 渲染
      const html = renderMarkdown(data.content || "");
      $("#llm-area").innerHTML = `<div class="llm-content">${html}</div>`;
      setStatus("llm-status", "success", "完成");
      toast("DeepSeek 解读完成", "success");
    } catch (e) {
      $("#llm-area").innerHTML = `<div style="color:#dc2626;padding:14px">解读失败：${escapeHtml(e.message)}</div>`;
      setStatus("llm-status", "error", "失败");
      toast("DeepSeek 失败: " + e.message, "error");
    }
  }

  // -------- 简易 Markdown 渲染 --------
  function renderMarkdown(md) {
    let html = escapeHtml(md);
    // 标题
    html = html.replace(/^### (.+)$/gm, '<h3>$1</h3>');
    html = html.replace(/^## (.+)$/gm, '<h2>$1</h2>');
    html = html.replace(/^# (.+)$/gm, '<h1>$1</h1>');
    // 粗体
    html = html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    // 行内代码
    html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
    // 无序列表
    html = html.replace(/^[\-\*] (.+)$/gm, '<li>$1</li>');
    html = html.replace(/(<li>[\s\S]*?<\/li>)/g, '<ul>$1</ul>');
    // 段落（双换行）
    html = html.split(/\n{2,}/).map(p => {
      if (p.startsWith('<h') || p.startsWith('<ul')) return p;
      return '<p>' + p.replace(/\n/g, '<br>') + '</p>';
    }).join('');
    return html;
  }

  // -------- 左下角弹窗控制 --------
  function openPopup(title) {
    $("#popup-title").textContent = title ? `📸 ${title}` : "📸 截图预览";
    $("#preview-popup").style.display = "flex";
  }

  function closePopup() {
    $("#preview-popup").style.display = "none";
  }

  // -------- 下载 --------
  function downloadLast() {
    if (!state.lastImageUrl) {
      toast("暂无截图可下载", "error");
      return;
    }
    const a = document.createElement("a");
    a.href = state.lastImageUrl;
    const hwnd = state.lastHwnd || 0;
    a.download = `capture_${hwnd.toString(16).padStart(8, "0").toUpperCase()}.png`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    toast("已开始下载", "success");
  }

  // -------- 快捷键 Ctrl+Alt+S --------
  function handleShortcut(e) {
    if (e.ctrlKey && e.altKey && (e.key === "s" || e.key === "S" || e.code === "KeyS")) {
      e.preventDefault();
      triggerCapture();
    }
    if (e.key === "Escape") {
      closePopup();
    }
  }

  // -------- 初始化 --------
  document.addEventListener("DOMContentLoaded", () => {
    $("#btn-refresh").addEventListener("click", loadWindows);
    $("#btn-refresh-list").addEventListener("click", loadWindows);
    $("#btn-capture-shortcut").addEventListener("click", triggerCapture);

    $("#btn-popup-close").addEventListener("click", closePopup);
    $("#btn-popup-download").addEventListener("click", downloadLast);
    $("#btn-popup-recapture").addEventListener("click", triggerCapture);

    $("#filter-protected").addEventListener("change", renderWindowList);
    $("#filter-visible").addEventListener("change", renderWindowList);
    $("#search").addEventListener("input", renderWindowList);

    // 题型按钮（单选切换）
    $$(".qtype-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        $$(".qtype-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        state.qtype = btn.dataset.qtype;
      });
    });

    document.addEventListener("keydown", handleShortcut);

    loadWindows();
  });
})();
