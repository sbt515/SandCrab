"""Reusable UI widgets for SandCrab — update only when values change."""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from sandcrab import theme as T


def set_text(widget: ctk.CTkBaseClass, text: str, **configure_kwargs) -> bool:
    """Set label text only if it changed. Returns True when updated."""
    try:
        current = widget.cget("text")
    except Exception:
        current = None
    if current == text and not configure_kwargs:
        return False
    if configure_kwargs:
        widget.configure(text=text, **configure_kwargs)
    else:
        widget.configure(text=text)
    return True


class Card(ctk.CTkFrame):
    def __init__(self, master, title: str | None = None, **kwargs):
        kwargs.setdefault("fg_color", T.BG_CARD)
        kwargs.setdefault("corner_radius", 12)
        kwargs.setdefault("border_width", 1)
        kwargs.setdefault("border_color", T.BORDER)
        super().__init__(master, **kwargs)
        self.grid_columnconfigure(0, weight=1)
        self._row = 0
        if title:
            ctk.CTkLabel(
                self,
                text=title,
                font=T.FONTS["heading"],
                text_color=T.SAND,
                anchor="w",
            ).grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
            self._row = 1

    def body(self) -> "Card":
        return self

    def next_row(self) -> int:
        r = self._row
        self._row += 1
        return r


