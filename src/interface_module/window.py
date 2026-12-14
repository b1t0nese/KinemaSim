"""Интерфейс главного окна: панель настроек, панель формул и вычислений над визуализатором,
интерактивный график траектории с проигрыванием полёта, телеметрия и итоги, история запусков,
12 кликабельных графиков анализа, таблица данных и справочник формул."""

import csv
from contextlib import contextmanager
from dataclasses import dataclass
from math import atan2, degrees, hypot

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontDatabase, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QHeaderView, QFileDialog,
    QAbstractItemView, QAbstractSpinBox, QLineEdit, QTextEdit, QPlainTextEdit,
    QMessageBox, QTableWidgetItem, QFormLayout, QComboBox, QSizePolicy, QLabel,
)

from ui_loader import loadUi, resource_path
from physics.config import (
    SimulationConfig, TargetObject,
    INTEGRATORS, INTEGRATOR_NAMES,
    GROUND_TYPES, GROUND_TYPE_NAMES, SOUND_SPEED,
)
from physics.engine import simulate_preview
from physics.presets import PROJECTILE_PRESETS, ENVIRONMENT_PRESETS
from .analysis_panel import AnalysisPanel
from .chart import ChartWidget
from .formulas_widget import FormulaStripWidget, TheoryPanel

RUN_COLORS = [
    "#4c8bf5", "#e06c75", "#3fb984", "#e5c07b", "#b48ead", "#56b6c2",
    "#d19a66", "#7ec699", "#e07a9f", "#88c0d0", "#61afef", "#be5046",
]
MAX_TABLE_ROWS = 1000
RENDER_POINT_LIMIT = 3000   # прореживание для отрисовки; полные данные — в физике и CSV
CUSTOM_PRESET = "— вручную —"

_PROJECTILE_FIELD_MAP = {
    "mass": "spin_mass",
    "diameter": "spin_diameter",
    "drag_coefficient": "spin_drag",
    "spin_rpm": "spin_spin_rpm",
    "speed": "spin_speed",
    "angle": "spin_angle",
    "height": "spin_height",
    "max_time": "spin_max_time",
    "use_magnus": "cb_magnus",
}


def _decimate(values: list, stride: int) -> list:
    """Каждая stride-я точка + всегда последняя (чтобы кривая доходила до конца)."""
    result = values[::stride]
    if result and result[-1] is not values[-1]:
        result = result + [values[-1]]
    return result


@contextmanager
def block_signals(*widgets):
    """Временно глушит сигналы виджетов."""
    states = [w.blockSignals(True) for w in widgets]
    try:
        yield
    finally:
        for w, state in zip(widgets, states):
            w.blockSignals(state)


# ─── Форматирование чисел ────────────────────────────────────────────

def fmt_num(value: float, unit: str = "") -> str:
    """Число с адаптивной точностью и пробелом-разделителем тысяч."""
    negative = value < 0
    value = abs(value)
    if value >= 100:
        text = f"{value:,.1f}"
    elif value >= 1:
        text = f"{value:,.2f}"
    elif value >= 0.01:
        text = f"{value:.3f}"
    else:
        text = f"{value:.5f}"
    text = text.replace(",", " ")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("", "-0"):
        text = "0"
    sign = "-" if negative and text != "0" else ""
    return sign + text + (f" {unit}" if unit else "")


def fmt_dist(meters: float) -> str:
    return (fmt_num(meters / 1000, "км") if abs(meters) >= 1000
            else fmt_num(meters, "м"))


def fmt_energy(joules: float) -> str:
    return (fmt_num(joules / 1000, "кДж") if abs(joules) >= 1000
            else fmt_num(joules, "Дж"))


def _table_item(text: str, dim: bool = False, mono: bool = False,
                align_right: bool = False, tooltip: str = "") -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if dim:
        item.setForeground(QColor("#848d9e"))
    if mono:
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSizeF(max(font.pointSizeF() * 0.92, 9.5))
        item.setFont(font)
    if align_right:
        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if tooltip:
        item.setToolTip(tooltip)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


# ─── Панель настроек ─────────────────────────────────────────────────

