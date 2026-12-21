"""Клиент ComfyUI: HTTP API + WebSocket (/ws) для прогресса в реальном времени.

Без внешних зависимостей. Один фоновый поток на адрес сервера, общий для всех виджетов.
"""
import base64
import json
import os
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque


def normalize_url(url):
    url = (url or "").strip() or "http://127.0.0.1:8188"
    if "://" not in url:
        url = "http://" + url
    return url.rstrip("/")


class WSClosed(Exception):
    pass


class MiniWebSocket:
    """Минимальный клиент WebSocket (RFC 6455) — только то, что нужно для ComfyUI."""

    def __init__(self, url, timeout=5.0):
        u = urllib.parse.urlsplit(url)
        secure = u.scheme in ("wss", "https")
        host = u.hostname or "127.0.0.1"
        port = u.port or (443 if secure else 80)
        sock = socket.create_connection((host, port), timeout=timeout)
        if secure:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        req = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        sock.sendall(req.encode())
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise WSClosed("handshake")
            buf += chunk
            if len(buf) > 65536:
                raise WSClosed("handshake too long")
        head, _, rest = bytes(buf).partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b" 101" not in status:
            sock.close()
            raise WSClosed(status.decode(errors="replace"))
        self.sock = sock
        self.buf = bytearray(rest)
        self._frag = None
        self._frag_op = 0

    def settimeout(self, t):
        self.sock.settimeout(t)

    def _fill(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WSClosed("eof")
            self.buf += chunk

    def recv(self):
        """Возвращает (opcode, bytes) целого сообщения. socket.timeout не портит буфер."""
        while True:
            self._fill(2)
            b1, b2 = self.buf[0], self.buf[1]
            fin, op = b1 & 0x80, b1 & 0x0F
            masked, ln = b2 & 0x80, b2 & 0x7F
            hdr = 2
            if ln == 126:
                self._fill(4)
                ln = struct.unpack(">H", bytes(self.buf[2:4]))[0]
                hdr = 4
            elif ln == 127:
                self._fill(10)
                ln = struct.unpack(">Q", bytes(self.buf[2:10]))[0]
                hdr = 10
            if masked:
                hdr += 4
            self._fill(hdr + ln)
            payload = bytes(self.buf[hdr:hdr + ln])
            if masked:
                mask = self.buf[hdr - 4:hdr]
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            del self.buf[:hdr + ln]
            if op == 0x9:
                self._send(0xA, payload)
                continue
            if op == 0xA:
                continue
            if op == 0x8:
                raise WSClosed("close")
            if op == 0x0:
                if self._frag is None:
                    continue
                self._frag += payload
                if fin:
                    data, self._frag = bytes(self._frag), None
                    return self._frag_op, data
                continue
            if fin:
                return op, payload
            self._frag, self._frag_op = bytearray(payload), op

    def _send(self, op, data=b""):
        mask = os.urandom(4)
        n = len(data)
        if n < 126:
            hdr = struct.pack(">BB", 0x80 | op, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack(">BBH", 0x80 | op, 0x80 | 126, n)
        else:
            hdr = struct.pack(">BBQ", 0x80 | op, 0x80 | 127, n)
        self.sock.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def close(self):
        try:
            self._send(0x8)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class ComfyClient:
    POLL = 5.0

    def __init__(self, url):
        self.url = normalize_url(url)
        self.lock = threading.Lock()
        self.state = {
            "online": False, "busy": False, "queue": 0, "value": 0, "max": 0,
            "vram_total": 0, "vram_free": 0, "device": "", "version": "", "error": "",
            "last_duration": None, "last_done_at": None, "job_started": None,
        }
        self.events = deque(maxlen=20)
        self.refs = 0
        self._stop = threading.Event()
        self._done_ids = deque(maxlen=20)
        self._ws = None
        self._thread = threading.Thread(target=self._run, name="comfy", daemon=True)

    # --- API для интерфейса ---
    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        ws = self._ws
        if ws:
            ws.close()

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def pop_events(self):
        out = []
        while self.events:
            out.append(self.events.popleft())
        return out

    def interrupt(self):
        self._bg_post("/interrupt", {})

    def clear_queue(self):
        self._bg_post("/queue", {"clear": True})

    # --- внутреннее ---
    def _bg_post(self, path, payload):
        def run():
            try:
                self._http(path, payload)
            except Exception as e:
                self.events.append(("error", f"Не удалось выполнить запрос: {e}"))
        threading.Thread(target=run, daemon=True).start()

    def _http(self, path, payload=None, timeout=3):
        data = None
        headers = {"User-Agent": "Ritm"}
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url + path, data=data, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
        if not body:
            return None
        try:
            return json.loads(body)
        except ValueError:
            return None

    def _set(self, **kw):
        with self.lock:
            self.state.update(kw)

    def _poll(self, use_ws):
        stats = self._http("/system_stats") or {}
        q = self._http("/queue") or {}
        running = len(q.get("queue_running") or [])
        pending = len(q.get("queue_pending") or [])
        dev = (stats.get("devices") or [{}])[0] or {}
        with self.lock:
            prev_busy = self.state["busy"]
            st = self.state
            st.update(online=True, error="", queue=running + pending,
                      vram_total=dev.get("vram_total") or 0, vram_free=dev.get("vram_free") or 0,
                      device=_short_device(dev.get("name") or ""),
                      version=(stats.get("system") or {}).get("comfyui_version") or "")
            if not use_ws:
                st["busy"] = running > 0
                if running and not prev_busy:
                    st["job_started"] = time.monotonic()
                if prev_busy and not running:
                    self._finish(None)
            elif running == 0 and pending == 0 and st["busy"]:
                st.update(busy=False, value=0, max=0)

    def _finish(self, prompt_id):
        """Вызывается под self.lock."""
        if prompt_id and prompt_id in self._done_ids:
            return
        if prompt_id:
            self._done_ids.append(prompt_id)
        st = self.state
        dur = time.monotonic() - st["job_started"] if st["job_started"] else None
        st.update(value=0, max=0, last_duration=dur, last_done_at=time.time(), job_started=None,
                  busy=st["queue"] > 1)
        self.events.append(("done", dur))

    def _handle(self, msg):
        t = msg.get("type")
        d = msg.get("data") or {}
        with self.lock:
            st = self.state
            if t == "status":
                q = (((d.get("status") or {}).get("exec_info")) or {}).get("queue_remaining")
                if isinstance(q, int):
                    st["queue"] = q
                    if q == 0:
                        st.update(busy=False, value=0, max=0)
            elif t == "execution_start":
                st.update(busy=True, value=0, max=0, job_started=time.monotonic())
            elif t == "executing":
                if d.get("node") is None:
                    if st["busy"] or st["job_started"]:
                        self._finish(d.get("prompt_id"))
                else:
                    st["busy"] = True
                    if not st["job_started"]:
                        st["job_started"] = time.monotonic()
            elif t == "progress":
                st.update(busy=True, value=int(d.get("value") or 0), max=int(d.get("max") or 0))
            elif t == "execution_success":
                self._finish(d.get("prompt_id"))
            elif t == "execution_error":
                st.update(value=0, max=0, job_started=None)
                self.events.append(("error", str(d.get("exception_message") or "ошибка выполнения").strip()))
            elif t == "execution_interrupted":
                st.update(value=0, max=0, job_started=None)
                self.events.append(("interrupted", None))

    def _run(self):
        backoff = 2.0
        ws_url = self.url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        client_id = uuid.uuid4().hex
        while not self._stop.is_set():
            try:
                self._poll(use_ws=False)
                backoff = 2.0
                try:
                    self._ws = MiniWebSocket(f"{ws_url}/ws?clientId={client_id}", timeout=3)
                    self._ws.settimeout(1.0)
                except Exception:
                    self._ws = None
                last = time.monotonic()
                while not self._stop.is_set():
                    if self._ws:
                        try:
                            op, data = self._ws.recv()
                            if op == 0x1:
                                try:
                                    self._handle(json.loads(data.decode("utf-8")))
                                except ValueError:
                                    pass
                        except socket.timeout:
                            pass
                        except (WSClosed, OSError):
                            self._ws.close()
                            self._ws = None
                            break  # переподключение; HTTP-опрос покажет, жив ли сервер
                        if time.monotonic() - last >= self.POLL:
                            self._poll(use_ws=True)
                            last = time.monotonic()
                    else:
                        if self._stop.wait(2.0):
                            break
                        self._poll(use_ws=False)
                        if time.monotonic() - last >= 15:  # время от времени пробуем WebSocket снова
                            break
            except Exception as e:
                if self._ws:
                    self._ws.close()
                    self._ws = None
                self._set(online=False, busy=False, value=0, max=0, queue=0, job_started=None,
                          error=_short_error(e))
                self._stop.wait(backoff)
                backoff = min(backoff * 1.5, 15.0)


def _short_device(name):
    # "cuda:0 NVIDIA GeForce RTX 4070 : cudaMallocAsync" → "NVIDIA GeForce RTX 4070"
    name = name.split(" : ")[0]
    if name.startswith("cuda:") and " " in name:
        name = name.split(" ", 1)[1]
    return name.strip()


def _short_error(e):
    if isinstance(e, urllib.error.URLError) and getattr(e, "reason", None) is not None:
        e = e.reason
    if isinstance(e, ConnectionRefusedError):
        return "сервер не запущен"
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "нет ответа"
    return str(e)[:80]


class ComfyHub:
    """Общие клиенты по адресам с подсчётом ссылок."""

    def __init__(self):
        self.clients = {}

    def acquire(self, url):
        url = normalize_url(url)
        c = self.clients.get(url)
        if not c:
            c = self.clients[url] = ComfyClient(url)
            c.start()
        c.refs += 1
        return c

    def release(self, client):
        if not client:
            return
        client.refs -= 1
        if client.refs <= 0:
            client.stop()
            self.clients.pop(client.url, None)

    def stop_all(self):
        for c in list(self.clients.values()):
            c.stop()
        self.clients.clear()
