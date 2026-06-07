#!/usr/bin/env python3
"""
OpenClaw Session Cache Proxy
─────────────────────────────
监听 sessions.json 变化 → 写入 SQLite 索引 → 提供毫秒级查询 API

用法:
  python cache_proxy.py --port XXXXX --watch-interval 5

Dashboard 查询:
  GET http://127.0.0.1:XXXXX/sessions          → 全部会话列表
  GET http://127.0.0.1:XXXXX/sessions?q=xxx    → 搜索
  GET http://127.0.0.1:XXXXX/sessions/recent   → 最近20个
  GET http://127.0.0.1:XXXXX/health            → 健康检查
"""

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

TZ = timezone.utc
DEFAULT_DB_PATH = str(Path.home() / ".openclaw" / "sessions_cache.db")
DEFAULT_SESSIONS_PATH = str(Path.home() / ".openclaw" / "agents" / "main" / "sessions" / "sessions.json")
DEFAULT_PORT = 0  # 0 表示由操作系统自动分配空闲端口
DEFAULT_WATCH_INTERVAL = 5  # 秒

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_key TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    started_at INTEGER,
    last_interaction_at INTEGER,
    status TEXT DEFAULT 'unknown',
    chat_type TEXT DEFAULT 'direct',
    model TEXT,
    model_provider TEXT,
    total_tokens INTEGER DEFAULT 0,
    compaction_count INTEGER DEFAULT 0,
    session_file TEXT,
    channel TEXT DEFAULT 'webchat',
    title TEXT,
    last_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);
CREATE INDEX IF NOT EXISTS idx_sessions_title ON sessions(title);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

# ── SQLite 操作 ────────────────────────────────────────


