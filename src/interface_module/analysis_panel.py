"""Вторая вкладка («Графики»): сетка из 12 графиков анализа и расширенный просмотр
при клике на любой график (увеличенный интерактивный график, статистика мин/макс/среднее,
точное наведение на точки, перелистывание графиков и экспорт в PNG)."""

from math import atan2, degrees, hypot

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from physics.config import SOUND_SPEED
from physics.engine import _Physics
from .chart import ChartWidget

RENDER_POINT_LIMIT = 3000

ANALYSIS_SPECS = [
    ("h", "Высота от времени", "y(t)", "t, с", "y, м",
     "Вертикальная координата y(t). В вакууме — парабола; максимум соответствует точке апогея."),
    ("x", "Дальность от времени", "x(t)", "t, с", "x, м",
     "Горизонтальная координата x(t). В вакууме растёт линейно (x = x₀ + v₀ₓ·t), с воздухом замедляется."),
    ("v", "Скорость от времени", "|v| = √(vₓ² + vᵧ²)", "t, с", "|v|, м/с",
     "Модуль полной скорости снаряда. Минимум достигается в районе апогея (или позже из-за сопротивления)."),
    ("vxy", "Проекции скорости", "vₓ (сплош.), vᵧ (пунктир)", "t, с", "vₓ, vᵧ, м/с",
     "Горизонтальная vₓ и вертикальная vᵧ составляющие скорости. В вакууме vₓ = const, vᵧ убывает с наклоном −g."),
    ("a", "Ускорение от времени", "|a| = √(aₓ² + aᵧ²)", "t, с", "|a|, м/с²",
     "Модуль полного ускорения |a| = |F⃗|/m. В вакууме равен g; с воздухом максимален при наибольшей скорости."),
    ("axy", "Проекции ускорения", "aₓ (сплош.), aᵧ (пунктир)", "t, с", "aₓ, aᵧ, м/с²",
     "Горизонтальное aₓ (сопротивление, ветер, Магнус) и вертикальное aᵧ (тяжесть + аэродинамические силы)."),
    ("e", "Энергия от времени", "Eк = ½mv², Eп = mgy", "t, с", "E, Дж",
     "Кинетическая энергия (сплошная) и потенциальная энергия (пунктир) в процессе полёта."),
    ("etot", "Полная энергия", "E = Eк + Eп", "t, с", "E, Дж",
     "Полная механическая энергия E(t). В вакууме постоянна; падение показывает работу сил сопротивления и потери при ударах."),
    ("forces", "Аэродинамические силы", "Fсопр, FМагн", "t, с", "F, Н",
     "Сила лобового сопротивления (сплошная) и подъёмная сила Магнуса (пунктир)."),
    ("theta", "Угол наклона скорости", "θ = arctg(vᵧ / vₓ)", "t, с", "θ, °",
     "Направление вектора скорости относительно горизонта. Пересечение 0° совпадает с апогеем."),
    ("phase", "Фазовый портрет vᵧ(y)", "vᵧ(y)", "y, м", "vᵧ, м/с",
     "Зависимость вертикальной скорости от высоты. При отскоках и рикошетах образуются характерные затухающие петли."),
    ("mach", "Число Маха", "M = |v| / 340.29", "t, с", "M",
     "Отношение скорости снаряда к скорости звука (340.29 м/с). Пунктирная линия — звуковой барьер M = 1."),
]
_SPEC_BY_KEY = {spec[0]: spec for spec in ANALYSIS_SPECS}
_KEYS_ORDER = [spec[0] for spec in ANALYSIS_SPECS]


def _decimate_indices(n: int, stride: int) -> list[int]:
    indices = list(range(0, n, stride))
    if n > 0 and indices[-1] != n - 1:
        indices.append(n - 1)
    return indices


def _fmt_stat(v: float) -> str:
    if abs(v) < 1e-9:
        return "0"
    if abs(v) >= 1000:
        s = f"{v:,.1f}".replace(",", " ")
    elif abs(v) >= 100:
        s = f"{v:.1f}"
    elif abs(v) >= 1:
        s = f"{v:.2f}"
    else:
        s = f"{v:.3f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