class SettingsPanel(QWidget):
    """Все параметры симуляции + пресеты + профиль земли + мишени. Отдаёт/принимает SimulationConfig."""
    run_requested = Signal()
    save_config_requested = Signal()
    load_config_requested = Signal()
    settings_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        loadUi(resource_path("interface_module", "uis", "widgets", "settings_panel.ui"), self)

        self.targets: list[TargetObject] = []
        self._next_target_id = 1

        for form in self.findChildren(QFormLayout):
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            for row in range(form.rowCount()):
                item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
                if item and item.widget():
                    item.widget().setMinimumWidth(96)

        # Не даём длинным названиям пресетов распирать боковую панель по ширине
        for combo in (self.combo_preset, self.combo_environment,
                      self.combo_integrator, self.combo_ground_type):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(6)
            combo.setMinimumWidth(0)
            combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            combo.view().setTextElideMode(Qt.TextElideMode.ElideNone)
            combo.view().setMinimumWidth(250)

        for spin in self._all_spins():
            spin.setMinimumWidth(0)
            spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self.settings_scroll_content.setMinimumWidth(0)

        self.combo_preset.addItems([CUSTOM_PRESET, *PROJECTILE_PRESETS.keys()])
        self.combo_environment.addItems([CUSTOM_PRESET, *ENVIRONMENT_PRESETS.keys()])
        self.combo_integrator.addItems([INTEGRATOR_NAMES[i] for i in INTEGRATORS])
        self.combo_integrator.setCurrentIndex(INTEGRATORS.index(SimulationConfig().integrator))
        self.combo_ground_type.addItems([GROUND_TYPE_NAMES[g] for g in GROUND_TYPES])
        self.combo_ground_type.setCurrentIndex(GROUND_TYPES.index(SimulationConfig().ground_type))

        self.combo_preset.currentTextChanged.connect(self._apply_projectile_preset)
        self.combo_environment.currentTextChanged.connect(self._apply_environment_preset)
        self.combo_ground_type.currentIndexChanged.connect(self._sync_dependent_controls)
        self.btn_run.clicked.connect(self.run_requested.emit)
        self.btn_save_config.clicked.connect(self.save_config_requested.emit)
        self.btn_load_config.clicked.connect(self.load_config_requested.emit)

        # Редактирование полей сбрасывает только соответствующий пресет
        for widget in (self.spin_speed, self.spin_angle, self.spin_mass,
                       self.spin_diameter, self.spin_drag, self.spin_spin_rpm):
            widget.valueChanged.connect(self._mark_projectile_custom)
        self.cb_magnus.toggled.connect(self._mark_projectile_custom)

        for widget in (self.spin_gravity, self.spin_air_density, self.spin_scale_height):
            widget.valueChanged.connect(self._mark_environment_custom)

        self.cb_auto_dt.toggled.connect(self._sync_dependent_controls)
        self.cb_bounces.toggled.connect(self._sync_dependent_controls)
        self.cb_target.toggled.connect(self._sync_dependent_controls)

        # Уведомляем визуализатор о любом изменении параметров для живого предпросмотра
        for spin in self._all_spins():
            spin.valueChanged.connect(self._emit_changed)
        for combo in (self.combo_integrator, self.combo_ground_type):
            combo.currentIndexChanged.connect(self._emit_changed)
        for cb in (self.cb_auto_dt, self.cb_drag, self.cb_magnus,
                   self.cb_buoyancy, self.cb_bounces, self.cb_target):
            cb.toggled.connect(self._emit_changed)

        self._sync_dependent_controls()

    def _emit_changed(self, *_):
        self.settings_changed.emit()

    def _sync_dependent_controls(self, *_):
        self.spin_dt.setEnabled(not self.cb_auto_dt.isChecked())
        self.spin_restitution.setEnabled(self.cb_bounces.isChecked())
        target_on = self.cb_target.isChecked()
        self.spin_target_distance.setEnabled(target_on)
        self.spin_target_height.setEnabled(target_on)
        self.spin_target_size.setEnabled(target_on)

        gtype = GROUND_TYPES[self.combo_ground_type.currentIndex()]
        is_profile = gtype != "slope"
        self.spin_ground_amplitude.setEnabled(is_profile)
        self.spin_ground_wavelength.setEnabled(is_profile)
        if gtype == "hill":
            self.label_ground_amplitude.setText("Амплитуда")
            self.label_ground_wavelength.setText("Период λ")
            self.spin_ground_wavelength.setMinimum(0.5)
        elif gtype == "step":
            self.label_ground_amplitude.setText("Высота уст.")
            self.label_ground_wavelength.setText("Позиция X")
            self.spin_ground_wavelength.setMinimum(-1000.0)
        else:
            self.label_ground_amplitude.setText("Ампл. / выс.")
            self.label_ground_wavelength.setText("Период / X")
            self.spin_ground_wavelength.setMinimum(0.5)

    def _all_spins(self) -> tuple:
        return (
            self.spin_speed, self.spin_angle, self.spin_height, self.spin_start_x,
            self.spin_ground_slope, self.spin_ground_amplitude, self.spin_ground_wavelength,
            self.spin_mass, self.spin_diameter, self.spin_drag, self.spin_spin_rpm,
            self.spin_gravity, self.spin_air_density, self.spin_scale_height, self.spin_wind,
            self.spin_dt, self.spin_max_time, self.spin_restitution,
            self.spin_target_distance, self.spin_target_height, self.spin_target_size,
        )

    def _mark_projectile_custom(self, *_):
        if self.combo_preset.currentText() != CUSTOM_PRESET:
            with block_signals(self.combo_preset):
                self.combo_preset.setCurrentText(CUSTOM_PRESET)

    def _mark_environment_custom(self, *_):
        if self.combo_environment.currentText() != CUSTOM_PRESET:
            with block_signals(self.combo_environment):
                self.combo_environment.setCurrentText(CUSTOM_PRESET)

    def _apply_projectile_preset(self, name: str):
        preset = PROJECTILE_PRESETS.get(name)
        if preset is None:
            return
        defaults = SimulationConfig()
        with block_signals(self, *self._all_spins(), self.cb_magnus):
            self.spin_max_time.setValue(preset.get("max_time", defaults.max_time))
            for field_name, value in preset.items():
                widget_name = _PROJECTILE_FIELD_MAP.get(field_name)
                if not widget_name or not hasattr(self, widget_name):
                    continue
                widget = getattr(self, widget_name)
                if widget_name.startswith("cb_"):
                    widget.setChecked(bool(value))
                else:
                    widget.setValue(value)
        self.settings_changed.emit()

    def _apply_environment_preset(self, name: str):
        preset = ENVIRONMENT_PRESETS.get(name)
        if preset is None:
            return
        with block_signals(self, self.spin_gravity, self.spin_air_density, self.spin_scale_height):
            self.spin_gravity.setValue(preset["gravity"])
            self.spin_air_density.setValue(preset["air_density"])
            self.spin_scale_height.setValue(preset["density_scale_height"] / 1000)
        self.settings_changed.emit()

    # ─── Синхронизация из интерактивного поля визуализатора ──────────

    def set_launcher_values(self, start_x: float, height: float, speed: float, angle: float):
        """Обновляет спинбоксы запуска при перетаскивании снаряда/стрелки в поле."""
        speed_changed = abs(self.spin_speed.value() - speed) > 0.05
        angle_changed = abs(self.spin_angle.value() - angle) > 0.05
        with block_signals(self.spin_start_x, self.spin_height, self.spin_speed, self.spin_angle):
            self.spin_start_x.setValue(start_x)
            self.spin_height.setValue(height)
            self.spin_speed.setValue(speed)
            self.spin_angle.setValue(angle)
        if speed_changed or angle_changed:
            self._mark_projectile_custom()

    def set_targets(self, targets: list[TargetObject]):
        self.targets = [t.copy() for t in targets]
        if self.targets:
            self._next_target_id = max(self._next_target_id, max(t.id for t in self.targets) + 1)

    def add_target(self, shape: str, x: float, y: float,
                   width: float = 1.4, height: float = 4.5,
                   angle: float = 0.0, restitution: float = 0.8) -> TargetObject:
        tid = self._next_target_id
        self._next_target_id += 1
        if shape == "circle":
            height = width
        target = TargetObject(
            id=tid, x=round(x, 2), y=round(y, 2),
            width=round(max(width, 0.2), 2),
            height=round(max(height, 0.2), 2),
            angle=round(angle, 1),
            shape=shape, restitution=restitution,
        )
        self.targets.append(target)
        return target

    def delete_target(self, target_id: int) -> bool:
        before = len(self.targets)
        self.targets = [t for t in self.targets if t.id != target_id]
        return len(self.targets) < before

    def duplicate_target(self, target_id: int, dx: float = 2.0, dy: float = 1.0) -> TargetObject | None:
        src = next((t for t in self.targets if t.id == target_id), None)
        if src is None:
            return None
        return self.add_target(
            shape=src.shape, x=src.x + dx, y=src.y + dy,
            width=src.width, height=src.height,
            angle=src.angle, restitution=src.restitution,
        )

    def clear_targets(self):
        self.targets.clear()

    def collect_config(self) -> SimulationConfig:
        """Собирает SimulationConfig из полей панели и списка интерактивных мишеней."""
        config = SimulationConfig(
            speed=self.spin_speed.value(),
            angle=self.spin_angle.value(),
            height=self.spin_height.value(),
            start_x=self.spin_start_x.value(),
            mass=self.spin_mass.value(),
            diameter=self.spin_diameter.value(),
            drag_coefficient=self.spin_drag.value(),
            spin_rpm=self.spin_spin_rpm.value(),
            gravity=self.spin_gravity.value(),
            air_density=self.spin_air_density.value(),
            density_scale_height=self.spin_scale_height.value() * 1000,
            wind_speed=self.spin_wind.value(),
            ground_type=GROUND_TYPES[self.combo_ground_type.currentIndex()],
            ground_slope_deg=self.spin_ground_slope.value(),
            ground_amplitude=self.spin_ground_amplitude.value(),
            ground_wavelength=self.spin_ground_wavelength.value(),
            integrator=INTEGRATORS[self.combo_integrator.currentIndex()],
            dt=self.spin_dt.value(),
            auto_dt=self.cb_auto_dt.isChecked(),
            max_time=self.spin_max_time.value(),
            use_drag=self.cb_drag.isChecked(),
            use_magnus=self.cb_magnus.isChecked(),
            use_buoyancy=self.cb_buoyancy.isChecked(),
            use_bounces=self.cb_bounces.isChecked(),
            restitution=self.spin_restitution.value(),
            target_enabled=self.cb_target.isChecked(),
            target_distance=self.spin_target_distance.value(),
            target_height=self.spin_target_height.value(),
            target_size=self.spin_target_size.value(),
            targets=[t.copy() for t in self.targets],
        )
        if config.auto_dt:
            with block_signals(self.spin_dt):
                self.spin_dt.setValue(config.suggest_dt())
        return config

    def apply_config(self, config: SimulationConfig):
        with block_signals(self, *self._all_spins(), self.combo_integrator, self.combo_ground_type,
                           self.cb_auto_dt, self.cb_drag, self.cb_magnus, self.cb_buoyancy,
                           self.cb_bounces, self.cb_target, self.combo_preset, self.combo_environment):
            self.spin_speed.setValue(config.speed)
            self.spin_angle.setValue(config.angle)
            self.spin_height.setValue(config.height)
            self.spin_start_x.setValue(config.start_x)
            self.spin_mass.setValue(config.mass)
            self.spin_diameter.setValue(config.diameter)
            self.spin_drag.setValue(config.drag_coefficient)
            self.spin_spin_rpm.setValue(config.spin_rpm)
            self.spin_gravity.setValue(config.gravity)
            self.spin_air_density.setValue(config.air_density)
            self.spin_scale_height.setValue(config.density_scale_height / 1000)
            self.spin_wind.setValue(config.wind_speed)
            self.combo_ground_type.setCurrentIndex(GROUND_TYPES.index(config.ground_type))
            self.spin_ground_slope.setValue(config.ground_slope_deg)
            self.spin_ground_amplitude.setValue(config.ground_amplitude)
            self.spin_ground_wavelength.setValue(config.ground_wavelength)
            self.combo_integrator.setCurrentIndex(INTEGRATORS.index(config.integrator))
            self.cb_auto_dt.setChecked(config.auto_dt)
            self.spin_dt.setValue(config.suggest_dt() if config.auto_dt else config.dt)
            self.spin_max_time.setValue(config.max_time)
            self.cb_drag.setChecked(config.use_drag)
            self.cb_magnus.setChecked(config.use_magnus)
            self.cb_buoyancy.setChecked(config.use_buoyancy)
            self.cb_bounces.setChecked(config.use_bounces)
            self.spin_restitution.setValue(config.restitution)
            self.cb_target.setChecked(config.target_enabled)
            self.spin_target_distance.setValue(config.target_distance)
            self.spin_target_height.setValue(config.target_height)
            self.spin_target_size.setValue(config.target_size)
            self.combo_preset.setCurrentText(CUSTOM_PRESET)
            self.combo_environment.setCurrentText(CUSTOM_PRESET)
        self.set_targets(config.targets)
        self._sync_dependent_controls()
        self.settings_changed.emit()


