#!/usr/bin/env python3
"""VOXFIELD jTTS web bridge for the licensed Linux/Wine engine already on the host.

Design goals:
- Never modify the existing QQ bot, RC panel, /opt/jtts engine or its voice banks.
- Execute a fixed, argument-vector Wine command; no shell and no client-controlled paths.
- Bearer token + exact browser origin + host allowlist + per-IP rate limiting.
- One native synthesis at a time because the Wine/jTTS prefix is single-instance.
- Audio and temporary input files stay in /dev/shm and are removed immediately.
"""

from __future__ import annotations

import io
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import voxfield_jtts_admin as admin_mod

VERSION = "1.0.0"
SERVICE_NAME = "voxfield-jtts"

ENGINE_ROOT = Path(os.getenv("VOXFIELD_JTTS_ENGINE_ROOT", "/opt/jtts"))
LIB_DIR = Path(os.getenv("VOXFIELD_JTTS_LIB_DIR", str(ENGINE_ROOT / "bin")))
SYNTH_EXE = Path(os.getenv("VOXFIELD_JTTS_SYNTH_EXE", str(ENGINE_ROOT / "jtts_synth.exe")))
WINEPREFIX = Path(os.getenv("VOXFIELD_JTTS_WINEPREFIX", str(ENGINE_ROOT / ".wine")))
TOKEN_FILE = Path(os.getenv("VOXFIELD_JTTS_TOKEN_FILE", "/etc/voxfield-jtts/token"))
ENABLED_FILE = Path(os.getenv("VOXFIELD_JTTS_ENABLED_FILE", "/etc/voxfield-jtts/enabled"))
TLS_CERT = os.getenv("VOXFIELD_JTTS_TLS_CERT", "").strip()
TLS_KEY = os.getenv("VOXFIELD_JTTS_TLS_KEY", "").strip()
HOST = os.getenv("VOXFIELD_JTTS_HOST", "0.0.0.0")
PORT = int(os.getenv("VOXFIELD_JTTS_PORT", "5598"))

