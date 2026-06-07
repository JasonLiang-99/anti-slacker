# Anti-Slacker — OpenClaw 防摸鱼静默自愈系统

一个为 OpenClaw 设计的静默自愈守护程序。它独立于 Gateway 运行，周期性扫描 Gateway 状态、日志、API 与浏览器 CDP 可用性，发现异常后自动匹配修复策略；连续修复失败时自动重启 Gateway，并触发 emotional-anchor 情绪向量纠偏。

> 设计目标：少打扰、自发现、自修复、可恢复。默认不写死真实端口、不上传敏感路径，适合本地部署与二次开发。

## 功能概览

- **自动端口发现**：启动时自动检测本机正在监听的 OpenClaw Gateway 与浏览器 CDP 端口。
- **静默自愈**：检测空闲超时、错误循环、浏览器卡死、模型假响应、空转轮询等问题，并自动执行对应修复。
- **连续失败熔断**：同一问题连续修复失败达到阈值后，自动重启 Gateway，避免长时间无人值守卡死。
- **Dashboard 监控栏**：通过 `install.py` 注入 OpenClaw  Dashboard 状态条，OpenClaw 升级后可一键恢复。
- **状态 API**：内置轻量 HTTP API，提供 `/health` 与 `/status`，便于监控、调试或接入外部看板。
- **手动兜底参数**：自动检测失败时，可通过命令行显式指定 Gateway、CDP、状态文件、日志路径等参数。

## 目录结构

```text
anti-slacker/
├── README.md (English)
├── README_CN.md (中文)
├── SKILL.md
├── LICENSE
├── config.example.json
├── install.py
├── scripts/
│   ├── guardian.py
│   ├── dashboard-inject.js
│   ├── cache_proxy.py
│   ├── start_guardian.bat
│   └── reload-as.bat
└── assets/
    └── guardian-flow.mmd
```

## 快速开始

### 1. 安装 / 恢复 Dashboard 监控栏

```bash
python install.py
```

如果 OpenClaw 升级、控制 UI 被覆盖，或监控栏丢失，可强制重新注入：

```bash
python install.py --force
```

手动指定 control-ui 路径：

```bash
python install.py --path <control-ui 目录>
```

### 2. 启动 Guardian 守护进程

```bash
python scripts/guardian.py
```

Windows 可直接运行：

```powershell
.\scripts\start_guardian.bat
```

首次运行时会自动尝试发现：

- OpenClaw 安装目录；
- Gateway 监听端口；
- 浏览器 CDP 端口；
- 日志文件路径；
- 状态文件路径；
- Dashboard 状态 API 端口。

## 常用命令

### 单次扫描测试

适合验证配置、端口发现和异常检测逻辑：

```bash
python scripts/guardian.py --once
```

### 自定义扫描间隔

```bash
python scripts/guardian.py --interval 30
```

### 手动指定 Gateway

```bash
python scripts/guardian.py --gateway-port XXXXX
```

或：

```bash
python scripts/guardian.py --gateway-url http://localhost:XXXXX
```

### 手动指定浏览器 CDP

```bash
python scripts/guardian.py --cdp-port XXXXX
```

或：

```bash
python scripts/guardian.py --cdp-url http://localhost:XXXXX/json/version
```

### 手动指定状态 API 端口

```bash
python scripts/guardian.py --status-port 0
```

`--status-port 0` 表示由操作系统自动分配空闲端口。

## 手动参数完整示例

```bash
python scripts/guardian.py \
  --gateway-url http://localhost:XXXXX \
  --cdp-url http://localhost:XXXXX/json/version \
  --state-file ~/.openclaw/anti-slacker-state.json \
  --ui-state-file ~/.openclaw/emotional-anchor-state.json \
  --status-port 0
```

> 示例中的 `XXXXX` 是占位符。请勿把真实端口、私有路径或凭据写入 README、截图、日志或公开仓库。

## 参数说明

`guardian.py` 支持以下参数：

| 参数 | 说明 |
|------|------|
| `--interval` | 扫描间隔，单位秒 |
| `--once` | 只执行一次扫描，适合测试 |
| `--gateway-url` | 手动指定 Gateway 地址 |
| `--gateway-port` | 手动指定 Gateway 端口 |
| `--cdp-url` | 手动指定浏览器 CDP 地址 |
| `--cdp-port` | 手动指定浏览器 CDP 端口 |
| `--status-port` | Guardian 状态 API 端口；`0` 表示自动分配 |
| `--state-file` | 自定义状态文件路径 |
| `--ui-state-file` | 自定义 emotional-anchor 共享状态文件路径 |
| `--log-path` | 手动指定 OpenClaw 日志路径 |
| `--restart-cmd` | 手动指定 Gateway 重启命令 |

查看完整帮助：

```bash
python scripts/guardian.py --help
python install.py --help
```

## 状态 API

Guardian 启动后会在终端输出状态 API 地址，例如：

```text
http://127.0.0.1:XXXXX/status
```

可用接口：

```bash
curl http://127.0.0.1:XXXXX/health
curl http://127.0.0.1:XXXXX/status
```

