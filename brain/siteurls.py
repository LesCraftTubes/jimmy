"""Quelles pages du site Aurélie doit-elle afficher après une tâche de Jimmy ?
Avant : la dernière page ouverte dans son navigateur, même si le travail portait sur une autre page.
Maintenant : les pages réellement touchées, trouvées (1) dans les adresses que Jimmy a testées (curl) pendant la tâche,
(2) dans les fichiers du site qu'il a modifiés (Edit/Write ou commandes ssh), traduits en adresse. En dernier recours : la page ouverte.

Le site de l'utilisateur n'est JAMAIS écrit dans le code : il vient du réglage `site_url` de la configuration, ou du fichier `site.json`
du dossier de données (même contenu, jamais publié, pas écrasé par la configuration) :
  {"site_url": "https://exemple.org", "files_root": ["/srv/http/"], "skip": ["admin/"], "rules": [["^(.*)/_contenu/([\\w-]+)\\.php$", "/\\1/\\2/"]]}
`files_root` = dossiers du serveur qui correspondent à la racine du site ; `skip` = dossiers à ne jamais afficher ; `rules` = [expression
régulière sur le chemin relatif du fichier, adresse de la page] pour les sites dont l'arborescence ne suit pas les adresses."""
from __future__ import annotations

import json
import re
import time

_ROOTS = ("/srv/http/", "/var/www/html/", "/var/www/", "/public_html/", "/htdocs/")
_SKIP = ("phpmyadmin", "sessions/", "uploads/", "cache", "vendor/", "node_modules/", ".git/", "lib/")
_RULES = ((r"^(.*)/_contenu/([\w-]+)\.php$", r"/\1/\2/"), (r"^(.*)/([\w-]+)/index\.(?:php|html?)$", r"/\1/\2/"))
_WRITE = re.compile(r"sed\s+-i|cat\s*>|\btee\b|\bcp\s|\bmv\s|>>|python3?\s+-|\bscp\b", re.I)
_cache = {"at": 0.0, "data": {}}
# adresses qui ne sont pas des pages (réponses JSON, webhooks, API, exports...) : jamais capturées
_NOT_PAGE = re.compile(r"(?:^|/)(?:api|ajax|ws|webhooks?|status|ping|health|export|download|checkout|cron)(?:[./?]|$)|\.(?:json|xml|txt|csv|png|jpe?g|gif|webp|svg|ico|zip|pdf)(?:\?|$)", re.I)


