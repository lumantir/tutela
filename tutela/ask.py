"""Asking a person. Silence means no.

Order (--confirm auto):
  1. inside the AI client, if it supports MCP elicitation;
  2. a small window on your screen;
  3. otherwise the answer is no.
"""

from __future__ import annotations

import os
import subprocess
import sys

_DIALOG = r"""
import os, sys, tkinter as tk
msg = os.environ["TUTELA_MSG"]; timeout = int(float(os.environ.get("TUTELA_TIMEOUT", "120")))
heading = os.environ.get("TUTELA_HEADING", "The agent wants to:"); ok_label = os.environ.get("TUTELA_ALLOW", "Allow once")
root = tk.Tk(); root.title("Tutela - an AI agent is asking"); root.attributes("-topmost", True)
root.configure(bg="#0F0E0D"); root.resizable(False, False)
result = {"ok": False}
tk.Label(root, text="TUTELA", fg="#A6A39C", bg="#0F0E0D", font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=18, pady=(14, 0))
tk.Label(root, text=heading, fg="#F0A019", bg="#0F0E0D", font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=18, pady=(6, 2))
tk.Label(root, text=msg, fg="#F4F1EB", bg="#0F0E0D", font=("Segoe UI", 10), justify="left", wraplength=520).pack(anchor="w", padx=18)
left = tk.StringVar()
tk.Label(root, textvariable=left, fg="#8F8A80", bg="#0F0E0D", font=("Segoe UI", 9)).pack(anchor="w", padx=18, pady=(10, 0))
row = tk.Frame(root, bg="#0F0E0D"); row.pack(fill="x", padx=18, pady=14)
def done(ok):
    result["ok"] = ok; root.destroy()
tk.Button(row, text="Deny", width=12, command=lambda: done(False)).pack(side="right", padx=(8, 0))
tk.Button(row, text=ok_label, width=18, bg="#F0A019", command=lambda: done(True)).pack(side="right")
root.protocol("WM_DELETE_WINDOW", lambda: done(False))
def tick(n=[timeout]):
    if n[0] <= 0:
        done(False); return
    left.set(f"No answer in {n[0]} s means no."); n[0] -= 1; root.after(1000, tick)
tick(); root.lift(); root.focus_force(); root.mainloop()
sys.exit(0 if result["ok"] else 1)
"""


def dialog_available() -> bool:
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    return True


def ask_dialog(message: str, timeout: float, heading: str | None = None,
               allow_label: str | None = None) -> tuple[bool, str]:
    """Show a window. Returns (approved, how)."""
    env = dict(os.environ, TUTELA_MSG=message, TUTELA_TIMEOUT=str(timeout))
    if heading:
        env["TUTELA_HEADING"] = heading
    if allow_label:
        env["TUTELA_ALLOW"] = allow_label
    try:
        proc = subprocess.run([sys.executable, "-c", _DIALOG], env=env, timeout=timeout + 15,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False, "dialog: no answer"
    except OSError as exc:
        return False, f"dialog failed: {exc}"
    return proc.returncode == 0, "dialog: " + ("allowed" if proc.returncode == 0 else "denied or no answer")
