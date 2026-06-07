#!/usr/bin/env python3
"""
Anti-Slacker Guardian — 静默自愈守护进程

开源版特性：
- 不写死任何真实端口。
- 自动扫描本机正在监听的端口，并用 OpenClaw/CDP 健康接口验证。
- 支持命令行显式指定：--gateway-port、--gateway-url、--cdp-port、--cdp-url、--status-port。
- 状态 API 端口默认 0，即由操作系统自动分配空闲端口。
"""

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# ── 配置 ──────────────────────────────────────────────
DEFAULT_INTERVAL = 30
DEFAULT_STATUS_PORT = 0  # 0 表示让 OS 自动分配空闲端口
MAX_RETRY = 3
TZ = timezone(timedelta(hours=8))

_detected_gateway_port = None
_detected_gateway_url = None
_detected_cdp_port = None
_detected_cdp_url = None
_detected_status_port = None
_detected_state_file = None
_detected_restart_cmd = None
_live_state = {}

# ── 常量 ──────────────────────────────────────────────
BROWSER_STUCK_KEYWORDS = [
    "browser", "CDP", "page.crashed", "Target.detachedFromTarget",
    "Protocol error", "Browser has disconnected", "browserContext",
    "Execution context was destroyed", "Cannot find context",
]
IDLE_THRESHOLD_MINUTES = 5
ERROR_LOOP_THRESHOLD = 3
FAKE_RESPONSE_PATTERNS = [
    r"I (don't|cannot|can't) (understand|process|help)",
    r"(sorry|apologies).{0,30}(can't|cannot)",
]
EMPTY_OUTPUT_THRESHOLD = 3


def now_iso():
    return datetime.now(TZ).isoformat()


def parse_port_from_url(url):
    if not url:
        return None
    m = re.search(r":(\d+)(?:/|$)", url)
    return int(m.group(1)) if m else None


def is_port_open(port):
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1)
        result = s.connect_ex(("127.0.0.1", port))
        s.close()
        return result == 0
    except Exception:
        return False


def http_get(url, timeout=2):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "anti-slacker-guardian/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
            return resp.status, body
    except Exception:
        return None, ""


def http_json(url, timeout=2):
    status, body = http_get(url, timeout=timeout)
    if status is None or not body:
        return None
    try:
        return json.loads(body)
    except Exception:
        return None


