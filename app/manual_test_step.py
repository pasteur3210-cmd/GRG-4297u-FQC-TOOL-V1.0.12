from __future__ import annotations

import ttkbootstrap as tb
from ttkbootstrap.constants import *
from tkinter import messagebox


class ManualTestDialog:
    """Shared operator PASS/FAIL dialog.

    V1.0.2 layout rule:
    - content may grow;
    - PASS / FAIL / Cancel are always in a fixed bottom action bar;
    - default/minimum size keeps buttons visible under common Windows DPI scaling.
    """

    DEFAULT_GEOMETRY = "720x620"
    MIN_WIDTH = 680
    MIN_HEIGHT = 560

    def __init__(
        self,
        parent,
        title: str,
        instruction: str,
        specification: str = "",
        actual_label: str = "",
    ):
        self.result = None
        self.reason = ""
        self.actual = ""
        self._closed = False

        win = tb.Toplevel(parent)
        self.win = win
        win.title(title)
        win.geometry(self.DEFAULT_GEOMETRY)
        win.minsize(self.MIN_WIDTH, self.MIN_HEIGHT)
        win.transient(parent)
        win.grab_set()

        outer = tb.Frame(win, padding=16)
        outer.pack(fill=BOTH, expand=True)
        outer.rowconfigure(0, weight=1)
        outer.rowconfigure(1, weight=0)
        outer.columnconfigure(0, weight=1)

        content = tb.Frame(outer)
        content.grid(row=0, column=0, sticky=NSEW)
        content.columnconfigure(0, weight=1)

        tb.Label(
            content,
            text=title,
            font=("Microsoft JhengHei", 18, "bold"),
        ).grid(row=0, column=0, sticky=W, pady=(0, 12))

        tb.Label(
            content,
            text=instruction,
            wraplength=640,
            justify=LEFT,
            font=("Microsoft JhengHei", 11),
        ).grid(row=1, column=0, sticky=EW, pady=(0, 10))

        row_index = 2
        if specification:
            spec_box = tb.Labelframe(content, text="Specification", padding=10)
            spec_box.grid(row=row_index, column=0, sticky=EW, pady=8)
            tb.Label(
                spec_box,
                text=specification,
                font=("Microsoft JhengHei", 11, "bold"),
            ).pack(anchor=W)
            row_index += 1

        self.actual_var = tb.StringVar()
        if actual_label:
            row = tb.Frame(content)
            row.grid(row=row_index, column=0, sticky=EW, pady=8)
            tb.Label(row, text=actual_label).pack(side=LEFT)
            tb.Entry(row, textvariable=self.actual_var, width=25).pack(side=LEFT, padx=8)
            row_index += 1

        tb.Label(
            content,
            text="FAIL 時可輸入原因：",
        ).grid(row=row_index, column=0, sticky=W, pady=(12, 3))
        row_index += 1

        self.reason_text = tb.Text(content, height=5)
        self.reason_text.grid(row=row_index, column=0, sticky=NSEW, pady=(0, 8))
        content.rowconfigure(row_index, weight=1)

        # Fixed bottom action bar. It is intentionally outside the growable content.
        action = tb.Frame(outer, padding=(0, 10, 0, 0))
        action.grid(row=1, column=0, sticky=EW)
        action.columnconfigure(0, weight=1)
        action.columnconfigure(1, weight=1)
        action.columnconfigure(2, weight=1)

        self.pass_btn = tb.Button(
            action,
            text="PASS",
            bootstyle=SUCCESS,
            command=lambda: self._finish("PASS"),
        )
        self.pass_btn.grid(row=0, column=0, sticky=EW, padx=(0, 8), ipady=5)

        self.fail_btn = tb.Button(
            action,
            text="FAIL",
            bootstyle=DANGER,
            command=lambda: self._finish("FAIL"),
        )
        self.fail_btn.grid(row=0, column=1, sticky=EW, padx=8, ipady=5)

        self.cancel_btn = tb.Button(
            action,
            text="取消",
            bootstyle=SECONDARY,
            command=self._cancel,
        )
        self.cancel_btn.grid(row=0, column=2, sticky=EW, padx=(8, 0), ipady=5)

        win.protocol("WM_DELETE_WINDOW", self._cancel)

        # Production operator keyboard/scanner behavior:
        # - PASS owns focus when the dialog appears.
        # - Enter / keypad Enter = PASS.
        # - Esc = Cancel.
        # Bind on the Toplevel so the scanner's suffix Enter is consumed by
        # this dialog and cannot trigger the FQC page underneath.
        win.bind("<Return>", self._on_pass_key)
        win.bind("<KP_Enter>", self._on_pass_key)
        win.bind("<Escape>", self._on_cancel_key)

        win.update_idletasks()
        self._center(parent)
        win.after_idle(self._focus_pass)
        parent.wait_window(win)

    def _focus_pass(self):
        if self._closed:
            return
        try:
            self.win.lift()
            self.win.focus_force()
            self.pass_btn.focus_force()
        except Exception:
            pass

    def _on_pass_key(self, event=None):
        if self._closed:
            return "break"
        self._finish("PASS")
        return "break"

    def _on_cancel_key(self, event=None):
        if self._closed:
            return "break"
        self._cancel()
        return "break"

    def _center(self, parent):
        try:
            self.win.update_idletasks()
            w = max(self.win.winfo_width(), self.MIN_WIDTH)
            h = max(self.win.winfo_height(), self.MIN_HEIGHT)
            px = parent.winfo_rootx()
            py = parent.winfo_rooty()
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            x = max(0, px + (pw - w) // 2)
            y = max(0, py + (ph - h) // 2)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            pass

    def _finish(self, result: str):
        if self._closed:
            return
        reason = self.reason_text.get("1.0", END).strip()
        if result == "FAIL" and not reason:
            if not messagebox.askyesno(
                "FAIL 原因",
                "尚未輸入 FAIL 原因，仍要記錄 FAIL 嗎？",
                parent=self.win,
            ):
                return
        self._closed = True
        self.result = result
        self.reason = reason
        self.actual = self.actual_var.get().strip()
        try:
            self.win.grab_release()
        except Exception:
            pass
        self.win.destroy()

    def _cancel(self):
        if self._closed:
            return
        self._closed = True
        self.result = None
        try:
            self.win.grab_release()
        except Exception:
            pass
        self.win.destroy()
