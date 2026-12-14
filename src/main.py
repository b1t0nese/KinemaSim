"""KinemaSim — симулятор и визуализация кинематики: от брошенного камня
до выстрела снайперской винтовки. PySide6 + .ui файлы, вся физика в physics/."""

import argparse
import json
import sys
import time

from PySide6.QtCore import QObject, QThread, QMetaObject, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from interface_module.window import MainWindowUI
from physics.config import SimulationConfig
from physics.engine import simulate
from ui_loader import load_stylesheet

APP_NAME = "KinemaSim"
APP_VERSION = "1.1.0"
CONFIG_EXTENSION = ".kinemasim.json"


class SimulationWorker(QObject):
    """Симуляция в фоне: чистый Python занял бы главный поток и заморозил окно.
    Живёт в собственном потоке всю сессию, запуски приходят через invokeMethod."""
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.config: SimulationConfig | None = None
        self.started_at = 0.0

    @Slot()
    def run(self):
        try:
            result = simulate(self.config)
            self.finished.emit(result)
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")


class App(QObject):
    """Оркестрация: окно + действия с файлами, сама симуляция — по сигналу окна.

    Наследуется от QObject, чтобы сигналы воркера приходили в главный поток
    (AutoConnection), а не исполнялись внутри потока расчёта."""

    def __init__(self, config_path: str | None=None):
        super().__init__()
        self.appApplication: QApplication | None = None
        self.windowUI: MainWindowUI | None = None
        self.run_counter = 0

        self.sim_worker = SimulationWorker()
        self.sim_thread = QThread()
        self.sim_worker.moveToThread(self.sim_thread)
        self.sim_worker.finished.connect(self.on_simulation_finished)
        self.sim_worker.failed.connect(self.on_simulation_failed)
        self.sim_thread.start()
        self._sim_busy = False
        self._pending_preset_name = ""

        self.windowUI = MainWindowUI()
        self.init_window()
        if config_path:
            self.load_config(config_path)

    def init_window(self):
        w = self.windowUI
        w.simulation_requested.connect(self.run_simulation)
        w.settings_panel.save_config_requested.connect(lambda: self.save_config())
        w.settings_panel.load_config_requested.connect(lambda: self.load_config())
        w.action_save_config.triggered.connect(lambda: self.save_config())
        w.action_load_config.triggered.connect(lambda: self.load_config())
        w.action_reset_view.triggered.connect(w._reset_views)
        w.action_export_png.triggered.connect(w.export_png)
        w.action_about.triggered.connect(self.show_about)
        w.btn_export_csv.clicked.connect(self.export_csv)
        w.closeEvent = self.close_application

    def start(self, qapp: QApplication):
        self.appApplication = qapp
        qapp.setStyleSheet(load_stylesheet())
        self.windowUI.show()
        exit_code = qapp.exec()
        sys.exit(exit_code)

    # ─── Симуляция ───────────────────────────────────────────────────

    def run_simulation(self):
        """Собирает настройки из окна и запускает расчёт в фоновом потоке."""
        if self._sim_busy:
            return
        try:
            config = self.windowUI.settings_panel.collect_config()
        except ValueError as e:
            QMessageBox.warning(self.windowUI, "Некорректные параметры", str(e))
            return
        self._sim_busy = True
        self._pending_preset_name = self.windowUI.settings_panel.combo_preset.currentText()
        self.sim_worker.config = config
        self.sim_worker.started_at = time.perf_counter()
        self.windowUI.settings_panel.btn_run.setEnabled(False)
        self.windowUI.statusBar().showMessage("Выполняется расчёт…")
        QMetaObject.invokeMethod(self.sim_worker, "run", Qt.ConnectionType.QueuedConnection)

    def on_simulation_finished(self, result):
        self._sim_busy = False
        self.windowUI.settings_panel.btn_run.setEnabled(True)

        elapsed_ms = (time.perf_counter() - self.sim_worker.started_at) * 1000
        self.run_counter += 1
        preset_name = self._pending_preset_name or self.windowUI.settings_panel.combo_preset.currentText()
        if preset_name == "— вручную —":
            name = f"Запуск {self.run_counter}"
        else:
            name = f"{preset_name} #{self.run_counter}"
        self.windowUI.add_run(result, name)

        r = result.results
        steps_str = f"{len(result.t):,}".replace(",", " ")
        self.windowUI.statusBar().showMessage(
            f"{result.status}: {steps_str} шагов за {elapsed_ms:.0f} мс — "
            f"дальность {r['range']:.1f} м, высота {r['max_height']:.1f} м, "
            f"время {r['flight_time']:.2f} с")

    def on_simulation_failed(self, message: str):
        self._sim_busy = False
        self.windowUI.settings_panel.btn_run.setEnabled(True)
        self.windowUI.statusBar().showMessage(f"Ошибка симуляции: {message}")
        QMessageBox.warning(self.windowUI, "Ошибка симуляции", message)

    def close_application(self, event):
        if self._sim_busy:
            self.windowUI.statusBar().showMessage("Завершение расчёта перед выходом…")
            deadline = time.time() + 30
            while self._sim_busy and time.time() < deadline:
                QApplication.processEvents()
                time.sleep(0.05)
        self.sim_thread.quit()
        self.sim_thread.wait(5000)
        self.sim_thread.deleteLater()
        self.sim_worker.deleteLater()
        event.accept()

    # ─── Файлы: настройки и экспорт ──────────────────────────────────

    def save_config(self, path: str | None=None):
        if not path:
            path, _ = QFileDialog.getSaveFileName(
                self.windowUI, "Сохранить настройки", f"settings{CONFIG_EXTENSION}",
                f"KinemaSim settings (*{CONFIG_EXTENSION})")
        if not path:
            return
        if not path.endswith(CONFIG_EXTENSION):
            path += CONFIG_EXTENSION
        try:
            config = self.windowUI.settings_panel.collect_config().to_dict()
            with open(path, "w", encoding="utf-8") as f:
                json.dump(config, f, ensure_ascii=False, indent=2)
        except Exception as e:
            QMessageBox.warning(self.windowUI, "Ошибка сохранения",
                                f"Не удалось сохранить настройки:\n{e}")
            return
        self.windowUI.statusBar().showMessage(f"Настройки сохранены: {path}")

    def load_config(self, path: str | None=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self.windowUI, "Загрузить настройки", "",
                f"KinemaSim settings (*{CONFIG_EXTENSION});;JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                config = SimulationConfig.from_dict(json.load(f))
        except Exception as e:
            QMessageBox.warning(self.windowUI, "Ошибка загрузки",
                                f"Не удалось загрузить настройки:\n{e}")
            return
        self.windowUI.settings_panel.apply_config(config)
        self.windowUI.statusBar().showMessage(f"Настройки загружены: {path}")

    def export_csv(self):
        if not self.windowUI.runs_panel.active():
            QMessageBox.information(self.windowUI, "Экспорт CSV", "Сначала запустите симуляцию.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self.windowUI, "Экспорт данных полёта в CSV",
            "kinemasim_data.csv", "CSV (*.csv)")
        if not path:
            return
        if not path.endswith(".csv"):
            path += ".csv"
        try:
            if self.windowUI.export_csv(path):
                self.windowUI.statusBar().showMessage(f"Данные сохранены: {path}")
        except Exception as e:
            QMessageBox.warning(self.windowUI, "Ошибка экспорта",
                                f"Не удалось сохранить CSV:\n{e}")

    def show_about(self):
        QMessageBox.about(
            self.windowUI, f"О {APP_NAME}",
            f"<h3>{APP_NAME} {APP_VERSION}</h3>"
            "<p>Симулятор и визуализация 2D-кинематики и внешней баллистики.</p>"
            "<p>Моделируются сила тяжести, квадратичное сопротивление воздуха "
            "с экспоненциальным падением плотности по высоте, ветер, эффект Магнуса, "
            "сила Архимеда, наклонная и рельефная поверхность земли, отскоки и рикошеты от мишеней. "
            "Включает живые формулы, пошаговые расчёты выстрелов и 12 графиков анализа.</p>"
            "<p style='color:#7d8594'>PySide6 · QPainter</p>")


def main():
    global app, application

    arg_parser = argparse.ArgumentParser(
        APP_NAME, description="Симулятор и визуализация 2D-кинематики.")
    arg_parser.add_argument("--config", nargs="?", default=None,
                            help="путь к JSON-файлу с настройками симуляции")
    arguments = arg_parser.parse_args()

    application = QApplication(sys.argv)
    app = App(config_path=arguments.config)
    app.start(application)


if __name__ == "__main__":
    main()
