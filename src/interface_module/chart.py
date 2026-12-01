"""Виджет 2D-графика на QPainter: оси с адаптивными делениями, сетка,
зум колесом, панорамирование, кроссхэйр, маркеры, векторы, легенда.

График не зависит от физики — работает с мировыми координатами и сериями точек."""

from math import atan2, cos, floor, log10, pow as math_pow, sin, sqrt
from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import (QPainter, QPen, QColor, QBrush, QPainterPath,
                           QPolygonF, QFont, QFontDatabase)
from PySide6.QtWidgets import QWidget

MARGIN_LEFT = 64
MARGIN_BOTTOM = 40
MARGIN_TOP = 18
MARGIN_RIGHT = 18

BG_COLOR = QColor("#121418")
FRAME_COLOR = QColor("#262a33")
GRID_COLOR = QColor("#1e222b")
ZERO_LINE_COLOR = QColor("#2d3340")
AXIS_COLOR = QColor("#3a4150")
TEXT_COLOR = QColor("#848d9e")
TITLE_COLOR = QColor("#b8c0ce")
GROUND_FILL = QColor("#171a20")
GROUND_LINE = QColor("#363d4b")
GROUND_HATCH = QColor("#252a35")


def format_tick(value: float, step: float) -> str:
    """Подпись деления оси: без лишних нулей, с пробелом-разделителем тысяч."""
    decimals = max(0, min(4, int(-floor(log10(step))) if step < 1 else 0))
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    negative = text.startswith("-")
    digits = text.lstrip("-").replace(".", "")
    if len(digits) > 4:
        cleaned = text.lstrip("-")
        point = cleaned.find(".")
        int_part = cleaned if point == -1 else cleaned[:point]
        offset = len(int_part) % 3
        groups = [int_part[max(0, i - 3):i] for i in range(offset, len(int_part) + 3, 3)]
        int_part = " ".join([g for g in groups if g])
        rest = "" if point == -1 else cleaned[point:]
        text = int_part + rest
    return ("-" if negative else "") + text


def nice_step(raw: float) -> float:
    """Шаг сетки вида 1/2/5 × 10^k."""
    if raw <= 0:
        return 1.0
    magnitude = math_pow(10, floor(log10(raw)))
    for factor in (1.0, 2.0, 5.0, 10.0):
        if raw <= factor * magnitude:
            return factor * magnitude
    return 10 * magnitude


def _is_monotonic_x(points: list) -> bool:
    for i in range(1, len(points)):
        if points[i][0] < points[i - 1][0]:
            return False
    return True


