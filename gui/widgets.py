"""Sci-Fi / Mission Control custom widgets and unified theme engine for ScienceExtreme v1.6.2.

Key design guarantees:
- GTBM LABS logo renders crisply with Pillow (HiDPI CTkImage) AND seamlessly via native
  tk.PhotoImage (PNG) even when Pillow is not installed.
- MatrixRainCanvas shows a subtle dim static Matrix backdrop in Idle (0% CPU, no timer),
  activates into bright neon rain ONLY during extraction (~13 FPS), and freezes in amber on Pause.
- SevenSegmentTimerHUD renders an upright (non-slanted) 7-segment electronic clock (HH:MM:SS) at 1 Hz.
- apply_theme_to_tab() styles Tabs 1-4 uniformly with the active Dark or Light palette.
"""

from __future__ import annotations

import random
import sys
import time
import tkinter as tk
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import customtkinter as ctk

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None


THEME_PALETTES: Dict[str, Dict[str, str]] = {
    "dark": {
        "ctk_mode": "Dark",
        "app_bg": "#0A0F18",
        "topbar_bg": "#0D1522",
        "sidebar_bg": "#03060A",
        "sidebar_border": "#16324A",
        "panel_bg": "#0E1624",
        "card_bg": "#131F30",
        "card_border": "#1E3A56",
        "input_bg": "#09101A",
        "input_border": "#213E5C",
        "input_text": "#E6F4FF",
        "opt_bg": "#162940",
        "opt_btn": "#0E7490",
        "opt_hover": "#0891B2",
        "chk_border": "#2A5073",
        "chk_fg": "#0891B2",
        "chk_hover": "#06B6D4",
        "scroll_btn": "#1F3954",
        "scroll_hover": "#2B4F73",
        "accent": "#0E7490",
        "accent_hover": "#0891B2",
        "accent_text": "#FFFFFF",
        "brand_text": "#E6F4FF",
        "sub_text": "#82A6C4",
        "btn_primary": "#0E7490",
        "btn_primary_hover": "#0891B2",
        "btn_secondary": "#1D2F45",
        "btn_secondary_hover": "#27405E",
        "btn_theme": "#19304A",
        "btn_theme_hover": "#234468",
        "console_bg": "#060A10",
        "console_fg": "#B8F5D0",
        "console_border": "#18344B",
        "hud_bg": "#06101A",
        "hud_border": "#194A6B",
        "hud_bracket": "#00E5FF",
        "hud_label": "#6EE7FF",
        "seg_on_live": "#00E5FF",
        "seg_on_paused": "#F59E0B",
        "seg_on_done": "#10B981",
        "seg_on_idle": "#38BDF8",
        "seg_off": "#0E2436",
        "tab_bg": "#0D1420",
        "tab_seg_bg": "#101B2B",
        "tab_unselected": "#172538",
        "tab_unselected_hover": "#213550",
        "progress_bg": "#102336",
        "progress_fg": "#00D8F5",
        "stat_stage": "#E2F1FF",
        "stat_ok": "#22C55E",
        "stat_partial": "#F59E0B",
        "stat_geo": "#38BDF8",
        "stat_excluded": "#C084FC",
        "stat_reviews": "#2DD4BF",
        "stat_err": "#F87171",
    },
    "light": {
        "ctk_mode": "Light",
        "app_bg": "#EDF2F7",
        "topbar_bg": "#FFFFFF",
        "sidebar_bg": "#050911",
        "sidebar_border": "#CBD5E1",
        "panel_bg": "#F4F7FB",
        "card_bg": "#FFFFFF",
        "card_border": "#CBD5E1",
        "input_bg": "#FFFFFF",
        "input_border": "#94A3B8",
        "input_text": "#0F172A",
        "opt_bg": "#E2E8F0",
        "opt_btn": "#0284C7",
        "opt_hover": "#0369A1",
        "chk_border": "#64748B",
        "chk_fg": "#0284C7",
        "chk_hover": "#0369A1",
        "scroll_btn": "#CBD5E1",
        "scroll_hover": "#94A3B8",
        "accent": "#38BDF8",
        "accent_hover": "#0EA5E9",
        "accent_text": "#0F172A",
        "brand_text": "#0F172A",
        "sub_text": "#475569",
        "btn_primary": "#0284C7",
        "btn_primary_hover": "#0369A1",
        "btn_secondary": "#475569",
        "btn_secondary_hover": "#334155",
        "btn_theme": "#E2E8F0",
        "btn_theme_hover": "#CBD5E1",
        "console_bg": "#F8FAFC",
        "console_fg": "#0F172A",
        "console_border": "#CBD5E1",
        "hud_bg": "#0C1826",
        "hud_border": "#0284C7",
        "hud_bracket": "#00E5FF",
        "hud_label": "#7DD3FC",
        "seg_on_live": "#00E5FF",
        "seg_on_paused": "#F59E0B",
        "seg_on_done": "#10B981",
        "seg_on_idle": "#38BDF8",
        "seg_off": "#162C42",
        "tab_bg": "#F1F5F9",
        "tab_seg_bg": "#E2E8F0",
        "tab_unselected": "#CBD5E1",
        "tab_unselected_hover": "#94A3B8",
        "progress_bg": "#CBD5E1",
        "progress_fg": "#0284C7",
        "stat_stage": "#0F172A",
        "stat_ok": "#15803D",
        "stat_partial": "#B45309",
        "stat_geo": "#1D4ED8",
        "stat_excluded": "#7E22CE",
        "stat_reviews": "#0F766E",
        "stat_err": "#DC2626",
    },
}


# Standard 7-segment bitmask mapping:
#   -a-
#  f   b
#   -g-
#  e   c
#   -d-
DIGIT_SEGMENTS: Dict[str, Tuple[str, ...]] = {
    "0": ("a", "b", "c", "d", "e", "f"),
    "1": ("b", "c"),
    "2": ("a", "b", "g", "e", "d"),
    "3": ("a", "b", "g", "c", "d"),
    "4": ("f", "g", "b", "c"),
    "5": ("a", "f", "g", "c", "d"),
    "6": ("a", "f", "g", "e", "c", "d"),
    "7": ("a", "b", "c"),
    "8": ("a", "b", "c", "d", "e", "f", "g"),
    "9": ("a", "b", "c", "d", "f", "g"),
}