class KeyValueGrid(ctk.CTkFrame):
    """Key/value grid that creates rows once, then updates values in place.

    When ``wrap`` is True (default), value labels word-wrap to the available
    width so long fields (e.g. multi-drive Storage) stay inside the window.
    """

    def __init__(
        self,
        master,
        columns: int = 2,
        wrap: bool = True,
        key_min_width: int = 130,
        **kwargs,
    ):
        kwargs.setdefault("fg_color", "transparent")
        super().__init__(master, **kwargs)
        self.columns = columns
        self.wrap = wrap
        self.key_min_width = key_min_width
        self._wraplength = 520
        for i in range(columns * 2):
            # Keys fixed-ish width; values expand and wrap
            if i % 2 == 0:
                self.grid_columnconfigure(i, weight=0, minsize=key_min_width)
            else:
                self.grid_columnconfigure(i, weight=1)
        self._items: dict[str, ctk.CTkLabel] = {}
        self._key_labels: dict[str, ctk.CTkLabel] = {}
        self._order: list[str] = []
        self._values: dict[str, str] = {}
        if wrap:
            self.bind("<Configure>", self._on_configure, add="+")

    def _on_configure(self, event=None) -> None:
        if not self.wrap or not self._items:
            return
        try:
            w = int(self.winfo_width())
        except Exception:
            return
        if w <= 1:
            return
        # Available width for value column(s): total − key columns − padding
        key_cols = self.columns
        usable = max(160, w - (self.key_min_width * key_cols) - (24 * self.columns))
        if self.columns > 1:
            usable = max(120, usable // self.columns)
        if abs(usable - self._wraplength) < 12:
            return
        self._wraplength = usable
        for lbl in self._items.values():
            try:
                lbl.configure(wraplength=usable)
            except Exception:
                pass

    def set_rows(self, pairs: list[tuple[str, str]], force_rebuild: bool = False) -> None:
        keys = [k for k, _ in pairs]
        if not force_rebuild and keys == self._order and self._items:
            for key, val in pairs:
                self.update_value(key, val)
            return

        for w in self.winfo_children():
            w.destroy()
        self._items.clear()
        self._key_labels.clear()
        self._order = []
        self._values.clear()

        for idx, (key, val) in enumerate(pairs):
            r = idx // self.columns
            c = (idx % self.columns) * 2
            kl = ctk.CTkLabel(
                self,
                text=key,
                font=T.FONTS["small"],
                text_color=T.TEXT_MUTED,
                anchor="nw",
                width=self.key_min_width,
            )
            kl.grid(row=r, column=c, sticky="nw", padx=(8, 4), pady=4)
            lbl_kwargs: dict = {
                "text": val,
                "font": T.FONTS["body"],
                "text_color": T.TEXT,
                "anchor": "nw",
                "justify": "left",
            }
            if self.wrap:
                lbl_kwargs["wraplength"] = self._wraplength
            lbl = ctk.CTkLabel(self, **lbl_kwargs)
            lbl.grid(row=r, column=c + 1, sticky="ew", padx=(0, 12), pady=4)
            self._key_labels[key] = kl
            self._items[key] = lbl
            self._order.append(key)
            self._values[key] = val

        # Recompute wrap once laid out
        if self.wrap:
            self.after(50, self._on_configure)

    def update_value(self, key: str, val: str) -> bool:
        if key not in self._items:
            return False
        if self._values.get(key) == val:
            return False
        self._values[key] = val
        # wraplength is applied in _on_configure when the width actually changes
        self._items[key].configure(text=val)
        return True

    def update_values(self, mapping: dict[str, str]) -> None:
        for key, val in mapping.items():
            self.update_value(key, val)


class StatBadge(ctk.CTkFrame):
    def __init__(self, master, label: str, value: str = "—", accent: str = T.CORAL, **kwargs):
        kwargs.setdefault("fg_color", T.BG_PANEL)
        kwargs.setdefault("corner_radius", 10)
        kwargs.setdefault("border_width", 1)
        kwargs.setdefault("border_color", T.BORDER)
        super().__init__(master, **kwargs)
        self._value = value
        self._accent = accent
        ctk.CTkLabel(
            self, text=label, font=T.FONTS["small"], text_color=T.TEXT_MUTED
        ).pack(anchor="w", padx=12, pady=(10, 0))
        # Plain Tk label: live numbers repaint without a CustomTkinter canvas redraw.
        self.value_lbl = tk.Label(
            self,
            text=value,
            font=T.FONTS["stat"],
            fg=accent,
            bg=T.BG_PANEL,
            anchor="w",
            bd=0,
            highlightthickness=0,
            padx=0,
            pady=0,
        )
        self.value_lbl.pack(anchor="w", padx=12, pady=(2, 10))

    def set(self, value: str) -> bool:
        if self._value == value:
            return False
        self._value = value
        self.value_lbl.configure(text=value)
        return True


class ProgressRow(ctk.CTkFrame):
    def __init__(self, master, label: str, **kwargs):
        kwargs.setdefault("fg_color", T.BG_CARD)
        super().__init__(master, **kwargs)
        self.grid_columnconfigure(1, weight=1)
        self._text = "—"
        self._fraction = -1.0
        self._color = T.CORAL
        self.label = ctk.CTkLabel(
            self, text=label, font=T.FONTS["small"], text_color=T.TEXT, width=90, anchor="w"
        )
        self.label.grid(row=0, column=0, sticky="w")
        self.bar = ctk.CTkProgressBar(
            self, height=12, progress_color=T.CORAL, fg_color=T.BG_HOVER
        )
        self.bar.grid(row=0, column=1, sticky="ew", padx=8)
        self.bar.set(0)
        self.value = tk.Label(
            self,
            text="—",
            font=T.FONTS["mono_sm"],
            fg=T.TEXT_MUTED,
            bg=T.BG_CARD,
            anchor="e",
            bd=0,
            highlightthickness=0,
        )
        self.value.grid(row=0, column=2, sticky="e")

    def set(self, fraction: float, text: str) -> bool:
        frac = max(0.0, min(1.0, fraction))
        if frac >= 0.9:
            color = T.DANGER
        elif frac >= 0.75:
            color = T.WARNING
        else:
            color = T.CORAL

        changed = False
        # Avoid micro-updates that thrash the progress bar
        if abs(frac - self._fraction) >= 0.005:
            self._fraction = frac
            self.bar.set(frac)
            changed = True
        if text != self._text:
            self._text = text
            self.value.configure(text=text)
            changed = True
        if color != self._color:
            self._color = color
            self.bar.configure(progress_color=color)
            changed = True
        return changed


class ScrollableTab(ctk.CTkScrollableFrame):
    def __init__(self, master, **kwargs):
        kwargs.setdefault("fg_color", T.BG_DARK)
        kwargs.setdefault("corner_radius", 0)
        super().__init__(master, **kwargs)
        self.grid_columnconfigure(0, weight=1)
        # CTk binds MouseWheel on every scrollable frame. Only the visible tab scrolls.
        self._wheel_enabled = False

    def set_wheel_enabled(self, enabled: bool) -> None:
        self._wheel_enabled = bool(enabled)

    def _mouse_wheel_all(self, event):
        if not self._wheel_enabled:
            return
        super()._mouse_wheel_all(event)


def fmt_temp(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:.0f} °C"


def fmt_mhz(v: float | None) -> str:
    if v is None:
        return "—"
    if v >= 1000:
        return f"{v / 1000:.2f} GHz"
    return f"{v:.0f} MHz"


def fmt_w(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:.1f} W"


def fmt_pct(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:.0f} %"


def fmt_mb(v: float | None) -> str:
    if v is None:
        return "—"
    if v >= 1024:
        return f"{v / 1024:.1f} GB"
    return f"{v:.0f} MB"