def list_listening_ports():
    """扫描本机 LISTENING TCP 端口，不依赖写死端口列表。"""
    ports = set()
    env_ports = os.environ.get("ANTISLACKER_SCAN_PORTS", "")
    for item in re.split(r"[,;\s]+", env_ports):
        if item.strip().isdigit():
            ports.add(int(item.strip()))

    if sys.platform.startswith("win"):
        try:
            proc = subprocess.run(
                ["netstat", "-ano"],
                capture_output=True,
                text=True,
                encoding="gbk",
                errors="replace",
                timeout=5,
            )
            for line in proc.stdout.splitlines():
                if "LISTENING" not in line:
                    continue
                parts = line.split()
                if len(parts) >= 2:
                    local = parts[1]
                    port_text = local.rsplit(":", 1)[-1]
                    if port_text.isdigit():
                        ports.add(int(port_text))
        except Exception:
            pass
    else:
        for cmd in (["ss", "-ltn"], ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"]):
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
                for line in proc.stdout.splitlines():
                    for token in re.findall(r":(\d+)", line):
                        if token.isdigit():
                            ports.add(int(token))
            except Exception:
                pass
    return sorted(p for p in ports if 1024 <= p <= 65535)


def find_openclaw_dir():
    candidates = []
    if os.environ.get("OPENCLAW_DIR"):
        candidates.append(os.environ["OPENCLAW_DIR"])
    candidates.extend([
        str(Path.home() / ".openclaw"),
        str(Path.cwd()),
    ])
    current = Path.cwd().resolve()
    for _ in range(8):
        candidates.append(str(current))
        if current.parent == current:
            break
        current = current.parent
    for c in candidates:
        p = Path(c)
        if (p / "node_modules" / "openclaw" / "openclaw.mjs").exists():
            return p
        if (p / "openclaw.mjs").exists():
            return p
    return None


def detect_gateway_port(openclaw_dir=None):
    """自动检测 OpenClaw Gateway：扫描监听端口并验证 /health。"""
    for port in list_listening_ports():
        status, body = http_get(f"http://127.0.0.1:{port}/health", timeout=2)
        if status == 200:
            return port
    return None


def detect_cdp_port(openclaw_dir=None):
    """自动检测 CDP：优先读配置，再扫描监听端口并验证 /json/version。"""
    config_paths = []
    if openclaw_dir:
        config_paths.append(Path(openclaw_dir) / "openclaw.json")
    config_paths.append(Path.home() / ".openclaw" / "openclaw.json")
    config_paths.append(Path.home() / ".openclaw" / "config.json")
    for cfg_path in config_paths:
        if not cfg_path.exists():
            continue
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8", errors="ignore"))
            found = _find_port_in_config(cfg, ["cdpPort", "browserPort", "chromePort", "cdp_port", "browser_port"])
            if found:
                return found
        except Exception:
            pass
    for port in list_listening_ports():
        data = http_json(f"http://127.0.0.1:{port}/json/version", timeout=2)
        if isinstance(data, dict) and "Browser" in data:
            return port
    return None


def _find_port_in_config(cfg, keys):
    if isinstance(cfg, dict):
        for key in keys:
            if key in cfg:
                val = cfg[key]
                if isinstance(val, int) and 1024 <= val <= 65535:
                    return val
        for v in cfg.values():
            found = _find_port_in_config(v, keys)
            if found:
                return found
    elif isinstance(cfg, list):
        for item in cfg:
            found = _find_port_in_config(item, keys)
            if found:
                return found
    return None


def find_control_ui(openclaw_dir=None):
    candidates = []
    if openclaw_dir:
        candidates.append(Path(openclaw_dir) / "node_modules" / "openclaw" / "dist" / "control-ui" / "index.html")
        candidates.append(Path(openclaw_dir) / "dist" / "control-ui" / "index.html")
    current = Path.cwd().resolve()
    for _ in range(8):
        candidates.append(current / "node_modules" / "openclaw" / "dist" / "control-ui" / "index.html")
        candidates.append(current / "dist" / "control-ui" / "index.html")
        if current.parent == current:
            break
        current = current.parent
    for p in candidates:
        if p.exists():
            return p.parent
    return None


def detect_status_port(openclaw_dir=None):
    env_port = os.environ.get("ANTISLACKER_STATUS_PORT")
    if env_port and env_port.isdigit():
        return int(env_port)
    control_ui = find_control_ui(openclaw_dir)
    if control_ui:
        html = (control_ui / "index.html").read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'<meta\s+name="anti-slacker-status-port"\s+content="(\d+)"', html)
        if m:
            return int(m.group(1))
    return 0


def build_restart_cmd(openclaw_dir, gateway_port=None):
    base = Path(openclaw_dir) if openclaw_dir else None
    if base and (base / "node_modules" / "openclaw" / "openclaw.mjs").exists():
        node_exe = base / "node.exe"
        node_cmd = str(node_exe) if node_exe.exists() else "node"
        port_arg = f" --port {gateway_port}" if gateway_port else ""
        return f'cd /d "{base}" && "{node_cmd}" node_modules/openclaw/openclaw.mjs gateway run{port_arg} --verbose'
    if base and (base / "openclaw.mjs").exists():
        node_exe = base / "node.exe"
        node_cmd = str(node_exe) if node_exe.exists() else "node"
        port_arg = f" --port {gateway_port}" if gateway_port else ""
        return f'cd /d "{base}" && "{node_cmd}" openclaw.mjs gateway run{port_arg} --verbose'
    port_arg = f" --port {gateway_port}" if gateway_port else ""
    return f"openclaw gateway run{port_arg} --verbose"


