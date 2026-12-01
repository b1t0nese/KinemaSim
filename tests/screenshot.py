"""Offscreen-проверка интерфейса: запускает приложение, делает пару симуляций
и сохраняет скриншоты вкладок в doc/screenshots/. Запуск:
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
    from physics.engine import simulate

    window = MainWindowUI()
    window.resize(1480, 900)
    window.show()

    for _ in range(10):
        app.processEvents()

    def launch(preset_name):
        sp = window.settings_panel
        sp.combo_preset.setCurrentText(preset_name)
        result = simulate(sp.collect_config())
        window.add_run(result, preset_name)
        for _ in range(20):
            app.processEvents()

    launch("Футбольный мяч")
    launch("Автомат АК-74 (5,45×39)")
    window.toggle_play(False)
    window.seek(0.8)
    for _ in range(5):
        app.processEvents()

    window.grab().save(os.path.join(OUT_DIR, "sim_tab.png"))

    window.tabs_main.setCurrentIndex(1)
    for _ in range(10):
        app.processEvents()
    window.grab().save(os.path.join(OUT_DIR, "analysis_tab.png"))

    window.tabs_main.setCurrentIndex(2)
    for _ in range(10):
        app.processEvents()
    window.grab().save(os.path.join(OUT_DIR, "data_tab.png"))

    print("Скриншоты сохранены в", os.path.abspath(OUT_DIR))
    window.close()
    app.quit()


if __name__ == "__main__":
    main()
