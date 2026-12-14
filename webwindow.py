"""Fenêtre web de Jimmy : l'interface est une vraie page HTML / CSS / JavaScript (dossier webui) affichée dans l'appli
par Qt WebEngine, avec un pont (QWebChannel) vers le même cerveau que l'ancienne fenêtre.

JimmyWindow garde toute la logique (écoute, Claude, voix, IA locale, discussions). Ici on remplace seulement les
« widgets » par des adaptateurs qui envoient des événements à la page, et la page rappelle Python par des slots.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRectF, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QWidget

import extras
import sessions
import theme
import window as W
from config import ACCENTS, app_dir, data_dir
from speaker import DEFAULT_PRESET, VOICE_PRESETS, resolve_preset
from version import __version__
from widgets import THEME, SweepOverlay

TOGGLES = ("voice_enabled", "wake_words_enabled", "auto_relisten", "long_mode", "dictation")


class _Null:
    """Tout appel est accepté et ne fait rien : pour les éléments de l'ancienne interface qui n'existent plus."""

    def __getattr__(self, name):
        return lambda *a, **k: None


class _Item:
    """Une discussion vue comme un élément de liste (l'ancien code lit data() et toolTip())."""

    def __init__(self, sid: str, title: str = ""):
        self.sid, self.title = sid, title

    def data(self, _role=None):
        return self.sid

    def toolTip(self) -> str:
        return self.title


def web_dir() -> str:
    return str(app_dir() / "webui")


def available() -> bool:
    return os.path.isfile(os.path.join(web_dir(), "index.html"))


# ------------------------------------------------------------------ pont page <-> Python
class Bridge(QObject):
    event = Signal(str)

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self._ready = False
        self._buffer = []

    @staticmethod
    def _later(fn) -> None:
        """Une fenêtre ouverte DANS l'appel venu de la page bloque la page (et ses clics) : on l'ouvre juste après."""
        QTimer.singleShot(0, fn)

    @Slot(bool)
    def setLocal(self, on: bool) -> None:
        self._later(lambda: (self.win.set_local_enabled(bool(on)), self.win._push_prefs()))

    def emit(self, ev: dict) -> None:
        raw = json.dumps(ev, ensure_ascii=False)
        if self._ready:
            self.event.emit(raw)
        else:
            self._buffer.append(raw)        # la page se charge : on garde les événements pour elle

    @Slot()
    def ready(self) -> None:
        self._ready = True
        self.win._push_prefs()
        for raw in self._buffer:
            self.event.emit(raw)
        self._buffer = []
        self.win._push_all()

    @Slot(str)
    def send(self, text: str) -> None:
        self.win.submit(self.win.compose_attachments(text))

    @Slot(str)
    def setAccent(self, name: str) -> None:
        if name in ACCENTS:
            self.win.cfg.set("accent", name)
            self._later(lambda: (self.win._apply_look(), self.win._apply_psychosis()))

    # ---- panneau d'activité : joindre un rendu de la conversation à ton prochain message
    @Slot(str)
    def liveAttach(self, file: str) -> None:
        """Joint une capture au prochain message : Jimmy pourra la regarder si tu le lui demandes."""
        from brain import live
        if any(r.get("file") == file for r in live.list_captures(300)):
            self._later(lambda: self.win.attach_paths([file]))

    # ---- rendus : copier dans le presse-papiers / enregistrer où l'on veut (13/12/2026)
    def _capture_path(self, file: str):
        """Le chemin d'un rendu de la conversation (et seulement d'un rendu connu) : jamais un fichier quelconque."""
        from brain import live
        if file and any(r.get("file") == file for r in live.list_captures(300)):
            p = Path(file)
            return p if p.is_file() else None
        return None

    @Slot(str)
    def liveCopy(self, file: str) -> None:
        """Copie l'image dans le presse-papiers : collable dans Discord, un document, Paint... (un GIF est aussi collé comme fichier : il reste animé)."""
        p = self._capture_path(file)
        if not p:
            self.emit({"t": "toast", "text": "Image introuvable (les rendus sont gardés un nombre de jours limité).", "err": True})
            return

        def run():
            from PySide6.QtCore import QMimeData
            from PySide6.QtGui import QImage
            md = QMimeData()
            md.setUrls([QUrl.fromLocalFile(str(p))])
            img = QImage(str(p))
            if not img.isNull():
                md.setImageData(img)
            QGuiApplication.clipboard().setMimeData(md)
            gif = p.suffix.lower() == ".gif"
            self.emit({"t": "toast", "text": "GIF copié : colle-le (Ctrl+V), il reste animé." if gif else "Image copiée : colle-la (Ctrl+V) où tu veux."})
        self._later(run)

    @Slot(str, str)
    def liveSave(self, file: str, caption: str = "") -> None:
        """Enregistre l'image où l'on veut (fenêtre « Enregistrer sous »), en retenant le dernier dossier choisi."""
        p = self._capture_path(file)
        if not p:
            self.emit({"t": "toast", "text": "Image introuvable (les rendus sont gardés un nombre de jours limité).", "err": True})
            return

        def run():
            start = Path(str(self.win.cfg.get("save_dir", "") or (Path.home() / "Pictures")))
            if not start.is_dir():
                start = Path.home()
            name = re.sub(r'[\\/:*?"<>|]+', "", (caption or "").strip())[:60].strip() or p.stem
            ext = p.suffix.lower()
            filt = "GIF animé (*.gif)" if ext == ".gif" else "Image (*%s)" % ext
            dest, _ = QFileDialog.getSaveFileName(self.win, "Enregistrer l'image", str(start / (name + ext)), filt + ";;Tous les fichiers (*)")
            if not dest:
                return
            if not Path(dest).suffix:
                dest += ext
            try:
                shutil.copy2(p, dest)
                self.win.cfg.set("save_dir", str(Path(dest).parent))
                self.emit({"t": "toast", "text": "Enregistrée : " + dest})
            except OSError as e:
                self.emit({"t": "toast", "text": "Enregistrement impossible : " + str(e), "err": True})
        self._later(run)

    @Slot(str, str)
    def setUi(self, key: str, value: str) -> None:
        """Enregistre un réglage d'apparence dans la configuration de Jimmy (et non dans le stockage de la page, peu fiable d'une session à l'autre)."""
        ok = {"look": ("cyber", "sobre"), "mode": ("dark", "light"), "amb": ("none", "halo", "grid", "aurora"), "round": ("sharp", "soft", "pill")}
        if key in ok and value in ok[key]:
            self.win.cfg.set("ui_" + key, value)
        elif key == "tint" and str(value).lstrip("-").isdigit():
            self.win.cfg.set("ui_tint", max(0, min(100, int(value))))
        elif key == "live_w" and str(value).isdigit():
            self.win.cfg.set("ui_live_w", max(320, min(900, int(value))))
        else:
            return
        self.win.cfg.set("ui_saved", True)

    @Slot(str)
    def setLocalColor(self, color: str) -> None:
        if re.fullmatch(r"#[0-9a-fA-F]{6}", color or ""):
            self.win.cfg.set("local_color", color.lower())
            self._later(self.win._push_prefs)

    @Slot()
    def checkUpdate(self) -> None:
        self.win.check_update_now()

    @Slot()
    def loadOlder(self) -> None:
        """On a remonté jusqu'en haut de la discussion (ou cliqué sur « Charger les messages plus anciens »)."""
        self._later(self.win.load_older)

    @Slot()
    def pasteFiles(self) -> None:
        self.win.paste_clipboard()

    @Slot()
    def pickFiles(self) -> None:
        self._later(self.win.pick_files)

    @Slot(str)
    def detach(self, path: str) -> None:
        self.win.detach_file(path)

    @Slot(str, str)
    def dropData(self, name: str, b64: str) -> None:
        self.win.drop_data(name, b64)

    @Slot()
    def openAttachFolder(self) -> None:
        self._later(self.win.open_attach_folder)

    @Slot()
    def talk(self) -> None:
        self.win.on_talk()

    @Slot(bool)
    def mute(self, on: bool) -> None:
        self.win.btn_mute.checked = bool(on)
        self.win.on_mute(bool(on))

    @Slot()
    def stop(self) -> None:
        self.win.on_stop()

    @Slot()
    def newChat(self) -> None:
        self.win.on_new()

    @Slot(str)
    def openSession(self, sid: str) -> None:
        self.win.switch_session(sid)

    @Slot(str)
    def renameSession(self, sid: str) -> None:
        self._later(lambda: self.win._rename_session(_Item(sid, self.win._title_of(sid))))

    @Slot(str)
    def deleteSession(self, sid: str) -> None:
        self._later(lambda: self.win._delete_session(_Item(sid, self.win._title_of(sid))))

    @Slot()
    def openCC(self) -> None:
        self.win.on_open_cc()

    @Slot()
    def openMobile(self) -> None:
        self._later(self.win.on_remote_settings)

    @Slot()
    def pickFolder(self) -> None:
        self._later(self.win.on_folder)

    @Slot()
    def openSettings(self) -> None:
        self._later(lambda: (self.win.on_settings(), self.win._push_prefs()))

    @Slot()
    def restartApp(self) -> None:
        self.win.restart_app()

    @Slot()
    def voiceTest(self) -> None:
        self.win.on_voice_test()

    @Slot(str)
    def voicePreset(self, name: str) -> None:
        self.win.on_voice_preset(name)

    @Slot(str, str)
    def setCost(self, key: str, value: str) -> None:
        self.win._set_cost(key, value)

    @Slot(str)
    def setRoute(self, value: str) -> None:
        self.win.cfg.set("route", value)
        self.win._refresh_placeholder()

    @Slot(str, bool)
    def toggle(self, key: str, on: bool) -> None:
        if key not in TOGGLES:
            return
        self.win.cfg.set(key, bool(on))
        if key == "voice_enabled":
            self.win.on_voice_toggle(on)
        elif key == "wake_words_enabled":
            self.win.on_auto_toggle(on)

    @Slot(str)
    def copyText(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)

    @Slot(str)
    def openUrl(self, url: str) -> None:
        if re.match(r"^https?://", url):
            QDesktopServices.openUrl(QUrl(url))


class _Page(QWebEnginePage):
    on_file = None          # appelé avec le chemin d'un fichier ou dossier déposé sur la page

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if url.scheme() == "file" and is_main_frame and self.on_file:
            path = os.path.abspath(url.toLocalFile())
            if not os.path.normcase(path).startswith(os.path.normcase(os.path.abspath(web_dir()))):
                self.on_file(path)
                return False        # la page reste en place : le fichier est joint, pas ouvert
        if url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)      # les liens s'ouvrent dans le navigateur, jamais dans Jimmy
            return False
        return True

    def javaScriptConsoleMessage(self, level, message, line, source):
        lv = QWebEnginePage.JavaScriptConsoleMessageLevel
        if level in (lv.WarningMessageLevel, lv.ErrorMessageLevel):
            print(f"[page] {message} ({source}:{line})", file=sys.stderr)


