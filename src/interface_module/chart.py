"""Виджет 2D-графика и интерактивного поля визуализации на QPainter:
- оси с адаптивными делениями, сетка, зум колесом, панорамирование, кроссхэйр;
- исправленные векторы скорости и ускорения (согласованы с масштабом осей);
- рельефная/наклонная поверхность земли;
- интерактивное редактирование в поле: перетаскивание снаряда (x₀, h),
  перетаскивание стрелки запуска (v₀, α), добавление/перемещение/масштабирование/поворот
  множества мишеней с живым HUD изменяемых переменных и предпросмотром траектории."""

from math import atan2, cos, degrees, floor, hypot, log10, pi, pow as math_pow, radians, sin, sqrt
from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import (
    QPainter, QPen, QColor, QBrush, QPainterPath,
    QPolygonF, QFont, QFontDatabase, QAction,
)
from PySide6.QtWidgets import QWidget, QMenu

MARGIN_LEFT = 64
MARGIN_BOTTOM = 40
MARGIN_TOP = 18
MARGIN_RIGHT = 18

BG_COLOR = QColor("#121418")
FRAME_COLOR = QColor("#262a33")
FRAME_HOVER_COLOR = QColor("#3b82f6")
GRID_COLOR = QColor("#1e222b")
ZERO_LINE_COLOR = QColor("#2d3340")
AXIS_COLOR = QColor("#3a4150")
TEXT_COLOR = QColor("#848d9e")
TITLE_COLOR = QColor("#c7cfdc")
SUBTITLE_COLOR = QColor("#738199")
GROUND_FILL = QColor("#171a20")
GROUND_LINE = QColor("#3e4656")
GROUND_HATCH = QColor("#252a35")

LAUNCHER_COLOR = QColor("#38bdf8")
LAUNCHER_GLOW = QColor("#38bdf840")
TARGET_FILL = QColor("#273142cc")
TARGET_BORDER = QColor("#8899b5")
TARGET_SEL_FILL = QColor("#254573d8")
TARGET_SEL_BORDER = QColor("#60a5fa")
TARGET_HIT_COLOR = QColor("#e5c07b")


def format_tick(value: float, step: float) -> str:
    """Подпись деления оси: без лишних нулей, с пробелом-разделителем тысяч."""
    decimals = max(0, min(4, int(-floor(log10(step))) if step < 1 else 0))
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    negative = text.startswith("-")
    cleaned = text.lstrip("-")
    digits = cleaned.replace(".", "")
    if len(digits) > 4:
        point = cleaned.find(".")
        int_part = cleaned if point == -1 else cleaned[:point]
        offset = len(int_part) % 3
        groups = [int_part[max(0, i - 3):i] for i in range(offset, len(int_part) + 3, 3)]
        int_part = " ".join([g for g in groups if g])
        rest = "" if point == -1 else cleaned[point:]
        cleaned = int_part + rest
    return ("−" if negative else "") + cleaned