# ─── Панель воспроизведения ──────────────────────────────────────────

class PlaybackBar(QWidget):
    """Транспорт: играть/пауза/стоп/шаг + прокрутка времени + скорость."""
    play_toggled = Signal(bool)
    stopped = Signal()
    stepped = Signal(float)
    time_scrubbed = Signal(float)
    speed_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        loadUi(resource_path("interface_module", "uis", "widgets", "playback_bar.ui"), self)

        self.slider_time.setRange(0, 1000)
        self.slider_time.valueChanged.connect(self._on_scrub)
        self.btn_play.clicked.connect(lambda: self.play_toggled.emit(not self._playing))
        self.btn_stop.clicked.connect(self.stopped.emit)
        self.btn_step.clicked.connect(lambda: self.stepped.emit(self.step_time()))
        self.btn_step_back.clicked.connect(lambda: self.stepped.emit(-self.step_time()))
        self.slider_speed.setValue(434)  # ≈1.0× на логарифмической шкале 0.05..50
        self.slider_speed.valueChanged.connect(self._on_speed)
        self._flight_time = 0.0
        self._playing = False
        self._on_speed(self.slider_speed.value())

    def step_time(self) -> float:
        """Длительность одного шага: 1/300 полёта (не меньше миллисекунды)."""
        return max(self._flight_time / 300, 0.001)

    def _on_scrub(self, value: int):
        self.time_scrubbed.emit(value / 1000 * self._flight_time)

    def _on_speed(self, value: int):
        """Логарифмическая шкала скорости 0.05× – 50×."""
        speed = 0.05 * (1000 ** (value / 1000))
        self.label_speed.setText(f"{speed:.2g}×" if speed < 10 else f"{speed:.0f}×")
        self.speed_changed.emit(speed)

    def set_playing(self, playing: bool):
        self._playing = playing
        self.btn_play.setText("Пауза" if playing else "Играть")
        self.btn_play.setProperty("playing", playing)
        self.btn_play.style().unpolish(self.btn_play)
        self.btn_play.style().polish(self.btn_play)

    def set_flight_time(self, flight_time: float):
        self._flight_time = flight_time
        self.set_time(flight_time, flight_time)

    def set_time(self, time: float, flight_time: float):
        self.label_time.setText(f"{time:,.3f} / {flight_time:,.3f} с".replace(",", " "))
        fraction = time / flight_time if flight_time > 0 else 0.0
        with block_signals(self.slider_time):
            self.slider_time.setValue(int(fraction * 1000))

    def reset(self):
        self._flight_time = 0.0
        self.set_playing(False)
        self.set_time(0.0, 0.0)


# ─── Панель итогов ───────────────────────────────────────────────────