# ------------------------------------------------------------------ adaptateurs des anciens widgets
class _DropFilter(QObject):
    """Attrape les fichiers déposés sur la fenêtre AU NIVEAU DE QT : on a toujours le vrai chemin, quelle que soit la taille,
    sans dépendre de ce que Chromium fait d'un fichier déposé."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.dragging = False

    def _inside(self, obj) -> bool:
        v = self.win.view
        return obj is v or (isinstance(obj, QWidget) and v.isAncestorOf(obj))

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop, QEvent.Type.DragLeave) or not self._inside(obj):
            return False
        if t == QEvent.Type.DragLeave:
            self._show(False)
            return False
        md = ev.mimeData()
        paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md and md.hasUrls() else []
        if not paths:
            return False
        if t == QEvent.Type.Drop:
            self._show(False)
            self.win.attach_paths(paths)
        else:
            self._show(True)
        ev.acceptProposedAction()
        return True

    def _show(self, on: bool) -> None:
        if on != self.dragging:
            self.dragging = on
            self.win.jsb.emit({"t": "dragging", "on": on})


class _AttachSig(QObject):
    done = Signal(object)


class _UpdSig(QObject):
    state = Signal(str, str, int)      # état, texte à afficher, pourcentage
    install = Signal(str)              # chemin de l'installateur téléchargé


class _Chat:
    next_label = None            # (étiquette, couleur) pour la prochaine réponse de Claude après un relais de l'IA locale

    def __init__(self, emit):
        self.emit = emit

    def add_user(self, text):
        self.emit({"t": "msg", "role": "user", "text": text})

    def add_assistant(self, text, label="JIMMY", color="#e84df5"):
        if label == "JIMMY" and self.next_label:
            label, color = self.next_label
            self.next_label = None
        self.emit({"t": "msg", "role": "assistant", "text": text, "label": label, "color": color if label != "JIMMY" else ""})

    def add_system(self, text):
        self.emit({"t": "system", "text": text})

    def add_dialog(self, frm, to, who, whom, text, color=""):
        self.emit({"t": "dialog", "from": frm, "to": to, "who": who, "whom": whom, "text": text, "color": color})

    def add_step(self, text, first=False):
        self.emit({"t": "step", "text": text, "first": bool(first)})

    def begin_live(self):
        self.emit({"t": "live_begin"})

    def live_chunk(self, text, duration, words=None):
        self.emit({"t": "live_chunk", "text": text, "duration": duration})

    def end_live(self, full_text):
        label, color = self.next_label or ("JIMMY", "")
        self.next_label = None
        self.emit({"t": "live_end", "text": full_text, "label": label, "color": color})

    def clear(self):
        self.emit({"t": "clear"})

    def apply_theme(self):
        pass


class _Orb:
    def __init__(self, emit):
        self.emit = emit
        self._t = 0.0

    def set_state(self, state):
        self.emit({"t": "state", "state": state})

    def set_level(self, rms):
        now = time.monotonic()
        if now - self._t >= 0.05:             # 20 images par seconde au plus
            self._t = now
            self.emit({"t": "level", "rms": float(rms)})

    def set_psychosis(self, level):
        self.emit({"t": "psy", "level": float(level)})

    def set_palette(self, *_a):
        pass

    def set_options(self, *_a):
        pass


class _Label:
    """Texte affiché à un endroit précis de la page."""

    def __init__(self, emit, kind, extra=None):
        self.emit, self.kind, self.extra = emit, kind, extra or {}
        self.text = ""

    def setText(self, text):
        self.text = text
        self.emit({"t": self.kind, "text": text, **self.extra})

    def setToolTip(self, *_a):
        pass


class _Ctx:
    """Jauge de contexte : un seul événement regroupe le texte, le pourcentage, la couleur et l'info-bulle."""

    def __init__(self, emit):
        self.emit, self.pct, self.color, self.label, self.tip = emit, 0, "", "Contexte 0 %", ""

    def push(self):
        self.emit({"t": "ctx", "pct": self.pct, "color": self.color, "label": self.label, "tip": self.tip})


