"""Historique à la demande, côté PAGE (vrai Chromium via Qt WebEngine) : le lot de messages anciens se pose AU-DESSUS, tu restes exactement
où tu lisais, le bandeau « Charger les messages plus anciens » apparaît / disparaît, et remonter déclenche le chargement.
Lancer : .venv\\Scripts\\python.exe test_history_ui.py"""
import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv[:1])
fails = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "ECHEC ") + name + ("" if cond else "  " + str(detail)))
    if not cond:
        fails.append(name)


view = QWebEngineView()
view.resize(1100, 700)
page = QWebEnginePage(view)
view.setPage(page)
loaded = {"ok": None}
page.loadFinished.connect(lambda ok: loaded.__setitem__("ok", ok))
view.show()
page.load(QUrl.fromLocalFile(str(Path(__file__).parent / "webui" / "index.html")))
t0 = time.time()
while loaded["ok"] is None and time.time() - t0 < 20:
    app.processEvents()
    time.sleep(0.02)
check("la page se charge", loaded["ok"])


def js(code, wait=0.0):
    box = {}
    if code.rstrip().endswith(";"):
        code += chr(10) + "null"      # une suite d'instructions : rien à rapporter (un résultat non sérialisable bloquerait le retour)
    page.runJavaScript(code, 0, lambda r: box.__setitem__("r", r))
    t = time.time()
    while "r" not in box and time.time() - t < 10:
        app.processEvents()
        time.sleep(0.005)
    end = time.time() + wait / 1000.0              # `wait` en millisecondes
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    return box.get("r")


def ev(**kw):
    return "onEvent(%s);" % json.dumps(kw, ensure_ascii=False)


js("window.__calls = []; call = function (n) { window.__calls.push(n); };")      # on écoute ce que la page demande à Python
js("clearChat();")
fill = "".join(ev(t="msg", role="user" if i % 2 == 0 else "assistant", text=f"Message récent {i} " + "mot " * 40, label="JIMMY", color="") for i in range(60))
js(fill + ev(t="hist_more", n=120), 600)

check("120 messages plus anciens annoncés : le bandeau est là, en premier", js('(() => { const b = document.querySelector("#older"); return !!b && b === chat.firstElementChild; })()'))
check("le bandeau propose de charger", "plus anciens" in (js('document.querySelector("#older span").textContent') or ""))
check("on arrive en bas de la discussion", js("chat.scrollHeight - chat.scrollTop - chat.clientHeight < 90"), js("[chat.scrollHeight, chat.scrollTop, chat.clientHeight].join()"))
js("window.__calls.length = 0;")

# on remonte vers le haut en lisant : le chargement est demandé tout seul
js("chat.style.scrollBehavior = 'auto'; chat.scrollTop = 1500;", 150)
js("chat.scrollTop = 120;", 250)
check("remonter près du haut demande le lot suivant à Python", "loadOlder" in js("JSON.stringify(window.__calls)"), js("JSON.stringify(window.__calls)"))
check("pendant le chargement, le bandeau indique « Chargement »", "Chargement" in (js('document.querySelector("#older span").textContent') or ""))

# Python répond : un lot de 40 anciens messages (et une image, et un dialogue) posés au-dessus
js("chat.scrollTop = 300; window.__calls.length = 0;", 150)
anchor = js('(() => { const m = [...chat.querySelectorAll(".msg")][0]; const r = m.getBoundingClientRect(); return JSON.stringify({ t: m.textContent.slice(0, 30), y: r.top }); })()')
anchor = json.loads(anchor)
batch = ev(t="hist_begin")
batch += "".join(ev(t="msg", role="user" if i % 2 == 0 else "assistant", text=f"Message ancien {i} " + "mot " * 40, label="JIMMY", color="") for i in range(38))
batch += ev(t="image", src="", file="x.png", caption="Rendu ancien", who="local", name="Aurélie", replay=True, missing=True)
batch += ev(t="dialog", **{"from": "local", "to": "jimmy", "who": "Aurélie", "whom": "Jimmy", "text": "Dialogue ancien"})
batch += ev(t="hist_end") + ev(t="hist_more", n=80)
js(batch, 400)
moved = json.loads(js('(() => { const m = [...chat.querySelectorAll(".msg")].find(x => x.textContent.startsWith(%s)); const r = m.getBoundingClientRect(); return JSON.stringify({ y: r.top }); })()' % json.dumps(anchor["t"])))
check("tu restes exactement où tu lisais (le message de départ n'a pas bougé à l'écran)", abs(moved["y"] - anchor["y"]) < 3, f"{anchor['y']} -> {moved['y']}")
order = js('JSON.stringify([...chat.children].slice(0, 4).map(e => e.id || e.className.split(" ").slice(0, 2).join(".")))')
check("le bandeau reste tout en haut, suivi des messages anciens", json.loads(order)[0] == "older" and "msg" in json.loads(order)[1], order)
first_old = js('chat.children[1].textContent')
check("le plus ancien du lot est juste sous le bandeau", "Message ancien 0" in first_old, first_old[:40])
check("l'ordre est chronologique : ancien, ancien... puis les récents", js('(() => { const t = [...chat.querySelectorAll(".msg")].map(e => e.textContent); return t.findIndex(x => x.includes("Message ancien 37")) < t.findIndex(x => x.includes("Message récent 0")); })()'))
check("l'image ancienne et le dialogue sont rangés dans le lot", js('!!chat.querySelector(".msg.image") && !!chat.querySelector(".msg.dialog")'))
check("le bandeau annonce encore des messages", js('document.querySelector("#older").classList.contains("end")') is False and js("H.n") == 80)
check("aucun défilement forcé vers le bas pendant le lot", js("chat.scrollHeight - chat.scrollTop - chat.clientHeight > 300"))

# le dernier lot : plus rien à charger
js(ev(t="hist_begin") + ev(t="msg", role="user", text="Tout premier message") + ev(t="hist_end") + ev(t="hist_more", n=0), 200)
check("tout en haut : « Début de la discussion »", "Début" in (js('document.querySelector("#older") && document.querySelector("#older").textContent') or ""))
js("window.__calls.length = 0; chat.scrollTop = 800;", 100)
js("chat.scrollTop = 50;", 200)
check("plus rien à charger : remonter ne demande plus rien", "loadOlder" not in js("JSON.stringify(window.__calls)"))

# un message neuf arrive pendant que tu lis les anciens : tu n'es pas ramené en bas, mais le bouton « bas » apparaît
js("chat.scrollTop = 300;", 150)
js(ev(t="msg", role="assistant", text="Nouvelle réponse en direct", label="JIMMY", color=""), 200)
check("un message neuf n'arrache pas la lecture", js("chat.scrollHeight - chat.scrollTop - chat.clientHeight > 300"))

# changer de discussion remet tout à zéro
js(ev(t="clear"), 100)
check("changer de discussion : plus de bandeau, plus d'état", js('!document.querySelector("#older") && H.n === 0 && !S.into'))

# discussion courte, qui ne remplit pas l'écran, avec des anciens : la page remonte toute seule
js("window.__calls.length = 0;")
js(ev(t="msg", role="user", text="court") + ev(t="hist_more", n=30), 300)
check("écran pas rempli et des anciens disponibles : chargement automatique", "loadOlder" in js("JSON.stringify(window.__calls)"), js("JSON.stringify(window.__calls)"))

print("\nRESULTAT :", "TOUT EST OK" if not fails else f"{len(fails)} ECHEC(S) : {fails}")
sys.exit(1 if fails else 0)