def format_hms(elapsed_seconds: float) -> str:
    """Format non-negative elapsed seconds into upright 6-digit HH:MM:SS string."""
    total = max(0, int(elapsed_seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    seconds = total % 60
    if hours > 99:
        hours = 99
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def resolve_asset_path(filename: str) -> Optional[Path]:
    """Locate bundled asset in source checkout, beside .exe, or inside PyInstaller _MEIPASS."""
    candidates: List[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "assets" / filename)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / filename)
    project_root = Path(__file__).resolve().parent.parent
    candidates.append(project_root / "assets" / filename)
    for path in candidates:
        if path.exists():
            return path
    return None


def apply_theme_to_tab(tab_widget, theme_name: str) -> None:
    """Recursively apply cohesive Dark/Light Mission Control styling to Tabs 1-4."""
    p = THEME_PALETTES.get(theme_name, THEME_PALETTES["dark"])
    try:
        if isinstance(tab_widget, ctk.CTkScrollableFrame):
            tab_widget.configure(
                fg_color=p["panel_bg"],
                scrollbar_button_color=p["scroll_btn"],
                scrollbar_button_hover_color=p["scroll_hover"],
            )
        elif isinstance(tab_widget, ctk.CTkFrame):
            tab_widget.configure(fg_color=p["panel_bg"])
    except Exception:
        pass

    # Preserve semantic signature colors on special buttons & accent labels
    keep_btn_colors = {"#0F766E", "#10B981", "#D97706", "#DC2626", "#1B7A3E", "#C67C00", "#B71C1C"}
    keep_lbl_colors = {"#0F766E", "#B91C1C", "#2E7D32", "#14B8A6", "#38BDF8", "#F87171"}

    def _walk(widget):
        for child in widget.winfo_children():
            try:
                if isinstance(child, ScrollableDropdownCombo):
                    child.apply_theme(theme_name)
                elif isinstance(child, ctk.CTkFrame):
                    cur_fg = child.cget("fg_color")
                    if cur_fg != "transparent":
                        cur_border = child.cget("border_color")
                        b_col = "#14B8A6" if str(cur_border) == "#0F766E" else p["card_border"]
                        child.configure(fg_color=p["card_bg"], border_width=1, border_color=b_col)
                    _walk(child)
                elif isinstance(child, ctk.CTkTextbox):
                    child.configure(
                        fg_color=p["input_bg"],
                        border_width=1,
                        border_color=p["input_border"],
                        text_color=p["input_text"],
                    )
                elif isinstance(child, ctk.CTkEntry):
                    child.configure(
                        fg_color=p["input_bg"],
                        border_color=p["input_border"],
                        text_color=p["input_text"],
                    )
                elif isinstance(child, ctk.CTkOptionMenu):
                    child.configure(
                        fg_color=p["opt_bg"],
                        button_color=p["opt_btn"],
                        button_hover_color=p["opt_hover"],
                        text_color=p["input_text"],
                    )
                elif isinstance(child, ctk.CTkComboBox):
                    child.configure(
                        fg_color=p["input_bg"],
                        border_color=p["input_border"],
                        button_color=p["opt_btn"],
                        button_hover_color=p["opt_hover"],
                        text_color=p["input_text"],
                    )
                elif isinstance(child, ctk.CTkCheckBox):
                    child.configure(
                        border_color=p["chk_border"],
                        fg_color=p["chk_fg"],
                        hover_color=p["chk_hover"],
                        text_color=p["brand_text"],
                    )
                elif isinstance(child, ctk.CTkButton):
                    cur_fg = str(child.cget("fg_color"))
                    if cur_fg in ("#555555", "#1D2F45", "#475569"):
                        child.configure(
                            fg_color=p["btn_secondary"],
                            hover_color=p["btn_secondary_hover"],
                            text_color="#FFFFFF",
                        )
                    elif cur_fg not in keep_btn_colors:
                        child.configure(
                            fg_color=p["btn_primary"],
                            hover_color=p["btn_primary_hover"],
                            text_color="#FFFFFF",
                        )
                elif isinstance(child, ctk.CTkLabel):
                    cur_tc = str(child.cget("text_color"))
                    if cur_tc in ("gray", "#82A6C4", "#475569"):
                        child.configure(text_color=p["sub_text"])
                    elif cur_tc in ("#1F6AA5", "#0284C7", "#38BDF8"):
                        child.configure(text_color="#38BDF8" if theme_name == "dark" else "#0284C7")
                    elif cur_tc not in keep_lbl_colors:
                        child.configure(text_color=p["brand_text"])
                else:
                    _walk(child)
            except Exception:
                pass

    _walk(tab_widget)


class SevenSegmentTimerHUD(tk.Canvas):
    """Upright (non-slanted) 7-segment electronic clock HUD (HH:MM:SS) ticking at 1 Hz."""

    def __init__(self, parent, theme_name: str = "dark", width: int = 276, height: int = 76):
        self._palette = THEME_PALETTES.get(theme_name, THEME_PALETTES["dark"])
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=self._palette["hud_bg"],
            highlightthickness=1,
            highlightbackground=self._palette["hud_border"],
            bd=0,
        )
        self._hud_w = width
        self._hud_h = height
        self._state = "idle"  # idle | running | paused | done
        self._elapsed_base = 0.0
        self._started_at: Optional[float] = None
        self._after_id: Optional[str] = None
        self._colon_bright = True
        self._labels = {
            "idle": "TELEMETRY // STANDBY",
            "running": "TELEMETRY // LIVE",
            "paused": "TELEMETRY // PAUSED",
            "done": "TELEMETRY // DONE",
        }

        self._digit_items: List[Dict[str, int]] = []
        self._colon_items: List[int] = []
        self._bracket_items: List[int] = []
        self._header_item: Optional[int] = None
        self._dot_item: Optional[int] = None

        self._build_geometry()
        self._render_time("00:00:00")

    def _seg_polygon(self, x: float, y: float, w: float, h: float, t: float, seg: str) -> List[float]:
        """Return beveled upright polygon coordinates for one 7-segment bar."""
        g = 1.4
        half = h / 2.0
        ht = t / 2.0
        if seg == "a":
            return [x + g, y, x + w - g, y, x + w - g - t, y + t, x + g + t, y + t]
        if seg == "d":
            return [x + g + t, y + h - t, x + w - g - t, y + h - t, x + w - g, y + h, x + g, y + h]
        if seg == "g":
            return [
                x + g + ht, y + half - ht,
                x + w - g - ht, y + half - ht,
                x + w - g, y + half,
                x + w - g - ht, y + half + ht,
                x + g + ht, y + half + ht,
                x + g, y + half,
            ]
        if seg == "f":
            return [x, y + g, x + t, y + g + t, x + t, y + half - g - ht, x, y + half - g]
        if seg == "b":
            return [x + w, y + g, x + w, y + half - g, x + w - t, y + half - g - ht, x + w - t, y + g + t]
        if seg == "e":
            return [x, y + half + g, x + t, y + half + g + ht, x + t, y + h - g - t, x, y + h - g]
        if seg == "c":
            return [x + w, y + half + g, x + w, y + h - g, x + w - t, y + h - g - t, x + w - t, y + half + g + ht]
        return []

    def _build_geometry(self) -> None:
        self.delete("all")
        self._digit_items.clear()
        self._colon_items.clear()
        self._bracket_items.clear()

        p = self._palette
        w, h = self._hud_w, self._hud_h
        compact = w < 220
        brk = 9 if compact else 11
        lines = [
            (2, 2, 2 + brk, 2), (2, 2, 2, 2 + brk),
            (w - 3, 2, w - 3 - brk, 2), (w - 3, 2, w - 3, 2 + brk),
            (2, h - 3, 2 + brk, h - 3), (2, h - 3, 2, h - 3 - brk),
            (w - 3, h - 3, w - 3 - brk, h - 3), (w - 3, h - 3, w - 3, h - 3 - brk),
        ]
        for coords in lines:
            self._bracket_items.append(self.create_line(*coords, fill=p["hud_bracket"], width=2))

        dot_y = 8 if compact else 9
        dot_sz = 5 if compact else 6
        self._dot_item = self.create_oval(9, dot_y, 9 + dot_sz, dot_y + dot_sz, fill=p["seg_on_idle"], outline="")
        self._header_item = self.create_text(
            19 if compact else 22,
            dot_y + dot_sz / 2.0,
            anchor="w",
            text=self._labels["idle"],
            fill=p["hud_label"],
            font=("Consolas", 7 if compact else 8, "bold"),
        )

        if compact:
            digit_w = 18.0
            digit_h = 30.0
            thick = 3.2
            gap_d = 6.0
            colon_pad = 3.0
            colon_w = 8.0
            dot_r = 2.0
            top_y = 23.0
        else:
            digit_w = 24.0
            digit_h = 40.0
            thick = 4.2
            gap_d = 9.0
            colon_pad = 5.0
            colon_w = 14.0
            dot_r = 2.6
            top_y = 24.0

        total_w = 6 * digit_w + 3 * gap_d + 2 * (colon_w + 2 * colon_pad)
        cur_x = (w - total_w) / 2.0

        for idx in range(6):
            seg_map: Dict[str, int] = {}
            for seg_name in ("a", "b", "c", "d", "e", "f", "g"):
                poly = self._seg_polygon(cur_x, top_y, digit_w, digit_h, thick, seg_name)
                seg_map[seg_name] = self.create_polygon(poly, fill=p["seg_off"], outline="")
            self._digit_items.append(seg_map)
            cur_x += digit_w
            if idx in (1, 3):
                cx = cur_x + colon_pad + colon_w / 2.0
                y1 = top_y + digit_h * 0.28
                y2 = top_y + digit_h * 0.72
                d1 = self.create_rectangle(cx - dot_r, y1 - dot_r, cx + dot_r, y1 + dot_r, fill=p["seg_off"], outline="")
                d2 = self.create_rectangle(cx - dot_r, y2 - dot_r, cx + dot_r, y2 + dot_r, fill=p["seg_off"], outline="")
                self._colon_items.extend([d1, d2])
                cur_x += colon_w + 2 * colon_pad
            elif idx < 5:
                cur_x += gap_d

    def _active_color(self) -> str:
        p = self._palette
        if self._state == "running":
            return p["seg_on_live"]
        if self._state == "paused":
            return p["seg_on_paused"]
        if self._state == "done":
            return p["seg_on_done"]
        return p["seg_on_idle"]

    def _render_time(self, hms: str) -> None:
        digits = [ch for ch in hms if ch.isdigit()]
        if len(digits) != 6:
            digits = ["0"] * 6
        on_col = self._active_color()
        off_col = self._palette["seg_off"]
        for d_idx, ch in enumerate(digits):
            active = DIGIT_SEGMENTS.get(ch, ())
            for seg_name, item_id in self._digit_items[d_idx].items():
                self.itemconfigure(item_id, fill=on_col if seg_name in active else off_col)

        colon_col = on_col if (self._state != "running" or self._colon_bright) else off_col
        for item_id in self._colon_items:
            self.itemconfigure(item_id, fill=colon_col)

        if self._header_item:
            self.itemconfigure(self._header_item, text=self._labels.get(self._state, self._labels["idle"]))
        if self._dot_item:
            self.itemconfigure(self._dot_item, fill=on_col)

    def get_elapsed_seconds(self) -> float:
        if self._state == "running" and self._started_at is not None:
            return self._elapsed_base + (time.monotonic() - self._started_at)
        return self._elapsed_base

    def _cancel_tick(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _tick(self) -> None:
        if self._state != "running":
            self._after_id = None
            return
        self._colon_bright = not self._colon_bright
        self._render_time(format_hms(self.get_elapsed_seconds()))
        self._after_id = self.after(1000, self._tick)

    def start(self) -> None:
        self._cancel_tick()
        self._elapsed_base = 0.0
        self._started_at = time.monotonic()
        self._state = "running"
        self._colon_bright = True
        self._render_time("00:00:00")
        self._after_id = self.after(1000, self._tick)

    def pause(self) -> None:
        if self._state != "running":
            return
        self._cancel_tick()
        if self._started_at is not None:
            self._elapsed_base += time.monotonic() - self._started_at
        self._started_at = None
        self._state = "paused"
        self._colon_bright = True
        self._render_time(format_hms(self._elapsed_base))

    def resume(self) -> None:
        if self._state != "paused":
            return
        self._started_at = time.monotonic()
        self._state = "running"
        self._colon_bright = True
        self._render_time(format_hms(self._elapsed_base))
        self._after_id = self.after(1000, self._tick)

    def stop_completed(self) -> None:
        self._cancel_tick()
        if self._started_at is not None:
            self._elapsed_base += time.monotonic() - self._started_at
        self._started_at = None
        self._state = "done"
        self._colon_bright = True
        self._render_time(format_hms(self._elapsed_base))

    def reset(self) -> None:
        self._cancel_tick()
        self._elapsed_base = 0.0
        self._started_at = None
        self._state = "idle"
        self._colon_bright = True
        self._render_time("00:00:00")

    def set_labels(self, labels: Dict[str, str]) -> None:
        self._labels.update(labels)
        if self._header_item:
            self.itemconfigure(self._header_item, text=self._labels.get(self._state, self._labels["idle"]))

    def apply_theme(self, theme_name: str) -> None:
        self._palette = THEME_PALETTES.get(theme_name, THEME_PALETTES["dark"])
        p = self._palette
        self.configure(bg=p["hud_bg"], highlightbackground=p["hud_border"])
        for b_id in self._bracket_items:
            self.itemconfigure(b_id, fill=p["hud_bracket"])
        if self._header_item:
            self.itemconfigure(self._header_item, fill=p["hud_label"])
        self._render_time(format_hms(self.get_elapsed_seconds()))


class MatrixRainCanvas(tk.Canvas):
    """Lightweight pre-allocated Matrix rain strip.
    - Idle/Done: subtle dim static green Matrix backdrop (0% CPU, no timer running).
    - Running: vivid neon green animated rain (~13 FPS, zero allocations).
    - Paused: frozen amber trail (0% CPU).
    """

    GLYPHS = "010101ABCDEF79XZ"
    TRAIL_LEN = 11
    TRAIL_COLORS_RUN = (
        "#E0FFEC",
        "#00FF66",
        "#00E55B",
        "#00C74F",
        "#00A842",
        "#008C36",
        "#00702B",
        "#005721",
        "#004018",
        "#002E11",
        "#001E0B",
    )
    TRAIL_COLORS_IDLE = (
        "#124A2A",
        "#0F3F24",
        "#0D361E",
        "#0B2E1A",
        "#092615",
        "#082012",
        "#061A0E",
        "#05150B",
        "#041109",
        "#030D07",
        "#020A05",
    )
    TRAIL_COLORS_PAUSE = (
        "#FDE68A",
        "#F59E0B",
        "#D97706",
        "#B45309",
        "#92400E",
        "#78350F",
        "#5C280B",
        "#451E08",
        "#301405",
        "#200D03",
        "#140802",
    )

    def __init__(self, parent, width: int = 188, bg: str = "#03060A"):
        super().__init__(parent, width=width, bg=bg, highlightthickness=0, bd=0)
        self._state = "idle"
        self._after_id: Optional[str] = None
        self._cols = 14
        self._col_step = max(12, width // self._cols)
        self._row_step = 16
        self._height_px = 540
        self._drops: List[Dict[str, object]] = []
        self._init_pool(width)
        self.bind("<Configure>", self._on_resize)

    def _init_pool(self, width: int) -> None:
        self.delete("all")
        self._drops.clear()

        self._col_step = max(12, width // self._cols)
        x_offset = max(7, (width - (self._cols - 1) * self._col_step) // 2)

        for c in range(self._cols):
            x = x_offset + c * self._col_step
            row_start = random.randint(4, 34)
            items = []
            for t_idx in range(self.TRAIL_LEN):
                color = self.TRAIL_COLORS_IDLE[t_idx]
                font = ("Consolas", 10, "bold" if t_idx == 0 else "normal")
                y = (row_start - t_idx) * self._row_step
                item_id = self.create_text(
                    x,
                    y,
                    text=random.choice(self.GLYPHS),
                    fill=color,
                    font=font,
                    state="normal",
                )
                items.append(item_id)
            self._drops.append(
                {
                    "x": x,
                    "row": row_start,
                    "speed": random.choice((1, 1, 2)),
                    "items": items,
                }
            )

    def _on_resize(self, event) -> None:
        if event.height > 40:
            self._height_px = event.height

    def _cancel_loop(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def set_state(self, state: str) -> None:
        """running -> vivid animated green; paused -> frozen amber; idle/done -> dim static backdrop."""
        self._state = state
        self._cancel_loop()
        if state == "running":
            colors = self.TRAIL_COLORS_RUN
        elif state == "paused":
            colors = self.TRAIL_COLORS_PAUSE
        else:
            colors = self.TRAIL_COLORS_IDLE

        for drop in self._drops:
            items: List[int] = drop["items"]  # type: ignore[assignment]
            for idx, item_id in enumerate(items):
                self.itemconfigure(item_id, fill=colors[idx], state="normal")

        if state == "running":
            self._tick()

    def _tick(self) -> None:
        if self._state != "running":
            self._after_id = None
            return
        max_rows = max(24, (self._height_px // self._row_step) + self.TRAIL_LEN + 4)
        for drop in self._drops:
            row = int(drop["row"]) + int(drop["speed"])  # type: ignore[arg-type]
            if row > max_rows:
                row = random.randint(-12, -2)
                drop["speed"] = random.choice((1, 1, 2))
            drop["row"] = row
            x = int(drop["x"])  # type: ignore[arg-type]
            items: List[int] = drop["items"]  # type: ignore[assignment]
            for idx, item_id in enumerate(items):
                y = (row - idx) * self._row_step
                self.coords(item_id, x, y)
                if idx == 0 or random.random() < 0.14:
                    self.itemconfigure(item_id, text=random.choice(self.GLYPHS))
        self._after_id = self.after(75, self._tick)

    def stop(self) -> None:
        self.set_state("idle")


class GTBMSidebar(ctk.CTkFrame):
    """Left Mission Control strip: GTBM LABS PNG emblem + 7-Segment Timer HUD + Matrix Rain."""

    def __init__(self, parent, theme_name: str = "dark", width: int = 204):
        p = THEME_PALETTES.get(theme_name, THEME_PALETTES["dark"])
        super().__init__(
            parent,
            width=width,
            corner_radius=0,
            fg_color=p["sidebar_bg"],
            border_width=1,
            border_color=p["sidebar_border"],
        )
        self.pack_propagate(False)
        self._logo_ctk = None
        self._logo_photo = None

        self.logo_wrap = ctk.CTkFrame(self, fg_color="#000000", corner_radius=0)
        self.logo_wrap.pack(fill="x", padx=2, pady=(4, 4))

        loaded_logo = False
        hd_path = resolve_asset_path("gtbm_logo_hd.png")
        std_path = resolve_asset_path("gtbm_logo.png")

        # Path 1: Pillow + CTkImage (HiDPI razor-sharp)
        if Image is not None and (hd_path or std_path):
            try:
                pil_img = Image.open(hd_path or std_path)
                self._logo_ctk = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(168, 168))
                self.lbl_logo = ctk.CTkLabel(self.logo_wrap, text="", image=self._logo_ctk, fg_color="#000000")
                self.lbl_logo.pack(pady=(6, 6))
                loaded_logo = True
            except Exception:
                loaded_logo = False

        # Path 2: Native Tk PhotoImage (works 100% without Pillow on Python 3.8+/Tk 8.6!)
        if not loaded_logo and std_path is not None:
            try:
                self._logo_photo = tk.PhotoImage(file=str(std_path))
                self.lbl_logo = tk.Label(
                    self.logo_wrap,
                    image=self._logo_photo,
                    bg="#000000",
                    bd=0,
                    highlightthickness=0,
                )
                self.lbl_logo.pack(pady=(6, 6))
                loaded_logo = True
            except Exception:
                loaded_logo = False

        if not loaded_logo:
            self._build_fallback_logo(self.logo_wrap)

        self.divider = ctk.CTkFrame(self, height=2, corner_radius=0, fg_color="#00D8F5")
        self.divider.pack(fill="x", padx=10, pady=(2, 6))

        # Upright 7-Segment Electronic Timer HUD placed directly under the GTBM LABS logo
        self.timer_hud = SevenSegmentTimerHUD(
            self,
            theme_name=theme_name,
            width=width - 14,
            height=64,
        )
        self.timer_hud.pack(padx=7, pady=(0, 6))

        self.divider_bottom = ctk.CTkFrame(self, height=1, corner_radius=0, fg_color="#16324A")
        self.divider_bottom.pack(fill="x", padx=10, pady=(0, 2))

        self.matrix = MatrixRainCanvas(self, width=width - 6, bg=p["sidebar_bg"])
        self.matrix.pack(fill="both", expand=True, padx=2, pady=(2, 2))

    def _build_fallback_logo(self, parent) -> None:
        ctk.CTkLabel(
            parent,
            text="GT\nBM",
            font=ctk.CTkFont(family="Consolas", size=34, weight="bold"),
            text_color="#00E5FF",
            justify="center",
        ).pack(pady=(14, 2))
        ctk.CTkLabel(
            parent,
            text="GTBM LABS",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#B8DDF8",
        ).pack(pady=(0, 8))

    def start_session(self) -> None:
        self.matrix.set_state("running")
        self.timer_hud.start()

    def pause_session(self) -> None:
        self.matrix.set_state("paused")
        self.timer_hud.pause()

    def resume_session(self) -> None:
        self.matrix.set_state("running")
        self.timer_hud.resume()

    def finish_session(self) -> None:
        self.matrix.set_state("idle")
        self.timer_hud.stop_completed()

    def reset_session(self) -> None:
        self.matrix.set_state("idle")
        self.timer_hud.reset()

    def set_activity_state(self, state: str) -> None:
        self.matrix.set_state(state)

    def set_hud_labels(self, labels: Dict[str, str]) -> None:
        self.timer_hud.set_labels(labels)

    def apply_theme(self, theme_name: str) -> None:
        p = THEME_PALETTES.get(theme_name, THEME_PALETTES["dark"])
        self.configure(fg_color=p["sidebar_bg"], border_color=p["sidebar_border"])
        self.matrix.configure(bg=p["sidebar_bg"])
        self.timer_hud.apply_theme(theme_name)


def resolve_platform_badge_path(platform_id: str, theme_name: str = "dark") -> Optional[Path]:
    """Locate transparent PNG platform badge in assets/platforms/ (checks beside .exe first for custom user icons)."""
    pid = (platform_id or "booking").strip().lower()
    t_suffix = "light" if theme_name == "light" else "dark"
    # Priority: user-dropped custom <pid>.png beside .exe -> themed <pid>_<theme>.png -> default <pid>.png
    rel_names = [f"{pid}_{t_suffix}.png", f"{pid}.png"]
    bases: List[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        # Allow researcher to drop custom <pid>.png beside exe to override themed default
        custom_exe = exe_dir / "assets" / "platforms" / f"{pid}.png"
        if custom_exe.exists():
            return custom_exe
        bases.append(exe_dir / "assets" / "platforms")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bases.append(Path(meipass) / "assets" / "platforms")
    bases.append(Path(__file__).resolve().parent.parent / "assets" / "platforms")
    for base in bases:
        for fname in rel_names:
            cand = base / fname
            if cand.exists():
                return cand
    return None


class PlatformBadgeWidget(ctk.CTkFrame):
    """Crisp transparent-background PNG platform emblem displayed at top-right of workspace tabs."""

    def __init__(self, parent, platform_id: str = "booking", theme_name: str = "dark", width: int = 170, height: int = 48):
        super().__init__(parent, fg_color="transparent", corner_radius=0)
        self._platform_id = platform_id
        self._theme_name = theme_name
        self._badge_w = width
        self._badge_h = height
        self._ctk_img = None
        self._tk_photo = None
        self._lbl = ctk.CTkLabel(self, text="", fg_color="transparent")
        self._lbl.pack()
        self.update_badge(platform_id, theme_name)

    def update_badge(self, platform_id: str, theme_name: Optional[str] = None) -> None:
        self._platform_id = (platform_id or "booking").strip().lower()
        if theme_name is not None:
            self._theme_name = theme_name
        dark_p = resolve_platform_badge_path(self._platform_id, "dark")
        light_p = resolve_platform_badge_path(self._platform_id, "light")
        chosen = light_p if self._theme_name == "light" else dark_p
        if chosen is None:
            chosen = dark_p or light_p

        if Image is not None and chosen is not None:
            try:
                pil_d = Image.open(dark_p or chosen)
                pil_l = Image.open(light_p or chosen)
                self._ctk_img = ctk.CTkImage(light_image=pil_l, dark_image=pil_d, size=(self._badge_w, self._badge_h))
                self._lbl.configure(image=self._ctk_img, text="")
                return
            except Exception:
                pass

        if chosen is not None:
            try:
                raw_photo = tk.PhotoImage(file=str(chosen))
                self._tk_photo = raw_photo.subsample(2, 2)
                self._lbl.configure(image=self._tk_photo, text="")
                return
            except Exception:
                pass

        self._lbl.configure(image=None, text=self._platform_id.upper(), font=ctk.CTkFont(size=12, weight="bold"))


_ACTIVE_DROPDOWN_POPUP: Optional["ScrollableDropdownCombo"] = None
_DISMISS_BOUND_ROOTS: Dict[int, str] = {}


def _ensure_dropdown_dismiss_bindings(root) -> None:
    """Bind lightweight global click/move handlers once per toplevel without calling unbind()."""
    root_id = id(root)
    if root_id in _DISMISS_BOUND_ROOTS:
        return
    try:
        _DISMISS_BOUND_ROOTS[root_id] = (
            f"{root.winfo_x()},{root.winfo_y()},{root.winfo_width()},{root.winfo_height()}"
        )
    except Exception:
        _DISMISS_BOUND_ROOTS[root_id] = ""

    def _on_root_click(event) -> None:
        dd = _ACTIVE_DROPDOWN_POPUP
        if dd is None or not dd.is_popup_open():
            return
        x_root = getattr(event, "x_root", -1)
        y_root = getattr(event, "y_root", -1)
        if dd.is_pointer_inside_popup(x_root, y_root) or dd.is_pointer_inside_self(x_root, y_root):
            return
        dd.close_dropdown()

    def _on_root_configure(event) -> None:
        if event.widget is not root:
            return
        try:
            geom = f"{root.winfo_x()},{root.winfo_y()},{root.winfo_width()},{root.winfo_height()}"
        except Exception:
            return
        prev = _DISMISS_BOUND_ROOTS.get(root_id, "")
        _DISMISS_BOUND_ROOTS[root_id] = geom
        dd = _ACTIVE_DROPDOWN_POPUP
        if dd is not None and dd.is_popup_open() and prev and geom != prev:
            dd.close_dropdown()

    root.bind("<Button-1>", _on_root_click, add="+")
    root.bind("<Configure>", _on_root_configure, add="+")


class ScrollableDropdownCombo(ctk.CTkFrame):
    """Searchable dropdown with a visible vertical scrollbar and mousewheel support.

    Designed for long lists (e.g. 265 Bulgarian municipalities) where CustomTkinter's
    default CTkComboBox opens a non-scrollable menu.
    """

    def __init__(
        self,
        parent,
        values: Optional[List[str]] = None,
        width: int = 260,
        height: int = 28,
        command=None,
        on_submit=None,
        theme_name: str = "dark",
        max_visible_rows: int = 10,
    ):
        super().__init__(parent, fg_color="transparent", corner_radius=0, width=width, height=height)
        self.pack_propagate(False)

        self._width = width
        self._height = height
        self._command = command
        self._on_submit = on_submit
        self._theme_name = theme_name if theme_name in THEME_PALETTES else "dark"
        self._max_visible_rows = max(4, int(max_visible_rows))
        self._state = "normal"
        self._all_values: List[str] = list(values) if values else []
        self._filtered_values: List[str] = list(self._all_values)

        self._popup: Optional[tk.Toplevel] = None
        self._listbox: Optional[tk.Listbox] = None
        self._scrollbar = None
        self._popup_border: Optional[tk.Frame] = None

        self._entry = ctk.CTkEntry(self, width=max(80, width - 30), height=height)
        self._entry.pack(side="left", fill="both", expand=True)

        self._btn_toggle = ctk.CTkButton(
            self,
            text="▼",
            width=28,
            height=height,
            corner_radius=6,
            font=ctk.CTkFont(size=10, weight="bold"),
            command=self.toggle_dropdown,
        )
        self._btn_toggle.pack(side="left", padx=(2, 0))

        self._entry.bind("<KeyRelease>", self._on_key_release, add="+")
        self._entry.bind("<Down>", self._on_key_down, add="+")
        self._entry.bind("<Up>", self._on_key_up, add="+")
        self._entry.bind("<Return>", self._on_key_return, add="+")
        self._entry.bind("<Escape>", self._on_key_escape, add="+")
        self._entry.bind("<MouseWheel>", self._on_entry_mousewheel, add="+")
        self._entry.bind("<Button-4>", lambda e: self._on_entry_mousewheel(e, linux_direction=-1), add="+")
        self._entry.bind("<Button-5>", lambda e: self._on_entry_mousewheel(e, linux_direction=1), add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

        self.apply_theme(self._theme_name)
        if self._all_values:
            self.set(self._all_values[0])

    def get(self) -> str:
        return self._entry.get()

    def set(self, value: str) -> None:
        was_disabled = self._state == "disabled"
        if was_disabled:
            self._entry.configure(state="normal")
        self._entry.delete(0, "end")
        if value is not None:
            self._entry.insert(0, str(value))
        if was_disabled:
            self._entry.configure(state="disabled")

    def configure(self, require_redraw: bool = False, **kwargs):
        if "values" in kwargs:
            vals = kwargs.pop("values")
            self._all_values = list(vals) if vals else []
            self._filtered_values = list(self._all_values)
            if self.is_popup_open():
                self._populate_listbox(self._filtered_values)
                self._position_popup(len(self._filtered_values))
        if "state" in kwargs:
            st = kwargs.pop("state")
            self._state = st
            self._entry.configure(state=st)
            self._btn_toggle.configure(state=st)
            if st == "disabled":
                self.close_dropdown()
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "on_submit" in kwargs:
            self._on_submit = kwargs.pop("on_submit")
        if "width" in kwargs:
            self._width = int(kwargs["width"])
            self._entry.configure(width=max(80, self._width - 30))
        if kwargs:
            super().configure(require_redraw=require_redraw, **kwargs)

    def apply_theme(self, theme_name: str) -> None:
        self._theme_name = theme_name if theme_name in THEME_PALETTES else "dark"
        p = THEME_PALETTES[self._theme_name]
        try:
            self._entry.configure(
                fg_color=p["input_bg"],
                border_color=p["input_border"],
                text_color=p["input_text"],
            )
            self._btn_toggle.configure(
                fg_color=p["opt_btn"],
                hover_color=p["opt_hover"],
                text_color="#FFFFFF",
            )
        except Exception:
            pass
        self._style_popup()

    def _style_popup(self) -> None:
        if not self.is_popup_open():
            return
        p = THEME_PALETTES[self._theme_name]
        try:
            if self._popup_border is not None:
                self._popup_border.configure(bg=p["input_border"])
            if self._listbox is not None:
                self._listbox.configure(
                    bg=p["input_bg"],
                    fg=p["input_text"],
                    selectbackground=p["opt_btn"],
                    selectforeground="#FFFFFF",
                )
            if self._scrollbar is not None and isinstance(self._scrollbar, ctk.CTkScrollbar):
                self._scrollbar.configure(
                    fg_color=p["input_bg"],
                    button_color=p["scroll_btn"],
                    button_hover_color=p["scroll_hover"],
                )
        except Exception:
            pass

    def is_popup_open(self) -> bool:
        try:
            return self._popup is not None and bool(self._popup.winfo_exists())
        except Exception:
            return False

    def is_pointer_inside_popup(self, x_root: int, y_root: int) -> bool:
        if not self.is_popup_open() or self._popup is None:
            return False
        try:
            px = self._popup.winfo_rootx()
            py = self._popup.winfo_rooty()
            pw = self._popup.winfo_width()
            ph = self._popup.winfo_height()
            return px <= x_root <= px + pw and py <= y_root <= py + ph
        except Exception:
            return False

    def is_pointer_inside_self(self, x_root: int, y_root: int) -> bool:
        try:
            sx = self.winfo_rootx()
            sy = self.winfo_rooty()
            sw = self.winfo_width()
            sh = self.winfo_height()
            return sx <= x_root <= sx + sw and sy <= y_root <= sy + sh
        except Exception:
            return False

    def toggle_dropdown(self) -> None:
        if self._state == "disabled":
            return
        if self.is_popup_open():
            self.close_dropdown()
        else:
            self.open_dropdown(show_all=True)

    def open_dropdown(self, show_all: bool = False) -> None:
        global _ACTIVE_DROPDOWN_POPUP
        if self._state == "disabled" or not self._all_values:
            return

        if _ACTIVE_DROPDOWN_POPUP is not None and _ACTIVE_DROPDOWN_POPUP is not self:
            _ACTIVE_DROPDOWN_POPUP.close_dropdown()

        items = list(self._all_values) if show_all else list(self._filtered_values)
        if not items:
            items = list(self._all_values)

        if not self.is_popup_open():
            self._create_popup()

        self._populate_listbox(items, highlight_current=show_all)
        self._position_popup(len(items))
        _ACTIVE_DROPDOWN_POPUP = self

        try:
            self._btn_toggle.configure(text="▲")
        except Exception:
            pass

        _ensure_dropdown_dismiss_bindings(self.winfo_toplevel())

    def _create_popup(self) -> None:
        p = THEME_PALETTES[self._theme_name]
        top = tk.Toplevel(self)
        top.withdraw()
        top.overrideredirect(True)
        try:
            top.transient(self.winfo_toplevel())
        except Exception:
            pass
        try:
            top.attributes("-topmost", True)
        except Exception:
            pass
        top._is_scrollable_dropdown_popup = True  # type: ignore[attr-defined]

        border = tk.Frame(top, bg=p["input_border"], bd=0, highlightthickness=0)
        border.pack(fill="both", expand=True)

        inner = tk.Frame(border, bg=p["input_bg"], bd=0, highlightthickness=0)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        lb = tk.Listbox(
            inner,
            selectmode=tk.SINGLE,
            activestyle="none",
            exportselection=False,
            bd=0,
            highlightthickness=0,
            relief="flat",
            bg=p["input_bg"],
            fg=p["input_text"],
            selectbackground=p["opt_btn"],
            selectforeground="#FFFFFF",
            font=("Segoe UI", 10) if sys.platform.startswith("win") else ("Helvetica", 11),
        )
        lb.pack(side="left", fill="both", expand=True)

        try:
            sb = ctk.CTkScrollbar(
                inner,
                orientation="vertical",
                width=14,
                fg_color=p["input_bg"],
                button_color=p["scroll_btn"],
                button_hover_color=p["scroll_hover"],
                command=lb.yview,
            )
        except Exception:
            sb = tk.Scrollbar(inner, orient="vertical", command=lb.yview)
        sb.pack(side="right", fill="y")
        lb.configure(yscrollcommand=sb.set)

        lb.bind("<Motion>", self._on_listbox_motion)
        lb.bind("<ButtonRelease-1>", self._on_listbox_click)
        lb.bind("<Return>", self._on_key_return)
        lb.bind("<Escape>", self._on_key_escape)
        lb.bind("<MouseWheel>", self._on_popup_mousewheel)
        lb.bind("<Button-4>", lambda e: self._on_popup_mousewheel(e, linux_direction=-1))
        lb.bind("<Button-5>", lambda e: self._on_popup_mousewheel(e, linux_direction=1))
        top.bind("<MouseWheel>", self._on_popup_mousewheel)
        top.bind("<Button-4>", lambda e: self._on_popup_mousewheel(e, linux_direction=-1))
        top.bind("<Button-5>", lambda e: self._on_popup_mousewheel(e, linux_direction=1))

        self._popup = top
        self._popup_border = border
        self._listbox = lb
        self._scrollbar = sb

    def _populate_listbox(self, items: List[str], highlight_current: bool = False) -> None:
        if self._listbox is None:
            return
        self._listbox.delete(0, "end")
        for item in items:
            self._listbox.insert("end", f" {item}")
        if not items:
            return

        sel_idx = 0
        if highlight_current:
            cur = (self.get() or "").strip().lower()
            for idx, item in enumerate(items):
                if item.strip().lower() == cur:
                    sel_idx = idx
                    break
        self._listbox.selection_clear(0, "end")
        self._listbox.selection_set(sel_idx)
        self._listbox.activate(sel_idx)
        self._listbox.see(sel_idx)

    def _position_popup(self, item_count: int) -> None:
        if self._popup is None or self._listbox is None:
            return
        self.update_idletasks()
        rows = min(self._max_visible_rows, max(1, item_count))
        self._listbox.configure(height=rows)
        self._popup.update_idletasks()

        width = max(self.winfo_width(), self._width)
        req_h = self._popup.winfo_reqheight()
        popup_h = max(req_h, rows * 20 + 6)

        x = self.winfo_rootx()
        y_below = self.winfo_rooty() + self.winfo_height() + 2
        screen_h = self.winfo_screenheight()
        if y_below + popup_h > screen_h - 40:
            y = max(10, self.winfo_rooty() - popup_h - 2)
        else:
            y = y_below

        self._popup.geometry(f"{width}x{popup_h}+{x}+{y}")
        self._popup.deiconify()
        self._popup.lift()

    def close_dropdown(self) -> None:
        global _ACTIVE_DROPDOWN_POPUP
        if _ACTIVE_DROPDOWN_POPUP is self:
            _ACTIVE_DROPDOWN_POPUP = None
        if self._popup is not None:
            try:
                if self._popup.winfo_exists():
                    self._popup.destroy()
            except Exception:
                pass
        self._popup = None
        self._popup_border = None
        self._listbox = None
        self._scrollbar = None
        try:
            self._btn_toggle.configure(text="▼")
        except Exception:
            pass

    def _on_destroy(self, event) -> None:
        if event.widget is self:
            self.close_dropdown()

    def _on_listbox_motion(self, event) -> None:
        if self._listbox is None or self._listbox.size() == 0:
            return
        idx = self._listbox.nearest(event.y)
        if 0 <= idx < self._listbox.size():
            self._listbox.selection_clear(0, "end")
            self._listbox.selection_set(idx)
            self._listbox.activate(idx)

    def _on_listbox_click(self, event) -> str:
        if self._listbox is None or self._listbox.size() == 0:
            return "break"
        idx = self._listbox.nearest(event.y)
        if 0 <= idx < self._listbox.size():
            self._commit_listbox_index(idx)
        return "break"

    def _commit_listbox_index(self, idx: int) -> None:
        if self._listbox is None:
            return
        raw = self._listbox.get(idx)
        val = raw.lstrip(" ") if isinstance(raw, str) else str(raw)
        self.set(val)
        self.close_dropdown()
        if callable(self._command):
            try:
                self._command(val)
            except Exception:
                pass

    def _scroll_listbox(self, event, linux_direction: int = 0) -> str:
        if self._listbox is None:
            return "break"
        if linux_direction != 0:
            units = linux_direction * 3
        else:
            delta = getattr(event, "delta", 0)
            if not delta:
                return "break"
            if sys.platform == "darwin":
                units = -int(delta)
            else:
                direction = -1 if delta > 0 else 1
                step = max(1, abs(int(delta)) // 120)
                units = direction * step * 3
        try:
            self._listbox.yview_scroll(units, "units")
        except Exception:
            pass
        return "break"

    def _on_popup_mousewheel(self, event, linux_direction: int = 0) -> str:
        return self._scroll_listbox(event, linux_direction=linux_direction)

    def _on_entry_mousewheel(self, event, linux_direction: int = 0):
        if not self.is_popup_open():
            return None
        x_root = getattr(event, "x_root", -1)
        y_root = getattr(event, "y_root", -1)
        if self.is_pointer_inside_popup(x_root, y_root) or self.is_pointer_inside_self(x_root, y_root):
            return self._scroll_listbox(event, linux_direction=linux_direction)
        self.close_dropdown()
        return None

    def _on_key_release(self, event) -> None:
        if self._state == "disabled":
            return
        if event.keysym in (
            "Up", "Down", "Left", "Right", "Return", "Escape", "Tab",
            "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
        ):
            return
        typed = (self.get() or "").strip().lower()
        if not typed:
            self._filtered_values = list(self._all_values)
        else:
            matches = [v for v in self._all_values if typed in v.lower()]
            self._filtered_values = matches if matches else list(self._all_values)
        self.open_dropdown(show_all=False)

    def _on_key_down(self, _event) -> str:
        if self._state == "disabled":
            return "break"
        if not self.is_popup_open():
            self.open_dropdown(show_all=True)
            return "break"
        if self._listbox is None or self._listbox.size() == 0:
            return "break"
        sel = self._listbox.curselection()
        nxt = (sel[0] + 1) if sel else 0
        if nxt >= self._listbox.size():
            nxt = self._listbox.size() - 1
        self._listbox.selection_clear(0, "end")
        self._listbox.selection_set(nxt)
        self._listbox.activate(nxt)
        self._listbox.see(nxt)
        return "break"

    def _on_key_up(self, _event) -> str:
        if not self.is_popup_open() or self._listbox is None or self._listbox.size() == 0:
            return "break"
        sel = self._listbox.curselection()
        prv = (sel[0] - 1) if sel else 0
        if prv < 0:
            prv = 0
        self._listbox.selection_clear(0, "end")
        self._listbox.selection_set(prv)
        self._listbox.activate(prv)
        self._listbox.see(prv)
        return "break"

    def _on_key_return(self, _event) -> str:
        if self.is_popup_open() and self._listbox is not None:
            sel = self._listbox.curselection()
            if sel:
                self._commit_listbox_index(sel[0])
            else:
                self.close_dropdown()
        if callable(self._on_submit):
            try:
                self._on_submit(self.get())
            except Exception:
                pass
        return "break"

    def _on_key_escape(self, _event) -> str:
        if self.is_popup_open():
            self.close_dropdown()
            return "break"
        return ""


def reset_scroll_position(scrollable_widget) -> None:
    """Safely reset a CTkScrollableFrame's vertical scroll position to the top."""
    canvas = getattr(scrollable_widget, "_parent_canvas", None)
    if canvas is not None:
        try:
            canvas.yview_moveto(0.0)
        except Exception:
            pass


def enable_tab_mousewheel_scrolling(root, scrollable_tabs) -> None:
    """Enable reliable cross-platform mousewheel scrolling for CTkScrollableFrame tabs.

    - Supports Windows/macOS (<MouseWheel>) and Linux (<Button-4>/<Button-5>).
    - Routes mousewheel events to any open ScrollableDropdownCombo popup first so
      long municipality lists scroll smoothly without moving the tab behind them.
    - Preserves native scrolling inside multiline tk.Text / CTkTextbox widgets when
      they have scrollable content in the requested direction.
    - Prevents double-scrolling by returning "break" once handled.
    """
    valid_tabs = [t for t in scrollable_tabs if hasattr(t, "_parent_canvas")]
    if not valid_tabs:
        return

    def _find_target_tab(widget):
        cur = widget
        while cur is not None:
            for tab in valid_tabs:
                if cur is tab:
                    return tab
            cur = getattr(cur, "master", None)
        return None

    def _text_widget_can_scroll(widget, direction: int) -> bool:
        if not isinstance(widget, tk.Text):
            return False
        try:
            first, last = widget.yview()
        except Exception:
            return False
        if direction < 0 and first > 0.0:
            return True
        if direction > 0 and last < 1.0:
            return True
        return False

    def _on_mousewheel(event, linux_direction: int = 0):
        # Prioritize an open ScrollableDropdownCombo popup (especially on Windows
        # where <MouseWheel> is dispatched to the focused entry widget)
        active_dd = _ACTIVE_DROPDOWN_POPUP
        if active_dd is not None and active_dd.is_popup_open():
            x_root = getattr(event, "x_root", -1)
            y_root = getattr(event, "y_root", -1)
            if active_dd.is_pointer_inside_popup(x_root, y_root) or active_dd.is_pointer_inside_self(x_root, y_root):
                return active_dd._scroll_listbox(event, linux_direction=linux_direction)
            active_dd.close_dropdown()

        widget = getattr(event, "widget", None)
        if widget is None or isinstance(widget, tk.Listbox):
            return None

        tab = _find_target_tab(widget)
        if tab is None:
            return None
        try:
            if not tab.winfo_ismapped():
                return None
        except Exception:
            return None

        if linux_direction != 0:
            direction = linux_direction
            units = linux_direction * 3
        else:
            delta = getattr(event, "delta", 0)
            if not delta:
                return None
            if sys.platform == "darwin":
                direction = -1 if delta > 0 else 1
                units = -int(delta)
            else:
                direction = -1 if delta > 0 else 1
                step = max(1, abs(int(delta)) // 120)
                units = direction * step * 3

        # Let multiline text boxes scroll themselves if they still have room
        if _text_widget_can_scroll(widget, direction):
            return None

        canvas = getattr(tab, "_parent_canvas", None)
        if canvas is None:
            return None
        try:
            first, last = canvas.yview()
            if first <= 0.0 and last >= 1.0:
                return None
            canvas.yview_scroll(units, "units")
            return "break"
        except Exception:
            return None

    root.bind_all("<MouseWheel>", _on_mousewheel, add="+")
    root.bind_all("<Button-4>", lambda e: _on_mousewheel(e, linux_direction=-1), add="+")
    root.bind_all("<Button-5>", lambda e: _on_mousewheel(e, linux_direction=1), add="+")