class _CtxLabel:
    def __init__(self, ctx):
        self.ctx = ctx

    def setText(self, t):
        self.ctx.label = t
        self.ctx.push()

    def setToolTip(self, t):
        self.ctx.tip = t
        self.ctx.push()


class _CtxBar:
    def __init__(self, ctx):
        self.ctx = ctx

    def setValue(self, v):
        self.ctx.pct = int(v)

    def setStyleSheet(self, css):
        m = re.search(r"background:\s*(#[0-9a-fA-F]{3,8})", css or "")
        self.ctx.color = m.group(1) if m else ""
        self.ctx.push()


class _UsageBar:
    def __init__(self, emit, index):
        self.emit, self.i = emit, index
        self.pct, self.text, self.color = 0, "—", ""

    def setValue(self, v):
        self.pct = int(v)

    def setStyleSheet(self, css):
        m = re.search(r"background:\s*(#[0-9a-fA-F]{3,8})", css or "")
        self.color = m.group(1) if m else ""
        self.push()

    def push(self):
        self.emit({"t": "usage", "i": self.i, "pct": self.pct, "text": self.text, "color": self.color})

    def setToolTip(self, *_a):
        pass


class _UsageText:
    def __init__(self, bar):
        self.bar = bar

    def setText(self, t):
        self.bar.text = t


class _UsageTitle:
    def __init__(self, emit):
        self.emit = emit

    def setText(self, t):
        self.emit({"t": "usage_title", "text": t})


class _Toggle:
    def __init__(self, cfg, key, default):
        self.cfg, self.key, self.default = cfg, key, default

    def isChecked(self):
        return bool(self.cfg.get(self.key, self.default))

    def setChecked(self, v):
        self.cfg.set(self.key, bool(v))

    def __getattr__(self, name):
        return lambda *a, **k: None


class _MuteBtn:
    def __init__(self, emit):
        self.emit, self.checked = emit, False

    def isChecked(self):
        return self.checked

    def setChecked(self, v):
        self.checked = bool(v)
        self.emit({"t": "mute", "on": self.checked})

    def setText(self, *_a):
        pass

    def set_icon(self, *_a):
        pass


class _TalkBtn:
    def __init__(self, emit):
        self.emit = emit

    def set_active(self, active):
        self.emit({"t": "talk", "active": bool(active)})

    def setText(self, *_a):
        pass

    def set_icon(self, *_a):
        pass


class _RestartBtn:
    def __init__(self, emit):
        self.emit = emit

    def show(self):
        self.emit({"t": "restart_needed"})

    def __getattr__(self, name):
        return lambda *a, **k: None


class _Input:
    def __init__(self, emit):
        self.emit = emit

    def set_preview(self, text):
        self.emit({"t": "preview", "text": text})

    def end_preview(self):
        self.emit({"t": "preview", "text": ""})

    def setPlaceholderText(self, text):
        self.emit({"t": "placeholder", "text": text})

    def append_text(self, text):
        self.emit({"t": "append", "text": text})

    def setFocus(self):
        self.emit({"t": "focus"})

    def toPlainText(self):
        return ""

    def clear(self):
        pass


class _RouteBox:
    def __init__(self, win):
        self.win = win

    def setVisible(self, _v):
        self.win._push_prefs()

    def currentData(self):
        return self.win.cfg.get("route", "claude")


class _SessionList:
    """L'ancien code vide / remplit / interroge la liste : ici la page s'en occupe, on ne garde que ce qu'il faut."""

    def clear(self):
        pass

    def addItem(self, *_a):
        pass

    def clearSelection(self):
        pass

    def count(self):
        return 0

    def item(self, _i):
        return None

    def currentItem(self):
        return None