class ResultsPanel(QWidget):
    """Телеметрия в реальном времени (включая |a|, ax, ay, θ) + таблица итогов полёта."""

    def __init__(self, parent=None):
        super().__init__(parent)
        loadUi(resource_path("interface_module", "uis", "widgets", "results_panel.ui"), self)
        self.table_results.setColumnCount(2)
        self.table_results.setHorizontalHeaderLabels(["Параметр", "Значение"])
        self.table_results.verticalHeader().setVisible(False)
        self.table_results.verticalHeader().setDefaultSectionSize(22)
        self.table_results.horizontalHeader().setVisible(False)
        self.table_results.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table_results.horizontalHeader().setStretchLastSection(True)
        self.table_results.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_results.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table_results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table_results.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table_results.setShowGrid(False)
        self.clear()

    def clear(self):
        for label in (self.val_t, self.val_x, self.val_y, self.val_v,
                      self.val_vx, self.val_vy, self.val_a, self.val_ax,
                      self.val_ay, self.val_mach, self.val_energy, self.val_vangle):
            label.setText("—")
        self.val_mach.setStyleSheet("")
        self.table_results.setRowCount(1)
        self.table_results.setItem(0, 0, _table_item("Нет данных", dim=True))
        self.table_results.setItem(0, 1, _table_item("нажмите «Запустить»", dim=True, align_right=True))

    def set_telemetry(self, index: int, result):
        """Значения величин в точке траектории с индексом index."""
        t, x, y = result.t[index], result.x[index], result.y[index]
        vx, vy = result.vx[index], result.vy[index]
        ax, ay = result.ax[index], result.ay[index]
        speed = hypot(vx, vy)
        accel = hypot(ax, ay)
        vangle = degrees(atan2(vy, vx)) if (vx != 0 or vy != 0) else 0.0
        energy = (result.config.mass * speed ** 2 / 2
                  + result.config.mass * result.config.gravity * y)
        mach = speed / SOUND_SPEED
        self.val_t.setText(fmt_num(t, "с"))
        self.val_x.setText(fmt_dist(x))
        self.val_y.setText(fmt_dist(y))
        self.val_v.setText(fmt_num(speed, "м/с"))
        self.val_vx.setText(fmt_num(vx, "м/с"))
        self.val_vy.setText(fmt_num(vy, "м/с"))
        self.val_a.setText(fmt_num(accel, "м/с²"))
        self.val_ax.setText(fmt_num(ax, "м/с²"))
        self.val_ay.setText(fmt_num(ay, "м/с²"))
        self.val_mach.setText(f"{mach:.2f}")
        self.val_mach.setStyleSheet("color: #e5c07b;" if mach >= 1.0 else "")
        self.val_energy.setText(fmt_energy(energy))
        self.val_vangle.setText(fmt_num(vangle, "°"))

    def set_results(self, result):
        """Заполняет таблицу итогов полёта с формульными подсказками."""
        r = result.results
        cfg = result.config
        rows = [
            ("Дальность", fmt_dist(r["range"]), "<html>L = x<sub>кон</sub> − x<sub>0</sub></html>"),
            ("Время полёта", fmt_num(r["flight_time"], "с"), "Полное время до остановки / падения"),
            ("Макс. высота", fmt_dist(r["max_height"]), "<html>H<sub>max</sub> = max y(t)</html>"),
            ("Апогей через", fmt_num(r["apogee_time"], "с"), "<html>Момент достижения наивысшей точки (v<sub>y</sub> = 0)</html>"),
            ("Скорость падения", fmt_num(r["impact_speed"], "м/с"), "<html>|v<sub>уд</sub>| = √(v<sub>x</sub>² + v<sub>y</sub>²)</html>"),
            ("Угол падения", fmt_num(r["impact_angle"], "°"), "<html>α<sub>уд</sub> = arctg(|v<sub>y</sub>| / |v<sub>x</sub>|)</html>"),
            ("Энергия при ударе", fmt_energy(r["impact_energy"]), "<html>E<sub>уд</sub> = ½·m·|v<sub>уд</sub>|²</html>"),
            ("Макс. ускорение", fmt_num(r["max_accel"], "м/с²"), "<html>max |a(t)| = max √(a<sub>x</sub>² + a<sub>y</sub>²)</html>"),
            ("Дальность в вакууме", fmt_dist(r["vacuum_range"]), "<html>L<sub>вак</sub> = v<sub>0x</sub>·(v<sub>eff</sub> + √(v<sub>eff</sub>² + 2gh)) / g</html>"),
            ("Потеря на воздух", fmt_dist(r["drag_loss"]), "<html>ΔL = max(L<sub>вак</sub> − L, 0)</html>"),
            ("Отскоков", str(r["bounces"]), "Количество отскоков от поверхности земли"),
        ]
        if not cfg.is_flat_ground():
            rows.insert(1, ("Путь по склону", fmt_dist(r["slope_distance"]), "S = √((x−x₀)² + (y−y₀)²)"))
        if cfg.targets or r.get("target_hits_count", 0) > 0:
            hits = r.get("target_hits_count", 0)
            uniq = r.get("targets_hit_unique", 0)
            rows.append(("Рикошеты (мишени)", f"{hits} (целей: {uniq})",
                         "Количество столкновений с интерактивными мишенями"))
        if cfg.target_enabled:
            if r["target_hit"]:
                rows.append(("Мишень", f"попадание ({fmt_num(r['target_deviation'], 'м')})",
                             "Отклонение от центра контрольной плоскости"))
            elif r["target_deviation"] is None:
                rows.append(("Мишень", "не долетел", "Снаряд не достиг дистанции контрольной плоскости"))
            else:
                rows.append(("Мишень", f"промах {fmt_num(abs(r['target_deviation']), 'м')}",
                             "Отклонение от центра контрольной плоскости"))
        rows.append(("Статус", result.status, "Причина завершения расчёта"))

        table = self.table_results
        table.setRowCount(len(rows))
        for row, (name, value, tip) in enumerate(rows):
            table.setItem(row, 0, _table_item(name, dim=True, tooltip=tip))
            val_item = _table_item(
                value, mono=(name not in ("Статус", "Мишень", "Рикошеты (мишени)")),
                align_right=True, tooltip=tip,
            )
            if name == "Мишень":
                val_item.setForeground(QColor("#3fb984" if r.get("target_hit") else "#e06c75"))
            elif name == "Рикошеты (мишени)" and r.get("target_hits_count", 0) > 0:
                val_item.setForeground(QColor("#e5c07b"))
            table.setItem(row, 1, val_item)
        table.resizeRowsToContents()


# ─── История запусков ────────────────────────────────────────────────

@dataclass
class RunRecord:
    """Один запуск: результат, имя, цвет на графике и видимость."""
    name: str
    color: str
    result: object
    visible: bool = True


