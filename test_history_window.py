"""Historique à la demande dans la VRAIE fenêtre (vraie page, vrai pont Python <-> page, données isolées, sans micro ni Claude) :
on ouvre une longue discussion, seule la fin s'affiche, on remonte, les anciens messages se posent au-dessus et la page reste fluide.
Lancer : .venv\\Scripts\\python.exe test_history_window.py"""
import json
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="jhw_"))
import config

config.data_dir = lambda: work
import sessions

sessions.projects_root = lambda: work / "claude-projects"       # ne touche pas aux vraies discussions de Claude Code

from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv[:1])
import listener

listener.Listener.start = lambda self: None
import extras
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
cfg = config.Config.load()
for k, v in dict(workdir=str(site), local_enabled=False, voice_enabled=False, wake_words_enabled=False, remote_enabled=False,
                 psy_enabled=False, ctx_auto=False, follow_check=False).items():
    cfg.set(k, v)

T0 = time.time() - 50000


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


folder = sessions.project_dir(str(site))
folder.mkdir(parents=True, exist_ok=True)
lines = []
for i in range(150):
    lines.append({"type": "user", "timestamp": iso(T0 + i * 30), "message": {"content": f"Question numéro {i}"}})
    lines.append({"type": "assistant", "timestamp": iso(T0 + i * 30 + 5), "message": {"content": [{"type": "text", "text": f"Réponse numéro {i}. " + "texte " * 30}]}})
(folder / "longue.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")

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


pump(3)                                                    # la page se charge, le pont se connecte
EV.clear()
win.switch_session("longue")
pump(2.5)
more = [e for e in EV if e.get("t") == "hist_more"]
n_msgs = js('document.querySelectorAll("#chat .msg").length')
check("ouverture d'une discussion de 300 messages : seule la fin est dans la page", 0 < n_msgs <= 70, n_msgs)
check("l'interface est prévenue qu'il y a des messages plus anciens", more and more[-1]["n"] > 200, more[-1:] if more else "aucun événement")
check("le bandeau « Charger les messages plus anciens » est affiché", js('!!document.querySelector("#older")'))
check("le plus récent est en bas", "Réponse numéro 149" in (js('[...document.querySelectorAll("#chat .msg")].pop().textContent') or ""))

# remonter vraiment : molette vers le haut jusqu'en haut -> la page demande, Python répond, le lot se pose au-dessus
js('chat.style.scrollBehavior = "auto"; chat.scrollTop = 600; null')
pump(0.3)
EV.clear()
js('chat.scrollTop = 40; null')
pump(2.5)
check("remonter près du haut déclenche le chargement par le vrai pont", any(e.get("t") == "hist_begin" for e in EV) and any(e.get("t") == "hist_end" for e in EV))
n2 = js('document.querySelectorAll("#chat .msg").length')
check("un lot de messages plus anciens est maintenant dans la page", n2 > n_msgs + 30, f"{n_msgs} -> {n2}")
first = js('document.querySelector("#chat .msg").textContent')
check("le plus ancien chargé est juste sous le bandeau, plus vieux qu'avant", "Question numéro" in first and "numéro 149" not in first)

# on continue à remonter jusqu'au début
for _ in range(12):
    js('chat.style.scrollBehavior = "auto"; chat.scrollTop = 30; null')
    pump(0.8)
    js('chat.scrollTop = 0; null')
    pump(0.6)
total = js('document.querySelectorAll("#chat .msg").length')
check("on arrive au tout début : les 300 messages sont là", total == 300, total)
check("« Début de la discussion » affiché", "Début" in (js('(document.querySelector("#older") || {}).textContent') or ""))
check("tout au début : « Question numéro 0 » est le premier message", "Question numéro 0" == (js('document.querySelector("#chat .msg").textContent') or "").strip())

# ---------------------------------------------------------------- Jimmy envoie une image DIRECTEMENT dans la discussion (commande « show »)
from PySide6.QtGui import QColor, QImage

from brain import live

img = QImage(640, 360, QImage.Format_RGB32)
img.fill(QColor("#3355aa"))
png = work / "rendu test.png"
img.save(str(png), "PNG")
EV.clear()
res = live.show_image(str(png), "Rendu de test", "jimmy")
pump(1.2)
ev_img = [e for e in EV if e.get("t") == "image"]
check("show : l'image part dans la discussion, étiquetée Jimmy", res.get("ok") and ev_img and ev_img[-1]["who"] == "jimmy" and ev_img[-1]["name"] == "Jimmy", res)
check("show : une vignette apparaît aussi dans l'activité en direct", js('document.querySelectorAll("#feed .feed-row.img").length') >= 1)
check("show : une copie est gardée avec les captures", Path(res["file"]).is_file() and Path(res["file"]).parent == live.captures_dir())
check("show : l'image est dans la page, avec son étiquette « JIMMY · IMAGE »", "JIMMY · IMAGE" in (js('(document.querySelector("#chat .msg.image:last-of-type b") || {}).textContent') or "") or js('[...document.querySelectorAll("#chat .msg.image b")].some(b => b.textContent.includes("JIMMY"))'))
check("show : l'image est réellement affichée (chargée, non cassée)", js('(() => { const i = [...document.querySelectorAll("#chat .msg.image img")].pop(); return !!i && i.complete && i.naturalWidth === 640; })()'))
check("show : une image qui n'en est pas une est refusée", not live.show_image(str(site), "x").get("ok") and not live.show_image(str(work / "config.php"), "x").get("ok"))
win._clear_chat()
win._render_session("longue", 40)
pump(1.5)
check("show : l'image revient à la réouverture de la discussion", js('document.querySelectorAll("#chat .msg.image").length') >= 1)
check("show : et sa vignette revient dans l'activité", js('document.querySelectorAll("#feed .feed-row.img").length') >= 1)

# vignette d'une page ouverte par Aurélie : dans l'activité seulement, pas dans la discussion
EV.clear()
win._on_live_thumb(str(png), "https://exemple.org/doc/", "Wiki")
pump(0.6)
check("vignette de page : dans l'activité, pas dans la discussion", any(e.get("t") == "feed_image" for e in EV) and not any(e.get("t") == "image" for e in EV))

win._leaving_session() if hasattr(win, "_leaving_session") else None
print("\nRESULTAT :", "TOUT EST OK" if not fails else f"{len(fails)} ECHEC(S) : {fails}")
import os

os._exit(1 if fails else 0)