返回内容包括：

- 当前状态；
- 最近扫描时间；
- 最近修复时间；
- 修复次数；
- 摸鱼类型；
- 当前 Agent / Session 信息；
- emotional-anchor 情绪向量状态。

状态值：

| 状态 | 含义 |
|------|------|
| `normal` | 正常 |
| `healing` | 正在自动修复 |
| `restarting` | Gateway 正在重启 |
| `recovering` | 等待服务恢复 |
| `down` | Guardian 或 Gateway 不可用 |

## 检测与修复策略

### 检测类型

| 类型 | 判定思路 | 检测来源 |
|------|----------|----------|
| 空闲超时 | 长时间无有效输出 | Gateway 日志 / API 状态 |
| 错误循环 | 同类错误连续出现 | 日志模式匹配 |
| 浏览器卡死 | CDP 不可用或浏览器异常 | CDP HTTP ping / 日志 |
| 模型假响应 | 输出为空、重复或明显无效 | API 响应内容分析 |
| 空转轮询 | Gateway 活跃但无实质工作 | 综合状态判断 |

### 修复策略

| 摸鱼类型 | 修复手段 | 说明 |
|----------|----------|------|
| 空闲超时 | 消息注入 | 通过可用 API 注入继续执行指令 |
| 错误循环 | Session 重置 | 清理当前会话上下文，重建对话 |
| 浏览器卡死 | 浏览器 / CDP 重置 | 重建浏览器连接 |
| 模型假响应 | 模型切换 | 切换到备用模型或重新发起请求 |
| 连续失败 | Gateway 重启 | 达到阈值后自动重启 Gateway |

## 状态文件

默认状态文件位于用户配置目录：

```text
~/.openclaw/anti-slacker-state.json
```

可通过 `--state-file` 指定自定义路径。

示例状态：

```json
{
  "status": "normal",
  "last_scan": "2026-06-06T20:07:00+08:00",
  "last_fix": null,
  "fix_count": 0,
  "current_agent": "unknown",
  "slacking_type": null,
  "emotional_vector_state": "stable",
  "history": []
}
```

## emotional-anchor 情绪向量纠偏

修复成功后，Guardian 会尝试触发 emotional-anchor 纠偏：

1. 优先尝试调用 Gateway 相关 API；
2. 若 API 不可用，则写入共享状态文件：`~/.openclaw/emotional-anchor-state.json`；
3. emotional-anchor 读取该文件后执行情绪向量纠偏。

可通过 `--ui-state-file` 指定共享状态文件路径。

## 环境变量

| 环境变量 | 说明 |
|----------|------|
| `OPENCLAW_DIR` | OpenClaw 安装目录 |
| `OPENCLAW_LOG_PATH` | OpenClaw 日志路径 |
| `ANTISLACKER_SCAN_PORTS` | 额外需要扫描的端口列表，逗号分隔 |
| `ANTISLACKER_STATUS_PORT` | Guardian 状态 API 端口；未设置时自动分配 |

## 安全与隐私

- 不写死真实端口，避免把个人环境暴露到公开仓库。
- 不自动上传日志、凭据、配置明文或本地路径。
- 如果需要在 issue、截图或文档中描述问题，请把真实端口、路径、token、cookie 替换为占位符。
- Gateway 重启属于高影响操作，默认仅在连续修复失败后触发；生产环境建议先使用 `--once` 或手动参数验证。

## 常见问题

### 为什么不能写死端口？

OpenClaw、Gateway、浏览器 CDP 的端口可能因版本、启动参数、端口冲突而不同。写死端口会让其他用户无法直接使用。本项目默认自动检测，必要时再手动指定。

### 状态 API 端口是多少？

启动 Guardian 后查看终端输出。默认由系统自动分配，不会固定占用某个端口。

### 监控栏没有显示？

重新执行：

```bash
python install.py --force
```

然后刷新 OpenClaw Dashboard。若仍不显示，可手动指定 control-ui 目录：

```bash
python install.py --path <control-ui 目录>
```

### Gateway 重启命令如何生成？

Guardian 会尝试自动定位 OpenClaw 安装目录和 Node 可执行文件；如果无法定位，可使用 `--restart-cmd` 手动指定。

### 自动检测失败怎么办？

先用 `--once` 测试，并逐步手动指定关键参数：

```bash
python scripts/guardian.py --once --gateway-url http://localhost:XXXXX --cdp-url http://localhost:XXXXX/json/version
```

确认单次扫描正常后，再启动常驻守护进程。

## 开发 / 部署建议

- 修改后先运行 `python scripts/guardian.py --once` 做本地验证。
- 发布前检查 README、SKILL.md、脚本示例中是否残留真实端口、路径、token。
- Gitee 仓库建议保留 HTTPS 远程地址，不把凭据写入脚本或配置文件。
- 如需长期运行，可使用系统服务、任务计划程序或现有 OpenClaw 守护能力启动 `scripts/guardian.py`。

## License

MIT License。详见 `LICENSE`。