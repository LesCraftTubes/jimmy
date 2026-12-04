"""Historique à la demande : on n'affiche que la fin d'une discussion, le reste se charge quand on remonte (comme sur Discord),
et la reprise de contexte (discussion presque pleine remplacée par une nouvelle) ne fait perdre AUCUN ancien message."""
import json
import sys
import tempfile
import time
import types
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

work = Path(tempfile.mkdtemp(prefix="jhist_"))
import config

config.data_dir = lambda: work
import extras
import sessions

fails = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "ECHEC"), name, "" if cond else detail)
    if not cond:
        fails.append(name)


wd = str(work / "proj")
Path(wd).mkdir()
T0 = time.time() - 100000


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def write_session(sid, n, start, tag):
    """Une discussion de n échanges (question + réponse), horodatés à partir de `start`."""
    folder = sessions.project_dir(wd)
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    for i in range(n):
        t = start + i * 20
        lines.append({"type": "user", "timestamp": iso(t), "message": {"content": f"{tag} question {i}"}})
        lines.append({"type": "assistant", "timestamp": iso(t + 5), "message": {"content": [{"type": "text", "text": f"{tag} réponse {i}"}]}})
    (folder / f"{sid}.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")


import window as W

log = []


def make_window(sid):
    me = SimpleNamespace(bridge=SimpleNamespace(workdir=lambda: wd, session_id=sid), _replaying=False, _remote_quiet=False, _hist=None,
                         _extras_sid=sid, add_system=lambda t: log.append(("system", t)),
                         add_message=lambda role, text: log.append(("msg", role, text)),
                         add_dialog=lambda f, t, x: log.append(("dialog", x)),
                         _replay_xfer=lambda it: None, _replay_image=lambda it: log.append(("image", it.get("caption"))),
                         _replay_feed=lambda s: None)
    me._current_sid = lambda: sid
    me._replay_item = lambda it: W.JimmyWindow._replay_item(me, it)
    for n in ("_history_items", "_emit_items", "_render_session", "load_older", "_archive_session"):
        setattr(me, n, types.MethodType(getattr(W.JimmyWindow, n), me))
    me._hist_state = lambda n: log.append(("hist", n))
    me._hist_batch = lambda b: log.append(("batch", b))
    return me


# ---------------------------------------------------------------- une longue discussion : seule la fin est affichée
write_session("long-1", 100, T0, "A")                    # 200 messages
extras.add("long-1", "image", file="x.png", caption="Rendu au milieu", who="local")
me = make_window("long-1")
W.JimmyWindow._render_session(me, "long-1", 40)
shown = [e for e in log if e[0] == "msg"]
check("ouverture : seulement la fin est affichée (40 éléments, pas 200)", 38 <= len(shown) <= 41, str(len(shown)))
check("ouverture : le dernier message est le plus récent", shown[-1][2] == "A réponse 99")
check("ouverture : l'interface sait qu'il reste des messages plus anciens", ("hist", 161) in log or any(e[0] == "hist" and e[1] > 100 for e in log))

log.clear()
me.load_older(40)
msgs = [e[2] for e in log if e[0] == "msg"]
check("remonter : un lot est chargé entre deux repères begin/end", ("batch", True) in log and ("batch", False) in log and log.index(("batch", True)) < log.index(("batch", False)))
check("remonter : ce sont des messages PLUS anciens, dans l'ordre", msgs == sorted(msgs, key=lambda m: (int(m.split()[-1]), 0 if "question" in m else 1)) and "A réponse 99" not in msgs)
check("remonter : le téléphone ne reçoit pas ces vieux messages", me._remote_quiet is False)
n_loaded = len(msgs)
for _ in range(10):
    me.load_older(40)
allm = [e for e in log if e[0] == "msg"]
check("on peut remonter jusqu'au tout début (200 messages au total)", len(allm) + 40 >= 200 - 2, str(len(allm)))
check("tout en haut : l'interface est prévenue qu'il n'en reste plus", [e for e in log if e[0] == "hist"][-1] == ("hist", 0))
check("aucun message n'est affiché deux fois", len(set((e[1], e[2]) for e in allm)) == len(allm))

