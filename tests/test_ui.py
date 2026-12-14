"""Offscreen-тест GUI: проверяет пресеты, кнопки, перерисовку графиков,
переключение опций без сброса зума, очистку истории, сохранение/загрузку и CSV.
Запуск:
    QT_QPA_PLATFORM=offscreen env/bin/python tests/test_ui.py"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from interface_module.chart import format_tick
from main import App
from physics.engine import simulate
from ui_loader import load_stylesheet


def main():
    qapp = QApplication(sys.argv)
    qapp.setStyleSheet(load_stylesheet())
    app = App()
    w = app.windowUI
    sp = w.settings_panel
    w.show()
    for _ in range(5):
        qapp.processEvents()

    # 1. Начальное состояние зависимых полей и геометрия левой панели (без переполнения по ширине)
    assert sp.cb_auto_dt.isChecked() and not sp.spin_dt.isEnabled(), "spin_dt должен быть отключён при авто-Δt"
    assert not sp.cb_bounces.isChecked() and not sp.spin_restitution.isEnabled()
    assert not sp.cb_target.isChecked() and not sp.spin_target_distance.isEnabled()

    vp_w = sp.settings_scroll.viewport().width()
    hbar_max = sp.settings_scroll.horizontalScrollBar().maximum()
    assert hbar_max == 0, f"Боковая панель прокручивается по горизонтали (max={hbar_max})"
    for widget in (sp.combo_preset, sp.combo_environment, sp.combo_integrator,
                   sp.combo_ground_type, *sp._all_spins()):
        right_x = widget.mapTo(sp.settings_scroll.viewport(), widget.rect().topRight()).x()
        assert right_x <= vp_w, f"{widget.objectName()} выходит за правый край ({right_x} > {vp_w})"

    # 1б. Отрицательные подписи осей не содержат двойной минус
    for val, step in ((-1000.0, 500.0), (-500.0, 250.0), (-12.5, 0.5), (-12345.0, 1000.0)):
        tick = format_tick(val, step)
        assert not tick.startswith("--") and not tick.startswith("−-"), f"Испорченная подпись: {tick!r}"

    # 2. Кнопки сохранения/загрузки настроек подключены
    assert sp.btn_save_config.receivers("2clicked()") > 0, "btn_save_config не подключена"
    assert sp.btn_load_config.receivers("2clicked()") > 0, "btn_load_config не подключена"

    # 3. Пресеты корректно обновляют Cd, use_magnus, mass и не оставляют залипший max_time
    sp.combo_preset.setCurrentText("Камень (бросок рукой)")
    cfg_stone = sp.collect_config()
    assert abs(cfg_stone.drag_coefficient - 0.47) < 1e-6, cfg_stone.drag_coefficient
    assert cfg_stone.use_magnus is False
    assert sp.combo_preset.currentText() == "Камень (бросок рукой)"

    sp.combo_preset.setCurrentText("Шар airsoft (6 мм)")
    cfg_airsoft = sp.collect_config()
    assert abs(cfg_airsoft.mass - 0.00025) < 1e-7, cfg_airsoft.mass

    sp.combo_preset.setCurrentText("Автомат АК-74 (5,45×39)")
    assert sp.collect_config().max_time == 30.0
    sp.combo_preset.setCurrentText("Пушечное ядро")
    assert sp.collect_config().max_time == 120.0

    # 4. Выбор среды не сбрасывает пресет снаряда
    sp.combo_preset.setCurrentText("Футбольный мяч")
    sp.combo_environment.setCurrentText("Луна")
    assert sp.combo_preset.currentText() == "Футбольный мяч"
    assert sp.combo_environment.currentText() == "Луна"

    # 5. Фоновый запуск симуляции и статусбар с запятыми
    app.run_simulation()
    deadline = time.time() + 5
    while app._sim_busy and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert not app._sim_busy
    msg = w.statusBar().currentMessage()
    assert ", высота " in msg and ", время " in msg, f"Испорчен формат статусбара: {msg!r}"

    # 6. Перерисовка графика при seek()
    paint_count = [0]
    orig_paint = w.chart.paintEvent

    def counting_paint(ev):
        paint_count[0] += 1
        return orig_paint(ev)

    w.chart.paintEvent = counting_paint
    w.toggle_play(False)
    qapp.processEvents()
    before = paint_count[0]
    w.seek(0.5)
    qapp.processEvents()
    assert paint_count[0] > before, "ChartWidget не перерисовался после seek()"

    # 7. Переключение векторов и сетки работает сразу и не сбрасывает пользовательский зум
    w.chart.view = (10.0, 50.0, 0.0, 20.0)
    w.chart._user_view = True
    w.cb_show_vectors.setChecked(False)
    qapp.processEvents()
    assert len(w.chart.vectors) == 0, "Векторы не скрылись сразу"
    assert w.chart._user_view is True and w.chart.view == (10.0, 50.0, 0.0, 20.0)

    w.cb_show_grid.setChecked(False)
    qapp.processEvents()
    assert w.chart.show_grid is False
    assert w.chart._user_view is True and w.chart.view == (10.0, 50.0, 0.0, 20.0)

    # 8. График энергии различает кинетическую и потенциальную энергии
    e_series = w.analysis_charts["e"].series
    assert len(e_series) == 2
    assert e_series[0].get("dashed") is False and e_series[1].get("dashed") is True
    assert e_series[0]["name"] != e_series[1]["name"]

    # 9. Очистка истории сбрасывает таблицу данных, итоги и телеметрию
    w.runs_panel.clear()
    qapp.processEvents()
    assert w.table_data.rowCount() == 0
    assert w.results_panel.table_results.rowCount() == 1
    assert w.results_panel.val_x.text() == "—"
    assert not w._play_timer.isActive()

    # 10. Сохранение/загрузка JSON и экспорт CSV
    with tempfile.TemporaryDirectory() as td:
        cfg_path = os.path.join(td, "test.kinemasim.json")
        sp.combo_preset.setCurrentText("Камень (бросок рукой)")
        sp.combo_environment.setCurrentText("Земля (уровень моря)")
        app.save_config(cfg_path)
        app.load_config(cfg_path)
        loaded = sp.collect_config()
        assert abs(loaded.drag_coefficient - 0.47) < 1e-6

        res = simulate(loaded)
        w.add_run(res, "Камень")
        w.toggle_play(False)
        # Последняя точка полёта присутствует в таблице данных
        last_t = w.table_data.item(w.table_data.rowCount() - 1, 0).text()
        assert last_t != "0"

        csv_path = os.path.join(td, "out.csv")
        assert w.export_csv(csv_path) is True
        with open(csv_path, encoding="utf-8") as f:
            lines = f.readlines()
        assert len(lines) == len(res.t) + 1

    # 11. Панель формул над визуализатором меняется в зависимости от выбора выстрела в истории
    w.runs_panel.clear()
    sp.combo_preset.setCurrentText("Камень (бросок рукой)")
    res1 = simulate(sp.collect_config())
    w.add_run(res1, "Выстрел Камень")
    w.toggle_play(False)
    sp.combo_preset.setCurrentText("Автомат АК-74 (5,45×39)")
    res2 = simulate(sp.collect_config())
    w.add_run(res2, "Выстрел АК-74")
    w.toggle_play(False)
    qapp.processEvents()

    assert "Выстрел АК-74" in w.formula_strip.label_title.text()
    txt_ak = w.formula_strip.label_compact.text()
    # Выбираем первый запуск в истории — формулы сверху должны переключиться на него
    w.runs_panel._on_click(0, 1)
    qapp.processEvents()
    assert "Выстрел Камень" in w.formula_strip.label_title.text()
    txt_stone = w.formula_strip.label_compact.text()
    assert txt_stone != txt_ak, "Вычисления над визуализатором не обновились при выборе другого выстрела"

    # Раскрытие подробного расчёта
    assert not w.formula_strip.detail_scroll.isVisible()
    w.formula_strip.btn_expand.click()
    assert w.formula_strip.detail_scroll.isVisible()
    w.formula_strip.btn_expand.click()

    # 12. Векторы v и g используют физические координаты и world_space=True; g направлен строго вниз
    w.cb_show_vectors.setChecked(True)
    w.seek(0.2)
    qapp.processEvents()
    assert len(w.chart.vectors) == 2
    v_vec, g_vec = w.chart.vectors
    assert v_vec.get("world_space") is True and g_vec.get("world_space") is True
    assert g_vec["dx"] == 0.0 and g_vec["dy"] < 0.0 and g_vec["label"].startswith("g ")
    assert w.results_panel.val_a.text() != "—"
    assert w.results_panel.val_ax.text() != "—"
    assert w.results_panel.val_ay.text() != "—"
    assert w.results_panel.val_vangle.text() != "—"

    # 13. Неповторяющиеся цвета при удалении первого запуска и добавлении нового
    c_before = w.runs_panel.records[1].color
    w.runs_panel.table_runs.selectRow(0)
    w.runs_panel._delete_selected()
    w.add_run(res1, "Выстрел 3")
    w.toggle_play(False)
    assert w.runs_panel.records[-1].color != c_before, "Цвет нового запуска совпал с существующим"

    # 14. Интерактивные мишени: добавление, перетаскивание, изменение размера и удаление прямо на поле
    w.btn_add_rect_target.click()
    w.btn_add_circle_target.click()
    qapp.processEvents()
    assert len(sp.targets) == 2
    assert len(w.chart.targets) == 2
    assert w.btn_delete_target.isEnabled() and w.btn_clear_targets.isEnabled()

    # Перетаскивание первой мишени мышью по полю визуализатора
    t0 = w.chart.targets[0]
    t0_pos = w.chart._to_screen(t0.x, t0.y)
    t0_old_x = t0.x
    press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, t0_pos, t0_pos,
                        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    move_pt = QPointF(t0_pos.x() + 40.0, t0_pos.y() - 20.0)
    move = QMouseEvent(QMouseEvent.Type.MouseMove, move_pt, move_pt,
                       Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    rel = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, move_pt, move_pt,
                      Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    w.chart.mousePressEvent(press)
    w.chart.mouseMoveEvent(move)
    assert w.chart._drag_mode == "target_move"
    w.chart.mouseReleaseEvent(rel)
    assert sp.targets[0].x != t0_old_x, "Перетаскивание мишени не изменило её координату"

    # Изменение размера выделенной мишени через ручку
    sel_t = w.chart.targets[0]
    handles = w.chart._target_handles_screen(sel_t)
    h_pt = handles["tr"]
    old_w = sel_t.width
    w.chart.mousePressEvent(QMouseEvent(
        QMouseEvent.Type.MouseButtonPress, h_pt, h_pt,
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    h_move = QPointF(h_pt.x() + 25.0, h_pt.y() - 15.0)
    w.chart.mouseMoveEvent(QMouseEvent(
        QMouseEvent.Type.MouseMove, h_move, h_move,
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert w.chart._drag_mode == "target_resize"
    w.chart.mouseReleaseEvent(QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease, h_move, h_move,
        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert sp.targets[0].width != old_w, "Изменение размера мишени не сработало"

    # 15. Перетаскивание самого снаряда (x₀, h) и стрелки скорости (v₀, α) в поле визуализатора
    w.chart.fit_all()
    p0, p_tip = w.chart._launcher_screen_points()
    old_sx, old_h = sp.spin_start_x.value(), sp.spin_height.value()
    w.chart.mousePressEvent(QMouseEvent(
        QMouseEvent.Type.MouseButtonPress, p0, p0,
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    p0_new = QPointF(p0.x() + 35.0, p0.y() - 40.0)
    w.chart.mouseMoveEvent(QMouseEvent(
        QMouseEvent.Type.MouseMove, p0_new, p0_new,
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert w.chart._drag_mode == "projectile"
    w.chart.grab()  # проверка отрисовки HUD при зажатии снаряда
    w.chart.mouseReleaseEvent(QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease, p0_new, p0_new,
        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert sp.spin_start_x.value() != old_sx and sp.spin_height.value() > old_h

    _, p_tip2 = w.chart._launcher_screen_points()
    old_v, old_a = sp.spin_speed.value(), sp.spin_angle.value()
    w.chart.mousePressEvent(QMouseEvent(
        QMouseEvent.Type.MouseButtonPress, p_tip2, p_tip2,
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    tip_new = QPointF(p_tip2.x() + 30.0, p_tip2.y() - 25.0)
    w.chart.mouseMoveEvent(QMouseEvent(
        QMouseEvent.Type.MouseMove, tip_new, tip_new,
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert w.chart._drag_mode == "arrow"
    w.chart.grab()  # проверка отрисовки HUD и дуги угла при зажатии стрелки
    w.chart.mouseReleaseEvent(QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease, tip_new, tip_new,
        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert sp.spin_speed.value() != old_v or sp.spin_angle.value() != old_a

    # 16. Изменение поверхности земли (наклон, холмы, уступ)
    sp.spin_ground_slope.setValue(15.0)
    assert abs(sp.collect_config().ground_slope_deg - 15.0) < 1e-6
    sp.combo_ground_type.setCurrentIndex(1)  # Холмы
    assert sp.spin_ground_amplitude.isEnabled() and sp.spin_ground_wavelength.isEnabled()
    w.chart.grab()

    # 17. Вторая страница: 12 графиков и клик для расширенного просмотра
    assert len(w.analysis_charts) == 12
    w.tabs_main.setCurrentIndex(1)
    qapp.processEvents()
    assert not w.analysis_panel.is_expanded()
    w.analysis_charts["vxy"].clicked.emit()
    qapp.processEvents()
    assert w.analysis_panel.is_expanded() and w.analysis_panel.current_expanded_key() == "vxy"
    w.analysis_panel.btn_next.click()
    assert w.analysis_panel.current_expanded_key() == "a"
    w.analysis_panel.btn_back.click()
    assert not w.analysis_panel.is_expanded()

    # 18. Вкладка «Формулы» содержит актуальный справочник и данные выстрела
    w.tabs_main.setCurrentIndex(3)
    qapp.processEvents()
    assert "2-й закон Ньютона" in w.theory_panel.plain_text()
    assert "Выстрел" in w.theory_panel.live_title.text()

    w.close()
    qapp.processEvents()
    print("Все проверки GUI пройдены.")


if __name__ == "__main__":
    main()
