// ============================================
// AntiSlacker Dashboard 监控栏注入片段 v8
// CSP兼容版：外部JS文件引用（绕过 script-src 'self' 限制）
// 位置：搜索框左侧（动态定位到搜索按钮左侧）
// 样式：透明底指示器 + 白底悬停面板
// 挂载策略：MutationObserver + 轮询兜底（200ms × 60次 = 12秒超时fallback）
// ============================================

(function() {
  // 防止重复执行
  if (window.__asInjected) return;
  window.__asInjected = true;

  const state = {
    status: "normal",
    last_scan: null,
    last_fix: null,
    fix_count: 0,
    slacking_type: null,
    emotional_vector_state: "stable"
  };
  let textEl = null;
  let tipEl = null;
  let pollTimer = null;
  let posTimer = null;
  // ── 状态 API 地址 ──
  // 优先级：HTML data 属性 > URL 参数 > 未配置
  // 不再写死任何默认端口；未配置时显示“待配置”，避免误连。
  function getStatusApi() {
    var meta = document.querySelector('meta[name="anti-slacker-status-port"]');
    if (meta && meta.content) {
      return "http://127.0.0.1:" + meta.content + "/status";
    }
    var params = new URLSearchParams(window.location.search);
    var port = params.get("as_status_port");
    if (port) {
      return "http://127.0.0.1:" + port + "/status";
    }
    return null;
  }

  const statusApi = getStatusApi();

  // ── 定位：找到搜索按钮，放在它左侧 ──
  function findTargetAnchor() {
    const app = document.querySelector('openclaw-app');
    if (app && app.shadowRoot) {
      const searchBtn = app.shadowRoot.querySelector('[class*="search"], [aria-label*="Search"], [title*="Search"], button svg');
      if (searchBtn) {
        const rect = searchBtn.getBoundingClientRect();
        return { left: rect.left - 80, top: rect.top + (rect.height - 24) / 2 };
      }
      const header = app.shadowRoot.querySelector('[class*="header"]');
      if (header) {
        const buttons = header.querySelectorAll('button, [role="button"], a');
        if (buttons.length > 0) {
          const lastBtn = buttons[buttons.length - 1];
          const rect = lastBtn.getBoundingClientRect();
          return { left: rect.left - 80, top: rect.top + (rect.height - 24) / 2 };
        }
      }
    }
    const searchBtn = document.querySelector('[class*="search"], [aria-label*="Search"]');
    if (searchBtn) {
      const rect = searchBtn.getBoundingClientRect();
      return { left: rect.left - 80, top: rect.top + (rect.height - 24) / 2 };
    }
    return { left: window.innerWidth - 260, top: 14 };
  }

  function reposition() {
    if (!textEl) return;
    const pos = findTargetAnchor();
    textEl.style.left = pos.left + "px";
    textEl.style.top = pos.top + "px";
  }

  function createText() {
    const old = document.getElementById("as-text");
    const oldTip = document.getElementById("as-tip");
    if (old) old.remove();
    if (oldTip) oldTip.remove();

    textEl = document.createElement("div");
    textEl.id = "as-text";
    // v8: 透明底，无边框，纯文字指示器
    Object.assign(textEl.style, {
      position: "fixed",
      zIndex: "2147483647",
      padding: "3px 10px",
      borderRadius: "5px",
      background: "transparent",
      border: "none",
      font: "600 11px/1.5 \"JetBrains Mono\",ui-monospace,monospace",
      letterSpacing: ".02em",
      whiteSpace: "nowrap",
      cursor: "pointer",
      userSelect: "none",
      color: "#4ade80",
      pointerEvents: "auto",
      transition: "left 0.3s ease, top 0.3s ease",
    });

    tipEl = document.createElement("div");
    tipEl.id = "as-tip";
    // v8: 白底面板，深色文字
    Object.assign(tipEl.style, {
      display: "none",
      position: "fixed",
      zIndex: "2147483647",
      padding: "10px 14px",
      borderRadius: "8px",
      background: "#ffffff",
      color: "#1e293b",
      font: "400 12px/1.7 Inter,ui-sans-serif,system-ui,sans-serif",
      boxShadow: "0 4px 20px rgba(0,0,0,0.12), 0 0 0 1px rgba(0,0,0,0.06)",
      whiteSpace: "pre",
      pointerEvents: "none",
      maxWidth: "300px",
      minWidth: "200px",
      border: "1px solid #e2e8f0",
    });

    // 挂到 <html> 根元素
    document.documentElement.appendChild(tipEl);
    document.documentElement.appendChild(textEl);

    textEl.addEventListener("mouseenter", function(e) { updateTip(); tipEl.style.display = "block"; positionTip(e); });
    textEl.addEventListener("mousemove", positionTip);
    textEl.addEventListener("mouseleave", function() { tipEl.style.display = "none"; });

    reposition();
    updateText();
  }

  function positionTip(e) {
    if (!tipEl) return;
    const tw = 300;
    const th = 140;
    let left = e.clientX + 14;
    let top = e.clientY - th - 10;
    if (left + tw > window.innerWidth - 10) left = window.innerWidth - tw - 10;
    if (top < 10) top = e.clientY + 24;
    tipEl.style.left = left + "px";
    tipEl.style.top = top + "px";
  }

  function updateText() {
    if (!textEl) return;
    const colors = { normal: "#4ade80", healing: "#fbbf24", degraded: "#f87171", restarting: "#60a5fa", recovering: "#fbbf24", down: "#ef4444" };
    const symbols = { normal: "\u25CF", healing: "\u25D0", degraded: "\u25CB", restarting: "\u21BB", recovering: "\u25D0", down: "\u2715" };
    const labels = {
      normal: "AS \u6B63\u5E38",
      healing: "AS \u81EA\u6108\u4E2D",
      degraded: "AS \u964D\u7EA7",
      restarting: "AS \u91CD\u542F\u4E2D",
      recovering: "AS \u6062\u590D\u4E2D",
      down: "AS \u79BB\u7EBF"
    };
    const c = colors[state.status] || "#94a3b8";
    const s = symbols[state.status] || "?";
    const l = labels[state.status] || state.status;
    textEl.textContent = s + " " + l;
    textEl.style.color = c;
  }

  // ── 格式化时间 ──
  function fmtTime(isoStr) {
    if (!isoStr) return "\u6682\u65E0\u8BB0\u5F55";
    try {
      const d = new Date(isoStr);
      const pad = function(n) { return n < 10 ? "0" + n : n; };
      return d.getFullYear() + "-" + pad(d.getMonth()+1) + "-" + pad(d.getDate()) +
             " " + pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
    } catch(e) { return isoStr; }
  }

  // ── 状态中文映射 ──
  function statusLabel(s) {
    const map = {
      normal: "\u2705 \u6B63\u5E38",
      healing: "\u{1F527} \u81EA\u6108\u4E2D",
      degraded: "\u26A0\uFE0F \u964D\u7EA7",
      restarting: "\u{1F504} \u91CD\u542F\u4E2D",
      recovering: "\u{1F3A2} \u6062\u590D\u4E2D",
      down: "\u274C \u79BB\u7EBF"
    };
    return map[s] || s;
  }

  function updateTip() {
    if (!tipEl) return;
    var lines = [];
    lines.push("\u250C\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500");
    lines.push("\u2502  \u{1F4CA} \u5F53\u524D\u72B6\u6001: " + statusLabel(state.status));
    lines.push("\u2502  \u{1F4C5} \u4E0A\u6B21\u626B\u63CF: " + fmtTime(state.last_scan));
    lines.push("\u2502  \u{1F527} \u4E0A\u6B21\u4FEE\u590D: " + fmtTime(state.last_fix));
    lines.push("\u2502  \u2728 \u81EA\u6108\u6B21\u6570: " + state.fix_count);
    if (state.slacking_type) {
      lines.push("\u2502  \u26A0\uFE0F \u6478\u9C7C\u7C7B\u578B: " + state.slacking_type);
    }
    lines.push("\u2502  \u{1F9E0} \u60C5\u7EEA\u72B6\u6001: " + state.emotional_vector_state);
    lines.push("\u2514\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500");
    tipEl.textContent = lines.join("\n");
  }

  async function pollStatus() {
    if (!statusApi) {
      state.status = "down";
      state.last_scan = new Date().toISOString();
      updateText();
      return;
    }
    try {
      const resp = await fetch(statusApi, { signal: AbortSignal.timeout(3000) });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      const newStatus = data.status || "normal";
      const changed = state.status !== newStatus;
      state.status = newStatus;
      state.last_scan = data.last_scan || null;
      state.last_fix = data.last_fix || null;
      state.fix_count = data.fix_count || 0;
      state.slacking_type = data.slacking_type || null;
      state.emotional_vector_state = data.emotional_vector_state || "stable";
      if (changed) updateText();
    } catch (e) {
      // 状态API不可用时保持当前显示
    }
  }

  function mount() {
    createText();
    pollStatus();
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(pollStatus, 15000);
    // 定期重新定位（窗口大小变化、SPA切换时元素位置可能改变）
    if (posTimer) clearInterval(posTimer);
    posTimer = setInterval(reposition, 5000);
    window.addEventListener("resize", reposition);
  }

  // ── 挂载策略：MutationObserver + 轮询兜底 ──
  let mountAttempts = 0;
  const MAX_ATTEMPTS = 60;

  function tryMount() {
    mountAttempts++;
    const app = document.querySelector('openclaw-app');
    if (app && app.shadowRoot) {
      const header = app.shadowRoot.querySelector('[class*="header"]');
      if (header) {
        mount();
        return true;
      }
    }
    const header = document.querySelector('[class*="header"]');
    if (header) {
      mount();
      return true;
    }
    return false;
  }

  function startMounting() {
    if (tryMount()) return;

    const interval = setInterval(function() {
      if (tryMount() || mountAttempts >= MAX_ATTEMPTS) {
        clearInterval(interval);
        if (mountAttempts >= MAX_ATTEMPTS && !textEl) {
          mount();
        }
      }
    }, 200);

    const observer = new MutationObserver(function(mutations) {
      for (var i = 0; i < mutations.length; i++) {
        var m = mutations[i];
        for (var j = 0; j < m.addedNodes.length; j++) {
          var node = m.addedNodes[j];
          if (node.nodeType === 1 && node.querySelector) {
            if (node.querySelector('openclaw-app, [class*="header"]')) {
              if (tryMount()) {
                observer.disconnect();
                clearInterval(interval);
                return;
              }
            }
          }
        }
      }
    });

    observer.observe(document.documentElement, { childList: true, subtree: true });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", startMounting);
  } else {
    startMounting();
  }
})();
