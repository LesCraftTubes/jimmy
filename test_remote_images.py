"""Test de bout en bout : une image envoyée dans la discussion arrive sur le téléphone (WebSocket + /api/img)."""
import asyncio
import hashlib
import sys
import tempfile
import time
from pathlib import Path

import aiohttp

import remote
from version import __version__

TOKEN = "t" * 40


class Cfg(dict):
    def get(self, k, d=None):
        return super().get(k, d)


class H:
    def remote_snapshot(self):
        return {"state": "idle", "busy": False, "pc": "x", "workdir": "", "sessions": [], "current": ""}

    def remote_gallery(self):
        return []


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    png = tmp / "img.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    srv = remote.RemoteServer(Cfg(remote_port=8799), H())
    srv._path = tmp / "devices.json"
    srv._devices = [{"id": "d1", "name": "test", "created": 0, "hash": hashlib.sha256(TOKEN.encode()).hexdigest()}]
    assert srv.start(bind_all=False), srv.error
    time.sleep(0.5)
    res = {}

    async def run():
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect("http://127.0.0.1:8799/ws") as ws:
                await ws.send_json({"type": "auth", "token": TOKEN})
                hello = await ws.receive_json(timeout=5)
                res["hello"] = hello.get("type")
                res["hello_v"] = hello.get("version")
                ev = srv.image_event(str(png), "légende", "jimmy")
                srv.emit(ev)
                got = await ws.receive_json(timeout=5)
                res["live"] = got
            async with s.get(f"http://127.0.0.1:8799/api/img/{res['live']['id']}?k={TOKEN}") as r:
                res["img_status"] = r.status
                res["img_len"] = len(await r.read())
            async with s.get(f"http://127.0.0.1:8799/api/img/{res['live']['id']}?k=mauvais") as r:
                res["img_bad"] = r.status
            async with s.get("http://127.0.0.1:8799/app.js") as r:
                js = await r.text()
                res["js_ok"] = r.status == 200 and f"const BUILD = '{__version__}'" in js and "addImage" in js

    try:
        asyncio.run(run())
    finally:
        srv.stop()
    print(res)
    ok = res.get("hello") == "hello" and res["live"].get("type") == "image" and res["img_status"] == 200 and res["img_len"] == 72 and res["img_bad"] == 401 and res["hello_v"] == __version__ and res["js_ok"]
    print("OK" if ok else "ÉCHEC")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