def profile() -> dict:
    """Le site de l'utilisateur : réglages `site_url`... de la configuration, complétés par `site.json` du dossier de données."""
    now = time.time()
    if now - _cache["at"] < 5 and _cache["data"] is not None:
        return _cache["data"]
    data: dict = {}
    try:
        from config import data_dir
        data.update(json.loads((data_dir() / "site.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, ImportError):
        pass
    if not data.get("site_url"):
        try:
            from . import web
            if web.SITE:
                data["site_url"] = web.SITE
        except Exception:  # noqa: BLE001
            pass
    _cache.update(at=now, data=data)
    return data


def base() -> str:
    return str(profile().get("site_url") or "").rstrip("/")


def _host_re():
    host = re.sub(r"^https?://(?:www\.)?", "", base())
    if not host:
        return None
    return re.compile(r"https?://(?:www\.)?" + re.escape(host) + r"(/[^\s'\"\\)<>|;&]*)?", re.I)


def _roots() -> list:
    extra = profile().get("files_root") or []
    return [str(x).replace("\\", "/").rstrip("/") + "/" for x in ([extra] if isinstance(extra, str) else extra)] + list(_ROOTS)


def _srv_re():
    alt = "|".join(re.escape(r.strip("/")) for r in _roots())
    return re.compile(r"(?:^|[\s'\"=:])(?:[A-Za-z]:)?[/\\](?:" + alt.replace("/", "[/\\\\]") + r")[/\\]([^\s'\"|;&<>]+)", re.I)


def _clean(path: str) -> str:
    path = (path or "/").split("?")[0].split("#")[0]
    if not path.startswith("/"):
        path = "/" + path
    return base() + path


def short(url: str) -> str:
    """Adresse sans le nom du site (pour les légendes)."""
    b = base()
    return (url[len(b):] if b and url.startswith(b) else url) or "/"


def url_from_path(p: str) -> str | None:
    """Fichier du site (sur le serveur ou son lecteur réseau) → adresse de la page qu'il fait changer. None si ce n'est pas un fichier du site."""
    if not base():
        return None
    s = str(p).replace("\\", "/")
    rel = None
    for root in _roots():
        i = s.lower().find(root.lower())
        if i >= 0:
            rel = s[i + len(root):]
            break
    if not rel:
        return None
    rel = rel.strip("/")
    low = rel.lower()
    skips = tuple(str(x).lower() for x in (profile().get("skip") or ())) + _SKIP
    if not rel or any(low.startswith(x) for x in skips) or ".bak" in low:
        return None
    if not re.search(r"\.(php|css|js|html?)$", low):
        return None
    for pat, out in [tuple(r) for r in (profile().get("rules") or ()) if len(r) == 2] + list(_RULES):
        try:
            m = re.match(pat, rel, re.I)
        except re.error:
            continue
        if m:
            return _clean(m.expand(out))
    d = rel.rsplit("/", 1)[0] if "/" in rel else ""
    return _clean("/" + d + ("/" if d else ""))


def urls_from_command(cmd: str) -> list[str]:
    """Adresses du site testées dans une commande (curl, capture…) + fichiers du site que la commande écrit."""
    out: list[str] = []
    rx = _host_re()
    if rx is None:
        return out
    for m in rx.finditer(cmd or ""):
        path = m.group(1) or "/"
        if _NOT_PAGE.search(path.split("#")[0]):
            continue                         # point d'accès technique (JSON, webhook, état...) : pas une page à montrer
        out.append(_clean(path))
    if _WRITE.search(cmd or ""):
        for m in _srv_re().finditer(cmd or ""):
            u = url_from_path("/srv/http/" + m.group(1))
            if u:
                out.append(u)
    return out


def pick(hints: list[str], paths: list[str], cur: str, limit: int = 3) -> list[str]:
    """Pages à contrôler : celles testées (les plus récentes d'abord), sinon celles déduites des fichiers modifiés, sinon la page ouverte."""
    seen: list[str] = []

    def add(u: str | None) -> None:
        if u and u not in seen:
            seen.append(u)

    for p in paths:                          # 1. pages dont un fichier a été modifié
        add(url_from_path(p))
    roots = {base() + "/"} | {u for u in hints if u.count("/") <= 3}       # accueil du site : testé par routine, donc en dernier
    for u in reversed(hints):                # 2. pages testées, les plus récentes d'abord ; les pages d'accueil (testées par routine) en dernier
        if u not in roots:
            add(u)
    for u in reversed(hints):
        add(u)
    if not seen and cur and cur != "about:blank":
        add(cur)
    return seen[:limit]


_ID = re.compile(r'\bid=["\']([a-zA-Z][\w-]{2,})')
_CLASS = re.compile(r'\bclass=["\']([a-zA-Z][\w-]*)')
_CSS = re.compile(r'(?:^|[\s,}{])\.([a-zA-Z][\w-]{3,})(?=[\s,{:.>\[])')
_FRAG = re.compile(r"https?://[^\s'\"#/]+/[^\s'\"#]*#([a-zA-Z][\w-]+)")
_GENERIC = {"main", "content", "top", "header", "footer", "wrapper", "container", "body", "page", "app"}


def focus_from_text(text: str) -> list[str]:
    """Sélecteurs CSS (ids puis classes) trouvés dans un morceau de code modifié : là où il faut faire descendre la page avant la capture."""
    out: list[str] = []
    text = (text or "").replace(chr(92) + chr(34), chr(34)).replace(chr(92) + chr(39), chr(39))

    def add(sel: str) -> None:
        if sel not in out:
            out.append(sel)
    for m in _FRAG.finditer(text or ""):
        add("#" + m.group(1))
    for m in _ID.finditer(text or ""):
        if m.group(1).lower() not in _GENERIC:
            add("#" + m.group(1))
    for m in _CLASS.finditer(text or ""):
        if m.group(1).lower() not in _GENERIC:
            add("." + m.group(1))
    for m in _CSS.finditer(text or ""):
        if m.group(1).lower() not in _GENERIC and not m.group(1).startswith(("amb-", "wiki-ico")):
            add("." + m.group(1))
    return out[:10]
