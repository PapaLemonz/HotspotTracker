# 📱 Hotspot Monitor

A lightweight Windows (10/11) utility that monitors your laptop's internet
data usage while connected to your **phone's hotspot**. It runs as a tiny,
always-on-top pill overlay in the top-right corner of your screen plus a
Windows System Tray icon.

## Features

- **Tiny pill overlay** at the top-right, dark modern look, always on top.
  ```
  [📱 ↓ 1.2GB ↑82MB]
  ```
- **Click the pill** to expand a panel with download/upload, live speeds,
  session and daily totals.
- **Drag** the pill anywhere; its position is remembered across restarts.
- Runs in the **System Tray** (hidden icons `^` area near the clock).
- Only exits when you choose **Exit** from the tray menu — closing/hiding
  the overlay never terminates the app.
- Tracks: downloaded, uploaded, total, live up/down speed, session usage,
  and **today's** usage.
- **Daily counter auto-resets** at midnight.
- Usage is **saved to disk** so restarting doesn't lose the daily tally.
- Optionally **start with Windows** (via tray menu).
- Low CPU/RAM: samples network counters only ~once per 1.5 s using `psutil`.

## Requirements / Dependencies

Install Python 3.8+ first (from https://www.python.org — tick *Add Python to
PATH* during install). Then open a Command Prompt in this folder and run:

```bat
pip install -r requirements.txt
```

This installs:

| Package    | Purpose                                    |
|------------|--------------------------------------------|
| `psutil`   | Network interface statistics                |
| `pystray`  | System tray icon + menu                    |
| `Pillow`   | Draw the tray icon image                   |

## Running

Double-click **`start_hotspot_monitor.bat`**, or run:

```bat
python hotspot_monitor.py
```

The small pill will appear at the top-right. The app also lives in the
System Tray (look for the 📱 icon behind the `^` arrow near the clock).

> **Tip:** To avoid a console window entirely, launch with `pythonw` instead
> of `python`:
> ```bat
> pythonw hotspot_monitor.py
> ```
> The tray **"Exit"** and the single-instance check still work the same.

## Usage

- **Left-click the pill** → expand / collapse the detail panel.
- **Drag** the pill → move it (position is saved) — only when **unlocked**.
- **🔒 / 🔓 lock button** (on the pill and in the panel header) → toggle the
  overlay between **locked** (default) and **unlocked**. When locked, the
  overlay stays in place and can't be dragged; a simple click still
  expands/collapses, and the right-click/✕ hide still works. Your lock
  choice is remembered across restarts.
- **Right-click the pill** → hide it to the tray.
- **`✕`** on the expanded panel → hide to the tray (does **not** exit).
- **Tray icon left-click** → show / hide the monitor.
- **Tray icon right-click** → menu:
  ```
  📱 Hotspot Monitor
  Show / Hide Monitor
  ────────────────
  Start with Windows
  ────────────────
  Exit
  ```
- In the expanded panel, **"Click to switch adapter"** cycles through the
  detected network adapters if Windows reports more than one (the app
  auto-selects the most likely hotspot / Wi-Fi adapter, or the busiest one).

## Data file

Usage is stored next to the script in **`hotspot_monitor_data.json`**
(daily totals, session baselines, chosen adapter, pill position, and the
lock state).

## Starting automatically with Windows

Two ways:

1. **From the tray menu:** right-click the tray icon → **"Start with
   Windows"** (adds a per-user Run registry entry; run again to disable).
2. **Manually:** press <kbd>Win</kbd>+<kbd>R</kbd>, type
   `shell:startup`, and drop a shortcut to this folder's
   `start_hotspot_monitor.bat` into the Startup folder.

The app will then launch in the background at login with the pill visible.

## Notes / Limitations

- Data monitoring is **total per adapter**, not packet inspection — it
  measures how much the chosen Wi-Fi adapter transfers. For accurate hotspot
  numbers, make sure the pill's selected adapter is the one connecting to
  your phone's hotspot (use **"Click to switch adapter"** to verify).
- The optional `-toolwindow` attribute hides the taskbar button on most
  Windows builds; if you ever see a taskbar entry it can be hidden with the
  tray **Show / Hide** option.
- Rounded corners on a fully transparent Tk window are not reliably
  supported by Tkinter on all systems, so the pill uses a subtle dark
  border instead (kept as a tiny frame — no GPU overhead).

## Project files

- `hotspot_monitor.py` — the application
- `requirements.txt` — Python dependencies
- `start_hotspot_monitor.bat` — launcher
- `README.md` — this file