class RunsPanel(QWidget):
    """Таблица запусков: маркер слева — видимость, клик по строке — выбор запуска."""
    run_selected = Signal(int)
    runs_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        loadUi(resource_path("interface_module", "uis", "widgets", "runs_panel.ui"), self)
        self.table_runs.setColumnCount(5)
        self.table_runs.setHorizontalHeaderLabels(["", "Запуск", "Дальн.", "Высота", "Время"])
        self.table_runs.verticalHeader().setVisible(False)
        self.table_runs.verticalHeader().setDefaultSectionSize(24)
        self.table_runs.setSortingEnabled(False)
        header = self.table_runs.horizontalHeader()
        header.setMinimumSectionSize(22)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table_runs.setColumnWidth(0, 22)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col, width in ((2, 70), (3, 66), (4, 58)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.table_runs.setColumnWidth(col, width)
        self.table_runs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table_runs.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_runs.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_runs.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table_runs.cellClicked.connect(self._on_click)
        self.btn_delete_run.clicked.connect(self._delete_selected)
        self.btn_clear_runs.clicked.connect(self.clear)
        self.records: list[RunRecord] = []
        self.active_index = -1

    def add(self, record: RunRecord) -> int:
        self.records.append(record)
        self.active_index = len(self.records) - 1
        self._refresh()
        return self.active_index

    def _on_click(self, row: int, column: int):
        if not 0 <= row < len(self.records):
            return
        if column == 0:
            self.records[row].visible = not self.records[row].visible
            self._refresh()
            self.runs_changed.emit()
        else:
            changed = (row != self.active_index)
            self.active_index = row
            self._refresh()
            self.runs_changed.emit()
            if changed:
                self.run_selected.emit(self.active_index)

    def _delete_selected(self):
        row = self.table_runs.currentRow()
        if row < 0:
            row = self.active_index
        if 0 <= row < len(self.records):
            del self.records[row]
            if not self.records:
                self.active_index = -1
            elif row < self.active_index:
                self.active_index -= 1
            else:
                self.active_index = min(self.active_index, len(self.records) - 1)
            self._refresh()
            self.runs_changed.emit()
            self.run_selected.emit(self.active_index)

    def clear(self):
        self.records.clear()
        self.active_index = -1
        self._refresh()
        self.runs_changed.emit()
        self.run_selected.emit(-1)

    def active(self) -> RunRecord | None:
        if 0 <= self.active_index < len(self.records):
            return self.records[self.active_index]
        return None

    def _refresh(self):
        table = self.table_runs
        table.setRowCount(len(self.records))
        for row, record in enumerate(self.records):
            cfg = record.result.config
            tip = (f"{record.name}\n"
                   f"v₀ = {fmt_num(cfg.speed, 'м/с')}, α = {fmt_num(cfg.angle, '°')}, "
                   f"h = {fmt_num(cfg.height, 'м')}, x₀ = {fmt_num(cfg.start_x, 'м')}\n"
                   f"Дальность: {fmt_dist(record.result.results['range'])}, "
                   f"высота: {fmt_dist(record.result.results['max_height'])}, "
                   f"время: {fmt_num(record.result.results['flight_time'], 'с')}")
            visible_item = _table_item("●" if record.visible else "○",
                                       tooltip="Показать или скрыть траекторию")
            visible_item.setForeground(QColor(record.color))
            visible_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            name_item = _table_item(record.name, tooltip=tip)
            name_item.setForeground(QColor("#e6e9ef" if record.visible else "#687080"))
            if row == self.active_index:
                font = name_item.font()
                font.setBold(True)
                name_item.setFont(font)
            table.setItem(row, 0, visible_item)
            table.setItem(row, 1, name_item)
            for column, text in ((2, fmt_dist(record.result.results["range"])),
                                 (3, fmt_dist(record.result.results["max_height"])),
                                 (4, fmt_num(record.result.results["flight_time"], "с"))):
                table.setItem(row, column,
                              _table_item(text, dim=True, mono=True, align_right=True, tooltip=tip))
        if 0 <= self.active_index < len(self.records):
            table.selectRow(self.active_index)


# ─── Главное окно ────────────────────────────────────────────────────

class MainWindowUI(QMainWindow):
    """Собирает всё вместе: настройки слева, формулы + интерактивное поле, 12 графиков,
    таблица данных, справочник формул и проигрывание снизу."""
    simulation_requested = Signal()

    def __init__(self):
        super().__init__()
        loadUi(resource_path("interface_module", "uis", "mainwindow.ui"), self)

        self._color_counter = 0

        self.settings_panel = SettingsPanel()
        self.settings_container.layout().addWidget(self.settings_panel)

        self.playback_bar = PlaybackBar()
        self.playback_layout.addWidget(self.playback_bar)

        self.results_panel = ResultsPanel()
        self.results_layout.addWidget(self.results_panel)

        self.runs_panel = RunsPanel()
        self.runs_layout.addWidget(self.runs_panel)

        # Панель вычислений непосредственно над визуализатором
        self.formula_strip = FormulaStripWidget()
        self.chart_layout.addWidget(self.formula_strip)

        # Главный интерактивный визуализатор
        self.chart = ChartWidget()
        self.chart.interactive = True
        self.chart.ground_y = 0.0
        self.chart.x_label = "x, м"
        self.chart.y_label = "y, м"
        self.chart_layout.addWidget(self.chart, 1)

        self.label_interactive_hint = QLabel(
            "Тяните снаряд (x₀, h) или стрелку (v₀, α) · Выберите мишень для перемещения, размера и угла · ПКМ — добавить/настроить мишень")
        self.label_interactive_hint.setProperty("class", "hint_bar")
        self.chart_layout.addWidget(self.label_interactive_hint)

        # 2-я вкладка: 12 кликабельных графиков + расширенный просмотр
        self.analysis_panel = AnalysisPanel()
        self.analysis_root_layout.addWidget(self.analysis_panel)
        self.analysis_charts = self.analysis_panel.charts
        self.analysis_panel.statusMessage.connect(self.statusBar().showMessage)

        # 4-я вкладка: Формулы и теория
        self.theory_panel = TheoryPanel()
        self.theory_root_layout.addWidget(self.theory_panel)

        self.splitter_main.setStretchFactor(0, 3)
        self.splitter_main.setStretchFactor(1, 1)
        self.splitter_main.setSizes([900, 395])

        self.splitter_side.setStretchFactor(0, 3)
        self.splitter_side.setStretchFactor(1, 2)
        self.splitter_side.setSizes([450, 260])

        self.table_data.setColumnCount(7)
        self.table_data.setHorizontalHeaderLabels(
            ["t, с", "x, м", "y, м", "vx, м/с", "vy, м/с", "|v|, м/с", "|a|, м/с²"])
        self.table_data.verticalHeader().setVisible(False)
        self.table_data.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table_data.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_data.setAlternatingRowColors(True)

        self._play_timer = QTimer(self, interval=16)
        self._play_timer.timeout.connect(self._tick)
        self._play_speed = 1.0
        self._play_time = 0.0

        # Подключение сигналов
        self.settings_panel.run_requested.connect(self.simulation_requested.emit)
        self.settings_panel.settings_changed.connect(self._on_settings_changed)
        self.playback_bar.play_toggled.connect(self.toggle_play)
        self.playback_bar.stopped.connect(self.stop_playback)
        self.playback_bar.stepped.connect(self.step_playback)
        self.playback_bar.time_scrubbed.connect(self.seek)
        self.playback_bar.speed_changed.connect(self.set_playback_speed)
        self.runs_panel.runs_changed.connect(self._on_runs_changed)
        self.runs_panel.run_selected.connect(self._select_run)

        # Интерактивные сигналы поля визуализатора
        self.chart.launcherChanged.connect(self._on_chart_launcher_changed)
        self.chart.targetsChanged.connect(self._on_chart_targets_changed)
        self.chart.targetSelected.connect(self._on_target_selected)
        self.chart.addTargetRequested.connect(self._add_target_at)
        self.chart.deleteTargetRequested.connect(self._delete_target_by_id)
        self.chart.duplicateTargetRequested.connect(self._duplicate_target_by_id)

        # Кнопки тулбара мишеней и опций
        self.btn_add_rect_target.clicked.connect(lambda: self._add_target_center("rect"))
        self.btn_add_circle_target.clicked.connect(lambda: self._add_target_center("circle"))
        self.btn_delete_target.clicked.connect(self._delete_selected_target)
        self.btn_clear_targets.clicked.connect(self._clear_all_targets)

        self.cb_equal_scale.toggled.connect(self._on_equal_scale_toggled)
        self.cb_show_vectors.toggled.connect(self._on_vectors_toggled)
        self.cb_show_grid.toggled.connect(self._on_grid_toggled)
        self.btn_reset_view.clicked.connect(self._reset_views)
        self.btn_export_png.clicked.connect(self.export_png)

        QShortcut(QKeySequence(Qt.Key.Key_Space), self, self._shortcut_toggle_play)
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, lambda: self._shortcut_step(back=False))
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, lambda: self._shortcut_step(back=True))

        self.statusBar().showMessage("Готово к запуску")
        self.chart.hoverMoved.connect(self._on_chart_hover)
        self.chart.equal_scale = self.cb_equal_scale.isChecked()
        self._on_grid_toggled()

        # Инициализируем интерактивное поле, предпросмотр и панель формул сразу при старте
        self._sync_interactive_scene(auto_fit=True)
        self._refresh_formula_views()

    # ─── Защита горячих клавиш при редактировании полей ──────────────

    def _is_editing_input(self) -> bool:
        focus = QApplication.focusWidget()
        return isinstance(focus, (QAbstractSpinBox, QLineEdit, QTextEdit, QPlainTextEdit))

    def _shortcut_toggle_play(self):
        if not self._is_editing_input():
            self.toggle_play_shortcut()

    def _shortcut_step(self, back: bool = False):
        if not self._is_editing_input():
            self.step_playback(back=back)

    # ─── Интерактивное поле: снаряд, стрелка, земля, мишени ──────────

    def _on_settings_changed(self):
        self._sync_interactive_scene(auto_fit=False)
        if not self.runs_panel.active():
            self._refresh_formula_views()

    def _sync_interactive_scene(self, auto_fit: bool = False, reset_arrow_scale: bool = False):
        try:
            cfg = self.settings_panel.collect_config()
        except ValueError:
            return
        self.chart.set_ground(cfg.ground_y, meta={
            "type": cfg.ground_type,
            "slope_deg": cfg.ground_slope_deg,
            "amplitude": cfg.ground_amplitude,
            "wavelength": cfg.ground_wavelength,
        })
        self.chart.set_launcher({
            "start_x": cfg.start_x,
            "y0": cfg.launch_y(),
            "height": cfg.height,
            "speed": cfg.speed,
            "angle": cfg.angle,
            "ground_y": cfg.ground_y(cfg.start_x),
        }, reset_arrow_scale=reset_arrow_scale)
        self.chart.set_targets(cfg.targets)

        preview = simulate_preview(cfg)
        pts = list(zip(preview.x, preview.y))
        self.chart.set_preview(pts, preview.target_hits, preview.results, auto_fit=auto_fit)
        self._update_target_buttons()

    def _on_chart_launcher_changed(self, data: dict):
        self.settings_panel.set_launcher_values(
            start_x=data["start_x"], height=data["height"],
            speed=data["speed"], angle=data["angle"],
        )
        try:
            cfg = self.settings_panel.collect_config()
        except ValueError:
            return
        preview = simulate_preview(cfg)
        self.chart.set_preview(list(zip(preview.x, preview.y)),
                               preview.target_hits, preview.results, auto_fit=False)
        if not self.runs_panel.active():
            self._refresh_formula_views()

    def _on_chart_targets_changed(self, targets: list):
        self.settings_panel.set_targets(targets)
        self._update_target_buttons()
        try:
            cfg = self.settings_panel.collect_config()
        except ValueError:
            return
        preview = simulate_preview(cfg)
        self.chart.set_preview(list(zip(preview.x, preview.y)),
                               preview.target_hits, preview.results, auto_fit=False)
        if not self.runs_panel.active():
            self._refresh_formula_views()

    def _on_target_selected(self, target_id):
        self._update_target_buttons()

    def _update_target_buttons(self):
        has_targets = bool(self.settings_panel.targets)
        has_selected = (self.chart.selected_target_id is not None
                        and any(t.id == self.chart.selected_target_id
                                for t in self.settings_panel.targets))
        self.btn_delete_target.setEnabled(has_selected)
        self.btn_clear_targets.setEnabled(has_targets)

    def _smart_target_size(self, shape: str) -> tuple[float, float]:
        """Подбирает комфортный размер новой мишени относительно текущего окна обзора."""
        if self.chart.view:
            xmin, xmax, ymin, ymax = self.chart.view
            span_x = max(xmax - xmin, 5.0)
            span_y = max(ymax - ymin, 4.0)
        else:
            span_x, span_y = 60.0, 25.0
        if shape == "circle":
            d = round(max(min(span_x, span_y) * 0.14, 0.5), 2)
            return d, d
        w = round(max(span_x * 0.032, 0.4), 2)
        h = round(max(span_y * 0.24, 1.0), 2)
        return w, h

    def _add_target_center(self, shape: str):
        if self.chart.view:
            xmin, xmax, ymin, ymax = self.chart.view
            cx = xmin + (xmax - xmin) * 0.52
            cy = ymin + (ymax - ymin) * 0.52
            # Лёгкое смещение при добавлении нескольких мишеней подряд
            offset = (len(self.settings_panel.targets) % 5) * (xmax - xmin) * 0.04
            cx += offset
        else:
            cx, cy = 20.0, 6.0
        self._add_target_at(shape, cx, cy)

    def _add_target_at(self, shape: str, wx: float, wy: float):
        w, h = self._smart_target_size(shape)
        target = self.settings_panel.add_target(shape=shape, x=wx, y=wy, width=w, height=h)
        self.chart.selected_target_id = target.id
        self._sync_interactive_scene(auto_fit=False)
        self.statusBar().showMessage(
            f"Добавлен элемент «{target.name}» в ({fmt_num(target.x, 'м')}, {fmt_num(target.y, 'м')})")

    def _delete_selected_target(self):
        if self.chart.selected_target_id is not None:
            self._delete_target_by_id(self.chart.selected_target_id)

    def _delete_target_by_id(self, target_id: int):
        if self.settings_panel.delete_target(target_id):
            if self.chart.selected_target_id == target_id:
                self.chart.selected_target_id = None
            self._sync_interactive_scene(auto_fit=False)
            if not self.runs_panel.active():
                self._refresh_formula_views()

    def _duplicate_target_by_id(self, target_id: int):
        dx = (self.chart.view[1] - self.chart.view[0]) * 0.05 if self.chart.view else 2.0
        dy = (self.chart.view[3] - self.chart.view[2]) * 0.05 if self.chart.view else 1.0
        dup = self.settings_panel.duplicate_target(target_id, dx=dx, dy=dy)
        if dup:
            self.chart.selected_target_id = dup.id
            self._sync_interactive_scene(auto_fit=False)

    def _clear_all_targets(self):
        self.settings_panel.clear_targets()
        self.chart.selected_target_id = None
        self._sync_interactive_scene(auto_fit=False)
        if not self.runs_panel.active():
            self._refresh_formula_views()

    # ─── Симуляция и история ─────────────────────────────────────────

    def add_run(self, result, name: str) -> int:
        """Добавляет результат в историю, делает его активным и проигрывает полёт."""
        color = RUN_COLORS[self._color_counter % len(RUN_COLORS)]
        self._color_counter += 1
        index = self.runs_panel.add(RunRecord(name=name, color=color, result=result))
        self._select_run(index)
        self._update_all_charts(auto_fit=True)
        self.toggle_play(True)
        return index

    def _clear_active_display(self):
        self._play_timer.stop()
        self._play_time = 0.0
        self.playback_bar.reset()
        self.results_panel.clear()
        self.table_data.setRowCount(0)
        self.label_points.setText("Нет данных")
        self.chart.set_cursor(None)
        self.chart.set_vectors([])
        self.chart.set_markers([])
        self._refresh_formula_views()

    def _refresh_formula_views(self, t_index: int | None = None):
        """Обновляет панель вычислений над визуализатором и вкладку «Формулы»."""
        record = self.runs_panel.active()
        if record is not None:
            cfg = record.result.config
            self.formula_strip.update_calculation(
                cfg, result=record.result, run_name=record.name,
                color=record.color, t_index=t_index,
            )
            self.theory_panel.update_theory(
                cfg, result=record.result, run_name=record.name,
                color=record.color, t_index=t_index,
            )
        else:
            try:
                cfg = self.settings_panel.collect_config()
            except ValueError:
                cfg = SimulationConfig()
            self.formula_strip.update_calculation(cfg, result=None)
            self.theory_panel.update_theory(cfg, result=None)

    def _select_run(self, index: int):
        record = self.runs_panel.active()
        if not record:
            self._clear_active_display()
            return
        self.results_panel.set_results(record.result)
        self.fill_data_table(record.result)
        self.playback_bar.set_flight_time(record.result.flight_time)
        self.stop_playback()
        self._refresh_formula_views(t_index=0)

    def _on_runs_changed(self):
        self._update_all_charts(auto_fit=not self.chart._user_view)

    def _update_all_charts(self, auto_fit: bool = True):
        self._update_trajectory_chart(auto_fit=auto_fit)
        self._update_analysis_charts()

    def _update_trajectory_chart(self, auto_fit: bool = True):
        """Траектории всех видимых запусков + маркеры активного (апогей, отскоки, рикошеты)."""
        series, markers = [], []
        target_marker = None
        for record in self.runs_panel.records:
            if not record.visible:
                continue
            active = record is self.runs_panel.active()
            result = record.result
            stride = max(1, len(result.t) // RENDER_POINT_LIMIT)
            series.append({
                "points": list(zip(_decimate(result.x, stride), _decimate(result.y, stride))),
                "color": record.color, "width": 2.4 if active else 1.5,
                "name": record.name, "pickable": active,
                "time": _decimate(result.t, stride),
            })
            if active:
                markers.append({"x": result.results["apogee_distance"],
                                "y": result.results["max_height"], "color": "#e5c07b",
                                "label": f"апогей {fmt_num(result.results['max_height'], 'м')}"})
                markers.append({"x": result.x[-1], "y": result.y[-1],
                                "color": "#e06c75", "label": "падение"})
                for _, bounce_x, bounce_y in result.bounces:
                    markers.append({"x": bounce_x, "y": bounce_y, "color": "#d19a66"})
                for idx_h, hit in enumerate(result.target_hits):
                    markers.append({
                        "x": hit["x"], "y": hit["y"], "color": "#e5c07b",
                        "label": f"рикошет #{idx_h + 1}" if idx_h < 3 else "",
                    })
                if result.config.target_enabled:
                    half = result.config.target_size / 2
                    d, h = result.config.target_distance, result.config.target_height
                    series.append({"points": [(d, h - half), (d, h + half)],
                                   "color": "#9aa3b2", "width": 3.5, "name": "мишень"})
                    if result.results["target_y"] is not None:
                        hit = result.results["target_hit"]
                        deviation = result.results["target_deviation"]
                        target_marker = {
                            "x": d, "y": result.results["target_y"],
                            "color": "#3fb984" if hit else "#e06c75",
                            "label": ("попадание" if hit else
                                      f"промах {fmt_num(abs(deviation), 'м')}")}
        if target_marker:
            markers.append(target_marker)
        self.chart.set_series(series, auto_fit=auto_fit)
        self.chart.set_markers(markers)
        self._update_cursor()

    def _update_analysis_charts(self):
        """Обновляет все 12 графиков на 2-й вкладке."""
        self.analysis_panel.update_data(self.runs_panel.records, self.runs_panel.active())

    # ─── Проигрывание полёта ─────────────────────────────────────────

    def toggle_play_shortcut(self):
        self.toggle_play(not self._play_timer.isActive())

    def toggle_play(self, want_play: bool):
        record = self.runs_panel.active()
        if not record:
            return
        if want_play == self._play_timer.isActive():
            return
        if want_play and self._play_time >= record.result.flight_time:
            self._play_time = 0.0
        self.playback_bar.set_playing(want_play)
        if want_play:
            self._play_timer.start()
        else:
            self._play_timer.stop()
            # При паузе обновляем мгновенную подстановку в подробных формулах
            idx = record.result.time_index(self._play_time)
            self._refresh_formula_views(t_index=idx)

    def stop_playback(self):
        self._play_timer.stop()
        self.playback_bar.set_playing(False)
        self.seek(0.0)

    def step_playback(self, delta: float = None, back: bool = False):
        record = self.runs_panel.active()
        if not record:
            return
        if delta is None:
            delta = self.playback_bar.step_time()
        if back:
            delta = -delta
        self.seek(self._play_time + delta)

    def seek(self, time: float):
        record = self.runs_panel.active()
        if not record:
            return
        self._play_time = min(max(time, 0.0), record.result.flight_time)
        self.playback_bar.set_time(self._play_time, record.result.flight_time)
        self._update_cursor()
        if not self._play_timer.isActive():
            idx = record.result.time_index(self._play_time)
            self._refresh_formula_views(t_index=idx)

    def set_playback_speed(self, speed: float):
        self._play_speed = speed

    def _tick(self):
        record = self.runs_panel.active()
        if not record:
            self._play_timer.stop()
            self.playback_bar.set_playing(False)
            return
        self._play_time += 0.016 * self._play_speed
        if self._play_time >= record.result.flight_time:
            self._play_time = record.result.flight_time
            self.toggle_play(False)
        self.playback_bar.set_time(self._play_time, record.result.flight_time)
        self._update_cursor()

    def _update_cursor(self):
        """Снаряд на траектории + исправленные векторы скорости/ускорения + телеметрия."""
        record = self.runs_panel.active()
        if not record:
            self.chart.set_cursor(None)
            self.chart.set_vectors([])
            return
        result = record.result
        index = result.time_index(self._play_time)
        x, y = result.x[index], result.y[index]
        self.chart.set_cursor({"x": x, "y": y, "color": record.color})
        vectors = []
        if self.cb_show_vectors.isChecked() and index < len(result.vx):
            vx, vy = result.vx[index], result.vy[index]
            speed = hypot(vx, vy)
            v_ref = max(result.results.get("max_speed", 0.0), result.config.speed, 1.0)
            cfg = result.config
            vectors.append({
                "x": x, "y": y, "dx": vx, "dy": vy,
                "ref_mag": v_ref, "base_px": 92.0, "min_px": 20.0, "max_px": 115.0,
                "world_space": True,
                "color": "#3fb984", "label": f"v {fmt_num(speed, 'м/с')}",
            })
            if cfg.gravity > 0:
                vectors.append({
                    "x": x, "y": y, "dx": 0.0, "dy": -cfg.gravity,
                    "ref_mag": 9.81, "base_px": 56.0, "min_px": 26.0, "max_px": 92.0,
                    "world_space": True,
                    "color": "#d19a66", "label": f"g {fmt_num(cfg.gravity, 'м/с²')}",
                })
        self.chart.set_vectors(vectors)
        self.results_panel.set_telemetry(index, result)

    # ─── Таблица данных и экспорт ────────────────────────────────────

    def fill_data_table(self, result):
        stride = max(1, len(result.t) // MAX_TABLE_ROWS)
        self.table_data.setRowCount(0)
        rows = list(range(0, len(result.t), stride))
        if result.t and rows[-1] != len(result.t) - 1:
            rows.append(len(result.t) - 1)
        dt_real = getattr(result, "dt", 0) or (result.t[1] - result.t[0] if len(result.t) > 1 else 0)
        total_str = f"{len(result.t):,}".replace(",", " ")
        self.label_points.setText(
            f"{total_str} точек, показана каждая {stride}-я (Δt = {dt_real:g} с)")
        self.table_data.setRowCount(len(rows))
        for row, i in enumerate(rows):
            values = (result.t[i], result.x[i], result.y[i], result.vx[i], result.vy[i],
                      hypot(result.vx[i], result.vy[i]), hypot(result.ax[i], result.ay[i]))
            for column, value in enumerate(values):
                self.table_data.setItem(row, column,
                                        _table_item(fmt_num(value), mono=True, align_right=True))

    def export_csv(self, path: str) -> bool:
        record = self.runs_panel.active()
        if not record:
            QMessageBox.information(self, "Экспорт CSV", "Сначала запустите симуляцию.")
            return False
        result = record.result
        with open(path, "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file, delimiter=";")
            writer.writerow(["t, с", "x, м", "y, м", "vx, м/с", "vy, м/с", "|v|, м/с", "|a|, м/с²"])
            for i in range(len(result.t)):
                writer.writerow([f"{result.t[i]:.6f}", f"{result.x[i]:.4f}", f"{result.y[i]:.4f}",
                                 f"{result.vx[i]:.4f}", f"{result.vy[i]:.4f}",
                                 f"{hypot(result.vx[i], result.vy[i]):.4f}",
                                 f"{hypot(result.ax[i], result.ay[i]):.4f}"])
        return True

    def export_png(self):
        """PNG активной вкладки: график траектории или графики анализа."""
        idx = self.tabs_main.currentIndex()
        if idx == 0:
            widget = self.chart
        elif idx == 1:
            widget = self.analysis_panel.export_widget()
        else:
            widget = self.tabs_main.currentWidget()
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт графика в PNG",
                                              "kinemasim_chart.png", "PNG (*.png)")
        if path:
            if not path.endswith(".png"):
                path += ".png"
            widget.grab().save(path)
            self.statusBar().showMessage(f"График сохранён: {path}")

    # ─── Опции графика и наведение ───────────────────────────────────

    def _on_equal_scale_toggled(self, *_):
        self.chart.equal_scale = self.cb_equal_scale.isChecked()
        self.chart.fit_all()

    def _on_grid_toggled(self, *_):
        show = self.cb_show_grid.isChecked()
        self.chart.show_grid = show
        self.chart.update()
        self.analysis_panel.set_show_grid(show)

    def _on_vectors_toggled(self, *_):
        self._update_cursor()

    def _reset_views(self):
        self.chart.fit_all()
        self.analysis_panel.reset_views()

    def _on_chart_hover(self, info):
        if info and "index" in info:
            t_str = f"t = {info['t']:.3f} с, " if info.get("t") is not None else ""
            self.statusBar().showMessage(
                f"{info['name']}  |  {t_str}x = {info['x']:.2f} м, y = {info['y']:.2f} м")
        elif info and info.get("world"):
            wx, wy = info["world"]
            self.statusBar().showMessage(f"x = {fmt_num(wx, 'м')}, y = {fmt_num(wy, 'м')}")
