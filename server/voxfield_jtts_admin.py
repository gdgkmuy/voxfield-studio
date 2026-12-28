#!/usr/bin/env python3
"""SQLite-backed admin, user, API-key and usage management for voxfield-jtts.

This module is intentionally standard-library only. It is mounted by the
existing API service and serves a same-origin /admin web console.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlparse

SESSION_TTL_SEC = 12 * 3600
PBKDF2_ITERATIONS = 200_000
MAX_JSON_BYTES = 64 * 1024


def now_ts() -> int:
    return int(time.time())


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    )
    return salt, digest.hex()


def verify_password(password: str, salt: str, expected_hash: str) -> bool:
    _, digest = hash_password(password, salt)
    return hmac.compare_digest(digest, expected_hash)


class QuotaError(Exception):
    pass


class AdminManager:
    def __init__(self, db_path: str | Path, token_file: str | Path, admin_password_file: str | Path):
        self.db_path = Path(db_path)
        self.token_file = Path(token_file)
        self.admin_password_file = Path(admin_password_file)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.admin_password_file.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._init_db()
        self._bootstrap_admin()
        self._migrate_legacy_token()

    def _init_db(self) -> None:
        with self._lock, self.conn:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS admins (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    last_login_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    char_quota INTEGER NOT NULL DEFAULT -1,
                    request_quota INTEGER NOT NULL DEFAULT -1,
                    used_chars INTEGER NOT NULL DEFAULT 0,
                    used_requests INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS api_keys (
                    id INTEGER PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    key_prefix TEXT NOT NULL,
                    key_hash TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at INTEGER NOT NULL,
                    last_used_at INTEGER,
                    last_ip TEXT,
                    revoked_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS admin_sessions (
                    id INTEGER PRIMARY KEY,
                    token_hash TEXT NOT NULL UNIQUE,
                    admin_id INTEGER NOT NULL,
                    csrf_token TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    ip TEXT NOT NULL DEFAULT '',
                    user_agent TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS usage_events (
                    id INTEGER PRIMARY KEY,
                    user_id INTEGER,
                    key_id INTEGER,
                    key_name TEXT NOT NULL DEFAULT '',
                    job_id TEXT NOT NULL DEFAULT '',
                    chars INTEGER NOT NULL DEFAULT 0,
                    audio_bytes INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'queued',
                    error TEXT NOT NULL DEFAULT '',
                    ip TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    completed_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_api_keys_hash ON api_keys(key_hash);
                CREATE INDEX IF NOT EXISTS idx_usage_created ON usage_events(created_at);
                CREATE INDEX IF NOT EXISTS idx_usage_user ON usage_events(user_id);
                """
            )
        try:
            self.db_path.chmod(0o600)
        except OSError:
            pass

    def _bootstrap_admin(self) -> None:
        username = os.getenv("VOXFIELD_JTTS_ADMIN_USER", "admin").strip() or "admin"
        password = os.getenv("VOXFIELD_JTTS_ADMIN_PASSWORD", "").strip()
        if not password:
            if self.admin_password_file.exists():
                password = self.admin_password_file.read_text(encoding="utf-8").strip()
            else:
                password = secrets.token_urlsafe(18)
                self.admin_password_file.write_text(password + "\n", encoding="utf-8")
                self.admin_password_file.chmod(0o600)
        with self._lock, self.conn:
            row = self.conn.execute("SELECT id FROM admins WHERE username=?", (username,)).fetchone()
            if row is None:
                salt, password_hash = hash_password(password)
                self.conn.execute(
                    "INSERT INTO admins(username,salt,password_hash,created_at) VALUES(?,?,?,?)",
                    (username, salt, password_hash, now_ts()),
                )

    def _migrate_legacy_token(self) -> None:
        if not self.token_file.exists():
            return
        token = self.token_file.read_text(encoding="utf-8").strip()
        if len(token) < 32:
            return
        key_hash = sha256_text(token)
        with self._lock, self.conn:
            exists = self.conn.execute("SELECT id FROM api_keys WHERE key_hash=?", (key_hash,)).fetchone()
            if exists:
                return
            user = self.conn.execute("SELECT id FROM users WHERE username='github-pages'").fetchone()
            if user is None:
                cur = self.conn.execute(
                    """INSERT INTO users(username,display_name,status,char_quota,request_quota,note,created_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    ("github-pages", "GitHub Pages 内置页面", "active", -1, -1, "由旧版静态令牌自动迁移", now_ts()),
                )
                user_id = cur.lastrowid
            else:
                user_id = user["id"]
            self.conn.execute(
                """INSERT INTO api_keys(user_id,name,key_prefix,key_hash,status,created_at)
                   VALUES(?,?,?,?,?,?)""",
                (user_id, "legacy-server-token", token[:12], key_hash, "active", now_ts()),
            )

    # ---------- API keys and usage ----------

    def authenticate_api_key(self, authorization: str | None, ip: str = "") -> dict | None:
        if not authorization or not authorization.startswith("Bearer "):
            return None
        token = authorization[7:].strip()
        if not token:
            return None
        key_hash = sha256_text(token)
        with self._lock:
            row = self.conn.execute(
                """
                SELECT k.id AS key_id, k.user_id, k.name AS key_name, k.status AS key_status,
                       k.last_used_at, k.last_ip,
                       u.username, u.display_name, u.status AS user_status,
                       u.char_quota, u.request_quota, u.used_chars, u.used_requests
                FROM api_keys k JOIN users u ON u.id=k.user_id
                WHERE k.key_hash=?
                """,
                (key_hash,),
            ).fetchone()
            if row is None or row["key_status"] != "active" or row["user_status"] != "active":
                return None
            stamp = now_ts()
            if not row["last_used_at"] or stamp - int(row["last_used_at"]) > 60:
                self.conn.execute(
                    "UPDATE api_keys SET last_used_at=?, last_ip=? WHERE id=?",
                    (stamp, ip[:64], row["key_id"]),
                )
                self.conn.commit()
            return dict(row)

    def reserve_usage(self, ctx: dict, chars: int, ip: str) -> int:
        chars = max(0, int(chars))
        with self._lock, self.conn:
            user = self.conn.execute("SELECT * FROM users WHERE id=?", (ctx["user_id"],)).fetchone()
            if user is None or user["status"] != "active":
                raise PermissionError("用户已停用")
            if user["request_quota"] >= 0 and user["used_requests"] >= user["request_quota"]:
                raise QuotaError("调用次数已达到配额上限")
            if user["char_quota"] >= 0 and user["used_chars"] + chars > user["char_quota"]:
                raise QuotaError("字数配额不足，请联系管理员调整")
            self.conn.execute(
                "UPDATE users SET used_requests=used_requests+1, used_chars=used_chars+? WHERE id=?",
                (chars, user["id"]),
            )
            cur = self.conn.execute(
                """INSERT INTO usage_events(user_id,key_id,key_name,chars,status,ip,created_at)
                   VALUES(?,?,?,?,'queued',?,?)""",
                (user["id"], ctx.get("key_id"), ctx.get("key_name", ""), chars, ip, now_ts()),
            )
            return int(cur.lastrowid)

    def attach_job(self, usage_id: int, job_id: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("UPDATE usage_events SET job_id=? WHERE id=?", (job_id, usage_id))

    def finish_usage(self, usage_id: int, audio_bytes: int, status: str, error: str = "") -> None:
        with self._lock, self.conn:
            self.conn.execute(
                """UPDATE usage_events SET audio_bytes=?, status=?, error=?, completed_at=? WHERE id=?""",
                (max(0, int(audio_bytes)), status, error[:500], now_ts(), usage_id),
            )

    def refund_usage(self, usage_id: int) -> None:
        with self._lock, self.conn:
            row = self.conn.execute("SELECT user_id,chars FROM usage_events WHERE id=?", (usage_id,)).fetchone()
            if row is None:
                return
            self.conn.execute(
                """UPDATE users SET used_requests=MAX(0,used_requests-1),
                   used_chars=MAX(0,used_chars-?) WHERE id=?""",
                (row["chars"], row["user_id"]),
            )
            self.conn.execute("UPDATE usage_events SET status='rejected', completed_at=? WHERE id=?", (now_ts(), usage_id))

    # ---------- Admin data ----------

    def stats(self) -> dict:
        with self._lock:
            def one(sql: str, params=()):
                return self.conn.execute(sql, params).fetchone()[0]
            today = "date('now','localtime')"
            return {
                "users_total": one("SELECT COUNT(*) FROM users"),
                "users_active": one("SELECT COUNT(*) FROM users WHERE status='active'"),
                "keys_total": one("SELECT COUNT(*) FROM api_keys"),
                "keys_active": one("SELECT COUNT(*) FROM api_keys WHERE status='active'"),
                "requests_total": one("SELECT COUNT(*) FROM usage_events WHERE status!='rejected'"),
                "chars_total": one("SELECT COALESCE(SUM(chars),0) FROM usage_events WHERE status!='rejected'"),
                "audio_bytes_total": one("SELECT COALESCE(SUM(audio_bytes),0) FROM usage_events"),
                "requests_today": one(f"SELECT COUNT(*) FROM usage_events WHERE status!='rejected' AND date(created_at,'unixepoch','localtime')={today}"),
                "chars_today": one(f"SELECT COALESCE(SUM(chars),0) FROM usage_events WHERE status!='rejected' AND date(created_at,'unixepoch','localtime')={today}"),
                "audio_bytes_today": one(f"SELECT COALESCE(SUM(audio_bytes),0) FROM usage_events WHERE date(created_at,'unixepoch','localtime')={today}"),
            }

    def list_users(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                """SELECT u.*, (SELECT COUNT(*) FROM api_keys k WHERE k.user_id=u.id) AS key_count
                   FROM users u ORDER BY u.id DESC"""
            ).fetchall()
            return [dict(r) for r in rows]

    def create_user(self, data: dict) -> dict:
        username = str(data.get("username", "")).strip()
        display_name = str(data.get("display_name", "")).strip()[:64]
        note = str(data.get("note", "")).strip()[:200]
        if not (3 <= len(username) <= 32) or not all(c.isalnum() or c in "_.-" for c in username):
            raise ValueError("用户名需为 3–32 位字母、数字、下划线、点或连字符")
        char_quota = int(data.get("char_quota", -1))
        request_quota = int(data.get("request_quota", -1))
        if char_quota < -1 or request_quota < -1:
            raise ValueError("配额只能是 -1（不限）或非负整数")
        with self._lock, self.conn:
            try:
                cur = self.conn.execute(
                    """INSERT INTO users(username,display_name,status,char_quota,request_quota,note,created_at)
                       VALUES(?,?, 'active', ?,?,?,?)""",
                    (username, display_name, char_quota, request_quota, note, now_ts()),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("用户名已存在") from exc
            return {"id": cur.lastrowid}

    def update_user(self, user_id: int, data: dict) -> None:
        user = self._get_user(user_id)
        display_name = str(data.get("display_name", user["display_name"])).strip()[:64]
        note = str(data.get("note", user["note"])).strip()[:200]
        status = str(data.get("status", user["status"])).strip()
        if status not in {"active", "disabled", "deleted"}:
            raise ValueError("用户状态无效")
        char_quota = int(data.get("char_quota", user["char_quota"]))
        request_quota = int(data.get("request_quota", user["request_quota"]))
        if char_quota < -1 or request_quota < -1:
            raise ValueError("配额只能是 -1（不限）或非负整数")
        with self._lock, self.conn:
            self.conn.execute(
                """UPDATE users SET display_name=?,status=?,char_quota=?,request_quota=?,note=? WHERE id=?""",
                (display_name, status, char_quota, request_quota, note, user_id),
            )
            if status in {"disabled", "deleted"}:
                self.conn.execute(
                    "UPDATE api_keys SET status='revoked',revoked_at=? WHERE user_id=? AND status='active'",
                    (now_ts(), user_id),
                )

    def delete_user(self, user_id: int) -> None:
        self.update_user(user_id, {"status": "deleted"})

    def _get_user(self, user_id: int) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise ValueError("用户不存在")
        return row

    def list_keys(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                """SELECT k.*, u.username, u.display_name FROM api_keys k
                   JOIN users u ON u.id=k.user_id ORDER BY k.id DESC"""
            ).fetchall()
            return [dict(r) for r in rows]

    def create_key(self, data: dict) -> dict:
        user_id = int(data.get("user_id", 0))
        name = str(data.get("name", "")).strip()[:64] or "API Key"
        with self._lock:
            user = self.conn.execute("SELECT id,status FROM users WHERE id=?", (user_id,)).fetchone()
            if user is None:
                raise ValueError("用户不存在")
            if user["status"] != "active":
                raise ValueError("用户已停用，不能创建密钥")
            raw_key = "vj_" + secrets.token_urlsafe(32)
            key_hash = sha256_text(raw_key)
            prefix = raw_key[:14]
            with self.conn:
                cur = self.conn.execute(
                    """INSERT INTO api_keys(user_id,name,key_prefix,key_hash,status,created_at)
                       VALUES(?,?,?,?,'active',?)""",
                    (user_id, name, prefix, key_hash, now_ts()),
                )
            return {"id": cur.lastrowid, "key": raw_key, "prefix": prefix}

    def set_key_status(self, key_id: int, status: str) -> None:
        if status not in {"active", "revoked"}:
            raise ValueError("密钥状态无效")
        with self._lock, self.conn:
            self.conn.execute(
                "UPDATE api_keys SET status=?, revoked_at=? WHERE id=?",
                (status, now_ts() if status == "revoked" else None, key_id),
            )

    def delete_key(self, key_id: int) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM api_keys WHERE id=?", (key_id,))

    def list_usage(self, limit: int = 100) -> list[dict]:
        limit = max(1, min(500, int(limit)))
        with self._lock:
            rows = self.conn.execute(
                """SELECT e.*, u.username FROM usage_events e
                   LEFT JOIN users u ON u.id=e.user_id
                   ORDER BY e.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ---------- Admin sessions ----------

    def login(self, username: str, password: str, ip: str, user_agent: str) -> tuple[str, str]:
        with self._lock:
            admin = self.conn.execute("SELECT * FROM admins WHERE username=?", (username.strip(),)).fetchone()
            if admin is None or not verify_password(password, admin["salt"], admin["password_hash"]):
                raise PermissionError("用户名或密码错误")
            session_token = secrets.token_urlsafe(32)
            csrf_token = secrets.token_urlsafe(24)
            stamp = now_ts()
            with self.conn:
                self.conn.execute(
                    """INSERT INTO admin_sessions(token_hash,admin_id,csrf_token,created_at,expires_at,ip,user_agent)
                       VALUES(?,?,?,?,?,?,?)""",
                    (sha256_text(session_token), admin["id"], csrf_token, stamp, stamp + SESSION_TTL_SEC, ip, user_agent[:300]),
                )
                self.conn.execute("UPDATE admins SET last_login_at=? WHERE id=?", (stamp, admin["id"]))
            return session_token, csrf_token

    def session_from_handler(self, handler) -> dict | None:
        cookie = SimpleCookie()
        try:
            cookie.load(handler.headers.get("Cookie", ""))
        except Exception:
            return None
        morsel = cookie.get("vj_admin_session")
        if not morsel:
            return None
        token_hash = sha256_text(morsel.value)
        with self._lock:
            row = self.conn.execute(
                """SELECT s.*, a.username FROM admin_sessions s JOIN admins a ON a.id=s.admin_id
                   WHERE s.token_hash=?""",
                (token_hash,),
            ).fetchone()
            if row is None or row["expires_at"] < now_ts():
                return None
            return dict(row)

    def logout(self, handler) -> None:
        cookie = SimpleCookie()
        try:
            cookie.load(handler.headers.get("Cookie", ""))
        except Exception:
            return
        morsel = cookie.get("vj_admin_session")
        if morsel:
            with self._lock, self.conn:
                self.conn.execute("DELETE FROM admin_sessions WHERE token_hash=?", (sha256_text(morsel.value),))

    def change_password(self, admin_id: int, old_password: str, new_password: str) -> None:
        if len(new_password) < 12:
            raise ValueError("新管理员密码至少 12 位")
        with self._lock:
            admin = self.conn.execute("SELECT * FROM admins WHERE id=?", (admin_id,)).fetchone()
            if admin is None or not verify_password(old_password, admin["salt"], admin["password_hash"]):
                raise PermissionError("原密码错误")
            salt, password_hash = hash_password(new_password)
            with self.conn:
                self.conn.execute("UPDATE admins SET salt=?,password_hash=? WHERE id=?", (salt, password_hash, admin_id))

    # ---------- HTTP routing ----------

    def _send(self, handler, status: int, body: bytes, content_type: str, headers: dict | None = None) -> None:
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("X-Frame-Options", "DENY")
        handler.send_header("Referrer-Policy", "no-referrer")
        for key, value in (headers or {}).items():
            handler.send_header(key, value)
        handler.end_headers()
        try:
            handler.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, handler, status: int, payload: dict, headers: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(handler, status, body, "application/json; charset=utf-8", headers)

    def _read_json(self, handler) -> dict:
        try:
            length = int(handler.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_JSON_BYTES:
            raise ValueError("请求体大小必须在 1–64 KiB 之间")
        raw = handler.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def _secure_request(self, handler) -> bool:
        if os.getenv("VOXFIELD_JTTS_ADMIN_COOKIE_SECURE", "").lower() == "true":
            return True
        return handler.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def _cookie_header(self, token: str, secure: bool = False) -> str:
        secure_attr = "; Secure" if secure else ""
        return f"vj_admin_session={token}; HttpOnly; Path=/; SameSite=Lax; Max-Age={SESSION_TTL_SEC}{secure_attr}"

    def _clear_cookie_header(self, secure: bool = False) -> str:
        secure_attr = "; Secure" if secure else ""
        return f"vj_admin_session=; HttpOnly; Path=/; SameSite=Lax; Max-Age=0{secure_attr}"

    def handle_get(self, handler, path: str) -> bool:
        if path in {"/admin", "/admin/"}:
            self._send(handler, 200, ADMIN_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return True
        if not path.startswith("/admin/api/"):
            return False
        if path == "/admin/api/me":
            session = self.session_from_handler(handler)
            if not session:
                self._json(handler, 401, {"authenticated": False})
                return True
            self._json(handler, 200, {"authenticated": True, "username": session["username"], "csrf": session["csrf_token"]})
            return True
        session = self.session_from_handler(handler)
        if not session:
            self._json(handler, 401, {"error": "请先登录管理员后台"})
            return True
        try:
            if path == "/admin/api/stats":
                self._json(handler, 200, self.stats())
            elif path == "/admin/api/users":
                self._json(handler, 200, {"users": self.list_users()})
            elif path == "/admin/api/keys":
                self._json(handler, 200, {"keys": self.list_keys()})
            elif path == "/admin/api/usage":
                query = urlparse(handler.path).query
                limit = 100
                if "limit=" in query:
                    try:
                        limit = int(query.split("limit=", 1)[1].split("&", 1)[0])
                    except ValueError:
                        pass
                self._json(handler, 200, {"usage": self.list_usage(limit)})
            else:
                self._json(handler, 404, {"error": "后台接口不存在"})
        except Exception as exc:  # noqa: BLE001
            self._json(handler, 500, {"error": str(exc)[:300]})
        return True

    def handle_post(self, handler, path: str) -> bool:
        if not path.startswith("/admin/api/"):
            return False
        ip = getattr(handler, "_forwarded_ip", lambda: handler.client_address[0] if handler.client_address else "unknown")()
        user_agent = handler.headers.get("User-Agent", "")
        secure_cookie = self._secure_request(handler)
        try:
            if path == "/admin/api/login":
                data = self._read_json(handler)
                token, csrf = self.login(str(data.get("username", "")), str(data.get("password", "")), ip, user_agent)
                self._json(handler, 200, {"ok": True, "csrf": csrf}, {"Set-Cookie": self._cookie_header(token, secure_cookie)})
                return True

            session = self.session_from_handler(handler)
            if not session:
                self._json(handler, 401, {"error": "请先登录管理员后台"})
                return True
            if handler.headers.get("X-CSRF-Token", "") != session["csrf_token"]:
                self._json(handler, 403, {"error": "CSRF 校验失败，请刷新页面后重试"})
                return True

            data = self._read_json(handler)
            if path == "/admin/api/logout":
                self.logout(handler)
                self._json(handler, 200, {"ok": True}, {"Set-Cookie": self._clear_cookie_header(secure_cookie)})
            elif path == "/admin/api/password":
                self.change_password(session["admin_id"], str(data.get("old_password", "")), str(data.get("new_password", "")))
                self._json(handler, 200, {"ok": True})
            elif path == "/admin/api/users/create":
                self._json(handler, 200, {"ok": True, **self.create_user(data)})
            elif path == "/admin/api/users/update":
                self.update_user(int(data.get("id", 0)), data)
                self._json(handler, 200, {"ok": True})
            elif path == "/admin/api/users/delete":
                self.delete_user(int(data.get("id", 0)))
                self._json(handler, 200, {"ok": True})
            elif path == "/admin/api/keys/create":
                result = self.create_key(data)
                self._json(handler, 200, {"ok": True, **result})
            elif path == "/admin/api/keys/status":
                self.set_key_status(int(data.get("id", 0)), str(data.get("status", "")))
                self._json(handler, 200, {"ok": True})
            elif path == "/admin/api/keys/delete":
                self.delete_key(int(data.get("id", 0)))
                self._json(handler, 200, {"ok": True})
            else:
                self._json(handler, 404, {"error": "后台接口不存在"})
        except PermissionError as exc:
            self._json(handler, 401, {"error": str(exc)})
        except (ValueError, sqlite3.IntegrityError) as exc:
            self._json(handler, 400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._json(handler, 500, {"error": str(exc)[:300]})
        return True


ADMIN_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>jTTS 管理后台</title>
<style>
:root{color-scheme:dark;--bg:#0d1117;--panel:#161b22;--line:#30363d;--fg:#e6edf3;--muted:#9198a1;--cyan:#39d0c3;--amber:#d29922;--red:#f85149;--green:#3fb950}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at top,#15303a 0,#0d1117 42%);color:var(--fg);font:14px system-ui,"Microsoft YaHei",sans-serif}button,input,select,textarea{font:inherit;color:inherit}button{border:1px solid var(--line);background:#21262d;border-radius:8px;padding:8px 12px;cursor:pointer}button:hover{border-color:var(--cyan)}button.primary{background:var(--cyan);color:#062825;border:0;font-weight:700}button.danger{color:#ffb4ae;border-color:#6e2f2b}input,select{width:100%;background:#0d1117;border:1px solid var(--line);border-radius:8px;padding:9px}label{display:block;color:var(--muted);font-size:12px;margin:8px 0 5px}header{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 22px;border-bottom:1px solid var(--line);background:#0d1117dd;position:sticky;top:0;z-index:5}header strong{font-size:16px}main{max-width:1280px;margin:0 auto;padding:20px}.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px;margin-bottom:16px}.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}.stat{padding:14px;border:1px solid var(--line);border-radius:12px;background:#0f151c}.stat b{display:block;font-size:24px;color:var(--cyan);margin-top:6px}.stat span{color:var(--muted);font-size:12px}.tabs{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}.tabs button.active{border-color:var(--cyan);color:var(--cyan)}table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:9px 8px;border-bottom:1px solid var(--line);vertical-align:middle}th{color:var(--muted);font-weight:600}td input,td select{padding:6px;min-width:70px}.row{display:flex;gap:10px;flex-wrap:wrap;align-items:end}.row>div{flex:1;min-width:130px}.muted{color:var(--muted)}.ok{color:var(--green)}.warn{color:var(--amber)}.err{color:var(--red)}.hidden{display:none!important}.login{max-width:420px;margin:8vh auto}.login h1{margin-top:0}.toast{position:fixed;right:16px;bottom:16px;max-width:420px;padding:12px 14px;border:1px solid var(--line);border-radius:10px;background:#161b22;box-shadow:0 12px 30px #0008;display:none}.modal{position:fixed;inset:0;background:#000a;display:none;align-items:center;justify-content:center;padding:18px;z-index:10}.modal.show{display:flex}.modal .box{width:min(680px,100%);background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px}.keybox{word-break:break-all;background:#0d1117;border:1px solid var(--line);border-radius:8px;padding:12px;font-family:ui-monospace,monospace}.mono{font-family:ui-monospace,monospace}.small{font-size:12px}.scroll{overflow:auto}@media(max-width:850px){.grid{grid-template-columns:repeat(2,1fr)}main{padding:12px}header{padding:12px}.table-wrap{overflow:auto}}
</style></head><body>
<section id="loginView" class="login card">
<h1>jTTS 管理后台</h1><p class="muted">管理员登录后可管理用户、API 密钥、配额和调用用量。</p>
<label>管理员用户名</label><input id="loginUser" value="admin" autocomplete="username">
<label>密码</label><input id="loginPass" type="password" autocomplete="current-password">
<div style="margin-top:14px"><button class="primary" id="loginBtn">登录</button></div>
<p id="loginMsg" class="err small"></p>
</section>
<div id="appView" class="hidden">
<header><strong>jTTS 模块后台 <span class="muted small" id="who"></span></strong><div class="row" style="gap:8px"><button id="pwdBtn">修改密码</button><button id="logoutBtn">退出登录</button></div></header>
<main>
<div class="tabs"><button data-tab="overview" class="active">概览</button><button data-tab="users">用户管理</button><button data-tab="keys">密钥管理</button><button data-tab="usage">用量记录</button></div>
<section id="tab-overview">
<div class="grid" id="stats"></div>
<div class="card" style="margin-top:16px"><h3>最近调用</h3><div class="table-wrap"><table><thead><tr><th>时间</th><th>用户</th><th>密钥</th><th>字数</th><th>音频</th><th>状态</th><th>IP</th></tr></thead><tbody id="recentBody"></tbody></table></div></div>
</section>
<section id="tab-users" class="hidden">
<div class="card"><h3>新建用户</h3><div class="row">
<div><label>用户名</label><input id="uUsername" placeholder="例如 student01"></div>
<div><label>显示名</label><input id="uDisplay" placeholder="可选"></div>
<div><label>请求次数配额（-1 不限）</label><input id="uReqQuota" type="number" value="-1"></div>
<div><label>字数配额（-1 不限）</label><input id="uCharQuota" type="number" value="-1"></div>
<div><label>备注</label><input id="uNote"></div>
<div><button class="primary" id="createUserBtn">创建用户</button></div>
</div></div>
<div class="card table-wrap"><table><thead><tr><th>ID</th><th>用户名 / 显示名 / 备注</th><th>状态</th><th>次数配额 / 已用</th><th>字数配额 / 已用</th><th>密钥数</th><th>操作</th></tr></thead><tbody id="userBody"></tbody></table></div>
</section>
<section id="tab-keys" class="hidden">
<div class="card"><h3>创建 API 密钥</h3><div class="row">
<div><label>选择用户</label><select id="kUser"></select></div>
<div><label>密钥名称</label><input id="kName" placeholder="例如 GitHub Pages"></div>
<div><button class="primary" id="createKeyBtn">生成密钥</button></div>
</div><p class="muted small">完整密钥只在创建时显示一次，请立即复制并保存。</p></div>
<div class="card table-wrap"><table><thead><tr><th>ID</th><th>名称</th><th>用户</th><th>前缀</th><th>状态</th><th>创建时间</th><th>最近使用</th><th>操作</th></tr></thead><tbody id="keyBody"></tbody></table></div>
</section>
<section id="tab-usage" class="hidden">
<div class="card table-wrap"><table><thead><tr><th>时间</th><th>用户</th><th>密钥</th><th>任务</th><th>字数</th><th>音频字节</th><th>状态</th><th>错误</th><th>IP</th></tr></thead><tbody id="usageBody"></tbody></table></div>
</section>
</main></div>
<div id="keyModal" class="modal"><div class="box"><h3>API 密钥已生成</h3><p class="muted">请立即复制；关闭后无法再次查看完整密钥。</p><div class="keybox" id="newKey"></div><div class="row" style="margin-top:14px"><button class="primary" id="copyKeyBtn">复制密钥</button><button id="closeKeyModal">关闭</button></div></div></div>
<div id="pwdModal" class="modal"><div class="box"><h3>修改管理员密码</h3><label>原密码</label><input id="oldPwd" type="password"><label>新密码（至少 12 位）</label><input id="newPwd" type="password"><div class="row" style="margin-top:14px"><button class="primary" id="savePwdBtn">保存</button><button id="closePwdModal">取消</button></div></div></div>
<div id="toast" class="toast"></div>
<script>
let csrf='';let users=[];let keys=[];let usage=[];
const $=s=>document.querySelector(s);
function esc(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function fmtTime(ts){if(!ts)return '-';return new Date(ts*1000).toLocaleString('zh-CN',{hour12:false})}
function fmtBytes(n){n=Number(n||0);if(n>1048576)return (n/1048576).toFixed(2)+' MB';if(n>1024)return (n/1024).toFixed(1)+' KB';return n+' B'}
function toast(msg,ok=true){const t=$('#toast');t.textContent=msg;t.style.borderColor=ok?'#3fb950':'#f85149';t.style.display='block';clearTimeout(window.__tt);window.__tt=setTimeout(()=>t.style.display='none',3500)}
async function api(path,options={}){options.headers=Object.assign({'Content-Type':'application/json','X-CSRF-Token':csrf},options.headers||{});const r=await fetch(path,Object.assign({credentials:'same-origin'},options));const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.error||('HTTP '+r.status));return j}
function showLogin(){$('#loginView').classList.remove('hidden');$('#appView').classList.add('hidden')}
function showApp(name){$('#loginView').classList.add('hidden');$('#appView').classList.remove('hidden');$('#who').textContent=name?('当前管理员：'+name):''}
async function boot(){try{const me=await fetch('/admin/api/me',{credentials:'same-origin'}).then(r=>r.json());if(!me.authenticated)return showLogin();csrf=me.csrf;showApp(me.username);await loadAll()}catch(e){showLogin()}}
$('#loginBtn').onclick=async()=>{try{const j=await api('/admin/api/login',{method:'POST',body:JSON.stringify({username:$('#loginUser').value,password:$('#loginPass').value})});csrf=j.csrf;showApp($('#loginUser').value);await loadAll()}catch(e){$('#loginMsg').textContent=e.message}};
$('#logoutBtn').onclick=async()=>{try{await api('/admin/api/logout',{method:'POST',body:'{}'})}finally{location.reload()}};
document.querySelectorAll('.tabs button').forEach(b=>b.onclick=()=>{document.querySelectorAll('.tabs button').forEach(x=>x.classList.remove('active'));b.classList.add('active');['overview','users','keys','usage'].forEach(t=>$('#tab-'+t).classList.toggle('hidden',t!==b.dataset.tab))});
async function loadAll(){const [s,u,k,a]=await Promise.all([api('/admin/api/stats'),api('/admin/api/users'),api('/admin/api/keys'),api('/admin/api/usage?limit=200')]);users=u.users;keys=k.keys;usage=a.usage;renderStats(s);renderUsers();renderKeys();renderUsage()}
function renderStats(s){const items=[['用户总数',s.users_total],['活跃用户',s.users_active],['活跃密钥',s.keys_active+' / '+s.keys_total],['累计调用',s.requests_total],['累计字数',s.chars_total],['今日调用',s.requests_today],['今日字数',s.chars_today],['音频总量',fmtBytes(s.audio_bytes_total)]];$('#stats').innerHTML=items.map(([k,v])=>'<div class="stat"><span>'+k+'</span><b>'+esc(v)+'</b></div>').join('');$('#recentBody').innerHTML=usage.slice(0,12).map(usageRow).join('')}
function statusTag(s){const cls=s==='active'?'ok':(s==='complete'?'ok':(s==='error'||s==='revoked'||s==='disabled'||s==='deleted'?'err':'warn'));return '<span class="'+cls+'">'+esc(s)+'</span>'}
function usageRow(e){return '<tr><td class="small">'+fmtTime(e.created_at)+'</td><td>'+esc(e.username||e.user_id||'-')+'</td><td>'+esc(e.key_name||'-')+'</td><td>'+esc(e.chars)+'</td><td>'+fmtBytes(e.audio_bytes)+'</td><td>'+statusTag(e.status)+'</td><td class="small">'+esc(e.ip)+'</td></tr>'}
function renderUsers(){$('#userBody').innerHTML=users.map(u=>'<tr data-id="'+u.id+'"><td>'+u.id+'</td><td><input data-f="display_name" value="'+esc(u.display_name)+'"><input data-f="note" value="'+esc(u.note)+'" placeholder="备注"></td><td><select data-f="status">'+['active','disabled','deleted'].map(x=>'<option '+(u.status===x?'selected':'')+'>'+x+'</option>').join('')+'</select></td><td><input data-f="request_quota" type="number" value="'+u.request_quota+'"><div class="small muted">已用 '+u.used_requests+'</div></td><td><input data-f="char_quota" type="number" value="'+u.char_quota+'"><div class="small muted">已用 '+u.used_chars+'</div></td><td>'+u.key_count+'</td><td><button class="primary" onclick="saveUser('+u.id+')">保存</button> <button class="danger" onclick="deleteUser('+u.id+')">删除</button></td></tr>').join('');$('#kUser').innerHTML=users.filter(u=>u.status==='active').map(u=>'<option value="'+u.id+'">'+esc(u.username)+'</option>').join('')}
window.saveUser=async id=>{const tr=document.querySelector('#userBody tr[data-id="'+id+'"]');const body={id};tr.querySelectorAll('[data-f]').forEach(el=>body[el.dataset.f]=el.value);try{await api('/admin/api/users/update',{method:'POST',body:JSON.stringify(body)});toast('用户已保存');await loadAll()}catch(e){toast(e.message,false)}};
window.deleteUser=async id=>{if(!confirm('确认删除/停用该用户？其密钥会同时吊销。'))return;try{await api('/admin/api/users/delete',{method:'POST',body:JSON.stringify({id})});toast('用户已停用');await loadAll()}catch(e){toast(e.message,false)}};
$('#createUserBtn').onclick=async()=>{try{await api('/admin/api/users/create',{method:'POST',body:JSON.stringify({username:$('#uUsername').value,display_name:$('#uDisplay').value,request_quota:Number($('#uReqQuota').value),char_quota:Number($('#uCharQuota').value),note:$('#uNote').value})});toast('用户已创建');$('#uUsername').value='';$('#uDisplay').value='';$('#uNote').value='';await loadAll()}catch(e){toast(e.message,false)}};
function renderKeys(){$('#keyBody').innerHTML=keys.map(k=>'<tr><td>'+k.id+'</td><td>'+esc(k.name)+'</td><td>'+esc(k.username)+'</td><td class="mono">'+esc(k.key_prefix)+'…</td><td>'+statusTag(k.status)+'</td><td class="small">'+fmtTime(k.created_at)+'</td><td class="small">'+fmtTime(k.last_used_at)+'</td><td>'+(k.status==='active'?'<button onclick="keyStatus('+k.id+',\'revoked\')">吊销</button>':'<button onclick="keyStatus('+k.id+',\'active\')">启用</button>')+' <button class="danger" onclick="deleteKey('+k.id+')">删除</button></td></tr>').join('')}
$('#createKeyBtn').onclick=async()=>{try{const j=await api('/admin/api/keys/create',{method:'POST',body:JSON.stringify({user_id:Number($('#kUser').value),name:$('#kName').value})});$('#newKey').textContent=j.key;$('#keyModal').classList.add('show');$('#kName').value='';await loadAll()}catch(e){toast(e.message,false)}};
$('#copyKeyBtn').onclick=async()=>{await navigator.clipboard.writeText($('#newKey').textContent);toast('密钥已复制')};
$('#closeKeyModal').onclick=()=>$('#keyModal').classList.remove('show');
window.keyStatus=async(id,status)=>{try{await api('/admin/api/keys/status',{method:'POST',body:JSON.stringify({id,status})});await loadAll()}catch(e){toast(e.message,false)}};
window.deleteKey=async id=>{if(!confirm('确认删除该密钥？'))return;try{await api('/admin/api/keys/delete',{method:'POST',body:JSON.stringify({id})});await loadAll()}catch(e){toast(e.message,false)}};
function renderUsage(){$('#usageBody').innerHTML=usage.map(e=>'<tr><td class="small">'+fmtTime(e.created_at)+'</td><td>'+esc(e.username||e.user_id||'-')+'</td><td>'+esc(e.key_name)+'</td><td class="mono small">'+esc(e.job_id||'-')+'</td><td>'+e.chars+'</td><td>'+fmtBytes(e.audio_bytes)+'</td><td>'+statusTag(e.status)+'</td><td class="small err">'+esc(e.error)+'</td><td class="small">'+esc(e.ip)+'</td></tr>').join('')}
$('#pwdBtn').onclick=()=>$('#pwdModal').classList.add('show');$('#closePwdModal').onclick=()=>$('#pwdModal').classList.remove('show');
$('#savePwdBtn').onclick=async()=>{try{await api('/admin/api/password',{method:'POST',body:JSON.stringify({old_password:$('#oldPwd').value,new_password:$('#newPwd').value})});toast('密码已修改');$('#pwdModal').classList.remove('show');$('#oldPwd').value='';$('#newPwd').value=''}catch(e){toast(e.message,false)}};
boot();
</script></body></html>"""