def find_state_file():
    p = Path.home() / ".openclaw" / "anti-slacker-state.json"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        return str(p)
    except Exception:
        return str(Path.cwd() / "anti-slacker-state.json")


def find_log_path(openclaw_dir=None):
    if os.environ.get("OPENCLAW_LOG_PATH"):
        return os.environ["OPENCLAW_LOG_PATH"]
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    candidates = []
    if openclaw_dir:
        candidates.append(Path(openclaw_dir) / "logs" / f"openclaw-{today}.log")
        candidates.append(Path(openclaw_dir) / "openclaw.log")
    candidates.append(Path(tempfile.gettempdir()) / "openclaw" / f"openclaw-{today}.log")
    candidates.append(Path.home() / "AppData" / "Local" / "Temp" / "openclaw" / f"openclaw-{today}.log")
    for p in candidates:
        if p.exists():
            return str(p)
    return str(candidates[-1])


# ── 摸鱼类型判定 ───────────────────────────────────────
def detect_slacking(log_entries, cdp_ok, api_ok):
    if not log_entries:
        return None
    now = datetime.now(TZ)
    last_entry_time = log_entries[-1].get("timestamp")
    if last_entry_time:
        idle_seconds = (now - last_entry_time).total_seconds()
        if idle_seconds > IDLE_THRESHOLD_MINUTES * 60:
            return "idle"
    if not cdp_ok:
        recent_msgs = [e.get("message", "").lower() for e in log_entries[-20:]]
        browser_errors = [
            m for m in recent_msgs
            if any(kw.lower() in m for kw in BROWSER_STUCK_KEYWORDS)
        ]
        if len(browser_errors) >= 2:
            return "browser_stuck"
    recent_errors = [e for e in log_entries[-10:] if e.get("level") in ("ERROR", "FATAL")]
    if len(recent_errors) >= ERROR_LOOP_THRESHOLD:
        error_msgs = [e.get("message", "") for e in recent_errors]
        if len(set(error_msgs)) <= 2:
            return "error_loop"
    fake_count = 0
    for e in log_entries[-10:]:
        msg = e.get("message", "")
        for pattern in FAKE_RESPONSE_PATTERNS:
            if re.search(pattern, msg, re.IGNORECASE):
                fake_count += 1
                break
    if fake_count >= 3:
        return "fake_response"
    if not api_ok:
        return "dead_loop"
    return None


# ── 数据采集 ───────────────────────────────────────────
def parse_log(log_path):
    entries = []
    if not os.path.exists(log_path):
        return entries
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except Exception:
        return entries
    for line in lines[-100:]:
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
            ts_str = data.get("time", "")
            level = data.get("_meta", {}).get("logLevelName", "INFO")
            msg = data.get("message", "")
            ts = None
            if ts_str:
                try:
                    ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=TZ)
                    ts = ts.astimezone(TZ)
                except Exception:
                    ts = datetime.now(TZ)
            entries.append({"timestamp": ts, "level": level, "message": msg})
        except Exception:
            continue
    return entries


def check_gateway_alive(port=None):
    if port:
        status, _ = http_get(f"http://127.0.0.1:{port}/health", timeout=3)
        return status == 200
    return check_api(_detected_gateway_url)


