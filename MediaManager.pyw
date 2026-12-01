"""MEDIA MANAGER V4 — Phase 12: Plugin System (includes Phases 1–11).

Windows desktop media manager with Adobe Premiere Pro / After Effects
integration. This file is the original Media Manager (V4) with the
Adobe layer added on top of the existing Files section: every download
feature, page, setting, history entry and file action from V4 is preserved.

The Adobe side lives in the sibling ``tick_adobe`` package (local bridge) and
the ``extensions`` folder (CEP panels for Premiere Pro and After Effects).
The application stays fully usable when neither Adobe application exists.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import importlib.util
import importlib
import hashlib
import mimetypes
import urllib.request
import zipfile
import tempfile
import stat
import os
import queue
import re
import random
import shutil
import subprocess
import sys
import threading
import time
import shlex
import base64
import tkinter as tk
from datetime import datetime
from pathlib import Path, PurePosixPath
from tkinter import filedialog
from urllib.parse import urlparse

import customtkinter as ctk
try:
    from PIL import Image, ImageTk
except ImportError:
    Image = ImageTk = None
try:
    import yt_dlp
except ImportError:
    yt_dlp = None

try:
    from tick_adobe.client import ADOBE_MEDIA_EXTS, AdobeIntegration
    from tick_adobe.paths import PRODUCT_NAME
except ImportError:
    # The Adobe package is distributed beside the main script in the full project.
    # Keep the downloader launchable if only this .pyw file was copied; Adobe
    # controls remain unavailable until the original tick_adobe folder is restored.
    ADOBE_MEDIA_EXTS = {".mp4", ".mov", ".mxf", ".wav", ".mp3", ".aif", ".aiff"}
    PRODUCT_NAME = "MEDIA MANAGER"

    class AdobeIntegration:
        def __init__(self, *_args, **_kwargs):
            raise RuntimeError(
                "The tick_adobe package is missing. Restore the original tick_adobe "
                "folder beside this application to enable Adobe integration."
            )


def use_bundled_ffmpeg():
    """In the packaged .exe, put the bundled ffmpeg first on PATH."""
    bundle = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and bundle:
        os.environ["PATH"] = bundle + os.pathsep + os.environ.get("PATH", "")


def configure_local_ffmpeg():
    """Use an app-local FFmpeg install without requiring a system PATH edit."""
    local_bin = DATA_DIR / "tools" / "ffmpeg" / "bin"
    exe = local_bin / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if exe.is_file():
        os.environ["PATH"] = str(local_bin) + os.pathsep + os.environ.get("PATH", "")
    return shutil.which("ffmpeg")


def hide_helper_windows():
    """On Windows, start every helper program (such as ffmpeg) without a console window.
    yt-dlp starts ffmpeg with only a hide-window flag, which can still open a terminal."""
    if os.name != "nt" or getattr(subprocess.Popen, "_tick_hidden", False):
        return
    original_init = subprocess.Popen.__init__

    def quiet_init(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        original_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = quiet_init
    subprocess.Popen._tick_hidden = True


use_bundled_ffmpeg()
hide_helper_windows()

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("green")

BG = "#000000"
SURFACE = "#080B09"
BOARD = "#030504"
INPUT = "#101411"
LINE = "#252B27"
CYAN = "#20D878"
CYAN_DIM = "#087A3B"
CYAN_HOVER = "#35F08C"
TEXT = "#F2F5F3"
MUTED = "#9AA59E"
RED = "#F87171"
GREEN = "#6EE7A5"
AMBER = "#FBBF24"
UI_FONT = "Segoe UI" if os.name == "nt" else "Helvetica"
APP_TITLE = "MEDIA MANAGER"
APP_DIR = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
           else Path(__file__).resolve().parent)
PORTABLE_DATA_DIR = APP_DIR / "MEDIA_MANAGER_PORTABLE_DATA"
PORTABLE_MODE_MARKER = PORTABLE_DATA_DIR / "portable.mode"
PORTABLE_MODE_ACTIVE = PORTABLE_MODE_MARKER.is_file()
USER_DATA_DIR = Path.home() / ".mediamanager_downloader"
DATA_DIR = PORTABLE_DATA_DIR if PORTABLE_MODE_ACTIVE else USER_DATA_DIR
DATA_FILE = DATA_DIR / "data.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
IMAGE_OUTPUT_DIR = DATA_DIR / "generated_images"
PLUGINS_DIR = DATA_DIR / "plugins"


def set_data_directory(directory):
    """Switch all app-owned data paths together (used by Portable USB Mode)."""
    global DATA_DIR, DATA_FILE, SETTINGS_FILE, IMAGE_OUTPUT_DIR, PLUGINS_DIR
    DATA_DIR = Path(directory)
    DATA_FILE = DATA_DIR / "data.json"
    SETTINGS_FILE = DATA_DIR / "settings.json"
    IMAGE_OUTPUT_DIR = DATA_DIR / "generated_images"
    PLUGINS_DIR = DATA_DIR / "plugins"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    IMAGE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    configure_local_ffmpeg()
configure_local_ffmpeg()
QUALITY_HEIGHTS = {"4K (2160p)": 2160, "1080p": 1080, "720p": 720, "480p": 480}
SELECTED = "#14251B"
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"}
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".ogg", ".opus", ".flac", ".aac"}
FILE_LIST_LIMIT = 300


def F(size, weight="normal"):
    return ctk.CTkFont(family=UI_FONT, size=size, weight=weight)


def clamp(value, low, high):
    return max(low, min(high, value))


def valid_url(url):
    try:
        parsed = urlparse(url)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


def format_duration(seconds):
    if not seconds:
        return ""
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_size(num_bytes):
    size = float(num_bytes)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def short_name(name, limit=70):
    return name if len(name) <= limit else name[:limit - 3] + "..."


def media_kind(path):
    """Return 'video', 'audio', or '' for anything else, based on the file extension."""
    ext = path.suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    return ""


def is_creative_commons(url):
    """Load the full video info and check whether its license is Creative Commons."""
    opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return ((info or {}).get("license") or "").startswith("Creative Commons")
    except Exception:
        return False


def search_youtube(query, count=12, creative_commons_only=False):
    """Search YouTube with yt-dlp, so no API key is needed. Returns a list of dicts."""
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}
    fetch = count * 3 if creative_commons_only else count
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{fetch}:{query}", download=False)
    results = []
    for entry in (info or {}).get("entries") or []:
        video_id = entry.get("id")
        if not video_id:
            continue
        results.append({
            "title": entry.get("title") or "Untitled",
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "channel": entry.get("channel") or entry.get("uploader") or "",
            "duration": format_duration(entry.get("duration")),
        })
    if not creative_commons_only:
        return results
    # Search results don't include the license, so check candidates in small parallel batches
    kept = []
    for start in range(0, len(results), 8):
        batch = results[start:start + 8]
        with ThreadPoolExecutor(max_workers=8) as pool:
            flags = list(pool.map(lambda item: is_creative_commons(item["url"]), batch))
        kept.extend(item for item, ok in zip(batch, flags) if ok)
        if len(kept) >= count:
            break
    return kept[:count]



_VLC_DLL_DIRECTORY_HANDLES = []

def load_vlc_module():
    """Load python-vlc and locate the desktop VLC installation on Windows."""
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "VideoLAN" / "VLC",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "VideoLAN" / "VLC",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "VideoLAN" / "VLC",
        ]
        vlc_dir = next((p for p in candidates if (p / "libvlc.dll").is_file()), None)
        if vlc_dir is None:
            raise RuntimeError(
                "VLC desktop application was not found. Install VLC 64-bit, "
                "then restart Media Manager and try again."
            )
        try:
            if hasattr(os, "add_dll_directory"):
                _VLC_DLL_DIRECTORY_HANDLES.append(os.add_dll_directory(str(vlc_dir)))
        except OSError:
            pass
        os.environ["PATH"] = str(vlc_dir) + os.pathsep + os.environ.get("PATH", "")
        plugins = vlc_dir / "plugins"
        if plugins.is_dir():
            os.environ["VLC_PLUGIN_PATH"] = str(plugins)
    try:
        import vlc
    except Exception as exc:
        raise RuntimeError(
            "Could not load VLC's playback engine. Install VLC desktop (64-bit) "
            "and run `py -m pip install --upgrade python-vlc`. Details: " + str(exc)
        ) from exc
    return vlc

class DownloadAborted(Exception):
    """Raised inside the progress hook to stop a transfer."""


class Store:
    """Download history and the Pong best rally, saved as JSON in the home folder."""

    def __init__(self):
        self.data = {"history": [], "pong_best": 0}
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            self.data.update(json.loads(DATA_FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            DATA_FILE.write_text(json.dumps(
                self.data, indent=2), encoding="utf-8")
        except OSError:
            pass

    def add_history(self, title, fmt, folder):
        self.data["history"].insert(0, {
            "title": title,
            "format": fmt,
            "folder": folder,
            "date": datetime.now().strftime("%d %b %Y, %H:%M"),
        })
        del self.data["history"][100:]
        self.save()

    def best(self):
        return int(self.data.get("pong_best", 0))

    def set_best(self, score):
        self.data["pong_best"] = score
        self.save()


class PongGame(ctk.CTkFrame):
    """Pong against the computer. W/S or the arrow keys move your paddle, SPACE starts or
    pauses, and the first to 7 points wins. Your best rally is saved."""

    W, H = 800, 500
    PADDLE_H, PADDLE_W, MARGIN = 90, 12, 28
    BALL_R = 8
    PLAYER_SPEED = 9
    CPU_SPEED = 5.6
    WIN_POINTS = 7
    UP_KEYS = ("Up", "w", "W")
    DOWN_KEYS = ("Down", "s", "S")

    def __init__(self, master, store):
        super().__init__(master, fg_color=SURFACE, corner_radius=16,
                         border_width=1, border_color=LINE)
        self.store = store
        self.pressed = set()
        self.after_id = None
        self.running = False
        self.started = False
        self.canvas = tk.Canvas(self, bg=BOARD, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True, padx=16, pady=(16, 8))
        self.info = ctk.CTkLabel(self, text="", font=F(13), text_color=MUTED)
        self.info.pack(pady=(0, 14))
        self.canvas.bind("<Configure>", lambda _e: self.draw())
        self.canvas.bind("<Button-1>", lambda _e: self.canvas.focus_set())
        self.canvas.bind("<KeyPress>", self.on_key_press)
        self.canvas.bind("<KeyRelease>", self.on_key_release)
        self.canvas.bind("<FocusOut>", lambda _e: self.pressed.clear())
        self.reset()

    def reset(self):
        self.pause()
        self.player_score = 0
        self.cpu_score = 0
        self.rally = 0
        self.over = False
        self.started = False
        self.pressed.clear()
        self.player_y = self.H / 2
        self.cpu_y = self.H / 2
        self.serve(toward_player=random.random() < 0.5)
        self.draw()

    def serve(self, toward_player):
        self.ball_x = self.W / 2
        self.ball_y = self.H / 2
        self.ball_vx = -6.0 if toward_player else 6.0
        self.ball_vy = random.choice((-1, 1)) * random.uniform(1.5, 3.0)

    def pause(self):
        self.running = False
        if self.after_id:
            self.after_cancel(self.after_id)
            self.after_id = None

    def start(self):
        if self.running:
            return
        if self.over:
            self.reset()
        self.running = True
        self.started = True
        self.canvas.focus_set()
        self.tick()

    def toggle(self):
        if self.running:
            self.pause()
            self.draw()
        else:
            self.start()

    def tick(self):
        if not self.running:
            return
        self.step()
        self.draw()
        if self.running:
            self.after_id = self.after(16, self.tick)

    def step(self):
        half = self.PADDLE_H / 2
        r = self.BALL_R
        up = any(key in self.pressed for key in self.UP_KEYS)
        down = any(key in self.pressed for key in self.DOWN_KEYS)
        self.player_y = clamp(self.player_y + (down - up) * self.PLAYER_SPEED,
                              half, self.H - half)
        # The computer follows the ball, a little slower than the player can move
        self.cpu_y = clamp(self.cpu_y + clamp(self.ball_y - self.cpu_y,
                                              -self.CPU_SPEED, self.CPU_SPEED),
                           half, self.H - half)

        self.ball_x += self.ball_vx
        self.ball_y += self.ball_vy
        if self.ball_y - r <= 0:
            self.ball_y = r
            self.ball_vy = abs(self.ball_vy)
        elif self.ball_y + r >= self.H:
            self.ball_y = self.H - r
            self.ball_vy = -abs(self.ball_vy)

        player_edge = self.MARGIN + self.PADDLE_W
        cpu_edge = self.W - self.MARGIN - self.PADDLE_W
        if (self.ball_vx < 0 and self.ball_x - r <= player_edge
                and abs(self.ball_y - self.player_y) <= half + r):
            self.ball_x = player_edge + r
            self.bounce(self.player_y, moving_right=True)
        elif (self.ball_vx > 0 and self.ball_x + r >= cpu_edge
                and abs(self.ball_y - self.cpu_y) <= half + r):
            self.ball_x = cpu_edge - r
            self.bounce(self.cpu_y, moving_right=False)
        elif self.ball_x + r < 0:
            self.point_scored(player_scored=False)
        elif self.ball_x - r > self.W:
            self.point_scored(player_scored=True)

    def bounce(self, paddle_y, moving_right):
        half = self.PADDLE_H / 2
        speed = min(abs(self.ball_vx) * 1.05, 14.0)
        self.ball_vx = speed if moving_right else -speed
        # Hitting the edge of the paddle sends the ball off at a steeper angle
        offset = (self.ball_y - paddle_y) / half
        self.ball_vy = clamp(self.ball_vy + offset * 3.0, -9.0, 9.0)
        self.rally += 1

    def point_scored(self, player_scored):
        if self.rally > self.store.best():
            self.store.set_best(self.rally)
        self.rally = 0
        if player_scored:
            self.player_score += 1
        else:
            self.cpu_score += 1
        if self.player_score >= self.WIN_POINTS or self.cpu_score >= self.WIN_POINTS:
            self.end()
        else:
            # Serve toward the side that just conceded the point
            self.serve(toward_player=not player_scored)

    def end(self):
        self.pause()
        self.over = True
        self.draw()

    def on_key_press(self, event):
        if event.keysym == "space":
            self.toggle()
        else:
            self.pressed.add(event.keysym)

    def on_key_release(self, event):
        self.pressed.discard(event.keysym)

    def draw(self):
        c = self.canvas
        c.delete("all")
        w, h = max(c.winfo_width(), 40), max(c.winfo_height(), 40)
        s = min(w / self.W, h / self.H)
        ox, oy = (w - self.W * s) / 2, (h - self.H * s) / 2

        def sx(x):
            return ox + x * s

        def sy(y):
            return oy + y * s

        c.create_rectangle(sx(0), sy(0), sx(self.W), sy(self.H), outline=LINE, width=2)
        for y in range(0, self.H, 40):
            c.create_line(sx(self.W / 2), sy(y), sx(self.W / 2), sy(y + 20),
                          fill=LINE, width=2)

        half = self.PADDLE_H / 2
        left = self.MARGIN
        right = self.W - self.MARGIN - self.PADDLE_W
        c.create_rectangle(sx(left), sy(self.player_y - half), sx(left + self.PADDLE_W),
                           sy(self.player_y + half), fill=CYAN, outline="")
        c.create_rectangle(sx(right), sy(self.cpu_y - half), sx(right + self.PADDLE_W),
                           sy(self.cpu_y + half), fill=MUTED, outline="")
        r = self.BALL_R
        c.create_oval(sx(self.ball_x - r), sy(self.ball_y - r),
                      sx(self.ball_x + r), sy(self.ball_y + r), fill=AMBER, outline="")

        size = max(12, int(44 * s))
        c.create_text(sx(self.W * 0.25), sy(70), text=str(self.player_score),
                      fill=CYAN, font=(UI_FONT, size, "bold"))
        c.create_text(sx(self.W * 0.75), sy(70), text=str(self.cpu_score),
                      fill=MUTED, font=(UI_FONT, size, "bold"))

        if not self.running:
            if self.over:
                msg = ("You win! Press SPACE to play again"
                       if self.player_score > self.cpu_score
                       else "Computer wins. Press SPACE to play again")
            elif self.started:
                msg = "Paused. Press SPACE to continue"
            else:
                msg = "Press SPACE to start. W/S or arrow keys move"
            c.create_text(w // 2, h // 2, text=msg, fill=TEXT, font=(UI_FONT, 14, "bold"))
        self.info.configure(
            text=(f"You {self.player_score}  -  {self.cpu_score} CPU   |   "
                  f"First to {self.WIN_POINTS}   |   Best rally {self.store.best()}"))



class TickDialog(ctk.CTkToplevel):
    """A small dialog in the app's style, used for renaming, naming a new folder, and
    confirming a delete. ask() returns the typed text, True for a confirmation, or None."""

    def __init__(self, master, title, message, initial="", ok_text="OK",
                 danger=False, ask_text=True):
        super().__init__(master, fg_color=BG)
        self.title(title)
        self.resizable(False, False)
        self.transient(master)
        self.result = None

        box = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=16,
                           border_width=1, border_color=LINE)
        box.pack(fill="both", expand=True, padx=20, pady=20)
        inner = ctk.CTkFrame(box, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=24, pady=22)
        ctk.CTkLabel(inner, text=title, font=F(20, "bold"), text_color=TEXT,
                     anchor="w").pack(fill="x")
        ctk.CTkLabel(inner, text=message, font=F(14), text_color=MUTED, anchor="w",
                     justify="left", wraplength=420).pack(fill="x", pady=(8, 14))

        self.entry = None
        if ask_text:
            self.entry = ctk.CTkEntry(inner, width=420, height=44, corner_radius=10,
                                      border_color=LINE, fg_color=INPUT, text_color=TEXT,
                                      font=F(15))
            self.entry.pack(fill="x")
            self.entry.insert(0, initial)

        buttons = ctk.CTkFrame(inner, fg_color="transparent")
        buttons.pack(fill="x", pady=(20, 0))
        ctk.CTkButton(buttons, text=ok_text, width=130, height=40, corner_radius=10,
                      fg_color=RED if danger else CYAN,
                      hover_color="#B91C1C" if danger else CYAN_HOVER,
                      text_color=TEXT if danger else BG, font=F(14, "bold"),
                      command=self.accept).pack(side="right")
        ctk.CTkButton(buttons, text="Cancel", width=110, height=40, corner_radius=10,
                      fg_color="transparent", border_width=1, border_color=LINE,
                      hover_color=SURFACE, text_color=TEXT, font=F(14, "bold"),
                      command=self.destroy).pack(side="right", padx=(0, 10))

        self.bind("<Return>", lambda _e: self.accept())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.after(120, self.focus_in)

    def focus_in(self):
        try:
            self.grab_set()
        except tk.TclError:
            pass
        if self.entry:
            self.entry.focus_set()

    def accept(self):
        self.result = self.entry.get().strip() if self.entry else True
        self.destroy()

    def ask(self):
        self.wait_window()
        return self.result


PLUGIN_API_VERSION = 1
PLUGIN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def read_plugin_manifest(plugin_dir):
    """Validate a local TICK plugin package without importing or executing it."""
    root = Path(plugin_dir)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Plugin folder is missing or is a symbolic link.")
    manifest_path = root / "plugin.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError("plugin.json is missing.")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"plugin.json could not be read: {error}") from error
    if not isinstance(manifest, dict):
        raise ValueError("plugin.json must contain a JSON object.")

    plugin_id = manifest.get("id")
    if not isinstance(plugin_id, str) or not PLUGIN_ID_PATTERN.fullmatch(plugin_id):
        raise ValueError("Plugin id must use 1–64 letters, numbers, underscores or hyphens.")
    required_text = ("name", "version", "description", "author", "entrypoint")
    for field in required_text:
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Plugin manifest field '{field}' is required.")
        if len(value) > (300 if field == "description" else 80):
            raise ValueError(f"Plugin manifest field '{field}' is too long.")
    if manifest.get("api_version") != PLUGIN_API_VERSION:
        raise ValueError(f"This plugin requires an unsupported Media Manager plugin API version. Media Manager supports version {PLUGIN_API_VERSION}.")

    entrypoint = manifest["entrypoint"].strip()
    if (Path(entrypoint).name != entrypoint or "/" in entrypoint or "\\" in entrypoint
            or not entrypoint.lower().endswith(".py")):
        raise ValueError("The entrypoint must be a Python file directly inside the plugin folder.")
    entry_path = root / entrypoint
    if entry_path.is_symlink() or not entry_path.is_file():
        raise ValueError("The plugin entrypoint file is missing or is a symbolic link.")
    try:
        entry_path.resolve().relative_to(root.resolve())
    except ValueError as error:
        raise ValueError("The plugin entrypoint is outside its package folder.") from error

    clean = dict(manifest)
    clean["id"] = plugin_id
    clean["name"] = manifest["name"].strip()
    clean["version"] = manifest["version"].strip()
    clean["description"] = manifest["description"].strip()
    clean["author"] = manifest["author"].strip()
    clean["entrypoint"] = entrypoint
    return clean


class TickPluginAPI:
    """Small documented interface passed to trusted plugins (not a Python sandbox)."""

    def __init__(self, app, plugin_id):
        self._app = app
        self.plugin_id = plugin_id
        self.actions = []

    @property
    def api_version(self):
        return PLUGIN_API_VERSION

    def add_action(self, label, callback, description=""):
        if not isinstance(label, str) or not label.strip() or len(label) > 60:
            raise ValueError("Action labels must contain 1–60 characters.")
        if not callable(callback):
            raise TypeError("Plugin actions must be callable.")
        if len(self.actions) >= 8:
            raise ValueError("A plugin can register up to 8 actions.")
        self.actions.append({
            "label": label.strip(),
            "description": str(description or "")[:160],
            "callback": callback,
        })

    def notify(self, title, message, success=True):
        self._app.show_task_notification(str(title)[:80], str(message)[:240], success=bool(success))


def register_windows_media_open_with():
    """Register the packaged Media Manager executable in Windows Open with."""
    if os.name != "nt":
        raise RuntimeError("Windows File Explorer integration is only available on Windows.")
    import winreg

    app_exe = Path(sys.executable).resolve()
    if not getattr(sys, "frozen", False):
        raise RuntimeError(
            "Open with registration is available in the installed Media Manager build. "
            "Build and launch Media Manager.exe first."
        )
    icon_file = APP_DIR / "AppIcon.ico"
    icon_value = f'"{icon_file}"' if icon_file.is_file() else f'"{app_exe}",0'
    command = f'"{app_exe}" "%1"'
    prog_id = "TICK.MediaManager.File"
    extensions = sorted(VIDEO_EXTS | AUDIO_EXTS | {".m4v", ".aif", ".aiff"})

    # ProgID: the actual packaged EXE is always the handler (never python.exe).
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog_id}") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "Media Manager media file")
        winreg.SetValueEx(key, "FriendlyAppName", 0, winreg.REG_SZ, "Media Manager")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog_id}\DefaultIcon") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, icon_value)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog_id}\shell\open\command") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)

    # Register the application itself and its supported media types for Open with.
    app_key = rf"Software\Classes\Applications\{app_exe.name}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, app_key + r"\DefaultIcon") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, icon_value)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, app_key + r"\shell\open\command") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, app_key + r"\SupportedTypes") as key:
        for ext in extensions:
            winreg.SetValueEx(key, ext, 0, winreg.REG_SZ, "")

    for ext in extensions:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{ext}\OpenWithProgids") as key:
            winreg.SetValueEx(key, prog_id, 0, winreg.REG_NONE, b"")
    return len(extensions)


def unregister_windows_media_open_with():
    """Remove only Media Manager's per-user Open with entries."""
    if os.name != "nt":
        raise RuntimeError("Windows File Explorer integration is only available on Windows.")
    import winreg
    prog_id = "TICK.MediaManager.File"
    extensions = sorted(VIDEO_EXTS | AUDIO_EXTS | {".m4v", ".aif", ".aiff"})
    for ext in extensions:
        key_path = rf"Software\Classes\{ext}\OpenWithProgids"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                try:
                    winreg.DeleteValue(key, prog_id)
                except FileNotFoundError:
                    pass
        except FileNotFoundError:
            pass
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog_id}\shell\open\command")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog_id}\shell\open")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog_id}\shell")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog_id}\DefaultIcon")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog_id}")
    except FileNotFoundError:
        pass
    app_key = rf"Software\Classes\Applications\Media Manager.exe"
    for suffix in (r"\SupportedTypes", r"\shell\open\command", r"\shell\open", r"\shell", r"\DefaultIcon", ""):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, app_key + suffix)
        except FileNotFoundError:
            pass