# ------------------------------------------------------------------ la fenêtre
class WebJimmyWindow(W.JimmyWindow):
    def _build_ui(self) -> None:
        self.setWindowTitle("Jimmy")
        self.jsb = Bridge(self)
        em = self.jsb.emit
        self.chat = _Chat(em)
        self.orb = _Orb(em)
        self.status_lbl = _Label(em, "status")
        self.folder_lbl = _Label(em, "folder")
        ctx = _Ctx(em)
        self._ctx = ctx
        self.ctx_lbl, self.ctx_bar = _CtxLabel(ctx), _CtxBar(ctx)
        self.usage_session, self.usage_week = _UsageBar(em, 1), _UsageBar(em, 2)
        self.usage_labels = {self.usage_session: _UsageText(self.usage_session), self.usage_week: _UsageText(self.usage_week)}
        self.usage_title = _UsageTitle(em)
        self.btn_voice = _Toggle(self.cfg, "voice_enabled", True)
        self.btn_relisten = _Toggle(self.cfg, "auto_relisten", True)
        self.btn_dict = _Toggle(self.cfg, "dictation", False)
        self.btn_mute = _MuteBtn(em)
        self.btn_talk = _TalkBtn(em)
        self.btn_restart = _RestartBtn(em)
        self.input = _Input(em)
        self.route_box = _RouteBox(self)
        self.session_list = _SessionList()
        self._usig = _UpdSig()
        self._usig.state.connect(self._on_update_state)
        self._usig.install.connect(self._run_installer)
        self._updating = False
        self._attach = []                    # pièces jointes en attente d'envoi
        self._asig = _AttachSig()
        self._asig.done.connect(self._attached)
        self.sweep = self.logo = self.subtitle = self.chat_frame = _Null()

        from brain import web as _web
        from brain.browser_search import HeadlessSearch
        self._hsearch = HeadlessSearch()
        _web.browser_search = self._hsearch.search      # l'IA locale cherche sur Internet par là, sans ouvrir ton navigateur

        # Le « PC » d'Aurélie : navigateur intégré qu'elle pilote ; les images en direct vont au panneau de droite (jamais à Claude)
        from brain import live as _live
        self._live = _live.LiveBrowser(self)
        _live.instance = self._live
        self._live.on_action = self._on_live_action
        self._work_open = {}                 # outils de Jimmy en cours : id -> (outil, fichier)
        self._follow_timer = QTimer(self)
        self._follow_timer.setSingleShot(True)
        self._follow_timer.timeout.connect(self._follow_refresh)
        self._follow_target = ""
        self._last_snap = 0.0
        self._live.on_image = self._on_live_image
        self._live.on_thumb = self._on_live_thumb
        try:
            _live.purge_captures(int(self.cfg.get("captures_days", 14)))
        except Exception:  # noqa: BLE001
            pass

        view = QWebEngineView(self)
        page = _Page(view)
        page.on_file = lambda path: self.attach_paths([path])
        page.setBackgroundColor(QColor("#0b0d12"))
        view.setPage(page)
        s = page.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True)
        view.setContextMenuPolicy(Qt.NoContextMenu)
        channel = QWebChannel(page)
        channel.registerObject("bridge", self.jsb)
        page.setWebChannel(channel)
        self.view = view
        view.setAcceptDrops(True)
        self._dropfilter = _DropFilter(self)

        def hook_drops(_ok=True) -> None:
            for w in [view, view.focusProxy(), *view.findChildren(QWidget)]:
                if w is not None:
                    w.setAcceptDrops(True)
                    w.installEventFilter(self._dropfilter)
        view.loadFinished.connect(lambda ok: (hook_drops(), QTimer.singleShot(1500, hook_drops)))
        self.setCentralWidget(view)
        # --- page blanche : si le moteur web plante (ou se fige), on recharge la page ; l'état est renvoyé par bridge.ready()
        self._page_url = QUrl.fromLocalFile(os.path.join(web_dir(), "index.html"))
        self._reloading = False

        def reload_page(why: str) -> None:
            if self._reloading:
                return
            self._reloading = True
            print(f"[page] rechargement de l'interface : {why}", file=sys.stderr)
            self.jsb._ready = False

            def go() -> None:
                self._reloading = False
                view.setUrl(self._page_url)
            QTimer.singleShot(700, go)

        page.renderProcessTerminated.connect(lambda status, code: reload_page(f"moteur web arrêté ({status}, code {code})"))
        self._pong = True
        self._black_hits = 0          # contrôles « écran noir » consécutifs
        self._black_fixes = []        # horodatages des réparations (pour ne pas boucler)

        def looks_blank() -> bool:
            """Vrai si l'image réellement affichée est (presque) d'une seule couleur : écran noir du moteur graphique (GPU),
            que le test DOM ne voit pas puisque la page, elle, est bien remplie."""
            try:
                img = view.grab().toImage().scaled(48, 32)
            except Exception:  # noqa: BLE001
                return False
            seen = set()
            for y in range(img.height()):
                for x in range(img.width()):
                    seen.add(img.pixel(x, y))
                    if len(seen) > 12:
                        return False
            return True

        def repair_black() -> None:
            import time as _t
            now = _t.time()
            self._black_fixes = [t for t in self._black_fixes if now - t < 600]
            step = len(self._black_fixes)
            self._black_fixes.append(now)
            if step == 0:
                print("[page] écran noir détecté : le moteur d'affichage est réinitialisé", file=sys.stderr)
                view.hide()
                QTimer.singleShot(250, view.show)
            elif step == 1:
                reload_page("écran noir persistant")
            elif step == 2:
                # dernier recours : au prochain démarrage Jimmy affichera sans carte graphique (un peu moins fluide, mais jamais noir)
                try:
                    self.cfg.set("web_gpu_off", True)
                except Exception:  # noqa: BLE001
                    pass
                print("[page] écran noir répété : mode sans GPU activé pour le prochain démarrage", file=sys.stderr)
                reload_page("écran noir répété")

        def ping(force: bool = False) -> None:
            if not self.isVisible() or self._reloading or self.isMinimized():
                return
            self._pong = False
            page.runJavaScript("document.querySelectorAll('#app *').length", lambda n: setattr(self, "_pong", bool(n and n > 5)))

            def check() -> None:
                if not self.isVisible() or self.isMinimized():
                    return
                if not self._pong:
                    reload_page("la page ne répond plus ou est vide")
                    return
                if looks_blank():
                    self._black_hits += 1
                    if self._black_hits >= 2 or force:
                        self._black_hits = 0
                        repair_black()
                else:
                    self._black_hits = 0
            QTimer.singleShot(3000 if force else 8000, check)

        self._ping_timer = QTimer(self)
        self._ping_timer.timeout.connect(ping)
        self._ping_timer.start(10000)
        self._ping_now = lambda: ping(True)
        self.sweep = SweepOverlay(self)           # glitchs d'origine par-dessus toute la fenêtre (Cyberpsychose uniquement)
        QTimer.singleShot(2500, self._arm_glitch)
        view.setUrl(QUrl.fromLocalFile(os.path.join(web_dir(), "index.html")))
        self._place_window()

    def changeEvent(self, ev) -> None:
        super().changeEvent(ev)
        try:
            if ev.type() in (QEvent.Type.WindowStateChange, QEvent.Type.ActivationChange) and self.isActiveWindow() and not self.isMinimized():
                QTimer.singleShot(1500, lambda: getattr(self, "_ping_now", lambda: None)())
        except Exception:  # noqa: BLE001
            pass

    # ---- éléments d'interface qui n'ont plus de widget
    def _title_of(self, sid: str) -> str:
        for s in self._sessions_cache:
            if s["id"] == sid:
                return s["title"]
        return "cette discussion"

    def _push_prefs(self) -> None:
        cfg = self.cfg
        main, second = ACCENTS.get(cfg.get("accent"), ACCENTS["Cyan néon"])
        voice = resolve_preset(cfg.get("voice_preset"))
        self.jsb.emit({"t": "prefs", "p": {
            "accent": [main, second], "version": __version__, "chat_font": int(cfg.get("chat_font", 15)),
            "models": [[l, v] for l, v in W.MODELS], "model": cfg.get("model") or "",
            "efforts": [[l, v] for l, v in W.EFFORTS], "effort": cfg.get("effort") or "",
            "voices": list(VOICE_PRESETS), "voice_preset": voice if voice in VOICE_PRESETS else DEFAULT_PRESET,
            "toggles": {k: bool(cfg.get(k, d)) for k, d in (("voice_enabled", True), ("wake_words_enabled", True),
                                                           ("auto_relisten", True), ("long_mode", False), ("dictation", False))},
            "local_enabled": bool(cfg.get("local_enabled", False)), "route": cfg.get("route", "claude"),
            "wake_label": self._wake_label(), "psy": self._psy_level() > 0, "psy_level": float(self._psy_level()),
            "accents": [[n, a, b] for n, (a, b) in ACCENTS.items()], "accent_name": cfg.get("accent"),
            "local_color": self._local_color(), "local_name": self._local_name(),
            "ui": {"look": cfg.get("ui_look", "cyber"), "mode": cfg.get("ui_mode", "dark"), "tint": int(cfg.get("ui_tint", 40)), "amb": cfg.get("ui_amb", "none"),
                   "round": cfg.get("ui_round", "soft"), "live_w": int(cfg.get("ui_live_w", 440)), "saved": bool(cfg.get("ui_saved", False))},
        }})

    def _leaving_session(self) -> None:
        pass

    def _on_live_action(self, text: str) -> None:
        who = getattr(self, "_actor", "idle")
        self.jsb.emit({"t": "live_action", "text": text, "who": who})
        self._keep("feed", text=text, who=who)

    # ---- le travail de Jimmy en direct : fichiers lus et modifiés, commandes, commentaires, TOUJOURS dans le panneau de droite
    _FOLLOW_EXT = (".html", ".htm", ".css", ".scss", ".js", ".mjs", ".jsx", ".ts", ".tsx", ".vue", ".php", ".twig", ".svg")

    def _work_event(self, item: dict) -> None:
        if item.get("phase") == "start" and item.get("label"):
            # Aurélie met l'étape en phrase simple (sans modèle, sans token) pour l'activité en direct.
            try:
                from brain.dialogue import humanize_step
                item = {**item, "label": humanize_step(item["label"])}
            except Exception:  # noqa: BLE001
                pass
        self.jsb.emit({"t": "work", **item})
        self._keep("work", **item)
        ph, tool = item.get("phase"), item.get("tool")
        if ph == "start" and tool in ("Edit", "MultiEdit", "Write", "Bash", "PowerShell") and item.get("detail"):
            try:
                from brain import siteurls
                fresh = siteurls.focus_from_text(str(item.get("detail")))
                self._hint_focus[:] = (fresh + [x for x in self._hint_focus if x not in fresh])[:16]   # le plus récent d'abord
            except Exception:  # noqa: BLE001
                pass
        if ph == "start" and tool in ("Bash", "PowerShell"):
            # pages du site testées (curl…) ou fichiers du site écrits en ssh : Aurélie affichera CES pages après la tâche
            try:
                from brain import siteurls
                for u in siteurls.urls_from_command(str(item.get("detail") or "")):
                    if u not in self._hint_urls:
                        self._hint_urls.append(u)
                del self._hint_urls[:-12]
            except Exception:  # noqa: BLE001
                pass
        if ph == "start" and tool in ("Edit", "MultiEdit", "Write") and item.get("target"):
            self._work_open[item.get("id", "")] = item["target"]
        elif ph == "end" and item.get("ok") and item.get("id") in self._work_open:
            target = self._work_open.pop(item["id"])
            self._edited_files.add(target)                              # relu à la fin de la tâche (syntaxe, secrets)
            if not target.lower().endswith(self._FOLLOW_EXT):
                return
            self._dirty_pages.add(target)
            if self.cfg.get("follow_live", True):
                self._follow_target = target
                self._follow_timer.start(1800)          # un seul rafraîchissement après une série de modifications

    def _follow_refresh(self) -> None:
        target = self._follow_target
        if not target:
            return

        def work() -> None:
            from PySide6.QtCore import QUrl as _QUrl
            lb = self._live
            cur = lb.current().get("url", "") or ""
            name = Path(target).name
            res = None
            if target.lower().endswith((".html", ".htm")) and Path(target).is_file():
                res = lb.open(_QUrl.fromLocalFile(target).toString(), say=f"{name} modifié : je recharge le rendu", thumb=False)
            elif cur and cur != "about:blank":
                res = lb.open(cur, say=f"{name} modifié : je recharge la page", thumb=False)
            else:
                self._on_live_action(f"{name} modifié (aucune page ouverte à rafraîchir)")
            # un rendu envoyé dans la conversation PENDANT le travail (au plus un toutes les 75 s, pour ne pas la noyer)
            if res and res.get("ok") and self.cfg.get("local_enabled", False) and self.cfg.get("follow_snap", True) and time.time() - self._last_snap > 35:
                self._last_snap = time.time()
                foc = list(self._hint_focus)
                lb.capture(caption=f"Rendu en cours de travail : {name}" + (" (là où ça vient de changer)" if foc else ""), who="local", focus=foc or None)
        threading.Thread(target=work, daemon=True).start()

    # ---- le rôle d'Aurélie après chaque tâche de Jimmy : contrôler le rendu (sans un seul token)
    def _after_task(self) -> None:
        pages, files = sorted(self._dirty_pages), sorted(self._edited_files)
        hints = list(self._hint_urls)
        focus = list(self._hint_focus)
        self._dirty_pages.clear()
        self._edited_files.clear()
        self._hint_urls.clear()
        self._hint_focus.clear()
        if not (pages or files or hints) or not self.cfg.get("local_enabled", False) or not self.cfg.get("follow_check", True):
            return
        threading.Thread(target=self._aurelie_check, args=(pages, files, hints, focus), daemon=True).start()

    def _aurelie_check(self, pages: list, files: list = (), hints: list = (), focus: list = ()) -> None:
        """Après une tâche de Jimmy, Aurélie travaille pour de bon (sans un token) : elle RELIT les fichiers modifiés (syntaxe, secrets écrits en clair),
        puis, si une page était concernée, recharge le rendu, le mesure et l'envoie dans la conversation."""
        from PySide6.QtCore import QUrl as _QUrl
        from brain import checks, live_tools
        lb = self._live
        allf = list(dict.fromkeys(list(files) + list(pages)))
        names = ", ".join(dict.fromkeys(Path(p).name for p in allf))[:90]
        self._post_task = True                          # rendus de fin de tâche : affichés AVANT le résumé de Jimmy
        try:
            self._announce_handoff("jimmy", "local", f"il a modifié {len(allf)} fichier(s)")
            self._on_live_action(f"Je relis les {len(allf)} fichier(s) modifiés ({names})")
            res = checks.check_files(allf)
            bad = [r for r in res if not r["ok"]]
            report = checks.summary(res)
            if bad:
                self.sig.dialog.emit("local", "jimmy", "Jimmy, j'ai relu tes modifications et il y a des problèmes : " + report)
                self._local_ctx = (self._local_ctx + ["elle a relu les fichiers modifiés par Jimmy et a trouvé : " + report[:300]])[-3:]
                self._on_live_action("Relecture : problème(s) trouvé(s) → " + report[:160])
            else:
                self._on_live_action("Relecture : " + report)
            self._bump_local("checks")
            cur = lb.current().get("url", "") or ""
            htmls = [p for p in pages if p.lower().endswith((".html", ".htm")) and Path(p).is_file()]
            # pages réellement touchées (wiki, page glyphes…) : adresses testées par Jimmy + adresses déduites des fichiers modifiés ; la page ouverte seulement en dernier recours
            from brain import siteurls
            site_urls = [] if htmls else siteurls.pick(list(hints), allf, cur)
            url = _QUrl.fromLocalFile(htmls[-1]).toString() if htmls else (site_urls[0] if site_urls else cur)
            if not (pages or hints) or not url or url == "about:blank":
                if not bad:
                    self.sig.dialog.emit("local", "jimmy", f"Jimmy, j'ai relu tes modifications ({names}) : {report}.")
                return                                      # pas de page à afficher : la relecture suffit
            res = lb.open(url, say=f"Je contrôle le rendu après les modifications ({names}) : {url}", thumb=False)
            if not res.get("ok"):
                self.sig.dialog.emit("local", "jimmy", f"Jimmy, je n'ai pas pu ouvrir la page pour contrôler le rendu ({res.get('error') or 'chargement échoué'}).")
                return
            if not lb.page_ok():                        # réponse JSON, page vide... : rien à montrer, pas de capture inutile
                if not bad:
                    self.sig.dialog.emit("local", "jimmy", f"Jimmy, j'ai relu tes modifications ({names}) : {report}.")
                return
            rep = lb.report()
            cap = lb.capture(caption=f"Rendu après modification : {names}" + (" (au niveau de la modification)" if focus else ""), who="local", focus=list(focus) or None)
            text = live_tools._fmt_report(rep) if rep.get("ok") else "contrôle impossible"
            from brain import design as _design
            probs = _design.verdict((cap.get("audit") if cap.get("ok") else None) or {})
            verdict = text.splitlines()[-1] if text else ""
            if probs:
                verdict = "problèmes mesurés : " + ", ".join(probs) + ". " + verdict
            n_err = int(res.get("errors", 0))
            summary = (f"Jimmy, j'ai relu tes modifications ({names}) : {report}. Côté rendu : {verdict}"
                       + (f" {n_err} erreur(s) JavaScript au chargement." if n_err else ""))
            shots = 1 if cap.get("ok") else 0
            if cap.get("ok") and self.cfg.get("follow_views", False):   # vues mobile + page entière : seulement si activées (une capture suffit)
                # d'autres vues de la MÊME page : mobile (390 px, là où ça casse le plus) puis page entière
                where = " (au niveau de la modification)" if focus else ""
                m = lb.capture(width=390, caption=f"Rendu mobile (390 px) : {names}{where}", who="local", focus=list(focus) or None)
                shots += 1 if m.get("ok") else 0
                full = lb.capture(full=True, caption=f"Page entière : {names}", who="local")
                shots += 1 if full.get("ok") else 0
            if shots:
                summary += f" {'La capture est' if shots == 1 else str(shots) + ' captures sont'} dans la discussion."
            extra = []
            for u2 in site_urls[1:3]:                       # autres pages touchées (au plus deux de plus)
                r2 = lb.open(u2, say=f"Je contrôle aussi : {u2}", thumb=False)
                if r2.get("ok") and lb.page_ok():
                    short = siteurls.short(u2)
                    lb.capture(caption="Rendu : " + short, who="local", focus=list(focus) or None)
                    if self.cfg.get("follow_views", False):
                        lb.capture(width=390, caption="Rendu mobile : " + short, who="local", focus=list(focus) or None)
                    extra.append(short)
            if extra:
                summary += " J'ai aussi contrôlé : " + ", ".join(extra) + "."
            self.sig.dialog.emit("local", "jimmy", summary)
            self._local_ctx = (self._local_ctx + [f"après les modifications de {names}, elle a contrôlé le rendu : {verdict}"])[-3:]
            self._bump_local("checks")
        except Exception as e:  # noqa: BLE001
            self._on_live_action(f"Contrôle du rendu interrompu : {e}")
        finally:
            self._post_task = False
            self._announce_handoff("local", "jimmy", "contrôle terminé")
            self._set_actor("idle")

    # ---- historique à la demande (comme sur Discord) : on n'affiche que la fin, le reste se charge quand on remonte
    def _hist_state(self, remaining: int) -> None:
        self.jsb.emit({"t": "hist_more", "n": int(remaining)})

    def _hist_batch(self, begin: bool) -> None:
        self.jsb.emit({"t": "hist_begin" if begin else "hist_end"})

    # ---- à la réouverture d'une discussion : ce qui avait été affiché revient
    def _replay_xfer(self, it: dict) -> None:
        self.jsb.emit({"t": "xfer", "from": it.get("frm", "local"), "to": it.get("to", "jimmy"), "why": it.get("why", ""), "name": self._local_name()})

    def _replay_image(self, it: dict) -> None:
        from PySide6.QtCore import QUrl as _QUrl
        f = str(it.get("file", ""))
        ok = bool(f) and Path(f).is_file()
        who = it.get("who", "local")
        self.jsb.emit({"t": "image", "src": _QUrl.fromLocalFile(f).toString() if ok else "", "file": f, "caption": it.get("caption", ""),
                       "who": who, "name": "Jimmy" if who == "jimmy" else self._local_name(), "replay": True, "missing": not ok,
                       "before": bool(it.get("before"))})
        if ok:
            self.remote_image(f, str(it.get("caption", "")), who)

    def _replay_feed(self, sid) -> None:
        from PySide6.QtCore import QUrl as _QUrl2
        self.jsb.emit({"t": "feed_clear"})
        if not sid:
            return
        nm = lambda w: "Jimmy" if w == "jimmy" else self._local_name()  # noqa: E731
        for it in extras.load(sid, kinds=("feed", "work", "xfer", "thumb", "image"))[-170:]:
            k = it.get("kind")
            if k in ("thumb", "image"):
                f = str(it.get("file", ""))
                if f and Path(f).is_file():
                    self.jsb.emit({"t": "feed_image", "src": _QUrl2.fromLocalFile(f).toString(), "file": f, "ts": it.get("ts", 0), "replay": True,
                                   "caption": it.get("caption", "") if k == "thumb" else "Envoyé dans la conversation : " + str(it.get("caption", "")),
                                   "who": it.get("who", "local")})
            elif k == "work":
                self.jsb.emit({"t": "work", **{a: b for a, b in it.items() if a != "kind"}, "replay": True})
            elif k == "xfer":
                self.jsb.emit({"t": "feed_item", "who": it.get("frm", "local"), "ts": it.get("ts", 0),
                               "text": f"{nm(it.get('frm'))} passe la main à {nm(it.get('to'))}" + (f" ({it['why']})" if it.get("why") else "")})
            else:
                self.jsb.emit({"t": "feed_item", "who": it.get("who", "local"), "text": it.get("text", ""), "ts": it.get("ts", 0)})
    def _on_live_image(self, path: str, caption: str, who: str = "local") -> None:
        """Un rendu est prêt : il s'affiche dans la discussion (appelable depuis n'importe quel fil) et reste sauvegardé avec elle."""
        from PySide6.QtCore import QUrl as _QUrl
        before = bool(getattr(self, "_post_task", False)) and who == "local"
        self.jsb.emit({"t": "image", "src": _QUrl.fromLocalFile(path).toString(), "file": path, "caption": caption, "who": who,
                       "name": "Jimmy" if who == "jimmy" else self._local_name(), "before": before})
        self._keep("image", file=path, caption=caption, who=who, before=before)
        self.remote_image(path, caption, who)

    def _on_live_thumb(self, path: str, url: str, title: str) -> None:
        """Une page vient de s'ouvrir dans le navigateur d'Aurélie : sa vignette va dans l'activité en direct (pas dans la discussion)."""
        from PySide6.QtCore import QUrl as _QUrl
        name = (title or url or "page")[:90]
        src = _QUrl.fromLocalFile(path).toString()
        self.jsb.emit({"t": "feed_image", "src": src, "file": path, "caption": f"Page ouverte : {name}", "who": "local"})
        self._keep("thumb", file=path, caption=f"Page ouverte : {name}", who="local")

    # ---- qui travaille : Jimmy ou l'IA locale (affiché en haut de la fenêtre, avec les passages de l'un à l'autre)
    def _set_actor(self, who: str, why: str = "") -> None:
        self._actor = who
        self.jsb.emit({"t": "actor", "who": who, "why": why})

    def _announce_handoff(self, frm: str, to: str, why: str = "") -> None:
        self.jsb.emit({"t": "handoff", "from": frm, "to": to, "why": why})
        self._keep("xfer", frm=frm, to=to, why=why)
        self._set_actor(to)

    # ---- bouton « Vérifier les mises à jour » : cherche, et s'il y en a une, télécharge et lance l'installation tout de suite
    def check_update_now(self) -> None:
        if self._updating:
            return
        self._updating = True
        self._usig.state.emit("checking", "Recherche d'une mise à jour…", 0)

        def work() -> None:
            try:
                import updater
                from version import UPDATE_REPO
                repo = self.cfg.get("update_repo") or UPDATE_REPO
                upd = updater.check(repo)
                if upd is None:
                    self._usig.state.emit("none", f"Jimmy est à jour (version {__version__}).", 0)
                    return
                if not updater.can_self_update():
                    self._usig.state.emit("manual", f"La version {upd.version} est disponible. La mise à jour automatique ne marche que "
                                                    "sur la version installée : télécharge-la sur la page des releases.", 0)
                    return
                self._usig.state.emit("downloading", f"Mise à jour {upd.version} : téléchargement…", 0)
                last = [-1]

                def prog(done: int, total: int) -> None:
                    pct = int(done * 100 / total) if total else 0
                    if pct != last[0]:
                        last[0] = pct
                        self._usig.state.emit("downloading", f"Mise à jour {upd.version} : téléchargement {pct} %", pct)
                path = updater.download(upd, prog)
                self._usig.state.emit("installing", f"Installation de la {upd.version}… Jimmy se ferme puis se rouvre tout seul.", 100)
                self._usig.install.emit(str(path))
            except Exception as e:  # noqa: BLE001
                self._usig.state.emit("error", f"Mise à jour impossible : {e}", 0)
        threading.Thread(target=work, daemon=True).start()

    def _on_update_state(self, state: str, text: str, pct: int) -> None:
        if state in ("none", "manual", "error"):
            self._updating = False
        self.jsb.emit({"t": "update", "state": state, "text": text, "pct": pct})

    def _run_installer(self, path: str) -> None:
        import updater
        updater.run_installer(Path(path))
        QApplication.quit()

    # ---- messages système : seuls les événements importants restent dans la discussion, le reste s'affiche en petite boîte à droite
    _PERSIST = ("\u21aa", "Discussion pleine", "Discussion presque pleine", "La tâche lancée", "Une tâche de Claude",
                "Ménage", "Discussion supprimée", "messages plus anciens")

    def add_system(self, text: str) -> None:
        self._remote_emit({"type": "system", "text": text})
        if text.startswith(self._PERSIST):
            self.chat.add_system(text)
        else:
            self.jsb.emit({"t": "toast", "text": text})

    # ---- à quoi sert l'IA locale : compteurs visibles dans la barre latérale
    def _push_local_stats(self) -> None:
        if not hasattr(self, "jsb"):
            return
        st = self.cfg.get("local_stats") or {}
        self.jsb.emit({"t": "localstats", "local": int(st.get("local", 0)), "relay": int(st.get("relay", 0)),
                       "direct": int(st.get("direct", 0)), "delegated": int(st.get("delegated", 0)), "checks": int(st.get("checks", 0)),
                       "name": self._local_name()})

    # ---- pièces jointes : copiées dans un dossier de Jimmy, jointes au message (le chemin reste dans la discussion)
    @staticmethod
    def _size_text(n: int) -> str:
        for unit in ("o", "Ko", "Mo", "Go"):
            if n < 1024 or unit == "Go":
                return f"{n:.0f} {unit}" if unit == "o" else f"{n:.1f} {unit}"
            n /= 1024

    def _attach_dir(self) -> Path:
        d = data_dir() / "pieces_jointes" / time.strftime("%Y-%m-%d")
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def _unique(folder: Path, name: str) -> Path:
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() or "fichier"
        target, n = folder / name, 1
        while target.exists():
            n += 1
            target = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
        return target

    def attach_paths(self, paths) -> None:
        """Copie les fichiers (ou dossiers) dans le dossier des pièces jointes, quelle que soit la taille, sans bloquer la fenêtre."""
        paths = [p for p in paths if p and os.path.exists(p)]
        if not paths:
            return
        dest = self._attach_dir()
        self.jsb.emit({"t": "toast", "text": f"Copie de {len(paths)} élément(s) en cours…"})

        def work() -> None:
            items = []
            for src in paths:
                try:
                    target = self._unique(dest, os.path.basename(src.rstrip("\\/")))
                    if os.path.isdir(src):
                        shutil.copytree(src, target)
                        size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
                    else:
                        shutil.copy2(src, target)
                        size = target.stat().st_size
                    items.append({"name": target.name, "path": str(target), "size": size})
                except Exception as e:  # noqa: BLE001
                    items.append({"error": f"{os.path.basename(src)} : {e}"})
            self._asig.done.emit(items)
        threading.Thread(target=work, daemon=True).start()

    def _attached(self, items) -> None:
        for it in items:
            if "error" in it:
                self.jsb.emit({"t": "toast", "text": "Copie impossible : " + it["error"], "err": True})
            else:
                self._attach.append(it)
        self._emit_attached()
        ok = [i for i in items if "error" not in i]
        if ok:
            self.jsb.emit({"t": "toast", "text": f"{len(ok)} fichier(s) joint(s) : ils partiront avec ton prochain message."})

    def _emit_attached(self) -> None:
        if hasattr(self, "jsb"):
            self.jsb.emit({"t": "attached", "items": [{"name": i["name"], "path": i["path"], "size": self._size_text(i["size"])}
                                                       for i in self._attach]})

    def pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Joindre des fichiers")
        self.attach_paths(paths)

    def paste_clipboard(self) -> None:
        """Ctrl+V : une image du presse-papiers (capture d'écran) ou des fichiers copiés deviennent des pièces jointes."""
        from PySide6.QtGui import QGuiApplication
        cb = QGuiApplication.clipboard()
        md = cb.mimeData()
        if md is None:
            return
        paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md.hasUrls() else []
        if paths:
            self.attach_paths(paths)
            return
        if md.hasImage():
            img = cb.image()
            if not img.isNull():
                target = self._unique(self._attach_dir(), time.strftime("capture-%Y%m%d-%H%M%S.png"))
                if img.save(str(target), "PNG"):
                    self._attached([{"name": target.name, "path": str(target), "size": target.stat().st_size}])
                    return
        self.jsb.emit({"t": "toast", "text": "Rien à coller : le presse-papiers ne contient ni image ni fichier.", "err": True})

    def drop_data(self, name: str, b64: str) -> None:
        """Repli : fichier déposé dont le chemin n'est pas connu, reçu en base64 depuis la page."""
        try:
            target = self._unique(self._attach_dir(), name)
            target.write_bytes(base64.b64decode(b64))
            self._attached([{"name": target.name, "path": str(target), "size": target.stat().st_size}])
        except Exception as e:  # noqa: BLE001
            self.jsb.emit({"t": "toast", "text": f"Fichier non joint : {e}", "err": True})

    def detach_file(self, path: str) -> None:
        self._attach = [i for i in self._attach if i["path"] != path]
        self._emit_attached()

    def open_attach_folder(self) -> None:
        d = data_dir() / "pieces_jointes"
        d.mkdir(parents=True, exist_ok=True)
        os.startfile(str(d))

    def compose_attachments(self, text: str) -> str:
        """Ajoute au message la liste des fichiers joints (avec leur chemin) et les note en mémoire pour les retrouver plus tard."""
        items, self._attach = self._attach, []
        if not items:
            return text
        self._emit_attached()
        lines = "\n".join(f"- {i['path']} ({self._size_text(i['size'])})" for i in items)
        base = text.strip() or "Regarde les fichiers joints."
        try:
            import jimmy_mem
            jimmy_mem.add_note(f"Pièces jointes du {time.strftime('%d/%m/%Y %H:%M')}",
                               f"Jointes à la demande « {base[:100]} » :\n{lines}", projet="Pièces jointes", tags="pieces-jointes")
        except Exception:  # noqa: BLE001
            pass
        return f"{base}\n\n[Fichiers joints, copiés par Jimmy dans son dossier des pièces jointes :\n{lines}\n]"

    def _push_all(self) -> None:
        """La page vient de se charger : on lui renvoie l'état courant."""
        self._refresh_folder_label()
        self._refresh_ctx()
        self._refresh_placeholder()
        self._push_local_stats()
        self._emit_attached()
        self.refresh_sessions()
        self.refresh_usage()
        self.set_state(self.listener.state if self.listener.state not in ("loading", "sent") else "loading")

    def _apply_look(self) -> None:
        main, second = ACCENTS.get(self.cfg.get("accent"), ACCENTS["Cyan néon"])
        THEME.update(accent=main, accent2=second, effects=bool(self.cfg.get("effects", True)))
        theme.set_accent(main)
        self.setStyleSheet(W.themed_style(self.cfg))      # les fenêtres Qt (réglages, questions) gardent le thème
        QApplication.setWindowIcon(W.make_icon(256, second if main.lower() != "#22d3ee" else None,
                                               main if main.lower() != "#22d3ee" else None))
        if hasattr(self, "jsb"):
            self._push_prefs()
        self._refresh_ctx()

    def _arm_glitch(self) -> None:
        if hasattr(self, "bridge") and hasattr(self, "_glitch_timer"):
            W.JimmyWindow._arm_glitch(self)

    def _micro_glitch(self) -> None:
        """Mêmes glitchs que l'ancien Jimmy (morceaux d'écran décalés, double image cyan/magenta, déchirures, parasites),
        seulement quand le thème Cyberpsychose est choisi (ou quand le quota est presque épuisé)."""
        level = self._psy_level() if hasattr(self, "bridge") else 0.0
        if level > 0 and self.cfg.get("effects", True) and self.isVisible() and not self.isMinimized():
            self.sweep.play("micro", QRectF(self.rect()), 1.0 + 0.9 * level)
        self._arm_glitch()

    def _apply_psychosis(self) -> None:
        level = float(self._psy_level()) if hasattr(self, "bridge") else 0.0
        if hasattr(self, "speaker"):
            self.speaker.glitch_level = level if self.cfg.get("voice_glitch", True) else 0.0
        if hasattr(self, "jsb"):
            self.jsb.emit({"t": "psy", "level": level})

    def _swap_anim(self) -> None:
        if self._psy_level() > 0 and self.cfg.get("effects", True):
            self.sweep.play("switch", QRectF(self.view.geometry()), 1.0)       # balayage + glitch comme avant
        self.jsb.emit({"t": "swap"})

    def _chat_region(self):
        from PySide6.QtCore import QRectF
        return QRectF(0, 0, self.width(), self.height())

    def _refresh_placeholder(self) -> None:
        route = self._route() if hasattr(self, "_route") else "claude"
        who = {"local": "à l'IA locale", "auto": "(Auto : l'IA locale d'abord)"}.get(route, "")
        self.input.setPlaceholderText(f"Écris {who} ici, ou dis « {self._wake_label()} »".replace("  ", " "))

    def refresh_sessions(self) -> None:
        wd = self.bridge.workdir()
        self._finalize_handoff()
        full = sessions.full_ids()
        listed = sessions.list_sessions(wd)
        sessions.ensure_names(listed)
        names = sessions.load_names()
        cache = [{"id": sid, "title": title, "when": when, "full": sid in full,
                  "tip": title if (names.get(sid) or {}).get("manual") else (sessions.first_request(wd, sid) or title)}
                 for sid, title, when in listed]
        self._sessions_cache = cache
        self.jsb.emit({"t": "sessions", "items": cache, "current": self._current_sid() or ""})
        self._remote_emit(self._sessions_event())

    def _on_usage(self, data) -> None:
        super()._on_usage(data)
        for bar in (self.usage_session, self.usage_week):
            bar.push()

    def on_new(self) -> None:
        super().on_new()
        self.jsb.emit({"t": "sessions", "items": self._sessions_cache, "current": self.bridge.session_id or ""})


