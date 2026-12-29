#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Kiwoom OpenAPI+ resident process prototype.

The QAxWidget and every OCX call stay on the Qt GUI thread.
Clients communicate with this process over loopback TCP using newline-delimited JSON.
This prototype only exposes local master-data functions; it does not call TR/REST APIs.
"""
from __future__ import annotations
import re

import argparse
import json
import secrets
import sys
from datetime import datetime, timezone

from PyQt5.QtCore import QTimer
from PyQt5.QtNetwork import QHostAddress, QTcpServer
from PyQt5.QtWidgets import QApplication
from PyQt5.QAxContainer import QAxWidget

PROGID = "KHOPENAPI.KHOpenAPICtrl.1"
MAX_LINE_BYTES = 64 * 1024
MAX_CODES = 3000


def now_iso() -> str:
    return datetime.now().astimezone().isoformat()


class KiwoomOCX(QAxWidget):
    def __init__(self, login_timeout: int):
        super().__init__()
        self.setControl(PROGID)
        if self.isNull():
            raise RuntimeError(f"Kiwoom OCX 생성 실패: {PROGID}")

        self._login_timeout_ms = max(1, login_timeout) * 1000
        self._login_timer = QTimer(self)
        self._login_timer.setSingleShot(True)
        self._login_timer.timeout.connect(self._on_login_timeout)
        self._login_error = None
        self._login_loop = None
        self._login_timed_out = False
        self.OnEventConnect.connect(self._on_event_connect)

    def _on_event_connect(self, err_code):
        self._login_error = int(err_code)
        if self._login_loop is not None and self._login_loop.isRunning():
            self._login_loop.quit()

    def _on_login_timeout(self):
        self._login_timed_out = True
        if self._login_loop is not None and self._login_loop.isRunning():
            self._login_loop.quit()

    def login(self):
        if int(self.dynamicCall("GetConnectState()")) == 1:
            return
        from PyQt5.QtCore import QEventLoop
        self._login_error = None
        self._login_timed_out = False
        self._login_loop = QEventLoop()
        self._login_timer.start(self._login_timeout_ms)
        self.dynamicCall("CommConnect()")
        if self._login_error is None and not self._login_timed_out:
            self._login_loop.exec_()
        self._login_timer.stop()
        if self._login_timed_out:
            raise TimeoutError("키움 로그인 대기 시간이 초과되었습니다.")
        if self._login_error != 0:
            raise RuntimeError(f"키움 로그인 실패: OnEventConnect err_code={self._login_error}")
        if int(self.dynamicCall("GetConnectState()")) != 1:
            raise RuntimeError("로그인 이벤트는 성공했지만 연결 상태가 아닙니다.")

    def connection_state(self) -> int:
        return int(self.dynamicCall("GetConnectState()"))

    def master_last_price(self, code: str) -> str:
        value = self.dynamicCall("GetMasterLastPrice(QString)", code)
        return str(value).strip() if value is not None else ""


class LocalJsonServer(QTcpServer):
    def __init__(self, ocx: KiwoomOCX, token: str, parent=None):
        super().__init__(parent)
        self.ocx = ocx
        self.token = token
        self._buffers = {}
        self.newConnection.connect(self._accept_connections)

    def _accept_connections(self):
        while self.hasPendingConnections():
            sock = self.nextPendingConnection()
            key = id(sock)
            self._buffers[key] = b""
            sock.readyRead.connect(lambda s=sock, k=key: self._read_socket(s, k))
            sock.disconnected.connect(lambda k=key: self._buffers.pop(k, None))

    def _read_socket(self, sock, key):
        self._buffers[key] = self._buffers.get(key, b"") + bytes(sock.readAll())
        buf = self._buffers[key]
        if len(buf) > MAX_LINE_BYTES and b"\n" not in buf:
            self._send(sock, {"ok": False, "error": "REQUEST_TOO_LARGE"})
            sock.disconnectFromHost()
            return
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            if not raw.strip():
                continue
            try:
                request = json.loads(raw.decode("utf-8"))
                response = self._dispatch(request)
            except Exception as exc:
                response = {"ok": False, "error": type(exc).__name__, "message": str(exc)}
            self._send(sock, response)
        self._buffers[key] = buf

    def _send(self, sock, payload):
        sock.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        sock.flush()

    def _dispatch(self, req):
        if not isinstance(req, dict):
            return {"ok": False, "error": "INVALID_REQUEST"}
        if not secrets.compare_digest(str(req.get("token", "")), self.token):
            return {"ok": False, "error": "UNAUTHORIZED"}
        command = req.get("command")

        if command == "health":
            state = self.ocx.connection_state()
            return {"ok": True, "connected": state == 1, "connect_state": state, "server_time": now_iso()}

        if command == "ensure_connected":
            try:
                if self.ocx.connection_state() != 1:
                    self.ocx.login()
                state = self.ocx.connection_state()
                return {"ok": state == 1, "connected": state == 1,
                        "connect_state": state, "server_time": now_iso()}
            except Exception as exc:
                return {"ok": False, "connected": False,
                        "error": type(exc).__name__, "message": str(exc),
                        "server_time": now_iso()}

        if command in ("get_price", "get_prices"):
            if self.ocx.connection_state() != 1:
                return {"ok": False, "error": "KIWOOM_DISCONNECTED"}
            codes = [req.get("code")] if command == "get_price" else req.get("codes")
            if not isinstance(codes, list) or not codes or len(codes) > MAX_CODES:
                return {"ok": False, "error": "INVALID_CODES", "max_codes": MAX_CODES}
            normalized = []
            for code in codes:
                code = str(code).strip()
                code = code.upper()
                if code.isdigit() and len(code) <= 6:
                    code = code.zfill(6)
                elif not re.fullmatch(r"[0-9A-Z]{6}", code):
                    return {"ok": False, "error": "INVALID_CODE", "code": code}
                normalized.append(code)
            rows = []
            for code in normalized:
                raw = self.ocx.master_last_price(code)
                clean = raw.replace(",", "").strip()
                try:
                    price = int(clean) if clean else None
                except ValueError:
                    price = None
                rows.append({"code": code, "raw": raw, "price": price,
                             "valid": price is not None and price > 0})
            return {"ok": True, "count": len(rows), "results": rows, "server_time": now_iso()}

        if command == "shutdown":
            # Explicitly authenticated local command; application exits after response is queued.
            QTimer.singleShot(150, QApplication.instance().quit)
            return {"ok": True, "message": "shutdown_requested"}

        return {"ok": False, "error": "UNKNOWN_COMMAND"}


def main():
    parser = argparse.ArgumentParser(description="Kiwoom resident OCX service (prototype)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--login-timeout", type=int, default=180)
    parser.add_argument("--token", default="", help="shared local client token; random token is generated when omitted")
    args = parser.parse_args()

    if args.host != "127.0.0.1":
        parser.error("보안상 host는 127.0.0.1만 허용합니다.")
    if not (1024 <= args.port <= 65535):
        parser.error("port는 1024~65535 범위여야 합니다.")

    app = QApplication(sys.argv)
    token = args.token or secrets.token_urlsafe(24)

    try:
        ocx = KiwoomOCX(args.login_timeout)
    except Exception as exc:
        print(f"[ERROR] {type(exc).__name__}: {exc}", flush=True)
        return 3

    server = LocalJsonServer(ocx, token)
    if not server.listen(QHostAddress.LocalHost, args.port):
        print(f"[ERROR] 로컬 서버 시작 실패: {server.errorString()}", flush=True)
        return 4

    print("=" * 60, flush=True)
    print("KIWOOM RESIDENT SERVICE READY", flush=True)
    print(f"Address : 127.0.0.1:{args.port}", flush=True)
    print(f"Token   : {token}", flush=True)
    print("Login is requested by P2 when collection starts; keep this process running.", flush=True)
    print("Stop with Ctrl+C or authenticated shutdown command.", flush=True)
    print("=" * 60, flush=True)

    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