class TickMediaDownloader(ctk.CTk):

    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1440x900")
        self.minsize(1100, 720)
        try:
            # open maximized so it fits 4K and laptop screens
            self.state("zoomed")
        except tk.TclError:
            pass
        self.configure(fg_color=BG)
        self._tick_bg_source = None
        self._tick_bg_photo = None
        self._tick_bg_label = None
        self._tick_bg_resize_job = None
        if Image is not None and ImageTk is not None:
            try:
                background_path = APP_DIR / "assets" / "tick_background.jpg"
                if background_path.is_file():
                    self._tick_bg_source = Image.open(background_path).convert("RGB")
                    self._tick_bg_label = tk.Label(self, bd=0, highlightthickness=0)
                    self._tick_bg_label.place(x=0, y=0, relwidth=1, relheight=1)
                    self.bind("<Configure>", self._tick_background_resize, add="+")
                    self.after(60, self._apply_tick_background)
            except Exception:
                self._tick_bg_source = None

        self.store = Store()
        self.settings = self.load_settings()
        self.current_theme = self.settings.get("theme", "Dark")
        self.apply_theme(self.current_theme)
        IMAGE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        self.normal_download_dir = Path.home() / "Downloads"
        self.save_dir = (DATA_DIR / "Downloads" if PORTABLE_MODE_ACTIVE
                         else self.normal_download_dir)
        self.save_dir.mkdir(parents=True, exist_ok=True)
        self.storage_scan_path = self.save_dir
        self.storage_scan_busy = False
        self.ui_queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.downloading = False
        self.searching = False
        self.is_fullscreen = False
        self.last_title = ""
        self.current_format = "Video"
        self.nav_buttons = {}
        # Adobe integration state (V1). Kept separate from the downloader so a
        # missing/broken Adobe install can never interrupt a transfer.
        self.adobe = None
        self.adobe_statuses = {}
        self.download_candidates = set()
        self.download_started = 0.0
        self.last_download_path = None
        self.download_queue = []
        self.queue_running = False
        # Phase 6 Smart Clipboard: monitoring is OFF until the user enables it.
        self.clipboard_monitoring = False
        self.clipboard_last_text = ""
        self.clipboard_links = []
        self.clipboard_selected_url = None
        self.clipboard_seen = set()
        # Phase 8 File Inspector state.
        self.file_inspector_current_path = None
        self.file_inspector_hash_busy = False
        # Phase 11 Backup & Restore state. Backups run in a worker thread.
        self.backup_busy = False
        # Phase 12 Plugin System. Only plugins explicitly enabled by the user are loaded.
        self.plugin_enabled_ids = set(
            item for item in self.settings.get("enabled_plugins", [])
            if isinstance(item, str) and PLUGIN_ID_PATTERN.fullmatch(item)
        )
        self.plugin_runtimes = {}
        self.plugin_load_errors = {}

        self.build_nav()
        self.content = ctk.CTkFrame(self.shell, fg_color="transparent")
        self.content.pack(side="left", fill="both", expand=True,
                          padx=(28, 28), pady=(20, 24))
        self.pages = {
            "home": self.build_home(),
            "downloads": self.build_downloads(),
            "batch": self.build_batch_processing(),
            "files": self.build_files(),
            "inspector": self.build_file_inspector(),
            "storage": self.build_storage_manager(),
            "portable": self.build_portable_mode(),
            "backup": self.build_backup_restore(),
            "plugins": self.build_plugin_manager(),
            "library": self.build_media_library(),
            "search": self.build_search(),
            "convert": self.build_convert(),
            "player": self.build_media_player(),
            "clipboard": self.build_smart_clipboard(),
            "karaoke": self.build_karaoke(),
            "image_studio": self.build_image_studio(),
            "ai_image": self.build_ai_image(),
            "settings": self.build_settings(),
            "history": self.build_history(),
        }
        self.show_page("home")
        self._load_enabled_plugins_on_startup()

        self.bind("<F11>", self.toggle_fullscreen)
        self.bind("<Escape>", lambda _e: self.set_fullscreen(False))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.start_adobe_integration()
        self.after(100, self.process_queue)
        self.after(700, self.clipboard_poll)

    def show_task_notification(self, title, message, success=True):
        """Show an in-app toast overlay that stays above the main window."""
        try:
            old = getattr(self, "_task_toast", None)
            if old is not None and old.winfo_exists():
                old.destroy()
            toast = ctk.CTkFrame(
                self, fg_color=SURFACE, corner_radius=12,
                border_width=1, border_color=GREEN if success else RED
            )
            self._task_toast = toast
            toast.place(relx=1.0, x=-22, y=58, anchor="ne")
            ctk.CTkLabel(
                toast, text="✓  " + str(title), font=F(13, "bold"),
                text_color=GREEN if success else RED
            ).pack(anchor="w", padx=16, pady=(12, 3))
            ctk.CTkLabel(
                toast, text=str(message)[:115], font=F(11),
                text_color=TEXT, wraplength=300, justify="left"
            ).pack(anchor="w", padx=16, pady=(0, 12))
            toast.lift()
            self.after(7000, lambda: self._hide_task_notification(toast))
            try:
                self.bell()
            except Exception:
                pass
        except Exception:
            try:
                self.bell()
            except Exception:
                pass

    def _hide_task_notification(self, toast):
        try:
            if toast.winfo_exists():
                toast.destroy()
        except Exception:
            pass

    # ---------- first-run dependency setup ----------

    def dependency_state(self):
        return {
            "yt_dlp": yt_dlp is not None,
            "ffmpeg": bool(shutil.which("ffmpeg")),
        }

    def show_first_run_setup(self):
        """Show a setup window only when a required tool is missing."""
        state = self.dependency_state()
        if state["yt_dlp"] and state["ffmpeg"]:
            return
        if getattr(self, "setup_window", None) is not None:
            try:
                if self.setup_window.winfo_exists():
                    self.setup_window.lift()
                    return
            except Exception:
                pass

        win = ctk.CTkToplevel(self)
        self.setup_window = win
        win.title("MEDIA MANAGER — First-run setup")
        win.geometry("620x510")
        win.resizable(False, False)
        win.configure(fg_color=BG)
        win.transient(self)
        win.grab_set()

        ctk.CTkLabel(
            win, text="WELCOME TO MEDIA MANAGER", font=F(27, "bold"), text_color=CYAN
        ).pack(anchor="w", padx=30, pady=(26, 4))
        ctk.CTkLabel(
            win, text="Let's prepare the tools this app needs.",
            font=F(15), text_color=TEXT
        ).pack(anchor="w", padx=30, pady=(0, 18))

        self.setup_status_labels = {}
        for key, title, description in (
            ("yt_dlp", "yt-dlp", "Required for link-based video and audio downloads."),
            ("ffmpeg", "FFmpeg", "Required for merging, audio extraction and conversion."),
        ):
            card = ctk.CTkFrame(
                win, fg_color=SURFACE, corner_radius=14,
                border_width=1, border_color=LINE
            )
            card.pack(fill="x", padx=26, pady=7)
            ctk.CTkLabel(
                card, text=title, font=F(17, "bold"), text_color=TEXT
            ).pack(anchor="w", padx=18, pady=(14, 2))
            ctk.CTkLabel(
                card, text=description, font=F(12), text_color=MUTED
            ).pack(anchor="w", padx=18)
            status = ctk.CTkLabel(
                card, text="Checking…", font=F(12, "bold"), text_color=AMBER
            )
            status.pack(anchor="w", padx=18, pady=(7, 4))
            button = ctk.CTkButton(
                card, text=f"Download / Install {title}", height=34,
                corner_radius=9, fg_color=CYAN_DIM, hover_color=CYAN,
                text_color="white", font=F(12, "bold"),
                command=lambda item=key: self.install_dependency(item)
            )
            button.pack(anchor="e", padx=16, pady=(0, 14))
            self.setup_status_labels[key] = (status, button)

        self.setup_overall = ctk.CTkLabel(
            win, text="FFmpeg download is approximately 100 MB.",
            font=F(11), text_color=MUTED
        )
        self.setup_overall.pack(anchor="w", padx=30, pady=(10, 4))

        footer = ctk.CTkFrame(win, fg_color="transparent")
        footer.pack(fill="x", padx=26, pady=(8, 22))
        ctk.CTkButton(
            footer, text="Check again", width=130, height=36,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=INPUT, text_color=TEXT,
            command=self.refresh_dependency_setup
        ).pack(side="left")
        ctk.CTkButton(
            footer, text="Continue to MEDIA MANAGER", width=150, height=36,
            fg_color=CYAN_DIM, hover_color=CYAN, text_color="white",
            command=win.destroy
        ).pack(side="right")
        self.refresh_dependency_setup()

    def refresh_dependency_setup(self):
        state = self.dependency_state()
        for key, installed in state.items():
            label_pair = getattr(self, "setup_status_labels", {}).get(key)
            if label_pair:
                status, button = label_pair
                status.configure(
                    text="Installed ✓" if installed else "Not installed",
                    text_color=GREEN if installed else AMBER
                )
                if installed:
                    button.configure(state="disabled", text="Installed")
                elif not getattr(self, "dependency_installing", False):
                    button.configure(state="normal")
            home_status = getattr(self, "home_dependency_status", {}).get(key)
            home_button = getattr(self, "home_dependency_buttons", {}).get(key)
            if home_status:
                home_status.configure(
                    text="Installed ✓" if installed else "Missing",
                    text_color=GREEN if installed else AMBER
                )
            if home_button:
                if installed:
                    home_button.configure(state="disabled", text="Installed")
                elif not getattr(self, "dependency_installing", False):
                    home_button.configure(state="normal", text="Install")

    def install_dependency(self, key):
        if getattr(self, "dependency_installing", False):
            return
        if key not in ("yt_dlp", "ffmpeg"):
            return
        self.dependency_installing = True
        self.dependency_cancel_event = threading.Event()
        status_pair = getattr(self, "setup_status_labels", {}).get(key)
        status = status_pair[0] if status_pair else getattr(
            self, "home_dependency_status", {}
        ).get(key)
        button = getattr(self, "home_dependency_buttons", {}).get(key)
        if status_pair:
            button = status_pair[1]
        if button:
            button.configure(state="disabled", text="Installing…")
        if status:
            status.configure(text="Installing…", text_color=AMBER)
        progress = getattr(self, "home_dependency_progress", {}).get(key)
        progress_text = getattr(self, "home_dependency_progress_text", {}).get(key)
        cancel_button = getattr(self, "home_dependency_cancel", {}).get(key)
        if progress:
            progress.set(0)
            if key == "ffmpeg":
                progress.pack(fill="x", padx=20, pady=(0, 3))
            else:
                progress.pack_forget()
        if progress_text:
            if key == "ffmpeg":
                progress_text.pack(fill="x", padx=20, pady=(0, 2))
                progress_text.configure(text="Preparing installer…")
            else:
                progress_text.pack_forget()
        if cancel_button and key == "ffmpeg":
            cancel_button.pack(anchor="e", padx=20, pady=(0, 8))
            cancel_button.configure(state="normal", text="Cancel FFmpeg installation")
        threading.Thread(
            target=self._dependency_install_worker, args=(key,), daemon=True
        ).start()

    def cancel_dependency_install(self):
        event = getattr(self, "dependency_cancel_event", None)
        if event is not None:
            event.set()
            process = getattr(self, "_dependency_process", None)
            if process is not None and process.poll() is None:
                try:
                    process.terminate()
                except Exception:
                    pass
            status = getattr(self, "home_dependency_progress_text", {}).get("ffmpeg")
            if status:
                status.configure(text="Cancelling…", text_color=AMBER)
            button = getattr(self, "home_dependency_cancel", {}).get("ffmpeg")
            if button:
                button.configure(state="disabled", text="Cancelling…")

    def _dependency_progress(self, phase, downloaded=0, total=0, speed=0, detail=""):
        self.ui_queue.put((
            "dependency_progress", phase, int(downloaded), int(total),
            float(speed), str(detail)
        ))

    def _dependency_install_worker(self, key):
        try:
            if key == "yt_dlp":
                python_exe = Path(sys.executable)
                if python_exe.name.lower() == "pythonw.exe":
                    candidate = python_exe.with_name("python.exe")
                    if candidate.exists():
                        python_exe = candidate
                result = subprocess.run(
                    [str(python_exe), "-m", "pip", "install", "--upgrade", "yt-dlp"],
                    capture_output=True, text=True, timeout=900
                )
                if result.returncode != 0:
                    detail = (result.stderr or result.stdout or "pip installation failed")
                    raise RuntimeError(detail[-900:])
                importlib.invalidate_caches()
                self.ui_queue.put(("dependency_install_done", key, True,
                                   "yt-dlp installed."))
                return

            if os.name != "nt":
                raise RuntimeError(
                    "This one-click FFmpeg installer currently supports Windows."
                )

            tools_dir = DATA_DIR / "tools"
            tools_dir.mkdir(parents=True, exist_ok=True)
            ffmpeg_root = tools_dir / "ffmpeg"
            bin_dir = ffmpeg_root / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)

            cancel_event = getattr(self, "dependency_cancel_event", None)
            if cancel_event is None:
                cancel_event = threading.Event()
                self.dependency_cancel_event = cancel_event

            # Prefer the much smaller 7z Essentials archive when 7-Zip is already
            # available. Otherwise use the official linked Essentials ZIP build.
            seven_zip = shutil.which("7z") or shutil.which("7za")
            if not seven_zip:
                for candidate in (
                    Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "7-Zip" / "7z.exe",
                    Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "7-Zip" / "7z.exe",
                ):
                    if candidate.is_file():
                        seven_zip = str(candidate)
                        break

            if seven_zip:
                archive_path = tools_dir / "ffmpeg-release-essentials.7z"
                url = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.7z"
                archive_kind = "7z"
            else:
                archive_path = tools_dir / "ffmpeg-release-essentials.zip"
                url = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
                archive_kind = "zip"

            request = urllib.request.Request(
                url, headers={"User-Agent": "MEDIA-MANAGER/1.0"}
            )
            downloaded = 0
            last_report = 0.0
            started = time.monotonic()
            with urllib.request.urlopen(request, timeout=45) as response:
                total_header = response.headers.get("Content-Length")
                total = int(total_header) if total_header and total_header.isdigit() else 0
                with open(archive_path, "wb") as target:
                    while True:
                        if cancel_event.is_set():
                            raise InterruptedError("FFmpeg installation cancelled.")
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        target.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_report >= 0.2:
                            elapsed = max(now - started, 0.001)
                            speed = downloaded / elapsed
                            self._dependency_progress(
                                "download", downloaded, total, speed,
                                "Downloading smaller 7z Essentials package"
                                if archive_kind == "7z"
                                else "Downloading Essentials ZIP (7-Zip not found)"
                            )
                            last_report = now

            self._dependency_progress(
                "download", downloaded, total, downloaded / max(time.monotonic() - started, 0.001),
                "Download complete"
            )
            if cancel_event.is_set():
                raise InterruptedError("FFmpeg installation cancelled.")

            wanted = {"ffmpeg.exe", "ffprobe.exe"}
            if archive_kind == "7z":
                self._dependency_progress("extract", 0, 0, 0,
                                           "Extracting FFmpeg Essentials with 7-Zip…")
                # Extract only the two executables required by TICK.
                extract_dir = tools_dir / "ffmpeg_extract_temp"
                extract_dir.mkdir(parents=True, exist_ok=True)
                command = [
                    seven_zip, "x", "-y", "-bsp1", "-bb0", str(archive_path),
                    "-o" + str(extract_dir), "*\\bin\\ffmpeg.exe",
                    "*\\bin\\ffprobe.exe"
                ]
                process = subprocess.Popen(
                    command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                )
                self._dependency_process = process
                try:
                    if process.stdout is not None:
                        for output_line in process.stdout:
                            if cancel_event.is_set():
                                process.terminate()
                                break
                            match = re.search(r"(\d{1,3})%", output_line)
                            if match:
                                percent = max(0, min(100, int(match.group(1))))
                                self._dependency_progress(
                                    "extract", percent, 100, 0,
                                    f"Extracting with 7-Zip: {percent}%"
                                )
                    return_code = process.wait()
                finally:
                    self._dependency_process = None
                if cancel_event.is_set():
                    raise InterruptedError("FFmpeg installation cancelled.")
                if return_code not in (0, 1):
                    raise RuntimeError("7-Zip could not extract the FFmpeg Essentials files.")
                # 7-Zip preserves the archive path; copy only the two needed executables.
                for name in wanted:
                    matches = list(extract_dir.rglob(name))
                    if matches:
                        shutil.copy2(matches[0], bin_dir / name)
                shutil.rmtree(extract_dir, ignore_errors=True)
                missing = [name for name in wanted if not (bin_dir / name).is_file()]
                if missing:
                    # 7z's e mode may flatten paths but include the executable names.
                    raise RuntimeError("7-Zip extraction did not produce: " + ", ".join(missing))
                self._dependency_progress("extract", 1, 1, 0, "Extraction complete")
            else:
                self._dependency_progress("extract", 0, 1, 0,
                                           "Reading Essentials archive…")
                with zipfile.ZipFile(archive_path, "r") as archive:
                    members = []
                    for member in archive.infolist():
                        normalized = member.filename.replace("\\", "/").lower()
                        base = Path(normalized).name
                        if base in wanted and "/bin/" in normalized:
                            members.append(member)
                    if not any(Path(m.filename).name.lower() == "ffmpeg.exe" for m in members):
                        raise RuntimeError("The Essentials archive did not contain ffmpeg.exe.")

                    total_extract = sum(m.file_size for m in members) or 1
                    extracted = 0
                    for member in members:
                        if cancel_event.is_set():
                            raise InterruptedError("FFmpeg installation cancelled.")
                        base = Path(member.filename.replace("\\", "/")).name.lower()
                        destination = bin_dir / base
                        with archive.open(member, "r") as source, open(destination, "wb") as target:
                            while True:
                                if cancel_event.is_set():
                                    raise InterruptedError("FFmpeg installation cancelled.")
                                chunk = source.read(256 * 1024)
                                if not chunk:
                                    break
                                target.write(chunk)
                                extracted += len(chunk)
                                self._dependency_progress(
                                    "extract", extracted, total_extract, 0,
                                    f"Extracting {base}"
                                )

            if cancel_event.is_set():
                raise InterruptedError("FFmpeg installation cancelled.")
            try:
                archive_path.unlink()
            except OSError:
                pass

            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
            check = subprocess.run(
                [str(bin_dir / "ffmpeg.exe"), "-version"],
                capture_output=True, text=True, timeout=25,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            if check.returncode != 0:
                raise RuntimeError("FFmpeg was extracted but did not pass its version check.")
            self._dependency_progress("complete", 1, 1, 0, "FFmpeg is ready.")
            self.ui_queue.put(("dependency_install_done", key, True,
                               "FFmpeg Essentials installed. Only ffmpeg.exe and ffprobe.exe were extracted."))
        except InterruptedError:
            try:
                if 'archive_path' in locals() and archive_path.exists():
                    archive_path.unlink()
                if 'extract_dir' in locals() and extract_dir.exists():
                    shutil.rmtree(extract_dir, ignore_errors=True)
            except OSError:
                pass
            self.ui_queue.put(("dependency_install_cancelled", key, "FFmpeg installation cancelled."))
        except Exception as error:
            self.ui_queue.put(("dependency_install_done", key, False, str(error)))

    # ---------- Adobe integration (new in V1) ----------

    def start_adobe_integration(self):
        """Start the local Adobe bridge. Never allowed to break the downloader."""
        try:
            self.adobe = AdobeIntegration(self.ui_queue)
            self.adobe.start()
            self.adobe.enable_drag(self)
        except Exception as error:  # keep downloading even if Adobe setup fails
            self.adobe = None
            self.fm_say(f"Adobe integration unavailable: {str(error)[:120]}", RED)
            return
        try:
            self.fm_build_drag_hint()
            self.fm_update_adobe()
        except Exception:
            pass

    def _tick_background_resize(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self:
            return
        if self._tick_bg_resize_job is not None:
            try:
                self.after_cancel(self._tick_bg_resize_job)
            except Exception:
                pass
        self._tick_bg_resize_job = self.after(100, self._apply_tick_background)

    def _apply_tick_background(self):
        self._tick_bg_resize_job = None
        if self._tick_bg_source is None or self._tick_bg_label is None:
            return
        try:
            width = max(1, self.winfo_width())
            height = max(1, self.winfo_height())
            image = self._tick_bg_source.resize((width, height), Image.Resampling.LANCZOS)
            self._tick_bg_photo = ImageTk.PhotoImage(image)
            self._tick_bg_label.configure(image=self._tick_bg_photo)
        except Exception:
            pass

    # ---------- navigation ----------

    def build_nav(self):
        self.shell = ctk.CTkFrame(self, fg_color="transparent")
        self.shell.pack(fill="both", expand=True)

        side = ctk.CTkFrame(self.shell, fg_color="#080F0B", corner_radius=0, width=228)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)

        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.pack(fill="x", padx=24, pady=(28, 26))
        brand_top = ctk.CTkFrame(brand, fg_color="transparent")
        brand_top.pack(fill="x")
        ctk.CTkLabel(brand_top, text="MEDIA", font=F(27, "bold"),
                     text_color=CYAN).pack(side="left")
        ctk.CTkLabel(brand, text="MEDIA MANAGER", font=F(10, "bold"),
                     text_color=MUTED).pack(anchor="w", pady=(4, 0))

        nav_area = ctk.CTkScrollableFrame(side, fg_color="transparent", corner_radius=0)
        nav_area.pack(side="top", fill="both", expand=True, padx=0, pady=0)
        ctk.CTkLabel(nav_area, text="WORKSPACE", font=F(10, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=26, pady=(0, 8))
        for key, label, glyph in (("home", "Home", "\u2302"),
                                  ("downloads", "Downloads", "\u2193"),
                                  ("batch", "Batch Processing", "\u25a3"),
                                  ("files", "Files", "\u25a4"),
                                  ("inspector", "File Inspector", "\u25c9"),
                                  ("storage", "Storage Manager", "\u25a6"),
                                  ("portable", "Portable USB Mode", "\u25ce"),
                                  ("backup", "Backup & Restore", "\u21c5"),
                                  ("plugins", "Plugin System", "\u2692"),
                                  ("library", "Media Library", "\u25a7"),
                                  ("search", "Search", "\u2315"),
                                  ("convert", "Convert", "\u266b"),
                                  ("player", "Media Player", "\u25b6"),
                                  ("clipboard", "Smart Clipboard", "\u2398"),
                                  ("karaoke", "Karaoke Studio", "\u266b"),
                                  ("image_studio", "Image Studio", "\u25a7"),
                                  ("ai_image", "AI Image Generator", "✦"),
                                  ("settings", "Settings", "⚙"),
                                  ("history", "History", "\u25f7")):
            btn = ctk.CTkButton(nav_area, text=f"  {glyph}   {label}", anchor="w",
                                height=44, corner_radius=10, fg_color="transparent",
                                hover_color=INPUT, text_color=TEXT, font=F(14, "bold"),
                                command=lambda k=key: self.show_page(k))
            btn.pack(fill="x", padx=14, pady=2)
            btn.bind("<Enter>", lambda _e, b=btn, k=key: self._nav_hover(b, k, True), add="+")
            btn.bind("<Leave>", lambda _e, b=btn, k=key: self._nav_hover(b, k, False), add="+")
            self.nav_buttons[key] = btn

        footer = ctk.CTkFrame(side, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=14, pady=18)
        ctk.CTkButton(footer, text="Fullscreen   F11", height=36, corner_radius=10,
                      fg_color="transparent", border_width=1, border_color=LINE,
                      hover_color=INPUT, text_color=CYAN, font=F(12, "bold"),
                      command=self.toggle_fullscreen).pack(fill="x")
        ctk.CTkLabel(footer, text="MEDIA MANAGER", font=F(10, "bold"),
                     text_color=MUTED).pack(pady=(12, 0))
        ctk.CTkLabel(
            footer, text="© 2026 · Made by Aadhi",
            font=F(9), text_color="#718078"
        ).pack(pady=(5, 0))

    def _nav_hover(self, button, key, hovering):
        """High-contrast tile hover state with a subtle green-glass lift effect."""
        active = getattr(self, "_active_page", "home") == key
        if hovering:
            button.configure(fg_color="#173B29", text_color="#FFFFFF", border_width=1,
                             border_color=CYAN_DIM)
        else:
            button.configure(fg_color=CYAN_DIM if active else "transparent",
                             text_color=TEXT, border_width=0)

    def show_page(self, name):
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        self._active_page = name
        for key, btn in self.nav_buttons.items():
            btn.configure(fg_color=CYAN_DIM if key == name else "transparent",
                          text_color=TEXT, border_width=0)
        if name == "home":
            self.refresh_recent()
        elif name == "history":
            self.refresh_history()
        elif name == "player":
            self.player_refresh_recent()
        elif name == "files":
            pending = self.fm_pending_select
            self.fm_pending_select = None
            if pending is not None and Path(pending).parent == self.fm_path:
                self.fm_selection = [Path(pending)]
                self.fm_anchor = Path(pending)
            self.refresh_files(select=pending)
        elif name == "library":
            self.refresh_media_library()
        elif name == "search":
            self.search_entry.focus_set()
        elif name == "storage":
            self.refresh_storage_manager()
        elif name == "portable":
            self.update_portable_status()
        elif name == "plugins":
            self.refresh_plugin_manager()
        # Re-check the timeline overlay once the new page has been laid out.
        if getattr(self, "player_seekbar_overlay", None) is not None:
            self.after(80, self.player_position_seekbar)

    # ---------- pages ----------

    def build_home(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Overview", font=F(36, "bold"), text_color=TEXT).pack(
            anchor="w", pady=(8, 0))
        ctk.CTkLabel(frame, text="Download videos and audio, play Pong while you wait, "
                                 "and review your history.",
                     font=F(15), text_color=MUTED).pack(anchor="w", pady=(4, 0))

        cards = ctk.CTkFrame(frame, fg_color="transparent")
        cards.pack(fill="x", pady=(28, 0))
        for col in range(3):
            cards.grid_columnconfigure(col, weight=1, uniform="cards")
        self.make_card(cards, 0, "Downloads",
                       "Paste a link and get videos or audio, with live progress and speed.",
                       "Open downloads", lambda: self.show_page("downloads"))
        self.make_card(cards, 1, "Pong while you wait",
                       "A quick match of Pong plays during your downloads. "
                       "Your best rally is saved.",
                       "Play Pong", lambda: self.show_page("downloads"))
        self.make_card(cards, 2, "History",
                       "Every file you've saved, newest first.",
                       "View history", lambda: self.show_page("history"))

        tools_card = ctk.CTkFrame(
            frame, fg_color=SURFACE, corner_radius=16,
            border_width=1, border_color=LINE
        )
        tools_card.pack(fill="x", pady=(24, 0))
        tools_header = ctk.CTkFrame(tools_card, fg_color="transparent")
        tools_header.pack(fill="x", padx=20, pady=(16, 4))
        ctk.CTkLabel(
            tools_header, text="REQUIRED TOOLS",
            font=F(14, "bold"), text_color=TEXT
        ).pack(side="left")
        ctk.CTkLabel(
            tools_header, text="Manage downloads and media engines",
            font=F(11), text_color=MUTED
        ).pack(side="right")

        self.home_dependency_status = {}
        self.home_dependency_buttons = {}
        self.home_dependency_progress = {}
        self.home_dependency_progress_text = {}
        self.home_dependency_cancel = {}
        for key, title, detail in (
            ("ffmpeg", "FFmpeg", "Audio extraction, merging and conversion"),
            ("yt_dlp", "yt-dlp", "Video and audio link downloading"),
        ):
            line = ctk.CTkFrame(tools_card, fg_color="transparent")
            line.pack(fill="x", padx=20, pady=8)
            info = ctk.CTkFrame(line, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(
                info, text=title, font=F(14, "bold"), text_color=TEXT
            ).pack(anchor="w")
            ctk.CTkLabel(
                info, text=detail, font=F(11), text_color=MUTED
            ).pack(anchor="w")
            status = ctk.CTkLabel(
                line, text="Checking…", font=F(11, "bold"),
                text_color=AMBER, width=105
            )
            status.pack(side="left", padx=(8, 12))
            button = ctk.CTkButton(
                line, text="Install", width=105, height=32,
                corner_radius=9, fg_color=CYAN_DIM, hover_color=CYAN,
                text_color="white", font=F(11, "bold"),
                command=lambda item=key: self.install_dependency(item)
            )
            button.pack(side="right")
            self.home_dependency_status[key] = status
            self.home_dependency_buttons[key] = button

            progress_text = ctk.CTkLabel(
                tools_card, text="", font=F(10), text_color=MUTED
            )
            progress_text.pack(fill="x", padx=20, pady=(0, 2))
            progress = ctk.CTkProgressBar(
                tools_card, height=7, corner_radius=4,
                progress_color=CYAN, fg_color=INPUT
            )
            progress.set(0)
            progress.pack(fill="x", padx=20, pady=(0, 3))
            cancel = ctk.CTkButton(
                tools_card, text="Cancel FFmpeg installation",
                width=190, height=28, corner_radius=8,
                fg_color="transparent", border_width=1,
                border_color=LINE, hover_color=INPUT,
                text_color=TEXT, font=F(10),
                command=self.cancel_dependency_install
            )
            # Only the FFmpeg row exposes the cancel action.
            if key == "ffmpeg":
                cancel.pack(anchor="e", padx=20, pady=(0, 8))
            else:
                cancel.pack_forget()
            self.home_dependency_progress[key] = progress
            self.home_dependency_progress_text[key] = progress_text
            self.home_dependency_cancel[key] = cancel
        ctk.CTkLabel(
            tools_card,
            text="Installs run in the background. FFmpeg is stored inside Media Manager's tools folder.",
            font=F(10), text_color=MUTED
        ).pack(anchor="w", padx=20, pady=(2, 14))
        self.after(250, self.refresh_dependency_setup)

        head = ctk.CTkFrame(frame, fg_color="transparent")
        head.pack(fill="x", pady=(36, 10))
        ctk.CTkLabel(head, text="RECENT ACTIVITY", font=F(13, "bold"),
                     text_color=MUTED).pack(side="left")
        ctk.CTkButton(head, text="View full history", fg_color="transparent",
                      hover_color=SURFACE, text_color=CYAN, font=F(13),
                      command=lambda: self.show_page("history")).pack(side="right")

        self.recent_box = ctk.CTkFrame(frame, fg_color=SURFACE, corner_radius=16,
                                       border_width=1, border_color=LINE)
        self.recent_box.pack(fill="both", expand=True)
        return frame

    def make_card(self, parent, col, title, body, button, command):
        box = ctk.CTkFrame(parent, fg_color=SURFACE, corner_radius=16,
                           border_width=1, border_color=LINE)
        box.grid(row=0, column=col, sticky="nsew",
                 padx=(0, 16 if col < 2 else 0))
        inner = ctk.CTkFrame(box, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=26, pady=26)
        ctk.CTkLabel(inner, text=title, font=F(20, "bold"), text_color=TEXT,
                     anchor="w").pack(fill="x")
        ctk.CTkLabel(inner, text=body, font=F(14), text_color=MUTED, anchor="w",
                     justify="left", wraplength=300).pack(fill="x", pady=(8, 20))
        ctk.CTkButton(inner, text=button, height=40, corner_radius=10, fg_color=CYAN,
                      hover_color=CYAN_HOVER, text_color=BG, font=F(
                          14, "bold"),
                      command=command).pack(anchor="w")
        self._bind_tile_hover(box, inner)

    def _bind_tile_hover(self, tile, content):
        """Animate dashboard tiles in, then provide a high-contrast hover state."""
        try:
            labels = [c for c in content.winfo_children() if isinstance(c, ctk.CTkLabel)]
            # Tk/CustomTkinter widgets do not expose per-widget alpha. A short
            # colour interpolation gives the tiles a genuine fade-in without
            # introducing a platform-specific transparency hack.
            tile.configure(fg_color=BG, border_color=BG)
            for label in labels:
                label._tick_fade_target = label.cget("text_color")
                label.configure(text_color=BG)
            self._fade_tile_in(tile, content, labels)
        except Exception:
            labels = [c for c in content.winfo_children() if isinstance(c, ctk.CTkLabel)]

        def enter(_event=None):
            try:
                tile.configure(border_color=CYAN_DIM, fg_color="#0D1711")
                for child in content.winfo_children():
                    if isinstance(child, ctk.CTkLabel):
                        child.configure(text_color=TEXT)
            except Exception:
                pass
        def leave(_event=None):
            try:
                tile.configure(border_color=LINE, fg_color=SURFACE)
                for index, label in enumerate(labels):
                    if label.winfo_exists():
                        target = label._tick_fade_target if hasattr(label, "_tick_fade_target") else (TEXT if index == 0 else "#B7C2BA")
                        label.configure(text_color=target)
            except Exception:
                pass
        for widget in (tile, content, *content.winfo_children()):
            widget.bind("<Enter>", enter, add="+")
            widget.bind("<Leave>", leave, add="+")

    def _fade_tile_in(self, tile, content, labels, step=0):
        """Fade a tile from the page background to its normal green-glass finish."""
        steps = 10
        def blend(start, end, amount):
            try:
                a = tuple(int(start[i:i+2], 16) for i in (1, 3, 5))
                b = tuple(int(end[i:i+2], 16) for i in (1, 3, 5))
                values = [round(x + (y - x) * amount) for x, y in zip(a, b)]
                return "#" + "".join(f"{v:02X}" for v in values)
            except Exception:
                return end
        try:
            if not tile.winfo_exists():
                return
            amount = min(1.0, step / steps)
            tile.configure(fg_color=blend(BG, SURFACE, amount),
                           border_color=blend(BG, LINE, amount))
            for label in labels:
                if label.winfo_exists():
                    target = getattr(label, "_tick_fade_target", TEXT)
                    label.configure(text_color=blend(BG, target, amount))
            if step < steps:
                self.after(22, lambda: self._fade_tile_in(tile, content, labels, step + 1))
        except Exception:
            pass

    def panel(self, parent):
        box = ctk.CTkFrame(parent, fg_color=SURFACE, corner_radius=16,
                           border_width=1, border_color=LINE)
        box.pack(fill="x", pady=(0, 16))
        inner = ctk.CTkFrame(box, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=24, pady=22)
        return inner

    def build_downloads(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        left = ctk.CTkFrame(frame, fg_color="transparent")
        left.pack(side="left", fill="both", expand=True, padx=(0, 24))
        right = ctk.CTkFrame(frame, fg_color="transparent", width=520)
        right.pack(side="right", fill="both")
        right.pack_propagate(False)

        ctk.CTkLabel(left, text="Downloads", font=F(36, "bold"), text_color=TEXT).pack(
            anchor="w", pady=(8, 0))
        ctk.CTkLabel(left, text="Paste a link, pick a format, and let it run.",
                     font=F(15), text_color=MUTED).pack(anchor="w", pady=(4, 24))

        form = self.panel(left)
        ctk.CTkLabel(form, text="Source URL", font=F(13, "bold"), text_color=MUTED,
                     anchor="w").pack(fill="x")
        row = ctk.CTkFrame(form, fg_color="transparent")
        row.pack(fill="x", pady=(8, 20))
        self.url_entry = ctk.CTkEntry(row, placeholder_text="https://...", height=46,
                                      corner_radius=10, border_color=LINE, fg_color=INPUT,
                                      text_color=TEXT, font=F(15))
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda _e: self.start_download())
        ctk.CTkButton(row, text="Paste", width=90, height=46, corner_radius=10,
                      fg_color=CYAN_DIM, hover_color=CYAN, text_color="#FFFFFF",
                      font=F(14, "bold"), command=self.paste_url).pack(side="left", padx=(10, 0))

        opts = ctk.CTkFrame(form, fg_color="transparent")
        opts.pack(fill="x")
        self.format_switch = ctk.CTkSegmentedButton(
            opts, values=["Video", "Audio"], height=40, corner_radius=10,
            selected_color=CYAN_DIM, selected_hover_color=CYAN_DIM,
            unselected_color=INPUT, unselected_hover_color=LINE,
            text_color=TEXT, font=F(14, "bold"), command=self.on_format,
        )
        self.format_switch.set("Video")
        self.format_switch.pack(side="left")
        self.quality_menu = ctk.CTkOptionMenu(
            opts, values=["Best", "4K (2160p)", "1080p", "720p", "480p"], width=180, height=40,
            corner_radius=10, fg_color=INPUT, button_color=LINE,
            button_hover_color=CYAN_DIM, dropdown_fg_color=SURFACE, text_color=TEXT,
            font=F(14),
        )
        self.quality_menu.pack(side="left", padx=(12, 0))

        folder = ctk.CTkFrame(form, fg_color="transparent")
        folder.pack(fill="x", pady=(20, 0))
        self.folder_label = ctk.CTkLabel(folder, text=self.short_path(self.save_dir),
                                         font=F(12), text_color=MUTED, anchor="w")
        self.folder_label.pack(side="left", fill="x", expand=True)
        for label, command in (("Change", self.choose_folder), ("Open", self.open_folder)):
            ctk.CTkButton(folder, text=label, width=90, height=32, corner_radius=8,
                          fg_color="transparent", border_width=1, border_color=LINE,
                          hover_color=SURFACE, text_color=TEXT, font=F(12),
                          command=command).pack(side="left", padx=(8, 0))

        buttons = ctk.CTkFrame(form, fg_color="transparent")
        buttons.pack(fill="x", pady=(24, 0))
        self.start_btn = ctk.CTkButton(
            buttons, text="Start download", height=50, corner_radius=12,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(16, "bold"), command=self.start_download,
        )
        self.start_btn.pack(side="left", fill="x", expand=True)
        self.queue_add_btn = ctk.CTkButton(
            buttons, text="Add to queue", width=130, height=50, corner_radius=12,
            fg_color=CYAN_DIM, hover_color=CYAN_HOVER, text_color=TEXT,
            font=F(13, "bold"), command=self.add_to_download_queue,
        )
        self.queue_add_btn.pack(side="left", padx=(10, 0))
        self.cancel_btn = ctk.CTkButton(
            buttons, text="Cancel", width=120, height=50, corner_radius=12,
            fg_color="transparent", border_width=1, border_color=RED,
            hover_color="#3A1218", text_color=RED, font=F(14, "bold"),
            state="disabled", command=self.cancel_download,
        )
        self.cancel_btn.pack(side="left", padx=(12, 0))

        progress = self.panel(left)
        top = ctk.CTkFrame(progress, fg_color="transparent")
        top.pack(fill="x")
        self.state_label = ctk.CTkLabel(top, text="Standing by", font=F(18, "bold"),
                                        text_color=TEXT)
        self.state_label.pack(side="left")
        self.percent_label = ctk.CTkLabel(top, text="0%", font=F(18, "bold"),
                                          text_color=CYAN)
        self.percent_label.pack(side="right")
        self.progress = ctk.CTkProgressBar(progress, height=12, corner_radius=6,
                                           progress_color=CYAN, fg_color=INPUT)
        self.progress.set(0)
        self.progress.pack(fill="x", pady=(16, 10))
        self.stats_label = ctk.CTkLabel(progress, text="speed --   eta --", font=F(13),
                                        text_color=MUTED, anchor="w")
        self.stats_label.pack(fill="x")

        queue_panel = self.panel(left)
        queue_head = ctk.CTkFrame(queue_panel, fg_color="transparent")
        queue_head.pack(fill="x")
        ctk.CTkLabel(queue_head, text="Download queue", font=F(17, "bold"),
                     text_color=TEXT).pack(side="left")
        self.queue_count_label = ctk.CTkLabel(queue_head, text="0 queued",
                                              font=F(12), text_color=MUTED)
        self.queue_count_label.pack(side="right")
        self.queue_items_frame = ctk.CTkFrame(queue_panel, fg_color="transparent")
        self.queue_items_frame.pack(fill="x", pady=(10, 0))
        self.refresh_download_queue()

        ctk.CTkLabel(right, text="PLAY WHILE YOU WAIT", font=F(13, "bold"),
                     text_color=MUTED, anchor="w").pack(fill="x", pady=(8, 10))
        self.pong = PongGame(right, self.store)
        self.pong.pack(fill="both", expand=True)
        return frame

    def build_history(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="History", font=F(36, "bold"), text_color=TEXT).pack(
            anchor="w", pady=(8, 0))
        ctk.CTkLabel(frame, text="Everything you've saved, newest first.", font=F(15),
                     text_color=MUTED).pack(anchor="w", pady=(4, 20))

        # Clear History button
        self.clear_history_btn = ctk.CTkButton(
            frame, text="Clear History", height=38, width=140, corner_radius=10,
            fg_color=RED, hover_color="#B91C1C", text_color=TEXT,
            font=F(12, "bold"), command=self.clear_history)
        self.clear_history_btn.pack(anchor="e", pady=(0, 14))

        scroll = ctk.CTkScrollableFrame(frame, fg_color=SURFACE, corner_radius=16,
                                        border_width=1, border_color=LINE)
        scroll.pack(fill="both", expand=True)
        self.history_body = ctk.CTkFrame(scroll, fg_color="transparent")
        self.history_body.pack(fill="both", expand=True)
        return frame

    def build_search(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Search YouTube", font=F(36, "bold"), text_color=TEXT).pack(
            anchor="w", pady=(8, 0))
        ctk.CTkLabel(frame, text="Find a video, then copy its link or send it straight to the Downloads page.",
                     font=F(15), text_color=MUTED).pack(anchor="w", pady=(4, 24))

        bar = self.panel(frame)
        row = ctk.CTkFrame(bar, fg_color="transparent")
        row.pack(fill="x")
        self.search_entry = ctk.CTkEntry(row, placeholder_text="Search for a video...", height=46,
                                         corner_radius=10, border_color=LINE, fg_color=INPUT,
                                         text_color=TEXT, font=F(15))
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search_entry.bind("<Return>", lambda _e: self.search_videos())
        self.search_btn = ctk.CTkButton(row, text="Search", width=120, height=46, corner_radius=10,
                                        fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
                                        font=F(15, "bold"), command=self.search_videos)
        self.search_btn.pack(side="left", padx=(10, 0))
        options = ctk.CTkFrame(bar, fg_color="transparent")
        options.pack(fill="x", pady=(14, 0))
        self.cc_switch = ctk.CTkSwitch(options, text="Creative Commons only", font=F(13),
                                       text_color=TEXT, progress_color=CYAN)
        self.cc_switch.pack(side="left")
        self.search_status = ctk.CTkLabel(options, text="", font=F(13), text_color=MUTED, anchor="w")
        self.search_status.pack(side="left", fill="x", expand=True, padx=(24, 0))

        scroll = ctk.CTkScrollableFrame(frame, fg_color=SURFACE, corner_radius=16,
                                        border_width=1, border_color=LINE)
        scroll.pack(fill="both", expand=True)
        self.results_body = ctk.CTkFrame(scroll, fg_color="transparent")
        self.results_body.pack(fill="both", expand=True)
        self.fill_results([], "Search for a video to see results here")
        return frame

    def fill_results(self, items, empty_text):
        for widget in self.results_body.winfo_children():
            widget.destroy()
        if not items:
            ctk.CTkLabel(self.results_body, text=empty_text, font=F(15),
                         text_color=MUTED).pack(pady=60)
            return
        for item in items:
            row = ctk.CTkFrame(self.results_body, fg_color=INPUT, corner_radius=12)
            row.pack(fill="x", padx=12, pady=6)
            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=18, pady=14)
            ctk.CTkLabel(info, text=item["title"], font=F(15, "bold"), text_color=TEXT,
                         anchor="w", justify="left", wraplength=620).pack(fill="x")
            details = "  |  ".join(part for part in (item["channel"], item["duration"]) if part)
            ctk.CTkLabel(info, text=details or "YouTube video", font=F(12), text_color=MUTED,
                         anchor="w").pack(fill="x", pady=(4, 0))
            actions = ctk.CTkFrame(row, fg_color="transparent")
            actions.pack(side="right", padx=18, pady=14)
            ctk.CTkButton(actions, text="Copy link", width=110, height=36, corner_radius=8,
                          fg_color="transparent", border_width=1, border_color=LINE,
                          hover_color=SURFACE, text_color=TEXT, font=F(13, "bold"),
                          command=lambda u=item["url"]: self.copy_link(u)).pack(side="left")
            ctk.CTkButton(actions, text="Use link", width=110, height=36, corner_radius=8,
                          fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
                          font=F(13, "bold"),
                          command=lambda u=item["url"]: self.use_link(u)).pack(side="left", padx=(10, 0))

    def search_videos(self):
        if yt_dlp is None:
            self.show_first_run_setup()
            return
        if self.searching:
            return
        query = self.search_entry.get().strip()
        if not query:
            self.search_status.configure(text="Type something to search for.", text_color=AMBER)
            return
        cc_only = bool(self.cc_switch.get())
        self.searching = True
        self.search_btn.configure(state="disabled", text="Searching...")
        if cc_only:
            status = f"Searching for Creative Commons videos: '{query}'..."
        else:
            status = f"Searching YouTube for '{query}'..."
        self.search_status.configure(text=status, text_color=CYAN)
        self.fill_results([], "Searching...")
        threading.Thread(target=self.run_search, args=(query, cc_only), daemon=True).start()

    def run_search(self, query, cc_only=False):
        try:
            results = search_youtube(query, creative_commons_only=cc_only)
            self.ui_queue.put(("search_done", query, results))
        except Exception as error:
            self.ui_queue.put(("search_failed", str(error)))

    def copy_link(self, url):
        self.clipboard_clear()
        self.clipboard_append(url)
        self.search_status.configure(text="Link copied. Paste it on the Downloads page.",
                                     text_color=GREEN)

    def use_link(self, url):
        self.url_entry.delete(0, "end")
        self.url_entry.insert(0, url)
        self.show_page("downloads")

    # ---------- Media Library (Phase 3) ----------

    MEDIA_LIBRARY_EXTS = VIDEO_EXTS | AUDIO_EXTS | {
        ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"
    }

    def build_media_library(self):
        self.media_library_roots = [
            Path(p) for p in self.settings.get("media_library_folders", [])
            if Path(p).is_dir()
        ]
        self.media_library_items = []
        self.media_library_busy = False
        self.media_library_query = ""
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        head = ctk.CTkFrame(frame, fg_color="transparent")
        head.pack(fill="x", pady=(4, 0))
        ctk.CTkLabel(head, text="Media Library", font=F(34, "bold"),
                     text_color=TEXT).pack(side="left")
        self.media_library_scan_btn = ctk.CTkButton(
            head, text="Scan library", height=40, corner_radius=10,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(13, "bold"), command=self.scan_media_library)
        self.media_library_scan_btn.pack(side="right")
        ctk.CTkLabel(frame, text="Collect videos, audio and images from folders you choose. "
                                 "Your files stay in their original locations.",
                     font=F(14), text_color=MUTED).pack(anchor="w", pady=(3, 16))

        roots_card = self.panel(frame)
        root_head = ctk.CTkFrame(roots_card, fg_color="transparent")
        root_head.pack(fill="x")
        ctk.CTkLabel(root_head, text="LIBRARY FOLDERS", font=F(12, "bold"),
                     text_color=MUTED).pack(side="left")
        ctk.CTkButton(root_head, text="＋ Add folder", height=32, width=120,
                      fg_color=CYAN_DIM, hover_color=CYAN, text_color=TEXT,
                      command=self.add_media_library_folder).pack(side="right")
        self.media_library_roots_box = ctk.CTkFrame(roots_card, fg_color="transparent")
        self.media_library_roots_box.pack(fill="x", pady=(8, 0))

        stats = ctk.CTkFrame(frame, fg_color="transparent")
        stats.pack(fill="x", pady=(14, 0))
        self.media_library_count = ctk.CTkLabel(
            stats, text="0 items", font=F(16, "bold"), text_color=TEXT)
        self.media_library_count.pack(side="left")
        self.media_library_size = ctk.CTkLabel(
            stats, text="0 B indexed", font=F(12), text_color=MUTED)
        self.media_library_size.pack(side="right")

        tools = ctk.CTkFrame(frame, fg_color="transparent")
        tools.pack(fill="x", pady=(12, 0))
        self.media_library_search = ctk.CTkEntry(
            tools, placeholder_text="Search your media by filename...",
            height=42, corner_radius=10, border_color=LINE,
            fg_color=INPUT, text_color=TEXT, font=F(14))
        self.media_library_search.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.media_library_search.bind("<KeyRelease>", self.filter_media_library)
        self.media_library_filter = ctk.CTkOptionMenu(
            tools, values=["All media", "Video", "Audio", "Images"],
            width=145, height=42, fg_color=INPUT, button_color=LINE,
            button_hover_color=CYAN_DIM, dropdown_fg_color=SURFACE,
            text_color=TEXT, command=lambda _v: self.render_media_library())
        self.media_library_filter.pack(side="right")

        self.media_library_status = ctk.CTkLabel(
            frame, text="Add a folder, then scan to build your library.",
            font=F(12), text_color=MUTED, anchor="w")
        self.media_library_status.pack(fill="x", pady=(10, 4))
        self.media_library_body = ctk.CTkScrollableFrame(
            frame, fg_color=SURFACE, corner_radius=14,
            border_width=1, border_color=LINE)
        self.media_library_body.pack(fill="both", expand=True, pady=(6, 0))
        self.render_media_library_roots()
        return frame

    def render_media_library_roots(self):
        if not hasattr(self, "media_library_roots_box"):
            return
        for child in self.media_library_roots_box.winfo_children():
            child.destroy()
        if not self.media_library_roots:
            ctk.CTkLabel(self.media_library_roots_box, text="No folders added yet.",
                         font=F(12), text_color=MUTED).pack(anchor="w", pady=4)
            return
        for root in self.media_library_roots:
            row = ctk.CTkFrame(self.media_library_roots_box, fg_color=INPUT, corner_radius=8)
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(row, text=str(root), font=F(11), text_color=TEXT,
                         anchor="w").pack(side="left", fill="x", expand=True,
                                          padx=10, pady=8)
            ctk.CTkButton(row, text="Remove", width=75, height=28,
                          fg_color="transparent", border_width=1, border_color=LINE,
                          hover_color=SURFACE, text_color=MUTED,
                          command=lambda r=root: self.remove_media_library_folder(r)
                          ).pack(side="right", padx=8)

    def add_media_library_folder(self):
        chosen = filedialog.askdirectory(parent=self, title="Add a media folder")
        if not chosen:
            return
        path = Path(chosen)
        if path not in self.media_library_roots:
            self.media_library_roots.append(path)
            self.save_media_library_roots()
            self.render_media_library_roots()
            self.media_library_status.configure(
                text="Folder added. Scan the library to find media.", text_color=GREEN)

    def remove_media_library_folder(self, path):
        self.media_library_roots = [p for p in self.media_library_roots if p != path]
        self.save_media_library_roots()
        self.render_media_library_roots()
        self.media_library_items = [
            item for item in self.media_library_items
            if not self._path_is_within(item["path"], path)
        ]
        self.render_media_library()

    @staticmethod
    def _path_is_within(path, root):
        try:
            Path(path).resolve().relative_to(Path(root).resolve())
            return True
        except (ValueError, OSError):
            return False

    def save_media_library_roots(self):
        self.settings["media_library_folders"] = [str(p) for p in self.media_library_roots]
        self.save_settings()

    def scan_media_library(self):
        if self.media_library_busy:
            return
        if not self.media_library_roots:
            self.media_library_status.configure(
                text="Add at least one folder before scanning.", text_color=AMBER)
            return
        roots = list(self.media_library_roots)
        self.media_library_busy = True
        self.media_library_scan_btn.configure(state="disabled", text="Scanning…")
        self.media_library_status.configure(
            text="Scanning folders in the background. Large folders may take a while.",
            text_color=AMBER)
        threading.Thread(target=self._media_library_scan_worker,
                         args=(roots,), daemon=True).start()

    def _media_library_scan_worker(self, roots):
        found = []
        errors = 0
        seen = set()
        for root in roots:
            for current, dirs, files in os.walk(root, onerror=lambda _e: None):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for name in files:
                    path = Path(current) / name
                    if path.suffix.lower() not in self.MEDIA_LIBRARY_EXTS:
                        continue
                    try:
                        stat = path.stat()
                        key = str(path.resolve()).lower()
                        if key in seen:
                            continue
                        seen.add(key)
                        found.append({
                            "path": str(path), "name": name,
                            "ext": path.suffix.lower(), "size": stat.st_size,
                            "mtime": stat.st_mtime,
                        })
                    except OSError:
                        errors += 1
        found.sort(key=lambda item: item["mtime"], reverse=True)
        self.ui_queue.put(("media_library_scan_done", found, errors))

    def refresh_media_library(self):
        if self.media_library_items:
            self.render_media_library()

    def filter_media_library(self, _event=None):
        self.render_media_library()

    def render_media_library(self):
        if not hasattr(self, "media_library_body"):
            return
        for child in self.media_library_body.winfo_children():
            child.destroy()
        query = self.media_library_search.get().strip().lower()
        selected_filter = self.media_library_filter.get()
        items = self.media_library_items
        if query:
            items = [item for item in items if query in item["name"].lower()]
        if selected_filter != "All media":
            if selected_filter == "Video":
                exts = VIDEO_EXTS
            elif selected_filter == "Audio":
                exts = AUDIO_EXTS
            else:
                exts = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
            items = [item for item in items if item["ext"] in exts]
        total = sum(item["size"] for item in self.media_library_items)
        self.media_library_count.configure(
            text=f"{len(items)} items shown · {len(self.media_library_items)} indexed")
        self.media_library_size.configure(text=f"{format_size(total)} indexed")
        if not items:
            ctk.CTkLabel(self.media_library_body,
                         text="No media matches. Add folders and scan, or change your search.",
                         font=F(14), text_color=MUTED).pack(pady=55)
            return
        for item in items[:500]:
            row = ctk.CTkFrame(self.media_library_body, fg_color=INPUT,
                               corner_radius=10, border_width=1, border_color=LINE)
            row.pack(fill="x", padx=8, pady=4)
            ext = item["ext"].lstrip(".").upper()
            if item["ext"] in VIDEO_EXTS:
                kind, tint = "VIDEO", CYAN
            elif item["ext"] in AUDIO_EXTS:
                kind, tint = "AUDIO", GREEN
            else:
                kind, tint = "IMAGE", AMBER
            ctk.CTkLabel(row, text=kind, width=64, corner_radius=7,
                         fg_color=BOARD, text_color=tint, font=F(10, "bold")
                         ).pack(side="left", padx=10, pady=10)
            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, pady=8)
            ctk.CTkLabel(info, text=short_name(item["name"], 78),
                         font=F(13, "bold"), text_color=TEXT, anchor="w"
                         ).pack(fill="x")
            stamp = datetime.fromtimestamp(item["mtime"]).strftime("%d %b %Y")
            ctk.CTkLabel(info, text=f"{format_size(item['size'])} · {stamp} · {item['path']}",
                         font=F(10), text_color=MUTED, anchor="w"
                         ).pack(fill="x")
            ctk.CTkButton(row, text="Open", width=68, height=30,
                          fg_color=CYAN_DIM, hover_color=CYAN,
                          text_color=TEXT, font=F(11, "bold"),
                          command=lambda p=item["path"]: self.open_media_library_file(p)
                          ).pack(side="right", padx=10)
        if len(items) > 500:
            ctk.CTkLabel(self.media_library_body,
                         text=f"Showing first 500 of {len(items)} matches.",
                         font=F(11), text_color=MUTED).pack(pady=8)

    def open_media_library_file(self, path):
        try:
            if os.name == "nt":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except OSError as error:
            self.media_library_status.configure(
                text=f"Could not open file: {str(error)[:150]}", text_color=RED)

    def build_files(self):
        self.fm_path = self.save_dir
        self.fm_selected = None
        self.fm_selection = []
        self.fm_anchor = None
        self.fm_items = {}
        self.fm_order = []
        self.fm_rows = {}
        self.fm_busy = False
        self.fm_error = None
        self.fm_total = 0
        self.fm_filter_job = None
        self.fm_pending_select = None
        self.adobe_buttons = {}
        self.adobe_dots = {}
        self.adobe_texts = {}
        self.adobe_open_buttons = {}

        frame = ctk.CTkFrame(self.content, fg_color="transparent")

        head = ctk.CTkFrame(frame, fg_color="transparent")
        head.pack(fill="x", pady=(4, 0))
        ctk.CTkLabel(head, text="Files", font=F(34, "bold"),
                     text_color=TEXT).pack(side="left")
        self.fm_button(head, "Open this folder", self.fm_open_current,
                       width=160).pack(side="right", pady=(6, 0))

        ctk.CTkLabel(frame, text="Pick a file, then open it, rename it, convert it to MP3, "
                                 "or send it to Premiere Pro / After Effects.",
                     font=F(14), text_color=MUTED, anchor="w").pack(fill="x", pady=(2, 0))

        # Quick places: one click to the folders downloads actually land in
        places = ctk.CTkFrame(frame, fg_color="transparent")
        places.pack(fill="x", pady=(14, 0))
        home = Path.home()
        seen = set()
        for label, target in (("Downloads", self.save_dir),
                              ("Videos", home / "Videos"),
                              ("Music", home / "Music"),
                              ("Pictures", home / "Pictures"),
                              ("Desktop", home / "Desktop"),
                              ("Documents", home / "Documents")):
            key = str(target).lower()
            if key in seen or not target.exists():
                continue
            seen.add(key)
            ctk.CTkButton(places, text=label, height=32, corner_radius=16, width=104,
                          fg_color=INPUT, hover_color=LINE, text_color=TEXT,
                          font=F(12, "bold"),
                          command=lambda t=target: self.fm_go(t)).pack(
                              side="left", padx=(0, 8))

        toolbar = self.panel(frame)
        top = ctk.CTkFrame(toolbar, fg_color="transparent")
        top.pack(fill="x")
        self.fm_button(top, "Up", self.fm_up, width=64).pack(side="left")
        self.fm_button(top, "Refresh", self.refresh_files,
                       width=96).pack(side="left", padx=(8, 0))
        self.fm_button(top, "New folder", self.fm_new_folder,
                       width=120).pack(side="left", padx=(8, 0))
        self.fm_button(top, "My downloads", self.fm_go_save_folder,
                       width=140).pack(side="right")

        self.fm_crumbs = ctk.CTkFrame(toolbar, fg_color="transparent")
        self.fm_crumbs.pack(fill="x", pady=(12, 0))
        self.fm_path_label = ctk.CTkLabel(toolbar, text="", font=F(11), text_color=MUTED,
                                          anchor="w")
        self.fm_path_label.pack(fill="x", pady=(2, 0))

        row = ctk.CTkFrame(toolbar, fg_color="transparent")
        row.pack(fill="x", pady=(12, 0))
        self.fm_filter = ctk.CTkEntry(row, placeholder_text="Search this folder by name...",
                                      height=42, corner_radius=10, border_color=LINE,
                                      fg_color=INPUT, text_color=TEXT, font=F(14))
        self.fm_filter.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.fm_filter.bind("<KeyRelease>", self.fm_filter_changed)
        self.fm_sort = ctk.CTkOptionMenu(
            row, values=["Name", "Newest", "Largest"], width=150, height=42, corner_radius=10,
            fg_color=INPUT, button_color=LINE, button_hover_color=CYAN_DIM,
            dropdown_fg_color=SURFACE, text_color=TEXT, font=F(14),
            command=lambda _choice: self.refresh_files(),
        )
        self.fm_sort.pack(side="right")

        self.fm_build_adobe_strip(frame)

        # Action bar sits at the bottom; the file list fills the space above it
        self.fm_bar = ctk.CTkFrame(frame, fg_color=SURFACE, corner_radius=16,
                                   border_width=1, border_color=LINE)
        self.fm_bar.pack(side="bottom", fill="x", pady=(14, 0))
        inner = ctk.CTkFrame(self.fm_bar, fg_color="transparent")
        inner.pack(fill="x", padx=22, pady=16)
        info = ctk.CTkFrame(inner, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)
        self.fm_info = ctk.CTkLabel(info, text="", font=F(16, "bold"), text_color=TEXT,
                                    anchor="w")
        self.fm_info.pack(fill="x")
        self.fm_meta = ctk.CTkLabel(info, text="", font=F(12), text_color=MUTED, anchor="w")
        self.fm_meta.pack(fill="x", pady=(2, 0))
        self.fm_status = ctk.CTkLabel(info, text="", font=F(12), text_color=MUTED, anchor="w")
        self.fm_status.pack(fill="x", pady=(6, 0))

        actions = ctk.CTkFrame(inner, fg_color="transparent")
        actions.pack(side="right", padx=(16, 0))
        self.fm_open_btn = self.fm_button(actions, "Open", self.fm_open, width=90)
        self.fm_inspect_btn = self.fm_button(
            actions, "Inspect", self.fm_inspect_selected, width=100, style="primary"
        )
        self.fm_rename_btn = self.fm_button(actions, "Rename", self.fm_rename, width=100)
        self.fm_convert_btn = self.fm_button(actions, "Convert to MP3", self.fm_convert,
                                             width=170, style="primary")
        self.fm_delete_btn = self.fm_button(actions, "Delete", self.fm_delete, width=110,
                                            style="danger")
        for btn in (self.fm_open_btn, self.fm_inspect_btn, self.fm_rename_btn,
                    self.fm_convert_btn, self.fm_delete_btn):
            btn.pack(side="left", padx=(10, 0))

        scroll = ctk.CTkScrollableFrame(frame, fg_color=SURFACE, corner_radius=16,
                                        border_width=1, border_color=LINE)
        scroll.pack(fill="both", expand=True, pady=(14, 0))
        self.fm_body = ctk.CTkFrame(scroll, fg_color="transparent")
        self.fm_body.pack(fill="both", expand=True)

        self.fm_render_crumbs()
        self.fm_update_bar()
        self.fm_update_adobe()
        return frame

    def fm_open_current(self):
        """Open the folder being browsed in the system file manager."""
        try:
            if os.name == "nt":
                os.startfile(str(self.fm_path))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(self.fm_path)])
            else:
                subprocess.Popen(["xdg-open", str(self.fm_path)])
        except OSError as error:
            self.fm_say(f"Could not open the folder: {str(error)[:140]}", RED)

    def fm_render_crumbs(self):
        """Clickable path trail, so any parent folder is one click away."""
        if not hasattr(self, "fm_crumbs"):
            return
        for widget in self.fm_crumbs.winfo_children():
            widget.destroy()
        parts = self.fm_path.parts
        if not parts:
            return
        trail = Path(parts[0])
        segments = [(parts[0], trail)]
        for part in parts[1:]:
            trail = trail / part
            segments.append((part, trail))
        # A deep path is mostly noise; keep the tail people navigate by
        hidden = max(0, len(segments) - 5)
        if hidden:
            ctk.CTkLabel(self.fm_crumbs, text="...", font=F(12),
                         text_color=MUTED).pack(side="left", padx=(0, 6))
            segments = segments[hidden:]
        for index, (label, target) in enumerate(segments):
            if index:
                ctk.CTkLabel(self.fm_crumbs, text="\u203a", font=F(13, "bold"),
                             text_color=MUTED, width=12).pack(side="left")
            here = target == self.fm_path
            ctk.CTkButton(
                self.fm_crumbs, text=label, height=30, corner_radius=8,
                width=max(44, 8 * len(label) + 20),
                fg_color=CYAN_DIM if here else "transparent",
                hover_color=CYAN_DIM if here else INPUT,
                text_color=TEXT, font=F(12, "bold"),
                command=lambda t=target: self.fm_go(t),
            ).pack(side="left", padx=1)

    def fm_build_adobe_strip(self, frame):
        """Adobe hand-off controls, added inside the existing Files section."""
        self.fm_adobe_panel = ctk.CTkFrame(frame, fg_color=SURFACE, corner_radius=16,
                                           border_width=1, border_color=LINE)
        self.fm_adobe_panel.pack(fill="x", pady=(16, 0))
        adobe_inner = ctk.CTkFrame(self.fm_adobe_panel, fg_color="transparent")
        adobe_inner.pack(fill="x", padx=24, pady=16)

        adobe_head = ctk.CTkFrame(adobe_inner, fg_color="transparent")
        adobe_head.pack(fill="x")
        ctk.CTkLabel(adobe_head, text="SEND TO ADOBE", font=F(13, "bold"),
                     text_color=MUTED).pack(side="left")
        self.fm_adobe_hint = ctk.CTkLabel(adobe_head, text="Select a downloaded file to send it "
                                                          "to Adobe.", font=F(12),
                                          text_color=MUTED, anchor="w")
        self.fm_adobe_hint.pack(side="left", fill="x", expand=True, padx=(14, 0))
        self.fm_setup_btn = self.fm_button(adobe_head, "Set up Adobe panels",
                                           self.fm_setup_adobe, width=180)
        self.fm_setup_btn.pack(side="right")
        # A signed package carries its signature, so Adobe loads it without the
        # per-user debug flag. Only offered once one has actually been built.
        self.fm_signed_btn = self.fm_button(adobe_head, "Install signed panel",
                                            self.fm_install_signed, width=190)
        self.fm_signed_btn.pack(side="right", padx=(0, 8))
        self.fm_update_signed_button()

        adobe_row = ctk.CTkFrame(adobe_inner, fg_color="transparent")
        adobe_row.pack(fill="x", pady=(12, 0))
        for host, label in (("premiere", "Premiere Pro"), ("aftereffects", "After Effects")):
            card = ctk.CTkFrame(adobe_row, fg_color=BOARD, corner_radius=12,
                                border_width=1, border_color=LINE)
            card.pack(side="left", fill="x", expand=True,
                      padx=(0, 12) if host == "premiere" else (0, 0))
            dot = ctk.CTkLabel(card, text="\u25cf", font=F(15, "bold"), text_color=MUTED,
                               width=20)
            dot.pack(side="left", padx=(14, 8), pady=14)
            text_box = ctk.CTkFrame(card, fg_color="transparent")
            text_box.pack(side="left", fill="x", expand=True, pady=(10, 10))
            ctk.CTkLabel(text_box, text=label, font=F(13, "bold"), text_color=TEXT,
                         anchor="w").pack(fill="x")
            status_text = ctk.CTkLabel(text_box, text="Checking...", font=F(11),
                                       text_color=MUTED, anchor="w", justify="left")
            status_text.pack(fill="x")
            open_btn = self.fm_button(card, "Open", lambda h=host: self.fm_open_adobe(h),
                                      width=70)
            open_btn.pack(side="right", padx=(0, 6), pady=12)
            import_btn = ctk.CTkButton(card, text=f"Import to {label}",
                                       command=lambda h=host: self.fm_import_adobe(h),
                                       width=180, height=38, corner_radius=10,
                                       fg_color=CYAN, hover_color=CYAN_HOVER,
                                       text_color=BG, font=F(13, "bold"))
            import_btn.pack(side="right", padx=(0, 10), pady=12)
            self.adobe_dots[host] = dot
            self.adobe_texts[host] = status_text
            self.adobe_buttons[host] = import_btn
            self.adobe_open_buttons[host] = open_btn

        hint_row = ctk.CTkFrame(adobe_inner, fg_color="transparent")
        hint_row.pack(fill="x", pady=(10, 0))
        self.fm_drag_hint = ctk.CTkLabel(hint_row, text="", font=F(12), text_color=MUTED,
                                         anchor="w", justify="left", wraplength=900)
        self.fm_drag_hint.pack(side="left", fill="x", expand=True)
        self.fm_reveal_btn = self.fm_button(hint_row, "Show in Explorer",
                                            self.fm_reveal, width=170)
        self.fm_reveal_btn.pack(side="right")
        self.fm_build_drag_hint()

    def fm_button(self, parent, text, command, width=110, style="ghost"):
        looks = {
            "ghost": {"fg_color": "transparent", "border_width": 1, "border_color": LINE,
                      "hover_color": SURFACE, "text_color": TEXT},
            "primary": {"fg_color": CYAN, "hover_color": CYAN_HOVER, "text_color": BG},
            "danger": {"fg_color": "transparent", "border_width": 1, "border_color": RED,
                       "hover_color": "#3A1218", "text_color": RED},
        }
        return ctk.CTkButton(parent, text=text, command=command, width=width, height=40,
                             corner_radius=10, font=F(13, "bold"), **looks[style])

    # ---------- browsing ----------

    def fm_go(self, folder):
        self.fm_path = folder
        self.fm_selected = None
        self.fm_selection = []
        self.fm_anchor = None
        self.fm_filter.delete(0, "end")
        self.refresh_files()

    def fm_up(self):
        if self.fm_path.parent != self.fm_path:
            self.fm_go(self.fm_path.parent)

    def fm_go_save_folder(self):
        self.fm_go(self.save_dir)

    def fm_filter_changed(self, _event=None):
        # Wait a moment after typing so large folders don't redraw on every key press
        if self.fm_filter_job:
            self.after_cancel(self.fm_filter_job)
        self.fm_filter_job = self.after(250, self.refresh_files)

    def fm_read_folder(self):
        found = []
        with os.scandir(self.fm_path) as entries:
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                try:
                    stat = entry.stat()
                    is_dir = entry.is_dir()
                except OSError:
                    continue
                found.append({"path": Path(entry.path), "name": entry.name, "is_dir": is_dir,
                              "size": stat.st_size, "mtime": stat.st_mtime})
        return found

    def refresh_files(self, select=None):
        for widget in self.fm_body.winfo_children():
            widget.destroy()
        self.fm_rows = {}
        self.fm_items = {}
        self.fm_order = []
        keep = [Path(path) for path in self.fm_selection]
        previous = Path(select) if select else (self.fm_selected["path"]
                                                if self.fm_selected else None)
        if previous is not None and previous not in keep:
            keep.append(previous)
        self.fm_selected = None
        self.fm_error = None
        self.fm_total = 0
        self.fm_path_label.configure(text=self.short_path(self.fm_path, 110))
        self.fm_render_crumbs()

        try:
            found = self.fm_read_folder()
        except OSError:
            found = []
            self.fm_error = "This folder can't be opened."

        query = self.fm_filter.get().strip().lower()
        if query:
            found = [item for item in found if query in item["name"].lower()]
        sort_by = self.fm_sort.get()

        def sort_key(item):
            # Folders always come first, sorted by name
            if item["is_dir"]:
                return (0, item["name"].lower())
            if sort_by == "Newest":
                return (1, -item["mtime"])
            if sort_by == "Largest":
                return (1, -item["size"])
            return (1, item["name"].lower())

        found.sort(key=sort_key)
        self.fm_total = len(found)
        shown = found[:FILE_LIST_LIMIT]

        if self.fm_error or not shown:
            text = self.fm_error or ("No matching files here" if query else "This folder is empty")
            ctk.CTkLabel(self.fm_body, text=text, font=F(15), text_color=MUTED).pack(pady=60)
        for item in shown:
            self.fm_items[item["path"]] = item
            self.fm_order.append(item["path"])
            self.fm_add_row(item, item["path"] in keep)
        # Keep the selection meaningful: it only contains rows that still exist.
        self.fm_selection = [path for path in self.fm_selection if path in self.fm_items]
        if previous in self.fm_items and not self.fm_items[previous]["is_dir"]:
            if previous not in self.fm_selection:
                self.fm_selection.append(previous)
            self.fm_anchor = previous
        if self.fm_selection:
            active = previous if previous in self.fm_items else self.fm_selection[-1]
            self.fm_selected = self.fm_items.get(active)
            if self.fm_selected and self.fm_selected["path"] not in self.fm_selection:
                self.fm_selection = [self.fm_selected["path"]]
        self.fm_update_bar()
        self.fm_update_adobe_hint()

    def fm_add_row(self, item, selected):
        row = ctk.CTkFrame(self.fm_body, fg_color=SELECTED if selected else INPUT,
                           corner_radius=12, border_width=1,
                           border_color=CYAN_DIM if selected else LINE)
        row.pack(fill="x", padx=10, pady=4)
        badge_text, badge_color = self.fm_badge(item)
        badge = ctk.CTkLabel(row, text=badge_text, width=74, height=24, corner_radius=8,
                             fg_color=BOARD, text_color=badge_color, font=F(10, "bold"))
        badge.pack(side="left", padx=(12, 12), pady=12)
        text_box = ctk.CTkFrame(row, fg_color="transparent")
        text_box.pack(side="left", fill="x", expand=True, pady=10)
        name = ctk.CTkLabel(text_box, text=short_name(item["name"], 76),
                            font=F(14, "bold" if item["is_dir"] else "normal"),
                            text_color=TEXT, anchor="w")
        name.pack(fill="x")
        if item["is_dir"]:
            detail = "Folder"
        else:
            stamp = datetime.fromtimestamp(item["mtime"]).strftime("%d %b %Y, %H:%M")
            detail = f"{format_size(item['size'])}   \u00b7   {stamp}"
        meta = ctk.CTkLabel(text_box, text=detail, font=F(11), text_color=MUTED, anchor="w")
        meta.pack(fill="x", pady=(1, 0))
        hint = ctk.CTkLabel(row, text="\u203a" if item["is_dir"] else "",
                            font=F(18, "bold"), text_color=MUTED, width=22)
        hint.pack(side="right", padx=(0, 10))

        self.fm_rows[item["path"]] = row
        widgets = (row, badge, text_box, name, meta, hint)
        for widget in widgets:
            widget.bind("<Button-1>", lambda e, i=item: self.fm_select(i, e))
            widget.bind("<Double-Button-1>", lambda _e, i=item: self.fm_activate(i))
        # Native drag-out into the Adobe Project panel (Windows OLE / CF_HDROP).
        if self.adobe is not None and self.adobe.drag.available and not item["is_dir"]:
            for widget in widgets:
                widget.configure(cursor="hand2")
                self.adobe.drag.make_source(
                    widget, lambda _e, i=item: self.fm_drag_paths(i),
                    self.fm_drag_finished)

    @staticmethod
    def fm_badge(item):
        if item["is_dir"]:
            return "FOLDER", AMBER
        kind = media_kind(item["path"])
        if kind == "video":
            return "VIDEO", CYAN
        if kind == "audio":
            return "AUDIO", GREEN
        return "FILE", MUTED

    def fm_select(self, item, event=None):
        """Plain click selects one item; Ctrl toggles; Shift extends a range."""
        path = item["path"]
        state = getattr(event, "state", 0) if event is not None else 0
        ctrl = bool(state & 0x0004)
        shift = bool(state & 0x0001)
        if item["is_dir"] or not (ctrl or shift):
            self.fm_selection = [path]
        elif shift and self.fm_anchor in self.fm_order and path in self.fm_order:
            start = self.fm_order.index(self.fm_anchor)
            end = self.fm_order.index(path)
            low, high = min(start, end), max(start, end)
            span = [p for p in self.fm_order[low:high + 1]
                    if not self.fm_items.get(p, {}).get("is_dir")]
            self.fm_selection = span or [path]
        elif ctrl:
            if path in self.fm_selection:
                remaining = [p for p in self.fm_selection if p != path]
                self.fm_selection = remaining or [path]
            else:
                self.fm_selection = self.fm_selection + [path]
        else:
            self.fm_selection = [path]
        self.fm_anchor = path
        self.fm_selected = self.fm_items.get(path, item)
        if self.fm_selected and self.fm_selected["path"] not in self.fm_selection:
            self.fm_selected = self.fm_items.get(self.fm_selection[-1])
        self.fm_apply_selection()
        if not self.fm_busy:
            self.fm_say("")

    def fm_apply_selection(self):
        selected = set(self.fm_selection)
        for path, row in self.fm_rows.items():
            chosen = path in selected
            row.configure(fg_color=SELECTED if chosen else INPUT,
                          border_color=CYAN_DIM if chosen else LINE)
        self.fm_update_bar()
        self.fm_update_adobe_hint()

    def fm_activate(self, item):
        if item["is_dir"]:
            self.fm_go(item["path"])
        else:
            self.fm_open(item["path"])

    def fm_say(self, text, color=MUTED):
        self.fm_status.configure(text=text, text_color=color)

    def fm_update_bar(self):
        item = self.fm_selected
        buttons = (self.fm_open_btn, self.fm_rename_btn, self.fm_convert_btn, self.fm_delete_btn)
        chosen = [p for p in self.fm_selection if p in self.fm_items]
        if len(chosen) > 1:
            files = [self.fm_items[p] for p in chosen if not self.fm_items[p]["is_dir"]]
            total = sum(f["size"] for f in files)
            media = sum(1 for f in files if media_kind(f["path"]))
            self.fm_info.configure(text=f"{len(chosen)} items selected")
            self.fm_meta.configure(
                text=f"{len(files)} files   |   {format_size(total)}   |   {media} media   |   "
                     "Ctrl/Shift-click to change")
            for btn in buttons:
                btn.configure(state="disabled")
            return
        if item is None:
            if self.fm_error:
                count_text = self.fm_error
            else:
                noun = "item" if self.fm_total == 1 else "items"
                count_text = f"{self.fm_total} {noun}"
                if self.fm_total > FILE_LIST_LIMIT:
                    count_text += f" (showing the first {FILE_LIST_LIMIT})"
            self.fm_info.configure(text=count_text)
            self.fm_meta.configure(text=self.short_path(self.fm_path, 90))
            for btn in buttons:
                btn.configure(state="disabled")
            return

        is_dir = item["is_dir"]
        kind = "Folder" if is_dir else {"video": "Video", "audio": "Audio"}.get(
            media_kind(item["path"]), "File")
        size = "" if is_dir else format_size(item["size"]) + "   |   "
        stamp = datetime.fromtimestamp(item["mtime"]).strftime("%d %b %Y, %H:%M")
        convertible = (not is_dir and media_kind(item["path"]) != ""
                       and item["path"].suffix.lower() != ".mp3")
        self.fm_info.configure(text=short_name(item["name"], 80))
        self.fm_meta.configure(text=f"{kind}   |   {size}modified {stamp}")
        self.fm_open_btn.configure(state="normal")
        self.fm_rename_btn.configure(state="normal")
        self.fm_delete_btn.configure(state="disabled" if is_dir else "normal")
        self.fm_convert_btn.configure(
            state="normal" if convertible and not self.fm_busy else "disabled")

    # ---------- Adobe hand-off (new in V1) ----------

    def fm_update_adobe(self):
        """Paint the two Adobe status cards from the latest detection result."""
        if not getattr(self, "adobe_buttons", None):
            return
        colors = {"ready": GREEN, "panel_not_open": CYAN, "needs_setup": AMBER,
                  "panel_missing": AMBER, "app_closed": AMBER, "not_installed": RED}
        for host in ("premiere", "aftereffects"):
            dot = self.adobe_dots.get(host)
            text = self.adobe_texts.get(host)
            button = self.adobe_buttons.get(host)
            open_btn = self.adobe_open_buttons.get(host)
            if dot is None:
                continue
            status = self.adobe_statuses.get(host)
            if status is None:
                dot.configure(text_color=MUTED)
                text.configure(text="Checking...", text_color=MUTED)
                button.configure(state="disabled")
                open_btn.configure(state="disabled")
                continue
            dot.configure(text_color=colors.get(status.state, MUTED))
            text.configure(text=status.summary, text_color=MUTED)
            # Import is offered whenever the app is running with our panel in place;
            # if the panel is not open yet the request waits in the queue.
            button.configure(state="normal"
                             if status.state in ("ready", "panel_not_open") else "disabled")
            open_btn.configure(state="normal"
                               if status.installed and not status.running else "disabled")
        states = {self.adobe_statuses[h].state for h in self.adobe_statuses}
        if "needs_setup" in states:
            self.fm_setup_btn.configure(text="Finish Adobe setup")
        elif "panel_missing" in states:
            self.fm_setup_btn.configure(text="Set up Adobe panels")
        else:
            self.fm_setup_btn.configure(text="Repair Adobe panels")
        # The Adobe client is attached after the pages are built, so the
        # signed-package state has to be refreshed here as well.
        self.fm_update_signed_button()
        self.fm_update_adobe_hint()

    def fm_update_adobe_hint(self):
        if not hasattr(self, "fm_adobe_hint"):
            return
        paths = self.fm_importable_selection()
        if not self.fm_selection:
            text = "Select a downloaded file to send it to Adobe."
        elif not paths:
            text = "The selection has no Adobe-supported media."
        elif len(paths) == 1:
            text = "1 file ready to send: " + short_name(paths[0].name, 48)
        else:
            text = f"{len(paths)} files ready to send"
        self.fm_adobe_hint.configure(text=text)

    def fm_build_drag_hint(self):
        if not hasattr(self, "fm_drag_hint"):
            return
        drag = getattr(self.adobe, "drag", None) if self.adobe else None
        if drag is not None and drag.available:
            self.fm_drag_hint.configure(
                text="Drag a file into the Premiere Pro or After Effects Project panel, "
                     "or use the Import buttons below.")
            if hasattr(self, "fm_reveal_btn"):
                self.fm_reveal_btn.pack_forget()
        else:
            reason = (drag.reason if drag is not None else "Adobe bridge unavailable")
            self.fm_drag_hint.configure(
                text=f"Drag-and-drop unavailable ({reason}) Use the Import buttons, or "
                     "Show in Explorer and drag the file into the Adobe Project panel.")
            if hasattr(self, "fm_reveal_btn") and not self.fm_reveal_btn.winfo_ismapped():
                self.fm_reveal_btn.pack(side="right")

    def fm_importable_selection(self):
        paths = []
        for path in self.fm_selection:
            item = self.fm_items.get(path)
            if not item or item["is_dir"]:
                continue
            if path.suffix.lower() in ADOBE_MEDIA_EXTS:
                paths.append(path)
        return paths

    def fm_drag_paths(self, item):
        """Which files a drag started on this row should carry."""
        if item["path"] in self.fm_selection:
            paths = self.fm_importable_selection()
            if paths:
                return [str(p) for p in paths]
        if not item["is_dir"]:
            return [str(item["path"])]
        return []

    def fm_drag_finished(self, action, paths):
        if action in ("copy", "move", "link") and paths:
            self.fm_say(f"Dragged {len(paths)} file(s): {action}. The original file is kept.",
                        GREEN)

    def fm_import_adobe(self, host):
        label = "Premiere Pro" if host == "premiere" else "After Effects"
        if self.adobe is None:
            self.fm_say("Adobe integration is unavailable in this session.", RED)
            return
        paths = self.fm_importable_selection()
        if not paths and self.fm_selected and not self.fm_selected["is_dir"]:
            paths = [self.fm_selected["path"]]
        if not paths:
            self.fm_say("Select one or more downloaded media files first.", AMBER)
            return
        try:
            ok, message = self.adobe.import_files(host, paths)
        except Exception as error:  # Adobe trouble must never crash the app
            self.fm_say(f"Could not reach {label}: {str(error)[:140]}", RED)
            return
        self.fm_say(message, CYAN if ok else RED)

    def fm_open_adobe(self, host):
        if self.adobe is None:
            self.fm_say("Adobe integration is unavailable in this session.", RED)
            return
        ok, message = self.adobe.launch(host)
        self.fm_say(message, CYAN if ok else RED)

    def fm_setup_adobe(self):
        if self.adobe is None:
            self.fm_say("Adobe integration is unavailable in this session.", RED)
            return
        if self.adobe.install_panels_async():
            self.fm_say("Installing the MEDIA MANAGER panel for Premiere Pro and After Effects...", CYAN)
        else:
            self.fm_say("Adobe panel setup is already running.", AMBER)

    def fm_reveal(self):
        target = None
        if self.fm_selected and not self.fm_selected["is_dir"]:
            target = self.fm_selected["path"]
        elif self.fm_importable_selection():
            target = self.fm_importable_selection()[0]
        if not target:
            self.fm_say("Select a file first.", AMBER)
            return
        try:
            if os.name == "nt":
                subprocess.Popen(f'explorer /select,"{target}"')
            else:
                self.fm_open(target.parent)
        except OSError as error:
            self.fm_say(f"Could not open Explorer: {str(error)[:140]}", RED)

    def fm_handle_import_result(self, event):
        host = event.get("host", "")
        label = "Premiere Pro" if host == "premiere" else "After Effects"
        result = event.get("result") or {}
        imported = result.get("imported") or []
        failed = result.get("failed") or []
        if imported and not failed:
            names = ", ".join(str(entry.get("name") or Path(entry.get("path", "")).name)
                              for entry in imported[:3])
            more = "" if len(imported) <= 3 else f" (+{len(imported) - 3} more)"
            self.fm_say(f"Imported into {label}: {names}{more}", GREEN)
        elif imported and failed:
            reason = str(failed[0].get("error") or "unknown error")[:80]
            self.fm_say(f"{len(imported)} imported into {label}, {len(failed)} failed: {reason}",
                        AMBER)
        else:
            reason = (result.get("message")
                      or (failed[0].get("error") if failed else "import failed"))
            self.fm_say(f"{label}: {str(reason)[:160]}", RED)

    def fm_handle_import_expired(self, event):
        label = "Premiere Pro" if event.get("host") == "premiere" else "After Effects"
        reason = event.get("reason") or "No answer from the Adobe panel."
        self.fm_say(f"{label}: {reason} Open Window > Extensions > TICK Media Bridge.", RED)

    def fm_handle_setup(self, results):
        ok = [r for r in results if r.ok]
        failed = [r for r in results if not r.ok]
        if failed:
            details = failed[0].message
            if failed[0].warnings:
                details += " " + failed[0].warnings[0]
            self.fm_say(details, RED)
        elif ok:
            self.fm_say("Adobe panels installed. Restart the Adobe app, then open "
                        "Window > Extensions > TICK Media Bridge.", GREEN)
        else:
            self.fm_say("Adobe panel setup did not report a result.", AMBER)
        self.adobe_statuses = self.adobe.statuses if self.adobe else {}
        self.fm_update_adobe()

    def fm_update_signed_button(self):
        if not hasattr(self, "fm_signed_btn"):
            return
        packages = self.adobe.signed_packages() if self.adobe else {}
        ready = any(path is not None for path in packages.values())
        self.fm_signed_btn.configure(state="normal" if ready else "disabled")

    def fm_install_signed(self):
        if self.adobe is None:
            self.fm_say("Adobe integration is unavailable in this session.", RED)
            return
        if self.adobe.install_signed_panels_async():
            self.fm_say("Installing the signed MEDIA MANAGER panel...", CYAN)
        else:
            self.fm_say("Adobe panel setup is already running.", AMBER)

    def fm_handle_signed_setup(self, results):
        ok = [result for result in results if result.ok]
        failed = [result for result in results if not result.ok]
        if failed:
            self.fm_say(failed[0].message, RED)
        elif ok:
            labels = ", ".join(result.label for result in ok)
            self.fm_say(f"Signed panel installed for {labels}. It loads without Adobe's "
                        "debug flag: restart the Adobe app, then open "
                        "Window > Extensions > TICK Media Bridge.", GREEN)
        else:
            self.fm_say("No signed package found. Build one with tools/build_zxp.py, "
                        "then try again.", AMBER)
        self.adobe_statuses = self.adobe.statuses if self.adobe else {}
        self.fm_update_adobe()
        self.fm_update_signed_button()

    # ---------- file actions ----------

    def fm_open(self, path=None):
        target = path or (self.fm_selected["path"] if self.fm_selected else None)
        if not target:
            return
        try:
            if os.name == "nt":
                os.startfile(str(target))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except OSError as error:
            self.fm_say(f"Could not open it: {error}"[:160], RED)

    @staticmethod
    def fm_name_problem(name):
        if name in (".", "..") or any(ch in name for ch in "/\\"):
            return "Names can't contain slashes."
        return None

    def fm_rename(self):
        item = self.fm_selected
        if not item:
            return
        new_name = TickDialog(self, "Rename", f"New name for '{short_name(item['name'], 50)}'.",
                              initial=item["name"], ok_text="Rename").ask()
        if not new_name or new_name == item["name"]:
            return
        problem = self.fm_name_problem(new_name)
        if problem:
            self.fm_say(problem, RED)
            return
        target = item["path"].with_name(new_name)
        if target.exists() and not os.path.samefile(target, item["path"]):
            self.fm_say("Something with that name already exists here.", RED)
            return
        try:
            item["path"].rename(target)
        except OSError as error:
            self.fm_say(f"Rename failed: {error}"[:160], RED)
            return
        self.fm_say(f"Renamed to {new_name}", GREEN)
        self.refresh_files(select=target)

    def fm_new_folder(self):
        name = TickDialog(self, "New folder", "Name for the new folder.",
                          initial="New folder", ok_text="Create").ask()
        if not name:
            return
        problem = self.fm_name_problem(name)
        if problem:
            self.fm_say(problem, RED)
            return
        target = self.fm_path / name
        try:
            target.mkdir()
        except FileExistsError:
            self.fm_say("A folder or file with that name already exists.", RED)
            return
        except OSError as error:
            self.fm_say(f"Could not create folder: {error}"[:160], RED)
            return
        self.fm_say(f"Created {name}", GREEN)
        self.refresh_files(select=target)

    def fm_delete(self):
        # Files only, so a misclick can never wipe out a whole folder
        item = self.fm_selected
        if not item or item["is_dir"]:
            return
        confirmed = TickDialog(
            self, "Delete file",
            f"Permanently delete '{short_name(item['name'], 50)}'? This can't be undone.",
            ask_text=False, ok_text="Delete", danger=True).ask()
        if not confirmed:
            return
        try:
            item["path"].unlink()
        except OSError as error:
            self.fm_say(f"Delete failed: {error}"[:160], RED)
            return
        self.fm_selected = None
        self.fm_say(f"Deleted {item['name']}", AMBER)
        self.fm_selection = []
        self.fm_anchor = None
        self.refresh_files()

    def fm_convert(self):
        item = self.fm_selected
        if not item or item["is_dir"] or self.fm_busy:
            return
        if not shutil.which("ffmpeg"):
            self.fm_say("FFmpeg is required. Install it and add it to PATH.", RED)
            return
        self.fm_busy = True
        self.fm_update_bar()
        self.fm_say(f"Converting {short_name(item['name'], 50)}...", CYAN)
        threading.Thread(target=self.run_convert, args=(item["path"], "files"),
                         daemon=True).start()



    # ---------- Storage Manager (Phase 9) ----------

    def build_storage_manager(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Storage Manager", font=F(34, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 2))
        ctk.CTkLabel(
            frame,
            text="Check drive capacity, review Media Manager's storage footprint, and find large files in a folder.",
            font=F(14), text_color=MUTED, anchor="w"
        ).pack(fill="x", pady=(0, 16))

        selected = self.panel(frame)
        ctk.CTkLabel(selected, text="FOLDER TO INSPECT", font=F(11, "bold"),
                     text_color=MUTED).pack(anchor="w")
        row = ctk.CTkFrame(selected, fg_color="transparent")
        row.pack(fill="x", pady=(8, 0))
        self.storage_path_label = ctk.CTkLabel(
            row, text=str(self.storage_scan_path), font=F(12), text_color=TEXT,
            anchor="w")
        self.storage_path_label.pack(side="left", fill="x", expand=True, padx=(0, 10))
        ctk.CTkButton(row, text="Choose folder", width=120, height=38,
                      fg_color=CYAN_DIM, hover_color=CYAN, text_color=TEXT,
                      command=self.choose_storage_folder).pack(side="right", padx=(8, 0))
        self.storage_scan_btn = ctk.CTkButton(
            row, text="Scan storage", width=130, height=38,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(12, "bold"), command=self.refresh_storage_manager)
        self.storage_scan_btn.pack(side="right")

        metrics = ctk.CTkFrame(frame, fg_color="transparent")
        metrics.pack(fill="x", pady=(0, 10))
        for col in range(3):
            metrics.grid_columnconfigure(col, weight=1)
        self.storage_drive_value = self._storage_metric(metrics, 0, "DRIVE FREE SPACE", "—")
        self.storage_folder_value = self._storage_metric(metrics, 1, "SELECTED FOLDER", "—")
        self.storage_tick_value = self._storage_metric(metrics, 2, "MEDIA MANAGER DATA", "—")

        details = self.panel(frame)
        ctk.CTkLabel(details, text="LARGEST FILES IN SELECTED FOLDER",
                     font=F(12, "bold"), text_color=MUTED).pack(anchor="w")
        self.storage_largest_box = ctk.CTkTextbox(
            details, height=220, corner_radius=10, fg_color=INPUT,
            text_color=TEXT, border_width=0, font=F(12), wrap="word")
        self.storage_largest_box.pack(fill="both", expand=True, pady=(10, 8))
        self.storage_largest_box.insert("1.0", "Choose a folder and scan to list its largest files.")
        self.storage_largest_box.configure(state="disabled")
        self.storage_status = ctk.CTkLabel(
            frame, text="Scans run in the background. Large folders may take a little time.",
            font=F(11), text_color=MUTED, anchor="w")
        self.storage_status.pack(fill="x", pady=(0, 4))
        return frame

    def _storage_metric(self, parent, column, heading, value):
        card = ctk.CTkFrame(parent, fg_color=SURFACE, corner_radius=14,
                            border_width=1, border_color=LINE)
        card.grid(row=0, column=column, sticky="nsew",
                  padx=(0 if column == 0 else 7, 0 if column == 2 else 7), pady=6)
        ctk.CTkLabel(card, text=heading, font=F(10, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=16, pady=(14, 5))
        label = ctk.CTkLabel(card, text=value, font=F(22, "bold"),
                             text_color=TEXT)
        label.pack(anchor="w", padx=16, pady=(0, 14))
        return label

    def choose_storage_folder(self):
        chosen = filedialog.askdirectory(
            parent=self, title="Choose a folder to inspect",
            initialdir=str(self.storage_scan_path if self.storage_scan_path.exists()
                           else self.save_dir))
        if chosen:
            self.storage_scan_path = Path(chosen)
            self.storage_path_label.configure(text=str(self.storage_scan_path))
            self.storage_status.configure(text="Folder selected. Press Scan storage.",
                                          text_color=MUTED)

    @staticmethod
    def _scan_folder_size(root, max_files=30000):
        total = 0
        count = 0
        largest = []
        truncated = False
        root = Path(root)
        if not root.exists() or not root.is_dir():
            return total, count, largest, truncated
        for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(current) / d).is_symlink()]
            for name in files:
                path = Path(current) / name
                try:
                    if path.is_symlink():
                        continue
                    size = path.stat().st_size
                except OSError:
                    continue
                total += size
                count += 1
                largest.append((size, str(path)))
                largest.sort(key=lambda item: item[0], reverse=True)
                if len(largest) > 10:
                    largest.pop()
                if count >= max_files:
                    truncated = True
                    return total, count, largest, truncated
        return total, count, largest, truncated

    def refresh_storage_manager(self):
        if self.storage_scan_busy:
            return
        target = Path(self.storage_scan_path)
        if not target.exists():
            self.storage_status.configure(text="The selected folder is unavailable.",
                                          text_color=RED)
            return
        self.storage_scan_busy = True
        self.storage_scan_btn.configure(state="disabled", text="Scanning…")
        self.storage_status.configure(text="Scanning selected folder and Media Manager data in the background…",
                                      text_color=AMBER)
        threading.Thread(target=self._storage_scan_worker, args=(target,),
                         daemon=True).start()

    def _storage_scan_worker(self, target):
        try:
            drive_root = target
            while not drive_root.exists() and drive_root.parent != drive_root:
                drive_root = drive_root.parent
            usage = shutil.disk_usage(drive_root)
            folder_size, file_count, largest, truncated = self._scan_folder_size(target)
            tick_size, tick_count, _tick_largest, tick_truncated = self._scan_folder_size(DATA_DIR)
            self.ui_queue.put(("storage_scan_done", {
                "target": str(target), "total": usage.total, "used": usage.used,
                "free": usage.free, "folder_size": folder_size,
                "file_count": file_count, "largest": largest,
                "truncated": truncated, "tick_size": tick_size,
                "tick_count": tick_count, "tick_truncated": tick_truncated,
            }))
        except Exception as error:
            self.ui_queue.put(("storage_scan_failed", str(error)))

    def _show_storage_scan(self, result):
        self.storage_scan_busy = False
        self.storage_scan_btn.configure(state="normal", text="Scan storage")
        total = result["total"]
        free = result["free"]
        pct = (result["used"] * 100 / total) if total else 0
        self.storage_drive_value.configure(
            text=f"{format_size(free)} free / {format_size(total)}")
        self.storage_folder_value.configure(text=format_size(result["folder_size"]))
        self.storage_tick_value.configure(text=format_size(result["tick_size"]))
        self.storage_largest_box.configure(state="normal")
        self.storage_largest_box.delete("1.0", "end")
        if result["largest"]:
            for size, path in result["largest"]:
                self.storage_largest_box.insert("end", f"{format_size(size):>9}   {path}\n")
        else:
            self.storage_largest_box.insert("1.0", "No files found in this folder.")
        self.storage_largest_box.configure(state="disabled")
        note = (f"Scanned {result['file_count']:,} files · Drive used: {pct:.1f}% · "
                f"Media Manager data contains {result['tick_count']:,} files.")
        if result["truncated"] or result["tick_truncated"]:
            note += " Scan limit reached (30,000 files per folder)."
        self.storage_status.configure(text=note, text_color=GREEN)

    # ---------- Portable USB Mode (Phase 10) ----------

    def build_portable_mode(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Portable USB Mode", font=F(34, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 2))
        ctk.CTkLabel(
            frame,
            text="Keep Media Manager's settings, download history, generated images, tools, and downloads together with the app.",
            font=F(14), text_color=MUTED, anchor="w"
        ).pack(fill="x", pady=(0, 16))

        panel = self.panel(frame)
        ctk.CTkLabel(panel, text="PORTABLE STORAGE", font=F(11, "bold"),
                     text_color=MUTED).pack(anchor="w")
        self.portable_status_label = ctk.CTkLabel(
            panel, text="Checking portable storage…", font=F(17, "bold"),
            text_color=TEXT, anchor="w", justify="left", wraplength=850)
        self.portable_status_label.pack(fill="x", pady=(8, 6))
        self.portable_path_label = ctk.CTkLabel(
            panel, text=str(DATA_DIR), font=F(11), text_color=MUTED,
            anchor="w", justify="left", wraplength=900)
        self.portable_path_label.pack(fill="x", pady=(0, 12))
        buttons = ctk.CTkFrame(panel, fg_color="transparent")
        buttons.pack(fill="x")
        self.portable_enable_btn = ctk.CTkButton(
            buttons, text="Enable Portable Mode", height=40, width=190,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(12, "bold"), command=self.enable_portable_mode)
        self.portable_enable_btn.pack(side="left")
        self.portable_disable_btn = ctk.CTkButton(
            buttons, text="Disable Portable Mode", height=40, width=190,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=INPUT, text_color=TEXT, font=F(12, "bold"),
            command=self.disable_portable_mode)
        self.portable_disable_btn.pack(side="left", padx=(10, 0))

        info = self.panel(frame)
        ctk.CTkLabel(info, text="HOW TO USE IT", font=F(12, "bold"),
                     text_color=MUTED).pack(anchor="w")
        instructions = (
            "1. Copy the complete Media Manager application folder to your USB drive.\n"
            "2. Run Media Manager from that USB folder and enable Portable Mode.\n"
            "3. Media Manager creates MEDIA_MANAGER_PORTABLE_DATA beside the app and stores its settings, "
            "history, generated images, app tools, and Downloads there.\n"
            "4. Safely close Media Manager before unplugging the USB drive."
        )
        ctk.CTkLabel(info, text=instructions, font=F(13), text_color=TEXT,
                     justify="left", anchor="w", wraplength=900).pack(fill="x", pady=(8, 14))
        warning = (
            "Important: Portable Mode moves app data, not the Python runtime or installed "
            "dependencies. On another PC, Python packages and external tools such as VLC "
            "may still need to be installed. Your AI API key is stored in the portable "
            "settings file, so protect the USB drive."
        )
        ctk.CTkLabel(info, text=warning, font=F(11), text_color=AMBER,
                     justify="left", anchor="w", wraplength=900).pack(fill="x")
        self.portable_feedback = ctk.CTkLabel(
            frame, text="Portable Mode is optional and can be turned off again.",
            font=F(11), text_color=MUTED, anchor="w")
        self.portable_feedback.pack(fill="x", pady=(0, 6))
        return frame

    def update_portable_status(self):
        active = bool(PORTABLE_MODE_ACTIVE and PORTABLE_MODE_MARKER.is_file())
        if active:
            self.portable_status_label.configure(
                text="Portable Mode is ENABLED — app data is stored beside this application.",
                text_color=GREEN)
            self.portable_enable_btn.configure(state="disabled")
            self.portable_disable_btn.configure(state="normal")
        else:
            self.portable_status_label.configure(
                text="Portable Mode is OFF — app data is stored in your Windows user profile.",
                text_color=TEXT)
            self.portable_enable_btn.configure(state="normal")
            self.portable_disable_btn.configure(state="disabled")
        self.portable_path_label.configure(text=f"Active data folder: {DATA_DIR}")

    def enable_portable_mode(self):
        global PORTABLE_MODE_ACTIVE
        if self.downloading or self.queue_running:
            self.portable_feedback.configure(
                text="Finish or cancel the active download queue before changing storage mode.",
                text_color=AMBER)
            return
        if PORTABLE_MODE_ACTIVE:
            self.update_portable_status()
            return
        if not self.save_settings():
            return
        confirmed = TickDialog(
            self, "Enable Portable Mode",
            "Copy TICK's current app data to a TICK_PORTABLE_DATA folder beside this app? "
            "For a portable setup, first place the complete Media Manager folder on your USB drive. "
            "Your API key will also be copied to that drive.",
            ask_text=False, ok_text="Copy data").ask()
        if not confirmed:
            return
        try:
            destination = PORTABLE_DATA_DIR
            if destination.exists() and any(destination.iterdir()):
                raise FileExistsError(
                    f"{destination} already contains files. Rename or back it up before enabling Portable Mode.")
            destination.mkdir(parents=True, exist_ok=True)
            if DATA_DIR.exists():
                shutil.copytree(DATA_DIR, destination, dirs_exist_ok=True)
            (destination / "Downloads").mkdir(parents=True, exist_ok=True)
            (destination / "portable.mode").write_text(
                "TICK MEDIA DOWNLOADER V4 portable data marker\\n", encoding="utf-8")
            set_data_directory(destination)
            PORTABLE_MODE_ACTIVE = True
            self.store = Store()
            if hasattr(self, "pong"):
                self.pong.store = self.store
            self.save_dir = DATA_DIR / "Downloads"
            self.save_dir.mkdir(parents=True, exist_ok=True)
            self.storage_scan_path = self.save_dir
            if hasattr(self, "folder_label"):
                self.folder_label.configure(text=self.short_path(self.save_dir))
            if hasattr(self, "fm_path"):
                self.fm_path = self.save_dir
                self.refresh_files()
            self.portable_feedback.configure(
                text="Portable Mode enabled. Close Media Manager before safely removing the USB drive.",
                text_color=GREEN)
            self.update_portable_status()
            self.show_task_notification("Portable Mode enabled", "Media Manager data is now stored beside the app.")
        except Exception as error:
            self.portable_feedback.configure(text=f"Could not enable Portable Mode: {error}",
                                              text_color=RED)

    def disable_portable_mode(self):
        global PORTABLE_MODE_ACTIVE
        if self.downloading or self.queue_running:
            self.portable_feedback.configure(
                text="Finish or cancel the active download queue before changing storage mode.",
                text_color=AMBER)
            return
        if not PORTABLE_MODE_ACTIVE:
            self.update_portable_status()
            return
        confirmed = TickDialog(
            self, "Disable Portable Mode",
            "Copy Media Manager's app data back to this Windows user profile? The existing USB "
            "Downloads folder will remain in the USB data folder as a backup. New downloads "
            "will go to your normal Windows Downloads folder after switching back.",
            ask_text=False, ok_text="Copy back").ask()
        if not confirmed:
            return
        try:
            destination = USER_DATA_DIR
            destination.mkdir(parents=True, exist_ok=True)
            shutil.copytree(DATA_DIR, destination, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("portable.mode"))
            try:
                PORTABLE_MODE_MARKER.unlink(missing_ok=True)
            except OSError:
                pass
            set_data_directory(USER_DATA_DIR)
            PORTABLE_MODE_ACTIVE = False
            self.store = Store()
            if hasattr(self, "pong"):
                self.pong.store = self.store
            self.save_dir = self.normal_download_dir
            self.save_dir.mkdir(parents=True, exist_ok=True)
            self.storage_scan_path = self.save_dir
            if hasattr(self, "folder_label"):
                self.folder_label.configure(text=self.short_path(self.save_dir))
            if hasattr(self, "fm_path"):
                self.fm_path = self.save_dir
                self.refresh_files()
            self.portable_feedback.configure(
                text="Portable Mode disabled. Existing USB downloads remain in the USB backup; new downloads use Windows Downloads.",
                text_color=GREEN)
            self.update_portable_status()
            self.show_task_notification("Portable Mode disabled", "Data was copied back to Windows.")
        except Exception as error:
            self.portable_feedback.configure(text=f"Could not disable Portable Mode: {error}",
                                              text_color=RED)

    # ---------- Backup & Restore (Phase 11) ----------

    def build_backup_restore(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Backup & Restore", font=F(34, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 2))
        ctk.CTkLabel(
            frame,
            text="Create a portable ZIP backup of TICK settings, download history, and selected files, then restore it safely.",
            font=F(14), text_color=MUTED, anchor="w"
        ).pack(fill="x", pady=(0, 16))

        options = self.panel(frame)
        ctk.CTkLabel(options, text="BACKUP CONTENTS", font=F(11, "bold"),
                     text_color=MUTED).pack(anchor="w")
        ctk.CTkLabel(
            options,
            text="Settings and download history are always included. Choose which larger folders to include.",
            font=F(12), text_color=TEXT, anchor="w"
        ).pack(fill="x", pady=(7, 10))
        self.backup_include_downloads = tk.BooleanVar(value=True)
        self.backup_include_images = tk.BooleanVar(value=True)
        self.backup_include_tools = tk.BooleanVar(value=False)
        self.backup_include_plugins = tk.BooleanVar(value=True)
        checks = ctk.CTkFrame(options, fg_color="transparent")
        checks.pack(fill="x")
        ctk.CTkCheckBox(
            checks, text="Include active Downloads folder (may contain files unrelated to TICK)",
            variable=self.backup_include_downloads, onvalue=True, offvalue=False,
            font=F(12), text_color=TEXT, fg_color=CYAN, hover_color=CYAN_HOVER,
            border_color=LINE
        ).pack(anchor="w", pady=5)
        ctk.CTkCheckBox(
            checks, text="Include generated images", variable=self.backup_include_images,
            onvalue=True, offvalue=False, font=F(12), text_color=TEXT,
            fg_color=CYAN, hover_color=CYAN_HOVER, border_color=LINE
        ).pack(anchor="w", pady=5)
        ctk.CTkCheckBox(
            checks, text="Include installed TICK plugins", variable=self.backup_include_plugins,
            onvalue=True, offvalue=False, font=F(12), text_color=TEXT,
            fg_color=CYAN, hover_color=CYAN_HOVER, border_color=LINE
        ).pack(anchor="w", pady=5)
        ctk.CTkCheckBox(
            checks, text="Include local tools (can make the backup much larger)",
            variable=self.backup_include_tools, onvalue=True, offvalue=False,
            font=F(12), text_color=TEXT, fg_color=CYAN, hover_color=CYAN_HOVER,
            border_color=LINE
        ).pack(anchor="w", pady=5)

        actions = self.panel(frame)
        ctk.CTkLabel(actions, text="BACKUP ACTIONS", font=F(11, "bold"),
                     text_color=MUTED).pack(anchor="w")
        row = ctk.CTkFrame(actions, fg_color="transparent")
        row.pack(fill="x", pady=(10, 0))
        self.backup_create_btn = ctk.CTkButton(
            row, text="Create Backup ZIP", height=42, width=185,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(12, "bold"), command=self.backup_choose_destination
        )
        self.backup_create_btn.pack(side="left")
        self.backup_restore_btn = ctk.CTkButton(
            row, text="Restore from ZIP", height=42, width=185,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=INPUT, text_color=TEXT, font=F(12, "bold"),
            command=self.backup_choose_restore
        )
        self.backup_restore_btn.pack(side="left", padx=(10, 0))

        info = self.panel(frame)
        ctk.CTkLabel(info, text="WHAT GETS PROTECTED", font=F(11, "bold"),
                     text_color=MUTED).pack(anchor="w")
        ctk.CTkLabel(
            info,
            text=(
                "Always included: settings.json (including saved AI provider settings/API key, if present) "
                "and data.json (download history and app records). Optional: the active Downloads folder, "
                "generated_images, local tools, and installed plugins. Restore merges backed-up files into the current folders; "
                "it does not delete files that are not in the backup.\n\n"
                "Keep backup ZIPs somewhere safe. They may contain private files and API credentials. "
                "Do not share them publicly. A restore first creates a safety backup of the current data."
            ),
            font=F(12), text_color=TEXT, justify="left", anchor="w", wraplength=940
        ).pack(fill="x", pady=(8, 2))

        self.backup_status = ctk.CTkLabel(
            frame, text="Ready. Backup and restore run in the background.",
            font=F(12), text_color=MUTED, anchor="w", justify="left", wraplength=950
        )
        self.backup_status.pack(fill="x", pady=(0, 8))
        return frame

    def _backup_selection(self):
        return {
            "downloads": bool(self.backup_include_downloads.get()),
            "generated_images": bool(self.backup_include_images.get()),
            "tools": bool(self.backup_include_tools.get()),
            "plugins": bool(self.backup_include_plugins.get()),
        }

    def _backup_require_idle(self):
        if self.downloading or self.queue_running:
            self.backup_status.configure(
                text="Finish or cancel the current download queue before creating or restoring a backup.",
                text_color=AMBER
            )
            return False
        if self.backup_busy:
            self.backup_status.configure(text="A backup or restore is already running.",
                                         text_color=AMBER)
            return False
        return True

    def backup_choose_destination(self):
        if not self._backup_require_idle():
            return
        default_name = f"MEDIA_MANAGER_V4_Backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        destination = filedialog.asksaveasfilename(
            parent=self, title="Save Media Manager backup", initialfile=default_name,
            defaultextension=".zip", filetypes=[("ZIP backup", "*.zip")]
        )
        if not destination:
            return
        destination = Path(destination)
        data_root = DATA_DIR.resolve()
        download_root = Path(self.save_dir).resolve()
        target = destination.resolve()
        # Prevent the archive from being added to a folder that the same archive is
        # currently collecting (which could cause a recursive/partial backup).
        for root in (data_root, download_root):
            try:
                target.relative_to(root)
            except ValueError:
                continue
            else:
                self.backup_status.configure(
                    text="Save the backup outside Media Manager's data folder and outside the active Downloads folder.",
                    text_color=AMBER
                )
                return
        selection = self._backup_selection()
        self._start_backup_worker("create", target, selection)

    def backup_choose_restore(self):
        if not self._backup_require_idle():
            return
        archive = filedialog.askopenfilename(
            parent=self, title="Choose a TICK backup", filetypes=[("TICK backup ZIP", "*.zip"),
                                                                    ("All files", "*.*")]
        )
        if not archive:
            return
        archive = Path(archive)
        confirm = TickDialog(
            self, "Restore TICK backup",
            "Restore the selected backup into the current TICK profile? Existing matching files may be overwritten. "
            "Files not present in the backup will be kept. Media Manager will first create a safety backup of the current data.",
            ask_text=False, ok_text="Restore backup"
        ).ask()
        if not confirm:
            return
        self._start_backup_worker("restore", archive, self._backup_selection())

    def _start_backup_worker(self, operation, path, selection):
        self.backup_busy = True
        self.backup_create_btn.configure(state="disabled")
        self.backup_restore_btn.configure(state="disabled")
        if operation == "create":
            self.backup_status.configure(text="Creating backup ZIP… Large folders may take a while.",
                                         text_color=AMBER)
        else:
            self.backup_status.configure(text="Checking backup and restoring files…", text_color=AMBER)
        snapshot = {
            "data_dir": Path(DATA_DIR),
            "downloads_dir": Path(self.save_dir),
            "selection": dict(selection),
        }
        threading.Thread(
            target=self._backup_restore_worker,
            args=(operation, Path(path), snapshot), daemon=True
        ).start()

    @staticmethod
    def _write_backup_zip(destination, data_dir, downloads_dir, selection, backup_kind="user"):
        data_dir = Path(data_dir)
        downloads_dir = Path(downloads_dir)
        entries = []
        sources = [
            ("data.json", data_dir / "data.json", "file"),
            ("settings.json", data_dir / "settings.json", "file"),
        ]
        if selection.get("downloads"):
            sources.append(("Downloads", downloads_dir, "directory"))
        if selection.get("generated_images"):
            sources.append(("generated_images", data_dir / "generated_images", "directory"))
        if selection.get("tools"):
            sources.append(("tools", data_dir / "tools", "directory"))
        if selection.get("plugins"):
            sources.append(("plugins", data_dir / "plugins", "directory"))

        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        file_count = 0
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=3, allowZip64=True) as archive:
            for archive_name, source, kind in sources:
                if kind == "file":
                    if source.is_file() and not source.is_symlink():
                        archive.write(source, arcname=archive_name)
                        entries.append(archive_name)
                        file_count += 1
                    continue
                if not source.is_dir():
                    continue
                for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
                    current_path = Path(current)
                    dirs[:] = [name for name in dirs
                               if not (current_path / name).is_symlink()]
                    for name in files:
                        item = current_path / name
                        try:
                            if item.is_symlink() or not item.is_file():
                                continue
                            relative = item.relative_to(source).as_posix()
                            arcname = f"{archive_name}/{relative}"
                            archive.write(item, arcname=arcname)
                            file_count += 1
                        except (OSError, ValueError):
                            continue
                entries.append(archive_name)
            manifest = {
                "format": "MEDIA_MANAGER_V4_BACKUP",
                "backup_version": 1,
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "backup_kind": backup_kind,
                "contents": entries,
                "file_count": file_count,
            }
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        return file_count

    @staticmethod
    def _validate_and_stage_backup(archive_path, stage_root):
        allowed_roots = {"data.json", "settings.json", "Downloads",
                         "generated_images", "tools", "plugins"}
        stage_root = Path(stage_root)
        total_uncompressed = 0
        with zipfile.ZipFile(archive_path, "r") as archive:
            bad_member = archive.testzip()
            if bad_member:
                raise ValueError(f"The ZIP archive failed its integrity check at: {bad_member}")
            try:
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            except Exception as error:
                raise ValueError("This is not a valid Media Manager backup: its manifest is missing or unreadable.") from error
            if not isinstance(manifest, dict) or manifest.get("format") != "MEDIA_MANAGER_V4_BACKUP":
                raise ValueError("This ZIP is not a recognized Media Manager V4 backup.")

            staged_files = 0
            for info in archive.infolist():
                if info.filename == "manifest.json" or info.is_dir():
                    continue
                name = info.filename
                if "\\" in name or name.startswith("/"):
                    raise ValueError("The backup contains an unsafe file path.")
                parts = Path(name).parts
                # ZIP names use forward slashes; explicitly parse their POSIX form.
                from pathlib import PurePosixPath
                posix = PurePosixPath(name)
                if posix.is_absolute() or not posix.parts or any(p in ("", ".", "..") for p in posix.parts):
                    raise ValueError("The backup contains an unsafe file path.")
                # Also reject Windows-invalid names and NTFS alternate-data-stream syntax.
                reserved_names = {"CON", "PRN", "AUX", "NUL"} | {
                    f"COM{i}" for i in range(1, 10)
                } | {f"LPT{i}" for i in range(1, 10)}
                for component in posix.parts:
                    base_name = component.split(".", 1)[0].upper()
                    if (any(ord(char) < 32 or char in '<>:\"|?*' for char in component)
                            or component.endswith((".", " ")) or base_name in reserved_names):
                        raise ValueError("The backup contains a filename that is unsafe on Windows.")
                if posix.parts[0] not in allowed_roots:
                    raise ValueError(f"Unexpected backup item: {name[:100]}")
                if posix.parts[0] in {"data.json", "settings.json"} and len(posix.parts) != 1:
                    raise ValueError("The backup contains an invalid metadata path.")
                # Reject symbolic links in ZIP metadata.
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(unix_mode):
                    raise ValueError("The backup contains a symbolic link, which is not restored.")
                total_uncompressed += info.file_size
                if total_uncompressed > 200 * 1024 * 1024 * 1024:
                    raise ValueError("The backup is too large to restore safely (over 200 GB uncompressed).")
                target = stage_root.joinpath(*posix.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info, "r") as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                staged_files += 1
        return manifest, staged_files

    @staticmethod
    def _merge_staged_backup(stage_root, data_dir, downloads_dir):
        stage_root = Path(stage_root)
        data_dir = Path(data_dir)
        downloads_dir = Path(downloads_dir)
        mapping = {
            "data.json": data_dir,
            "settings.json": data_dir,
            "Downloads": downloads_dir,
            "generated_images": data_dir / "generated_images",
            "tools": data_dir / "tools",
            "plugins": data_dir / "plugins",
        }
        restored = 0
        for source in stage_root.iterdir():
            if source.name not in mapping:
                continue
            target_root = mapping[source.name]
            if source.is_file():
                target_root.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target_root / source.name)
                restored += 1
            elif source.is_dir():
                for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
                    current_path = Path(current)
                    relative = current_path.relative_to(source)
                    destination_dir = target_root / relative
                    destination_dir.mkdir(parents=True, exist_ok=True)
                    dirs[:] = [name for name in dirs if not (current_path / name).is_symlink()]
                    for filename in files:
                        item = current_path / filename
                        if item.is_symlink() or not item.is_file():
                            continue
                        shutil.copy2(item, destination_dir / filename)
                        restored += 1
        return restored

    def _backup_restore_worker(self, operation, path, snapshot):
        try:
            data_dir = snapshot["data_dir"]
            downloads_dir = snapshot["downloads_dir"]
            selection = snapshot["selection"]
            if operation == "create":
                count = self._write_backup_zip(
                    path, data_dir, downloads_dir, selection, backup_kind="manual"
                )
                size = path.stat().st_size if path.exists() else 0
                self.ui_queue.put(("backup_restore_done", "create", str(path), count, size))
                return

            with tempfile.TemporaryDirectory(prefix="tick_v4_restore_") as temporary:
                stage = Path(temporary) / "payload"
                stage.mkdir(parents=True, exist_ok=True)
                manifest, staged_count = self._validate_and_stage_backup(path, stage)
                if staged_count == 0:
                    raise ValueError("The backup contains no restorable files.")
                # Make a recoverable snapshot before changing the current profile.
                safety_dir = data_dir / "Backups"
                safety_name = f"PreRestore_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
                safety_path = safety_dir / safety_name
                self._write_backup_zip(
                    safety_path, data_dir, downloads_dir,
                    {"downloads": True, "generated_images": True, "tools": False, "plugins": True},
                    backup_kind="automatic_pre_restore"
                )
                restored_count = self._merge_staged_backup(stage, data_dir, downloads_dir)
                self.ui_queue.put(("backup_restore_done", "restore", str(path), restored_count,
                                   str(safety_path)))
        except Exception as error:
            self.ui_queue.put(("backup_restore_failed", operation, str(error)))

    def _finish_backup_restore(self, message):
        self.backup_busy = False
        self.backup_create_btn.configure(state="normal")
        self.backup_restore_btn.configure(state="normal")
        _, operation, path_text, count, extra = message
        if operation == "create":
            self.backup_status.configure(
                text=f"Backup created: {path_text} · {count:,} file(s) · {format_size(extra)}",
                text_color=GREEN
            )
            self.show_task_notification("Backup created", Path(path_text).name)
            return

        # Refresh in-memory state from the restored JSON files.
        self.store = Store()
        if hasattr(self, "pong"):
            self.pong.store = self.store
        self.settings = self.load_settings()
        self.apply_theme(self.settings.get("theme", "Dark"))
        self.backup_status.configure(
            text=(f"Restore complete: {count:,} file(s) merged. Safety backup saved at: {extra}. "
                  "Restart Media Manager to refresh every screen and setting."),
            text_color=GREEN
        )
        self.show_task_notification("Backup restored", "Your Media Manager data was restored. Restart Media Manager to refresh all screens.")

    # ---------- Plugin System (Phase 12) ----------

    def build_plugin_manager(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Plugin System", font=F(34, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 2))
        ctk.CTkLabel(
            frame,
            text="Extend Media Manager with locally installed plugins. Review each plugin and enable only software you trust.",
            font=F(14), text_color=MUTED, anchor="w"
        ).pack(fill="x", pady=(0, 14))

        warning = self.panel(frame)
        ctk.CTkLabel(warning, text="PLUGIN SECURITY", font=F(11, "bold"),
                     text_color=AMBER).pack(anchor="w")
        ctk.CTkLabel(
            warning,
            text=("Python plugins can run code with the same permissions as Media Manager and your Windows account. "
                  "They are NOT sandboxed. Install plugins only from sources you trust. Enabling a plugin "
                  "executes its Python entrypoint; disabling it stops its Media Manager actions but cannot undo anything "
                  "the plugin already did."),
            font=F(12), text_color=TEXT, justify="left", anchor="w", wraplength=960
        ).pack(fill="x", pady=(7, 0))

        actions = self.panel(frame)
        ctk.CTkLabel(actions, text="PLUGIN TOOLS", font=F(11, "bold"),
                     text_color=MUTED).pack(anchor="w")
        row = ctk.CTkFrame(actions, fg_color="transparent")
        row.pack(fill="x", pady=(10, 0))
        ctk.CTkButton(
            row, text="Install from ZIP", height=38, width=145,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(12, "bold"), command=self.plugin_install_zip
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            row, text="Install folder", height=38, width=130,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=INPUT, text_color=TEXT, font=F(12, "bold"),
            command=self.plugin_install_folder
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            row, text="Create example", height=38, width=130,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=INPUT, text_color=TEXT, font=F(12, "bold"),
            command=self.plugin_create_example
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            row, text="Open plugins folder", height=38, width=150,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=INPUT, text_color=TEXT, font=F(12, "bold"),
            command=self.plugin_open_folder
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            row, text="Refresh", height=38, width=95,
            fg_color=CYAN_DIM, hover_color=CYAN, text_color="white",
            font=F(12, "bold"), command=self.refresh_plugin_manager
        ).pack(side="left")

        self.plugin_status = ctk.CTkLabel(
            frame, text="Plugins are stored in your current Media Manager data folder.",
            font=F(12), text_color=MUTED, anchor="w", justify="left", wraplength=960
        )
        self.plugin_status.pack(fill="x", pady=(0, 10))
        self.plugin_cards = ctk.CTkScrollableFrame(
            frame, fg_color="transparent", corner_radius=0
        )
        self.plugin_cards.pack(fill="both", expand=True)
        return frame

    def _plugin_directory(self):
        PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
        return PLUGINS_DIR

    def _plugin_discover(self):
        root = self._plugin_directory()
        found = []
        for folder in sorted(root.iterdir(), key=lambda item: item.name.lower()):
            if folder.name.startswith(".") or not folder.is_dir():
                continue
            try:
                manifest = read_plugin_manifest(folder)
                if folder.name != manifest["id"]:
                    raise ValueError("The folder name must match the plugin id.")
                found.append((manifest, folder, None))
            except Exception as error:
                found.append((None, folder, str(error)))
        return found

    def refresh_plugin_manager(self):
        if not hasattr(self, "plugin_cards"):
            return
        for child in self.plugin_cards.winfo_children():
            child.destroy()
        found = self._plugin_discover()
        valid_count = sum(1 for manifest, _, _ in found if manifest)
        enabled_count = len(self.plugin_enabled_ids)
        self.plugin_status.configure(
            text=f"{valid_count} valid plugin(s) installed · {enabled_count} enabled · Folder: {self._plugin_directory()}",
            text_color=MUTED
        )
        if not found:
            ctk.CTkLabel(
                self.plugin_cards, text="No plugins installed yet. Create the example plugin to see how the system works.",
                font=F(13), text_color=MUTED
            ).pack(anchor="w", padx=10, pady=22)
            return

        for manifest, folder, error in found:
            card = ctk.CTkFrame(
                self.plugin_cards, fg_color=SURFACE, corner_radius=14,
                border_width=1, border_color=LINE
            )
            card.pack(fill="x", padx=2, pady=6)
            top = ctk.CTkFrame(card, fg_color="transparent")
            top.pack(fill="x", padx=18, pady=(14, 6))
            if manifest:
                plugin_id = manifest["id"]
                enabled = plugin_id in self.plugin_enabled_ids
                runtime = self.plugin_runtimes.get(plugin_id)
                load_error = self.plugin_load_errors.get(plugin_id)
                title = f"{manifest['name']}  ·  v{manifest['version']}"
                ctk.CTkLabel(top, text=title, font=F(16, "bold"),
                             text_color=TEXT).pack(side="left", anchor="w")
                state_text = "Enabled and loaded" if runtime else (
                    "Enabled · load failed" if enabled and load_error else
                    "Enabled · not loaded" if enabled else "Disabled"
                )
                state_color = GREEN if runtime else (RED if load_error else MUTED)
                ctk.CTkLabel(top, text=state_text, font=F(11, "bold"),
                             text_color=state_color).pack(side="right")
                ctk.CTkLabel(
                    card, text=manifest["description"], font=F(12),
                    text_color=MUTED, justify="left", anchor="w", wraplength=900
                ).pack(fill="x", padx=18, pady=(0, 4))
                ctk.CTkLabel(
                    card, text=f"ID: {plugin_id}   ·   Author: {manifest['author']}   ·   API: {manifest['api_version']}",
                    font=F(10), text_color=MUTED, anchor="w"
                ).pack(fill="x", padx=18, pady=(0, 8))
                if load_error:
                    ctk.CTkLabel(
                        card, text=f"Load error: {load_error[:240]}", font=F(11),
                        text_color=RED, anchor="w", justify="left", wraplength=900
                    ).pack(fill="x", padx=18, pady=(0, 8))
                buttons = ctk.CTkFrame(card, fg_color="transparent")
                buttons.pack(fill="x", padx=18, pady=(0, 14))
                ctk.CTkButton(
                    buttons, text="Disable" if enabled else "Enable", width=100, height=32,
                    fg_color=CYAN if not enabled else "transparent",
                    hover_color=CYAN_HOVER if not enabled else INPUT,
                    border_width=0 if not enabled else 1,
                    border_color=LINE, text_color=BG if not enabled else TEXT,
                    font=F(11, "bold"),
                    command=lambda pid=plugin_id: self.plugin_toggle(pid)
                ).pack(side="left", padx=(0, 8))
                ctk.CTkButton(
                    buttons, text="Uninstall", width=95, height=32,
                    fg_color="transparent", border_width=1, border_color=LINE,
                    hover_color=INPUT, text_color=TEXT, font=F(11, "bold"),
                    command=lambda pid=plugin_id: self.plugin_uninstall(pid)
                ).pack(side="left")
                if runtime and runtime.get("api") and runtime["api"].actions:
                    ctk.CTkLabel(card, text="PLUGIN ACTIONS", font=F(10, "bold"),
                                 text_color=MUTED).pack(anchor="w", padx=18, pady=(0, 5))
                    action_row = ctk.CTkFrame(card, fg_color="transparent")
                    action_row.pack(fill="x", padx=18, pady=(0, 14))
                    for action in runtime["api"].actions:
                        ctk.CTkButton(
                            action_row, text=action["label"], height=32,
                            fg_color=CYAN_DIM, hover_color=CYAN,
                            text_color="white", font=F(11, "bold"),
                            command=lambda pid=plugin_id, item=action: self.plugin_run_action(pid, item)
                        ).pack(side="left", padx=(0, 7))
            else:
                ctk.CTkLabel(top, text=folder.name, font=F(15, "bold"),
                             text_color=TEXT).pack(side="left")
                ctk.CTkLabel(top, text="Invalid plugin", font=F(11, "bold"),
                             text_color=RED).pack(side="right")
                ctk.CTkLabel(
                    card, text=error or "Invalid plugin package.", font=F(11),
                    text_color=RED, anchor="w", wraplength=900
                ).pack(fill="x", padx=18, pady=(0, 10))
                ctk.CTkButton(
                    card, text="Remove invalid folder", width=160, height=30,
                    fg_color="transparent", border_width=1, border_color=LINE,
                    hover_color=INPUT, text_color=TEXT,
                    command=lambda path=folder: self.plugin_remove_invalid(path)
                ).pack(anchor="w", padx=18, pady=(0, 14))

    def _plugin_store_enabled(self):
        self.settings["enabled_plugins"] = sorted(self.plugin_enabled_ids)
        if not self.save_settings():
            raise OSError("Could not save the enabled plugin list to settings.json.")

    def _plugin_load(self, plugin_id):
        if plugin_id in self.plugin_runtimes:
            return self.plugin_runtimes[plugin_id]
        folder = self._plugin_directory() / plugin_id
        manifest = read_plugin_manifest(folder)
        if manifest["id"] != plugin_id:
            raise ValueError("Plugin id does not match the selected folder.")
        safe_module_id = re.sub(r"[^A-Za-z0-9_]", "_", plugin_id)
        module_suffix = hashlib.sha256(plugin_id.encode("utf-8")).hexdigest()[:8]
        module_name = f"_tick_plugin_{safe_module_id}_{module_suffix}"
        entry = folder / manifest["entrypoint"]
        plugin_path = str(folder.resolve())
        added_plugin_path = plugin_path not in sys.path
        if added_plugin_path:
            sys.path.insert(0, plugin_path)
        spec = importlib.util.spec_from_file_location(module_name, entry)
        if spec is None or spec.loader is None:
            raise ImportError("Could not create a Python loader for this plugin.")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        api = TickPluginAPI(self, plugin_id)
        try:
            spec.loader.exec_module(module)
            register = getattr(module, "register", None)
            if not callable(register):
                raise ValueError("The plugin entrypoint must define register(api).")
            register(api)
        except Exception:
            sys.modules.pop(module_name, None)
            if added_plugin_path:
                try:
                    sys.path.remove(plugin_path)
                except ValueError:
                    pass
            raise
        runtime = {"module": module, "module_name": module_name, "api": api,
                   "manifest": manifest, "plugin_path": plugin_path,
                   "added_plugin_path": added_plugin_path}
        self.plugin_runtimes[plugin_id] = runtime
        self.plugin_load_errors.pop(plugin_id, None)
        return runtime

    def _plugin_unload(self, plugin_id):
        runtime = self.plugin_runtimes.pop(plugin_id, None)
        if not runtime:
            return
        module = runtime.get("module")
        shutdown = getattr(module, "shutdown", None) if module else None
        if callable(shutdown):
            try:
                shutdown()
            except Exception as error:
                self.plugin_load_errors[plugin_id] = f"Shutdown error: {error}"
        sys.modules.pop(runtime.get("module_name", ""), None)
        plugin_path = runtime.get("plugin_path")
        if runtime.get("added_plugin_path") and plugin_path:
            if not any(item.get("plugin_path") == plugin_path for item in self.plugin_runtimes.values()):
                try:
                    sys.path.remove(plugin_path)
                except ValueError:
                    pass

    def _load_enabled_plugins_on_startup(self):
        for plugin_id in sorted(self.plugin_enabled_ids):
            try:
                self._plugin_load(plugin_id)
            except Exception as error:
                self.plugin_load_errors[plugin_id] = str(error)
        self.refresh_plugin_manager()

    def plugin_toggle(self, plugin_id):
        if plugin_id in self.plugin_enabled_ids:
            self.plugin_enabled_ids.discard(plugin_id)
            self._plugin_unload(plugin_id)
            try:
                self._plugin_store_enabled()
                self.show_task_notification("Plugin disabled", plugin_id)
            except Exception as error:
                self.plugin_enabled_ids.add(plugin_id)
                self.plugin_load_errors[plugin_id] = str(error)
            self.refresh_plugin_manager()
            return

        confirm = TickDialog(
            self, "Enable Python plugin?",
            f"Enable '{plugin_id}'? This runs its Python code with the same permissions as Media Manager and your Windows account. Only continue if you trust this plugin's source.",
            ask_text=False, ok_text="Enable plugin"
        ).ask()
        if not confirm:
            return
        try:
            # Execute only after the user explicitly confirms this enable action.
            self.plugin_enabled_ids.add(plugin_id)
            self._plugin_store_enabled()
            self._plugin_load(plugin_id)
            self.show_task_notification("Plugin enabled", plugin_id)
        except Exception as error:
            self.plugin_enabled_ids.discard(plugin_id)
            self._plugin_unload(plugin_id)
            try:
                self._plugin_store_enabled()
            except Exception:
                pass
            self.plugin_load_errors[plugin_id] = str(error)
            self.show_task_notification("Plugin failed to load", str(error)[:110], success=False)
        self.refresh_plugin_manager()

    def plugin_run_action(self, plugin_id, action):
        if plugin_id not in self.plugin_runtimes:
            return
        try:
            action["callback"]()
        except Exception as error:
            self.show_task_notification("Plugin action failed", str(error)[:110], success=False)

    def _plugin_install_stage(self, stage):
        manifest = read_plugin_manifest(stage)
        plugin_id = manifest["id"]
        if (stage.name.startswith(".tick_plugin_stage_") is False):
            raise ValueError("Internal plugin staging folder is invalid.")
        destination = self._plugin_directory() / plugin_id
        if destination.exists():
            raise FileExistsError(f"Plugin '{plugin_id}' is already installed. Disable or uninstall it before replacing it.")
        shutil.move(str(stage), str(destination))
        return manifest

    def plugin_install_zip(self):
        archive_path = filedialog.askopenfilename(
            parent=self, title="Install TICK plugin ZIP",
            filetypes=[("Plugin ZIP", "*.zip"), ("All files", "*.*")]
        )
        if not archive_path:
            return
        stage = None
        try:
            root = self._plugin_directory()
            stage = Path(tempfile.mkdtemp(prefix=".tick_plugin_stage_", dir=str(root)))
            with zipfile.ZipFile(archive_path, "r") as archive:
                infos = archive.infolist()
                if len(infos) > 250:
                    raise ValueError("Plugin ZIP contains too many files (limit: 250).")
                total_size = 0
                clean_items = []
                manifest_candidates = []
                for info in infos:
                    raw = info.filename
                    if "\\" in raw or raw.startswith("/"):
                        raise ValueError("Plugin ZIP contains an unsafe path.")
                    posix = PurePosixPath(raw)
                    if posix.is_absolute() or not posix.parts or any(part in ("", ".", "..") for part in posix.parts):
                        raise ValueError("Plugin ZIP contains an unsafe path.")
                    if ":" in raw or any(ord(char) < 32 for char in raw):
                        raise ValueError("Plugin ZIP contains an invalid filename.")
                    unix_mode = (info.external_attr >> 16) & 0xFFFF
                    if stat.S_ISLNK(unix_mode):
                        raise ValueError("Plugin ZIP contains a symbolic link.")
                    if info.is_dir():
                        continue
                    total_size += info.file_size
                    if total_size > 50 * 1024 * 1024:
                        raise ValueError("Plugin ZIP exceeds the 50 MB uncompressed size limit.")
                    clean_items.append((info, posix))
                    if posix.name.lower() == "plugin.json":
                        manifest_candidates.append(posix)
                if len(manifest_candidates) != 1:
                    raise ValueError("The ZIP must contain exactly one plugin.json manifest.")
                prefix = manifest_candidates[0].parent.parts
                for info, posix in clean_items:
                    if tuple(posix.parts[:len(prefix)]) != tuple(prefix):
                        raise ValueError("All plugin files must be inside the same package folder as plugin.json.")
                    relative_parts = posix.parts[len(prefix):]
                    if not relative_parts:
                        raise ValueError("The ZIP contains an invalid package root entry.")
                    target = stage.joinpath(*relative_parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info, "r") as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output, length=1024 * 1024)
            manifest = self._plugin_install_stage(stage)
            stage = None
            self.plugin_status.configure(text=f"Installed {manifest['name']}. Review it before enabling.", text_color=GREEN)
            self.show_task_notification("Plugin installed", manifest["name"])
        except Exception as error:
            self.plugin_status.configure(text=f"Plugin install failed: {error}", text_color=RED)
        finally:
            if stage is not None:
                shutil.rmtree(stage, ignore_errors=True)
            self.refresh_plugin_manager()

    def plugin_install_folder(self):
        source_text = filedialog.askdirectory(parent=self, title="Choose a folder containing plugin.json")
        if not source_text:
            return
        stage = None
        try:
            source = Path(source_text)
            if source.is_symlink() or not source.is_dir():
                raise ValueError("Choose a regular plugin folder.")
            file_count = 0
            total_size = 0
            for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
                current_path = Path(current)
                if any((current_path / name).is_symlink() for name in dirs + files):
                    raise ValueError("Plugin folders containing symbolic links are not supported.")
                dirs[:] = [name for name in dirs if name not in {"__pycache__", ".git"}]
                files = [name for name in files if name not in {".DS_Store"}]
                file_count += len(files)
                if file_count > 250:
                    raise ValueError("Plugin folder contains too many files (limit: 250).")
                for filename in files:
                    total_size += (current_path / filename).stat().st_size
                    if total_size > 50 * 1024 * 1024:
                        raise ValueError("Plugin folder exceeds the 50 MB size limit.")
            root = self._plugin_directory()
            stage = Path(tempfile.mkdtemp(prefix=".tick_plugin_stage_", dir=str(root)))
            for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
                current_path = Path(current)
                dirs[:] = [name for name in dirs if name not in {"__pycache__", ".git"}]
                relative = current_path.relative_to(source)
                destination_dir = stage / relative
                destination_dir.mkdir(parents=True, exist_ok=True)
                for filename in files:
                    shutil.copy2(current_path / filename, destination_dir / filename)
            manifest = self._plugin_install_stage(stage)
            stage = None
            self.plugin_status.configure(text=f"Installed {manifest['name']}. Review it before enabling.", text_color=GREEN)
            self.show_task_notification("Plugin installed", manifest["name"])
        except Exception as error:
            self.plugin_status.configure(text=f"Plugin install failed: {error}", text_color=RED)
        finally:
            if stage is not None:
                shutil.rmtree(stage, ignore_errors=True)
            self.refresh_plugin_manager()

    def plugin_create_example(self):
        root = self._plugin_directory()
        folder = root / "sample_hello_plugin"
        if folder.exists():
            self.plugin_status.configure(text="The example plugin already exists. You can enable it or uninstall it first.", text_color=AMBER)
            self.refresh_plugin_manager()
            return
        try:
            folder.mkdir(parents=True, exist_ok=False)
            manifest = {
                "id": "sample_hello_plugin", "name": "Hello from TICK",
                "version": "1.0.0", "description": "A tiny example showing how a plugin can add an action to TICK.",
                "author": "TICK Example", "api_version": PLUGIN_API_VERSION,
                "entrypoint": "plugin.py"
            }
            (folder / "plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            (folder / "plugin.py").write_text(
                '"""Example TICK plugin. Review this source before enabling."""\n\n'
                'def register(api):\n'
                '    def say_hello():\n'
                '        api.notify("Hello from TICK", "Your example plugin is running.")\n'
                '    api.add_action("Say hello", say_hello, "Show a test notification")\n',
                encoding="utf-8"
            )
            self.plugin_status.configure(text="Example plugin created. Review plugin.py, then enable it if you trust it.", text_color=GREEN)
            self.show_task_notification("Example plugin created", folder.name)
        except Exception as error:
            shutil.rmtree(folder, ignore_errors=True)
            self.plugin_status.configure(text=f"Could not create example plugin: {error}", text_color=RED)
        self.refresh_plugin_manager()

    def plugin_open_folder(self):
        folder = self._plugin_directory()
        try:
            if os.name == "nt":
                os.startfile(str(folder))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as error:
            self.plugin_status.configure(text=f"Could not open plugins folder: {error}", text_color=RED)

    def plugin_uninstall(self, plugin_id):
        confirm = TickDialog(
            self, "Uninstall plugin?",
            f"Remove '{plugin_id}' and its local plugin files from this Media Manager profile?",
            ask_text=False, ok_text="Uninstall"
        ).ask()
        if not confirm:
            return
        try:
            self.plugin_enabled_ids.discard(plugin_id)
            self._plugin_unload(plugin_id)
            self._plugin_store_enabled()
            target = (self._plugin_directory() / plugin_id).resolve()
            target.relative_to(self._plugin_directory().resolve())
            if target.is_symlink() or not target.is_dir():
                raise ValueError("Plugin folder is not a normal directory.")
            shutil.rmtree(target)
            self.plugin_load_errors.pop(plugin_id, None)
            self.plugin_status.configure(text=f"Uninstalled {plugin_id}.", text_color=GREEN)
        except Exception as error:
            self.plugin_status.configure(text=f"Could not uninstall plugin: {error}", text_color=RED)
        self.refresh_plugin_manager()

    def plugin_remove_invalid(self, folder):
        confirm = TickDialog(
            self, "Remove invalid plugin folder?",
            f"Delete the folder '{folder.name}' from the Media Manager plugins directory?",
            ask_text=False, ok_text="Remove folder"
        ).ask()
        if not confirm:
            return
        try:
            resolved = Path(folder).resolve()
            resolved.relative_to(self._plugin_directory().resolve())
            if resolved.is_symlink() or not resolved.is_dir():
                raise ValueError("Selected folder is not a normal directory.")
            shutil.rmtree(resolved)
        except Exception as error:
            self.plugin_status.configure(text=f"Could not remove folder: {error}", text_color=RED)
        self.refresh_plugin_manager()

    # ---------- File Inspector (Phase 8) ----------

    def build_file_inspector(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="File Inspector", font=F(34, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 2))
        ctk.CTkLabel(
            frame,
            text="Review file properties, identify its format, inspect media streams, and calculate a SHA-256 checksum.",
            font=F(14), text_color=MUTED, anchor="w"
        ).pack(fill="x", pady=(0, 14))

        actions = self.panel(frame)
        buttons = ctk.CTkFrame(actions, fg_color="transparent")
        buttons.pack(fill="x")
        self.inspector_choose_btn = ctk.CTkButton(
            buttons, text="Choose file", height=40, width=125,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(12, "bold"), command=self.inspector_choose_file
        )
        self.inspector_choose_btn.pack(side="left")
        self.inspector_inspect_btn = ctk.CTkButton(
            buttons, text="Inspect", height=40, width=100,
            fg_color=CYAN_DIM, hover_color=CYAN_HOVER, text_color=TEXT,
            font=F(12, "bold"), command=self.inspector_inspect
        )
        self.inspector_inspect_btn.pack(side="left", padx=(8, 0))
        self.inspector_hash_btn = ctk.CTkButton(
            buttons, text="Calculate SHA-256", height=40, width=155,
            fg_color=CYAN_DIM, hover_color=CYAN_HOVER, text_color=TEXT,
            font=F(12, "bold"), command=self.inspector_calculate_hash
        )
        self.inspector_hash_btn.pack(side="left", padx=(8, 0))
        self.inspector_copy_btn = ctk.CTkButton(
            buttons, text="Copy path", height=40, width=100,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=SURFACE, text_color=TEXT, font=F(12, "bold"),
            command=self.inspector_copy_path
        )
        self.inspector_copy_btn.pack(side="left", padx=(8, 0))
        self.inspector_folder_btn = ctk.CTkButton(
            buttons, text="Show in folder", height=40, width=125,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=SURFACE, text_color=TEXT, font=F(12, "bold"),
            command=self.inspector_show_in_folder
        )
        self.inspector_folder_btn.pack(side="right")

        self.inspector_path_label = ctk.CTkLabel(
            actions, text="No file selected", font=F(12), text_color=MUTED,
            anchor="w", justify="left", wraplength=1050
        )
        self.inspector_path_label.pack(fill="x", pady=(12, 2))
        self.inspector_status = ctk.CTkLabel(
            actions, text="Choose a file to inspect. Inspection is read-only.",
            font=F(11), text_color=MUTED, anchor="w"
        )
        self.inspector_status.pack(fill="x", pady=(4, 0))

        body = ctk.CTkFrame(frame, fg_color="transparent")
        body.pack(fill="both", expand=True)
        left = ctk.CTkFrame(body, fg_color="transparent")
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))

        details_panel = self.panel(left)
        ctk.CTkLabel(details_panel, text="FILE DETAILS", font=F(12, "bold"),
                     text_color=GREEN).pack(anchor="w", pady=(0, 12))
        self.inspector_details_grid = ctk.CTkFrame(details_panel, fg_color="transparent")
        self.inspector_details_grid.pack(fill="both", expand=True)
        self.inspector_detail_values = {}
        self.inspector_render_details({
            "Name": "—", "File type": "—", "Extension": "—",
            "Size": "—", "Created": "—", "Modified": "—",
            "MIME type": "—", "File signature": "—"
        })

        media_panel = self.panel(right)
        ctk.CTkLabel(media_panel, text="CONTENT & MEDIA", font=F(12, "bold"),
                     text_color=GREEN).pack(anchor="w", pady=(0, 10))
        self.inspector_media_box = ctk.CTkTextbox(
            media_panel, height=255, fg_color=INPUT, text_color=TEXT,
            border_width=1, border_color=LINE, corner_radius=10,
            font=F(12), activate_scrollbars=True
        )
        self.inspector_media_box.pack(fill="both", expand=True)
        self.inspector_media_box.insert(
            "1.0",
            "No file inspected yet.\n\n"
            "For supported audio and video files, TICK can show stream details when FFprobe is installed.\n"
            "Image dimensions are shown when Pillow is available or can be read from common image formats."
        )
        self.inspector_media_box.configure(state="disabled")

        hash_panel = self.panel(frame)
        ctk.CTkLabel(hash_panel, text="SHA-256 CHECKSUM", font=F(12, "bold"),
                     text_color=GREEN).pack(anchor="w")
        self.inspector_hash_value = ctk.CTkLabel(
            hash_panel, text="Not calculated", font=F(11), text_color=MUTED,
            anchor="w", justify="left", wraplength=1100
        )
        self.inspector_hash_value.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(
            frame,
            text="Note: this tool reads file properties only. It does not execute files or provide an antivirus/malware verdict.",
            font=F(10), text_color=MUTED, anchor="w"
        ).pack(fill="x", pady=(0, 4))
        return frame

    def inspector_choose_file(self):
        chosen = filedialog.askopenfilename(parent=self, title="Choose a file to inspect")
        if not chosen:
            return
        self.file_inspector_current_path = Path(chosen)
        self.inspector_path_label.configure(text=str(self.file_inspector_current_path))
        self.inspector_hash_value.configure(text="Not calculated", text_color=MUTED)
        self.inspector_inspect()

    def inspector_render_details(self, details):
        for child in self.inspector_details_grid.winfo_children():
            child.destroy()
        self.inspector_detail_values = {}
        for row, (key, value) in enumerate(details.items()):
            key_label = ctk.CTkLabel(
                self.inspector_details_grid, text=key, font=F(11, "bold"),
                text_color=MUTED, anchor="w", width=115
            )
            key_label.grid(row=row, column=0, sticky="nw", padx=(0, 12), pady=6)
            value_label = ctk.CTkLabel(
                self.inspector_details_grid, text=str(value), font=F(11),
                text_color=TEXT, anchor="w", justify="left", wraplength=420
            )
            value_label.grid(row=row, column=1, sticky="new", pady=6)
            self.inspector_detail_values[key] = value_label
        self.inspector_details_grid.grid_columnconfigure(1, weight=1)

    def inspector_set_media_text(self, content):
        self.inspector_media_box.configure(state="normal")
        self.inspector_media_box.delete("1.0", "end")
        self.inspector_media_box.insert("1.0", content)
        self.inspector_media_box.configure(state="disabled")

    @staticmethod
    def inspector_detect_signature(path):
        """Identify common file signatures from bytes, not from the filename."""
        try:
            with open(path, "rb") as stream:
                head = stream.read(32)
        except OSError:
            return "Unreadable"
        if head.startswith(b"\x89PNG\r\n\x1a\n"):
            return "PNG image"
        if head.startswith(b"\xff\xd8\xff"):
            return "JPEG image"
        if head.startswith((b"GIF87a", b"GIF89a")):
            return "GIF image"
        if head.startswith(b"BM"):
            return "BMP image"
        if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
            return "WebP image"
        if head.startswith(b"%PDF-"):
            return "PDF document"
        if head.startswith(b"PK\x03\x04"):
            return "ZIP-based archive / Office file"
        if head.startswith(b"\x1aE\xdf\xa3"):
            return "Matroska / WebM media"
        if len(head) >= 12 and head[4:8] == b"ftyp":
            return "ISO Base Media (MP4 / MOV family)"
        if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
            return "MP3 audio"
        if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
            return "WAV audio"
        if head.startswith(b"fLaC"):
            return "FLAC audio"
        if head.startswith(b"OggS"):
            return "Ogg container"
        if head.startswith(b"MZ"):
            return "Windows executable / DLL"
        if head.startswith(b"Rar!\x1a\x07"):
            return "RAR archive"
        if head.startswith(b"7z\xbc\xaf\x27\x1c"):
            return "7-Zip archive"
        if not head:
            return "Empty file"
        return "Unknown / not identified from common signatures"

    @staticmethod
    def inspector_image_dimensions(path):
        try:
            from PIL import Image
            with Image.open(path) as image_file:
                return f"{image_file.width} × {image_file.height} pixels ({image_file.format or 'image'})"
        except Exception:
            pass
        try:
            with open(path, "rb") as stream:
                data = stream.read(64)
            if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
                import struct
                width, height = struct.unpack(">II", data[16:24])
                return f"{width} × {height} pixels (PNG)"
            if data.startswith((b"GIF87a", b"GIF89a")) and len(data) >= 10:
                import struct
                width, height = struct.unpack("<HH", data[6:10])
                return f"{width} × {height} pixels (GIF)"
            if data.startswith(b"BM") and len(data) >= 26:
                import struct
                width, height = struct.unpack("<ii", data[18:26])
                return f"{abs(width)} × {abs(height)} pixels (BMP)"
        except Exception:
            pass
        return None

    @staticmethod
    def inspector_ffprobe_details(path):
        """Read audio/video stream metadata when FFprobe is available."""
        if not media_kind(Path(path)):
            return "This file extension is not classified as audio or video."
        ffprobe = shutil.which("ffprobe")
        if not ffprobe:
            return (
                "FFprobe was not found, so detailed audio/video stream metadata is unavailable.\n"
                "Install FFmpeg (which includes FFprobe) to enable codec, duration, resolution, and audio-stream details."
            )
        try:
            result = subprocess.run(
                [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                capture_output=True, text=True, timeout=12,
                creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            )
            if result.returncode != 0:
                detail = (result.stderr or "FFprobe could not read this file.").strip()
                return "FFprobe could not read this file:\n" + detail[:500]
            payload = json.loads(result.stdout or "{}")
            lines = []
            fmt = payload.get("format") or {}
            if fmt.get("format_name"):
                lines.append(f"Container: {fmt['format_name']}")
            if fmt.get("duration"):
                try:
                    lines.append(f"Duration: {format_duration(float(fmt['duration']))}")
                except (TypeError, ValueError):
                    pass
            if fmt.get("bit_rate"):
                try:
                    lines.append(f"Overall bitrate: {int(fmt['bit_rate']) // 1000} kb/s")
                except (TypeError, ValueError):
                    pass
            for stream in payload.get("streams") or []:
                kind = stream.get("codec_type", "stream").title()
                codec = stream.get("codec_name", "unknown codec")
                if kind == "Video":
                    item = f"Video: {codec}"
                    if stream.get("width") and stream.get("height"):
                        item += f" · {stream['width']} × {stream['height']}"
                    fps = stream.get("avg_frame_rate") or stream.get("r_frame_rate")
                    if fps and fps != "0/0":
                        try:
                            numerator, denominator = fps.split("/", 1)
                            fps_value = float(numerator) / float(denominator)
                            if 0 < fps_value < 1000:
                                item += f" · {fps_value:.2f} fps"
                        except (ValueError, ZeroDivisionError):
                            pass
                    lines.append(item)
                elif kind == "Audio":
                    item = f"Audio: {codec}"
                    if stream.get("sample_rate"):
                        item += f" · {stream['sample_rate']} Hz"
                    if stream.get("channels"):
                        item += f" · {stream['channels']} channel(s)"
                    lines.append(item)
                elif kind == "Subtitle":
                    lines.append(f"Subtitle: {codec}")
            return "\n".join(lines) if lines else "No media streams were reported by FFprobe."
        except subprocess.TimeoutExpired:
            return "FFprobe timed out while reading this file."
        except Exception as error:
            return f"Could not read media metadata: {str(error)[:300]}"

    @staticmethod
    def inspector_collect_report(path_text):
        path = Path(path_text)
        if not path.is_file():
            raise FileNotFoundError("The selected file no longer exists or is not a regular file.")
        stat_result = path.stat()
        mime_type, _encoding = mimetypes.guess_type(str(path), strict=False)
        details = {
            "Name": path.name,
            "File type": media_kind(path).title() if media_kind(path) else (mime_type or "Unknown"),
            "Extension": path.suffix.lower() or "No extension",
            "Size": f"{format_size(stat_result.st_size)} ({stat_result.st_size:,} bytes)",
            "Created": datetime.fromtimestamp(stat_result.st_ctime).strftime("%d %b %Y, %I:%M:%S %p"),
            "Modified": datetime.fromtimestamp(stat_result.st_mtime).strftime("%d %b %Y, %I:%M:%S %p"),
            "MIME type": mime_type or "Unknown",
            "File signature": TickMediaDownloader.inspector_detect_signature(path),
        }
        media_lines = [f"Full path: {path}", f"Parent folder: {path.parent}"]
        if media_kind(path) == "video" or media_kind(path) == "audio":
            media_lines.append(TickMediaDownloader.inspector_ffprobe_details(path))
        elif path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}:
            dimensions = TickMediaDownloader.inspector_image_dimensions(path)
            media_lines.append("Image dimensions: " + (dimensions or "Could not determine dimensions."))
        else:
            media_lines.append("No additional media-specific metadata is available for this file type.")
        return details, "\n\n".join(media_lines)

    def inspector_inspect(self, path=None):
        if path is not None:
            self.file_inspector_current_path = Path(path)
        selected = self.file_inspector_current_path
        if selected is None:
            self.inspector_status.configure(
                text="Choose a file first.", text_color=AMBER
            )
            return
        selected_text = str(selected)
        self.inspector_path_label.configure(text=selected_text)
        self.inspector_status.configure(text="Inspecting file properties…", text_color=AMBER)
        self.inspector_inspect_btn.configure(state="disabled")
        threading.Thread(
            target=self._inspector_inspect_worker, args=(selected_text,), daemon=True
        ).start()

    def _inspector_inspect_worker(self, path_text):
        try:
            details, report = self.inspector_collect_report(path_text)
            self.ui_queue.put(("file_inspector_inspect_done", path_text, details, report, None))
        except Exception as error:
            self.ui_queue.put(("file_inspector_inspect_done", path_text, {}, "", str(error)))

    def inspector_calculate_hash(self):
        selected = self.file_inspector_current_path
        if selected is None or not selected.is_file():
            self.inspector_status.configure(text="Choose an existing file first.", text_color=AMBER)
            return
        if self.file_inspector_hash_busy:
            return
        self.file_inspector_hash_busy = True
        self.inspector_hash_btn.configure(state="disabled", text="Calculating…")
        self.inspector_hash_value.configure(text="Calculating SHA-256 in the background…", text_color=AMBER)
        threading.Thread(
            target=self._inspector_hash_worker, args=(str(selected),), daemon=True
        ).start()

    def _inspector_hash_worker(self, path_text):
        try:
            digest = hashlib.sha256()
            with open(path_text, "rb") as stream:
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
            self.ui_queue.put(("file_inspector_hash_done", path_text, digest.hexdigest(), None))
        except Exception as error:
            self.ui_queue.put(("file_inspector_hash_done", path_text, None, str(error)))

    def inspector_copy_path(self):
        selected = self.file_inspector_current_path
        if selected is None:
            self.inspector_status.configure(text="Choose a file first.", text_color=AMBER)
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(str(selected))
            self.inspector_status.configure(text="File path copied to clipboard.", text_color=GREEN)
        except Exception as error:
            self.inspector_status.configure(text=f"Could not copy path: {str(error)[:140]}", text_color=RED)

    def inspector_show_in_folder(self):
        selected = self.file_inspector_current_path
        if selected is None or not selected.exists():
            self.inspector_status.configure(text="Choose an existing file first.", text_color=AMBER)
            return
        try:
            if os.name == "nt":
                os.startfile(str(selected.parent))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(selected)])
            else:
                subprocess.Popen(["xdg-open", str(selected.parent)])
            self.inspector_status.configure(text="Opened the containing folder.", text_color=GREEN)
        except Exception as error:
            self.inspector_status.configure(text=f"Could not open folder: {str(error)[:140]}", text_color=RED)

    def fm_inspect_selected(self):
        selected = getattr(self, "fm_selection", [])
        if not selected:
            self.fm_say("Select a file to inspect first.", AMBER)
            return
        target = Path(selected[0])
        if not target.is_file():
            self.fm_say("File Inspector works with files, not folders.", AMBER)
            return
        self.file_inspector_current_path = target
        self.show_page("inspector")
        self.inspector_inspect(target)

    # ---------- Batch Processing (Phase 7) ----------

    def build_batch_processing(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Batch Processing", font=F(34, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 2))
        ctk.CTkLabel(
            frame,
            text="Add multiple media links at once. Media Manager validates them and sends them to your normal download queue.",
            font=F(14), text_color=MUTED
        ).pack(anchor="w", pady=(0, 18))

        input_panel = self.panel(frame)
        heading = ctk.CTkFrame(input_panel, fg_color="transparent")
        heading.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(heading, text="MEDIA URLS", font=F(12, "bold"),
                     text_color=GREEN).pack(side="left")
        ctk.CTkLabel(heading, text="One link per line", font=F(11),
                     text_color=MUTED).pack(side="right")

        self.batch_input = ctk.CTkTextbox(
            input_panel, height=205, corner_radius=10, border_width=1,
            border_color=LINE, fg_color=INPUT, text_color=TEXT,
            font=F(13), wrap="word"
        )
        self.batch_input.pack(fill="x", expand=False)
        self.batch_input.insert(
            "1.0",
            "https://www.youtube.com/watch?v=...\nhttps://youtu.be/...\n"
        )
        self.batch_input.configure(text_color=MUTED)
        self.batch_placeholder = True
        self.batch_input.bind("<FocusIn>", self.batch_clear_placeholder)
        self.batch_input.bind("<KeyRelease>", self.batch_mark_dirty)
        self.batch_input.bind("<<Paste>>", self.batch_mark_dirty)
        self.batch_input.bind("<<Cut>>", self.batch_mark_dirty)

        controls = ctk.CTkFrame(input_panel, fg_color="transparent")
        controls.pack(fill="x", pady=(12, 0))
        ctk.CTkButton(
            controls, text="Validate links", height=40, width=140,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(13, "bold"), command=self.batch_validate
        ).pack(side="left")
        ctk.CTkButton(
            controls, text="Paste clipboard", height=40, width=135,
            fg_color=CYAN_DIM, hover_color=CYAN_HOVER, text_color=TEXT,
            font=F(12, "bold"), command=self.batch_paste_clipboard
        ).pack(side="left", padx=(8, 0))
        ctk.CTkButton(
            controls, text="Clear", height=40, width=90,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=SURFACE, text_color=TEXT, font=F(12, "bold"),
            command=self.batch_clear
        ).pack(side="left", padx=(8, 0))

        results_panel = self.panel(frame)
        summary = ctk.CTkFrame(results_panel, fg_color="transparent")
        summary.pack(fill="x")
        ctk.CTkLabel(summary, text="VALIDATION SUMMARY", font=F(12, "bold"),
                     text_color=GREEN).pack(side="left")
        self.batch_summary = ctk.CTkLabel(
            summary, text="No links checked yet", font=F(12), text_color=MUTED
        )
        self.batch_summary.pack(side="right")
        self.batch_preview = ctk.CTkScrollableFrame(
            results_panel, height=190, fg_color=INPUT,
            corner_radius=10, border_width=1, border_color=LINE
        )
        self.batch_preview.pack(fill="both", expand=True, pady=(12, 12))
        self.batch_preview_empty = ctk.CTkLabel(
            self.batch_preview,
            text="Your validated links will appear here.",
            font=F(13), text_color=MUTED
        )
        self.batch_preview_empty.pack(pady=30)

        actions = ctk.CTkFrame(results_panel, fg_color="transparent")
        actions.pack(fill="x")
        ctk.CTkButton(
            actions, text="Add valid links to queue", height=46,
            fg_color=CYAN_DIM, hover_color=CYAN_HOVER, text_color=TEXT,
            font=F(13, "bold"), command=self.batch_add_to_queue
        ).pack(side="left", fill="x", expand=True)
        ctk.CTkButton(
            actions, text="Add & start queue", height=46, width=175,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(13, "bold"), command=lambda: self.batch_add_to_queue(start=True)
        ).pack(side="left", padx=(10, 0))

        self.batch_status = ctk.CTkLabel(
            frame,
            text="Downloads are added to the existing queue and run one at a time.",
            font=F(12), text_color=MUTED, anchor="w"
        )
        self.batch_status.pack(fill="x", padx=4, pady=(0, 8))
        self.batch_valid_urls = []
        self.batch_invalid_count = 0
        self.batch_duplicate_count = 0
        self.batch_last_checked = False
        return frame

    def batch_clear_placeholder(self, _event=None):
        if getattr(self, "batch_placeholder", False):
            self.batch_input.delete("1.0", "end")
            self.batch_input.configure(text_color=TEXT)
            self.batch_placeholder = False
            self.batch_last_checked = False

    def batch_mark_dirty(self, _event=None):
        if getattr(self, "batch_placeholder", False):
            return
        self.batch_last_checked = False
        if hasattr(self, "batch_status"):
            self.batch_status.configure(
                text="List changed. Validate links again before adding them to the queue.",
                text_color=MUTED
            )

    def batch_paste_clipboard(self):
        try:
            clip = self.clipboard_get()
        except Exception:
            self.batch_status.configure(
                text="Clipboard is empty or unavailable.", text_color=AMBER
            )
            return
        self.batch_clear_placeholder()
        self.batch_input.delete("1.0", "end")
        self.batch_input.insert("1.0", clip)
        self.batch_input.configure(text_color=TEXT)
        self.batch_last_checked = False
        self.batch_status.configure(
            text="Clipboard text pasted. Press Validate links to review it.",
            text_color=MUTED
        )

    def batch_clear(self):
        self.batch_input.delete("1.0", "end")
        self.batch_placeholder = False
        self.batch_input.configure(text_color=TEXT)
        self.batch_valid_urls = []
        self.batch_invalid_count = 0
        self.batch_duplicate_count = 0
        self.batch_last_checked = False
        self.batch_summary.configure(text="No links checked yet", text_color=MUTED)
        for child in self.batch_preview.winfo_children():
            child.destroy()
        ctk.CTkLabel(
            self.batch_preview, text="Your validated links will appear here.",
            font=F(13), text_color=MUTED
        ).pack(pady=30)
        self.batch_status.configure(text="Batch list cleared.", text_color=MUTED)

    def batch_validate(self):
        raw_text = self.batch_input.get("1.0", "end-1c")
        if getattr(self, "batch_placeholder", False):
            raw_text = ""
        found = []
        invalid = 0
        duplicates = 0
        seen = set()
        for line in raw_text.splitlines():
            line = line.strip()
            if not line:
                continue
            matches = re.findall(r"https?://[^\s<>\"']+", line, flags=re.IGNORECASE)
            if not matches:
                invalid += 1
                continue
            line_had_valid = False
            for candidate in matches:
                url = candidate.rstrip(".,;:!?)]}>")
                if not valid_url(url):
                    continue
                line_had_valid = True
                key = url.casefold()
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                found.append(url)
            if not line_had_valid:
                invalid += 1

        self.batch_valid_urls = found
        self.batch_invalid_count = invalid
        self.batch_duplicate_count = duplicates
        self.batch_last_checked = True
        self.batch_render_preview()
        self.batch_summary.configure(
            text=f"{len(found)} valid  ·  {invalid} invalid  ·  {duplicates} duplicates",
            text_color=GREEN if found else AMBER
        )
        self.batch_status.configure(
            text=("Links checked. Review the list, then add the valid links to your queue."
                  if found else "No valid links found. Check the URLs and try again."),
            text_color=GREEN if found else AMBER
        )

    def batch_render_preview(self):
        for child in self.batch_preview.winfo_children():
            child.destroy()
        if not self.batch_valid_urls:
            ctk.CTkLabel(
                self.batch_preview, text="No valid links to preview.",
                font=F(13), text_color=MUTED
            ).pack(pady=30)
            return
        for index, url in enumerate(self.batch_valid_urls, start=1):
            row = ctk.CTkFrame(self.batch_preview, fg_color=SURFACE, corner_radius=8)
            row.pack(fill="x", padx=5, pady=3)
            ctk.CTkLabel(
                row, text=f"{index:02d}", width=34, font=F(11, "bold"),
                text_color=GREEN
            ).pack(side="left", padx=(9, 4), pady=9)
            ctk.CTkLabel(
                row, text=short_name(url, 115), font=F(11), text_color=TEXT,
                anchor="w"
            ).pack(side="left", fill="x", expand=True, padx=(0, 10), pady=9)

    def batch_add_to_queue(self, start=False):
        if not getattr(self, "batch_last_checked", False):
            self.batch_validate()
        urls = list(self.batch_valid_urls)
        if not urls:
            self.batch_status.configure(
                text="There are no valid links to add. Validate your list first.",
                text_color=AMBER
            )
            return
        existing = {
            str(job.get("url", "")).casefold()
            for job in self.download_queue
        }
        added = 0
        already_queued = 0
        current_format = self.format_switch.get()
        current_quality = self.quality_menu.get()
        current_folder = str(self.save_dir)
        for url in urls:
            key = url.casefold()
            if key in existing:
                already_queued += 1
                continue
            self.download_queue.append({
                "url": url,
                "format": current_format,
                "quality": current_quality,
                "folder": current_folder,
            })
            existing.add(key)
            added += 1
        self.refresh_download_queue()
        self.batch_status.configure(
            text=f"Added {added} link(s) to the queue. {already_queued} were already queued.",
            text_color=GREEN if added else AMBER
        )
        self.show_task_notification(
            "Batch added to queue",
            f"{added} link(s) added; {already_queued} duplicate(s) skipped."
        )
        if start and added:
            self.show_page("downloads")
            if not self.downloading:
                self.after(200, self.start_next_queued_download)
            else:
                self.show_task_notification(
                    "Batch queued", "The current download will finish before the batch starts."
                )

    # ---------- Smart Clipboard (Phase 6) ----------

    def build_smart_clipboard(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Smart Clipboard", font=F(34, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 2))
        ctk.CTkLabel(
            frame, text="Detect copied media links and choose what to do with them.",
            font=F(14), text_color=MUTED
        ).pack(anchor="w", pady=(0, 18))

        top = ctk.CTkFrame(frame, fg_color=SURFACE, corner_radius=16,
                           border_width=1, border_color=LINE)
        top.pack(fill="x", pady=(0, 14))
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(16, 8))
        self.clipboard_toggle_btn = ctk.CTkButton(
            row, text="Start monitoring", width=170, height=40,
            fg_color=GREEN, hover_color=CYAN_HOVER, text_color=BG,
            command=self.clipboard_toggle_monitoring)
        self.clipboard_toggle_btn.pack(side="left")
        ctk.CTkButton(
            row, text="Pause", width=90, height=40, fg_color="transparent",
            hover_color=INPUT, border_width=1, border_color=LINE,
            text_color=TEXT, command=self.clipboard_pause_monitoring
        ).pack(side="left", padx=8)
        ctk.CTkButton(
            row, text="Clear list", width=100, height=40, fg_color="transparent",
            hover_color=INPUT, border_width=1, border_color=LINE,
            text_color=TEXT, command=self.clipboard_clear_links
        ).pack(side="right")
        self.clipboard_status = ctk.CTkLabel(
            top, text="Monitoring is OFF. Media Manager will not read your clipboard until you enable it.",
            font=F(12), text_color=AMBER, anchor="w", wraplength=950)
        self.clipboard_status.pack(fill="x", padx=18, pady=(0, 15))

        body = ctk.CTkFrame(frame, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        listing = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=16,
                               border_width=1, border_color=LINE)
        listing.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        head = ctk.CTkFrame(listing, fg_color="transparent")
        head.pack(fill="x", padx=18, pady=(16, 8))
        ctk.CTkLabel(head, text="DETECTED LINKS", font=F(12, "bold"),
                     text_color=GREEN).pack(side="left")
        self.clipboard_count = ctk.CTkLabel(head, text="0 links",
                                            font=F(11), text_color=MUTED)
        self.clipboard_count.pack(side="right")
        self.clipboard_list = ctk.CTkScrollableFrame(
            listing, fg_color="transparent", corner_radius=10)
        self.clipboard_list.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.clipboard_empty = ctk.CTkLabel(
            self.clipboard_list, text="No links detected yet\n\nCopy a media link while monitoring is ON.",
            font=F(14), text_color=MUTED, justify="center")
        self.clipboard_empty.pack(expand=True, pady=55)

        actions = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=16,
                               border_width=1, border_color=LINE)
        actions.grid(row=0, column=1, sticky="nsew")
        ctk.CTkLabel(actions, text="LINK ACTIONS", font=F(12, "bold"),
                     text_color=GREEN).pack(anchor="w", padx=16, pady=(18, 12))
        self.clipboard_selected_label = ctk.CTkLabel(
            actions, text="No link selected", font=F(12), text_color=MUTED,
            wraplength=220, justify="left", anchor="w")
        self.clipboard_selected_label.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkButton(
            actions, text="Copy selected link", height=38, fg_color=GREEN,
            hover_color=CYAN_HOVER, text_color=BG,
            command=self.clipboard_copy_selected
        ).pack(fill="x", padx=14, pady=5)
        ctk.CTkButton(
            actions, text="Send to Downloads", height=38, fg_color=GREEN,
            hover_color=CYAN_HOVER, text_color=BG,
            command=self.clipboard_send_to_downloads
        ).pack(fill="x", padx=14, pady=5)
        ctk.CTkLabel(
            actions, text="Privacy\n\nMonitoring starts only when you press Start.\n\nTICK only records supported web/media URLs.\n\nNo link is downloaded automatically.",
            font=F(11), text_color=MUTED, justify="left", wraplength=220
        ).pack(anchor="w", padx=16, pady=(22, 12))
        self.clipboard_render_links()
        return frame

    def clipboard_extract_url(self, text_value):
        if not isinstance(text_value, str):
            return None
        match = re.search(r"https?://[^\s<>\"']+", text_value.strip())
        if not match:
            return None
        url = match.group(0).rstrip(".,);]}")
        try:
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                return None
            host = parsed.hostname.lower()
            supported = ("youtube.com", "youtu.be", "vimeo.com", "tiktok.com",
                         "instagram.com", "facebook.com", "fb.watch", "x.com",
                         "twitter.com", "twitch.tv", "dailymotion.com",
                         "soundcloud.com", "reddit.com")
            media_exts = (".mp4", ".m4v", ".mkv", ".mov", ".webm",
                          ".mp3", ".m4a", ".wav", ".flac", ".ogg")
            is_supported = any(host == d or host.endswith("." + d) for d in supported)
            is_direct_media = Path(parsed.path.lower()).suffix in media_exts
            return url if (is_supported or is_direct_media) else None
        except Exception:
            return None

    def clipboard_toggle_monitoring(self):
        self.clipboard_monitoring = not self.clipboard_monitoring
        if self.clipboard_monitoring:
            self.clipboard_last_text = ""
            self.clipboard_toggle_btn.configure(text="Stop monitoring")
            self.clipboard_status.configure(
                text="Monitoring is ON. Copy a supported media link to detect it.",
                text_color=GREEN)
        else:
            self.clipboard_toggle_btn.configure(text="Start monitoring")
            self.clipboard_status.configure(
                text="Monitoring is OFF. Your clipboard is no longer being checked.",
                text_color=AMBER)

    def clipboard_pause_monitoring(self):
        self.clipboard_monitoring = False
        self.clipboard_toggle_btn.configure(text="Start monitoring")
        self.clipboard_status.configure(
            text="Monitoring paused. Press Start monitoring when you want to resume.",
            text_color=AMBER)

    def clipboard_poll(self):
        if getattr(self, "clipboard_monitoring", False):
            try:
                current = self.clipboard_get().strip()
                if current and current != self.clipboard_last_text:
                    self.clipboard_last_text = current
                    url = self.clipboard_extract_url(current)
                    if url and url not in self.clipboard_seen:
                        self.clipboard_seen.add(url)
                        self.clipboard_links.insert(0, url)
                        self.clipboard_links = self.clipboard_links[:50]
                        self.clipboard_render_links()
                        self.clipboard_status.configure(
                            text="New media link detected. Select it to choose an action.",
                            text_color=GREEN)
                        self.show_task_notification("Media link detected", url[:85])
            except Exception:
                # Clipboard can be temporarily unavailable when another app owns it.
                pass
        if self.winfo_exists():
            self.after(900, self.clipboard_poll)

    def clipboard_render_links(self):
        if not hasattr(self, "clipboard_list"):
            return
        for child in self.clipboard_list.winfo_children():
            child.destroy()
        self.clipboard_count.configure(text=f"{len(self.clipboard_links)} links")
        if not self.clipboard_links:
            ctk.CTkLabel(
                self.clipboard_list,
                text="No links detected yet\n\nCopy a media link while monitoring is ON.",
                font=F(14), text_color=MUTED, justify="center"
            ).pack(expand=True, pady=55)
            return
        for url in self.clipboard_links:
            selected = (url == self.clipboard_selected_url)
            btn = ctk.CTkButton(
                self.clipboard_list, text=url, anchor="w", height=42,
                fg_color=CYAN_DIM if selected else "transparent",
                hover_color=INPUT, text_color=TEXT, border_width=1,
                border_color=LINE, font=F(11),
                command=lambda value=url: self.clipboard_select_link(value))
            btn.pack(fill="x", padx=4, pady=4)

    def clipboard_select_link(self, url):
        self.clipboard_selected_url = url
        self.clipboard_selected_label.configure(text=url)
        self.clipboard_render_links()

    def clipboard_copy_selected(self):
        url = self.clipboard_selected_url
        if not url:
            self.clipboard_status.configure(text="Select a link first.", text_color=AMBER)
            return
        self.clipboard_clear()
        self.clipboard_append(url)
        self.clipboard_status.configure(text="Selected link copied to clipboard.",
                                         text_color=GREEN)

    def clipboard_send_to_downloads(self):
        url = self.clipboard_selected_url
        if not url:
            self.clipboard_status.configure(text="Select a link first.", text_color=AMBER)
            return
        self.url_entry.delete(0, "end")
        self.url_entry.insert(0, url)
        self.show_page("downloads")
        self.show_task_notification("Link sent to Downloads", "Review it and start the download when ready.")

    def clipboard_clear_links(self):
        self.clipboard_links.clear()
        self.clipboard_seen.clear()
        self.clipboard_selected_url = None
        self.clipboard_selected_label.configure(text="No link selected")
        self.clipboard_render_links()
        self.clipboard_status.configure(text="Detected-link list cleared.", text_color=MUTED)

    # ---------- built-in media player (Phase 5) ----------

    def build_media_player(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Media Player", font=F(34, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 2))
        ctk.CTkLabel(frame,
                     text="Play local video and audio files inside Media Manager using the optional VLC engine.",
                     font=F(14), text_color=MUTED).pack(anchor="w", pady=(0, 20))

        body = ctk.CTkFrame(frame, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=16,
                            border_width=1, border_color=LINE)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.player_surface = ctk.CTkFrame(left, fg_color="#050505",
                                           corner_radius=12, height=430)
        self.player_surface.pack(fill="both", expand=True, padx=16, pady=(16, 10))
        self.player_surface.pack_propagate(False)
        self.player_controls_overlay = None
        self.player_dots_overlay = None
        self.player_seekbar_overlay = None
        self.player_seekbar_canvas = None
        self.player_seekbar_dragging = False
        self.player_seekbar_after = None
        self.player_overlay_anchor = self.player_surface
        self.player_surface.bind(
            "<Configure>",
            lambda _event: self.player_position_seekbar(),
            add="+")
        self.player_placeholder = ctk.CTkLabel(
            self.player_surface, text="MEDIA MANAGER PLAYER\n\nOpen a video or audio file",
            font=F(20, "bold"), text_color=MUTED, justify="center")
        self.player_placeholder.place(relx=0.5, rely=0.5, anchor="center")

        self.player_title = ctk.CTkLabel(left, text="No media selected",
                                         font=F(14, "bold"), text_color=TEXT, anchor="w")
        self.player_title.pack(fill="x", padx=18, pady=(2, 8))

        controls = ctk.CTkFrame(left, fg_color="transparent")
        controls.pack(fill="x", padx=16, pady=(0, 10))
        ctk.CTkButton(controls, text="Open media", width=120, height=38,
                      fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
                      command=self.player_open_file).pack(side="left", padx=(0, 8))
        ctk.CTkButton(controls, text="Play latest download", width=155, height=38,
                      fg_color=CYAN_DIM, hover_color=CYAN_HOVER, text_color=TEXT,
                      command=self.player_open_latest_download).pack(side="left", padx=4)
        ctk.CTkButton(controls, text="Fullscreen", width=100, height=38,
                      fg_color="transparent", hover_color=INPUT, border_width=1,
                      border_color=LINE, text_color=TEXT,
                      command=self.player_toggle_fullscreen).pack(side="left", padx=4)
        self.player_play_btn = ctk.CTkButton(
            controls, text="Play", width=90, height=38, fg_color=CYAN_DIM,
            hover_color=CYAN_HOVER, text_color=TEXT, command=self.player_toggle)
        self.player_play_btn.pack(side="left", padx=4)
        ctk.CTkButton(controls, text="Stop", width=80, height=38,
                      fg_color="transparent", hover_color=INPUT, border_width=1,
                      border_color=LINE, text_color=TEXT,
                      command=self.player_stop).pack(side="left", padx=4)

        self.player_status = ctk.CTkLabel(
            left, text="Install VLC + python-vlc to enable playback.",
            font=F(11), text_color=AMBER, anchor="w")
        self.player_status.pack(fill="x", padx=18, pady=(0, 14))
        self.after(250, self.player_create_seekbar)

        right = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=16,
                             border_width=1, border_color=LINE)
        right.grid(row=0, column=1, sticky="nsew")
        ctk.CTkLabel(right, text="SUPPORTED MEDIA", font=F(12, "bold"),
                     text_color=CYAN).pack(anchor="w", padx=16, pady=(18, 10))
        ctk.CTkLabel(
            right, text="VIDEO\nMP4 · MKV · MOV · AVI · WEBM\n\n"
                        "AUDIO\nMP3 · WAV · M4A · FLAC · OGG · AAC",
            font=F(13), text_color=TEXT, justify="left").pack(anchor="w", padx=16)
        ctk.CTkLabel(
            right, text="Playback needs the VLC desktop app and Python package "
                        "'python-vlc'.", font=F(11), text_color=MUTED,
            wraplength=220, justify="left").pack(anchor="w", padx=16, pady=(24, 8))
        ctk.CTkLabel(right, text="RECENT DOWNLOADS", font=F(12, "bold"),
                     text_color=CYAN).pack(anchor="w", padx=16, pady=(20, 8))
        self.player_recent_list = ctk.CTkScrollableFrame(
            right, fg_color=BOARD, corner_radius=10, height=190)
        self.player_recent_list.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        ctk.CTkButton(
            right, text="Refresh downloads", height=34,
            fg_color=CYAN_DIM, hover_color=CYAN, text_color=TEXT,
            command=self.player_refresh_recent).pack(fill="x", padx=14, pady=(2, 6))
        ctk.CTkButton(
            right, text="Open selected file location", height=36,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=INPUT, text_color=TEXT,
            command=self.player_open_location).pack(fill="x", padx=14, pady=(2, 8))
        self.player_openwith_status = ctk.CTkLabel(
            right, text="Windows File Explorer integration is optional.",
            font=F(10), text_color=MUTED, wraplength=220, justify="left")
        self.player_openwith_status.pack(anchor="w", padx=16, pady=(4, 2))
        ctk.CTkButton(
            right, text="Add 'Open with MEDIA MANAGER' to Windows", height=34,
            fg_color=CYAN_DIM, hover_color=CYAN, text_color=TEXT,
            command=self.player_register_open_with).pack(fill="x", padx=14, pady=(4, 6))
        ctk.CTkButton(
            right, text="Remove Windows integration", height=32,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=INPUT, text_color=MUTED,
            command=self.player_unregister_open_with).pack(fill="x", padx=14, pady=(0, 12))
        self.player_refresh_recent()
        return frame

    def player_refresh_recent(self):
        """List recent local media in the player's built-in library."""
        if not hasattr(self, "player_recent_list"):
            return
        for child in self.player_recent_list.winfo_children():
            child.destroy()
        candidates = []
        roots = [getattr(self, "save_dir", None), Path.home() / "Downloads"]
        seen = set()
        for root in roots:
            if not root or not Path(root).is_dir():
                continue
            try:
                for item in Path(root).iterdir():
                    if item.is_file() and media_kind(item):
                        key = str(item.resolve()).lower()
                        if key not in seen:
                            seen.add(key)
                            candidates.append(item)
            except OSError:
                continue
        candidates.sort(key=lambda item: item.stat().st_mtime if item.exists() else 0, reverse=True)
        if not candidates:
            ctk.CTkLabel(self.player_recent_list, text="Your downloaded media will appear here.",
                         text_color=MUTED, font=F(11)).pack(anchor="w", padx=8, pady=10)
            return
        for item in candidates[:30]:
            ctk.CTkButton(
                self.player_recent_list, text=f"▶  {item.name[:34]}", anchor="w",
                height=32, fg_color="transparent", hover_color="#173B29",
                text_color=TEXT, font=F(11),
                command=lambda path=item: self.player_select_path(path)
            ).pack(fill="x", padx=3, pady=2)

    def player_register_open_with(self):
        try:
            count = register_windows_media_open_with()
            self.player_openwith_status.configure(
                text=f"Added MEDIA MANAGER to Open with for {count} media extensions. Right-click a media file in Explorer.",
                text_color=GREEN)
            self.show_task_notification("Windows integration enabled", "MEDIA MANAGER is available in Open with.")
        except Exception as error:
            self.player_openwith_status.configure(text=str(error)[:180], text_color=RED)

    def player_unregister_open_with(self):
        try:
            unregister_windows_media_open_with()
            self.player_openwith_status.configure(text="MEDIA MANAGER Open with registration removed.", text_color=GREEN)
        except Exception as error:
            self.player_openwith_status.configure(text=str(error)[:180], text_color=RED)

    def player_open_latest_download(self):
        path = getattr(self, "last_download_path", None)
        if not path or not Path(path).is_file():
            self.player_status.configure(text="No recent download is available yet.", text_color=AMBER)
            return
        self.player_select_path(path)

    def _player_get_overlay_anchor(self):
        """Return the video widget currently displaying the media."""
        fullscreen_host = getattr(self, "player_fullscreen_host", None)
        if fullscreen_host is not None:
            try:
                if fullscreen_host.winfo_exists():
                    return fullscreen_host
            except Exception:
                pass
        return getattr(self, "player_surface", None)

    def _player_format_time(self, milliseconds):
        milliseconds = max(0, int(milliseconds or 0))
        total_seconds = milliseconds // 1000
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"

    def player_create_seekbar(self):
        """Create a YouTube-style red playback timeline over the video."""
        anchor = self._player_get_overlay_anchor()
        if anchor is None:
            return
        # Stop any refresh loop already running, so only one loop updates the bar.
        pending = getattr(self, "player_seekbar_after", None)
        if pending is not None:
            try:
                self.after_cancel(pending)
            except Exception:
                pass
            self.player_seekbar_after = None
        self.player_seekbar_ids = None
        self._player_seekbar_geometry = None
        try:
            old = getattr(self, "player_seekbar_overlay", None)
            if old is not None and old.winfo_exists():
                old.destroy()

            overlay = tk.Toplevel(self)
            overlay.withdraw()  # stay hidden until a video is loaded and the page is open
            self._player_seekbar_shown = False
            overlay.overrideredirect(True)
            overlay.attributes("-topmost", True)
            overlay.configure(bg="#171717")
            overlay.geometry("700x48")
            self.player_seekbar_overlay = overlay

            strip = tk.Frame(overlay, bg="#171717")
            strip.pack(fill="both", expand=True, padx=12, pady=5)

            self.player_seekbar_current = tk.Label(
                strip, text="0:00", bg="#171717", fg="#FFFFFF",
                font=("Segoe UI", 8), width=5, anchor="w")
            self.player_seekbar_current.pack(side="left", padx=(0, 7))

            self.player_seekbar_canvas = tk.Canvas(
                strip, bg="#171717", height=24, highlightthickness=0,
                bd=0, cursor="hand2")
            self.player_seekbar_canvas.pack(side="left", fill="x", expand=True)
            self.player_seekbar_total = tk.Label(
                strip, text="0:00", bg="#171717", fg="#FFFFFF",
                font=("Segoe UI", 8), width=5, anchor="e")
            self.player_seekbar_total.pack(side="left", padx=(7, 0))

            self.player_seekbar_canvas.bind(
                "<Configure>", lambda _event: self.player_draw_seekbar())
            self.player_seekbar_canvas.bind(
                "<Button-1>", self.player_seekbar_click)
            self.player_seekbar_canvas.bind(
                "<B1-Motion>", self.player_seekbar_drag)
            self.player_seekbar_canvas.bind(
                "<ButtonRelease-1>", self.player_seekbar_release)

            self.player_position_seekbar()
            self.player_seekbar_tick()
        except Exception as error:
            try:
                self.player_status.configure(
                    text=f"Could not create playback timeline: {str(error)[:120]}",
                    text_color=RED)
            except Exception:
                pass

    def _player_seekbar_should_show(self, anchor):
        if getattr(self, "_active_page", None) != "player":
            return False
        media = getattr(self, "player_media_path", None)
        if media is None or not Path(media).is_file():
            return False
        try:
            return (anchor.winfo_ismapped()
                    and anchor.winfo_width() >= 200
                    and anchor.winfo_height() >= 120)
        except Exception:
            return False

    def player_position_seekbar(self):
        """Pin the timeline to the bottom edge of whichever video surface is active."""
        overlay = getattr(self, "player_seekbar_overlay", None)
        anchor = self._player_get_overlay_anchor()
        if overlay is None or anchor is None:
            return
        try:
            if not overlay.winfo_exists() or not anchor.winfo_exists():
                return
            if not self._player_seekbar_should_show(anchor):
                if getattr(self, "_player_seekbar_shown", False):
                    overlay.withdraw()
                    self._player_seekbar_shown = False
                return
            anchor.update_idletasks()
            width = max(320, anchor.winfo_width() - 24)
            height = 48
            x = anchor.winfo_rootx() + 12
            y = anchor.winfo_rooty() + max(0, anchor.winfo_height() - height - 8)
            geometry = f"{width}x{height}+{x}+{y}"
            if geometry != getattr(self, "_player_seekbar_geometry", None):
                overlay.geometry(geometry)
                self._player_seekbar_geometry = geometry
                overlay.lift()
            if not getattr(self, "_player_seekbar_shown", False):
                overlay.deiconify()
                self._player_seekbar_shown = True
        except Exception:
            pass

    def player_draw_seekbar(self, ratio=None):
        """Update the timeline in place. ratio=None reads VLC's current position."""
        canvas = getattr(self, "player_seekbar_canvas", None)
        if canvas is None:
            return
        try:
            if not canvas.winfo_exists():
                return
            width = max(1, canvas.winfo_width())
            height = max(1, canvas.winfo_height())
            y = height / 2
            if ratio is None:
                player = getattr(self, "vlc_player", None)
                duration = current = 0
                if player is not None:
                    try:
                        duration = max(0, player.get_length())
                        current = max(0, player.get_time())
                    except Exception:
                        pass
                ratio = min(1.0, current / duration) if duration > 0 else 0.0
            ratio = max(0.0, min(1.0, ratio))
            progress_x = 2 + (width - 4) * ratio

            ids = getattr(self, "player_seekbar_ids", None)
            if ids is None or ids.get("canvas") is not canvas:
                canvas.delete("all")
                ids = {
                    "canvas": canvas,
                    "track": canvas.create_line(0, 0, 0, 0, fill="#777777", width=4,
                                                capstyle=tk.ROUND),
                    "played": canvas.create_line(0, 0, 0, 0, fill="", width=4,
                                                 capstyle=tk.ROUND),
                    "knob": canvas.create_oval(0, 0, 0, 0, fill="#FF0033",
                                               outline="#FF0033"),
                }
                self.player_seekbar_ids = ids
            canvas.coords(ids["track"], 2, y, width - 2, y)
            canvas.coords(ids["played"], 2, y, progress_x, y)
            canvas.itemconfigure(ids["played"], fill="#FF0033" if ratio > 0 else "")
            canvas.coords(ids["knob"], progress_x - 6, y - 6, progress_x + 6, y + 6)
        except Exception:
            pass

    def _player_canvas_ratio(self, x):
        canvas = getattr(self, "player_seekbar_canvas", None)
        width = max(1, canvas.winfo_width()) if canvas is not None else 1
        return max(0.0, min(1.0, float(x) / width))

    def _player_seek_to_ratio(self, ratio):
        player = getattr(self, "vlc_player", None)
        if player is None:
            return
        try:
            duration = player.get_length()
            if duration <= 0:
                return
            player.set_time(int(duration * ratio))
            self._player_seek_last = time.monotonic()
        except Exception:
            pass

    def _player_scrub_to(self, x, force=False):
        ratio = self._player_canvas_ratio(x)
        # Put the playhead under the pointer now, instead of waiting for VLC's clock.
        self.player_draw_seekbar(ratio)
        # While dragging, seek at most about 8 times a second so VLC is not flooded.
        now = time.monotonic()
        if force or now - getattr(self, "_player_seek_last", 0.0) >= 0.12:
            self._player_seek_to_ratio(ratio)

    def player_seekbar_click(self, event):
        self.player_seekbar_dragging = True
        self._player_scrub_to(event.x, force=True)

    def player_seekbar_drag(self, event):
        if getattr(self, "player_seekbar_dragging", False):
            self._player_scrub_to(event.x)

    def player_seekbar_release(self, event):
        if getattr(self, "player_seekbar_dragging", False):
            self._player_scrub_to(event.x, force=True)
        self.player_seekbar_dragging = False

    def player_seekbar_tick(self):
        """Refresh the red playhead and elapsed/total time labels."""
        try:
            overlay = getattr(self, "player_seekbar_overlay", None)
            if overlay is None or not overlay.winfo_exists():
                return
            player = getattr(self, "vlc_player", None)
            current = duration = 0
            if player is not None:
                try:
                    current = max(0, player.get_time())
                    duration = max(0, player.get_length())
                except Exception:
                    pass
            if not getattr(self, "player_seekbar_dragging", False):
                self.player_seekbar_current.configure(
                    text=self._player_format_time(current))
                self.player_draw_seekbar()
            self.player_seekbar_total.configure(
                text=self._player_format_time(duration))
            self.player_position_seekbar()
            self.player_seekbar_after = self.after(250, self.player_seekbar_tick)
        except Exception:
            self.player_seekbar_after = None

    def player_mute_toggle(self):
        player = getattr(self, "vlc_player", None)
        if player is None:
            return
        try:
            player.audio_toggle_mute()
        except Exception:
            pass

    def player_overlay_settings(self):
        """Show a small settings popup for volume and playback options."""
        popup = tk.Toplevel(self)
        popup.title("Playback settings")
        popup.configure(bg="#17191D")
        popup.resizable(False, False)
        popup.attributes("-topmost", True)
        tk.Label(
            popup, text="PLAYBACK SETTINGS", bg="#17191D", fg="#39F58A",
            font=("Segoe UI", 10, "bold")
        ).pack(anchor="w", padx=14, pady=(12, 5))
        tk.Label(
            popup, text="Volume", bg="#17191D", fg="#FFFFFF",
            font=("Segoe UI", 9)
        ).pack(anchor="w", padx=14)
        volume = tk.Scale(
            popup, from_=0, to=100, orient="horizontal",
            command=self.player_set_volume, bg="#17191D",
            fg="#FFFFFF", troughcolor="#39F58A",
            highlightthickness=0, length=220)
        try:
            volume.set(self.vlc_player.audio_get_volume()
                       if self.vlc_player is not None else 80)
        except Exception:
            volume.set(80)
        volume.pack(padx=12, pady=(0, 12))
        popup.update_idletasks()
        anchor = self._player_get_overlay_anchor()
        if anchor is not None:
            popup.geometry(f"+{anchor.winfo_rootx()+20}+{anchor.winfo_rooty()+55}")

    def _player_bind_video_surface(self, widget, resume_playback=True):
        """Bind VLC to a Tk widget, restarting video output after HWND changes."""
        player = getattr(self, "vlc_player", None)
        if player is None:
            raise RuntimeError("Start a media file before changing the video window.")

        widget.update_idletasks()
        widget.update()
        saved_time = -1
        was_playing = False
        try:
            saved_time = player.get_time()
            was_playing = bool(player.is_playing())
        except Exception:
            pass

        # VLC on Windows may keep rendering to the old HWND until playback
        # is restarted. Stop first, change the native handle, then play again.
        try:
            player.stop()
        except Exception:
            pass

        if os.name == "nt":
            player.set_hwnd(widget.winfo_id())
        elif sys.platform == "darwin":
            player.set_nsobject(widget.winfo_id())
        else:
            player.set_xwindow(widget.winfo_id())

        if resume_playback:
            result = player.play()
            if result == -1:
                raise RuntimeError("VLC could not restart video in the new window.")
            if saved_time > 0:
                self.after(700, lambda p=player, t=saved_time:
                           p.set_time(t) if p and t > 0 else None)

        return was_playing

    def player_toggle_fullscreen(self):
        """Show the VLC video in a borderless full-screen native window."""
        player = getattr(self, "vlc_player", None)
        if player is None:
            self.player_status.configure(
                text="Open a video and press Play before using fullscreen.",
                text_color=AMBER)
            return

        if getattr(self, "player_fullscreen_window", None) is not None:
            self.player_exit_fullscreen()
            return

        try:
            window = tk.Toplevel(self)
            window.configure(bg="#000000")
            window.title("MEDIA MANAGER Player")
            window.overrideredirect(True)
            window.attributes("-topmost", True)
            screen_width = window.winfo_screenwidth()
            screen_height = window.winfo_screenheight()
            window.geometry(f"{screen_width}x{screen_height}+0+0")

            video_host = tk.Frame(
                window, bg="#000000", bd=0, highlightthickness=0)
            video_host.pack(fill="both", expand=True)

            self.player_fullscreen_window = window
            self.player_fullscreen_host = video_host
            window.bind("<Escape>", lambda _event: self.player_exit_fullscreen())
            video_host.bind("<Escape>", lambda _event: self.player_exit_fullscreen())
            window.protocol("WM_DELETE_WINDOW", self.player_exit_fullscreen)

            window.update_idletasks()
            window.update()
            video_host.update_idletasks()
            video_host.update()

            # Critical: restart VLC after changing the HWND. Merely calling
            # set_hwnd() while VLC is already playing can leave a black window.
            self._player_bind_video_surface(video_host, resume_playback=True)
            self.player_position_seekbar()

            window.focus_force()
            video_host.focus_set()
            self.player_status.configure(
                text="Fullscreen · Press Esc to return to Media Manager.",
                text_color=GREEN)

        except Exception as error:
            self.player_fullscreen_window = None
            self.player_fullscreen_host = None
            try:
                if 'window' in locals() and window.winfo_exists():
                    window.destroy()
            except Exception:
                pass
            self.player_status.configure(
                text=f"Fullscreen unavailable: {str(error)[:150]}",
                text_color=RED)

    def player_exit_fullscreen(self):
        """Return VLC output to the embedded player and resume at the same time."""
        window = getattr(self, "player_fullscreen_window", None)
        if window is None:
            return

        try:
            self._player_bind_video_surface(self.player_surface, resume_playback=True)
        except Exception as error:
            if hasattr(self, "player_status"):
                self.player_status.configure(
                    text=f"Could not restore embedded video: {str(error)[:120]}",
                    text_color=RED)

        self.player_fullscreen_window = None
        self.player_fullscreen_host = None
        try:
            if getattr(self, "player_controls_overlay", None) is not None:
                self.player_controls_overlay.destroy()
        except Exception:
            pass
        self.player_controls_overlay = None
        try:
            if getattr(self, "player_seekbar_overlay", None) is not None:
                self.player_seekbar_overlay.destroy()
        except Exception:
            pass
        self.player_seekbar_overlay = None
        self.player_seekbar_canvas = None
        try:
            window.destroy()
        except Exception:
            pass

        self.after(180, self.player_create_seekbar)
        if hasattr(self, "player_status"):
            self.player_status.configure(
                text="Returned to the MEDIA MANAGER Player.",
                text_color=GREEN)

    def player_select_path(self, path):
        path = Path(path)
        if not path.is_file():
            self.player_status.configure(text="The selected media file no longer exists.", text_color=RED)
            return
        self.player_stop()
        try:
            if getattr(self, "vlc_player", None) is not None:
                self.vlc_player.release()
            if getattr(self, "vlc_instance", None) is not None:
                self.vlc_instance.release()
        except Exception:
            pass
        self.vlc_player = None
        self.vlc_instance = None
        self.vlc_media = None
        self.player_media_path = path
        self.player_title.configure(text=path.name)
        self.player_status.configure(text="Media selected. Press Play to start.", text_color=GREEN)

    def player_open_file(self):
        path = filedialog.askopenfilename(
            title="Open media",
            filetypes=[
                ("Media files", "*.mp4 *.mkv *.mov *.avi *.webm *.m4v "
                                "*.mp3 *.wav *.m4a *.flac *.ogg *.opus *.aac"),
                ("All files", "*.*")])
        if not path:
            return
        self.player_select_path(path)

    def player_open_location(self):
        path = getattr(self, "player_media_path", None)
        if path and path.exists():
            try:
                if os.name == "nt":
                    os.startfile(str(path.parent))
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(path.parent)])
                else:
                    subprocess.Popen(["xdg-open", str(path.parent)])
            except Exception as error:
                self.player_status.configure(text=str(error)[:180], text_color=RED)

    def player_set_volume(self, value):
        player = getattr(self, "vlc_player", None)
        if player is not None:
            try:
                player.audio_set_volume(int(float(value)))
            except Exception:
                pass

    def player_toggle(self):
        path = getattr(self, "player_media_path", None)
        if path is None or not path.is_file():
            self.player_status.configure(text="Choose a media file first.", text_color=AMBER)
            return
        try:
            if getattr(self, "vlc_player", None) is None:
                vlc = load_vlc_module()
                self.vlc_instance = vlc.Instance("--quiet", "--no-video-title-show")
                if self.vlc_instance is None:
                    raise RuntimeError(
                        "VLC could not initialize. Check that VLC desktop is installed "
                        "and matches your Python architecture."
                    )
                self.vlc_player = self.vlc_instance.media_player_new()
                self.vlc_media = self.vlc_instance.media_new(str(path))
                self.vlc_player.set_media(self.vlc_media)
                if os.name == "nt":
                    self.player_surface.update_idletasks()
                    self.vlc_player.set_hwnd(self.player_surface.winfo_id())
                elif sys.platform == "darwin":
                    self.vlc_player.set_nsobject(self.player_surface.winfo_id())
                else:
                    self.vlc_player.set_xwindow(self.player_surface.winfo_id())
                self.vlc_player.audio_set_volume(80)
            state = self.vlc_player.get_state()
            if state == 3:
                self.vlc_player.pause()
                self.player_play_btn.configure(text="Play")
                self.player_status.configure(text="Paused", text_color=AMBER)
            else:
                if state in (5, 6, 7):
                    self.vlc_player.stop()
                    self.vlc_media = self.vlc_instance.media_new(str(path))
                    self.vlc_player.set_media(self.vlc_media)
                    if os.name == "nt":
                        self.vlc_player.set_hwnd(self.player_surface.winfo_id())
                    elif sys.platform == "darwin":
                        self.vlc_player.set_nsobject(self.player_surface.winfo_id())
                    else:
                        self.vlc_player.set_xwindow(self.player_surface.winfo_id())
                result = self.vlc_player.play()
                if result == -1:
                    raise RuntimeError(
                        "VLC could not start this file. Try another MP4/MP3 file "
                        "or check that the file is not damaged."
                    )
                self.player_play_btn.configure(text="Pause")
                self.player_status.configure(
                    text="Starting playback… If it stays blank, check VLC installation.",
                    text_color=GREEN)
                if path.suffix.lower() in {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}:
                    self.player_placeholder.place_forget()
        except Exception as error:
            self.player_status.configure(
                text=f"Could not start playback: {str(error)[:150]}", text_color=RED)

    def player_stop(self):
        if getattr(self, "player_fullscreen_window", None) is not None:
            self.player_exit_fullscreen()
        player = getattr(self, "vlc_player", None)
        if player is not None:
            try:
                player.stop()
            except Exception:
                pass
        if hasattr(self, "player_play_btn"):
            self.player_play_btn.configure(text="Play")
        if hasattr(self, "player_placeholder"):
            self.player_placeholder.place(relx=0.5, rely=0.5, anchor="center")

    # ---------- Karaoke Studio ----------
    def build_karaoke(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Karaoke Studio", font=F(36, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 0))
        ctk.CTkLabel(
            frame,
            text="Separate vocals and instruments with the optional Demucs AI engine.",
            font=F(15), text_color=MUTED
        ).pack(anchor="w", pady=(4, 22))

        engine = self.panel(frame)
        ctk.CTkLabel(engine, text="AI ENGINE", font=F(12, "bold"),
                     text_color=MUTED).pack(anchor="w")
        engine_row = ctk.CTkFrame(engine, fg_color="transparent")
        engine_row.pack(fill="x", pady=(8, 0))
        self.karaoke_engine_status = ctk.CTkLabel(
            engine_row, text=self.karaoke_engine_text(), font=F(13),
            text_color=GREEN if self.demucs_available() else AMBER, anchor="w"
        )
        self.karaoke_engine_status.pack(side="left", fill="x", expand=True)
        self.karaoke_install_btn = ctk.CTkButton(
            engine_row, text="Install AI Engine", width=160, height=38,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            command=self.karaoke_install_engine
        )
        self.karaoke_install_btn.pack(side="right")
        ctk.CTkLabel(
            engine,
            text="Demucs installation downloads PyTorch and AI model dependencies and may use several GB.",
            font=F(11), text_color=MUTED, wraplength=800, justify="left"
        ).pack(anchor="w", pady=(8, 0))

        source_card = self.panel(frame)
        ctk.CTkLabel(source_card, text="SOURCE AUDIO", font=F(12, "bold"),
                     text_color=MUTED).pack(anchor="w")
        source_row = ctk.CTkFrame(source_card, fg_color="transparent")
        source_row.pack(fill="x", pady=(10, 0))
        self.karaoke_source_label = ctk.CTkLabel(
            source_row, text="No audio file selected", font=F(14),
            text_color=MUTED, anchor="w"
        )
        self.karaoke_source_label.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(
            source_row, text="Browse audio", width=140, height=40,
            fg_color=CYAN_DIM, hover_color=CYAN, text_color="#FFFFFF",
            command=self.karaoke_choose_source
        ).pack(side="right")
        self.karaoke_source = None

        actions = ctk.CTkFrame(frame, fg_color="transparent")
        actions.pack(fill="x", pady=(16, 0))
        self.karaoke_remove_btn = ctk.CTkButton(
            actions, text="Remove Vocals", height=46, corner_radius=12,
            fg_color=CYAN_DIM, hover_color=CYAN, text_color="#FFFFFF",
            font=F(14, "bold"), command=lambda: self.karaoke_start("instrumental"),
            state="disabled"
        )
        self.karaoke_remove_btn.pack(side="left", padx=(0, 10))
        self.karaoke_extract_btn = ctk.CTkButton(
            actions, text="Extract Vocals", height=46, corner_radius=12,
            fg_color=CYAN_DIM, hover_color=CYAN, text_color="#FFFFFF",
            font=F(14, "bold"), command=lambda: self.karaoke_start("vocals"),
            state="disabled"
        )
        self.karaoke_extract_btn.pack(side="left", padx=(0, 10))
        self.karaoke_both_btn = ctk.CTkButton(
            actions, text="Create Karaoke Tracks", height=46, corner_radius=12,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(14, "bold"), command=lambda: self.karaoke_start("both"),
            state="disabled"
        )
        self.karaoke_both_btn.pack(side="left")

        progress_card = self.panel(frame)
        self.karaoke_status = ctk.CTkLabel(
            progress_card, text="Choose an audio file to get started.",
            font=F(13), text_color=MUTED, anchor="w"
        )
        self.karaoke_status.pack(fill="x")
        self.karaoke_progress = ctk.CTkProgressBar(progress_card, progress_color=CYAN)
        self.karaoke_progress.pack(fill="x", pady=(12, 0))
        self.karaoke_progress.set(0)

        output_card = self.panel(frame)
        ctk.CTkLabel(output_card, text="GENERATED TRACKS", font=F(12, "bold"),
                     text_color=MUTED).pack(anchor="w")
        self.karaoke_outputs = ctk.CTkFrame(output_card, fg_color="transparent")
        self.karaoke_outputs.pack(fill="x", pady=(8, 0))
        self.karaoke_output_paths = {}
        self.karaoke_busy = False
        self.karaoke_job_dir = None
        return frame

    def demucs_available(self):
        # Fast, non-blocking package check; do not launch a subprocess during UI creation.
        try:
            return importlib.util.find_spec("demucs") is not None
        except (ImportError, ValueError):
            return False

    def karaoke_engine_text(self):
        return "Demucs AI engine is installed" if self.demucs_available() else "Demucs AI engine is not installed"

    def karaoke_choose_source(self):
        path = filedialog.askopenfilename(
            parent=self, title="Choose audio file",
            filetypes=[("Audio files", "*.mp3 *.wav *.flac *.m4a *.ogg *.opus *.aac"),
                       ("All files", "*.*")]
        )
        if not path:
            return
        self.karaoke_source = Path(path)
        self.karaoke_source_label.configure(
            text=f"{self.karaoke_source.name}  ·  {format_size(self.karaoke_source.stat().st_size)}",
            text_color=TEXT
        )
        for button in (self.karaoke_remove_btn, self.karaoke_extract_btn, self.karaoke_both_btn):
            button.configure(state="normal")
        self.karaoke_status.configure(text="Ready. Select a separation action.", text_color=GREEN)

    def karaoke_install_engine(self):
        if self.karaoke_busy:
            return
        self.karaoke_busy = True
        self.karaoke_install_btn.configure(state="disabled", text="Installing...")
        self.karaoke_status.configure(
            text="Installing Demucs and its dependencies. This can take a while...",
            text_color=CYAN
        )
        threading.Thread(target=self._karaoke_install_worker, daemon=True).start()

    def _karaoke_install_worker(self):
        try:
            process = subprocess.Popen(
                [sys.executable, "-m", "pip", "install", "--upgrade", "demucs"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            tail = []
            for line in process.stdout:
                line = line.strip()
                if line:
                    tail.append(line)
                    del tail[:-8]
                    self.ui_queue.put(("karaoke_status", "Installing AI engine: " + line[-130:], CYAN))
            rc = process.wait()
            if rc != 0:
                raise RuntimeError("\n".join(tail[-5:]) or f"pip exited with code {rc}")
            if not self.demucs_available():
                raise RuntimeError("Installation finished, but Demucs could not be imported.")
            self.ui_queue.put(("karaoke_install_done", True, "Demucs is ready. The first separation may download its model."))
        except Exception as error:
            self.ui_queue.put(("karaoke_install_done", False, str(error)))

    def karaoke_start(self, mode):
        if self.karaoke_busy:
            return
        if not self.karaoke_source or not self.karaoke_source.is_file():
            self.karaoke_status.configure(text="Choose a valid audio file first.", text_color=RED)
            return
        if not self.demucs_available():
            self.karaoke_status.configure(text="Install the Demucs AI engine first.", text_color=AMBER)
            return
        if not shutil.which("ffmpeg"):
            self.karaoke_status.configure(
                text="FFmpeg was not found. Install FFmpeg and add its bin folder to PATH.",
                text_color=RED
            )
            return
        self.karaoke_busy = True
        self.karaoke_progress.set(0)
        self.karaoke_status.configure(text="Starting AI separation...", text_color=CYAN)
        for button in (self.karaoke_remove_btn, self.karaoke_extract_btn, self.karaoke_both_btn,
                       self.karaoke_install_btn):
            button.configure(state="disabled")
        threading.Thread(target=self._karaoke_worker, args=(self.karaoke_source, mode),
                         daemon=True).start()

    def _karaoke_worker(self, source, mode):
        try:
            output_root = source.parent / "MEDIA_MANAGER_Karaoke"
            output_root.mkdir(parents=True, exist_ok=True)
            job_dir = output_root / f"{source.stem}_separated"
            job_dir.mkdir(parents=True, exist_ok=True)
            self.ui_queue.put(("karaoke_status", "Separating vocals with Demucs AI...", CYAN))
            command = [
                sys.executable, "-m", "demucs", "-n", "htdemucs",
                "--two-stems", "vocals", "-o", str(job_dir), str(source)
            ]
            result = subprocess.run(
                command, capture_output=True, text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            if result.returncode != 0:
                details = (result.stderr or result.stdout or "Demucs failed").strip()
                raise RuntimeError(details[-1400:])
            stem_dir = job_dir / "htdemucs" / source.stem
            vocals = stem_dir / "vocals.wav"
            instrumental = stem_dir / "no_vocals.wav"
            if not vocals.is_file() or not instrumental.is_file():
                raise RuntimeError("Demucs finished but its expected output tracks were not found.")
            generated = {}
            if mode in ("vocals", "both"):
                generated.update(self._karaoke_export(vocals, output_root, source.stem, "vocals"))
            if mode in ("instrumental", "both"):
                generated.update(self._karaoke_export(
                    instrumental, output_root, source.stem, "instrumental"))
            self.ui_queue.put(("karaoke_done", generated, str(job_dir)))
        except Exception as error:
            self.ui_queue.put(("karaoke_failed", str(error)))

    def _karaoke_export(self, wav_path, output_root, stem, label):
        # Export a lossless WAV and a convenient MP3; never overwrite previous results.
        suffix = int(time.time())
        wav_target = output_root / f"{stem}_{label}.wav"
        mp3_target = output_root / f"{stem}_{label}.mp3"
        if wav_target.exists() or mp3_target.exists():
            wav_target = output_root / f"{stem}_{label}_{suffix}.wav"
            mp3_target = output_root / f"{stem}_{label}_{suffix}.mp3"
        shutil.copy2(wav_path, wav_target)
        command = ["ffmpeg", "-y", "-i", str(wav_target), "-vn",
                   "-codec:a", "libmp3lame", "-q:a", "2", str(mp3_target)]
        result = subprocess.run(
            command, capture_output=True, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or "MP3 export failed")[-700:])
        return {f"{label.title()} WAV": wav_target, f"{label.title()} MP3": mp3_target}

    def karaoke_play_file(self, path):
        try:
            if os.name == "nt":
                os.startfile(str(path))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as error:
            self.karaoke_status.configure(text=f"Could not open audio: {error}", text_color=RED)

    def karaoke_show_outputs(self, generated):
        for widget in self.karaoke_outputs.winfo_children():
            widget.destroy()
        self.karaoke_output_paths = generated
        if not generated:
            ctk.CTkLabel(self.karaoke_outputs, text="No output tracks.",
                         text_color=MUTED).pack(anchor="w")
            return
        for label, path in generated.items():
            row = ctk.CTkFrame(self.karaoke_outputs, fg_color=INPUT, corner_radius=10)
            row.pack(fill="x", pady=5)
            ctk.CTkLabel(row, text=f"{label}  ·  {path.name}", text_color=TEXT,
                         font=F(13, "bold"), anchor="w").pack(side="left", padx=12, pady=12)
            ctk.CTkButton(row, text="Preview", width=90, height=32,
                          command=lambda p=path: self.karaoke_play_file(p)).pack(side="right", padx=6)
            ctk.CTkButton(row, text="Show folder", width=100, height=32,
                          fg_color=LINE, hover_color=CYAN_DIM,
                          command=lambda p=path: self.karaoke_open_folder(p)).pack(side="right", padx=6)

    def karaoke_open_folder(self, path):
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                self.karaoke_play_file(path.parent)
        except Exception as error:
            self.karaoke_status.configure(text=str(error), text_color=RED)

    def karaoke_restore_buttons(self):
        self.karaoke_install_btn.configure(state="normal", text="Install AI Engine")
        state = "normal" if self.karaoke_source else "disabled"
        for button in (self.karaoke_remove_btn, self.karaoke_extract_btn, self.karaoke_both_btn):
            button.configure(state=state)


    # ---------- Image Studio (V4) ----------

    def build_image_studio(self):
        """Manual, user-directed image cleanup. Requires Pillow and OpenCV."""
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Image Studio", font=F(34, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 0))
        ctk.CTkLabel(
            frame,
            text="Mark an area on an image you own or have permission to edit, then clean it up.",
            font=F(14), text_color=MUTED
        ).pack(anchor="w", pady=(4, 18))

        controls = ctk.CTkFrame(frame, fg_color=SURFACE, corner_radius=16,
                                border_width=1, border_color=LINE)
        controls.pack(fill="x", pady=(0, 14))
        row = ctk.CTkFrame(controls, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=14)
        self.image_studio_path = None
        self.image_studio_original = None
        self.image_studio_preview = None
        self.image_studio_mask = None
        self.image_studio_scale = 1.0
        self.image_studio_offset = (0, 0)
        self.image_studio_brush = 18
        self.image_studio_dragging = False
        self.image_studio_status = ctk.CTkLabel(
            controls, text="Open an image to begin. Brush over the area to clean.",
            font=F(12), text_color=MUTED
        )
        self.image_studio_status.pack(anchor="w", padx=18, pady=(0, 12))

        ctk.CTkButton(row, text="Open image", width=130, command=self.image_studio_open,
                      fg_color=CYAN_DIM, hover_color=CYAN, text_color=TEXT).pack(side="left", padx=(0, 8))
        ctk.CTkButton(row, text="Undo / reset marks", width=150,
                      command=self.image_studio_reset_mask, fg_color=INPUT,
                      hover_color=LINE, text_color=TEXT).pack(side="left", padx=8)
        ctk.CTkButton(row, text="Clean marked area", width=160,
                      command=self.image_studio_clean, fg_color=CYAN,
                      hover_color=CYAN_HOVER, text_color=BG).pack(side="left", padx=8)
        ctk.CTkButton(row, text="Save result", width=120,
                      command=self.image_studio_save, fg_color=INPUT,
                      hover_color=LINE, text_color=TEXT).pack(side="left", padx=8)
        ctk.CTkLabel(row, text="Brush size", text_color=MUTED).pack(side="left", padx=(18, 6))
        self.image_studio_brush_slider = ctk.CTkSlider(
            row, from_=6, to=60, number_of_steps=18, width=130,
            command=self.image_studio_set_brush
        )
        self.image_studio_brush_slider.set(18)
        self.image_studio_brush_slider.pack(side="left")

        self.image_studio_canvas = tk.Canvas(
            frame, bg=BOARD, highlightthickness=1, highlightbackground=LINE,
            cursor="crosshair"
        )
        self.image_studio_canvas.pack(fill="both", expand=True)
        self.image_studio_canvas.bind("<Configure>", lambda _e: self.image_studio_render())
        self.image_studio_canvas.bind("<ButtonPress-1>", self.image_studio_mark_start)
        self.image_studio_canvas.bind("<B1-Motion>", self.image_studio_mark_move)
        self.image_studio_canvas.bind("<ButtonRelease-1>", self.image_studio_mark_end)
        return frame

    def image_studio_set_brush(self, value):
        self.image_studio_brush = int(float(value))

    def image_studio_open(self):
        try:
            from PIL import Image, ImageTk, ImageDraw
        except ImportError:
            self.image_studio_status.configure(
                text="Pillow is missing. Install it with: python -m pip install Pillow",
                text_color=AMBER)
            return
        path = filedialog.askopenfilename(
            title="Choose an image you own or may edit",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff"), ("All files", "*.*")]
        )
        if not path:
            return
        try:
            image = Image.open(path).convert("RGB")
            self.image_studio_path = Path(path)
            self.image_studio_original = image.copy()
            self.image_studio_preview = image.copy()
            self.image_studio_mask = Image.new("L", image.size, 0)
            self.image_studio_status.configure(
                text=f"Loaded {image.width} × {image.height}. Paint over the area to clean.",
                text_color=GREEN)
            self.image_studio_render()
        except Exception as error:
            self.image_studio_status.configure(text=f"Could not open image: {error}", text_color=RED)

    def image_studio_render(self):
        if self.image_studio_preview is None:
            return
        try:
            from PIL import Image, ImageTk
            canvas = self.image_studio_canvas
            cw, ch = max(canvas.winfo_width(), 2), max(canvas.winfo_height(), 2)
            image = self.image_studio_preview
            scale = min((cw - 24) / image.width, (ch - 24) / image.height)
            scale = max(scale, 0.01)
            size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
            shown = image.resize(size, Image.Resampling.LANCZOS)
            mask = self.image_studio_mask.resize(size)
            overlay = Image.new("RGBA", size, (0, 0, 0, 0))
            overlay.putalpha(mask.point(lambda p: int(p * 0.42)))
            shown = shown.convert("RGBA")
            # Red overlay makes the marked region visible before cleanup.
            red = Image.new("RGBA", size, (255, 60, 80, 0))
            red.putalpha(mask.point(lambda p: int(p * 0.55)))
            shown = Image.alpha_composite(shown, red).convert("RGB")
            self._image_studio_photo = ImageTk.PhotoImage(shown)
            x, y = (cw - size[0]) // 2, (ch - size[1]) // 2
            self.image_studio_scale = scale
            self.image_studio_offset = (x, y)
            canvas.delete("all")
            canvas.create_image(x, y, image=self._image_studio_photo, anchor="nw")
        except Exception as error:
            self.image_studio_status.configure(text=f"Preview error: {error}", text_color=RED)

    def image_studio_canvas_to_image(self, x, y):
        ox, oy = self.image_studio_offset
        image = self.image_studio_preview
        ix = int((x - ox) / self.image_studio_scale)
        iy = int((y - oy) / self.image_studio_scale)
        if image is None or not (0 <= ix < image.width and 0 <= iy < image.height):
            return None
        return ix, iy

    def image_studio_paint(self, event):
        if self.image_studio_mask is None:
            return
        point = self.image_studio_canvas_to_image(event.x, event.y)
        if point is None:
            return
        from PIL import ImageDraw
        radius = max(2, int(self.image_studio_brush / self.image_studio_scale))
        draw = ImageDraw.Draw(self.image_studio_mask)
        x, y = point
        draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=255)
        self.image_studio_render()

    def image_studio_mark_start(self, event):
        self.image_studio_dragging = True
        self.image_studio_paint(event)

    def image_studio_mark_move(self, event):
        if self.image_studio_dragging:
            self.image_studio_paint(event)

    def image_studio_mark_end(self, _event):
        self.image_studio_dragging = False

    def image_studio_reset_mask(self):
        if self.image_studio_original is None:
            return
        from PIL import Image
        self.image_studio_preview = self.image_studio_original.copy()
        self.image_studio_mask = Image.new("L", self.image_studio_original.size, 0)
        self.image_studio_status.configure(text="Marks cleared. Paint the area you want to clean.", text_color=MUTED)
        self.image_studio_render()

    def image_studio_clean(self):
        if self.image_studio_preview is None or self.image_studio_mask is None:
            self.image_studio_status.configure(text="Open an image first.", text_color=AMBER)
            return
        try:
            import cv2
            import numpy as np
            from PIL import Image
        except ImportError:
            self.image_studio_status.configure(
                text="OpenCV is missing. Install with: python -m pip install opencv-python",
                text_color=AMBER)
            return
        try:
            rgb = np.array(self.image_studio_preview.convert("RGB"))
            mask = np.array(self.image_studio_mask)
            if not np.any(mask):
                self.image_studio_status.configure(text="Brush over an area first.", text_color=AMBER)
                return
            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            cleaned = cv2.inpaint(bgr, mask, 5, cv2.INPAINT_TELEA)
            result = cv2.cvtColor(cleaned, cv2.COLOR_BGR2RGB)
            self.image_studio_preview = Image.fromarray(result)
            self.image_studio_mask = Image.new("L", self.image_studio_preview.size, 0)
            self.image_studio_status.configure(
                text="Cleanup applied. Review the result; use Open image to start over if needed.",
                text_color=GREEN)
            self.image_studio_render()
        except Exception as error:
            self.image_studio_status.configure(text=f"Cleanup failed: {error}", text_color=RED)

    def image_studio_save(self):
        if self.image_studio_preview is None:
            self.image_studio_status.configure(text="Open an image first.", text_color=AMBER)
            return
        path = filedialog.asksaveasfilename(
            title="Save cleaned image", defaultextension=".png",
            initialfile=(self.image_studio_path.stem + "_cleaned.png") if self.image_studio_path else "cleaned.png",
            filetypes=[("PNG image", "*.png"), ("JPEG image", "*.jpg")]
        )
        if not path:
            return
        try:
            self.image_studio_preview.save(path)
            self.image_studio_status.configure(text=f"Saved: {path}", text_color=GREEN)
        except Exception as error:
            self.image_studio_status.configure(text=f"Save failed: {error}", text_color=RED)

    # ---------- app settings, AI image generation and admin ----------

    def load_settings(self):
        # Kira AI's image endpoint is OpenAI-compatible, but it uses its own
        # base URL, image model IDs and aspect_ratio parameter.
        defaults = {"theme": "Dark", "enabled_plugins": [], "image_api_base": "https://kiraai.vn/api/v1",
                    "image_api_key": "", "image_model": "kira-3.0-image", "image_size": "1:1"}
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                defaults.update(saved)
                # Migrate the previous OpenAI starter configuration to Kira.
                if defaults.get("image_api_base", "").rstrip("/") == "https://api.openai.com/v1":
                    defaults["image_api_base"] = "https://kiraai.vn/api/v1"
                if ("kiraai.vn" in defaults.get("image_api_base", "").lower()
                        and defaults.get("image_model") in ("gpt-image-1", "")):
                    defaults["image_model"] = "kira-3.0-image"
                old_sizes = {"1024x1024": "1:1", "1536x1024": "4:3", "1024x1536": "3:4"}
                defaults["image_size"] = old_sizes.get(defaults.get("image_size"), defaults.get("image_size", "1:1"))
        except (OSError, ValueError):
            pass
        return defaults

    def save_settings(self):
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            SETTINGS_FILE.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
            return True
        except OSError as error:
            self.settings_status.configure(text=f"Could not save settings: {error}", text_color=RED)
            return False

    def apply_theme(self, theme):
        theme = "Light" if str(theme).lower() == "light" else "Dark"
        ctk.set_appearance_mode(theme)
        self.current_theme = theme
        self.configure(fg_color="#F3F5FA" if theme == "Light" else BG)

    def build_settings(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Settings", font=F(34, "bold"), text_color=TEXT).pack(anchor="w", pady=(8, 4))
        ctk.CTkLabel(frame, text="Personalize TICK and configure your AI image API.", font=F(14), text_color=MUTED).pack(anchor="w", pady=(0, 18))
        theme_card = ctk.CTkFrame(frame, fg_color=SURFACE, corner_radius=14, border_width=1, border_color=LINE)
        theme_card.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(theme_card, text="Appearance", font=F(18, "bold"), text_color=TEXT).pack(anchor="w", padx=18, pady=(16, 4))
        ctk.CTkLabel(theme_card, text="Choose the app theme", font=F(12), text_color=MUTED).pack(anchor="w", padx=18)
        self.theme_choice = ctk.StringVar(value=self.current_theme)
        ctk.CTkSegmentedButton(theme_card, values=["Dark", "Light"], variable=self.theme_choice,
                               command=self.settings_theme_changed).pack(anchor="w", padx=18, pady=14)
        api = ctk.CTkFrame(frame, fg_color=SURFACE, corner_radius=14, border_width=1, border_color=LINE)
        api.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(api, text="AI Image Generator API", font=F(18, "bold"), text_color=TEXT).pack(anchor="w", padx=18, pady=(16, 4))
        ctk.CTkLabel(api, text="Kira AI image generation. Default endpoint and model are pre-filled; your API key stays in this Windows user profile.",
                     font=F(12), text_color=MUTED, wraplength=850).pack(anchor="w", padx=18, pady=(0, 12))
        self.image_api_base_entry = ctk.CTkEntry(api, height=38, placeholder_text="API base URL (https://kiraai.vn/api/v1)")
        self.image_api_base_entry.pack(fill="x", padx=18, pady=5)
        self.image_api_base_entry.insert(0, self.settings.get("image_api_base", ""))
        self.image_api_key_entry = ctk.CTkEntry(api, height=38, show="•", placeholder_text="API key")
        self.image_api_key_entry.pack(fill="x", padx=18, pady=5)
        self.image_api_key_entry.insert(0, self.settings.get("image_api_key", ""))
        self.image_model_entry = ctk.CTkEntry(api, height=38, placeholder_text="Image model (kira-3.0-image or kira-2.0-image)")
        self.image_model_entry.pack(fill="x", padx=18, pady=5)
        self.image_model_entry.insert(0, self.settings.get("image_model", "kira-3.0-image"))
        self.image_size_choice = ctk.StringVar(value=self.settings.get("image_size", "1:1"))
        ctk.CTkOptionMenu(api, values=["1:1", "16:9", "9:16", "4:3", "3:4"], variable=self.image_size_choice).pack(anchor="w", padx=18, pady=8)
        ctk.CTkButton(api, text="Save settings", height=40, fg_color=CYAN_DIM, hover_color=CYAN,
                      text_color=TEXT, command=self.save_image_settings).pack(anchor="e", padx=18, pady=(6, 16))
        self.settings_status = ctk.CTkLabel(frame, text="Settings are stored locally.", font=F(12), text_color=MUTED)
        self.settings_status.pack(anchor="w", pady=6)
        return frame

    def settings_theme_changed(self, value):
        self.apply_theme(value)
        self.settings["theme"] = value
        self.save_settings()

    def save_image_settings(self):
        self.settings.update({
            "image_api_base": self.image_api_base_entry.get().strip().rstrip("/"),
            "image_api_key": self.image_api_key_entry.get().strip(),
            "image_model": self.image_model_entry.get().strip() or "kira-3.0-image",
            "image_size": self.image_size_choice.get(),
            "theme": self.current_theme,
        })
        if self.save_settings():
            self.settings_status.configure(text="Settings saved successfully.", text_color=GREEN)

    def build_ai_image(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="AI Image Generator", font=F(34, "bold"), text_color=TEXT).pack(anchor="w", pady=(8, 4))
        ctk.CTkLabel(frame, text="Create an image from a text prompt using the API configured in Settings.", font=F(14), text_color=MUTED).pack(anchor="w", pady=(0, 18))
        panel = ctk.CTkFrame(frame, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=LINE)
        panel.pack(fill="x", pady=(0, 14))
        self.ai_image_prompt = ctk.CTkTextbox(panel, height=110, corner_radius=10, fg_color=INPUT, text_color=TEXT)
        self.ai_image_prompt.pack(fill="x", padx=16, pady=(16, 10))
        self.ai_image_prompt.insert("1.0", "A cinematic landscape at golden hour...")
        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 14))
        self.ai_image_generate_btn = ctk.CTkButton(row, text="✦ Generate image", height=40, fg_color=CYAN_DIM,
                                                   hover_color=CYAN, text_color=TEXT, command=self.generate_ai_image)
        self.ai_image_generate_btn.pack(side="left")
        ctk.CTkButton(row, text="Open Settings", height=40, fg_color=INPUT, hover_color=LINE,
                      text_color=TEXT, command=lambda: self.show_page("settings")).pack(side="left", padx=8)
        self.ai_image_status = ctk.CTkLabel(frame, text="Ready. Add your API key in Settings to generate images.", font=F(12), text_color=MUTED)
        self.ai_image_status.pack(anchor="w", pady=(0, 10))
        self.ai_image_preview_frame = ctk.CTkFrame(frame, fg_color=BOARD, corner_radius=14)
        self.ai_image_preview_frame.pack(fill="both", expand=True)
        self.ai_image_preview = ctk.CTkLabel(self.ai_image_preview_frame, text="Your generated image will appear here.", text_color=MUTED)
        self.ai_image_preview.pack(expand=True, padx=20, pady=20)
        self.ai_image_last_path = None
        return frame

    def generate_ai_image(self):
        prompt = self.ai_image_prompt.get("1.0", "end").strip()
        if not prompt:
            self.ai_image_status.configure(text="Enter a prompt first.", text_color=AMBER)
            return
        cfg = self.settings
        key = cfg.get("image_api_key", "").strip()
        base = cfg.get("image_api_base", "").strip().rstrip("/")
        if not key or not base:
            self.ai_image_status.configure(text="Add your API base URL and key in Settings first.", text_color=AMBER)
            self.show_page("settings")
            return
        self.ai_image_generate_btn.configure(state="disabled", text="Generating…")
        self.ai_image_status.configure(text="Sending prompt to image API…", text_color=MUTED)
        threading.Thread(target=self._ai_image_worker, args=(prompt, dict(cfg)), daemon=True).start()

    def _ai_image_worker(self, prompt, cfg):
        try:
            endpoint = cfg["image_api_base"].rstrip("/") + "/images/generations"
            payload = {"model": cfg.get("image_model", "kira-3.0-image"), "prompt": prompt,
                       "aspect_ratio": cfg.get("image_size", "1:1")}
            request = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"),
                headers={"Authorization": "Bearer " + cfg["image_api_key"],
                         "Content-Type": "application/json", "Accept": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=180) as response:
                    result = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as http_error:
                detail = http_error.read().decode("utf-8", errors="replace")[:1200]
                try:
                    parsed_error = json.loads(detail)
                    detail = (parsed_error.get("error", {}).get("message")
                              or parsed_error.get("message") or detail)
                except (ValueError, AttributeError):
                    pass
                if http_error.code == 402:
                    raise RuntimeError("Kira AI returned HTTP 402 (payment/credits required). Check the API account balance and billing in Kira AI. " + str(detail))
                raise RuntimeError(f"Kira AI HTTP {http_error.code}: {detail}")
            item = (result.get("data") or [{}])[0]
            if item.get("b64_json"):
                raw = base64.b64decode(item["b64_json"])
            elif item.get("url"):
                with urllib.request.urlopen(item["url"], timeout=90) as response:
                    raw = response.read()
            else:
                raise ValueError("The API response did not contain an image URL or b64_json data.")
            IMAGE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            out = IMAGE_OUTPUT_DIR / ("MEDIA_MANAGER_AI_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".png")
            out.write_bytes(raw)
            self.ui_queue.put(("ai_image_done", str(out)))
        except Exception as error:
            self.ui_queue.put(("ai_image_failed", str(error)))

    def _show_ai_image_result(self, path):
        try:
            from PIL import Image
            image = Image.open(path).convert("RGB")
            image.thumbnail((900, 620))
            self._ai_image_photo = ctk.CTkImage(light_image=image, dark_image=image, size=image.size)
            self.ai_image_preview.configure(image=self._ai_image_photo, text="")
            self.ai_image_last_path = Path(path)
            self.ai_image_status.configure(text=f"Generated and saved: {path}", text_color=GREEN)
            ctk.CTkButton(self.ai_image_preview_frame, text="Open generated image folder", height=34,
                          fg_color=INPUT, hover_color=LINE, text_color=TEXT,
                          command=lambda: os.startfile(str(IMAGE_OUTPUT_DIR)) if os.name == "nt" else subprocess.Popen(["xdg-open", str(IMAGE_OUTPUT_DIR)])).pack(pady=(0, 12))
        except Exception as error:
            self.ai_image_status.configure(text=f"Image preview failed: {error}", text_color=RED)

    def open_admin_login(self):
        win = ctk.CTkToplevel(self)
        win.title("MEDIA MANAGER Admin Access")
        win.geometry("390x220")
        win.resizable(False, False)
        win.configure(fg_color=BG)
        win.transient(self)
        win.grab_set()
        ctk.CTkLabel(win, text="ADMIN ACCESS", font=F(22, "bold"), text_color=CYAN).pack(pady=(24, 6))
        ctk.CTkLabel(win, text="Enter the admin password to continue.", font=F(12), text_color=MUTED).pack(pady=(0, 12))
        entry = ctk.CTkEntry(win, width=280, height=38, show="•", placeholder_text="Admin password")
        entry.pack(pady=4)
        status = ctk.CTkLabel(win, text="", font=F(11), text_color=RED)
        status.pack(pady=4)
        def verify():
            if entry.get() == "OG":
                win.destroy()
                self.open_admin_panel()
            else:
                status.configure(text="Incorrect password.")
                entry.delete(0, "end")
        ctk.CTkButton(win, text="Unlock Admin Panel", width=180, fg_color=CYAN_DIM,
                      hover_color=CYAN, text_color=TEXT, command=verify).pack(pady=(4, 14))
        entry.bind("<Return>", lambda _event: verify())
        entry.focus_set()

    def open_admin_panel(self):
        win = ctk.CTkToplevel(self)
        win.title("MEDIA MANAGER Admin Panel")
        win.geometry("650x460")
        win.configure(fg_color=BG)
        ctk.CTkLabel(win, text="ADMIN PANEL", font=F(28, "bold"), text_color=CYAN).pack(anchor="w", padx=26, pady=(24, 8))
        ctk.CTkLabel(win, text="Local application administration", font=F(13), text_color=MUTED).pack(anchor="w", padx=26, pady=(0, 18))
        stats = ctk.CTkFrame(win, fg_color=SURFACE, corner_radius=14, border_width=1, border_color=LINE)
        stats.pack(fill="x", padx=24, pady=8)
        ctk.CTkLabel(stats, text=f"Download history entries: {len(self.store.data.get('history', []))}", font=F(14), text_color=TEXT).pack(anchor="w", padx=18, pady=14)
        ctk.CTkLabel(stats, text=f"Generated images: {len(list(IMAGE_OUTPUT_DIR.glob('*.png')))}", font=F(14), text_color=TEXT).pack(anchor="w", padx=18, pady=(0, 14))
        ctk.CTkLabel(win, text="Admin access is a local UI gate, not a secure account system. The password is embedded in this script.",
                     font=F(11), text_color=AMBER, wraplength=580).pack(anchor="w", padx=26, pady=14)

    def build_convert(self):
        """Phase 4: multi-format media conversion workspace."""
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        ctk.CTkLabel(frame, text="Media Converter", font=F(36, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(8, 0))
        ctk.CTkLabel(
            frame,
            text="Convert local audio and video files between popular formats using FFmpeg.",
            font=F(14), text_color=MUTED
        ).pack(anchor="w", pady=(4, 20))

        card = self.panel(frame)
        ctk.CTkLabel(card, text="SOURCE FILE", font=F(11, "bold"),
                     text_color=MUTED).pack(anchor="w")
        self.convert_file_label = ctk.CTkLabel(
            card, text="No file selected", font=F(14), text_color=MUTED,
            anchor="w", wraplength=760
        )
        self.convert_file_label.pack(fill="x", pady=(7, 14))

        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkButton(
            top, text="Choose media file", height=42, corner_radius=10,
            fg_color=CYAN_DIM, hover_color=CYAN, text_color=TEXT,
            font=F(14, "bold"), command=self.choose_convert_file
        ).pack(side="left")
        self.convert_file_info = ctk.CTkLabel(
            top, text="Video, audio and supported FFmpeg input formats",
            font=F(11), text_color=MUTED
        )
        self.convert_file_info.pack(side="left", padx=12)

        options = ctk.CTkFrame(card, fg_color="transparent")
        options.pack(fill="x", pady=(22, 0))
        ctk.CTkLabel(options, text="OUTPUT FORMAT", font=F(11, "bold"),
                     text_color=MUTED).grid(row=0, column=0, sticky="w", padx=(0, 18))
        ctk.CTkLabel(options, text="QUALITY", font=F(11, "bold"),
                     text_color=MUTED).grid(row=0, column=1, sticky="w")
        self.convert_format_menu = ctk.CTkOptionMenu(
            options, values=["MP3", "WAV", "M4A", "FLAC", "MP4", "MKV"],
            width=170, height=40, fg_color=INPUT, button_color=CYAN_DIM,
            button_hover_color=CYAN, text_color=TEXT, font=F(13),
            dropdown_fg_color=SURFACE, dropdown_text_color=TEXT
        )
        self.convert_format_menu.set("MP3")
        self.convert_format_menu.grid(row=1, column=0, sticky="w", padx=(0, 18), pady=(7, 0))
        self.convert_quality_menu = ctk.CTkOptionMenu(
            options, values=["High", "Balanced", "Smaller file"],
            width=170, height=40, fg_color=INPUT, button_color=CYAN_DIM,
            button_hover_color=CYAN, text_color=TEXT, font=F(13),
            dropdown_fg_color=SURFACE, dropdown_text_color=TEXT
        )
        self.convert_quality_menu.set("High")
        self.convert_quality_menu.grid(row=1, column=1, sticky="w", pady=(7, 0))

        destination = ctk.CTkFrame(card, fg_color="transparent")
        destination.pack(fill="x", pady=(20, 0))
        ctk.CTkLabel(destination, text="SAVE LOCATION", font=F(11, "bold"),
                     text_color=MUTED).pack(anchor="w")
        self.convert_output_dir = None
        self.convert_output_label = ctk.CTkLabel(
            destination, text="Same folder as source file", font=F(12),
            text_color=MUTED, anchor="w"
        )
        self.convert_output_label.pack(side="left", fill="x", expand=True, pady=(7, 0))
        ctk.CTkButton(
            destination, text="Choose folder", width=130, height=34,
            fg_color="transparent", border_width=1, border_color=LINE,
            hover_color=SURFACE, text_color=TEXT, command=self.choose_convert_output
        ).pack(side="right")

        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.pack(fill="x", pady=(22, 0))
        self.convert_btn = ctk.CTkButton(
            actions, text="Start conversion", height=46, width=190, corner_radius=11,
            fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
            font=F(14, "bold"), state="disabled", command=self.start_convert
        )
        self.convert_btn.pack(side="left")
        self.convert_status = ctk.CTkLabel(
            actions, text="Select a source file to begin.", font=F(13),
            text_color=MUTED, anchor="w"
        )
        self.convert_status.pack(side="left", padx=16, fill="x", expand=True)
        self.convert_progress = ctk.CTkProgressBar(card, height=8, progress_color=CYAN,
                                                   fg_color=LINE)
        self.convert_progress.pack(fill="x", pady=(16, 0))
        self.convert_progress.set(0)
        self.convert_source = None
        self.convert_busy = False
        return frame

    def choose_convert_output(self):
        folder = filedialog.askdirectory(parent=self, title="Choose conversion output folder")
        if folder:
            self.convert_output_dir = Path(folder)
            self.convert_output_label.configure(
                text=self.short_path(self.convert_output_dir), text_color=TEXT)


    def choose_convert_file(self):
        path = filedialog.askopenfilename(
            parent=self, title="Choose audio or video file",
            filetypes=[("Media files", "*.mp4 *.mkv *.webm *.mov *.avi *.mp3 *.m4a *.wav *.flac *.aac *.ogg"),
                       ("All files", "*.*")],
        )
        if path:
            self.convert_source = Path(path)
            self.convert_file_label.configure(
                text=self.short_path(path), text_color=TEXT)
            self.convert_btn.configure(state="normal")
            self.convert_status.configure(text="Ready to convert.", text_color=GREEN)
            self.convert_progress.set(0)


    def start_convert(self):
        if self.convert_busy:
            return
        ffmpeg = shutil.which("ffmpeg")
        if not self.convert_source or not ffmpeg:
            self.convert_status.configure(
                text="Choose a file and make sure FFmpeg is installed.", text_color=RED)
            return
        output_format = self.convert_format_menu.get().lower()
        quality = self.convert_quality_menu.get()
        source = self.convert_source
        target_dir = self.convert_output_dir or source.parent
        if not target_dir.is_dir():
            self.convert_status.configure(text="The output folder is unavailable.", text_color=RED)
            return
        output = target_dir / f"{source.stem}_converted.{output_format}"
        counter = 1
        while output.exists():
            output = target_dir / f"{source.stem}_converted_{counter}.{output_format}"
            counter += 1
        self.convert_busy = True
        self.convert_btn.configure(state="disabled")
        self.convert_progress.set(0.08)
        self.convert_status.configure(text="Converting…", text_color=CYAN)
        threading.Thread(
            target=self.run_media_convert,
            args=(source, output, output_format, quality),
            daemon=True
        ).start()

    def run_media_convert(self, source, output, output_format, quality):
        """Run FFmpeg conversion off the UI thread and report the result safely."""
        try:
            cmd = ["ffmpeg", "-y", "-i", str(source)]
            audio_quality = {"High": "0", "Balanced": "3", "Smaller file": "6"}[quality]
            if output_format == "mp3":
                cmd += ["-vn", "-c:a", "libmp3lame", "-q:a", audio_quality]
            elif output_format == "wav":
                cmd += ["-vn", "-c:a", "pcm_s16le"]
            elif output_format == "m4a":
                cmd += ["-vn", "-c:a", "aac", "-b:a",
                        {"High": "256k", "Balanced": "192k", "Smaller file": "128k"}[quality]]
            elif output_format == "flac":
                cmd += ["-vn", "-c:a", "flac"]
            elif output_format in ("mp4", "mkv"):
                crf = {"High": "18", "Balanced": "23", "Smaller file": "28"}[quality]
                cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", crf,
                        "-c:a", "aac", "-b:a", "192k"]
                if output_format == "mp4":
                    cmd += ["-movflags", "+faststart"]
            cmd += [str(output)]
            result = subprocess.run(
                cmd, capture_output=True, text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            if result.returncode == 0 and output.exists():
                self.ui_queue.put(("media_convert_done", True, str(output)))
            else:
                lines = result.stderr.strip().splitlines()
                detail = lines[-1] if lines else "FFmpeg could not convert this file."
                self.ui_queue.put(("media_convert_done", False, detail))
        except OSError as error:
            self.ui_queue.put(("media_convert_done", False, str(error)))


    def run_convert(self, source, origin="convert"):
        # Save next to the original, adding a number if the name is taken
        out = source.with_suffix(".mp3")
        n = 1
        while out.exists():
            out = source.with_name(f"{source.stem} ({n}).mp3")
            n += 1
        cmd = ["ffmpeg", "-y", "-i", str(source), "-vn",
               "-acodec", "libmp3lame", "-q:a", "2", str(out)]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode == 0:
                self.ui_queue.put(("convert_done", True, str(out), origin))
            else:
                lines = result.stderr.strip().splitlines()
                self.ui_queue.put(
                    ("convert_done", False, lines[-1] if lines else "FFmpeg failed", origin))
        except OSError as error:
            self.ui_queue.put(("convert_done", False, str(error), origin))

    def fill_rows(self, parent, items, empty_text):
        for widget in parent.winfo_children():
            widget.destroy()
        if not items:
            ctk.CTkLabel(parent, text=empty_text, font=F(
                15), text_color=MUTED).pack(pady=60)
            return
        for item in items:
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x", padx=20, pady=8)
            ctk.CTkLabel(row, text=item["title"], font=F(15, "bold"), text_color=TEXT,
                         anchor="w").pack(fill="x")
            ctk.CTkLabel(row, text=f"{item['format']}  |  {item['date']}  |  {item['folder']}",
                         font=F(12), text_color=MUTED, anchor="w").pack(fill="x")

    def refresh_recent(self):
        self.fill_rows(self.recent_box,
                       self.store.data["history"][:5], "No recent downloads")

    def clear_history(self):
        confirm = TickDialog(
            self, "Clear history?",
            "Are you sure you want to clear your entire download history? This cannot be undone.",
            ask_text=False, ok_text="Clear history", danger=True
        ).ask()
        if not confirm:
            return
        self.store.data["history"] = []
        self.store.save()
        self.refresh_history()
        self.show_task_notification("History cleared", "Download history has been removed.")

    def refresh_history(self):
        self.fill_rows(self.history_body,
                       self.store.data["history"], "Nothing saved yet")

    # ---------- window and folder actions ----------

    def toggle_fullscreen(self, _event=None):
        self.set_fullscreen(not self.is_fullscreen)

    def set_fullscreen(self, enabled):
        self.is_fullscreen = enabled
        self.attributes("-fullscreen", enabled)

    def paste_url(self):
        try:
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, self.clipboard_get().strip())
        except tk.TclError:
            pass

    def on_format(self, choice):
        self.quality_menu.configure(
            state="disabled" if choice == "Audio" else "normal")

    def choose_folder(self):
        if self.downloading:
            return
        chosen = filedialog.askdirectory(
            parent=self, initialdir=str(self.save_dir))
        if chosen:
            self.save_dir = Path(chosen)
            self.folder_label.configure(text=self.short_path(self.save_dir))

    def open_folder(self):
        folder = str(self.save_dir)
        if os.name == "nt":
            os.startfile(folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])

    @staticmethod
    def short_path(path, limit=60):
        text = str(path)
        return text if len(text) <= limit else "..." + text[-(limit - 3):]

    # ---------- download queue (Phase 2) ----------

    def add_to_download_queue(self):
        url = self.url_entry.get().strip()
        if not valid_url(url):
            self.state_label.configure(text="Invalid link", text_color=RED)
            return
        self.download_queue.append({
            "url": url,
            "format": self.format_switch.get(),
            "quality": self.quality_menu.get(),
            "folder": str(self.save_dir),
        })
        self.refresh_download_queue()
        self.state_label.configure(text="Added to queue", text_color=GREEN)
        self.url_entry.delete(0, "end")

    def refresh_download_queue(self):
        frame = getattr(self, "queue_items_frame", None)
        if frame is None or not frame.winfo_exists():
            return
        for child in frame.winfo_children():
            child.destroy()
        count = len(self.download_queue)
        label = getattr(self, "queue_count_label", None)
        if label is not None:
            label.configure(text=f"{count} queued")
        if not count:
            ctk.CTkLabel(frame, text="Your queued downloads will appear here.",
                         font=F(12), text_color=MUTED).pack(anchor="w", pady=5)
            return
        for index, job in enumerate(self.download_queue[:6], start=1):
            row = ctk.CTkFrame(frame, fg_color=INPUT, corner_radius=9)
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(row, text=f"{index}.  {short_name(job['url'], 66)}",
                         font=F(11), text_color=TEXT, anchor="w").pack(
                             side="left", fill="x", expand=True, padx=10, pady=8)
            ctk.CTkLabel(row, text=f"{job['format']} · {job['quality']}",
                         font=F(10), text_color=MUTED).pack(side="right", padx=10)
        if count > 6:
            ctk.CTkLabel(frame, text=f"+ {count - 6} more queued",
                         font=F(11), text_color=MUTED).pack(anchor="w", pady=3)
        controls = ctk.CTkFrame(frame, fg_color="transparent")
        controls.pack(fill="x", pady=(5, 0))
        ctk.CTkButton(controls, text="Start queue", width=110, height=30,
                      fg_color=CYAN, hover_color=CYAN_HOVER, text_color=BG,
                      command=self.start_next_queued_download).pack(side="left")
        ctk.CTkButton(controls, text="Clear queue", width=100, height=30,
                      fg_color="transparent", border_width=1, border_color=LINE,
                      hover_color=SURFACE, text_color=MUTED,
                      command=self.clear_download_queue).pack(side="left", padx=8)

    def clear_download_queue(self):
        if self.queue_running:
            return
        self.download_queue.clear()
        self.refresh_download_queue()

    def start_next_queued_download(self):
        if self.downloading or not self.download_queue:
            return
        job = self.download_queue.pop(0)
        self.refresh_download_queue()
        self.url_entry.delete(0, "end")
        self.url_entry.insert(0, job["url"])
        self.format_switch.set(job["format"])
        self.on_format(job["format"])
        self.quality_menu.set(job["quality"])
        self.save_dir = Path(job["folder"])
        self.folder_label.configure(text=self.short_path(self.save_dir))
        self.queue_running = True
        self.start_download()

    # ---------- downloading ----------

    def start_download(self):
        if yt_dlp is None:
            self.show_first_run_setup()
            return
        if self.downloading:
            return
        url = self.url_entry.get().strip()
        if not valid_url(url):
            self.state_label.configure(text="Invalid link", text_color=RED)
            return
        self.current_format = self.format_switch.get()
        is_audio = self.current_format == "Audio"
        quality = self.quality_menu.get()
        if is_audio and not shutil.which("ffmpeg"):
            self.state_label.configure(text="FFmpeg missing", text_color=RED)
            return
        if quality.startswith("4K") and not shutil.which("ffmpeg"):
            self.state_label.configure(text="4K needs FFmpeg", text_color=RED)
            return

        self.downloading = True
        self.last_title = ""
        self.download_candidates = set()
        self.download_started = time.time()
        self.cancel_event.clear()
        self.start_btn.configure(state="disabled", text="Downloading...")
        self.cancel_btn.configure(state="normal")
        self.progress.set(0)
        self.percent_label.configure(text="0%")
        self.state_label.configure(text="Transferring", text_color=CYAN)
        self.stats_label.configure(text="speed --   eta --")
        self.pong.reset()
        self.pong.start()

        threading.Thread(
            target=self.download_media,
            args=(url, is_audio, quality, self.save_dir),
            daemon=True,
        ).start()

    def cancel_download(self):
        if self.downloading:
            self.cancel_event.set()
            self.cancel_btn.configure(state="disabled")
            self.state_label.configure(text="Cancelling...", text_color=AMBER)

    def on_close(self):
        for plugin_id in list(self.plugin_runtimes):
            self._plugin_unload(plugin_id)
        self.player_stop()
        try:
            if getattr(self, "vlc_player", None) is not None:
                self.vlc_player.release()
            if getattr(self, "vlc_instance", None) is not None:
                self.vlc_instance.release()
        except Exception:
            pass
        self.cancel_event.set()
        try:
            if self.adobe is not None:
                self.adobe.stop()
        except Exception:
            pass
        self.destroy()

    def progress_hook(self, data):
        if self.cancel_event.is_set():
            raise DownloadAborted()
        # Remember every filename yt-dlp reports so the finished file can be
        # selected in the Files section without rescanning blindly.
        try:
            filename = data.get("filename")
            if filename:
                self.download_candidates.add(filename)
            info = data.get("info_dict") or {}
            for key in ("filepath", "_filename"):
                value = info.get(key)
                if value:
                    self.download_candidates.add(value)
        except Exception:
            pass
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get(
                "total_bytes_estimate") or 0
            done = data.get("downloaded_bytes", 0)
            pct = min(done / total, 1.0) if total else 0.0
            speed = (data.get("_speed_str") or "--").strip()
            eta = (data.get("_eta_str") or "--").strip()
            self.ui_queue.put(("progress", pct, speed, eta))
        elif status == "finished":
            title = (data.get("info_dict") or {}).get("title", "")
            self.ui_queue.put(("processing", title))

    def download_media(self, url, is_audio, quality, folder):
        height = QUALITY_HEIGHTS.get(quality)
        cap = f"[height<={height}]" if height else ""
        opts = {
            "outtmpl": str(folder / "%(title)s.%(ext)s"),
            "progress_hooks": [self.progress_hook],
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        }
        if is_audio:
            opts["format"] = "bestaudio/best"
            opts["postprocessors"] = [{"key": "FFmpegExtractAudio",
                                       "preferredcodec": "mp3", "preferredquality": "192"}]
        elif shutil.which("ffmpeg"):
            opts["format"] = f"bestvideo{cap}+bestaudio/best{cap}/best"
            opts["merge_output_format"] = "mp4"
        else:
            opts["format"] = f"best{cap}/best"

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                code = ydl.download([url])
            if self.cancel_event.is_set():
                self.ui_queue.put(("cancelled",))
            elif code != 0:
                raise RuntimeError("yt-dlp reported that the download failed.")
            else:
                self.ui_queue.put(("success",))
        except Exception as error:
            if self.cancel_event.is_set():
                self.ui_queue.put(("cancelled",))
            else:
                self.ui_queue.put(("error", str(error)))
        finally:
            self.ui_queue.put(("done",))

    def pick_downloaded_file(self):
        """Find the file this download produced, without touching the transfer."""
        best = None
        best_mtime = 0.0
        for raw in list(self.download_candidates):
            try:
                candidate = Path(raw)
                if candidate.is_file() and media_kind(candidate):
                    mtime = candidate.stat().st_mtime
                    if mtime >= best_mtime:
                        best, best_mtime = candidate, mtime
            except OSError:
                continue
        if best is not None:
            return best
        # Merged/renamed outputs may never appear in a progress hook, so fall
        # back to the newest media file written since this download started.
        try:
            for candidate in self.save_dir.iterdir():
                if not candidate.is_file() or not media_kind(candidate):
                    continue
                try:
                    mtime = candidate.stat().st_mtime
                except OSError:
                    continue
                if mtime >= self.download_started - 5 and mtime >= best_mtime:
                    best, best_mtime = candidate, mtime
        except OSError:
            return None
        return best

    def on_download_complete(self):
        """Automatically surface a new download in the Files section."""
        path = self.pick_downloaded_file()
        self.last_download_path = path
        if path is not None:
            self.last_download_path = Path(path)
        if self.adobe is not None:
            try:
                self.adobe.notify_new_download(path)
            except Exception:
                pass
        if path is None:
            return
        self.fm_pending_select = path
        if hasattr(self, "player_recent_list"):
            self.player_refresh_recent()
        if Path(path).parent == self.fm_path:
            self.fm_selection = [Path(path)]
            self.fm_anchor = Path(path)
            self.fm_pending_select = None
            self.refresh_files(select=path)
            self.fm_say(f"New download ready to send to Adobe: {short_name(path.name, 54)}",
                        GREEN)

    def process_queue(self):
        try:
            while True:
                msg = self.ui_queue.get_nowait()
                kind = msg[0]
                if kind == "backup_restore_done":
                    self._finish_backup_restore(msg)
                elif kind == "backup_restore_failed":
                    self.backup_busy = False
                    self.backup_create_btn.configure(state="normal")
                    self.backup_restore_btn.configure(state="normal")
                    self.backup_status.configure(text=f"Backup/restore failed: {str(msg[2])[:240]}", text_color=RED)
                    self.show_task_notification("Backup/restore failed", str(msg[2])[:110], success=False)
                elif kind == "storage_scan_done":
                    self._show_storage_scan(msg[1])
                elif kind == "storage_scan_failed":
                    self.storage_scan_busy = False
                    self.storage_scan_btn.configure(state="normal", text="Scan storage")
                    self.storage_status.configure(text=f"Storage scan failed: {str(msg[1])[:180]}",
                                                   text_color=RED)
                elif kind == "media_library_scan_done":
                    _, items, errors = msg
                    self.media_library_items = items
                    self.media_library_busy = False
                    self.media_library_scan_btn.configure(state="normal", text="Scan library")
                    note = f"Scan complete: {len(items)} media files found."
                    if errors:
                        note += f" {errors} files could not be read."
                    self.media_library_status.configure(text=note, text_color=GREEN)
                    self.render_media_library()
                elif kind == "dependency_progress":
                    _, phase, current, total, speed, detail = msg
                    progress = getattr(self, "home_dependency_progress", {}).get("ffmpeg")
                    label = getattr(self, "home_dependency_progress_text", {}).get("ffmpeg")
                    if progress:
                        if total > 0:
                            progress.set(min(1.0, current / total))
                        else:
                            progress.set(0)
                    if label:
                        if phase == "download":
                            current_mb = current / (1024 * 1024)
                            if total > 0:
                                total_mb = total / (1024 * 1024)
                                pct = min(100, current * 100 / total)
                                label.configure(
                                    text=f"Downloading: {pct:.1f}%  ·  {current_mb:.1f} / {total_mb:.1f} MB  ·  {speed / (1024 * 1024):.2f} MB/s"
                                )
                            else:
                                label.configure(
                                    text=f"Downloading: {current_mb:.1f} MB  ·  {speed / (1024 * 1024):.2f} MB/s"
                                )
                        elif phase == "extract":
                            if total > 0:
                                pct = min(100, current * 100 / total)
                                label.configure(text=f"Extracting: {pct:.1f}%  ·  {detail}")
                            else:
                                label.configure(text=detail)
                        else:
                            label.configure(text=detail)
                    status = getattr(self, "home_dependency_status", {}).get("ffmpeg")
                    if status:
                        status.configure(
                            text="Downloading…" if phase == "download" else
                                 "Extracting…" if phase == "extract" else "Checking…",
                            text_color=AMBER
                        )
                elif kind == "dependency_install_cancelled":
                    _, dependency, info = msg
                    self.dependency_installing = False
                    self.dependency_cancel_event = None
                    self.refresh_dependency_setup()
                    label = getattr(self, "home_dependency_progress_text", {}).get(dependency)
                    if label:
                        label.configure(text=info, text_color=AMBER)
                    progress = getattr(self, "home_dependency_progress", {}).get(dependency)
                    if progress:
                        progress.set(0)
                    cancel_button = getattr(self, "home_dependency_cancel", {}).get(dependency)
                    if cancel_button:
                        cancel_button.pack_forget()
                    button = getattr(self, "home_dependency_buttons", {}).get(dependency)
                    if button:
                        button.configure(state="normal", text="Install")
                    self.show_task_notification("Installation cancelled", info, success=False)
                elif kind == "dependency_install_done":
                    _, dependency, ok, info = msg
                    self.dependency_installing = False
                    self.dependency_cancel_event = None
                    if dependency == "yt_dlp" and ok:
                        try:
                            importlib.invalidate_caches()
                            globals()["yt_dlp"] = importlib.import_module("yt_dlp")
                        except Exception as import_error:
                            ok = False
                            info = f"Installed, but could not load yt-dlp: {import_error}"
                    if dependency == "ffmpeg" and ok:
                        configure_local_ffmpeg()
                    self.refresh_dependency_setup()
                    if hasattr(self, "setup_overall"):
                        self.setup_overall.configure(
                            text=info[:220],
                            text_color=GREEN if ok else RED
                        )
                    if not ok:
                        status_pair = getattr(self, "setup_status_labels", {}).get(dependency)
                        status = status_pair[0] if status_pair else getattr(
                            self, "home_dependency_status", {}
                        ).get(dependency)
                        button = status_pair[1] if status_pair else getattr(
                            self, "home_dependency_buttons", {}
                        ).get(dependency)
                        if status:
                            status.configure(text="Installation failed", text_color=RED)
                        if button:
                            button.configure(state="normal", text="Retry")
                    self.refresh_dependency_setup()
                    progress = getattr(self, "home_dependency_progress", {}).get(dependency)
                    progress_text = getattr(self, "home_dependency_progress_text", {}).get(dependency)
                    cancel_button = getattr(self, "home_dependency_cancel", {}).get(dependency)
                    if progress and ok:
                        progress.set(1)
                    if progress_text:
                        progress_text.configure(
                            text="Installed successfully." if ok else str(info)[:180],
                            text_color=GREEN if ok else RED
                        )
                    if cancel_button:
                        cancel_button.pack_forget()
                    self.show_task_notification(
                        "Setup complete" if ok else "Setup failed",
                        info, success=ok
                    )
                elif kind == "progress":
                    _, pct, speed, eta = msg
                    self.progress.set(pct)
                    self.percent_label.configure(text=f"{round(pct * 100)}%")
                    self.state_label.configure(
                        text="Transferring", text_color=CYAN)
                    self.stats_label.configure(
                        text=f"speed {speed}   eta {eta}")
                elif kind == "processing":
                    self.last_title = msg[1] or "file"
                    self.state_label.configure(
                        text="Processing", text_color=AMBER)
                    self.stats_label.configure(text="finalizing file")
                elif kind == "success":
                    self.progress.set(1)
                    self.percent_label.configure(text="100%")
                    self.state_label.configure(
                        text="Transfer complete", text_color=GREEN)
                    self.stats_label.configure(text="saved to your folder")
                    self.store.add_history(self.last_title or "file",
                                           self.current_format, str(self.save_dir))
                    self.refresh_recent()
                    self.on_download_complete()
                    self.show_task_notification(
                        "Download complete",
                        f"{self.last_title or 'Your media'} is ready in the download folder."
                    )
                elif kind == "cancelled":
                    self.state_label.configure(
                        text="Cancelled", text_color=AMBER)
                elif kind == "error":
                    self.state_label.configure(
                        text="Transfer failed", text_color=RED)
                    self.stats_label.configure(text=msg[1][:160])
                    self.show_task_notification(
                        "Download failed", str(msg[1])[:110], success=False
                    )
                elif kind == "karaoke_status":
                    _, status, color = msg
                    self.karaoke_status.configure(text=status[:220], text_color=color)
                elif kind == "karaoke_install_done":
                    _, ok, info = msg
                    self.karaoke_busy = False
                    self.karaoke_install_btn.configure(state="normal", text="Install AI Engine")
                    self.karaoke_engine_status.configure(
                        text=self.karaoke_engine_text(),
                        text_color=GREEN if ok else AMBER
                    )
                    self.karaoke_status.configure(
                        text=info[:220], text_color=GREEN if ok else RED
                    )
                    if ok and self.karaoke_source:
                        for button in (self.karaoke_remove_btn, self.karaoke_extract_btn,
                                       self.karaoke_both_btn):
                            button.configure(state="normal")
                elif kind == "karaoke_done":
                    _, generated, job_dir = msg
                    self.karaoke_busy = False
                    self.karaoke_progress.set(1)
                    self.karaoke_status.configure(
                        text=f"Finished. Tracks saved in: {Path(next(iter(generated.values()))).parent}",
                        text_color=GREEN
                    )
                    self.karaoke_show_outputs(generated)
                    self.karaoke_engine_status.configure(
                        text="Demucs AI engine is installed", text_color=GREEN)
                    self.karaoke_restore_buttons()
                    self.show_task_notification(
                        "Karaoke processing complete",
                        "Your vocal and instrumental tracks have been exported."
                    )
                elif kind == "karaoke_failed":
                    self.karaoke_busy = False
                    self.karaoke_progress.set(0)
                    self.karaoke_status.configure(
                        text=f"Karaoke processing failed: {msg[1][:180]}",
                        text_color=RED
                    )
                    self.karaoke_restore_buttons()
                    self.show_task_notification(
                        "Karaoke processing failed", str(msg[1])[:95], success=False
                    )
                elif kind == "file_inspector_inspect_done":
                    _, path_text, details, report, error = msg
                    self.inspector_inspect_btn.configure(state="normal")
                    if str(self.file_inspector_current_path or "") != path_text:
                        continue
                    if error:
                        self.inspector_status.configure(text=f"Inspection failed: {error[:180]}", text_color=RED)
                    else:
                        self.inspector_render_details(details)
                        self.inspector_set_media_text(report)
                        self.inspector_status.configure(text="Inspection complete. No file contents were changed.", text_color=GREEN)
                elif kind == "file_inspector_hash_done":
                    _, path_text, digest, error = msg
                    self.file_inspector_hash_busy = False
                    self.inspector_hash_btn.configure(state="normal", text="Calculate SHA-256")
                    if str(self.file_inspector_current_path or "") != path_text:
                        continue
                    if error:
                        self.inspector_hash_value.configure(text=f"Hash failed: {error[:180]}", text_color=RED)
                        self.inspector_status.configure(text="Could not calculate SHA-256.", text_color=RED)
                    else:
                        self.inspector_hash_value.configure(text=digest, text_color=TEXT)
                        self.inspector_status.configure(text="SHA-256 calculated successfully.", text_color=GREEN)
                elif kind == "media_convert_done":
                    _, ok, info = msg
                    self.convert_busy = False
                    self.convert_btn.configure(state="normal")
                    self.convert_progress.set(1 if ok else 0)
                    if ok:
                        self.convert_status.configure(text=f"Saved: {info}", text_color=GREEN)
                        self.show_task_notification("Conversion complete", Path(info).name, success=True)
                    else:
                        self.convert_status.configure(
                            text=f"Conversion failed: {str(info)[:170]}", text_color=RED)
                        self.show_task_notification("Conversion failed", str(info)[:100], success=False)
                elif kind == "convert_done":
                    _, ok, info, origin = msg
                    if origin == "files":
                        self.fm_busy = False
                        if ok:
                            self.fm_say(f"Saved {Path(info).name}", GREEN)
                        else:
                            self.fm_say(f"Conversion failed: {info[:140]}", RED)
                        self.refresh_files()
                        self.show_task_notification(
                            "Conversion complete" if ok else "Conversion failed",
                            Path(info).name if ok else str(info)[:95],
                            success=ok
                        )
                    else:
                        self.convert_btn.configure(state="normal")
                        if ok:
                            self.convert_status.configure(
                                text=f"Saved: {info}", text_color=GREEN)
                        else:
                            self.convert_status.configure(
                                text=f"Conversion failed: {info[:160]}", text_color=RED)
                        self.show_task_notification(
                            "Conversion complete" if ok else "Conversion failed",
                            Path(info).name if ok else str(info)[:95],
                            success=ok
                        )
                elif kind == "search_done":
                    _, query, results = msg
                    self.searching = False
                    self.search_btn.configure(state="normal", text="Search")
                    if results:
                        self.search_status.configure(
                            text=f"{len(results)} results for '{query}'", text_color=MUTED)
                    else:
                        self.search_status.configure(text="No results found.", text_color=AMBER)
                    self.fill_results(results, "No videos found for this search")
                    self.show_task_notification(
                        "Search finished",
                        f"{len(results)} result(s) found for {query}."
                    )
                elif kind == "search_failed":
                    self.searching = False
                    self.search_btn.configure(state="normal", text="Search")
                    self.search_status.configure(
                        text=f"Search failed: {msg[1][:160]}", text_color=RED)
                    self.fill_results([], "Search failed. Check your internet connection.")
                    self.show_task_notification(
                        "Search failed", str(msg[1])[:110], success=False
                    )
                elif kind == "adobe_status":
                    self.adobe_statuses = msg[1]
                    self.fm_update_adobe()
                elif kind == "adobe_result":
                    self.fm_handle_import_result(msg[1])
                elif kind == "adobe_expired":
                    self.fm_handle_import_expired(msg[1])
                elif kind == "adobe_setup":
                    self.fm_handle_setup(msg[1])
                elif kind == "adobe_setup_failed":
                    self.fm_say(f"Adobe panel setup failed: {msg[1]}", RED)
                elif kind == "adobe_signed_setup":
                    self.fm_handle_signed_setup(msg[1])
                elif kind == "adobe_notice":
                    self.fm_say(msg[1], CYAN if msg[2] == "cyan" else AMBER)
                elif kind == "adobe_panel":
                    event = msg[1]
                    label = ("Premiere Pro" if event.get("host") == "premiere"
                             else "After Effects")
                    if event.get("type") == "panel_connected":
                        self.fm_say(f"{label} panel connected.", GREEN)
                    else:
                        self.fm_say(f"{label} panel closed.", AMBER)
                elif kind == "ai_image_done":
                    self.ai_image_generate_btn.configure(state="normal", text="✦ Generate image")
                    self._show_ai_image_result(msg[1])
                    self.show_task_notification("AI image generated", Path(msg[1]).name)
                elif kind == "ai_image_failed":
                    self.ai_image_generate_btn.configure(state="normal", text="✦ Generate image")
                    self.ai_image_status.configure(text=f"Generation failed: {str(msg[1])[:220]}", text_color=RED)
                    self.show_task_notification("AI image generation failed", str(msg[1])[:90], success=False)
                elif kind == "done":
                    self.downloading = False
                    self.start_btn.configure(
                        state="normal", text="Start download")
                    self.cancel_btn.configure(state="disabled")
                    self.pong.pause()
                    self.pong.draw()
                    self.queue_running = False
                    if self.download_queue:
                        self.after(650, self.start_next_queued_download)
                    else:
                        self.refresh_download_queue()
        except queue.Empty:
            pass
        self.after(100, self.process_queue)


if __name__ == "__main__":
    app = TickMediaDownloader()
    if len(sys.argv) > 1:
        incoming = Path(sys.argv[1].strip('"')).expanduser()
        if incoming.is_file() and media_kind(incoming):
            app.after(500, lambda item=incoming: (app.show_page("player"), app.player_select_path(item)))
    app.mainloop()
