"""Layout-independent Copy/Paste/Cut/SelectAll + Right-Click Context Menu for ScienceExtreme GUI.

Fixes the classic Windows Tkinter issue where Ctrl+C / Ctrl+V / Ctrl+X / Ctrl+A stop working
whenever the Windows keyboard layout is switched to Bulgarian Cyrillic (BDS or Phonetic).
"""

import tkinter as tk
from typing import Optional


def _is_editable(widget) -> bool:
    try:
        state = str(widget.cget("state")).lower()
        return state not in ("disabled", "readonly")
    except Exception:
        return True


def _select_all(widget) -> None:
    if isinstance(widget, tk.Text):
        widget.tag_add("sel", "1.0", "end-1c")
        widget.mark_set("insert", "end-1c")
        widget.see("insert")
    elif isinstance(widget, tk.Entry):
        widget.selection_range(0, "end")
        widget.icursor("end")


def _do_copy(widget) -> None:
    try:
        if isinstance(widget, tk.Text):
            if widget.tag_ranges("sel"):
                txt = widget.get("sel.first", "sel.last")
                widget.clipboard_clear()
                widget.clipboard_append(txt)
        elif isinstance(widget, tk.Entry):
            if widget.selection_present():
                txt = widget.selection_get()
                widget.clipboard_clear()
                widget.clipboard_append(txt)
    except Exception:
        pass


def _do_cut(widget) -> None:
    if not _is_editable(widget):
        return
    _do_copy(widget)
    try:
        if isinstance(widget, tk.Text) and widget.tag_ranges("sel"):
            widget.delete("sel.first", "sel.last")
        elif isinstance(widget, tk.Entry) and widget.selection_present():
            widget.delete("sel.first", "sel.last")
    except Exception:
        pass


def _do_paste(widget) -> None:
    if not _is_editable(widget):
        return
    try:
        txt = widget.clipboard_get()
    except Exception:
        return
    if not txt:
        return
    try:
        if isinstance(widget, tk.Text):
            if widget.tag_ranges("sel"):
                widget.delete("sel.first", "sel.last")
            widget.insert("insert", txt)
            widget.see("insert")
        elif isinstance(widget, tk.Entry):
            if widget.selection_present():
                widget.delete("sel.first", "sel.last")
            widget.insert("insert", txt.replace("\r\n", " ").replace("\n", " "))
    except Exception:
        pass


def enable_clipboard_for_app(root: tk.Misc, translator) -> None:
    """Attach layout-independent Ctrl+C/V/X/A and bilingual right-click context menu globally."""

    def on_ctrl_key(event):
        w = event.widget
        if not isinstance(w, (tk.Text, tk.Entry)):
            return None

        ks = (event.keysym or "").lower()
        kc = getattr(event, "keycode", None)

        # Ctrl+A (both EN 'a' and BG Cyrillic keycode 65)
        if ks == "a" or kc == 65:
            _select_all(w)
            return "break"

        # For C/V/X: let native English keysym pass through unless Cyrillic/non-Latin layout was used,
        # OR handle both uniformly with return "break" so there is NEVER double-pasting!
        if ks == "c" or kc == 67:
            _do_copy(w)
            return "break"
        if ks == "v" or kc == 86:
            _do_paste(w)
            return "break"
        if ks == "x" or kc == 88:
            _do_cut(w)
            return "break"

        return None

    def on_right_click(event):
        w = event.widget
        if not isinstance(w, (tk.Text, tk.Entry)):
            return None
        try:
            w.focus_set()
        except Exception:
            pass

        editable = _is_editable(w)
        t = translator.t
        menu = tk.Menu(root, tearoff=0)
        menu.add_command(
            label=t("ctx_cut"),
            state="normal" if editable else "disabled",
            command=lambda: _do_cut(w),
        )
        menu.add_command(
            label=t("ctx_copy"),
            command=lambda: _do_copy(w),
        )
        menu.add_command(
            label=t("ctx_paste"),
            state="normal" if editable else "disabled",
            command=lambda: _do_paste(w),
        )
        menu.add_separator()
        menu.add_command(
            label=t("ctx_select_all"),
            command=lambda: _select_all(w),
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    root.bind_all("<Control-KeyPress>", on_ctrl_key, add="+")
    root.bind_all("<Button-3>", on_right_click, add="+")