class AnalysisPanel(QWidget):
    """Панель 2-й вкладки: 12 кликабельных графиков в сетке + расширенный просмотр."""
    statusMessage = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.charts: dict[str, ChartWidget] = {}
        self._series_by_key: dict[str, list] = {}
        self._expanded_key: str | None = None
        self._show_grid = True

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.stack = QStackedWidget()
        root.addWidget(self.stack)

        # ─── Страница 0: Сетка 12 графиков ───────────────────────────
        overview_page = QWidget()
        ov_layout = QVBoxLayout(overview_page)
        ov_layout.setContentsMargins(0, 0, 0, 0)
        ov_layout.setSpacing(6)

        hint_row = QHBoxLayout()
        hint_lbl = QLabel(
            "Нажмите на любой график для расширенного просмотра, детального зума и статистики (12 графиков)")
        hint_lbl.setProperty("class", "dim")
        hint_row.addWidget(hint_lbl, 1)
        ov_layout.addLayout(hint_row)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)

        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 4, 4)
        grid.setSpacing(10)

        for idx, (key, title, formula, x_label, y_label, desc) in enumerate(ANALYSIS_SPECS):
            chart = ChartWidget()
            chart.title = title
            chart.subtitle = formula
            chart.x_label = x_label
            chart.y_label = y_label
            chart.clickable = True
            chart.setMinimumHeight(235)
            chart.setToolTip(f"{title} — нажмите для расширенного просмотра")
            if key == "mach":
                chart.set_horizontal_lines([{"y": 1.0, "color": "#e5c07b", "label": "M = 1 (звук)"}])
            chart.clicked.connect(lambda k=key: self.open_expanded(k))
            self.charts[key] = chart
            row, col = divmod(idx, 3)
            grid.addWidget(chart, row, col)

        self.scroll_area.setWidget(grid_host)
        ov_layout.addWidget(self.scroll_area, 1)
        self.stack.addWidget(overview_page)

        # ─── Страница 1: Расширенный просмотр выбранного графика ─────
        expanded_page = QWidget()
        ex_layout = QVBoxLayout(expanded_page)
        ex_layout.setContentsMargins(0, 0, 0, 0)
        ex_layout.setSpacing(8)

        # Верхняя панель расширенного режима
        top_bar = QFrame()
        top_bar.setObjectName("ExpandedChartBar")
        top_lay = QHBoxLayout(top_bar)
        top_lay.setContentsMargins(10, 6, 10, 6)
        top_lay.setSpacing(8)

        self.btn_back = QPushButton("← Все графики")
        self.btn_back.setProperty("secondary", True)
        self.btn_back.setToolTip("Вернуться к сетке графиков (Esc)")
        self.btn_back.clicked.connect(self.close_expanded)
        top_lay.addWidget(self.btn_back)

        self.btn_prev = QPushButton("‹")
        self.btn_prev.setProperty("secondary", True)
        self.btn_prev.setFixedWidth(28)
        self.btn_prev.setToolTip("Предыдущий график")
        self.btn_prev.clicked.connect(lambda: self._step_expanded(-1))
        top_lay.addWidget(self.btn_prev)

        self.btn_next = QPushButton("›")
        self.btn_next.setProperty("secondary", True)
        self.btn_next.setFixedWidth(28)
        self.btn_next.setToolTip("Следующий график")
        self.btn_next.clicked.connect(lambda: self._step_expanded(1))
        top_lay.addWidget(self.btn_next)

        self.label_ex_title = QLabel("")
        self.label_ex_title.setStyleSheet("color: #eef1f6; font-size: 13.5px; font-weight: 600;")
        top_lay.addWidget(self.label_ex_title)

        self.label_ex_formula = QLabel("")
        self.label_ex_formula.setProperty("class", "formula_pill")
        top_lay.addWidget(self.label_ex_formula)

        top_lay.addStretch(1)

        self.cb_ex_grid = QCheckBox("Сетка")
        self.cb_ex_grid.setChecked(True)
        self.cb_ex_grid.toggled.connect(self._on_ex_options_changed)
        top_lay.addWidget(self.cb_ex_grid)

        self.cb_ex_legend = QCheckBox("Легенда")
        self.cb_ex_legend.setChecked(True)
        self.cb_ex_legend.toggled.connect(self._on_ex_options_changed)
        top_lay.addWidget(self.cb_ex_legend)

        self.btn_ex_reset = QPushButton("Сбросить вид")
        self.btn_ex_reset.setProperty("secondary", True)
        self.btn_ex_reset.clicked.connect(lambda: self.expanded_chart.fit_all())
        top_lay.addWidget(self.btn_ex_reset)

        self.btn_ex_png = QPushButton("Экспорт PNG")
        self.btn_ex_png.setProperty("secondary", True)
        self.btn_ex_png.clicked.connect(self._export_expanded_png)
        top_lay.addWidget(self.btn_ex_png)

        ex_layout.addWidget(top_bar)

        # Полноразмерный график
        self.expanded_chart = ChartWidget()
        self.expanded_chart.clickable = False
        self.expanded_chart.setToolTip("Колесо — зум · ЛКМ — сдвиг · 2×клик — сброс")
        self.expanded_chart.hoverMoved.connect(self._on_expanded_hover)
        ex_layout.addWidget(self.expanded_chart, 1)

        # Нижняя карточка статистики и описания
        stats_bar = QFrame()
        stats_bar.setObjectName("ExpandedStatsBar")
        st_lay = QVBoxLayout(stats_bar)
        st_lay.setContentsMargins(10, 7, 10, 7)
        st_lay.setSpacing(4)

        self.label_ex_hover = QLabel("Наведите курсор на график для просмотра точных координат")
        self.label_ex_hover.setProperty("class", "value")
        st_lay.addWidget(self.label_ex_hover)

        self.label_ex_stats = QLabel("")
        self.label_ex_stats.setTextFormat(Qt.TextFormat.RichText)
        self.label_ex_stats.setWordWrap(True)
        self.label_ex_stats.setStyleSheet(
            "font-family: 'SF Mono', 'Menlo', 'JetBrains Mono', 'Consolas', monospace; "
            "font-size: 11.5px; color: #cfd5e0;"
        )
        st_lay.addWidget(self.label_ex_stats)

        self.label_ex_desc = QLabel("")
        self.label_ex_desc.setProperty("class", "dim")
        self.label_ex_desc.setWordWrap(True)
        st_lay.addWidget(self.label_ex_desc)

        ex_layout.addWidget(stats_bar)
        self.stack.addWidget(expanded_page)

        QShortcut(QKeySequence(Qt.Key.Key_Escape), expanded_page, self.close_expanded)

    # ─── Управление данными ──────────────────────────────────────────

    def update_data(self, records: list, active_record):
        """Пересчитывает все 12 графиков для видимых запусков."""
        chart_series: dict[str, list] = {key: [] for key in _KEYS_ORDER}

        for record in records:
            if not record.visible:
                continue
            result = record.result
            cfg = result.config
            n = len(result.t)
            if n == 0:
                continue

            stride = max(1, n // RENDER_POINT_LIMIT)
            idxs = _decimate_indices(n, stride)
            mass, g = cfg.mass, cfg.gravity
            phys = _Physics(cfg)

            t_vals = [result.t[i] for i in idxs]
            x_vals = [result.x[i] for i in idxs]
            y_vals = [result.y[i] for i in idxs]
            vx_vals = [result.vx[i] for i in idxs]
            vy_vals = [result.vy[i] for i in idxs]
            ax_vals = [result.ax[i] for i in idxs]
            ay_vals = [result.ay[i] for i in idxs]

            speeds = [hypot(vx, vy) for vx, vy in zip(vx_vals, vy_vals)]
            accels = [hypot(ax, ay) for ax, ay in zip(ax_vals, ay_vals)]
            ek_vals = [0.5 * mass * v * v for v in speeds]
            ep_vals = [mass * g * y for y in y_vals]
            etot_vals = [ek + ep for ek, ep in zip(ek_vals, ep_vals)]
            theta_vals = [degrees(atan2(vy, vx)) if (vx != 0 or vy != 0) else 0.0
                          for vx, vy in zip(vx_vals, vy_vals)]
            mach_vals = [v / SOUND_SPEED for v in speeds]

            fd_vals, fm_vals = [], []
            for x, y, vx, vy in zip(x_vals, y_vals, vx_vals, vy_vals):
                fb = phys.forces_breakdown(x, y, vx, vy)
                fd_vals.append(fb["fd"])
                fm_vals.append(fb["fm"])

            active = (record is active_record)
            w = 2.2 if active else 1.4
            w_sub = max(w - 0.4, 1.2)
            col = record.color
            col_light = QColor(col).lighter(128).name()
            base = {"color": col, "width": w, "name": record.name, "pickable": active}

            chart_series["h"].append({**base, "points": list(zip(t_vals, y_vals))})
            chart_series["x"].append({**base, "points": list(zip(t_vals, x_vals))})
            chart_series["v"].append({**base, "points": list(zip(t_vals, speeds))})
            chart_series["vxy"].append({
                "color": col, "width": w, "dashed": False, "pickable": active,
                "name": f"{record.name} · vₓ", "points": list(zip(t_vals, vx_vals)),
            })
            chart_series["vxy"].append({
                "color": col_light, "width": w_sub, "dashed": True, "pickable": active,
                "name": f"{record.name} · vᵧ", "points": list(zip(t_vals, vy_vals)),
            })
            chart_series["a"].append({**base, "points": list(zip(t_vals, accels))})
            chart_series["axy"].append({
                "color": col, "width": w, "dashed": False, "pickable": active,
                "name": f"{record.name} · aₓ", "points": list(zip(t_vals, ax_vals)),
            })
            chart_series["axy"].append({
                "color": col_light, "width": w_sub, "dashed": True, "pickable": active,
                "name": f"{record.name} · aᵧ", "points": list(zip(t_vals, ay_vals)),
            })
            # График энергии: 2 серии на запуск (E кин. сплошная + E пот. пунктир)
            chart_series["e"].append({
                "color": col, "width": w, "dashed": False, "pickable": active,
                "name": f"{record.name} · E кин.", "points": list(zip(t_vals, ek_vals)),
            })
            chart_series["e"].append({
                "color": col_light, "width": w_sub, "dashed": True, "pickable": active,
                "name": f"{record.name} · E пот.", "points": list(zip(t_vals, ep_vals)),
            })
            chart_series["etot"].append({**base, "points": list(zip(t_vals, etot_vals))})
            chart_series["forces"].append({
                "color": col, "width": w, "dashed": False, "pickable": active,
                "name": f"{record.name} · F сопр.", "points": list(zip(t_vals, fd_vals)),
            })
            chart_series["forces"].append({
                "color": col_light, "width": w_sub, "dashed": True, "pickable": active,
                "name": f"{record.name} · F Магн.", "points": list(zip(t_vals, fm_vals)),
            })
            chart_series["theta"].append({**base, "points": list(zip(t_vals, theta_vals))})
            chart_series["phase"].append({
                **base, "points": list(zip(y_vals, vy_vals)), "time": t_vals,
            })
            chart_series["mach"].append({**base, "points": list(zip(t_vals, mach_vals))})

        self._series_by_key = chart_series
        for key, chart in self.charts.items():
            chart.set_series(chart_series.get(key, []))

        if self._expanded_key is not None:
            self._populate_expanded(self._expanded_key)

    # ─── Расширенный режим ───────────────────────────────────────────

    def open_expanded(self, key: str):
        if key not in _SPEC_BY_KEY:
            return
        self._expanded_key = key
        self._populate_expanded(key)
        self.stack.setCurrentIndex(1)

    def close_expanded(self):
        self._expanded_key = None
        self.stack.setCurrentIndex(0)

    def is_expanded(self) -> bool:
        return self.stack.currentIndex() == 1 and self._expanded_key is not None

    def current_expanded_key(self) -> str | None:
        return self._expanded_key if self.is_expanded() else None

    def _step_expanded(self, delta: int):
        if self._expanded_key not in _SPEC_BY_KEY:
            return
        idx = (_KEYS_ORDER.index(self._expanded_key) + delta) % len(_KEYS_ORDER)
        self.open_expanded(_KEYS_ORDER[idx])

    def _populate_expanded(self, key: str):
        _, title, formula, x_label, y_label, desc = _SPEC_BY_KEY[key]
        self.label_ex_title.setText(title)
        self.label_ex_formula.setText(formula)
        self.label_ex_desc.setText(desc)
        self.label_ex_hover.setText("Наведите курсор на график для просмотра точных координат")

        ex = self.expanded_chart
        ex.title = ""
        ex.subtitle = ""
        ex.x_label = x_label
        ex.y_label = y_label
        ex.show_grid = self.cb_ex_grid.isChecked()
        ex.show_legend = self.cb_ex_legend.isChecked()
        if key == "mach":
            ex.set_horizontal_lines([{"y": 1.0, "color": "#e5c07b", "label": "M = 1 (звук)"}])
        else:
            ex.set_horizontal_lines([])

        raw_series = self._series_by_key.get(key, [])
        # В расширенном режиме делаем все кривые pickable для удобного анализа
        ex_series = [{**s, "pickable": True} for s in raw_series]
        ex.set_series(ex_series)

        # Вычисляем статистику (Начало / Конец / Мин / Макс / Среднее) по кривым
        stat_rows = []
        for s in raw_series:
            pts = s.get("points", [])
            if not pts:
                continue
            ys = [p[1] for p in pts]
            y_min, y_max = min(ys), max(ys)
            y_avg = sum(ys) / len(ys)
            col = s.get("color", "#4c8bf5")
            stat_rows.append(
                f"<span style='color:{col}'>●</span> <b>{s.get('name', '')}</b>: "
                f"старт <b>{_fmt_stat(ys[0])}</b> · финиш <b>{_fmt_stat(ys[-1])}</b> · "
                f"мин <b>{_fmt_stat(y_min)}</b> · макс <b>{_fmt_stat(y_max)}</b> · "
                f"средн. <b>{_fmt_stat(y_avg)}</b>"
            )
        if stat_rows:
            self.label_ex_stats.setText("<br>".join(stat_rows[:6]))
        else:
            self.label_ex_stats.setText("<span style='color:#7d8594'>Нет данных — запустите симуляцию</span>")

    def _on_ex_options_changed(self, *_):
        self.expanded_chart.show_grid = self.cb_ex_grid.isChecked()
        self.expanded_chart.show_legend = self.cb_ex_legend.isChecked()
        self.expanded_chart.update()

    def _on_expanded_hover(self, info):
        if not self._expanded_key:
            return
        _, _, _, x_label, y_label, _ = _SPEC_BY_KEY[self._expanded_key]
        if info and "index" in info:
            t_part = f"  |  t = {_fmt_stat(info['t'])} с" if info.get("t") is not None else ""
            text = (f"{info['name']}  |  {x_label.split(',')[0]} = {_fmt_stat(info['x'])},  "
                    f"{y_label.split(',')[0]} = {_fmt_stat(info['y'])}{t_part}")
            self.label_ex_hover.setText(text)
            self.statusMessage.emit(text)
        elif info and info.get("world"):
            wx, wy = info["world"]
            text = f"{x_label.split(',')[0]} = {_fmt_stat(wx)},  {y_label.split(',')[0]} = {_fmt_stat(wy)}"
            self.label_ex_hover.setText(text)

    def _export_expanded_png(self):
        key = self._expanded_key or "chart"
        path, _ = QFileDialog.getSaveFileName(
            self, "Экспорт графика в PNG", f"kinemasim_{key}.png", "PNG (*.png)")
        if path:
            if not path.endswith(".png"):
                path += ".png"
            self.expanded_chart.grab().save(path)
            self.statusMessage.emit(f"График сохранён: {path}")

    def set_show_grid(self, show: bool):
        self._show_grid = show
        for chart in self.charts.values():
            chart.show_grid = show
            chart.update()
        self.cb_ex_grid.setChecked(show)
        self.expanded_chart.show_grid = show
        self.expanded_chart.update()

    def reset_views(self):
        for chart in self.charts.values():
            chart.fit_all()
        if self.is_expanded():
            self.expanded_chart.fit_all()

    def export_widget(self) -> QWidget:
        return self.expanded_chart if self.is_expanded() else self
