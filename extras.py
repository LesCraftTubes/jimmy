"""Ce qui s'affiche dans la fenêtre SANS être dans le fichier de la discussion de Claude, gardé PAR DISCUSSION pour revenir à la réouverture :

- `image`  : une capture montrée dans la conversation (chemin, légende, qui l'a prise)
- `local`  : une réponse d'Aurélie (l'IA locale)
- `dialog` : un message entre Aurélie et Jimmy
- `xfer`   : un passage de la main (Aurélie -> Jimmy, Jimmy -> Aurélie)
- `feed`   : une ligne du fil d'activité du panneau de droite (ce que fait Aurélie : page ouverte, clic, capture...)
- `work`   : ce que fait Jimmy en direct (fichier lu, modifié, commande lancée, avec le détail)

Un fichier par discussion dans `<données>/extras/<id>.jsonl` (une ligne = un élément, horodaté). Tant que la discussion n'a pas encore
d'identifiant (premier message en cours), les éléments attendent en mémoire, puis `bind()` les range. Quand une discussion en remplace une
autre (reprise de contexte), `bind(new, old)` recopie l'historique : rien ne se perd. Aucun secret n'est stocké : seulement ce qui était déjà affiché.
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
from pathlib import Path

MAX_ITEMS = 700          # au-delà, les plus anciens sont retirés
_ID = re.compile(r"^[\w-]+$")
_lock = threading.RLock()
_pending: list = []      # éléments en attente d'un identifiant de discussion
_pending_frame: dict = {}


LOCAL_PREFIX = "aurelie-"      # discussion qui n'existe QUE avec Aurélie (Claude n'y est pas encore intervenu)


def new_local_id() -> str:
    import uuid
    return LOCAL_PREFIX + uuid.uuid4().hex[:12]


def is_local(sid) -> bool:
    return str(sid or "").startswith(LOCAL_PREFIX)


def local_sessions(limit: int = 40) -> list:
    """Les discussions menées seulement avec Aurélie : [(id, titre, heure de dernière activité)], les plus récentes d'abord."""
    out = []
    try:
        files = sorted(_dir().glob(LOCAL_PREFIX + "*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    except OSError:
        return []
    for f in files:
        title = ""
        for it in load(f.stem, kinds=("user",)):
            title = " ".join(str(it.get("text", "")).split())[:70]
            break
        out.append((f.stem, title or "Discussion avec Aurélie", f.stat().st_mtime))
    return out


def _dir() -> Path:
    from config import data_dir
    d = data_dir() / "extras"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _file(sid: str) -> Path:
    if not _ID.match(sid or ""):
        raise ValueError("identifiant de discussion invalide")
    return _dir() / f"{sid}.jsonl"


def _clip(v, n: int = 1200):
    return v[:n] if isinstance(v, str) else v


def add(sid: str | None, kind: str, **data) -> dict:
    """Garde un élément. `sid` vide = discussion pas encore créée : il attend (voir bind)."""
    item = {"ts": time.time(), "kind": kind, **{k: _clip(v) for k, v in data.items()}}
    with _lock:
        if sid and not _ID.match(sid):
            return item                      # identifiant invalide : on ignore (rien n'est écrit, rien n'attend)
        if not sid:
            _pending.append(item)
            del _pending[:-MAX_ITEMS]
            return item
        try:
            with open(_file(sid), "a", encoding="utf-8") as f:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
        except OSError:
            pass
    return item


def drop_pending() -> None:
    """On change de discussion : ce qui attendait ne doit pas être rattaché à une autre."""
    with _lock:
        _pending.clear()
        _pending_frame.clear()


def load(sid: str | None, kinds=None, limit="auto") -> list:
    """Les éléments gardés, du plus ancien au plus récent (ceux de la discussion + ceux qui attendent encore, si c'est la discussion courante).
    `limit` : nombre maximum d'éléments rendus (les plus récents) ; None = tous ; « auto » = 5000 pour ce qui s'affiche dans la conversation, 700 sinon."""
    out = []
    if sid and _ID.match(sid):
        try:
            with open(_file(sid), encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            pass
    out.sort(key=lambda i: i.get("ts", 0))
    if kinds:
        out = [i for i in out if i.get("kind") in kinds]
    if limit == "auto":
        limit = MAX_SHOWN if kinds and all(k in SHOWN_KINDS for k in kinds) else MAX_ITEMS
    return out if limit is None else out[-limit:]


def bind(sid: str, old: str | None = None) -> None:
    """La discussion existe : range ce qui attendait, et recopie l'historique de l'ancienne discussion si celle-ci la remplace."""
    if not sid or not _ID.match(sid):
        return
    with _lock:
        moved = []
        if old and old != sid and _ID.match(old):
            moved = load(old, limit=None)
            carry_archive(sid, old)
            try:
                of = _file(old)
                if of.exists():
                    jpg = _dir() / f"{old}.jpg"
                    if jpg.exists() and not (_dir() / f"{sid}.jpg").exists():
                        jpg.replace(_dir() / f"{sid}.jpg")
                        mp = _dir() / f"{old}.frame.json"
                        if mp.exists():
                            mp.replace(_dir() / f"{sid}.frame.json")
            except OSError:
                pass
        items = moved + list(_pending)
        _pending.clear()
        if old and is_local(old):
            forget(old)               # la discussion avec Aurélie devient celle de Claude : un seul fil, rien en double
        if items:
            try:
                with open(_file(sid), "a", encoding="utf-8") as f:
                    for it in sorted(items, key=lambda i: i.get("ts", 0)):
                        f.write(json.dumps(it, ensure_ascii=False) + "\n")
            except OSError:
                pass
        if _pending_frame:
            save_frame(sid, **_pending_frame)
            _pending_frame.clear()
        trim(sid)


SHOWN_KINDS = ("image", "local", "user", "dialog", "xfer")     # ce qui s'affiche DANS la conversation : jamais perdu au nettoyage
MAX_SHOWN = 5000


def trim(sid: str) -> None:
    """Le fil d'activité (feed/work) est limité aux plus récents ; ce qui est affiché dans la conversation est gardé (bien plus longtemps)."""
    items = load(sid, limit=None)
    shown = [i for i in items if i.get("kind") in SHOWN_KINDS]
    other = [i for i in items if i.get("kind") not in SHOWN_KINDS]
    if len(other) <= MAX_ITEMS and len(shown) <= MAX_SHOWN:
        return
    keep = sorted(shown[-MAX_SHOWN:] + other[-MAX_ITEMS:], key=lambda i: i.get("ts", 0))
    try:
        with open(_file(sid), "w", encoding="utf-8") as f:
            for it in keep:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ archive des messages d'une discussion remplacée (reprise de contexte)
# Quand une discussion presque pleine est remplacée par une nouvelle, l'ancienne est supprimée : ses messages sont d'abord copiés ici
# (<id>.hist.jsonl), pour que la suite de la discussion garde TOUT l'historique, qu'on peut remonter à volonté.
def _hist_file(sid: str) -> Path:
    if not _ID.match(sid or ""):
        raise ValueError("identifiant de discussion invalide")
    return _dir() / f"{sid}.hist.jsonl"


def load_archive(sid: str | None) -> list:
    """Messages archivés : [{ts, role, text}], du plus ancien au plus récent."""
    out = []
    if not sid or not _ID.match(sid):
        return out
    try:
        with open(_hist_file(sid), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    if d.get("role") in ("user", "assistant") and isinstance(d.get("text"), str):
                        out.append(d)
                except ValueError:
                    continue
    except OSError:
        pass
    out.sort(key=lambda i: i.get("ts", 0))
    return out


def carry_archive(sid: str, old: str) -> int:
    """Les messages archivés de `old` suivent `sid` (sans doublon). Renvoie le nombre copié."""
    if not sid or not old or sid == old or not _ID.match(sid) or not _ID.match(old):
        return 0
    with _lock:
        old_hist = load_archive(old)
        if not old_hist:
            return 0
        have = {(round(float(d.get("ts", 0)), 2), d.get("role")) for d in load_archive(sid)}
        new = [d for d in old_hist if (round(float(d.get("ts", 0)), 2), d.get("role")) not in have]
        try:
            with open(_hist_file(sid), "a", encoding="utf-8") as hf:
                for d in new:
                    hf.write(json.dumps(d, ensure_ascii=False) + "\n")
        except OSError:
            return 0
        return len(new)


def archive(sid: str, timeline: list) -> int:
    """Ajoute à l'archive de `sid` les messages [(secondes, role, texte)] pas encore archivés (sans doublon). Renvoie le nombre ajouté."""
    if not sid or not _ID.match(sid) or not timeline:
        return 0
    with _lock:
        have = {(round(float(d.get("ts", 0)), 2), d.get("role"), d.get("text", "")[:80]) for d in load_archive(sid)}
        new = [(t, r, x) for t, r, x in timeline
               if x and (round(float(t), 2), r, str(x)[:80]) not in have]
        if not new:
            return 0
        try:
            with open(_hist_file(sid), "a", encoding="utf-8") as f:
                for t, r, x in new:
                    f.write(json.dumps({"ts": float(t), "role": r, "text": str(x)}, ensure_ascii=False) + "\n")
        except OSError:
            return 0
        return len(new)


def forget(sid: str) -> None:
    """La discussion est supprimée : ses éléments aussi (la corbeille de Jimmy garde la discussion elle-même)."""
    if not sid or not _ID.match(sid):
        return
    for suffix in (".jsonl", ".hist.jsonl", ".recovered", ".jpg", ".frame.json"):
        try:
            (_dir() / f"{sid}{suffix}").unlink(missing_ok=True)
        except OSError:
            pass


# ------------------------------------------------------------------ dernier rendu de l'écran en direct
def save_frame(sid: str | None, jpg: str, url: str = "", title: str = "", w: int = 0, h: int = 0) -> None:
    """Garde la dernière image affichée dans l'écran en direct (JPEG en base64)."""
    with _lock:
        if not sid or not _ID.match(sid):
            _pending_frame.clear()
            _pending_frame.update(jpg=jpg, url=url, title=title, w=w, h=h)
            return
        try:
            (_dir() / f"{sid}.jpg").write_bytes(base64.b64decode(jpg))
            (_dir() / f"{sid}.frame.json").write_text(json.dumps({"url": url, "title": title, "w": w, "h": h, "ts": time.time()}, ensure_ascii=False), encoding="utf-8")
        except (OSError, ValueError):
            pass


def load_frame(sid: str | None) -> dict | None:
    if not sid or not _ID.match(sid):
        return None
    try:
        meta = json.loads((_dir() / f"{sid}.frame.json").read_text(encoding="utf-8"))
        jpg = base64.b64encode((_dir() / f"{sid}.jpg").read_bytes()).decode("ascii")
    except (OSError, ValueError):
        return None
    return {"jpg": jpg, **meta}