def init_db(db_path):
    """初始化数据库"""
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def sync_sessions(conn, sessions_path):
    """增量同步 sessions.json → SQLite"""
    if not os.path.exists(sessions_path):
        return 0

    with open(sessions_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    count = 0
    cursor = conn.cursor()

    # 批量 UPSERT
    rows = []
    for key, entry in data.items():
        rows.append((
            key,
            entry.get("sessionId", ""),
            entry.get("updatedAt", 0),
            entry.get("startedAt") or entry.get("sessionStartedAt", 0),
            entry.get("lastInteractionAt", 0),
            entry.get("status", "unknown"),
            entry.get("chatType", "direct"),
            entry.get("model", ""),
            entry.get("modelProvider", ""),
            entry.get("totalTokens", 0),
            entry.get("compactionCount", 0),
            entry.get("sessionFile", ""),
            entry.get("lastChannel", "webchat"),
        ))

    cursor.executemany("""
        INSERT OR REPLACE INTO sessions
            (session_key, session_id, updated_at, started_at, last_interaction_at,
             status, chat_type, model, model_provider, total_tokens,
             compaction_count, session_file, channel)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, rows)

    count = len(rows)
    conn.commit()

    # 记录同步时间
    now = datetime.now(TZ).isoformat()
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('last_sync', ?)", (now,))
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('session_count', ?)", (str(count),))
    conn.commit()

    return count


def query_sessions(conn, search=None, limit=100, offset=0, status=None):
    """查询会话列表"""
    cursor = conn.cursor()
    where = []
    params = []

    if search:
        where.append("(title LIKE ? OR session_key LIKE ?)")
        params.extend([f"%{search}%", f"%{search}%"])

    if status:
        where.append("status = ?")
        params.append(status)

    where_clause = "WHERE " + " AND ".join(where) if where else ""
    sql = f"""
        SELECT session_key, session_id, updated_at, started_at, last_interaction_at,
               status, chat_type, model, total_tokens, compaction_count, channel, title
        FROM sessions
        {where_clause}
        ORDER BY updated_at DESC
        LIMIT ? OFFSET ?
    """
    params.extend([limit, offset])

    cursor.execute(sql, params)
    columns = [col[0] for col in cursor.description]
    results = []
    for row in cursor.fetchall():
        entry = dict(zip(columns, row))
        # 格式化时间戳
        for ts_field in ("updated_at", "started_at", "last_interaction_at"):
            if entry.get(ts_field):
                entry[ts_field + "_iso"] = datetime.fromtimestamp(
                    entry[ts_field] / 1000, tz=TZ
                ).isoformat()
        results.append(entry)

    return results


def get_recent_sessions(conn, limit=20):
    """获取最近活跃的会话"""
    return query_sessions(conn, limit=limit)


def get_session_count(conn):
    """获取会话总数"""
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM sessions")
    return cursor.fetchone()[0]


# ── 文件监听 ────────────────────────────────────────────


def watch_sessions(db_path, sessions_path, interval):
    """后台线程：监听 sessions.json 变化，自动同步"""
    last_mtime = 0
    while True:
        try:
            current_mtime = os.path.getmtime(sessions_path)
            if current_mtime != last_mtime:
                conn = sqlite3.connect(db_path)
                count = sync_sessions(conn, sessions_path)
                conn.close()
                last_mtime = current_mtime
                print(f"[cache-proxy] 同步完成: {count} 个会话")
        except Exception as e:
            print(f"[cache-proxy] 同步失败: {e}")
        time.sleep(interval)


# ── HTTP API ────────────────────────────────────────────


class CacheProxyHandler(BaseHTTPRequestHandler):
    db_path = None

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self._cors()
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        params = parse_qs(parsed.query)

        if path == "/health":
            return self._json({"ok": True, "service": "openclaw-session-cache"})

        conn = sqlite3.connect(self.db_path)
        try:
            if path == "/sessions":
                search = params.get("q", [None])[0]
                status = params.get("status", [None])[0]
                limit = int(params.get("limit", [100])[0])
                offset = int(params.get("offset", [0])[0])
                results = query_sessions(conn, search=search, limit=limit, offset=offset, status=status)
                total = get_session_count(conn)
                return self._json({"sessions": results, "total": total, "limit": limit, "offset": offset})

            elif path == "/sessions/recent":
                limit = int(params.get("limit", [20])[0])
                results = get_recent_sessions(conn, limit)
                return self._json({"sessions": results, "limit": limit})

            elif path == "/sessions/count":
                total = get_session_count(conn)
                return self._json({"total": total})

            elif path == "/stats":
                cursor = conn.cursor()
                cursor.execute("SELECT status, COUNT(*) FROM sessions GROUP BY status")
                by_status = {row[0]: row[1] for row in cursor.fetchall()}
                cursor.execute("SELECT value FROM meta WHERE key='last_sync'")
                last_sync_row = cursor.fetchone()
                return self._json({
                    "total": get_session_count(conn),
                    "by_status": by_status,
                    "last_sync": last_sync_row[0] if last_sync_row else None,
                })

            else:
                return self._json({"error": "not found"}, 404)
        finally:
            conn.close()

    def log_message(self, format, *args):
        pass  # 静默


def main():
    parser = argparse.ArgumentParser(description="OpenClaw Session Cache Proxy")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--db-path", type=str, default=DEFAULT_DB_PATH)
    parser.add_argument("--sessions-path", type=str, default=DEFAULT_SESSIONS_PATH)
    parser.add_argument("--watch-interval", type=int, default=DEFAULT_WATCH_INTERVAL)
    parser.add_argument("--sync-once", action="store_true", help="仅同步一次后退出")
    args = parser.parse_args()

    print(f"[cache-proxy] 启动 OpenClaw 对话缓存代理")
    print(f"[cache-proxy] 端口: {args.port}")
    print(f"[cache-proxy] 数据库: {args.db_path}")
    print(f"[cache-proxy] 会话文件: {args.sessions_path}")
    print(f"[cache-proxy] 监听间隔: {args.watch_interval}s")

    # 初始化数据库
    conn = init_db(args.db_path)
    count = sync_sessions(conn, args.sessions_path)
    conn.close()
    print(f"[cache-proxy] 初始同步: {count} 个会话")

    if args.sync_once:
        return

    # 启动文件监听线程
    watcher = threading.Thread(
        target=watch_sessions,
        args=(args.db_path, args.sessions_path, args.watch_interval),
        daemon=True,
    )
    watcher.start()

    # 启动 HTTP 服务器
    CacheProxyHandler.db_path = args.db_path
    server = HTTPServer(("127.0.0.1", args.port or 0), CacheProxyHandler)
    actual_port = server.server_address[1]
    print(f"[cache-proxy] API: http://127.0.0.1:{actual_port}/sessions/recent")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[cache-proxy] 关闭")
        server.shutdown()


if __name__ == "__main__":
    main()
