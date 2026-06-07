#!/usr/bin/env python3
"""
AntiSlacker Dashboard 安装/恢复脚本

功能:
  1. 自动搜索 OpenClaw control-ui 目录
  2. 复制 dashboard-inject.js 到 control-ui/
  3. 在 index.html 中注入 <script src="dashboard-inject.js">
  4. 在 index.html <head> 中注入 <meta name="anti-slacker-status-port"> 标签
  5. 所有端口自动检测/分配，不写死任何真实端口
"""

import argparse
import os
import re
import shutil
import socket
import sys
import subprocess
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
INJECT_JS = SKILL_DIR / "scripts" / "dashboard-inject.js"
AS_MARKER_RE = re.compile(r'<!-- AntiSlacker[\s\S]*?</script>', re.MULTILINE)
AS_META_RE = re.compile(r'<meta\s+name="anti-slacker-status-port"[^>]*>')


def parse_args():
    parser = argparse.ArgumentParser(
        description="AntiSlacker Dashboard 安装/恢复脚本",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例:
  python install.py
  python install.py --force
  python install.py --path <control-ui 目录>
  python install.py --status-port 0
""",
    )
    parser.add_argument("--force", action="store_true", help="强制重新注入 Dashboard 脚本")
    parser.add_argument("--path", dest="manual_path", help="手动指定 OpenClaw control-ui 目录或 index.html")
    parser.add_argument("--status-port", type=int, dest="status_port", help="指定 Guardian 状态 API 端口；0 表示自动分配")
    return parser.parse_args()


def list_listening_ports():
    ports = set()
    env_ports = os.environ.get("ANTISLACKER_SCAN_PORTS", "")
    for item in re.split(r"[,;\s]+", env_ports):
        if item.strip().isdigit():
            ports.add(int(item.strip()))
    if sys.platform.startswith("win"):
        try:
            proc = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, encoding="gbk", errors="replace", timeout=5)
            for line in proc.stdout.splitlines():
                if "LISTENING" not in line:
                    continue
                parts = line.split()
                if len(parts) >= 2:
                    port_text = parts[1].rsplit(":", 1)[-1]
                    if port_text.isdigit():
                        ports.add(int(port_text))
        except Exception:
            pass
    else:
        for cmd in (["ss", "-ltn"], ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"]):
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
                for token in re.findall(r":(\d+)", proc.stdout):
                    if token.isdigit():
                        ports.add(int(token))
            except Exception:
                pass
    return sorted(p for p in ports if 1024 <= p <= 65535)


def http_get(url, timeout=2):
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "anti-slacker-install/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return None, ""


def detect_gateway_port():
    for port in list_listening_ports():
        status, _ = http_get(f"http://127.0.0.1:{port}/health", timeout=2)
        if status == 200:
            return port
    return None


def choose_free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def find_openclaw_control_ui(manual_path=None):
    if manual_path:
        p = Path(manual_path).expanduser()
        if p.is_dir():
            candidate = p / "index.html"
            if candidate.exists():
                return p
        if p.is_file() and p.name == "index.html":
            return p.parent
        print(f"\n[错误] 手动指定的路径无效: {manual_path}")
        sys.exit(1)

    current = SKILL_DIR.resolve()
    for _ in range(8):
        candidate = current / "node_modules" / "openclaw" / "dist" / "control-ui" / "index.html"
        if candidate.exists():
            return candidate.parent
        if (current / "dist" / "control-ui" / "index.html").exists():
            return current / "dist" / "control-ui"
        if current.parent == current:
            break
        current = current.parent

    for rel in ["../openclaw", "../../openclaw", "node_modules/openclaw"]:
        candidate = SKILL_DIR / rel / "dist" / "control-ui" / "index.html"
        if candidate.exists():
            return candidate.parent
    return None


def inject_dashboard(control_ui_dir, status_port, force=False):
    html_path = control_ui_dir / "index.html"
    js_dest = control_ui_dir / "dashboard-inject.js"

    need_copy = force or not js_dest.exists()
    if not need_copy:
        try:
            need_copy = INJECT_JS.read_bytes() != js_dest.read_bytes()
        except Exception:
            need_copy = True
    if need_copy:
        shutil.copy2(INJECT_JS, js_dest)
        js_action = "已更新" if js_dest.exists() else "已复制"
    else:
        js_action = "已是最新"

    try:
        html = html_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ("失败", f"index.html 不存在: {html_path}")

    meta_tag = f'<meta name="anti-slacker-status-port" content="{status_port}">'
    if AS_META_RE.search(html):
        html = AS_META_RE.sub(meta_tag, html)
        meta_action = "已更新 meta 标签"
    elif "</head>" in html:
        html = html.replace("</head>", f"    {meta_tag}\n</head>")
        meta_action = "已注入 meta 标签"
    else:
        meta_action = "未找到 </head>，跳过 meta 注入"

    script_tag = (
        '\n    <!-- AntiSlacker Dashboard — 由 install.py 自动注入，请勿手动修改 -->\n'
        '    <script src="dashboard-inject.js"></script>\n'
    )
    if AS_MARKER_RE.search(html):
        if force:
            html = AS_MARKER_RE.sub(script_tag.strip(), html)
            html_action = "已强制替换 script"
        else:
            html_action = "script 已存在，跳过"
    elif "</body>" in html:
        html = html.replace("</body>", script_tag + "</body>")
        html_action = "已注入 script"
    else:
        html += "\n" + script_tag
        html_action = "已追加 script（未找到 </body>）"

    if html_action != "script 已存在，跳过" or meta_action.startswith("已"):
        html_path.write_text(html, encoding="utf-8")

    return ("成功", f"JS {js_action} | {meta_action} | status-port={status_port}")


def main():
    args = parse_args()
    status_port = args.status_port if args.status_port is not None else choose_free_port()
    gw_port = detect_gateway_port()

    print("=" * 56)
    print("  AntiSlacker Dashboard 安装/恢复")
    print("=" * 56)

    if not INJECT_JS.exists():
        print(f"\n[错误] 找不到 dashboard-inject.js: {INJECT_JS}")
        sys.exit(1)

    control_ui = find_openclaw_control_ui(args.manual_path)
    if not control_ui:
        print("\n[错误] 找不到 openclaw control-ui 目录")
        print("  请确认 openclaw 已安装")
        print(f"  技能目录: {SKILL_DIR}")
        print("  提示: 可用 --path 手动指定 control-ui 目录")
        sys.exit(1)

    print(f"\n  技能目录:    {SKILL_DIR}")
    print(f"  Control UI:   {control_ui}")
    print(f"  JS 源文件:    {INJECT_JS.name} ({INJECT_JS.stat().st_size} bytes)")
    print(f"  Gateway 端口: {gw_port if gw_port else '自动检测（可选）'}")
    print(f"  状态 API 端口: {status_port}")
    if args.force:
        print("  模式:         强制重新注入 (--force)")

    action, detail = inject_dashboard(control_ui, status_port, force=args.force)
    print(f"\n  [{action}] {detail}")

    js_dest = control_ui / "dashboard-inject.js"
    html_path = control_ui / "index.html"
    html_text = html_path.read_text(encoding="utf-8")
    checks = [
        ("JS 文件", js_dest.exists()),
        ("HTML 注入", "AntiSlacker" in html_text),
        ("Meta 标签", "anti-slacker-status-port" in html_text),
    ]
    print("\n  验证:")
    all_ok = True
    for name, ok in checks:
        status = "✓" if ok else "✗"
        print(f"    {status} {name}")
        all_ok = all_ok and ok
    if not all_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
