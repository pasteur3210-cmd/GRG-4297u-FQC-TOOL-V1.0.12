from __future__ import annotations
import ttkbootstrap as tb
from ttkbootstrap.constants import *

def auto_notice(parent, title: str, message: str, milliseconds: int = 2000, bootstyle: str = "success"):
    """Non-blocking information notification. Critical confirmations/errors must use messagebox."""
    win = tb.Toplevel(parent)
    win.title(title)
    win.geometry("520x170")
    win.resizable(False, False)
    try:
        win.transient(parent)
    except Exception:
        pass
    frame = tb.Frame(win, padding=18)
    frame.pack(fill=BOTH, expand=True)
    tb.Label(frame, text=title, font=("Microsoft JhengHei", 13, "bold"), bootstyle=bootstyle).pack(anchor=W)
    tb.Label(frame, text=message, wraplength=475, justify=LEFT).pack(anchor=W, fill=X, pady=(12, 0))
    win.after(milliseconds, win.destroy)
    try:
        win.update_idletasks()
        x = max(0, parent.winfo_rootx() + (parent.winfo_width() - win.winfo_width()) // 2)
        y = max(0, parent.winfo_rooty() + 60)
        win.geometry(f"+{x}+{y}")
    except Exception:
        pass
    return win
