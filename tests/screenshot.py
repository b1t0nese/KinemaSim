"""Offscreen-генератор скриншотов всех вкладок для документации (doc/screenshots/).
Запуск:
    QT_QPA_PLATFORM=offscreen env/bin/python tests/screenshot.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

OUT_DIR = os.path.join(os.path.dirname(__file__), "..", "doc", "screenshots")
os.makedirs(OUT_DIR, exist_ok=True)


def main():
    app = QApplication(sys.argv)
    from ui_loader import load_stylesheet
    app.setStyleSheet(load_stylesheet())

    from interface_module.window import MainWindowUI
    from physics.config import TargetObject
    from physics.engine import simulate

    window = MainWindowUI()
    window.resize(1480, 900)
    window.show()

    for _ in range(10):
        app.processEvents()

    sp = window.settings_panel

    # Запуск 1: классический бросок без мишеней
    sp.combo_preset.setCurrentText("Камень (бросок рукой)")
    sp.spin_speed.setValue(26.0)
    sp.spin_angle.setValue(42.0)
    sp.spin_ground_slope.setValue(8.0)
    sp.cb_bounces.setChecked(True)
    sp.spin_restitution.setValue(0.6)
    res_plain = simulate(sp.collect_config())
    window.add_run(res_plain, "Бросок на склон 8°")

    # Запуск 2: та же сцена с двумя интерактивными мишенями (щит + круг) и рикошетами
    sp.combo_preset.setCurrentText("Футбольный мяч")
    sp.spin_speed.setValue(28.0)
    sp.spin_angle.setValue(24.0)
    sp.spin_height.setValue(2.0)
    sp.spin_start_x.setValue(1.5)
    sp.spin_ground_slope.setValue(8.0)
    sp.cb_bounces.setChecked(True)
    sp.spin_restitution.setValue(0.65)
    sp.set_targets([
        TargetObject(id=1, x=19.0, y=9.0, width=1.4, height=5.0, angle=-18.0,
                     shape="rect", restitution=0.85),
        TargetObject(id=2, x=10.5, y=13.0, width=3.0, height=3.0,
                     shape="circle", restitution=0.9),
    ])
    window._sync_interactive_scene(auto_fit=False)
    res_ricochet = simulate(sp.collect_config())
    window.add_run(res_ricochet, "Рикошет + уклон 8°")

    window.toggle_play(False)
    window.seek(0.45)
    window.chart.selected_target_id = 1
    for _ in range(10):
        app.processEvents()

    window.grab().save(os.path.join(OUT_DIR, "sim_tab.png"))

    window.tabs_main.setCurrentIndex(1)
    for _ in range(10):
        app.processEvents()
    window.grab().save(os.path.join(OUT_DIR, "analysis_tab.png"))

    window.analysis_panel.open_expanded("vxy")
    for _ in range(10):
        app.processEvents()
    window.grab().save(os.path.join(OUT_DIR, "expanded_tab.png"))
    window.analysis_panel.close_expanded()

    window.tabs_main.setCurrentIndex(2)
    for _ in range(10):
        app.processEvents()
    window.grab().save(os.path.join(OUT_DIR, "data_tab.png"))

    window.tabs_main.setCurrentIndex(3)
    for _ in range(10):
        app.processEvents()
    window.grab().save(os.path.join(OUT_DIR, "formulas_tab.png"))

    print("Скриншоты сохранены в", os.path.abspath(OUT_DIR))
    window.close()
    app.quit()


if __name__ == "__main__":
    main()