def selftest() -> int:
    """Ouvre la page dans un navigateur intégré invisible, vérifie que le pont Python <-> page fonctionne, écrit le résultat."""
    from PySide6.QtCore import QTimer
    from config import data_dir
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv[:1])
    out = data_dir() / "webtest.txt"
    result = {"page": "", "channel": "", "dom": ""}

    class _B(QObject):
        event = Signal(str)

        @Slot()
        def ready(self):
            result["channel"] = "ok"

    view = QWebEngineView()
    page = _Page(view)
    view.setPage(page)
    ch = QWebChannel(page)
    probe_bridge = _B()          # garder une référence : un objet Python libéré planterait la page
    ch.registerObject("bridge", probe_bridge)
    page.setWebChannel(ch)
    view.resize(900, 600)
    view.setUrl(QUrl.fromLocalFile(os.path.join(web_dir(), "index.html")))
    view.show()

    def probe():
        page.runJavaScript("document.title + '|' + (document.querySelector('#sessions') ? 'dom-ok' : 'dom-absent') + '|' + (typeof QWebChannel)",
                           lambda r: (result.update(page=str(r)), None))

    def finish():
        ok = result["channel"] == "ok" and "dom-ok" in result["page"]
        out.write_text(f"{'OK' if ok else 'ECHEC'}\n{json.dumps(result, ensure_ascii=False)}\n", encoding="utf-8")
        app.quit()

    QTimer.singleShot(4000, probe)
    QTimer.singleShot(7000, finish)
    app.exec()
    return 0 if out.exists() and out.read_text(encoding="utf-8").startswith("OK") else 1
