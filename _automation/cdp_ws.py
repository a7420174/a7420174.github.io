#!/usr/bin/env python3
"""
[BI Playground] 최소 CDP WebSocket 클라이언트 (표준 라이브러리만 사용).

Windows Chrome 에 원격 디버깅으로 붙어 페이지를 조작할 때 쓴다.

주의 (실측으로 확인한 제약):
  - WebSocket handshake 에 Origin 헤더를 보내면 Chrome 이 403 을 반환한다 → 생략할 것
  - Host 헤더는 localhost:9222 로 두어야 포트프록시 경유 시에도 통과한다

사용:
    from cdp_ws import WS, http_json
    ws = WS("/devtools/page/<TARGET_ID>")
    ws.call("Runtime.evaluate", {"expression": "1+1", "returnByValue": True})
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time
import urllib.request

CDP_HTTP = os.environ.get("CDP_HTTP", "http://172.30.112.1:9223")
CDP_WS_HOST = os.environ.get("CDP_WS_HOST", "172.30.112.1")
CDP_WS_PORT = int(os.environ.get("CDP_WS_PORT", "9223"))


class WS:
    def __init__(self, path: str, timeout: int = 60):
        self.sock = socket.create_connection((CDP_WS_HOST, CDP_WS_PORT), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {path} HTTP/1.1\r\n"
            "Host: localhost:9222\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            c = self.sock.recv(4096)
            if not c:
                raise RuntimeError("handshake closed")
            buf += c
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("handshake failed: " + head.decode("latin1")[:150])
        self.id = 0

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            c = self.sock.recv(65536)
            if not c:
                raise RuntimeError("closed")
            self.buf += c
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, obj: dict) -> None:
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(data)
        hdr = bytearray([0x81])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < (1 << 16):
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", n)
        hdr += mask
        self.sock.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self, timeout: float = 30.0) -> dict:
        self.sock.settimeout(timeout)
        while True:
            b0, b1 = self._read(2)
            op = b0 & 0x0F
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            pl = self._read(ln) if ln else b""
            if op == 0x1:
                return json.loads(pl.decode())
            if op == 0x8:
                raise RuntimeError("closed by peer")

    def call(self, method: str, params: dict | None = None, timeout: float = 60.0) -> dict:
        self.id += 1
        mid = self.id
        self.send({"id": mid, "method": method, "params": params or {}})
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self.recv(timeout=max(1, deadline - time.time()))
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
        raise TimeoutError(method)

    def evaluate(self, expr: str, timeout: float = 60.0):
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "awaitPromise": True, "returnByValue": True},
                      timeout)
        if r.get("exceptionDetails"):
            raise RuntimeError(json.dumps(r["exceptionDetails"])[:300])
        return r.get("result", {}).get("value")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def http_json(path: str):
    with urllib.request.urlopen(CDP_HTTP + path, timeout=20) as r:
        return json.loads(r.read().decode())


def browser_ws():
    v = http_json("/json/version")
    return WS("/devtools/browser/" + v["webSocketDebuggerUrl"].rsplit("/", 1)[-1])


def pages():
    return [t for t in http_json("/json/list") if t.get("type") == "page"]


def open_tab(url: str, activate: bool = True) -> str:
    bw = browser_ws()
    r = bw.call("Target.createTarget", {"url": url}, timeout=30)
    tid = r["targetId"]
    if activate:
        try:
            bw.call("Target.activateTarget", {"targetId": tid}, timeout=15)
        except Exception:
            pass
    bw.close()
    return tid


def close_tab(tid: str) -> None:
    try:
        bw = browser_ws()
        bw.call("Target.closeTarget", {"targetId": tid}, timeout=15)
        bw.close()
    except Exception:
        pass