# ---------------------------------------------------------------- reprise de contexte : les anciens messages suivent la nouvelle discussion
write_session("old-1", 30, T0, "OLD")                   # l'ancienne, presque pleine
extras.add("old-1", "dialog", frm="local", to="jimmy", text="Message d'Aurélie dans l'ancienne")
src = make_window("old-1")
src._extras_sid = "old-1"
W.JimmyWindow._archive_session(src, "old-1")
check("reprise : les messages de l'ancienne sont archivés", len(extras.load_archive("old-1")) == 60)
W.JimmyWindow._archive_session(src, "old-1")
check("reprise : archiver deux fois ne crée pas de doublon", len(extras.load_archive("old-1")) == 60)
write_session("new-1", 5, T0 + 100000 - 50000 + 50000, "NEW")   # la nouvelle, plus récente
extras.bind("new-1", "old-1")
sessions.delete_session(wd, "old-1", trash=True)          # l'ancienne est supprimée une fois la nouvelle confirmée
check("reprise : l'ancienne discussion est bien supprimée", not (sessions.project_dir(wd) / "old-1.jsonl").exists())
check("reprise : son archive a suivi la nouvelle", len(extras.load_archive("new-1")) == 60)
log.clear()
me2 = make_window("new-1")
W.JimmyWindow._render_session(me2, "new-1", 12)
first = [e for e in log if e[0] == "msg"]
check("reprise : la nouvelle ne montre d'abord que sa fin", first[-1][2] == "NEW réponse 4")
for _ in range(10):
    me2.load_older(40)
texts = [e[2] for e in log if e[0] == "msg"]
check("reprise : en remontant, on retrouve les messages de l'ANCIENNE discussion", "OLD question 0" in texts and "OLD réponse 29" in texts)
check("reprise : et le message d'Aurélie de l'ancienne aussi", ("dialog", "Message d'Aurélie dans l'ancienne") in log)
doc, cur, inb = [], [], False          # ce que l'écran montre : chaque lot de messages anciens est posé AU-DESSUS de ce qui est déjà là
for e in log:
    if e == ("batch", True):
        cur, inb = [], True
    elif e == ("batch", False):
        doc, inb = cur + doc, False
    elif e[0] == "msg":
        (cur if inb else doc).append(e[2])
check("reprise : ordre chronologique conservé à l'écran (anciens en haut, récents en bas)", doc.index("OLD question 0") < doc.index("OLD réponse 29") < doc.index("NEW question 0") < doc.index("NEW réponse 4"))

# ---------------------------------------------------------------- chaîne de reprises : tout suit encore
write_session("new-2", 3, T0 + 200000, "NEWER")
extras.archive("new-1", sessions.load_timeline(wd, "new-1"))
extras.bind("new-2", "new-1")
arch = extras.load_archive("new-2")
check("deux reprises de suite : 60 anciens + 10 du milieu archivés", len(arch) == 70, str(len(arch)))

# ---------------------------------------------------------------- le nettoyage ne supprime pas ce qui s'affiche dans la conversation
for i in range(900):
    extras.add("big-1", "work", phase="say", text=f"ligne {i}")
for i in range(300):
    extras.add("big-1", "image", file=f"i{i}.png", caption=str(i), who="local")
extras.trim("big-1")
kinds = [i["kind"] for i in extras.load("big-1", limit=None)]
check("nettoyage : les images de la conversation sont toutes gardées", kinds.count("image") == 300, str(kinds.count("image")))
check("nettoyage : le fil d'activité est limité", kinds.count("work") <= extras.MAX_ITEMS, str(kinds.count("work")))

# ---------------------------------------------------------------- reprises faites AVANT l'archivage : récupérées dans la corbeille (même nom)
write_session("trash-1", 10, T0 + 300000, "CORBEILLE")
sessions.set_name("trash-1", "Projet Lune", manual=True)
sessions.delete_session(wd, "trash-1", trash=True)
folder = sessions.project_dir(wd)
resume = sessions.mini_message("Projet Lune", "finir la fusée")
lines = [{"type": "user", "timestamp": iso(T0 + 300000 + 10 * 20 + 30), "message": {"content": resume}},
         {"type": "assistant", "timestamp": iso(T0 + 300000 + 10 * 20 + 40), "message": {"content": [{"type": "text", "text": "SUITE réponse 0"}]}},
         {"type": "user", "timestamp": iso(T0 + 300000 + 10 * 20 + 60), "message": {"content": "SUITE question 1"}}]
(folder / "resume-1.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
me3 = make_window("resume-1")
items = me3._history_items("resume-1")
txts = [i[2] for i in items if i[0] == "msg"]
check("ancienne reprise : les messages de la discussion supprimée reviennent depuis la corbeille", "CORBEILLE question 0" in txts and "CORBEILLE réponse 9" in txts, txts[:3])
check("ancienne reprise : dans l'ordre, avant la suite", txts.index("CORBEILLE réponse 9") < txts.index("SUITE réponse 0"))
check("ancienne reprise : le message technique de reprise n'est pas affiché", not any("Reprise de contexte" in t for t in txts))
n_before = len(extras.load_archive("resume-1"))
sessions.recover_parents(wd, "resume-1")
check("ancienne reprise : la récupération ne se refait pas (pas de doublon)", len(extras.load_archive("resume-1")) == n_before == 20)

print("\nRESULTAT :", "TOUT EST OK" if not fails else f"{len(fails)} ECHEC(S) : {fails}")
sys.exit(1 if fails else 0)
