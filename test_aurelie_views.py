"""Contrôle de fin de tâche d'Aurélie dans la VRAIE fenêtre : elle ouvre la page touchée, DESCEND jusqu'à la zone modifiée et envoie plusieurs vues
(là où ça a changé, mobile, page entière) dans la discussion, avec leurs vignettes dans l'activité. Sans micro, sans Claude, sans modèle local.
Lancer : .venv\\Scripts\\python.exe test_aurelie_views.py"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="jav_"))
import config

config.data_dir = lambda: work
import sessions

sessions.projects_root = lambda: work / "claude-projects"

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv[:1])
import listener

listener.Listener.start = lambda self: None
import webwindow

fails = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "ECHEC ") + name + ("" if cond else "  " + str(detail)))
    if not cond:
        fails.append(name)


EV = []
_orig = webwindow.Bridge.emit
webwindow.Bridge.emit = lambda self, ev: (EV.append(ev), _orig(self, ev))[1]

site = work / "site"
site.mkdir()
page = site / "wiki.html"
page.write_text("""<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Wiki</title></head>
<body style="margin:0;font-family:Arial"><header style="background:#14213d;color:#fff;padding:20px;font-size:26px">LE WIKI</header>
<div style="height:2600px;background:#eeeeee;padding:20px">Beaucoup de texte au-dessus de la zone modifiée…</div>
<section id="zone-test" style="background:#ff0000;color:#fff;height:300px;padding:20px;font-size:28px">ZONE MODIFIÉE</section>
<div style="height:1500px;background:#dddddd"></div></body></html>""", encoding="utf-8")

cfg = config.Config.load()
for k, v in dict(workdir=str(site), local_enabled=True, voice_enabled=False, wake_words_enabled=False, remote_enabled=False,
                 psy_enabled=False, follow_check=True, follow_views=True).items():
    cfg.set(k, v)
win = webwindow.WebJimmyWindow(cfg)
win.show()


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def js(code):
    box = {}
    win.view.page().runJavaScript(code, 0, lambda r: box.__setitem__("r", r))
    t = time.time()
    while "r" not in box and time.time() - t < 10:
        app.processEvents()
        time.sleep(0.005)
    return box.get("r")


def red_share(path):
    img = QImage(path)
    n = hit = 0
    for y in range(0, img.height(), 6):
        for x in range(0, img.width(), 6):
            c = img.pixelColor(x, y)
            n += 1
            hit += 1 if (c.red() > 200 and c.green() < 60 and c.blue() < 60) else 0
    return hit / max(1, n)


pump(3)
EV.clear()
t = threading.Thread(target=win._aurelie_check, args=([str(page)], [str(page)], [], ["#zone-test"]), daemon=True)
t.start()
t0 = time.time()
while t.is_alive() and time.time() - t0 < 120:
    pump(0.1)
pump(1.0)

imgs = [e for e in EV if e.get("t") == "image"]
caps = [e["caption"] for e in imgs]
check("elle envoie plusieurs vues dans la discussion (là où ça a changé, mobile, page entière)", len(imgs) == 3, caps)
check("1re vue : précisée « au niveau de la modification »", imgs and "niveau de la modification" in imgs[0]["caption"], caps)
check("2e vue : le rendu mobile (390 px)", len(imgs) > 1 and "mobile" in imgs[1]["caption"].lower() and "390" in imgs[1]["caption"], caps)
check("3e vue : la page entière", len(imgs) > 2 and "entière" in imgs[2]["caption"].lower(), caps)
if imgs:
    f0 = imgs[0]["file"]
    share = red_share(f0)
    check("la page est DESCENDUE jusqu'à la zone modifiée (la zone rouge est dans la capture)", share > 0.03, f"part de rouge : {share:.3f}")
if len(imgs) > 1:
    w = QImage(imgs[1]["file"]).width()
    check("la vue mobile est bien étroite", w < 700, w)
if len(imgs) > 2:
    h = QImage(imgs[2]["file"]).height()
    check("la page entière est bien plus haute qu'un écran", h > 3000, h)
box = {}
win._live._page.runJavaScript("document.querySelectorAll('[data-aur-hl]').length", 0, lambda r: box.__setitem__("n", r))
pump(0.5)
check("le cadre pointillé posé sur la zone est retiré après les captures", box.get("n") == 0, box)
pump(0.8)
check("les vignettes de ces vues sont dans l'activité en direct", js('document.querySelectorAll("#feed .feed-row.img").length') >= 3)
msgs = [e for e in EV if e.get("t") == "dialog"]
check("elle résume dans un message à Jimmy, avec le nombre de captures", any("captures sont dans la discussion" in (e.get("text") or "") for e in msgs) or any("3 captures" in (e.get("text") or "") for e in EV), [e.get("text", "")[:80] for e in EV if e.get("t") in ("dialog", "msg")][-3:])

print("\nRESULTAT :", "TOUT EST OK" if not fails else f"{len(fails)} ECHEC(S) : {fails}")
os._exit(1 if fails else 0)