class ChartWidget(QWidget):
    """График с набором кривых, маркеров, векторов и анимационным курсором.

    Серия: {points, color, width, dashed, name, visible, pickable, time}.
    Маркер: {x, y, color, label}. Вектор: {x, y, dx, dy, scale, color, label}.
    """
    hoverMoved = Signal(object)  # dict с ближайшей точкой серии | None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(240, 180)
        self.setMouseTracking(True)
        self.series: list[dict] = []
        self.markers: list[dict] = []
        self.vectors: list[dict] = []
        self.cursor: dict | None = None
        self.ground_y: float | None = None
        self.title = ""
        self.x_label = ""
        self.y_label = ""
        self.equal_scale = False
        self.show_grid = True
        self.show_legend = True
        self.view: tuple | None = None
        self._drag_start = None
        self._hover_world = None
        self._user_view = False
        self._mono_flags: list[bool] = []

        self._font_label = QFont(self.font())
        self._font_label.setPointSizeF(max(self.font().pointSizeF() * 0.88, 9.5))

        self._font_title = QFont(self.font())
        self._font_title.setPointSizeF(max(self.font().pointSizeF() * 0.92, 10.0))
        self._font_title.setWeight(QFont.Weight.DemiBold)

        self._font_mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self._font_mono.setPointSizeF(max(self.font().pointSizeF() * 0.84, 9.0))

    # ─── Публичный API ────────────────────────────────────────────────

    def set_series(self, series: list):
        self.series = series
        self._mono_flags = [_is_monotonic_x(s.get("points", [])) for s in series]
        self.fit_all()

    def set_markers(self, markers: list):
        self.markers = markers
        self.update()

    def set_vectors(self, vectors: list):
        self.vectors = vectors
        self.update()

    def set_cursor(self, cursor: dict | None):
        self.cursor = cursor
        self.update()

    def fit_all(self):
        """Подгонка вида под все видимые данные (с отступами)."""
        xs, ys = [], []
        for s in self.series:
            if not s.get("visible", True):
                continue
            xs.extend(p[0] for p in s["points"])
            ys.extend(p[1] for p in s["points"])
        if self.cursor:
            xs.append(self.cursor["x"]); ys.append(self.cursor["y"])
        for m in self.markers:
            xs.append(m["x"]); ys.append(m["y"])
        if not xs:
            self.view = None
            self.update()
            return
        xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
        span_x = max(xmax - xmin, 1e-6)
        span_y = max(ymax - ymin, 1e-6)
        pad_x = span_x * 0.05 + (0.2 if span_x < 1.0 else 0.0)
        pad_y = span_y * 0.10 + (0.2 if span_y < 1.0 else 0.0)
        if xmin >= 0:
            xmin = 0.0
        else:
            xmin -= pad_x
        self.view = (xmin, xmax + pad_x, ymin - pad_y, ymax + pad_y)
        if self.ground_y is not None:
            self.view = (self.view[0], self.view[1],
                         min(self.view[2], self.ground_y - pad_y * 0.45),
                         self.view[3])
        self._apply_equal_scale()
        self._user_view = False
        self.update()

    def reset_view(self):
        self.fit_all()

    def resizeEvent(self, event):
        if self.equal_scale and not self._user_view:
            self.fit_all()
        super().resizeEvent(event)

    # ─── Преобразования координат ─────────────────────────────────────

    def _plot_rect(self) -> QRectF:
        top = MARGIN_TOP + (18 if self.title else 0)
        return QRectF(MARGIN_LEFT, top,
                      max(self.width() - MARGIN_LEFT - MARGIN_RIGHT, 10),
                      max(self.height() - top - MARGIN_BOTTOM, 10))

    def _apply_equal_scale(self):
        """Одинаковое количество метров на пиксель по осям."""
        if not self.equal_scale or not self.view:
            return
        xmin, xmax, ymin, ymax = self.view
        rect = self._plot_rect()
        scale_x = (xmax - xmin) / rect.width()
        scale_y = (ymax - ymin) / rect.height()
        scale = max(scale_x, scale_y, 1e-9)
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        half_w, half_h = scale * rect.width() / 2, scale * rect.height() / 2
        self.view = (cx - half_w, cx + half_w, cy - half_h, cy + half_h)

    def _to_screen(self, x: float, y: float) -> QPointF:
        xmin, xmax, ymin, ymax = self.view
        rect = self._plot_rect()
        dx = max(xmax - xmin, 1e-12)
        dy = max(ymax - ymin, 1e-12)
        sx = rect.left() + (x - xmin) / dx * rect.width()
        sy = rect.bottom() - (y - ymin) / dy * rect.height()
        return QPointF(sx, sy)

    def _to_world(self, sx: float, sy: float) -> tuple:
        xmin, xmax, ymin, ymax = self.view
        rect = self._plot_rect()
        x = xmin + (sx - rect.left()) / rect.width() * (xmax - xmin)
        y = ymin + (rect.bottom() - sy) / rect.height() * (ymax - ymin)
        return x, y

    # ─── События мыши: зум, пан, кроссхэйр ─────────────────────────────

    def wheelEvent(self, event):
        if not self.view:
            return
        # Прокрутка вверх — приближение, вниз — отдаление
        factor = 1 / 1.15 if event.angleDelta().y() > 0 else 1.15
        wx, wy = self._to_world(event.position().x(), event.position().y())
        xmin, xmax, ymin, ymax = self.view
        xmin = wx + (xmin - wx) * factor
        xmax = wx + (xmax - wx) * factor
        ymin = wy + (ymin - wy) * factor
        ymax = wy + (ymax - wy) * factor
        self.view = (xmin, xmax, ymin, ymax)
        self._apply_equal_scale()
        self._user_view = True
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = (event.position().x(), event.position().y(), self.view)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag_start and self.view:
            sx0, sy0, (xmin0, xmax0, ymin0, ymax0) = self._drag_start
            rect = self._plot_rect()
            dx_world = (pos.x() - sx0) / rect.width() * (xmax0 - xmin0)
            dy_world = (pos.y() - sy0) / rect.height() * (ymax0 - ymin0)
            self.view = (xmin0 - dx_world, xmax0 - dx_world, ymin0 + dy_world, ymax0 + dy_world)
            self._user_view = True
            self.update()
            return
        if self.view:
            self._hover_world = self._to_world(pos.x(), pos.y())
            self._emit_hover(pos)
            self.update()

    def mouseReleaseEvent(self, event):
        self._drag_start = None

    def mouseDoubleClickEvent(self, event):
        self.fit_all()

    def leaveEvent(self, event):
        self._hover_world = None
        self.hoverMoved.emit(None)
        self.update()

    def _emit_hover(self, pos):
        """Ближайшая точка среди pickable-серий в радиусе 18 px."""
        best = None
        best_dist = 18.0
        wx, _ = self._to_world(pos.x(), pos.y())
        for idx, s in enumerate(self.series):
            if not s.get("pickable") or not s.get("visible", True):
                continue
            points = s["points"]
            if not points:
                continue
            monotonic = idx < len(self._mono_flags) and self._mono_flags[idx]
            if monotonic:
                lo, hi = 0, len(points) - 1
                while lo < hi:
                    mid = (lo + hi) // 2
                    if points[mid][0] < wx:
                        lo = mid + 1
                    else:
                        hi = mid
                candidates = range(max(0, lo - 3), min(len(points), lo + 4))
            else:
                candidates = range(len(points))

            for i in candidates:
                sp = self._to_screen(*points[i])
                dist = sqrt((sp.x() - pos.x()) ** 2 + (sp.y() - pos.y()) ** 2)
                if dist < best_dist:
                    best_dist = dist
                    best = {"series": s, "index": i}

        if best:
            s, i = best["series"], best["index"]
            times = s.get("time")
            self.hoverMoved.emit({
                "name": s.get("name", ""), "color": s.get("color"),
                "index": i, "t": times[i] if times and i < len(times) else None,
                "x": s["points"][i][0], "y": s["points"][i][1],
                "world": self._hover_world,
            })
        else:
            self.hoverMoved.emit({"world": self._hover_world} if self._hover_world else None)

    # ─── Отрисовка ────────────────────────────────────────────────────

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.fillRect(self.rect(), BG_COLOR)
        painter.setPen(QPen(FRAME_COLOR, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)

        if self.title:
            painter.setFont(self._font_title)
            painter.setPen(TITLE_COLOR)
            painter.drawText(QPointF(MARGIN_LEFT, 22), self.title)

        if not self.view:
            painter.setFont(self._font_label)
            painter.setPen(TEXT_COLOR)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "Нет данных — нажмите «Запустить»")
            return

        rect = self._plot_rect()
        painter.setClipRect(rect)

        self._draw_grid(painter, rect)
        self._draw_ground(painter, rect)
        self._draw_series(painter)
        self._draw_markers(painter)
        self._draw_vectors(painter)
        self._draw_cursor(painter)
        self._draw_crosshair(painter, rect)

        painter.setClipping(False)
        self._draw_axes(painter, rect)
        if self.show_legend:
            self._draw_legend(painter, rect)

    def _draw_grid(self, painter, rect):
        if not self.show_grid:
            return
        xmin, xmax, ymin, ymax = self.view
        step_x = nice_step((xmax - xmin) / 7)
        step_y = nice_step((ymax - ymin) / 6)

        x = floor(xmin / step_x) * step_x
        while x <= xmax + step_x * 1e-6:
            sp = self._to_screen(x, 0)
            is_zero = abs(x) < step_x * 1e-4
            painter.setPen(QPen(ZERO_LINE_COLOR if is_zero else GRID_COLOR, 1))
            painter.drawLine(QPointF(sp.x(), rect.top()), QPointF(sp.x(), rect.bottom()))
            x += step_x

        y = floor(ymin / step_y) * step_y
        while y <= ymax + step_y * 1e-6:
            sp = self._to_screen(0, y)
            is_zero = abs(y) < step_y * 1e-4
            painter.setPen(QPen(ZERO_LINE_COLOR if is_zero else GRID_COLOR, 1))
            painter.drawLine(QPointF(rect.left(), sp.y()), QPointF(rect.right(), sp.y()))
            y += step_y

    def _draw_axes(self, painter, rect):
        painter.setPen(QPen(AXIS_COLOR, 1))
        painter.drawLine(QPointF(rect.left(), rect.top()), QPointF(rect.left(), rect.bottom()))
        painter.drawLine(QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom()))

        xmin, xmax, ymin, ymax = self.view
        step_x = nice_step((xmax - xmin) / 7)
        step_y = nice_step((ymax - ymin) / 6)

        painter.setFont(self._font_mono)
        painter.setPen(QPen(TEXT_COLOR))

        x = floor(xmin / step_x) * step_x
        while x <= xmax + step_x * 1e-6:
            sp = self._to_screen(x, 0)
            if rect.left() - 2 <= sp.x() <= rect.right() + 2:
                painter.setPen(QPen(AXIS_COLOR, 1))
                painter.drawLine(QPointF(sp.x(), rect.bottom()), QPointF(sp.x(), rect.bottom() + 4))
                painter.setPen(QPen(TEXT_COLOR))
                tick_rect = QRectF(sp.x() - 36, rect.bottom() + 5, 72, 16)
                painter.drawText(tick_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                                 format_tick(x, step_x))
            x += step_x

        y = floor(ymin / step_y) * step_y
        while y <= ymax + step_y * 1e-6:
            sp = self._to_screen(0, y)
            if rect.top() - 2 <= sp.y() <= rect.bottom() + 2:
                painter.setPen(QPen(AXIS_COLOR, 1))
                painter.drawLine(QPointF(rect.left() - 4, sp.y()), QPointF(rect.left(), sp.y()))
                painter.setPen(QPen(TEXT_COLOR))
                tick_rect = QRectF(4, sp.y() - 8, rect.left() - 10, 16)
                painter.drawText(tick_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 format_tick(y, step_y))
            y += step_y

        painter.setFont(self._font_label)
        painter.setPen(QPen(TEXT_COLOR))
        if self.x_label:
            label_rect = QRectF(rect.left(), self.height() - 18, rect.width(), 16)
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                             self.x_label)
        if self.y_label:
            painter.save()
            painter.translate(13, rect.center().y())
            painter.rotate(-90)
            w = painter.fontMetrics().horizontalAdvance(self.y_label)
            painter.drawText(QPointF(-w / 2, 0), self.y_label)
            painter.restore()

    def _draw_ground(self, painter, rect):
        if self.ground_y is None:
            return
        sp = self._to_screen(0, self.ground_y)
        if sp.y() <= rect.bottom():
            fill_top = max(sp.y(), rect.top())
            painter.fillRect(QRectF(rect.left(), fill_top, rect.width(), rect.bottom() - fill_top),
                             GROUND_FILL)
        if rect.top() <= sp.y() <= rect.bottom():
            painter.setPen(QPen(GROUND_LINE, 1.5))
            painter.drawLine(QPointF(rect.left(), sp.y()), QPointF(rect.right(), sp.y()))
            painter.setPen(QPen(GROUND_HATCH, 1))
            step = 12
            y0 = sp.y()
            for x in range(int(rect.left()), int(rect.right()) + step, step):
                painter.drawLine(QPointF(x, y0), QPointF(x - 6, y0 + 6))

    def _draw_series(self, painter):
        for s in self.series:
            if not s.get("visible", True) or not s["points"]:
                continue
            pen = QPen(QColor(s.get("color", "#4c8bf5")), s.get("width", 2.0))
            if s.get("dashed"):
                pen.setDashPattern([5, 4])
            pen.setCosmetic(True)
            painter.setPen(pen)
            path = QPainterPath()
            sp = self._to_screen(*s["points"][0])
            path.moveTo(sp)
            for point in s["points"][1:]:
                path.lineTo(self._to_screen(*point))
            painter.drawPath(path)

    def _draw_markers(self, painter):
        painter.setFont(self._font_label)
        rect = self._plot_rect()
        for m in self.markers:
            sp = self._to_screen(m["x"], m["y"])
            color = QColor(m.get("color", "#e5c07b"))
            painter.setPen(QPen(BG_COLOR, 1.5))
            painter.setBrush(QBrush(color))
            painter.drawEllipse(sp, 3.8, 3.8)
            if m.get("label"):
                label_width = painter.fontMetrics().horizontalAdvance(m["label"])
                label_x = sp.x() + 7
                if label_x + label_width > rect.right() - 6:
                    label_x = sp.x() - 7 - label_width
                label_y = max(rect.top() + 14, sp.y() - 7)
                painter.setPen(QPen(color.lighter(115)))
                painter.drawText(QPointF(label_x, label_y), m["label"])

    def _draw_vectors(self, painter):
        """Стрелки (скорость, ускорение) у летящего снаряда."""
        painter.setFont(self._font_mono)
        for v in self.vectors:
            start = self._to_screen(v["x"], v["y"])
            length = sqrt(v["dx"] ** 2 + v["dy"] ** 2) * v.get("scale", 1.0) * self.width() / 900
            length = min(length, v.get("max_px", 130))
            if length < 2:
                continue
            angle = atan2(-v["dy"], v["dx"])
            end = QPointF(start.x() + length * cos(angle),
                          start.y() + length * sin(angle))
            color = QColor(v.get("color", "#3fb984"))
            pen = QPen(color, 1.8)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QBrush(color))
            painter.drawLine(start, end)
            arrow = QPolygonF([
                end,
                QPointF(end.x() - 8 * cos(angle - 0.38), end.y() - 8 * sin(angle - 0.38)),
                QPointF(end.x() - 8 * cos(angle + 0.38), end.y() - 8 * sin(angle + 0.38)),
            ])
            painter.drawPolygon(arrow)
            if v.get("label"):
                painter.drawText(QPointF(end.x() + 5, end.y() - 3), v["label"])

    def _draw_cursor(self, painter):
        if not self.cursor:
            return
        sp = self._to_screen(self.cursor["x"], self.cursor["y"])
        color = QColor(self.cursor.get("color", "#ffffff"))
        painter.setPen(QPen(BG_COLOR, 2))
        painter.setBrush(QBrush(color))
        painter.drawEllipse(sp, 5.5, 5.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor("#ffffff")))
        painter.drawEllipse(sp, 2.0, 2.0)

    def _draw_crosshair(self, painter, rect):
        if not self._hover_world:
            return
        wx, wy = self._hover_world
        sp = self._to_screen(wx, wy)
        pen = QPen(QColor("#4c8bf555"), 1)
        pen.setDashPattern([3, 3])
        painter.setPen(pen)
        if rect.left() <= sp.x() <= rect.right():
            painter.drawLine(QPointF(sp.x(), rect.top()), QPointF(sp.x(), rect.bottom()))
        if rect.top() <= sp.y() <= rect.bottom():
            painter.drawLine(QPointF(rect.left(), sp.y()), QPointF(rect.right(), sp.y()))

    def _draw_legend(self, painter, rect):
        visible, seen = [], set()
        for s in self.series:
            key = (s.get("name"), bool(s.get("dashed")))
            if s.get("name") and s.get("visible", True) and key not in seen:
                seen.add(key)
                visible.append(s)
        if not visible:
            return
        painter.setFont(self._font_label)
        line_h = 17
        width = max(painter.fontMetrics().horizontalAdvance(s["name"]) for s in visible) + 34
        box = QRectF(rect.right() - width - 6, rect.top() + 6, width, line_h * len(visible) + 8)
        painter.setPen(QPen(QColor("#282d37"), 1))
        painter.setBrush(QBrush(QColor("#14171ce6")))
        painter.drawRoundedRect(box, 4, 4)
        for i, s in enumerate(visible):
            y = box.top() + 4 + line_h * i
            pen = QPen(QColor(s.get("color", "#4c8bf5")), 2.2)
            if s.get("dashed"):
                pen.setDashPattern([4, 3])
            painter.setPen(pen)
            painter.drawLine(QPointF(box.left() + 8, y + 9), QPointF(box.left() + 22, y + 9))
            painter.setPen(QPen(TEXT_COLOR))
            painter.drawText(QPointF(box.left() + 28, y + 13), s["name"])
