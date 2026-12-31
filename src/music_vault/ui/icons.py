"""Zero-dependency SVG vector icon renderer and UI helper utilities."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QDialogButtonBox

from ..i18n import t

# Minimalist 24x24 stroke icons (round caps/joins, stroke-width 1.8)
_ICON_PATHS: dict[str, str] = {
    "library": (
        '<path d="M4 19.5V5.5a1 1 0 0 1 1-1h2.5a1 1 0 0 1 1 1v14"/>'
        '<path d="M8.5 19.5h11a1 1 0 0 0 1-1v-11a1 1 0 0 0-1-1h-2.5"/>'
        '<path d="M12.5 4.5v15"/><path d="M16 7.5l3 11.5"/>'
    ),
    "image_off": (
        '<path d="M3 3l18 18"/>'
        '<path d="M10.4 4.1H19a2 2 0 0 1 2 2v8.6"/>'
        '<path d="M20.6 19.1A2 2 0 0 1 19 20H5a2 2 0 0 1-2-2V6a2 2 0 0 1 .9-1.7"/>'
        '<path d="M3 16l4.5-4.5a2 2 0 0 1 2.8 0L13 14.2"/>'
        '<path d="M14.8 12.4l1.1-1.1a2 2 0 0 1 2.8 0L21 13.5"/>'
    ),
    "file_text_off": (
        '<path d="M3 3l18 18"/>'
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<path d="M14 2v6h6"/>'
        '<path d="M8 13h2"/><path d="M14 13h2"/><path d="M8 17h5"/>'
    ),
    "alert_triangle": (
        '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>'
        '<path d="M12 9v4.5"/><path d="M12 17h.01"/>'
    ),
    "folder": ('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'),
    "folder_plus": (
        '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
        '<path d="M12 10.5v5"/><path d="M9.5 13h5"/>'
    ),
    "folder_open": (
        '<path d="M3 19a2 2 0 0 0 2 2h12.2a2 2 0 0 0 1.9-1.4L21 11H7.5a2 2 0 0 0-1.9 1.4L3 19z"/>'
        '<path d="M3 19V6a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v3"/>'
    ),
    "refresh": ('<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>'),
    "more_horizontal": (
        '<circle cx="6" cy="12" r="1.4" fill="{color}" stroke="none"/>'
        '<circle cx="12" cy="12" r="1.4" fill="{color}" stroke="none"/>'
        '<circle cx="18" cy="12" r="1.4" fill="{color}" stroke="none"/>'
    ),
    "globe": (
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M3.5 9h17"/><path d="M3.5 15h17"/>'
        '<path d="M12 3a13.5 13.5 0 0 1 0 18"/>'
        '<path d="M12 3a13.5 13.5 0 0 0 0 18"/>'
    ),
    "sliders": (
        '<path d="M4 21v-7"/><path d="M4 10V3"/>'
        '<path d="M12 21v-9"/><path d="M12 8V3"/>'
        '<path d="M20 21v-5"/><path d="M20 12V3"/>'
        '<path d="M2 14h4"/><path d="M10 8h4"/><path d="M18 16h4"/>'
    ),
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33'
        " 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06"
        "a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09"
        "a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0"
        " 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33"
        "l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4"
        'h-.09a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    "search": ('<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.8-3.8"/>'),
    "sparkles": (
        '<path d="M12 3l1.7 5.3L19 10l-5.3 1.7L12 17l-1.7-5.3L5 10l5.3-1.7L12 3z"/>'
        '<path d="M19 3v4"/><path d="M17 5h4"/>'
        '<path d="M5 17v3"/><path d="M3.5 18.5h3"/>'
    ),
    "save": (
        '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>'
        '<path d="M17 21v-8H7v8"/><path d="M7 3v5h8"/>'
    ),
    "rotate_ccw": ('<path d="M3 12a9 9 0 1 0 2.64-6.36"/><path d="M3 3v6h6"/>'),
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "trash": (
        '<path d="M3 6h18"/>'
        '<path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/>'
        '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>'
        '<path d="M10 11v6"/><path d="M14 11v6"/>'
    ),
    "upload": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M17 8l-5-5-5 5"/><path d="M12 3v12"/>'
    ),
    "file_import": (
        '<path d="M4 20a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7l-5-5H6a2 2 0 0 0-2 2v4"/>'
        '<path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
        '<path d="M2 14h10"/>'
        '<path d="M9 11l3 3-3 3"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="11" height="11" rx="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    "music_note": (
        '<path d="M9 18V6l11-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>'
    ),
    "layers": ('<path d="M12 3L2 8l10 5 10-5-10-5z"/><path d="M2 13l10 5 10-5"/><path d="M2 18l10 5 10-5"/>'),
    "download": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5"/><path d="M12 15V3"/>'
    ),
    "x": '<path d="M18 6L6 18"/><path d="M6 6l12 12"/>',
    "check": '<path d="M20 6L9 17l-5-5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 8h.01"/>',
    "chevron_up": '<path d="M6 15l6-6 6 6"/>',
    "chevron_down": '<path d="M6 9l6 6 6-6"/>',
}


def asset_path(filename: str) -> str:
    """Return a POSIX path to an asset in ui/assets/ suitable for Qt QSS url(...)."""
    return Path(__file__).resolve().parent.joinpath("assets", filename).as_posix()


@lru_cache(maxsize=256)
def make_pixmap(name: str, color: str = "#cbd5e1", size: int = 16) -> QPixmap:
    """Render a crisp HiDPI stroke SVG icon into a QPixmap."""
    body = _ICON_PATHS.get(name, _ICON_PATHS["info"]).replace("{color}", color)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    dpr = 2.0
    px_size = max(1, int(round(size * dpr)))
    pixmap = QPixmap(px_size, px_size)
    pixmap.fill(Qt.GlobalColor.transparent)

    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, px_size, px_size))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def make_icon(name: str, color: str = "#cbd5e1", size: int = 16) -> QIcon:
    """Return a QIcon backed by a crisp HiDPI SVG pixmap."""
    return QIcon(make_pixmap(name, color=color, size=size))


def rounded_pixmap(src: QPixmap, size: int, radius: int) -> QPixmap:
    """Center-crop a QPixmap to a square and clip it with smooth rounded corners."""
    if src.isNull():
        return placeholder_cover_pixmap(size=size, radius=radius)
    dpr = 2.0
    px = max(1, int(round(size * dpr)))
    rad = radius * dpr

    scaled = src.scaled(
        px,
        px,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x_off = max(0, (scaled.width() - px) // 2)
    y_off = max(0, (scaled.height() - px) // 2)
    cropped = scaled.copy(x_off, y_off, px, px)

    out = QPixmap(px, px)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, px, px), rad, rad)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    out.setDevicePixelRatio(dpr)
    return out


@lru_cache(maxsize=16)
def placeholder_cover_pixmap(size: int = 38, radius: int = 6) -> QPixmap:
    """Return a dark rounded placeholder tile with a subtle music note icon."""
    dpr = 2.0
    px = max(1, int(round(size * dpr)))
    rad = radius * dpr

    out = QPixmap(px, px)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    rect = QRectF(0.5, 0.5, px - 1, px - 1)
    painter.setBrush(QColor("#202634"))
    painter.setPen(QColor("#2b3346"))
    painter.drawRoundedRect(rect, rad, rad)

    note_size = max(12, int(round(size * 0.48)))
    note_pm = make_pixmap("music_note", color="#5f6b85", size=note_size)
    draw_w = note_size * dpr
    painter.drawPixmap(
        QRectF((px - draw_w) / 2.0, (px - draw_w) / 2.0, draw_w, draw_w),
        note_pm,
        QRectF(0, 0, note_pm.width(), note_pm.height()),
    )
    painter.end()
    out.setDevicePixelRatio(dpr)
    return out


def localize_button_box(
    box: QDialogButtonBox,
    ok_text: str | None = None,
    cancel_text: str | None = None,
    ok_primary: bool = True,
) -> None:
    """Translate standard QDialogButtonBox buttons to Chinese and style the primary action."""
    for std_btn, label, is_primary in (
        (QDialogButtonBox.StandardButton.Ok, ok_text or t("common.ok"), ok_primary),
        (QDialogButtonBox.StandardButton.Save, ok_text or t("common.save"), ok_primary),
        (QDialogButtonBox.StandardButton.Cancel, cancel_text or t("common.cancel"), False),
        (QDialogButtonBox.StandardButton.Close, t("common.close"), False),
    ):
        btn = box.button(std_btn)
        if btn is not None:
            btn.setText(label)
            if is_primary:
                btn.setObjectName("primaryBtn")
                btn.setDefault(True)
