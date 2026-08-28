#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hotspot Monitor
---------------
A lightweight Windows utility that monitors internet data usage while
connected to a phone hotspot. Runs as a small always-on-top pill overlay
plus a Windows System Tray icon.

Requirements:
    pip install psutil pystray Pillow
"""

import json
import os
import socket
import sys
import threading
import time
from datetime import date

import psutil

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
APP_NAME = "Hotspot Monitor"
POLL_INTERVAL = 1.5          # seconds between network stat updates
DATA_FILE_NAME = "hotspot_monitor_data.json"
HOTSPOT_HINTS = ("wi-fi", "wifi", "wlan", "wireless")   # adapter name hints

# Colors for the dark modern UI
COL_BG          = "#1e1e1e"   # main pill background
COL_BG_EXPANDED = "#232323"   # expanded panel background
COL_BORDER      = "#3a3a3a"   # subtle border
COL_TEXT        = "#e8e8e8"   # main text
COL_DIM         = "#9a9a9a"   # secondary / labels
COL_ACCENT      = "#4fc3f7"   # accent (blue)
COL_EMOJI_BG    = "#2b2b2b"   # pill icon background
COL_LOCK        = "#7fb069"   # lock button when locked (green)
COL_LOCK_UNLOCK = "#e0a458"   # lock button when unlocked (amber)

# ---------------------------------------------------------------------------
# Data persistence
# ---------------------------------------------------------------------------

def get_data_file_path():
    """Return the path of the local data file (next to the script)."""
    try:
        base = os.path.dirname(os.path.abspath(__file__))
    except Exception:
        base = os.getcwd()
    return os.path.join(base, DATA_FILE_NAME)


def load_data():
    """Load saved usage data from disk. Returns a dict with sane defaults."""
    default = {
        "today_date": date.today().isoformat(),
        "today_download": 0.0,
        "today_upload": 0.0,
        "session_download": 0.0,
        "session_upload": 0.0,
        "selected_adapter": "",
        "window_position": None,   # (x, y) of the pill
        "locked": True,            # True = overlay cannot be dragged
        "adapter_stats": {},       # saved per-adapter usage for session calc
    }
    path = get_data_file_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            stored = json.load(f)
        if not isinstance(stored, dict):
            stored = {}
        merged = dict(default)
        merged.update(stored)
        # Reset the daily counter if a new day has begun.
        if merged["today_date"] != date.today().isoformat():
            merged["today_date"] = date.today().isoformat()
            merged["today_download"] = 0.0
            merged["today_upload"] = 0.0
            merged.pop("adapter_stats", None)
            merged["adapter_stats"] = {}
        return merged
    except FileNotFoundError:
        return default
    except Exception:
        # If the file is corrupt, start fresh rather than crash.
        return default


def save_data(data):
    """Persist the given usage data dict to disk."""
    try:
        path = get_data_file_path()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        # Non-fatal: we just couldn't save this time.
        pass


# ---------------------------------------------------------------------------
# Network helpers
# ---------------------------------------------------------------------------

def _friendly_bytes(num):
    """Convert a byte count into a compact human readable string.

    e.g. 1291845632 -> "1.2GB", 85983232 -> "82MB"
    """
    if num is None or num < 0:
        return "0B"
    value = float(num)
    units = ["B", "KB", "MB", "GB", "TB"]
    unit = units[0]
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            break
        value /= 1024.0
    if unit == "B":
        return f"{int(value)}{unit}"
    if value >= 100.0:
        return f"{value:.0f}{unit}"
    if value >= 10.0:
        return f"{value:.1f}{unit}"
    return f"{value:.2f}{unit}"


def _friendly_speed(bytes_per_second):
    """Convert a byte rate into a compact human readable speed string."""
    return _friendly_bytes(bytes_per_second) + "/s"


def get_net_io_counters():
    """Return a dict of {adapter: (bytes_sent, bytes_recv)} for all adapters.

    Only physical / Wi-Fi style adapters are included (skips loopback and
    virtual adapters) to keep things lightweight and meaningful.
    """
    try:
        counters = psutil.net_io_counters(pernic=True)
    except Exception:
        return {}
    result = {}
    for name, io in counters.items():
        lower = name.lower()
        if "loopback" in lower or "bluetooth" in lower:
            continue
        if any(x in lower for x in ("virtual", "tap", "tun", "docker",
                                    "vmware")):
            continue
        result[name] = (io.bytes_sent, io.bytes_recv)
    return result


def _guess_hotspot_adapter(adapters):
    """Pick the most likely hotspot adapter, or the busiest one."""
    if not adapters:
        return None
    # 1) Prefer one matching common hotspot / Wi-Fi hints.
    for name in adapters:
        lower = name.lower()
        if any(hint in lower for hint in HOTSPOT_HINTS) and \
           not any(x in lower for x in ("ethernet", "lan")):
            return name
    # 2) Otherwise fall back to the adapter with the most traffic.
    chosen = max(adapters, key=lambda n: adapters[n][0] + adapters[n][1])
    return chosen


class NetworkMonitor:
    """Poll network counters and compute totals + speeds.

    This samples counters once per poll interval and derives deltas itself,
    so it never inspects individual packets.
    """

    def __init__(self, data):
        self.data = data

        self._last = {}                 # adapter -> (sent, recv)
        self._last_time = None
        self._adapter = data.get("selected_adapter") or None

        self.session_download = float(data.get("session_download", 0.0))
        self.session_upload = float(data.get("session_upload", 0.0))
        self.today_download = float(data.get("today_download", 0.0))
        self.today_upload = float(data.get("today_upload", 0.0))

        # Baseline counters per adapter so the session counter can be derived
        # even across restarts (based on difference from first observed value).
        self._baseline = {}
        for name, (sent, recv) in (data.get("adapter_stats") or {}).items():
            self._baseline[name] = (float(sent), float(recv))

        self.adapter = None
        self.adapters = {}
        self.download_speed = 0.0
        self.upload_speed = 0.0

        self._refresh_adapter()

    # -- adapter selection -------------------------------------------------
    def _refresh_adapter(self, select=None):
        self.adapters = get_net_io_counters()
        if select and select in self.adapters:
            self.adapter = select
            self.data["selected_adapter"] = select
            return
        if self.adapter in self.adapters:
            return  # already valid
        # Not valid anymore (or none set): guess again.
        self.adapter = _guess_hotspot_adapter(self.adapters)
        self.data["selected_adapter"] = self.adapter or ""

    def list_adapters(self):
        """Return a list of currently visible adapter names."""
        return list(self.adapters.keys())

    def set_adapter(self, name):
        """Manually override the monitored adapter."""
        self.adapter = name
        self.data["selected_adapter"] = name or ""
        self._baseline.clear()
        self.poll()

    # -- data -------------------------------------------------------------
    def poll(self):
        """Sample counters, compute deltas / speeds, update totals.

        Returns True if the poll produced fresh data, False otherwise.
        """
        adapters = get_net_io_counters()
        self.adapters = adapters

        # Keep adapter selection valid.
        if self.adapter not in adapters:
            self._refresh_adapter()

        now = time.monotonic()
        if self.adapter and self.adapter in adapters:
            sent, recv = adapters[self.adapter]
        else:
            sent = recv = 0

        # Handle the very first poll / establish a baseline.
        first_base = self._baseline.get(self.adapter) if self.adapter else None
        if first_base is None and self.adapter:
            self._baseline[self.adapter] = (sent, recv)
            first_base = (sent, recv)
            self.session_upload = 0.0
            self.session_download = 0.0

        # Speed calculation from delta between polls.
        prev = self._last.get(self.adapter) if self.adapter else None
        if prev is not None and self._last_time is not None:
            dt = now - self._last_time
            if dt > 0:
                prev_sent, prev_recv = prev
                self.upload_speed = max(0.0, (sent - prev_sent) / dt)
                self.download_speed = max(0.0, (recv - prev_recv) / dt)
            else:
                self.upload_speed = 0.0
                self.download_speed = 0.0
        else:
            self.upload_speed = 0.0
            self.download_speed = 0.0

        if self.adapter:
            self._last[self.adapter] = (sent, recv)
        self._last_time = now

        # Update session totals based on baseline difference.
        if self.adapter and first_base is not None:
            base_sent, base_recv = first_base
            self.session_upload = max(0.0, sent - base_sent)
            self.session_download = max(0.0, recv - base_recv)

        # Update today counters based on current speed (accumulate deltas).
        self.today_download += self.download_speed * POLL_INTERVAL
        self.today_upload += self.upload_speed * POLL_INTERVAL

        # Daily rollover.
        if self.data.get("today_date") != date.today().isoformat():
            self._rollover_day()

        self._persist()
        return True

    def _rollover_day(self):
        self.today_download = 0.0
        self.today_upload = 0.0
        self.data["today_date"] = date.today().isoformat()

    def _persist(self):
        self.data["today_date"] = date.today().isoformat()
        self.data["today_download"] = self.today_download
        self.data["today_upload"] = self.today_upload
        self.data["session_download"] = self.session_download
        self.data["session_upload"] = self.session_upload
        # Persist baselines so session counters survive a restart.
        self.data["adapter_stats"] = {
            name: [round(s, 3), round(r, 3)]
            for name, (s, r) in self._baseline.items()
        }
        save_data(self.data)


# ---------------------------------------------------------------------------
# Tkinter overlay UI
# ---------------------------------------------------------------------------
import tkinter as tk


class MonitorOverlay:
    """The small always-on-top pill overlay (plus optional expanded panel)."""

    def __init__(self, monitor, on_hide, root=None):
        self.monitor = monitor
        self.on_hide = on_hide           # callback (called when hiding to tray)
        self.expanded = False
        self.drag_offset = None
        # Locked by default so the pill/panel never moves unless unlocked.
        self.locked = bool(monitor.data.get("locked", True))

        if root is None:
            self.root = tk.Tk()
        else:
            self.root = root
        self.root.withdraw()

        self._setup_window()
        self._build_pill()
        self._build_panel()
        self._refresh_lock_buttons()

        self._last_pos = monitor.data.get("window_position")
        if self._last_pos:
            self._place_at(*self._last_pos)
        else:
            self._place_top_right()

        self.root.after(int(POLL_INTERVAL * 1000), self._tick)

    # -- window setup ------------------------------------------------------
    def _setup_window(self):
        try:
            self.root.overrideredirect(True)          # borderless
            self.root.attributes("-topmost", True)     # always on top
        except Exception:
            pass
        try:
            # Remove from taskbar (may be silently ignored on some builds).
            self.root.attributes("-toolwindow", True)
        except Exception:
            pass
        self.root.configure(bg=COL_BG)

    # -- pill --------------------------------------------------------------
    def _build_pill(self):
        self.pill = tk.Frame(
            self.root, bg=COL_BG, padx=10, pady=6,
            highlightthickness=1, highlightbackground=COL_BORDER,
        )
        self.icon_lbl = tk.Label(
            self.pill, text="📱", bg=COL_EMOJI_BG, fg=COL_TEXT,
            font=("Segoe UI Emoji", 10), padx=4, pady=2,
        )
        self.usage_lbl = tk.Label(
            self.pill,
            text="↓ 0B  ↑ 0B",
            bg=COL_BG, fg=COL_TEXT,
            font=("Consolas", 9, "bold"),
        )
        self.icon_lbl.pack(side="left", padx=(0, 6))
        self.usage_lbl.pack(side="left")
        self.lock_btn = tk.Label(
            self.pill, text="🔒", bg=COL_BG, fg=COL_LOCK,
            font=("Segoe UI Emoji", 9), cursor="hand2", padx=(8, 0),
        )
        self.lock_btn.pack(side="left")
        self.pill.pack(side="top", anchor="ne")

        # Interaction: click toggles expand, drag to move (when unlocked).
        for widget in (self.pill, self.icon_lbl, self.usage_lbl):
            widget.bind("<Button-1>", self._on_press)
            widget.bind("<B1-Motion>", self._on_drag)
            widget.bind("<ButtonRelease-1>", self._on_release)
            widget.bind("<Button-3>", self._on_right_click)
        # Lock button only toggles the lock (never starts a drag/toggle).
        self.lock_btn.bind("<Button-1>", lambda e: self._toggle_lock())

    # -- expanded panel ----------------------------------------------------
    def _build_panel(self):
        self.panel = tk.Frame(
            self.root, bg=COL_BG_EXPANDED, padx=12, pady=10,
            highlightthickness=1, highlightbackground=COL_BORDER,
        )
        # Header
        header = tk.Frame(self.panel, bg=COL_BG_EXPANDED)
        header.pack(fill="x")
        title = tk.Label(
            header, text="📱 HOTSPOT", bg=COL_BG_EXPANDED,
            fg=COL_TEXT, font=("Segoe UI", 9, "bold"), anchor="w",
        )
        title.pack(side="left")
        close_btn = tk.Label(
            header, text="✕", bg=COL_BG_EXPANDED, fg=COL_DIM,
            font=("Segoe UI", 9), cursor="hand2", padx=4,
        )
        close_btn.pack(side="right")
        close_btn.bind("<Button-1>", lambda e: self.hide())
        self.lock_btn_panel = tk.Label(
            header, text="🔒", bg=COL_BG_EXPANDED, fg=COL_LOCK,
            font=("Segoe UI Emoji", 9), cursor="hand2", padx=6,
        )
        self.lock_btn_panel.pack(side="right")
        self.lock_btn_panel.bind("<Button-1>", lambda e: self._toggle_lock())

        # Separator
        sep = tk.Frame(self.panel, bg=COL_BORDER, height=1)
        sep.pack(fill="x", pady=(6, 8))

        # Data rows
        self._dl_lbl = self._row("↓ Download", "0 B")
        self._ul_lbl = self._row("↑ Upload", "0 B")
        self._sep2 = tk.Frame(self.panel, bg=COL_BORDER, height=1)
        self._sep2.pack(fill="x", pady=6)
        self._dls_lbl = self._row("↓ Speed", "0 B/s")
        self._uls_lbl = self._row("↑ Speed", "0 B/s")
        self._sep3 = tk.Frame(self.panel, bg=COL_BORDER, height=1)
        self._sep3.pack(fill="x", pady=6)
        self._sess_lbl = self._row("Session", "0 B")
        self._today_lbl = self._row("Today", "0 B")

        # Adapter label + change option
        self._adapter_lbl = tk.Label(
            self.panel, text="", bg=COL_BG_EXPANDED, fg=COL_DIM,
            font=("Segoe UI", 8), anchor="w", justify="left",
        )
        self._adapter_lbl.pack(fill="x", pady=(6, 0))
        self._change_lbl = tk.Label(
            self.panel, text="Click to switch adapter",
            bg=COL_BG_EXPANDED, fg=COL_ACCENT, cursor="hand2",
            font=("Segoe UI", 8, "underline"), anchor="w",
        )
        self._change_lbl.pack(fill="x")
        self._change_lbl.bind("<Button-1>", self._cycle_adapter)

        for widget in (self.panel, title, sep, self._sep2, self._sep3,
                       self._adapter_lbl, self._change_lbl,
                       self._dl_lbl, self._ul_lbl, self._dls_lbl,
                       self._uls_lbl, self._sess_lbl, self._today_lbl):
            widget.bind("<Button-1>", self._on_press)
            widget.bind("<B1-Motion>", self._on_drag)
            widget.bind("<ButtonRelease-1>", self._on_release)

    def _row(self, label, value):
        row = tk.Frame(self.panel, bg=COL_BG_EXPANDED)
        row.pack(fill="x", pady=1)
        lbl = tk.Label(
            row, text=label, bg=COL_BG_EXPANDED, fg=COL_DIM,
            font=("Segoe UI", 9), anchor="w",
        )
        lbl.pack(side="left")
        val = tk.Label(
            row, text=value, bg=COL_BG_EXPANDED, fg=COL_TEXT,
            font=("Consolas", 9, "bold"), anchor="e",
        )
        val.pack(side="right")
        return val

    # -- placement ---------------------------------------------------------
    def _screen_geometry(self):
        try:
            w = self.root.winfo_screenwidth()
            h = self.root.winfo_screenheight()
            return w, h
        except Exception:
            return 1920, 1080

    def _place_top_right(self):
        sw, sh = self._screen_geometry()
        self.root.update_idletasks()
        try:
            ow = self.root.winfo_width()
            oh = self.root.winfo_height()
        except Exception:
            ow, oh = 180, 40
        margin = 12
        x = sw - ow - margin
        y = margin
        self.root.geometry(f"+{int(x)}+{int(y)}")

    def _place_at(self, x, y):
        try:
            self.root.geometry(f"+{int(x)}+{int(y)}")
        except Exception:
            self._place_top_right()

    def show(self):
        """Show the overlay (pill only, collapsed)."""
        self.expanded = False
        self._show_pill()
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)

    def hide(self):
        """Hide the overlay to the tray (does NOT exit the app)."""
        self._remember_position()
        self.root.withdraw()
        if self.on_hide:
            self.on_hide()

    def _show_pill(self):
        self.panel.pack_forget()
        self.pill.pack(side="top", anchor="ne")

    def _show_panel(self):
        self.pill.pack_forget()
        self.panel.pack(side="top", anchor="ne")

    def toggle(self):
        if self.expanded:
            # Collapse back to the pill.
            self.expanded = False
            self._show_pill()
        else:
            self.expanded = True
            self._show_panel()
        self.root.update_idletasks()

    # -- drag / click handling ---------------------------------------------
    def _on_press(self, event):
        if self.locked:
            # Locked: don't start a drag, but still allow a click-to-toggle.
            self.drag_offset = None
            return
        self.drag_offset = (
            event.x_root - self.root.winfo_x(),
            event.y_root - self.root.winfo_y(),
        )

    def _on_drag(self, event):
        if self.locked or not self.drag_offset:
            # Locked: nothing moves.
            return
        x = event.x_root - self.drag_offset[0]
        y = event.y_root - self.drag_offset[1]
        self.root.geometry(f"+{int(x)}+{int(y)}")

    def _on_release(self, event):
        # A click (no significant movement) toggles expand/collapse.
        moved = False
        if self.drag_offset:
            dx = abs(event.x_root -
                     (self.root.winfo_x() + self.drag_offset[0]))
            dy = abs(event.y_root -
                     (self.root.winfo_y() + self.drag_offset[1]))
            if dx > 5 or dy > 5:
                moved = True
        self.drag_offset = None
        if not moved:
            self.toggle()
        self._remember_position()

    def _toggle_lock(self, _event=None):
        """Toggle the locked state and persist it."""
        self.locked = not self.locked
        self.monitor.data["locked"] = self.locked
        self._refresh_lock_buttons()

    def _refresh_lock_buttons(self):
        """Update the lock button icons/colors on the pill and panel."""
        if self.locked:
            icon, color = "🔒", COL_LOCK
        else:
            icon, color = "🔓", COL_LOCK_UNLOCK
        if hasattr(self, "lock_btn"):
            self.lock_btn.config(text=icon, fg=color)
        if hasattr(self, "lock_btn_panel"):
            self.lock_btn_panel.config(text=icon, fg=color)

    def _on_right_click(self, event):
        # Right-click on the overlay hides it to the tray.
        self.hide()

    def _remember_position(self):
        try:
            x = self.root.winfo_x()
            y = self.root.winfo_y()
            self.monitor.data["window_position"] = [x, y]
        except Exception:
            pass

    # -- adapter switching -------------------------------------------------
    def _cycle_adapter(self, _event=None):
        names = self.monitor.list_adapters()
        if not names:
            return
        current = self.monitor.adapter
        idx = names.index(current) if current in names else -1
        next_name = names[(idx + 1) % len(names)]
        self.monitor.set_adapter(next_name)
        self.update()

    # -- periodic update ----------------------------------------------------
    def update(self):
        """Refresh all displayed values from the monitor."""
        m = self.monitor
        self.usage_lbl.config(
            text=f"↓ {_friendly_bytes(m.today_download)}  "
                 f"↑ {_friendly_bytes(m.today_upload)}"
        )
        self._dl_lbl.config(text=_friendly_bytes(m.today_download))
        self._ul_lbl.config(text=_friendly_bytes(m.today_upload))
        self._dls_lbl.config(text=_friendly_speed(m.download_speed))
        self._uls_lbl.config(text=_friendly_speed(m.upload_speed))
        self._sess_lbl.config(
            text=_friendly_bytes(m.session_download + m.session_upload))
        self._today_lbl.config(
            text=_friendly_bytes(m.today_download + m.today_upload))
        adapter_name = m.adapter or "No adapter"
        self._adapter_lbl.config(text=f"Adapter: {adapter_name}")

    def _tick(self):
        try:
            self.monitor.poll()
            if self.root.state() != "withdrawn":
                self.update()
        except Exception:
            pass
        try:
            self.root.after(int(POLL_INTERVAL * 1000), self._tick)
        except Exception:
            pass

    def close(self):
        """Clean shutdown of the Tk window."""
        self._remember_position()
        try:
            self.root.destroy()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# System Tray icon
# ---------------------------------------------------------------------------

def _make_tray_image():
    """Build a small 📱-style tray icon image from scratch (no external assets)."""
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Phone silhouette
    d.rounded_rectangle((10, 8, 54, 56), radius=10, fill=(79, 195, 247, 255))
    # Screen
    d.rounded_rectangle((17, 16, 47, 48), radius=4, fill=(30, 30, 30, 255))
    # Home button
    d.ellipse((29, 49, 35, 55), fill=(30, 30, 30, 255))
    # Status dots on screen (network activity hints)
    d.ellipse((21, 21, 25, 25), fill=(255, 255, 255, 255))
    d.ellipse((29, 31, 31, 33), fill=(120, 220, 120, 255))
    return img


def start_tray(monitor, overlay, on_exit_callback, on_toggle_show):
    """
    Start the system tray icon in a background thread.

    Returns (thread, icon) so the caller can keep a reference.
    """
    import pystray
    from pystray import MenuItem as Item

    tray_image = _make_tray_image()

    def toggle_show(_icon, _item=None):
        if overlay.root.state() == "withdrawn":
            overlay.show()
            on_toggle_show(True)
        else:
            overlay.hide()

    def start_with_windows(icon, item):
        enable = not item.checked
        set_autostart(enable)

    def do_exit(icon, item):
        on_exit_callback(icon)

    menu = pystray.Menu(
        Item("📱 Hotspot Monitor", None, enabled=False),
        Item("Show / Hide Monitor", toggle_show),
        pystray.Menu.SEPARATOR,
        Item("Start with Windows", start_with_windows,
             checked=lambda item: autostart_enabled()),
        pystray.Menu.SEPARATOR,
        Item("Exit", do_exit),
    )

    icon = pystray.Icon(
        "hotspot_monitor",
        tray_image,
        "Hotspot Monitor",
        menu,
    )

    thread = threading.Thread(target=icon.run, daemon=True)
    thread.start()
    return thread, icon


# ---------------------------------------------------------------------------
# Start with Windows (registry based)
# ---------------------------------------------------------------------------

def _app_command():
    """Return the command used to launch this script (with pythonw)."""
    script = os.path.abspath(__file__)
    # Use pythonw.exe if available so no console window appears.
    python = sys.executable
    base = os.path.dirname(python)
    pythonw = os.path.join(base, "pythonw.exe")
    if os.path.exists(pythonw):
        python = pythonw
    return f'"{python}" "{script}"'


def autostart_enabled():
    """Return True if the app is configured to auto-start with Windows."""
    import winreg
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_QUERY_VALUE)
        try:
            winreg.QueryValueEx(key, APP_NAME)
            return True
        except FileNotFoundError:
            return False
    except Exception:
        return False


def set_autostart(enable):
    """Enable/disable starting with Windows (stored per-user in registry)."""
    import winreg
    key_name = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name, 0,
                             winreg.KEY_SET_VALUE)
        if enable:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ,
                              _app_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Main application
# ---------------------------------------------------------------------------
_LOCK_SOCKET = None


def _acquire_single_instance():
    """Return True if no other instance is already running, else False."""
    global _LOCK_SOCKET
    LOCK_PORT = 7891
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", LOCK_PORT))
        s.listen(1)
        _LOCK_SOCKET = s   # keep reference open for process lifetime
        return True
    except OSError:
        # Port already in use -> another instance is running.
        return False


def main():
    if not _acquire_single_instance():
        return

    data = load_data()
    monitor = NetworkMonitor(data)

    app = tk.Tk()
    overlay = MonitorOverlay(monitor, on_hide=lambda: None, root=app)
    overlay.show()

    def exit_app(icon=None, _item=None):
        """Persist everything and shut down cleanly (only via tray Exit)."""
        try:
            monitor.poll()
        except Exception:
            pass
        overlay.close()
        try:
            if icon is not None:
                icon.stop()
        except Exception:
            pass
        os._exit(0)

    _tray_thread, _tray_icon = start_tray(
        monitor, overlay,
        on_exit_callback=exit_app,
        on_toggle_show=lambda visible: None,
    )

    try:
        app.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            monitor.poll()
        except Exception:
            pass
        save_data(monitor.data)
        try:
            _tray_icon.stop()
        except Exception:
            pass


if __name__ == "__main__":
    main()