def restart_gateway(restart_cmd=None, gateway_port=None):
    cmd = restart_cmd or _detected_restart_cmd or build_restart_cmd(None, gateway_port)
    if not cmd:
        return False
    try:
        if sys.platform.startswith("win"):
            subprocess.Popen(cmd, shell=True, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            subprocess.Popen(cmd, shell=True, start_new_session=True)
        return True
    except Exception:
        return False


def check_api(gateway_url):
    if not gateway_url:
        return False
    status, _ = http_get(f"{gateway_url}/health", timeout=3)
    return status == 200


def check_cdp(cdp_url):
    if not cdp_url:
        return False
    data = http_json(cdp_url, timeout=3)
    return isinstance(data, dict) and "Browser" in data


FIX_MAP = {
    "idle": "fix_inject_message",
    "error_loop": "fix_reset_session",
    "browser_stuck": "fix_reset_browser",
    "fake_response": "fix_switch_model",
    "dead_loop": "fix_inject_message",
}


def execute_fix(slacking_type, gateway_url, cdp_url=None, state=None):
    fn_name = FIX_MAP.get(slacking_type)
    if not fn_name:
        return False
    fn = globals().get(fn_name)
    if not fn:
        return False
    try:
        if fn_name == "fix_reset_browser":
            return bool(fn(cdp_url))
        return bool(fn(gateway_url))
    except Exception:
        return False


def fix_inject_message(gateway_url):
    url = gateway_url or _detected_gateway_url
    if not url:
        return False
    payload = {
        "role": "system",
        "content": "Anti-Slacker 检测到长时间空闲，已自动注入唤醒消息。",
    }
    try:
        req = urllib.request.Request(
            f"{url}/api/message",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "anti-slacker-guardian/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5):
            return True
    except Exception:
        return False


def fix_reset_session(gateway_url):
    url = gateway_url or _detected_gateway_url
    if not url:
        return False
    try:
        req = urllib.request.Request(
            f"{url}/api/session/reset",
            headers={"User-Agent": "anti-slacker-guardian/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5):
            return True
    except Exception:
        return False


def fix_reset_browser(cdp_url=None):
    if not cdp_url:
        return False
    try:
        req = urllib.request.Request(
            cdp_url,
            headers={"User-Agent": "anti-slacker-guardian/1.0"},
            method="DELETE",
        )
        with urllib.request.urlopen(req, timeout=5):
            return True
    except Exception:
        return False


def fix_switch_model(gateway_url):
    url = gateway_url or _detected_gateway_url
    if not url:
        return False
    payload = {"model": "qwen2.5:7b"}
    try:
        req = urllib.request.Request(
            f"{url}/api/model/switch",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "anti-slacker-guardian/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5):
            return True
    except Exception:
        return False


def trigger_emotional_anchor(gateway_url, slacking_type=None):
    url = gateway_url or _detected_gateway_url
    if not url:
        return False
    payload = {"event": "anti_slacker_fix", "slacking_type": slacking_type}
    try:
        req = urllib.request.Request(
            f"{url}/api/emotional-anchor",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "anti-slacker-guardian/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5):
            return True
    except Exception:
        return False


# ── 辅助函数 ──────────────────────────────────────────
def auto_find_ui_state_path(skill_dir=None):
    candidates = []
    if skill_dir:
        candidates.append(Path(skill_dir) / "emotional-anchor-state.json")
    candidates.append(Path.home() / ".openclaw" / "emotional-anchor-state.json")
    current = Path.cwd().resolve()
    for _ in range(8):
        candidates.append(current / "emotional-anchor-state.json")
        if current.parent == current:
            break
        current = current.parent
    for p in candidates:
        if p.exists():
            return str(p)
    return None


def load_state(state_file):
    default_state = {
        "status": "normal",
        "last_scan": None,
        "last_fix": None,
        "fix_count": 0,
        "slacking_type": None,
        "emotional_vector_state": "stable",
    }
    if not state_file or not os.path.exists(state_file):
        return default_state
    try:
        with open(state_file, "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
        if isinstance(data, dict):
            default_state.update(data)
        return default_state
    except Exception:
        return default_state


def save_state(state, state_file, ui_state_file=None):
    try:
        if state_file:
            Path(state_file).parent.mkdir(parents=True, exist_ok=True)
            with open(state_file, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
        if ui_state_file:
            Path(ui_state_file).parent.mkdir(parents=True, exist_ok=True)
            ui_state = {
                "anti_slacker": {
                    "status": state.get("status"),
                    "last_scan": state.get("last_scan"),
                    "last_fix": state.get("last_fix"),
                    "fix_count": state.get("fix_count"),
                    "slacking_type": state.get("slacking_type"),
                },
                "emotional_vector_state": state.get("emotional_vector_state", "stable"),
            }
            with open(ui_state_file, "w", encoding="utf-8") as f:
                json.dump(ui_state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class StatusHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        global _live_state
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            return
        if self.path in ("/", "/status"):
            data = dict(_live_state or {})
            data["ok"] = True
            data["updated_at"] = now_iso()
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format, *args):
        pass


def start_status_server(port):
    server = HTTPServer(("127.0.0.1", port or 0), StatusHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


# ── 主循环 ─────────────────────────────────────────────
def main():
    global _detected_gateway_port, _detected_gateway_url, _detected_cdp_port
    global _detected_cdp_url, _detected_status_port, _detected_state_file
    global _detected_restart_cmd, _live_state

    parser = argparse.ArgumentParser(
        description="Anti-Slacker Guardian（自动检测 OpenClaw 端口；也可手动指定）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例:
  python scripts/guardian.py
  python scripts/guardian.py --gateway-port XXXXX
  python scripts/guardian.py --gateway-url http://localhost:XXXXX
  python scripts/guardian.py --status-port 0
""",
    )
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL)
    parser.add_argument("--log-path", type=str, default=None)
    parser.add_argument("--gateway-url", type=str, default=None)
    parser.add_argument("--gateway-port", type=int, default=None)
    parser.add_argument("--cdp-url", type=str, default=None)
    parser.add_argument("--cdp-port", type=int, default=None)
    parser.add_argument("--state-file", type=str, default=None)
    parser.add_argument("--ui-state-file", type=str, default=None)
    parser.add_argument("--restart-cmd", type=str, default=None)
    parser.add_argument("--status-port", type=int, default=None, help="Guardian 状态 API 端口；0 表示自动分配")
    parser.add_argument("--once", action="store_true", help="只执行一次扫描")
    args = parser.parse_args()

    detected_dir = find_openclaw_dir()
    print(f"[guardian] OpenClaw 目录: {detected_dir or '未检测到，将使用当前环境/PATH'}")

    if args.gateway_url:
        _detected_gateway_url = args.gateway_url
        _detected_gateway_port = parse_port_from_url(args.gateway_url)
        print(f"[guardian] Gateway URL（命令行指定）: {_detected_gateway_url}")
    elif args.gateway_port:
        _detected_gateway_port = args.gateway_port
        _detected_gateway_url = f"http://127.0.0.1:{args.gateway_port}"
        print(f"[guardian] Gateway 端口（命令行指定）: {_detected_gateway_port}")
    else:
        _detected_gateway_port = detect_gateway_port(detected_dir)
        _detected_gateway_url = f"http://127.0.0.1:{_detected_gateway_port}" if _detected_gateway_port else None
        if _detected_gateway_port:
            print(f"[guardian] Gateway 端口（自动检测）: {_detected_gateway_port}")

    if not _detected_gateway_url:
        print("[guardian] 未能自动检测 Gateway 端口。请使用 --gateway-port 或 --gateway-url 指定。", file=sys.stderr)
        sys.exit(2)

    if args.cdp_url:
        _detected_cdp_url = args.cdp_url
        _detected_cdp_port = parse_port_from_url(args.cdp_url)
        print(f"[guardian] CDP URL（命令行指定）: {_detected_cdp_url}")
    elif args.cdp_port:
        _detected_cdp_port = args.cdp_port
        _detected_cdp_url = f"http://127.0.0.1:{args.cdp_port}/json/version"
        print(f"[guardian] CDP 端口（命令行指定）: {_detected_cdp_port}")
    else:
        _detected_cdp_port = detect_cdp_port(detected_dir)
        _detected_cdp_url = f"http://127.0.0.1:{_detected_cdp_port}/json/version" if _detected_cdp_port else None
        if _detected_cdp_port:
            print(f"[guardian] CDP 端口（自动检测）: {_detected_cdp_port}")
        else:
            print("[guardian] CDP 未自动检测到；浏览器卡死检测将降级为日志判断")

    if args.status_port is not None:
        _detected_status_port = args.status_port
        print(f"[guardian] 状态 API 端口（命令行指定）: {_detected_status_port}")
    else:
        _detected_status_port = detect_status_port(detected_dir)
        print(f"[guardian] 状态 API 端口（自动检测/分配）: {_detected_status_port}")

    _detected_state_file = args.state_file or find_state_file()
    _detected_restart_cmd = args.restart_cmd or build_restart_cmd(detected_dir, _detected_gateway_port)
    ui_state_file = args.ui_state_file or auto_find_ui_state_path()
    log_path = args.log_path or find_log_path(detected_dir)

    status_server, actual_status_port = start_status_server(_detected_status_port)
    _detected_status_port = actual_status_port
    _live_state = {
        "status": "normal",
        "last_scan": None,
        "last_fix": None,
        "fix_count": 0,
        "slacking_type": None,
        "emotional_vector_state": "stable",
        "detected_gateway_url": _detected_gateway_url,
        "detected_cdp_url": _detected_cdp_url,
        "status_api_url": f"http://127.0.0.1:{actual_status_port}/status",
    }
    save_state(_live_state, _detected_state_file, ui_state_file)
    print(f"[guardian] 状态 API: http://127.0.0.1:{actual_status_port}/status")
    print(f"[guardian] 日志文件: {log_path}")

    while True:
        try:
            api_ok = check_api(_detected_gateway_url)
            cdp_ok = check_cdp(_detected_cdp_url) if _detected_cdp_url else False
            log_entries = parse_log(log_path)
            slacking_type = detect_slacking(log_entries, cdp_ok, api_ok)
            state = load_state(_detected_state_file)
            state["last_scan"] = now_iso()
            state["detected_gateway_url"] = _detected_gateway_url
            state["detected_cdp_url"] = _detected_cdp_url
            state["status_api_url"] = f"http://127.0.0.1:{actual_status_port}/status"

            if slacking_type:
                print(f"[guardian] 检测到摸鱼: {slacking_type}")
                state["status"] = "healing"
                state["slacking_type"] = slacking_type
                state["fix_count"] = state.get("fix_count", 0) + 1
                _live_state = state
                save_state(state, _detected_state_file, ui_state_file)

                ok = execute_fix(slacking_type, _detected_gateway_url, _detected_cdp_url, state)
                if ok:
                    print(f"[guardian] 修复成功: {slacking_type}")
                    state["status"] = "recovering"
                    state["last_fix"] = now_iso()
                    state["fix_count"] = 0
                else:
                    print(f"[guardian] 修复失败 ({state['fix_count']}/{MAX_RETRY})")
                    if state["fix_count"] >= MAX_RETRY:
                        print("[guardian] 连续修复失败，执行 Gateway 重启")
                        state["status"] = "restarting"
                        _live_state = state
                        save_state(state, _detected_state_file, ui_state_file)
                        restart_gateway(_detected_restart_cmd, _detected_gateway_port)
                        state["status"] = "recovering"
                        state["last_fix"] = now_iso()
                        state["fix_count"] = 0
            else:
                if state.get("status") != "normal":
                    print(f"[guardian] 状态恢复: {state.get('status')} → normal")
                state["status"] = "normal"
                state["slacking_type"] = None
                state["fix_count"] = max(0, state.get("fix_count", 0) - 1)

            _live_state = state
            save_state(state, _detected_state_file, ui_state_file)

            if args.once:
                break

            time.sleep(args.interval)
        except KeyboardInterrupt:
            print("[guardian] 停止守护进程")
            break
        except Exception as e:
            print(f"[guardian] 扫描异常: {e}", file=sys.stderr)
            time.sleep(min(args.interval, 10))

    status_server.shutdown()


def _run_main():
    """入口函数，捕获所有异常并记录"""
    import traceback
    log_path = os.path.join(tempfile.gettempdir(), "anti-slacker-crash.log")
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        msg = f"[{now_iso()}] CRASH: {e}\n" + traceback.format_exc() + "\n"
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(msg)
        except Exception:
            pass
        print(msg, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    _run_main()
