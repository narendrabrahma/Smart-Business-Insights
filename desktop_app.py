"""Windows desktop application launcher for Smart Business Insights."""
from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
ICON_PATH = ROOT / "assets" / "app_icon.ico"
INDEX_PATH = ROOT / "index.py"
LOG_DIR = Path(os.environ.get("LOCALAPPDATA", str(ROOT))) / "SmartBusinessInsights"


def find_free_port(preferred: int = 8520, limit: int = 40) -> int:
    """Return an available loopback TCP port, preferring `preferred`."""
    for port in range(preferred, preferred + limit):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def find_app_browser() -> str | None:
    """Locate Microsoft Edge or Google Chrome on Windows for standalone app mode."""
    for cmd in ("msedge", "chrome"):
        hit = shutil.which(cmd)
        if hit:
            return hit

    local_app = os.environ.get("LOCALAPPDATA", "")
    prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    prog = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidates = [
        Path(prog_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(prog) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(local_app) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(prog) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(prog_x86) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def wait_for_server(port: int, server_proc: subprocess.Popen, timeout: float = 35.0) -> bool:
    """Poll Streamlit's local health endpoint until HTTP 200 or server exit."""
    url = f"http://127.0.0.1:{port}/_stcore/health"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server_proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(0.25)
    return False


def terminate_process(proc: subprocess.Popen | None) -> None:
    """Gracefully stop a child subprocess and force-kill if it hangs."""
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _show_splash(port: int, server_proc: subprocess.Popen, timeout: float = 35.0) -> bool:
    """Display a lightweight dark-navy startup splash while the local server initializes."""
    ready = False
    try:
        root = tk.Tk()
    except tk.TclError:
        return wait_for_server(port, server_proc, timeout=timeout)

    root.title("Smart Business Insights")
    root.overrideredirect(True)
    root.configure(bg="#0B1220")
    width, height = 380, 148
    sx = (root.winfo_screenwidth() - width) // 2
    sy = (root.winfo_screenheight() - height) // 2
    root.geometry(f"{width}x{height}+{sx}+{sy}")
    if ICON_PATH.exists():
        try:
            root.iconbitmap(default=str(ICON_PATH))
        except tk.TclError:
            pass

    frame = tk.Frame(root, bg="#111C31", highlightbackground="#2563EB", highlightthickness=1)
    frame.pack(fill="both", expand=True, padx=1, pady=1)
    tk.Label(
        frame,
        text="Smart Business Insights",
        font=("Segoe UI", 14, "bold"),
        fg="#F1F5F9",
        bg="#111C31",
    ).pack(pady=(28, 6))
    status_lbl = tk.Label(
        frame,
        text="Starting local offline analytics workspace...",
        font=("Segoe UI", 10),
        fg="#94A3B8",
        bg="#111C31",
    )
    status_lbl.pack(pady=(0, 16))
    bar = tk.Frame(frame, bg="#2563EB", height=3, width=220)
    bar.pack()

    deadline = time.monotonic() + timeout
    health_url = f"http://127.0.0.1:{port}/_stcore/health"

    def _poll():
        nonlocal ready
        if server_proc.poll() is not None:
            root.destroy()
            return
        try:
            with urllib.request.urlopen(health_url, timeout=0.6) as resp:
                if resp.status == 200:
                    ready = True
                    root.destroy()
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        if time.monotonic() >= deadline:
            root.destroy()
            return
        root.after(200, _poll)

    root.after(120, _poll)
    root.mainloop()
    return ready


def _fallback_tray_window(url: str, server_proc: subprocess.Popen) -> None:
    """Fallback mini control window if neither Edge nor Chrome is available."""
    webbrowser.open(url)
    win = tk.Tk()
    win.title("Smart Business Insights")
    win.configure(bg="#0B1220")
    win.geometry("340x130")
    if ICON_PATH.exists():
        try:
            win.iconbitmap(default=str(ICON_PATH))
        except tk.TclError:
            pass
    tk.Label(
        win,
        text="Smart Business Insights is running locally.",
        fg="#F1F5F9",
        bg="#0B1220",
        font=("Segoe UI", 10, "bold"),
    ).pack(pady=(18, 12))
    btns = tk.Frame(win, bg="#0B1220")
    btns.pack()
    tk.Button(btns, text="Open Window", command=lambda: webbrowser.open(url), width=14).pack(side="left", padx=6)
    tk.Button(btns, text="Quit App", command=win.destroy, width=14).pack(side="left", padx=6)
    win.protocol("WM_DELETE_WINDOW", win.destroy)
    win.mainloop()
    terminate_process(server_proc)


def launch_desktop_app(port: int | None = None, show_splash: bool = True) -> int:
    """Start the local Streamlit runtime and host it in a dedicated Windows app window."""
    if not INDEX_PATH.exists():
        messagebox.showerror("Smart Business Insights", f"Missing entrypoint: {INDEX_PATH}")
        return 1

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / "desktop_server.log"
    chosen_port = port or find_free_port()

    server_python = Path(sys.executable).with_name("python.exe")
    py_exe = str(server_python) if server_python.exists() else sys.executable
    cmd = [
        py_exe,
        "-m",
        "streamlit",
        "run",
        str(INDEX_PATH),
        "--server.port",
        str(chosen_port),
        "--server.address",
        "127.0.0.1",
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_file = log_path.open("w", encoding="utf-8")
    server_proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        stdout=log_file,
        stderr=subprocess.STDOUT,
        creationflags=creation_flags,
    )

    try:
        ready = (
            _show_splash(chosen_port, server_proc)
            if show_splash
            else wait_for_server(chosen_port, server_proc)
        )
        if not ready:
            try:
                root = tk.Tk()
                root.withdraw()
                messagebox.showerror(
                    "Smart Business Insights",
                    f"Could not start the local workspace server.\nSee log: {log_path}",
                )
                root.destroy()
            except tk.TclError:
                pass
            return 1

        url = f"http://127.0.0.1:{chosen_port}/"
        browser_exe = find_app_browser()
        if browser_exe:
            profile_dir = LOG_DIR / "AppWindowProfile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            app_proc = subprocess.Popen(
                [
                    browser_exe,
                    f"--app={url}",
                    f"--user-data-dir={profile_dir}",
                    "--window-size=1380,860",
                    "--no-first-run",
                    "--disable-extensions",
                ],
                cwd=str(ROOT),
            )
            app_proc.wait()
        else:
            _fallback_tray_window(url, server_proc)
    finally:
        terminate_process(server_proc)
        log_file.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Launch Smart Business Insights as a Windows desktop app.")
    parser.add_argument("--check", action="store_true", help="Verify environment and exit without launching UI.")
    parser.add_argument("--no-splash", action="store_true", help="Skip the startup splash dialog.")
    args = parser.parse_args()

    if args.check:
        port = find_free_port()
        browser = find_app_browser()
        print(f"Desktop check OK | index={INDEX_PATH.exists()} | icon={ICON_PATH.exists()} | port={port} | browser={browser}")
        return 0 if INDEX_PATH.exists() else 1

    return launch_desktop_app(show_splash=not args.no_splash)


if __name__ == "__main__":
    raise SystemExit(main())
