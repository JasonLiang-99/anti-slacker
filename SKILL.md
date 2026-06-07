---
name: anti-slacker
description: >
  OpenClaw 防摸鱼静默自愈系统。
  每30秒扫描Gateway状态（进程存活/日志/API/浏览器CDP），检测摸鱼行为，
  自动匹配修复策略（消息注入/浏览器重置/模型切换/Session重置），
  Gateway进程掉线或连续3次修复失败时自动重启Gateway，无需人工介入。
  修复后自动触发 emotional-anchor 情绪向量纠偏。
  支持重新注入Dashboard监控栏（/reas）。
auto_load: true
agent_created: true
---


# Anti-Slacker — 静默自愈系统

## 核心原则

1. **全静默**：检测到摸鱼不汇报任何人，自己修自己
2. **自动重启 Gateway**：检测进程掉线后自动重启，无需人工干预
3. **向量纠偏**：修复后自动触发 emotional-anchor 重置情绪向量
4. **连续失败熔断**：3次修复失败 → 自动重启 Gateway（L3熔断）

## 摸鱼检测类型

| 类型 | 判定条件 | 检测方式 |
|------|---------|---------|
| 空闲摸鱼 | 5分钟内无有效输出 | 日志扫描 |
| 报错死循环 | 同类型错误连续3次 | 日志模式匹配 |
| 浏览器卡死 | CDP 端口无响应 | HTTP ping CDP |
| 模型假响应 | token消耗但输出为空白/重复 | API响应分析 |
| 空转轮询 | Gateway进程活跃但无实质工作 | 综合判定 |

## 修复策略映射

| 摸鱼类型 | 修复手段 | 实现方式 |
|---------|---------|---------|
| 空闲摸鱼 | 消息注入 | 通过 /chat API 发送 "continue" 指令 |
| 报错死循环 | Session重置 | 清空上下文，重建对话 |
| 浏览器卡死 | 浏览器重置 | CDP连接重建 |
| 模型假响应 | 模型切换 | 切换到备选模型 |
| 空转轮询 | 消息注入 | 发送新任务指令 |

### 守护脚本

`scripts/guardian.py` — Python守护进程，内置状态API服务器（端口由脚本自动分配，默认从0开始寻找空闲端口）

### 运行方式
```bash
# 守护模式（持续运行，后台）
python scripts/guardian.py --interval 30 --gateway-url http://localhost:XXXXX

# 单次扫描（测试用）
python scripts/guardian.py --once
```

### 状态 API
- `GET http://127.0.0.1:XXXXX/status` — 完整 JSON 状态
- `GET http://127.0.0.1:XXXXX/health` — 健康检查
- CORS 已启用，Dashboard 监控栏直接轮询

### 状态文件格式 (anti-slacker-state.json)
```json
{
  "status": "normal",
  "last_scan": "2026-06-04T21:44:00+08:00",
  "last_fix": null,
  "fix_count": 0,
  "current_agent": "unknown",
  "slacking_type": null,
  "emotional_vector_state": "stable",
  "history": []
}
```

状态值：`normal` / `healing` / `restarting` / `recovering` / `down`

### Dashboard 监控栏（v8）

在 OpenClaw Control UI **搜索框左侧**注入透明底状态指示器（`● AS 正常`），白底悬停详情面板。

### 注入组件
- `scripts/dashboard-inject.js` — 监控栏 JS（CSP兼容，外部引用）
- `install.py` — 自包含安装/恢复脚本（跨平台，自动搜索 openclaw 位置）

### 安装/恢复（/reas 指令触发）
```bash
python install.py          # 首次安装或恢复
python install.py --force  # 强制重新注入（openclaw 升级后）
python install.py --path <目录>  # 手动指定 control-ui 路径
```

### 状态条显示（v8，搜索框左侧，透明底+白底悬停面板）
- 🟢 ● AS 正常 — 绿色 #4ade80
- 🟡 ◐ AS 自愈中 — 黄色 #fbbf24
- 🔴 ○ AS 降级 — 红色 #f87171
- 🔵 ↻ AS 重启中 — 蓝色 #60a5fa
- ❌ ✕ AS 离线 — 红色 #ef4444

**指示器样式**：透明底（`background: transparent`），无边框，纯文字
**悬停面板**：白底（`background: #ffffff`），深色文字，显示当前状态/上次扫描/上次修复/自愈次数/摸鱼类型/情绪状态
**位置**：动态定位到搜索按钮左侧（`rect.left - 80px`），每5秒校准

通过轮询 `http://127.0.0.1:XXXXX/status` 获取 guardian 状态。

## 情绪向量纠偏

修复成功后自动触发 emotional-anchor：
1. 方式1（优先）：尝试调用 Gateway `/skill/trigger` API
2. 方式2（兜底）：写入共享状态文件 `~/.openclaw/emotional-anchor-state.json`
3. emotional-anchor 读取该文件进行情绪向量纠偏

## 降级策略（L3 熔断）

连续3次修复失败后：
1. 自动重启 Gateway（不再人工介入）
2. `fix_count` 重置为 0
3. 状态条显示 🔵 重启中 → 🟢 正常

## 监控栏注入机制（v8，CSP兼容）

**注入方式**：外部 JS 文件引用（非内联脚本）
- HTML: `<script src="dashboard-inject.js"></script>` 插入到 `index.html` 的 `</body>` 前
- JS 文件: 复制到 `node_modules/openclaw/dist/control-ui/dashboard-inject.js`
- 挂载策略: MutationObserver + 轮询兜底（200ms × 60次，12秒超时 fallback）
- 显示位置: 搜索框左侧（动态定位，每5秒校准）
- 样式: 透明底指示器 + 白底悬停详情面板

**为什么必须用外部引用**：
OpenClaw Gateway 设置了 CSP 头 `script-src 'self'`（无 `'unsafe-inline'`），内联 `<script>` 标签会被浏览器拒绝执行。必须用 `<script src="...">` 同源外部文件引用。

**持久化安装**：使用 `install.py`（见 `/reas` 指令），自动搜索 openclaw 位置并注入，升级后重新运行即可恢复。

## 关键路径

- 技能目录: `anti-slacker/`（相对于 openclaw skills 根目录）
- 安装脚本: `install.py` — 首次安装/升级后恢复监控栏
- 守护脚本: `scripts/guardian.py`
- 注入片段: `scripts/dashboard-inject.js`
- Dashboard JS: `node_modules/openclaw/dist/control-ui/dashboard-inject.js`（install.py 自动复制）
- 状态文件: `~/.openclaw/anti-slacker-state.json`
- Dashboard HTML: `node_modules/openclaw/dist/control-ui/index.html`