def _fmt_hud(value: float, digits: int = 1) -> str:
    if abs(value) < 1e-9:
        return "0"
    if abs(value) >= 1000:
        s = f"{value:,.1f}".replace(",", " ")
    elif abs(value) >= 100:
        s = f"{value:.1f}"
    elif abs(value) >= 1:
        s = f"{value:.{digits}f}"
    else:
        s = f"{value:.2f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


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
    """График и интерактивное поле визуализации.

    Серия: {points, color, width, dashed, name, visible, pickable, time}.
    Маркер: {x, y, color, label}.
    Вектор: {x, y, dx, dy, ref_mag, base_px, min_px, max_px, color, label, world_space}.
    """
    hoverMoved = Signal(object)              # dict с ближайшей точкой серии | None
    clicked = Signal()                       # клик по графику (для раскрытия на 2-й вкладке)
    launcherChanged = Signal(dict)           # {start_x, height, speed, angle}
    targetsChanged = Signal(list)            # list[TargetObject]
    targetSelected = Signal(object)          # target_id | None
    addTargetRequested = Signal(str, float, float)  # (shape, wx, wy)
    deleteTargetRequested = Signal(int)      # target_id
    duplicateTargetRequested = Signal(int)   # target_id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(220, 170)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

        self.series: list[dict] = []
        self.markers: list[dict] = []
        self.vectors: list[dict] = []
        self.horizontal_lines: list[dict] = []
        self.cursor: dict | None = None
        self.ground_y: float | None = None
        self.ground_fn = None
        self.ground_meta: dict | None = None

        self.title = ""
        self.subtitle = ""       # формула графика в заголовке
        self.x_label = ""
        self.y_label = ""
        self.equal_scale = False
        self.show_grid = True
        self.show_legend = True
        self.clickable = False   # режим кликабельной карточки на 2-й странице
        self.interactive = False # интерактивный режим (снаряд, стрелка, мишени)

        # Интерактивные сущности поля визуализатора
        self.launcher: dict | None = None  # {start_x, y0, height, speed, angle, ground_y}
        self.targets: list = []            # list[TargetObject]
        self.selected_target_id: int | None = None
        self.preview_points: list = []
        self.preview_hits: list = []
        self.preview_summary: dict | None = None

        self.view: tuple | None = None
        self._user_view = False
        self._mono_flags: list[bool] = []

        # Состояние мыши / перетаскивания
        self._hover_world: tuple | None = None
        self._hover_screen: QPointF | None = None
        self._hovered_widget = False
        self._hovered_handle: str | None = None
        self._press_pos: QPointF | None = None
        self._drag_mode: str | None = None   # None | pan | projectile | arrow | target_move | target_resize | target_rotate
        self._drag_state: dict = {}
        self._arrow_t_scale: float | None = None

        self._font_label = QFont(self.font())
        self._font_label.setPointSizeF(max(self.font().pointSizeF() * 0.88, 9.5))

        self._font_title = QFont(self.font())
        self._font_title.setPointSizeF(max(self.font().pointSizeF() * 0.92, 10.0))
        self._font_title.setWeight(QFont.Weight.DemiBold)

        self._font_mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self._font_mono.setPointSizeF(max(self.font().pointSizeF() * 0.84, 9.0))

        self._font_hud = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self._font_hud.setPointSizeF(max(self.font().pointSizeF() * 0.88, 9.5))

    # ─── Публичный API ────────────────────────────────────────────────

    def set_series(self, series: list, auto_fit: bool = True):
        self.series = series
        self._mono_flags = [_is_monotonic_x(s.get("points", [])) for s in series]
        if auto_fit:
            self.fit_all()
        else:
            self.update()

    def set_markers(self, markers: list):
        self.markers = markers
        self.update()

    def set_vectors(self, vectors: list):
        self.vectors = vectors
        self.update()

    def set_horizontal_lines(self, lines: list):
        self.horizontal_lines = lines
        self.update()

    def set_cursor(self, cursor: dict | None):
        self.cursor = cursor
        self.update()

    def set_ground(self, ground_fn=None, meta: dict | None = None):
        self.ground_fn = ground_fn
        self.ground_meta = meta
        self.update()

    def set_launcher(self, launcher: dict | None, reset_arrow_scale: bool = False):
        self.launcher = launcher
        if reset_arrow_scale:
            self._arrow_t_scale = None
        if self.interactive and self.view is None:
            self.fit_all()
        else:
            self.update()

    def set_targets(self, targets: list, selected_id: int | None = None):
        self.targets = [t.copy() for t in targets]
        if selected_id is not None:
            self.selected_target_id = selected_id
        elif self.selected_target_id is not None:
            if not any(t.id == self.selected_target_id for t in self.targets):
                self.selected_target_id = None
        self.update()

    def set_preview(self, points: list, hits: list | None = None,
                    summary: dict | None = None, auto_fit: bool = False):
        self.preview_points = points or []
        self.preview_hits = hits or []
        self.preview_summary = summary
        if auto_fit or (self.interactive and self.view is None):
            self.fit_all()
        else:
            self.update()

    def _get_ground_y(self, x: float) -> float | None:
        if self.ground_fn is not None:
            return self.ground_fn(x)
        return self.ground_y

    def fit_all(self):
        """Подгонка вида под все видимые данные (с аккуратными отступами)."""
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
        if self.interactive:
            if self.launcher:
                xs.append(self.launcher["start_x"])
                ys.append(self.launcher["y0"])
                ys.append(self.launcher["ground_y"])
            if self.preview_points and not self.series:
                xs.extend(p[0] for p in self.preview_points)
                ys.extend(p[1] for p in self.preview_points)
            for t in self.targets:
                if not t.enabled:
                    continue
                rad_x = max(t.width, t.height) * 0.55
                xs.extend([t.x - rad_x, t.x + rad_x])
                ys.extend([t.y - rad_x, t.y + rad_x])

        if not xs:
            if self.interactive:
                self.view = (-4.0, 72.0, -4.0, 32.0)
                self._apply_equal_scale()
                self._user_view = False
                self._arrow_t_scale = None
                self.update()
                return
            self.view = None
            self.update()
            return

        xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
        span_x = max(xmax - xmin, 1.0 if self.interactive else 1e-6)
        span_y = max(ymax - ymin, 1.0 if self.interactive else 1e-6)
        pad_x = span_x * 0.06 + (0.4 if span_x < 2.0 else 0.0)
        pad_y = span_y * 0.12 + (0.4 if span_y < 2.0 else 0.0)

        if self.interactive:
            # Небольшой левый отступ, чтобы точка старта и стрелка не прилипали к оси Y
            xmin_view = xmin - max(pad_x * 0.65, span_x * 0.04)
        elif xmin >= 0:
            xmin_view = 0.0
        else:
            xmin_view = xmin - pad_x

        ymin_view = ymin - pad_y
        ymax_view = ymax + pad_y
        if self.ground_fn is not None or self.ground_y is not None:
            g_left = self._get_ground_y(xmin_view)
            g_right = self._get_ground_y(xmax + pad_x)
            g_mid = self._get_ground_y(0.5 * (xmin_view + xmax + pad_x))
            g_min = min(v for v in (g_left, g_right, g_mid) if v is not None)
            ymin_view = min(ymin_view, g_min - pad_y * 0.5)

        self.view = (xmin_view, xmax + pad_x, ymin_view, ymax_view)
        self._apply_equal_scale()
        self._user_view = False
        self._arrow_t_scale = None
        self.update()

    def reset_view(self):
        self.fit_all()

    def resizeEvent(self, event):
        if self.equal_scale and not self._user_view:
            self.fit_all()
        super().resizeEvent(event)

    # ─── Преобразования координат ─────────────────────────────────────

    def _plot_rect(self) -> QRectF:
        top = MARGIN_TOP + (20 if self.title else 0)
        return QRectF(MARGIN_LEFT, top,
                      max(self.width() - MARGIN_LEFT - MARGIN_RIGHT, 10),
                      max(self.height() - top - MARGIN_BOTTOM, 10))

    def _axis_scales(self) -> tuple[float, float]:
        """Количество пикселей на единицу мировой координаты (sx_per_m, sy_per_m)."""
        xmin, xmax, ymin, ymax = self.view
        rect = self._plot_rect()
        return rect.width() / max(xmax - xmin, 1e-12), rect.height() / max(ymax - ymin, 1e-12)

    def _apply_equal_scale(self):
        """Одинаковое количество метров на пиксель по осям."""
        if not self.equal_scale or not self.view:
            return
        xmin, xmax, ymin, ymax = self.view
        rect = self._plot_rect()
        scale_x = (xmax - xmin) / rect.width()
        scale_y = (ymax - ymin) / rect.height()
        scale = max(scale_x, scale_y, 1e-9)
        cx, cy = (xmin + xmax) / 2.0, (ymin + ymax) / 2.0
        half_w, half_h = scale * rect.width() / 2.0, scale * rect.height() / 2.0
        self.view = (cx - half_w, cx + half_w, cy - half_h, cy + half_h)

    def _to_screen(self, x: float, y: float) -> QPointF:
        xmin, xmax, ymin, ymax = self.view
        rect = self._plot_rect()
        dx = max(xmax - xmin, 1e-12)
        dy = max(ymax - ymin, 1e-12)
        sx = rect.left() + (x - xmin) / dx * rect.width()
        sy = rect.bottom() - (y - ymin) / dy * rect.height()
        return QPointF(sx, sy)

    def _to_world(self, sx: float, sy: float) -> tuple[float, float]:
        xmin, xmax, ymin, ymax = self.view
        rect = self._plot_rect()
        x = xmin + (sx - rect.left()) / rect.width() * (xmax - xmin)
        y = ymin + (rect.bottom() - sy) / rect.height() * (ymax - ymin)
        return x, y

    # ─── Геометрия интерактивных элементов ───────────────────────────

    def _compute_arrow_t_scale(self) -> float:
        """Масштаб времени (в секундах) для отображения стрелки начальной скорости."""
        if not self.launcher or not self.view:
            return 1.0
        sx_per_m, sy_per_m = self._axis_scales()
        rad = radians(self.launcher["angle"])
        vx = self.launcher["speed"] * cos(rad)
        vy = self.launcher["speed"] * sin(rad)
        px_per_sec = hypot(vx * sx_per_m, vy * sy_per_m)
        if px_per_sec < 1e-9:
            return 1.0
        if self._drag_mode == "arrow" and self._arrow_t_scale is not None:
            return self._arrow_t_scale
        if self._arrow_t_scale is not None:
            cur_len = px_per_sec * self._arrow_t_scale
            if 28.0 <= cur_len <= 240.0:
                return self._arrow_t_scale
        self._arrow_t_scale = 105.0 / px_per_sec
        return self._arrow_t_scale

    def _launcher_screen_points(self) -> tuple[QPointF, QPointF] | None:
        if not self.interactive or not self.launcher or not self.view:
            return None
        x0 = self.launcher["start_x"]
        y0 = self.launcher["y0"]
        rad = radians(self.launcher["angle"])
        vx = self.launcher["speed"] * cos(rad)
        vy = self.launcher["speed"] * sin(rad)
        t_s = self._compute_arrow_t_scale()
        p0 = self._to_screen(x0, y0)
        p_tip = self._to_screen(x0 + vx * t_s, y0 + vy * t_s)
        return p0, p_tip

    def _target_rect_world_corners(self, t) -> list[tuple[float, float]]:
        theta = radians(t.angle)
        c, s = cos(theta), sin(theta)
        hw, hh = t.width * 0.5, t.height * 0.5
        local = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        return [(t.x + lx * c - ly * s, t.y + lx * s + ly * c) for lx, ly in local]

    def _target_handles_screen(self, t) -> dict:
        """Возвращает экранные координаты ручек изменения размера и поворота для мишени."""
        handles = {}
        if t.shape == "circle":
            r = t.width * 0.5
            for key, (dx, dy) in (("e", (r, 0)), ("w", (-r, 0)),
                                  ("n", (0, r)), ("s", (0, -r))):
                handles[key] = self._to_screen(t.x + dx, t.y + dy)
            return handles

        corners = self._target_rect_world_corners(t)
        for key, pt in zip(("bl", "br", "tr", "tl"), corners):
            handles[key] = self._to_screen(*pt)
        # Ручка поворота — на 22 px наружу от середины верхней грани
        top_mid = QPointF(0.5 * (handles["tl"].x() + handles["tr"].x()),
                          0.5 * (handles["tl"].y() + handles["tr"].y()))
        center_s = self._to_screen(t.x, t.y)
        out_x = top_mid.x() - center_s.x()
        out_y = top_mid.y() - center_s.y()
        out_len = hypot(out_x, out_y)
        if out_len < 1e-6:
            out_x, out_y, out_len = 0.0, -1.0, 1.0
        handles["top_mid"] = top_mid
        handles["rotate"] = QPointF(top_mid.x() + out_x / out_len * 22.0,
                                    top_mid.y() + out_y / out_len * 22.0)
        return handles

    def _point_in_target_world(self, wx: float, wy: float, t) -> bool:
        if t.shape == "circle":
            r = t.width * 0.5
            return (wx - t.x) ** 2 + (wy - t.y) ** 2 <= r * r
        theta = radians(t.angle)
        c, s = cos(theta), sin(theta)
        dx, dy = wx - t.x, wy - t.y
        lx = dx * c + dy * s
        ly = -dx * s + dy * c
        return abs(lx) <= t.width * 0.5 and abs(ly) <= t.height * 0.5

    def _point_near_target_screen(self, sp: QPointF, t) -> bool:
        """Проверка попадания курсора в мишень (с запасом 6 px для тонких щитов)."""
        wx, wy = self._to_world(sp.x(), sp.y())
        if self._point_in_target_world(wx, wy, t):
            return True
        # Для тонкого щита допускаем захват в пределах 6 px от его границ
        sx_per_m, sy_per_m = self._axis_scales()
        pad_x = 6.0 / max(sx_per_m, 1e-9)
        pad_y = 6.0 / max(sy_per_m, 1e-9)
        if t.shape == "circle":
            r = t.width * 0.5 + max(pad_x, pad_y)
            return (wx - t.x) ** 2 + (wy - t.y) ** 2 <= r * r
        theta = radians(t.angle)
        c, s = cos(theta), sin(theta)
        dx, dy = wx - t.x, wy - t.y
        lx = dx * c + dy * s
        ly = -dx * s + dy * c
        pad = max(pad_x, pad_y)
        return abs(lx) <= t.width * 0.5 + pad and abs(ly) <= t.height * 0.5 + pad

    def _hit_test_interactive(self, pos: QPointF) -> tuple[str | None, dict]:
        """Определяет интерактивный элемент под курсором (в порядке приоритета)."""
        if not self.interactive or not self.view:
            return None, {}

        # 1. Наконечник стрелки скорости
        pts = self._launcher_screen_points()
        if pts is not None:
            p0, p_tip = pts
            if hypot(pos.x() - p_tip.x(), pos.y() - p_tip.y()) <= 14.0:
                return "arrow", {}
            # 2. Сам снаряд (точка старта)
            if hypot(pos.x() - p0.x(), pos.y() - p0.y()) <= 13.0:
                return "projectile", {}

        # 3. Ручки выделенной мишени (поворот и размер)
        if self.selected_target_id is not None:
            sel = next((t for t in self.targets if t.id == self.selected_target_id and t.enabled), None)
            if sel is not None:
                handles = self._target_handles_screen(sel)
                if "rotate" in handles:
                    rp = handles["rotate"]
                    if hypot(pos.x() - rp.x(), pos.y() - rp.y()) <= 11.0:
                        return "target_rotate", {"target": sel}
                for key, hp in handles.items():
                    if key in ("rotate", "top_mid"):
                        continue
                    if hypot(pos.x() - hp.x(), pos.y() - hp.y()) <= 10.0:
                        return "target_resize", {"target": sel, "handle": key}

        # 4. Тело любой мишени (сверху вниз по порядку)
        for t in reversed(self.targets):
            if not t.enabled:
                continue
            if self._point_near_target_screen(pos, t):
                return "target_move", {"target": t}

        return None, {}

    def _update_cursor_shape(self, pos: QPointF):
        if self.clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            return
        if not self.interactive:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        mode, info = self._hit_test_interactive(pos)
        self._hovered_handle = mode
        if mode in ("arrow", "target_rotate"):
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif mode in ("projectile", "target_move"):
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        elif mode == "target_resize":
            handle = info.get("handle", "")
            if handle in ("e", "w"):
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            elif handle in ("n", "s"):
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            elif handle in ("tl", "br"):
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            else:
                self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    # ─── События мыши и клавиатуры ────────────────────────────────────

    def wheelEvent(self, event):
        if not self.view:
            return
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
        pos = event.position()
        self._press_pos = pos
        if event.button() == Qt.MouseButton.LeftButton and self.view:
            if self.interactive:
                mode, info = self._hit_test_interactive(pos)
                if mode == "arrow":
                    self._drag_mode = "arrow"
                    self._arrow_t_scale = self._compute_arrow_t_scale()
                    self._drag_state = {"t_scale": self._arrow_t_scale}
                    self.update()
                    return
                if mode == "projectile":
                    self._drag_mode = "projectile"
                    self._drag_state = {}
                    self.update()
                    return
                if mode == "target_rotate":
                    t = info["target"]
                    self._drag_mode = "target_rotate"
                    self._drag_state = {"target_id": t.id}
                    self.update()
                    return
                if mode == "target_resize":
                    t = info["target"]
                    self._drag_mode = "target_resize"
                    self._drag_state = {"target_id": t.id, "handle": info["handle"]}
                    self.update()
                    return
                if mode == "target_move":
                    t = info["target"]
                    wx, wy = self._to_world(pos.x(), pos.y())
                    self.selected_target_id = t.id
                    self.targetSelected.emit(t.id)
                    self._drag_mode = "target_move"
                    self._drag_state = {"target_id": t.id, "off_x": t.x - wx, "off_y": t.y - wy}
                    self.update()
                    return
                # Клик по пустому месту — снимаем выделение мишени и начинаем панорамирование
                if self.selected_target_id is not None:
                    self.selected_target_id = None
                    self.targetSelected.emit(None)

            self._drag_mode = "pan"
            self._drag_state = {"sx0": pos.x(), "sy0": pos.y(), "view0": self.view}
            self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        self._hover_screen = pos
        if not self.view:
            return

        if self._drag_mode == "pan":
            sx0 = self._drag_state["sx0"]
            sy0 = self._drag_state["sy0"]
            xmin0, xmax0, ymin0, ymax0 = self._drag_state["view0"]
            if self.clickable and hypot(pos.x() - sx0, pos.y() - sy0) < 4.0:
                return
            rect = self._plot_rect()
            dx_world = (pos.x() - sx0) / rect.width() * (xmax0 - xmin0)
            dy_world = (pos.y() - sy0) / rect.height() * (ymax0 - ymin0)
            self.view = (xmin0 - dx_world, xmax0 - dx_world, ymin0 + dy_world, ymax0 + dy_world)
            self._user_view = True
            self.update()
            return

        if self._drag_mode == "projectile" and self.launcher:
            wx, wy = self._to_world(pos.x(), pos.y())
            wx = max(-5000.0, min(5000.0, wx))
            gy = self._get_ground_y(wx)
            if gy is None:
                gy = 0.0
            height = max(0.0, min(10000.0, wy - gy))
            self.launcher["start_x"] = round(wx, 2)
            self.launcher["ground_y"] = gy
            self.launcher["height"] = round(height, 2)
            self.launcher["y0"] = gy + self.launcher["height"]
            self.launcherChanged.emit({
                "start_x": self.launcher["start_x"],
                "height": self.launcher["height"],
                "speed": self.launcher["speed"],
                "angle": self.launcher["angle"],
            })
            self.update()
            return

        if self._drag_mode == "arrow" and self.launcher:
            wx, wy = self._to_world(pos.x(), pos.y())
            t_scale = max(self._drag_state.get("t_scale", 1.0), 1e-6)
            vx = (wx - self.launcher["start_x"]) / t_scale
            vy = (wy - self.launcher["y0"]) / t_scale
            speed = max(0.1, min(3000.0, hypot(vx, vy)))
            angle = degrees(atan2(vy, vx))
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                angle = round(angle / 5.0) * 5.0
            angle = max(-180.0, min(180.0, angle))
            self.launcher["speed"] = round(speed, 1)
            self.launcher["angle"] = round(angle, 1)
            self.launcherChanged.emit({
                "start_x": self.launcher["start_x"],
                "height": self.launcher["height"],
                "speed": self.launcher["speed"],
                "angle": self.launcher["angle"],
            })
            self.update()
            return

        if self._drag_mode in ("target_move", "target_resize", "target_rotate"):
            tid = self._drag_state.get("target_id")
            target = next((t for t in self.targets if t.id == tid), None)
            if target is None:
                return
            wx, wy = self._to_world(pos.x(), pos.y())
            if self._drag_mode == "target_move":
                target.x = round(wx + self._drag_state["off_x"], 2)
                target.y = round(wy + self._drag_state["off_y"], 2)
            elif self._drag_mode == "target_rotate":
                # Угол относительно вертикали вверх (верхняя грань щита = +90° в локальной СК)
                ang = degrees(atan2(wy - target.y, wx - target.x)) - 90.0
                while ang > 180.0:
                    ang -= 360.0
                while ang < -180.0:
                    ang += 360.0
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    ang = round(ang / 15.0) * 15.0
                target.angle = round(ang, 1)
            elif self._drag_mode == "target_resize":
                if target.shape == "circle":
                    dist = hypot(wx - target.x, wy - target.y)
                    diam = max(0.2, min(500.0, 2.0 * dist))
                    target.width = round(diam, 2)
                    target.height = target.width
                else:
                    theta = radians(target.angle)
                    c, s = cos(theta), sin(theta)
                    dx, dy = wx - target.x, wy - target.y
                    lx = dx * c + dy * s
                    ly = -dx * s + dy * c
                    target.width = round(max(0.15, min(500.0, 2.0 * abs(lx))), 2)
                    target.height = round(max(0.15, min(500.0, 2.0 * abs(ly))), 2)
            self.targetsChanged.emit([t.copy() for t in self.targets])
            self.update()
            return

        self._hover_world = self._to_world(pos.x(), pos.y())
        self._update_cursor_shape(pos)
        self._emit_hover(pos)
        self.update()

    def mouseReleaseEvent(self, event):
        was_pan = self._drag_mode == "pan"
        press_pos = self._press_pos
        self._drag_mode = None
        self._drag_state = {}
        self._press_pos = None
        if (event.button() == Qt.MouseButton.LeftButton and self.clickable
                and was_pan and press_pos is not None):
            if hypot(event.position().x() - press_pos.x(),
                     event.position().y() - press_pos.y()) < 5.0:
                self.clicked.emit()
        self.update()

    def mouseDoubleClickEvent(self, event):
        if self.clickable:
            self.clicked.emit()
            return
        if self.interactive:
            mode, _ = self._hit_test_interactive(event.position())
            if mode is not None:
                return
        self.fit_all()

    def keyPressEvent(self, event):
        if (self.interactive and self.selected_target_id is not None
                and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)):
            self.deleteTargetRequested.emit(self.selected_target_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        if not self.interactive or not self.view:
            return
        pos = QPointF(event.pos())
        wx, wy = self._to_world(pos.x(), pos.y())
        mode, info = self._hit_test_interactive(pos)
        menu = QMenu(self)

        if mode in ("target_move", "target_resize", "target_rotate"):
            target = info["target"]
            self.selected_target_id = target.id
            self.targetSelected.emit(target.id)
            self.update()

            header_act = QAction(f"{target.name} (e = {target.restitution:.2f})", menu)
            header_act.setEnabled(False)
            menu.addAction(header_act)
            menu.addSeparator()

            if target.shape == "rect":
                act_p15 = menu.addAction("Повернуть +15°")
                act_m15 = menu.addAction("Повернуть −15°")
                act_zero = menu.addAction("Выровнять вертикально (0°)")
                act_p15.triggered.connect(lambda: self._adjust_target(target.id, angle_delta=15.0))
                act_m15.triggered.connect(lambda: self._adjust_target(target.id, angle_delta=-15.0))
                act_zero.triggered.connect(lambda: self._adjust_target(target.id, angle=0.0))
                menu.addSeparator()

            e_menu = menu.addMenu("Упругость отскока (e)")
            for val, label in ((1.0, "1.00 — абсолютно упругий"),
                               (0.85, "0.85 — упругий щит"),
                               (0.6, "0.60 — средний отскок"),
                               (0.3, "0.30 — мягкий удар"),
                               (0.0, "0.00 — поглощение (стоп)")):
                a = e_menu.addAction(label)
                a.setCheckable(True)
                a.setChecked(abs(target.restitution - val) < 0.03)
                a.triggered.connect(lambda checked=False, v=val: self._adjust_target(target.id, restitution=v))

            menu.addSeparator()
            act_dup = menu.addAction("Дублировать мишень")
            act_del = menu.addAction("Удалить мишень")
            act_dup.triggered.connect(lambda: self.duplicateTargetRequested.emit(target.id))
            act_del.triggered.connect(lambda: self.deleteTargetRequested.emit(target.id))
        else:
            act_rect = menu.addAction("Добавить щит / стену здесь")
            act_circ = menu.addAction("Добавить круглую мишень здесь")
            menu.addSeparator()
            act_reset = menu.addAction("Сбросить вид графика")
            act_rect.triggered.connect(lambda: self.addTargetRequested.emit("rect", round(wx, 2), round(wy, 2)))
            act_circ.triggered.connect(lambda: self.addTargetRequested.emit("circle", round(wx, 2), round(wy, 2)))
            act_reset.triggered.connect(self.fit_all)

        menu.exec(event.globalPos())

    def _adjust_target(self, target_id: int, angle: float | None = None,
                       angle_delta: float | None = None, restitution: float | None = None):
        target = next((t for t in self.targets if t.id == target_id), None)
        if target is None:
            return
        if angle is not None:
            target.angle = angle
        if angle_delta is not None:
            ang = target.angle + angle_delta
            while ang > 180.0:
                ang -= 360.0
            while ang < -180.0:
                ang += 360.0
            target.angle = round(ang, 1)
        if restitution is not None:
            target.restitution = restitution
        self.targetsChanged.emit([t.copy() for t in self.targets])
        self.update()

    def enterEvent(self, event):
        self._hovered_widget = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered_widget = False
        self._hover_world = None
        self._hover_screen = None
        self._hovered_handle = None
        self.hoverMoved.emit(None)
        self.update()
        super().leaveEvent(event)

    def _emit_hover(self, pos: QPointF):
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
                dist = hypot(sp.x() - pos.x(), sp.y() - pos.y())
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

        border_color = FRAME_HOVER_COLOR if (self.clickable and self._hovered_widget) else FRAME_COLOR
        painter.setPen(QPen(border_color, 1.2 if (self.clickable and self._hovered_widget) else 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)

        if self.title:
            painter.setFont(self._font_title)
            painter.setPen(TITLE_COLOR)
            painter.drawText(QPointF(MARGIN_LEFT, 22), self.title)
            if self.subtitle:
                title_w = painter.fontMetrics().horizontalAdvance(self.title)
                painter.setFont(self._font_mono)
                painter.setPen(SUBTITLE_COLOR)
                max_x = self.width() - (32 if self.clickable else 16)
                sub_x = MARGIN_LEFT + title_w + 10
                if sub_x + 40 < max_x:
                    elided = painter.fontMetrics().elidedText(
                        self.subtitle, Qt.TextElideMode.ElideRight, int(max_x - sub_x))
                    painter.drawText(QPointF(sub_x, 22), elided)
            if self.clickable:
                painter.setFont(self._font_label)
                painter.setPen(QColor("#60a5fa") if self._hovered_widget else QColor("#677082"))
                painter.drawText(QPointF(self.width() - 24, 22), "⤢")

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
        self._draw_horizontal_lines(painter, rect)
        self._draw_preview(painter)
        self._draw_targets(painter)
        self._draw_series(painter)
        self._draw_markers(painter)
        self._draw_vectors(painter, rect)
        self._draw_cursor(painter)
        self._draw_launcher(painter, rect)
        self._draw_crosshair(painter, rect)

        painter.setClipping(False)
        self._draw_axes(painter, rect)
        if self.show_legend:
            self._draw_legend(painter, rect)
        self._draw_drag_hud(painter, rect)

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

    def _draw_horizontal_lines(self, painter, rect):
        if not self.horizontal_lines:
            return
        painter.setFont(self._font_mono)
        for line in self.horizontal_lines:
            sp = self._to_screen(0, line["y"])
            if not (rect.top() <= sp.y() <= rect.bottom()):
                continue
            color = QColor(line.get("color", "#e5c07b"))
            pen = QPen(color, 1.1)
            pen.setDashPattern([5, 4])
            painter.setPen(pen)
            painter.drawLine(QPointF(rect.left(), sp.y()), QPointF(rect.right(), sp.y()))
            if line.get("label"):
                painter.setPen(color)
                painter.drawText(QPointF(rect.left() + 8, sp.y() - 4), line["label"])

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
        if self.ground_fn is None and self.ground_y is None:
            return
        xmin, xmax, _, _ = self.view
        samples = 180
        xs = [xmin + (xmax - xmin) * i / samples for i in range(samples + 1)]
        if self.ground_meta and self.ground_meta.get("type") == "step":
            sx = self.ground_meta.get("wavelength", 30.0)
            if xmin < sx < xmax:
                eps = max((xmax - xmin) * 1e-6, 1e-5)
                xs.extend([sx - eps, sx + eps])
                xs.sort()

        screen_pts = [self._to_screen(x, self._get_ground_y(x)) for x in xs]
        if not screen_pts:
            return

        # Заливка земли ниже профиля
        fill_path = QPainterPath()
        fill_path.moveTo(QPointF(rect.left(), rect.bottom() + 2))
        for pt in screen_pts:
            fill_path.lineTo(pt)
        fill_path.lineTo(QPointF(rect.right(), rect.bottom() + 2))
        fill_path.closeSubpath()
        painter.fillPath(fill_path, QBrush(GROUND_FILL))

        # Контур поверхности
        line_path = QPainterPath()
        line_path.moveTo(screen_pts[0])
        for pt in screen_pts[1:]:
            line_path.lineTo(pt)
        painter.setPen(QPen(GROUND_LINE, 1.7))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line_path)

        # Штриховка под поверхностью
        painter.setPen(QPen(GROUND_HATCH, 1.0))
        accum = 0.0
        for i in range(1, len(screen_pts)):
            p1, p2 = screen_pts[i - 1], screen_pts[i]
            seg = hypot(p2.x() - p1.x(), p2.y() - p1.y())
            if seg < 1e-3:
                continue
            # Пропускаем вертикальную стенку ступени для штриховки
            if abs(p2.x() - p1.x()) < 0.5 and abs(p2.y() - p1.y()) > 4.0:
                continue
            accum += seg
            if accum >= 12.0:
                accum = 0.0
                if rect.top() <= p2.y() <= rect.bottom():
                    painter.drawLine(p2, QPointF(p2.x() - 6, p2.y() + 7))

        # Индикация угла наклона земли у начала координат
        if self.ground_meta and abs(self.ground_meta.get("slope_deg", 0.0)) > 1e-3:
            slope_deg = self.ground_meta["slope_deg"]
            origin_x = self.launcher["start_x"] if self.launcher else 0.0
            origin_y = self._get_ground_y(origin_x)
            p_orig = self._to_screen(origin_x, origin_y)
            if rect.contains(p_orig):
                ref_pen = QPen(QColor("#525c70"), 1.0)
                ref_pen.setDashPattern([4, 4])
                painter.setPen(ref_pen)
                painter.drawLine(p_orig, QPointF(p_orig.x() + 62, p_orig.y()))
                painter.setFont(self._font_mono)
                painter.setPen(QColor("#9aa6ba"))
                sign = "+" if slope_deg > 0 else ""
                painter.drawText(QPointF(p_orig.x() + 14, p_orig.y() + (16 if slope_deg > 0 else -6)),
                                 f"θ = {sign}{_fmt_hud(slope_deg)}°")

    def _draw_preview(self, painter):
        if not self.interactive or not self.preview_points or len(self.preview_points) < 2:
            return
        # При перетаскивании рисуем ярче; в покое — мягким пунктиром
        dragging = self._drag_mode in ("projectile", "arrow", "target_move", "target_resize", "target_rotate")
        color = QColor("#38bdf8cc") if dragging else QColor("#58a6ff58")
        pen = QPen(color, 1.9 if dragging else 1.4)
        pen.setDashPattern([6, 4])
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.moveTo(self._to_screen(*self.preview_points[0]))
        for pt in self.preview_points[1:]:
            path.lineTo(self._to_screen(*pt))
        painter.drawPath(path)

        # Точки рикошета в предпросмотре
        if self.preview_hits:
            painter.setPen(QPen(BG_COLOR, 1.2))
            painter.setBrush(QBrush(QColor("#e5c07bcc" if dragging else "#e5c07b77")))
            for h in self.preview_hits:
                sp = self._to_screen(h["x"], h["y"])
                painter.drawEllipse(sp, 3.6, 3.6)

    def _draw_targets(self, painter):
        if not self.targets:
            return
        painter.setFont(self._font_mono)
        for t in self.targets:
            if not t.enabled:
                continue
            selected = (t.id == self.selected_target_id)
            fill = TARGET_SEL_FILL if selected else TARGET_FILL
            border = TARGET_SEL_BORDER if selected else TARGET_BORDER

            if t.shape == "circle":
                r = t.width * 0.5
                poly = QPolygonF()
                steps = 44
                for i in range(steps):
                    ang = 2.0 * pi * i / steps
                    poly.append(self._to_screen(t.x + r * cos(ang), t.y + r * sin(ang)))
                painter.setPen(QPen(border, 2.0 if selected else 1.5))
                painter.setBrush(QBrush(fill))
                painter.drawPolygon(poly)
                # Центр мишени (перекрестие)
                cs = self._to_screen(t.x, t.y)
                painter.setPen(QPen(border.lighter(120), 1.0))
                painter.drawLine(QPointF(cs.x() - 4, cs.y()), QPointF(cs.x() + 4, cs.y()))
                painter.drawLine(QPointF(cs.x(), cs.y() - 4), QPointF(cs.x(), cs.y() + 4))
                top_pt = self._to_screen(t.x, t.y + r)
            else:
                corners_w = self._target_rect_world_corners(t)
                poly = QPolygonF([self._to_screen(*p) for p in corners_w])
                painter.setPen(QPen(border, 2.0 if selected else 1.5))
                painter.setBrush(QBrush(fill))
                painter.drawPolygon(poly)
                top_pt = min((self._to_screen(*p) for p in corners_w), key=lambda p: p.y())

            # Подпись мишени
            label = f"{t.name} (e={t.restitution:.2g})"
            lw = painter.fontMetrics().horizontalAdvance(label)
            cs = self._to_screen(t.x, t.y)
            painter.setPen(QColor("#dce6f7") if selected else QColor("#9aa6ba"))
            painter.drawText(QPointF(cs.x() - lw / 2.0, top_pt.y() - 7), label)

            # Ручки изменения размера и поворота для выделенной мишени
            if selected and self.interactive:
                handles = self._target_handles_screen(t)
                if "rotate" in handles and "top_mid" in handles:
                    painter.setPen(QPen(QColor("#3fb984"), 1.3))
                    painter.drawLine(handles["top_mid"], handles["rotate"])
                    painter.setPen(QPen(BG_COLOR, 1.5))
                    painter.setBrush(QBrush(QColor("#3fb984")))
                    painter.drawEllipse(handles["rotate"], 5.2, 5.2)

                painter.setPen(QPen(BG_COLOR, 1.4))
                painter.setBrush(QBrush(QColor("#60a5fa")))
                for key, hp in handles.items():
                    if key in ("rotate", "top_mid"):
                        continue
                    painter.drawRect(QRectF(hp.x() - 4.0, hp.y() - 4.0, 8.0, 8.0))

    def _draw_series(self, painter):
        for s in self.series:
            if not s.get("visible", True) or not s["points"]:
                continue
            pen = QPen(QColor(s.get("color", "#4c8bf5")), s.get("width", 2.0))
            if s.get("dashed"):
                pen.setDashPattern([5, 4])
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            sp = self._to_screen(*s["points"][0])
            path.moveTo(sp)
            for point in s["points"][1:]:
                path.lineTo(self._to_screen(*point))
            painter.drawPath(path)

    def _draw_markers(self, painter):
        painter.setFont(self._font_label)
        fm = painter.fontMetrics()
        rect = self._plot_rect()
        placed: list[QRectF] = []
        for m in self.markers:
            sp = self._to_screen(m["x"], m["y"])
            color = QColor(m.get("color", "#e5c07b"))
            painter.setPen(QPen(BG_COLOR, 1.5))
            painter.setBrush(QBrush(color))
            painter.drawEllipse(sp, 3.8, 3.8)
            label = m.get("label")
            if label:
                lw = fm.horizontalAdvance(label)
                lh = fm.height()
                lx = sp.x() + 7
                if lx + lw > rect.right() - 6:
                    lx = sp.x() - 7 - lw
                ly = max(rect.top() + lh, sp.y() - 7)
                box = QRectF(lx - 2, ly - fm.ascent(), lw + 4, lh)
                for _ in range(5):
                    if not any(box.intersects(p) for p in placed):
                        break
                    ly += lh + 2
                    if ly > rect.bottom() - 4:
                        ly = max(rect.top() + lh, sp.y() - 7 - lh - 2)
                    box = QRectF(lx - 2, ly - fm.ascent(), lw + 4, lh)
                placed.append(box)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor("#121418b8")))
                painter.drawRoundedRect(box, 2, 2)
                painter.setPen(QPen(color.lighter(115)))
                painter.drawText(QPointF(lx, ly), label)

    def _draw_vectors(self, painter, rect):
        """Векторы скорости и ускорения у летящего снаряда.

        Направление проецируется с учётом масштабов осей (px/м по X и Y),
        чтобы v всегда был касательным к кривой, а a точно указывал направление
        изменения скорости на экране; длина отражает истинный модуль |v| и |a|."""
        if not self.vectors:
            return
        sx_per_m, sy_per_m = self._axis_scales()
        painter.setFont(self._font_mono)
        fm = painter.fontMetrics()

        for v in self.vectors:
            dx = v["dx"]
            dy = v["dy"]
            phys_mag = hypot(dx, dy)
            if phys_mag < 1e-9:
                continue

            if v.get("world_space", True):
                sdx = dx * sx_per_m
                sdy = -dy * sy_per_m
            else:
                sdx = dx
                sdy = -dy

            screen_dir_len = hypot(sdx, sdy)
            if screen_dir_len < 1e-9:
                continue
            ux, uy = sdx / screen_dir_len, sdy / screen_dir_len
            angle = atan2(uy, ux)

            if "ref_mag" in v:
                frac = phys_mag / max(v["ref_mag"], 1e-9)
                raw_len = frac * v.get("base_px", 85.0)
                min_px = v.get("min_px", 18.0) if frac > 0.04 else 0.0
                length = min(max(raw_len, min_px), v.get("max_px", 115.0))
            else:
                length = min(phys_mag * v.get("scale", 1.0) * self.width() / 900.0,
                             v.get("max_px", 130.0))

            if length < 3.0:
                continue

            start = self._to_screen(v["x"], v["y"])

            # Тонкие пунктирные составляющие (например, g и a_сопр для вектора ускорения a)
            sub_vecs = v.get("components")
            if sub_vecs:
                px_per_unit = length / phys_mag
                small_font = QFont(self._font_mono)
                small_font.setPointSizeF(max(self._font_mono.pointSizeF() * 0.88, 8.2))
                for sv in sub_vecs:
                    sv_dx, sv_dy = sv["dx"], sv["dy"]
                    sv_mag = hypot(sv_dx, sv_dy)
                    if sv_mag < 1e-9:
                        continue
                    sv_sdx = sv_dx * sx_per_m if v.get("world_space", True) else sv_dx
                    sv_sdy = -sv_dy * sy_per_m if v.get("world_space", True) else -sv_dy
                    sv_slen = hypot(sv_sdx, sv_sdy)
                    if sv_slen < 1e-9:
                        continue
                    sux, suy = sv_sdx / sv_slen, sv_sdy / sv_slen
                    sv_len = min(sv_mag * px_per_unit, v.get("max_px", 115.0) * 1.1)
                    if sv_len < 8.0:
                        continue
                    sv_end = QPointF(start.x() + sv_len * sux, start.y() + sv_len * suy)
                    sv_ang = atan2(suy, sux)
                    sv_col = QColor(sv.get("color", "#7d8594"))
                    sv_pen = QPen(sv_col, 1.2)
                    sv_pen.setDashPattern([3, 3])
                    sv_pen.setCosmetic(True)
                    painter.setPen(sv_pen)
                    painter.drawLine(start, sv_end)
                    painter.setPen(QPen(sv_col, 1.2))
                    painter.setBrush(QBrush(sv_col))
                    sv_arrow = QPolygonF([
                        sv_end,
                        QPointF(sv_end.x() - 6 * cos(sv_ang - 0.38), sv_end.y() - 6 * sin(sv_ang - 0.38)),
                        QPointF(sv_end.x() - 6 * cos(sv_ang + 0.38), sv_end.y() - 6 * sin(sv_ang + 0.38)),
                    ])
                    painter.drawPolygon(sv_arrow)
                    sv_label = sv.get("label")
                    if sv_label:
                        painter.setFont(small_font)
                        sfm = painter.fontMetrics()
                        stw = sfm.horizontalAdvance(sv_label)
                        slx = sv_end.x() + sux * (5 + stw * 0.5) - stw * 0.5
                        sly = sv_end.y() + suy * (5 + sfm.height() * 0.5) + sfm.ascent() * 0.35
                        slx = max(rect.left() + 4, min(rect.right() - stw - 4, slx))
                        sly = max(rect.top() + sfm.ascent() + 4, min(rect.bottom() - sfm.descent() - 4, sly))
                        painter.setPen(sv_col)
                        painter.drawText(QPointF(slx, sly), sv_label)
                painter.setFont(self._font_mono)

            end = QPointF(start.x() + length * ux, start.y() + length * uy)
            color = QColor(v.get("color", "#3fb984"))
            pen = QPen(color, 2.0)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QBrush(color))
            painter.drawLine(start, end)

            arrow = QPolygonF([
                end,
                QPointF(end.x() - 9 * cos(angle - 0.36), end.y() - 9 * sin(angle - 0.36)),
                QPointF(end.x() - 9 * cos(angle + 0.36), end.y() - 9 * sin(angle + 0.36)),
            ])
            painter.drawPolygon(arrow)

            label = v.get("label")
            if label:
                tw = fm.horizontalAdvance(label)
                th = fm.height()
                # Смещаем подпись вперёд по направлению стрелки, чтобы она никогда не наезжала на линию
                pad = 6.0
                lx = end.x() + ux * (pad + tw * 0.5) - tw * 0.5
                ly = end.y() + uy * (pad + th * 0.5) + fm.ascent() * 0.35
                # Удерживаем всю плашку внутри области графика без обрезки
                lx = max(rect.left() + 5, min(rect.right() - tw - 5, lx))
                ly = max(rect.top() + fm.ascent() + 5, min(rect.bottom() - fm.descent() - 5, ly))
                pill = QRectF(lx - 3, ly - fm.ascent() - 1, tw + 6, th + 2)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor("#121418d4")))
                painter.drawRoundedRect(pill, 3, 3)
                painter.setPen(QPen(color.lighter(115)))
                painter.drawText(QPointF(lx, ly), label)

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

    def _draw_launcher(self, painter, rect):
        """Интерактивный снаряд в точке старта и стрелка начальной скорости."""
        pts = self._launcher_screen_points()
        if pts is None:
            return
        p0, p_tip = pts
        active_arrow = (self._drag_mode == "arrow" or self._hovered_handle == "arrow")
        active_proj = (self._drag_mode == "projectile" or self._hovered_handle == "projectile")

        # Вспомогательная геометрия при зажатии стрелки: угол α и проекции vx, vy
        if self._drag_mode == "arrow":
            ref_pen = QPen(QColor("#38bdf877"), 1.1)
            ref_pen.setDashPattern([4, 4])
            painter.setPen(ref_pen)
            # Горизонталь от точки старта
            painter.drawLine(p0, QPointF(p_tip.x(), p0.y()))
            # Вертикальная проекция vy
            painter.drawLine(QPointF(p_tip.x(), p0.y()), p_tip)
            # Дуга угла
            arc_r = min(38.0, max(16.0, hypot(p_tip.x() - p0.x(), p_tip.y() - p0.y()) * 0.45))
            screen_ang_deg = degrees(atan2(-(p_tip.y() - p0.y()), p_tip.x() - p0.x()))
            painter.setPen(QPen(QColor("#38bdf8"), 1.5))
            painter.drawArc(
                QRectF(p0.x() - arc_r, p0.y() - arc_r, 2 * arc_r, 2 * arc_r),
                0, int(screen_ang_deg * 16),
            )

        # Вертикальный отвес высоты h при перетаскивании снаряда
        if self._drag_mode == "projectile":
            pg = self._to_screen(self.launcher["start_x"], self.launcher["ground_y"])
            plumb_pen = QPen(QColor("#e5c07baa"), 1.3)
            plumb_pen.setDashPattern([4, 3])
            painter.setPen(plumb_pen)
            painter.drawLine(p0, pg)
            painter.setPen(QPen(QColor("#e5c07b"), 1.5))
            painter.drawLine(QPointF(pg.x() - 5, pg.y()), QPointF(pg.x() + 5, pg.y()))

        # Стрелка начальной скорости
        dx, dy = p_tip.x() - p0.x(), p_tip.y() - p0.y()
        arrow_len = hypot(dx, dy)
        if arrow_len > 2.0:
            ang = atan2(dy, dx)
            color = QColor("#67e8f9") if active_arrow else LAUNCHER_COLOR
            pen = QPen(color, 2.5 if active_arrow else 2.0)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawLine(p0, p_tip)

            # Наконечник
            painter.setBrush(QBrush(color))
            head = QPolygonF([
                p_tip,
                QPointF(p_tip.x() - 10 * cos(ang - 0.35), p_tip.y() - 10 * sin(ang - 0.35)),
                QPointF(p_tip.x() - 10 * cos(ang + 0.35), p_tip.y() - 10 * sin(ang + 0.35)),
            ])
            painter.drawPolygon(head)

            # Перетаскиваемая ручка на конце стрелки
            if active_arrow:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(LAUNCHER_GLOW))
                painter.drawEllipse(p_tip, 12.0, 12.0)
            painter.setPen(QPen(BG_COLOR, 1.6))
            painter.setBrush(QBrush(color))
            painter.drawEllipse(p_tip, 5.2 if active_arrow else 4.2, 5.2 if active_arrow else 4.2)

        # Точка запуска (перетаскиваемый снаряд)
        if active_proj:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(LAUNCHER_GLOW))
            painter.drawEllipse(p0, 13.0, 13.0)
        painter.setPen(QPen(QColor("#67e8f9") if active_proj else LAUNCHER_COLOR, 2.0))
        painter.setBrush(QBrush(QColor("#16181c")))
        painter.drawEllipse(p0, 6.8 if active_proj else 5.8, 6.8 if active_proj else 5.8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor("#f0f4fa")))
        painter.drawEllipse(p0, 2.6, 2.6)

    def _draw_drag_hud(self, painter, rect):
        """Всплывающая плашка с изменяемыми переменными при зажатии снаряда, стрелки или мишени."""
        if not self.interactive or not self._drag_mode or self._drag_mode == "pan":
            return

        lines: list[tuple[str, str, str]] = []  # (имя, значение, цвет)
        anchor = self._hover_screen

        if self._drag_mode == "arrow" and self.launcher:
            v0 = self.launcher["speed"]
            ang = self.launcher["angle"]
            vx0 = v0 * cos(radians(ang))
            vy0 = v0 * sin(radians(ang))
            lines = [
                ("Начальная скорость  v₀", f"{_fmt_hud(v0)} м/с", "#67e8f9"),
                ("Угол броска         α ", f"{_fmt_hud(ang)}°", "#67e8f9"),
                ("Проекция X         v₀ₓ", f"{_fmt_hud(vx0)} м/с", "#3fb984"),
                ("Проекция Y         v₀ᵧ", f"{_fmt_hud(vy0)} м/с", "#3fb984"),
            ]
            if self.preview_summary:
                lines.append(("Оценка дальности    L ", f"{_fmt_hud(self.preview_summary.get('range', 0.0))} м", "#e5c07b"))
                lines.append(("Макс. высота     Hмакс", f"{_fmt_hud(self.preview_summary.get('max_height', 0.0))} м", "#e5c07b"))
            pts = self._launcher_screen_points()
            if pts:
                anchor = pts[1]

        elif self._drag_mode == "projectile" and self.launcher:
            sx = self.launcher["start_x"]
            h = self.launcher["height"]
            y0 = self.launcher["y0"]
            lines = [
                ("Позиция старта     x₀", f"{_fmt_hud(sx)} м", "#67e8f9"),
                ("Высота над землёй   h", f"{_fmt_hud(h)} м", "#e5c07b"),
                ("Абс. координата    y₀", f"{_fmt_hud(y0)} м", "#d6dae2"),
            ]
            if self.preview_summary:
                lines.append(("Оценка дальности    L", f"{_fmt_hud(self.preview_summary.get('range', 0.0))} м", "#3fb984"))
            anchor = self._to_screen(sx, y0)

        elif self._drag_mode in ("target_move", "target_resize", "target_rotate"):
            tid = self._drag_state.get("target_id")
            t = next((item for item in self.targets if item.id == tid), None)
            if t is None:
                return
            lines = [
                ("Элемент", t.name, "#60a5fa"),
                ("Центр X", f"{_fmt_hud(t.x)} м", "#edf1f7"),
                ("Центр Y", f"{_fmt_hud(t.y)} м", "#edf1f7"),
            ]
            if t.shape == "circle":
                lines.append(("Диаметр D", f"{_fmt_hud(t.width)} м", "#e5c07b"))
            else:
                lines.append(("Ширина  W", f"{_fmt_hud(t.width)} м", "#e5c07b"))
                lines.append(("Высота  H", f"{_fmt_hud(t.height)} м", "#e5c07b"))
                lines.append(("Угол    ∠", f"{_fmt_hud(t.angle)}°", "#3fb984"))
            lines.append(("Упругость e", f"{t.restitution:.2f}", "#9aa6ba"))
            anchor = self._to_screen(t.x, t.y)

        if not lines or anchor is None:
            return

        painter.setFont(self._font_hud)
        fm = painter.fontMetrics()
        line_h = fm.height() + 4
        key_w = max(fm.horizontalAdvance(k) for k, _, _ in lines)
        val_w = max(fm.horizontalAdvance(v) for _, v, _ in lines)
        box_w = key_w + val_w + 30
        box_h = line_h * len(lines) + 14

        # Позиционируем плашку рядом с элементом, не выходя за пределы графика
        bx = anchor.x() + 18
        by = anchor.y() - box_h - 14
        if bx + box_w > rect.right() - 8:
            bx = anchor.x() - box_w - 18
        if bx < rect.left() + 8:
            bx = rect.left() + 8
        if by < rect.top() + 8:
            by = anchor.y() + 18
        if by + box_h > rect.bottom() - 8:
            by = rect.bottom() - box_h - 8

        box = QRectF(bx, by, box_w, box_h)
        painter.setPen(QPen(QColor("#3b82f6"), 1.2))
        painter.setBrush(QBrush(QColor("#141820eb")))
        painter.drawRoundedRect(box, 6, 6)

        y_cur = box.top() + 8 + fm.ascent()
        for k, v, col in lines:
            painter.setPen(QColor("#8b96a9"))
            painter.drawText(QPointF(box.left() + 10, y_cur), k)
            painter.setPen(QColor(col))
            vw = fm.horizontalAdvance(v)
            painter.drawText(QPointF(box.right() - 10 - vw, y_cur), v)
            y_cur += line_h

    def _draw_crosshair(self, painter, rect):
        if not self._hover_world or self._drag_mode:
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
        font = QFont(self._font_label)
        if self.clickable:
            font.setPointSizeF(max(font.pointSizeF() * 0.86, 8.2))
        painter.setFont(font)
        fm = painter.fontMetrics()
        line_h = 15 if self.clickable else 17
        max_name_w = int(rect.width() * 0.46) if self.clickable else int(rect.width() * 0.65)
        labels = [fm.elidedText(s["name"], Qt.TextElideMode.ElideRight, max(max_name_w, 80))
                  for s in visible]
        width = max(fm.horizontalAdvance(lbl) for lbl in labels) + 30
        box = QRectF(rect.right() - width - 6, rect.top() + 6, width, line_h * len(visible) + 6)
        painter.setPen(QPen(QColor("#282d37"), 1))
        painter.setBrush(QBrush(QColor("#14171cd8")))
        painter.drawRoundedRect(box, 4, 4)
        for i, (s, lbl) in enumerate(zip(visible, labels)):
            y = box.top() + 3 + line_h * i
            pen = QPen(QColor(s.get("color", "#4c8bf5")), 2.0)
            if s.get("dashed"):
                pen.setDashPattern([4, 3])
            painter.setPen(pen)
            painter.drawLine(QPointF(box.left() + 7, y + line_h * 0.52),
                             QPointF(box.left() + 20, y + line_h * 0.52))
            painter.setPen(QPen(TEXT_COLOR))
            painter.drawText(QPointF(box.left() + 25, y + line_h * 0.78), lbl)
