from __future__ import annotations

import ttkbootstrap as tb
from ttkbootstrap.constants import *


class C01RestoreDialog:
    """Two-stage operator interlock for C01 Restore Default.

    Stage 1:
      - Operator must explicitly confirm PON fiber has been removed.
      - Continue button is disabled until the checkbox is selected.

    Stage 2:
      - Operator is instructed to hold RESET for 11 seconds.
      - C01 only completes after operator confirms the RESET operation is done.
    """

    DEFAULT_GEOMETRY = "720x520"
    MIN_WIDTH = 680
    MIN_HEIGHT = 480

    def __init__(self, parent):
        self.result = None
        self.fiber_confirmed = False
        self.reset_confirmed = False
        self._closed = False
        self._stage = 1

        self.win = tb.Toplevel(parent)
        self.win.title("C01 — Restore Default")
        self.win.geometry(self.DEFAULT_GEOMETRY)
        self.win.minsize(self.MIN_WIDTH, self.MIN_HEIGHT)
        self.win.transient(parent)
        self.win.grab_set()
        self.win.protocol("WM_DELETE_WINDOW", self._cancel)

        self.outer = tb.Frame(self.win, padding=18)
        self.outer.pack(fill=BOTH, expand=True)
        self.outer.columnconfigure(0, weight=1)
        self.outer.rowconfigure(0, weight=1)

        self.content = tb.Frame(self.outer)
        self.content.grid(row=0, column=0, sticky=NSEW)
        self.content.columnconfigure(0, weight=1)

        self.action = tb.Frame(self.outer, padding=(0, 12, 0, 0))
        self.action.grid(row=1, column=0, sticky=EW)

        self.win.bind("<Return>", self._on_enter)
        self.win.bind("<KP_Enter>", self._on_enter)
        self.win.bind("<Escape>", self._on_escape)

        self._show_stage1()
        self.win.update_idletasks()
        self._center(parent)
        self.win.after_idle(self._focus_stage_control)
        parent.wait_window(self.win)

    def _clear(self):
        for child in self.content.winfo_children():
            child.destroy()
        for child in self.action.winfo_children():
            child.destroy()

    def _show_stage1(self):
        self._clear()

        tb.Label(
            self.content,
            text="C01 — Restore Default 前置確認",
            font=("Microsoft JhengHei", 18, "bold"),
        ).grid(row=0, column=0, sticky=W, pady=(0, 14))

        tb.Label(
            self.content,
            text="⚠ 請先移除 DUT 的 PON 光纖線。",
            font=("Microsoft JhengHei", 13, "bold"),
            bootstyle=WARNING,
        ).grid(row=1, column=0, sticky=W, pady=(0, 12))

        tb.Label(
            self.content,
            text=(
                "Restore Default 前必須完成此動作。\n\n"
                "確認 PON 光纖線已移除後，才可以開始按住 RESET 鍵 11 秒。"
            ),
            justify=LEFT,
            wraplength=640,
            font=("Microsoft JhengHei", 11),
        ).grid(row=2, column=0, sticky=W, pady=(0, 18))

        self.fiber_var = tb.BooleanVar(value=False)
        self.fiber_check = tb.Checkbutton(
            self.content,
            text="已確認 PON 光纖線已從 DUT 移除",
            variable=self.fiber_var,
            command=self._update_continue_state,
            bootstyle="warning-round-toggle",
        )
        self.fiber_check.grid(row=3, column=0, sticky=W, pady=8)
        self._stage = 1

        self.action.columnconfigure(0, weight=1)
        self.action.columnconfigure(1, weight=1)

        self.continue_btn = tb.Button(
            self.action,
            text="確認並進入 RESET",
            bootstyle=SUCCESS,
            state=DISABLED,
            command=self._go_stage2,
        )
        self.continue_btn.grid(row=0, column=0, sticky=EW, padx=(0, 8), ipady=6)

        tb.Button(
            self.action,
            text="取消",
            bootstyle=SECONDARY,
            command=self._cancel,
        ).grid(row=0, column=1, sticky=EW, padx=(8, 0), ipady=6)

    def _update_continue_state(self):
        enabled = bool(self.fiber_var.get())
        self.continue_btn.configure(state=NORMAL if self.fiber_var.get() else DISABLED)
        if enabled:
            try:
                self.continue_btn.focus_force()
            except Exception:
                pass

    def _go_stage2(self):
        if not self.fiber_var.get():
            return
        self.fiber_confirmed = True
        self._show_stage2()

    def _show_stage2(self):
        self._clear()

        tb.Label(
            self.content,
            text="C01 — Restore Default",
            font=("Microsoft JhengHei", 18, "bold"),
        ).grid(row=0, column=0, sticky=W, pady=(0, 14))

        tb.Label(
            self.content,
            text="PON 光纖：已確認移除 ✓",
            font=("Microsoft JhengHei", 12, "bold"),
            bootstyle=SUCCESS,
        ).grid(row=1, column=0, sticky=W, pady=(0, 16))

        box = tb.Labelframe(self.content, text="RESET 操作", padding=14)
        box.grid(row=2, column=0, sticky=EW, pady=8)

        tb.Label(
            box,
            text="請按住 DUT RESET 鍵 11 秒。",
            font=("Microsoft JhengHei", 14, "bold"),
        ).pack(anchor=W, pady=(0, 8))

        tb.Label(
            box,
            text=(
                "程式不會用倒數自動判定 PASS。\n"
                "請實際完成 RESET 11 秒操作後，再按下方「已完成 RESET」。"
            ),
            justify=LEFT,
            wraplength=600,
        ).pack(anchor=W)

        self.action.columnconfigure(0, weight=1)
        self.action.columnconfigure(1, weight=1)

        self.reset_done_btn = tb.Button(
            self.action,
            text="已完成 RESET",
            bootstyle=SUCCESS,
            command=self._finish,
        )
        self.reset_done_btn.grid(row=0, column=0, sticky=EW, padx=(0, 8), ipady=6)
        self._stage = 2
        self.win.after_idle(self._focus_stage_control)

        tb.Button(
            self.action,
            text="取消",
            bootstyle=SECONDARY,
            command=self._cancel,
        ).grid(row=0, column=1, sticky=EW, padx=(8, 0), ipady=6)

    def _finish(self):
        if self._closed:
            return
        self._closed = True
        self.reset_confirmed = True
        self.result = "PASS"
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

    def _focus_stage_control(self):
        if self._closed:
            return
        try:
            self.win.lift()
            self.win.focus_force()
            if self._stage == 1:
                if self.fiber_var.get():
                    self.continue_btn.focus_force()
                else:
                    self.fiber_check.focus_force()
            else:
                self.reset_done_btn.focus_force()
        except Exception:
            pass

    def _on_enter(self, event=None):
        if self._closed:
            return "break"
        if self._stage == 1:
            # Safety rule: Enter cannot bypass the fiber-removal interlock.
            if self.fiber_var.get():
                self._go_stage2()
            return "break"
        if self._stage == 2:
            self._finish()
            return "break"
        return "break"

    def _on_escape(self, event=None):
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
