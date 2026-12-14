"""Test réel de la page mobile dans Chrome (sans interface) : images dans la discussion, bouton galerie, messages Jimmy / IA locale.

Usage : .venv\\Scripts\\python.exe test_mobile_browser.py [image.png]
"""
import asyncio
import hashlib
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import aiohttp

import remote

TOKEN = "t" * 40
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT, DBG = 8799, 9333
IMG = sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\minec\br_work\armes_evt\out\apercu.png"


class H:
    gal: list = []

    def remote_snapshot(self):
        return {"state": "idle", "busy": False, "pc": "PC-test", "workdir": "", "sessions": [], "current": ""}

    def remote_gallery(self):
        return list(self.gal)


class Cdp:
    def __init__(self, ws):
        self.ws, self.n = ws, 0

    async def call(self, method, **params):
        self.n += 1
        await self.ws.send_json({"id": self.n, "method": method, "params": params})
        while True:
            m = await self.ws.receive_json(timeout=20)
            if m.get("id") == self.n:
                if "error" in m:
                    raise RuntimeError(m["error"])
                return m.get("result", {})

    async def js(self, expr):
        r = await self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"])
        return r["result"].get("value")


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    h = H()
    srv = remote.RemoteServer({"remote_port": PORT}.__class__ and type("C", (), {"get": lambda s, k, d=None: {"remote_port": PORT}.get(k, d)})(), h)
    srv._path = tmp / "devices.json"
    srv._devices = [{"id": "d1", "name": "test", "created": 0, "hash": hashlib.sha256(TOKEN.encode()).hexdigest()}]
    assert srv.start(bind_all=False), srv.error
    h.gal = [srv.image_event(IMG, "ancienne image", "jimmy")]
    srv.emit(srv.image_event(IMG, "avant la connexion", "jimmy"))      # doit être rejouée à la connexion
    chrome = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={DBG}", f"--user-data-dir={tmp / 'prof'}",
                               "--window-size=390,800", "--no-first-run", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    res = {}
    try:
        for _ in range(40):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{DBG}/json"))
                tab = [t for t in tabs if t["type"] == "page"][0]
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        else:
            raise RuntimeError("Chrome ne démarre pas")

        async def run():
            async with aiohttp.ClientSession() as s, s.ws_connect(tab["webSocketDebuggerUrl"], max_msg_size=0) as ws:
                c = Cdp(ws)
                await c.call("Page.enable")
                await c.call("Page.navigate", url=f"http://127.0.0.1:{PORT}/")
                await asyncio.sleep(1.5)
                await c.js(f"localStorage.setItem('jimmy.token', JSON.stringify('{TOKEN}')); location.reload()")
                await asyncio.sleep(3)
                res["connected"] = await c.js("document.querySelector('#status').textContent")
                # événements en direct
                srv.emit({"type": "message", "role": "assistant", "text": "Salut, c'est Jimmy."})
                srv.emit({"type": "message", "role": "local", "text": "Moi c'est l'IA locale.", "name": "Aurélie", "color": "#4ade80"})
                srv.emit(srv.image_event(IMG, "en direct", "local"))
                await asyncio.sleep(2)
                res["bubbles"] = await c.js("[...document.querySelectorAll('#chat .m')].map(e => e.className + ' | ' + (e.querySelector('.who')?.textContent || ''))")
                res["images_loaded"] = await c.js("[...document.querySelectorAll('#chat .m.image img')].map(i => i.complete && i.naturalWidth > 0)")
                # bouton galerie
                await c.js("document.querySelector('#btn-gallery').click()")
                await asyncio.sleep(1.5)
                res["gallery_open"] = await c.js("!document.querySelector('#gallery').hidden")
                res["gallery_imgs"] = await c.js("[...document.querySelectorAll('#gallery-grid img')].map(i => i.complete && i.naturalWidth > 0)")
                shot = await c.call("Page.captureScreenshot", format="png")
                import base64
                (tmp / "galerie.png").write_bytes(base64.b64decode(shot["data"]))
                await c.js("document.querySelector('#btn-gclose').click()")
                await asyncio.sleep(0.5)
                shot = await c.call("Page.captureScreenshot", format="png")
                (tmp / "discussion.png").write_bytes(base64.b64decode(shot["data"]))
                res["shots"] = str(tmp)

        asyncio.run(run())
    finally:
        chrome.terminate()
        srv.stop()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    ok = (res.get("images_loaded") and all(res["images_loaded"]) and len(res["images_loaded"]) >= 2 and res.get("gallery_open")
          and res.get("gallery_imgs") and all(res["gallery_imgs"]))
    print("OK" if ok else "ÉCHEC")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