DEFAULT_ORIGINS = "https://gdgkmuy.github.io"
DEFAULT_HOSTS = "110.42.96.27,172.16.1.51,localhost,127.0.0.1,110-42-96-27.sslip.io"
ALLOWED_ORIGINS = {
    x.strip().rstrip("/")
    for x in os.getenv("VOXFIELD_JTTS_ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(",")
    if x.strip()
}
ALLOWED_HOSTS = {
    x.strip().lower()
    for x in os.getenv("VOXFIELD_JTTS_ALLOWED_HOSTS", DEFAULT_HOSTS).split(",")
    if x.strip()
}
ALLOWED_HOST_SUFFIXES = tuple(
    x.strip().lower().lstrip(".")
    for x in os.getenv(
        "VOXFIELD_JTTS_ALLOWED_HOST_SUFFIXES",
        "sslip.io,ngrok-free.dev,ngrok-free.app,ngrok.app",
    ).split(",")
    if x.strip()
)

MAX_TEXT_CHARS = 12000
MAX_BODY_BYTES = 64 * 1024
MAX_AUDIO_BYTES = 32 * 1024 * 1024
SYNTH_TIMEOUT_SEC = 120
JOB_TTL_SEC = 900
MAX_ACTIVE_JOBS = 3
POST_RATE_LIMIT = 12
POST_RATE_WINDOW_SEC = 60
GET_RATE_LIMIT = 240
GET_RATE_WINDOW_SEC = 60

VOICE_ID = "420A5DCA-41BA-47EF-95DE-D6D94081A293"
VOICE_NAMES = {"NULL", "ZHANGNAN", "ZHANG_NAN", "张楠"}

DOMAIN_MAP = {
    "common": 0,
    "default": 0,
    "general": 0,
    "通用": 0,
    "custom": 28,
    "customized": 28,
    "定制": 28,
    "finance": 1,
    "金融": 1,
    "weather": 2,
    "天气": 2,
    "sports": 3,
    "体育": 3,
    "traffic": 4,
    "bus": 4,
    "公交": 4,
    "travel": 5,
    "tourism": 5,
    "旅游餐饮": 5,
    "carborne": 6,
    "automobile": 6,
    "汽运": 6,
    "queue": 7,
    "排队叫号": 7,
    "song": 8,
    "music": 8,
    "名家金曲": 8,
    "insurance": 9,
    "保险": 9,
    "voyage": 10,
    "aviation": 10,
    "航空": 10,
    "revenue": 11,
    "tax": 11,
    "税务": 11,
    "elecpower": 12,
    "electric": 12,
    "电力": 12,
    "sms": 13,
    "message": 13,
    "短信": 13,
}
VALID_DOMAIN_INTS = set(range(0, 14)) | {28}

CODEPAGE_MAP = {
    "UTF-8": (65001, "utf-8"),
    "NULL": (65001, "utf-8"),
    "GB": (936, "gbk"),
    "GBK": (936, "gbk"),
    "BIG5": (950, "big5"),
    "SHIFTJIS": (932, "shift_jis"),
    "KCS": (949, "euc-kr"),
    "ISO8859_1": (28591, "latin-1"),
    "UNICODE": (1200, "utf-16-le"),
    "UNICODE_BIGE": (1201, "utf-16-be"),
}

DEFAULT_REQUEST = {
    "textType": "TEXT",
    "codePage": "UTF-8",
    "voice": "ZhangNan",
    "format": "PCM16K16B",
    "header": "ADDHEAD",
    "mode": "SYNC",
    "domain": "common",
    "volume": -1,
    "speed": -1,
    "pitch": -1,
    "punc": "PUNC_OFF",
    "digit": "DIGIT_AUTO_NUMBER",
    "english": "ENG_AUTO",
    "tag": "TAG_NONE",
    "style": "FLAT",
    "bg": 0,
    "bgVolume": 50,
    "repeat": "NOTREPEAT",
    "setDefaults": False,
    "logLevel": "NOLOG",
    "logSize": 0,
    "logCount": 0,
}


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def read_token() -> str:
    try:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise SystemExit(f"无法读取令牌文件 {TOKEN_FILE}: {exc}") from exc
    if len(token) < 32:
        raise SystemExit("令牌文件长度不足，请重新生成 /etc/voxfield-jtts/token")
    return token


TOKEN = read_token()

ADMIN = admin_mod.AdminManager(
    db_path=os.getenv("VOXFIELD_JTTS_DB_PATH", "/etc/voxfield-jtts/voxfield-jtts.db"),
    token_file=TOKEN_FILE,
    admin_password_file=Path("/etc/voxfield-jtts/admin-password"),
)


def read_serial() -> str:
    env_serial = os.getenv("VOXFIELD_JTTS_SERIAL", "").strip()
    if env_serial:
        return env_serial
    for reg_file in (ENGINE_ROOT / "jtts.reg", Path("/opt/qqbot-server/deploy/jtts/jtts.reg")):
        try:
            text = reg_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        match = re.search(r'"?SerialNo"?\s*=\s*"([^"]+)"', text)
        if match:
            return match.group(1)
    raise SystemExit("未找到 jTTS 序列号；请在 /etc/voxfield-jtts/voxfield-jtts.env 设置 VOXFIELD_JTTS_SERIAL")


SERIAL = read_serial()
WINE = shutil.which("wine") or "/usr/bin/wine"


def feature_enabled() -> bool:
    try:
        if ENABLED_FILE.exists():
            return ENABLED_FILE.read_text(encoding="utf-8").strip().lower() not in {"off", "0", "false", "disabled"}
    except OSError:
        pass
    return True


def host_allowed(host_header: str | None) -> bool:
    if not host_header:
        return False
    hostname = host_header.split("@")[-1].split(":")[0].strip("[]").lower()
    if not hostname:
        return False
    if hostname in ALLOWED_HOSTS:
        return True
    return any(hostname == suffix or hostname.endswith("." + suffix) for suffix in ALLOWED_HOST_SUFFIXES)


def origin_allowed(origin: str | None, host_header: str | None) -> bool:
    if not origin:
        # Non-browser clients and same-origin requests may omit Origin.
        return True
    if origin.rstrip("/") in ALLOWED_ORIGINS:
        return True
    try:
        parsed = urlsplit(origin)
        if parsed.scheme in {"http", "https"} and host_header and parsed.netloc == host_header:
            return host_allowed(host_header)
    except ValueError:
        pass
    return False


def normalize_voice(value: str) -> str:
    voice = (value or "").strip()
    if not voice or voice.upper() in VOICE_NAMES:
        return VOICE_ID
    if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", voice):
        return voice.upper()
    raise ValueError("当前服务器仅允许已安装的张楠音色 ID")


def normalize_domain(value) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        domain = value
    else:
        text = str(value or "common").strip()
        if text.isdigit():
            domain = int(text)
        else:
            domain = DOMAIN_MAP.get(text.lower()) or DOMAIN_MAP.get(text)
    if domain is None or domain not in VALID_DOMAIN_INTS:
        raise ValueError("不支持的 jTTS 领域编号；请使用 0、1–13 或 28")
    return domain


def normalize_level(value: int, default: int = 5) -> int:
    if value == -1:
        return default
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 9:
        raise ValueError("语速、语调、音量必须是 -1 或 0–9 的整数")
    return value


def validate_request(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")

    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text 必须是非空字符串")
    if "\x00" in text or len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"文本长度必须为 1–{MAX_TEXT_CHARS} 字符，且不能包含 NUL")

    # The Linux/Wine wrapper currently exposes the verified plain-text path.
    # Reject unsupported advanced modes instead of silently pretending they work.
    strict_defaults = {
        "textType": {"TEXT", "FILE"},
        "format": {"PCM16K16B", "WAV"},
        "header": {"ADDHEAD", "DEFAULT", "NOHEAD", "NULL"},
        "mode": {"SYNC", "ASYNC"},
        "punc": {"PUNC_OFF"},
        "digit": {"DIGIT_AUTO_NUMBER"},
        "english": {"ENG_AUTO"},
        "tag": {"TAG_NONE"},
        "style": {"FLAT"},
        "repeat": {"NOTREPEAT"},
        "logLevel": {"NOLOG"},
    }
    for key, allowed in strict_defaults.items():
        if payload.get(key, DEFAULT_REQUEST[key]) not in allowed:
            raise ValueError(f"当前服务器桥接暂不支持参数 {key}={payload.get(key)!r}，请使用默认值")
    if payload.get("bg", 0) != 0:
        raise ValueError("当前服务器桥接不支持背景音资源编号")
    if payload.get("setDefaults", False) is not False:
        raise ValueError("当前服务器桥接不支持 setDefaults")
    for key in ("bgVolume", "logSize", "logCount"):
        if payload.get(key, DEFAULT_REQUEST[key]) != DEFAULT_REQUEST[key]:
            raise ValueError(f"当前服务器桥接暂不支持参数 {key}")

    code_page_name = str(payload.get("codePage", "UTF-8")).upper()
    if code_page_name not in CODEPAGE_MAP:
        raise ValueError("不支持的字符集")
    codepage, encoding = CODEPAGE_MAP[code_page_name]

    voice = normalize_voice(str(payload.get("voice", "ZhangNan")))
    domain = normalize_domain(payload.get("domain", "common"))
    speed = normalize_level(payload.get("speed", -1))
    pitch = normalize_level(payload.get("pitch", -1))
    volume = normalize_level(payload.get("volume", -1))

    try:
        encoded_text = text.encode(encoding, errors="strict")
    except UnicodeEncodeError as exc:
        raise ValueError("文本无法按所选字符集编码，请改用 UTF-8") from exc

    return {
        "text": text,
        "encoded_text": encoded_text,
        "codepage": codepage,
        "voice": voice,
        "domain": domain,
        "speed": speed,
        "pitch": pitch,
        "volume": volume,
        "format": "wav",
    }


def run_synthesis(req: dict) -> bytes:
    if not SYNTH_EXE.is_file() or not (LIB_DIR / "jTTS_ML.dll").is_file():
        raise RuntimeError("jTTS 引擎文件缺失")
    if not WINE:
        raise RuntimeError("服务器未安装 wine")

    env = dict(os.environ)
    env.update({
        "WINEPREFIX": str(WINEPREFIX),
        "WINEDEBUG": "-all",
        "DISPLAY": "",
        "TMPDIR": "/dev/shm",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HOME": "/opt/voxfield-jtts/home",
        "USER": "root",
    })

    with tempfile.TemporaryDirectory(prefix="voxfield-jtts-", dir="/dev/shm") as tmp_name:
        tmp = Path(tmp_name)
        output = tmp / "output.wav"
        argv = [
            WINE,
            str(SYNTH_EXE),
            "-o", "Z:" + str(output),
            "-l", "Z:" + str(LIB_DIR),
            "-n", SERIAL,
            "-v", req["voice"],
            "-c", str(req["codepage"]),
            "-d", str(req["domain"]),
            "-s", str(req["speed"]),
            "-p", str(req["pitch"]),
            "-g", str(req["volume"]),
        ]
        started = time.monotonic()
        try:
            proc = subprocess.run(
                argv,
                input=req["encoded_text"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=SYNTH_TIMEOUT_SEC,
                env=env,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("jTTS 合成超时，已终止本次等待") from exc

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace").strip()[-500:]
            raise RuntimeError(f"jTTS 进程返回 {proc.returncode}: {detail or '无错误输出'}")
        if not output.is_file():
            raise RuntimeError("jTTS 未生成音频文件")
        audio = output.read_bytes()
        if len(audio) < 1024 or len(audio) > MAX_AUDIO_BYTES:
            raise RuntimeError("jTTS 输出音频大小异常")
        if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
            raise RuntimeError("jTTS 输出不是有效 WAV")
        try:
            with wave.open(io.BytesIO(audio), "rb") as wav:
                if wav.getnframes() <= 0 or wav.getframerate() <= 0:
                    raise RuntimeError("WAV 没有音频帧")
        except wave.Error as exc:
            raise RuntimeError("WAV 格式校验失败") from exc

        log(f"synthesis ok chars={len(req['text'])} domain={req['domain']} bytes={len(audio)} ms={int((time.monotonic()-started)*1000)}")
        return audio


class JobManager:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vox-jtts")

    def cleanup_locked(self) -> None:
        now = time.monotonic()
        expired = [
            jid for jid, job in self.jobs.items()
            if job["state"] in {"complete", "error"} and now - job["created"] > JOB_TTL_SEC
        ]
        for jid in expired:
            self.jobs.pop(jid, None)

    def submit(self, req: dict, usage_id: int) -> str:
        with self.lock:
            self.cleanup_locked()
            active = sum(job["state"] in {"queued", "running"} for job in self.jobs.values())
            if active >= MAX_ACTIVE_JOBS:
                raise RuntimeError("当前合成队列已满，请稍后再试")
            jid = secrets.token_hex(16)
            self.jobs[jid] = {
                "id": jid,
                "state": "queued",
                "created": time.monotonic(),
                "audio": None,
                "error": None,
                "ext": "wav",
                "mime": "audio/wav",
                "usage_id": usage_id,
            }
        self.executor.submit(self._run, jid, req, usage_id)
        return jid

    def _run(self, jid: str, req: dict, usage_id: int) -> None:
        with self.lock:
            if jid in self.jobs:
                self.jobs[jid]["state"] = "running"
        try:
            audio = run_synthesis(req)
            with self.lock:
                if jid in self.jobs:
                    self.jobs[jid].update(state="complete", audio=audio)
            ADMIN.finish_usage(usage_id, len(audio), "complete")
        except Exception as exc:  # noqa: BLE001 - job must return error to client
            log(f"synthesis error job={jid}: {type(exc).__name__}: {str(exc)[:240]}")
            with self.lock:
                if jid in self.jobs:
                    self.jobs[jid].update(state="error", error=str(exc)[:500])
            ADMIN.finish_usage(usage_id, 0, "error", str(exc)[:500])

    def get(self, jid: str) -> dict | None:
        with self.lock:
            self.cleanup_locked()
            job = self.jobs.get(jid)
            return dict(job) if job else None


class RateLimiter:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.events: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, ip: str, limit: int, window_sec: int) -> bool:
        now = time.monotonic()
        with self.lock:
            queue = self.events[ip]
            while queue and now - queue[0] > window_sec:
                queue.popleft()
            if len(queue) >= limit:
                return False
            queue.append(now)
            return True


JOBS = JobManager()
RATE_LIMITER = RateLimiter()


class DualProtocolHTTPServer(ThreadingHTTPServer):
    """Accept plain HTTP and TLS on the same port.

    The provider gateway can use either plain-HTTP or TLS upstream connections
    depending on the external listener. Peeking at the first byte is enough to
    distinguish a TLS ClientHello (0x16) from an HTTP method.
    """

    def __init__(self, server_address, request_handler_class, ssl_context=None):
        self.ssl_context = ssl_context
        super().__init__(server_address, request_handler_class)

    def get_request(self):
        connection, address = self.socket.accept()
        if self.ssl_context is not None:
            try:
                connection.settimeout(3)
                first_byte = connection.recv(1, socket.MSG_PEEK)
                if first_byte == b"\x16":
                    connection = self.ssl_context.wrap_socket(connection, server_side=True)
                connection.settimeout(None)
            except Exception:
                connection.close()
                raise
        return connection, address


class Handler(BaseHTTPRequestHandler):
    server_version = "VOXFIELDjTTS/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib signature
        # Do not log request paths that may contain job IDs; keep journal concise.
        return

    def _client_ip(self) -> str:
        return self.client_address[0] if self.client_address else "unknown"

    def _forwarded_ip(self) -> str:
        # ngrok is a local reverse proxy; only trust X-Forwarded-For from loopback.
        peer = self._client_ip()
        if peer in {"127.0.0.1", "::1"}:
            forwarded = self.headers.get("X-Forwarded-For", "")
            if forwarded:
                return forwarded.split(",", 1)[0].strip()[:64] or peer
        return peer

    def _apply_cors(self) -> None:
        for key, value in getattr(self, "cors_headers", {}).items():
            self.send_header(key, value)

    def _send_json(self, status: int, payload: dict, extra_headers: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._apply_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _cors(self) -> bool:
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if not origin_allowed(origin, host):
            self._send_json(403, {"error": "来源不允许"})
            return False
        self.cors_headers = {}
        if origin:
            self.cors_headers = {
                "Access-Control-Allow-Origin": origin,
                "Vary": "Origin",
                "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                "Access-Control-Allow-Headers": "Authorization, Content-Type, ngrok-skip-browser-warning",
                "Access-Control-Expose-Headers": "X-JTTS-Format, Content-Disposition",
            }
        return True

    def _auth_context(self) -> dict | None:
        return ADMIN.authenticate_api_key(self.headers.get("Authorization", ""), self._forwarded_ip())

    def _check_host(self) -> bool:
        if host_allowed(self.headers.get("Host")):
            return True
        self._send_json(403, {"error": "Host 不允许"})
        return False

    def do_OPTIONS(self) -> None:  # noqa: N802
        if not self._check_host() or not self._cors():
            return
        self.send_response(204)
        self._apply_cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_host():
            return
        path = urlsplit(self.path).path
        if path == "/admin" or path.startswith("/admin/"):
            if ADMIN.handle_get(self, path):
                return

        if path == "/healthz":
            if not feature_enabled():
                return self._send_json(503, {"ok": False, "enabled": False})
            return self._send_json(200, {"ok": True, "service": SERVICE_NAME, "version": VERSION})

        # The public studio frontend is hosted on GitHub Pages. The server also
        # hosts the isolated /admin management console and JSON/audio API.
        if path != "/health" and not re.fullmatch(r"/jobs/[a-f0-9]{32}(/audio)?", path):
            return self._send_json(404, {"error": "仅提供 jTTS API 与 /admin 管理后台"})

        if not self._cors():
            return
        auth_context = self._auth_context()
        if not auth_context:
            return self._send_json(401, {"error": "缺少或无效的 API 密钥"})
        if not RATE_LIMITER.allow(self._client_ip(), GET_RATE_LIMIT, GET_RATE_WINDOW_SEC):
            return self._send_json(429, {"error": "请求过于频繁"})

        if path == "/health":
            ready = SYNTH_EXE.is_file() and (LIB_DIR / "jTTS_ML.dll").is_file() and WINE is not None
            return self._send_json(200, {
                "bridge": "voxfield-jtts",
                "version": VERSION,
                "sdk": "jTTS 5.0 Linux/Wine bridge",
                "nativeStatus": "引擎文件已就绪；合成结果以实际任务为准" if ready else "引擎文件或 wine 缺失",
                "enabled": feature_enabled(),
                "voices": [VOICE_ID, "ZhangNan"],
                "domains": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 28],
            })

        match = re.fullmatch(r"/jobs/([a-f0-9]{32})(/audio)?", path)
        if match:
            job = JOBS.get(match.group(1))
            if not job:
                return self._send_json(404, {"error": "任务不存在或已过期"})
            if match.group(2):
                if job["state"] != "complete" or not job.get("audio"):
                    return self._send_json(409, {"error": "音频尚未就绪"})
                audio = job["audio"]
                self.send_response(200)
                self._apply_cors()
                self.send_header("Content-Type", job["mime"])
                self.send_header("Content-Length", str(len(audio)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-JTTS-Format", job["ext"])
                self.send_header("Content-Disposition", 'attachment; filename="jtts-speech.wav"')
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                try:
                    self.wfile.write(audio)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            return self._send_json(200, {
                "id": job["id"],
                "state": job["state"],
                "error": job.get("error"),
                "ext": job.get("ext"),
            })

        return self._send_json(404, {"error": "接口不存在"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_host():
            return
        path = urlsplit(self.path).path
        if path.startswith("/admin/"):
            if path == "/admin/api/login" and not RATE_LIMITER.allow(self._client_ip(), 10, 60):
                return self._send_json(429, {"error": "登录尝试过于频繁，请稍后再试"})
            if ADMIN.handle_post(self, path):
                return

        if not self._cors():
            return
        auth_context = self._auth_context()
        if not auth_context:
            return self._send_json(401, {"error": "缺少或无效的 API 密钥"})
        if not feature_enabled():
            return self._send_json(503, {"error": "jTTS 网站合成功能已在服务器关闭"})
        if not RATE_LIMITER.allow(self._client_ip(), POST_RATE_LIMIT, POST_RATE_WINDOW_SEC):
            return self._send_json(429, {"error": "合成请求过于频繁，请稍后再试"})

        if path != "/jobs":
            return self._send_json(404, {"error": "路径不存在"})

        usage_id = None
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError("请求体大小必须在 1–64 KiB 之间")
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
            req = validate_request(payload)
            try:
                usage_id = ADMIN.reserve_usage(auth_context, len(req["text"]), self._forwarded_ip())
            except PermissionError as exc:
                return self._send_json(403, {"error": str(exc)})
            except admin_mod.QuotaError as exc:
                return self._send_json(429, {"error": str(exc)})
            jid = JOBS.submit(req, usage_id)
            ADMIN.attach_job(usage_id, jid)
        except (ValueError, json.JSONDecodeError) as exc:
            if usage_id is not None:
                ADMIN.refund_usage(usage_id)
            return self._send_json(400, {"error": str(exc)})
        except RuntimeError as exc:
            if usage_id is not None:
                ADMIN.refund_usage(usage_id)
            return self._send_json(429, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            if usage_id is not None:
                ADMIN.refund_usage(usage_id)
            log(f"post error: {type(exc).__name__}: {str(exc)[:240]}")
            return self._send_json(500, {"error": "服务器内部错误"})

        return self._send_json(202, {"id": jid, "state": "queued"})

def main() -> None:
    if not ENABLED_FILE.parent.exists():
        ENABLED_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not ENABLED_FILE.exists():
        ENABLED_FILE.write_text("on\n", encoding="utf-8")

    ssl_context = None
    scheme = "http"
    if TLS_CERT and TLS_KEY:
        if not Path(TLS_CERT).is_file() or not Path(TLS_KEY).is_file():
            raise SystemExit("已配置 TLS 证书路径但文件不存在")
        import ssl
        ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ssl_context.load_cert_chain(TLS_CERT, TLS_KEY)
        scheme = "http+https"

    httpd = DualProtocolHTTPServer((HOST, PORT), Handler, ssl_context=ssl_context)
    httpd.daemon_threads = True

    log(f"{SERVICE_NAME} {VERSION} API listening on {scheme}://{HOST}:{PORT}; enabled={feature_enabled()}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
