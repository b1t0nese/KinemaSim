"""Виджеты формул и расчётов:
- FormulaStripWidget: компактная панель вычислений над визуализатором,
  динамически меняющаяся в зависимости от выбранного выстрела в истории.
- TheoryPanel: структурированная вкладка «Формулы» на нативных карточках Qt:
  сверху — живая подстановка (сетка 2×2), далее чёткий разделитель с отступом,
  снизу — справочник физических формул в сетке 2×3 с акцентными блоками уравнений."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from physics.config import SimulationConfig
from physics.engine import SimulationResult
from physics.formulas import shot_calculations, shot_structured_data


class FormulaStripWidget(QFrame):
    """Панель вычислений непосредственно над визуализатором.

    Показывает уравнения и подставленные числа именно для выбранного
    в истории запуска (или предпросмотра текущих настроек)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("FormulaStrip")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._expanded = False
        self._plain_text = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 6, 10, 6)
        root.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)

        self.label_dot = QLabel("●")
        self.label_dot.setStyleSheet("color: #4c8bf5; font-size: 11px;")
        header.addWidget(self.label_dot)

        self.label_title = QLabel("Расчёт выстрела")
        self.label_title.setStyleSheet("color: #eef1f6; font-weight: 600; font-size: 12px;")
        header.addWidget(self.label_title)

        self.label_tags = QLabel("")
        self.label_tags.setTextFormat(Qt.TextFormat.RichText)
        self.label_tags.setProperty("class", "dim")
        self.label_tags.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.label_tags, 1)

        self.btn_copy = QPushButton("Копировать")
        self.btn_copy.setProperty("secondary", True)
        self.btn_copy.setToolTip("Скопировать расчёт этого выстрела в буфер обмена для отчёта")
        self.btn_copy.setFixedHeight(22)
        self.btn_copy.clicked.connect(self._copy_to_clipboard)
        header.addWidget(self.btn_copy)

        self.btn_expand = QPushButton("Подробнее ▾")
        self.btn_expand.setProperty("secondary", True)
        self.btn_expand.setToolTip("Показать подробный пошаговый вывод формул и подстановку чисел")
        self.btn_expand.setFixedHeight(22)
        self.btn_expand.clicked.connect(self._toggle_expand)
        header.addWidget(self.btn_expand)

        root.addLayout(header)

        self.label_compact = QLabel("")
        self.label_compact.setTextFormat(Qt.TextFormat.RichText)
        self.label_compact.setWordWrap(True)
        self.label_compact.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label_compact.setStyleSheet(
            "font-family: 'SF Mono', 'Menlo', 'JetBrains Mono', 'Consolas', monospace;"
        )
        root.addWidget(self.label_compact)

        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setMaximumHeight(195)
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.detail_scroll.setVisible(False)

        self.label_detail = QLabel("")
        self.label_detail.setTextFormat(Qt.TextFormat.RichText)
        self.label_detail.setWordWrap(True)
        self.label_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label_detail.setStyleSheet(
            "background: #131519; border: 1px solid #242832; border-radius: 4px; "
            "padding: 7px 10px; font-family: 'SF Mono', 'Menlo', 'JetBrains Mono', 'Consolas', monospace;"
        )
        self.detail_scroll.setWidget(self.label_detail)
        root.addWidget(self.detail_scroll)

    def update_calculation(self, config: SimulationConfig,
                           result: SimulationResult | None = None,
                           run_name: str | None = None,
                           color: str = "#4c8bf5",
                           t_index: int | None = None):
        data = shot_calculations(config, result=result, run_name=run_name,
                                 color=color, t_index=t_index)
        self.label_dot.setText("●" if result is not None else "◌")
        self.label_dot.setStyleSheet(f"color: {data['color']}; font-size: 11px;")
        self.label_title.setText(data["title"])
        self.label_tags.setText(" · ".join(data["tags"]))
        self.label_compact.setText(data["compact_html"])
        self.label_detail.setText(data["detail_html"])
        self._plain_text = data["plain_text"]

    def _toggle_expand(self):
        self._expanded = not self._expanded
        self.detail_scroll.setVisible(self._expanded)
        self.btn_expand.setText("Свернуть ▴" if self._expanded else "Подробнее ▾")

    def _copy_to_clipboard(self):
        if not self._plain_text:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._plain_text)
        self.btn_copy.setText("Скопировано ✓")
        QTimer.singleShot(1400, lambda: self.btn_copy.setText("Копировать"))


# ─── Вспомогательные карточки для вкладки «Формулы» ──────────────────

def _make_subcard(title: str) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("LiveSubCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(12, 9, 12, 10)
    lay.setSpacing(6)
    lbl = QLabel(title)
    lbl.setProperty("class", "subcard_title")
    lay.addWidget(lbl)
    rows_host = QVBoxLayout()
    rows_host.setContentsMargins(0, 0, 0, 0)
    rows_host.setSpacing(4)
    lay.addLayout(rows_host)
    lay.addStretch(1)
    return card, rows_host


def _populate_kv_rows(layout: QVBoxLayout, rows: list[tuple[str, str]],
                      highlight_row: tuple[str, str] | None = None):
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            sub = item.layout()
            while sub.count():
                sw = sub.takeAt(0).widget()
                if sw is not None:
                    sw.hide()
                    sw.setParent(None)
                    sw.deleteLater()

    for key, val in rows:
        row = QHBoxLayout()
        row.setContentsMargins(0, 1, 0, 1)
        row.setSpacing(10)
        k_lbl = QLabel(key)
        k_lbl.setTextFormat(Qt.TextFormat.RichText)
        k_lbl.setProperty("class", "dim")
        k_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v_lbl = QLabel(val)
        v_lbl.setTextFormat(Qt.TextFormat.RichText)
        v_lbl.setProperty("class", "value")
        v_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        v_lbl.setWordWrap(True)
        v_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(k_lbl, 0)
        row.addWidget(v_lbl, 1)
        layout.addLayout(row)

    if highlight_row is not None:
        sep = QWidget()
        sep.setObjectName("SectionDividerLine")
        sep.setFixedHeight(1)
        layout.addSpacing(3)
        layout.addWidget(sep)
        layout.addSpacing(3)
        hk, hv = highlight_row
        h_title = QLabel(hk)
        h_title.setTextFormat(Qt.TextFormat.RichText)
        h_title.setStyleSheet("color: #58a6ff; font-size: 11px; font-weight: 600;")
        h_val = QLabel(hv)
        h_val.setTextFormat(Qt.TextFormat.RichText)
        h_val.setProperty("class", "value")
        h_val.setWordWrap(True)
        h_val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(h_title)
        layout.addWidget(h_val)


def _make_theory_card(title: str, equations_html: str, description: str) -> tuple[QFrame, QLabel]:
    card = QFrame()
    card.setObjectName("TheoryCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(14, 12, 14, 12)
    lay.setSpacing(9)

    hdr = QHBoxLayout()
    hdr.setContentsMargins(0, 0, 0, 0)
    hdr.setSpacing(8)
    t_lbl = QLabel(title)
    t_lbl.setProperty("class", "card_title")
    t_lbl.setWordWrap(True)
    hdr.addWidget(t_lbl, 1)

    badge = QLabel("Активно")
    badge.setProperty("class", "badge_on")
    badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    hdr.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
    lay.addLayout(hdr)

    eq_box = QFrame()
    eq_box.setObjectName("FormulaBox")
    eq_lay = QVBoxLayout(eq_box)
    eq_lay.setContentsMargins(12, 9, 12, 9)
    eq_lbl = QLabel(equations_html)
    eq_lbl.setProperty("class", "formula_code")
    eq_lbl.setTextFormat(Qt.TextFormat.RichText)
    eq_lbl.setWordWrap(True)
    eq_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    eq_lay.addWidget(eq_lbl)
    lay.addWidget(eq_box)

    desc_lbl = QLabel(description)
    desc_lbl.setProperty("class", "dim")
    desc_lbl.setWordWrap(True)
    desc_lbl.setStyleSheet("color: #9ba5b7; font-size: 11.5px; line-height: 1.4;")
    lay.addWidget(desc_lbl)
    lay.addStretch(1)
    return card, badge


def _set_badge(badge: QLabel, active: bool, text_on: str, text_off: str = "Отключено"):
    badge.setText(text_on if active else text_off)
    badge.setProperty("class", "badge_on" if active else "badge_off")
    badge.style().unpolish(badge)
    badge.style().polish(badge)


class TheoryPanel(QWidget):
    """Вкладка «Формулы»:
    1) Карточка «Живая подстановка» (сетка 2×2 с аккуратными парами «величина — значение»);
    2) Горизонтальная линия-разделитель с отступом;
    3) Справочник физических формул в аккуратной сетке карточек 2×3."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._plain_text = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        # Верхняя строка действий
        top = QHBoxLayout()
        top.setSpacing(8)
        self.label_info = QLabel(
            "Живой расчёт выбранного выстрела и справочник используемых физических законов")
        self.label_info.setProperty("class", "dim")
        top.addWidget(self.label_info, 1)

        self.btn_copy_report = QPushButton("Копировать расчёт для отчёта")
        self.btn_copy_report.setProperty("secondary", True)
        self.btn_copy_report.clicked.connect(self._copy_report)
        top.addWidget(self.btn_copy_report)
        root.addLayout(top)

        # Прокручиваемая область с карточками
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setContentsMargins(0, 2, 6, 14)
        self._content_layout.setSpacing(0)

        # ─── БЛОК 1: ЖИВАЯ ПОДСТАНОВКА ДЛЯ ВЫБРАННОГО ВЫСТРЕЛА ───────
        self.live_card = QFrame()
        self.live_card.setObjectName("LiveCalcCard")
        live_lay = QVBoxLayout(self.live_card)
        live_lay.setContentsMargins(16, 13, 16, 15)
        live_lay.setSpacing(11)

        live_hdr = QHBoxLayout()
        live_hdr.setSpacing(8)
        self.live_dot = QLabel("●")
        self.live_dot.setStyleSheet("color: #4c8bf5; font-size: 13px;")
        live_hdr.addWidget(self.live_dot)

        self.live_title = QLabel("Живая подстановка")
        self.live_title.setStyleSheet("color: #f0f3f9; font-size: 14px; font-weight: 700;")
        live_hdr.addWidget(self.live_title)
        live_hdr.addStretch(1)

        self._tags_row = QHBoxLayout()
        self._tags_row.setSpacing(6)
        live_hdr.addLayout(self._tags_row)
        live_lay.addLayout(live_hdr)

        # Сетка 2×2 из структурированных подкарточек
        live_grid = QGridLayout()
        live_grid.setSpacing(10)
        live_grid.setColumnStretch(0, 1)
        live_grid.setColumnStretch(1, 1)

        c1, self._rows_params = _make_subcard("1. СНАРЯД И СРЕДА")
        c2, self._rows_launch = _make_subcard("2. НАЧАЛЬНЫЕ УСЛОВИЯ И РЕЛЬЕФ")
        c3, self._rows_forces = _make_subcard("3. СИЛЫ И УСКОРЕНИЯ")
        c4, self._rows_results = _make_subcard("4. ИНТЕГРИРОВАНИЕ И ИТОГИ")
        live_grid.addWidget(c1, 0, 0)
        live_grid.addWidget(c2, 0, 1)
        live_grid.addWidget(c3, 1, 0)
        live_grid.addWidget(c4, 1, 1)
        live_lay.addLayout(live_grid)

        self._content_layout.addWidget(self.live_card)

        # ─── ЧЁТКИЙ РАЗДЕЛИТЕЛЬ С ОТСТУПАМИ ──────────────────────────
        self._content_layout.addSpacing(20)
        divider = QWidget()
        divider.setObjectName("SectionDividerLine")
        divider.setFixedHeight(1)
        self._content_layout.addWidget(divider)
        self._content_layout.addSpacing(16)

        ref_header = QHBoxLayout()
        ref_header.setContentsMargins(2, 0, 2, 0)
        ref_title = QLabel("СПРАВОЧНИК ФИЗИЧЕСКИХ ФОРМУЛ")
        ref_title.setProperty("class", "section_heading")
        ref_header.addWidget(ref_title)
        ref_header.addStretch(1)
        ref_hint = QLabel("Зелёным выделены модели, активные в выбранном выстреле")
        ref_hint.setProperty("class", "dim")
        ref_header.addWidget(ref_hint)
        self._content_layout.addLayout(ref_header)
        self._content_layout.addSpacing(10)

        # ─── БЛОК 2: СПРАВОЧНИК В АККУРАТНОЙ СЕТКЕ 2×3 ───────────────
        ref_grid = QGridLayout()
        ref_grid.setSpacing(12)
        ref_grid.setColumnStretch(0, 1)
        ref_grid.setColumnStretch(1, 1)

        card_newton, self.badge_newton = _make_theory_card(
            "1. Уравнение движения (2-й закон Ньютона)",
            "<div style='line-height:1.65'>"
            "m · <b>a</b> = <b>F</b><sub>тяж</sub> + <b>F</b><sub>сопр</sub> + <b>F</b><sub>Магн</sub> + <b>F</b><sub>Арх</sub><br>"
            "dx/dt = v<sub>x</sub>, &nbsp; dy/dt = v<sub>y</sub><br>"
            "dv<sub>x</sub>/dt = F<sub>x</sub> / m, &nbsp; dv<sub>y</sub>/dt = F<sub>y</sub> / m"
            "</div>",
            "На каждом шаге вычисляется равнодействующая всех включённых сил и делится на массу m, "
            "после чего система дифференциальных уравнений численно интегрируется с шагом Δt.",
        )

        card_vacuum, self.badge_vacuum = _make_theory_card(
            "2. Начальные условия и аналитика в вакууме",
            "<div style='line-height:1.65'>"
            "v<sub>0x</sub> = v<sub>0</sub>·cos α, &nbsp; v<sub>0y</sub> = v<sub>0</sub>·sin α, &nbsp; y<sub>0</sub> = y<sub>з</sub>(x<sub>0</sub>) + h<br>"
            "t<sub>вак</sub> = [ v<sub>eff</sub> + √(v<sub>eff</sub><sup>2</sup> + 2gh) ] / g, &nbsp; v<sub>eff</sub> = v<sub>0y</sub> − v<sub>0x</sub>·tg θ<br>"
            "L<sub>вак</sub> = v<sub>0x</sub> · t<sub>вак</sub>, &nbsp; H<sub>max</sub> = y<sub>0</sub> + v<sub>0y</sub><sup>2</sup> / (2g)"
            "</div>",
            "Точное решение без сопротивления воздуха, обобщённое на наклонную поверхность земли с углом θ "
            "(при θ = 0° сводится к классическим формулам).",
        )

        card_drag, self.badge_drag = _make_theory_card(
            "3. Сопротивление воздуха и атмосфера",
            "<div style='line-height:1.65'>"
            "ρ(y) = ρ<sub>0</sub> · exp(−max(y, 0) / H<sub>атм</sub>)<br>"
            "A = π · (d / 2)<sup>2</sup>, &nbsp; <b>v</b><sub>отн</sub> = (v<sub>x</sub> − v<sub>в</sub>, v<sub>y</sub>)<br>"
            "<b>F</b><sub>сопр</sub> = −½ · ρ(y) · C<sub>d</sub> · A · |<b>v</b><sub>отн</sub>| · <b>v</b><sub>отн</sub>"
            "</div>",
            "Квадратичное аэродинамическое сопротивление направлено строго против относительной скорости в воздухе "
            "и убывает с высотой по экспоненциальному закону атмосферы.",
        )

        card_magnus, self.badge_magnus = _make_theory_card(
            "4. Эффект Магнуса и сила Архимеда",
            "<div style='line-height:1.65'>"
            "ω = 2π·RPM / 60, &nbsp; S = |ω|·r / |<b>v</b><sub>отн</sub>|, &nbsp; C<sub>l</sub> = min(S/(2+S), 0.45)<br>"
            "<b>F</b><sub>Магн</sub> = ½ · ρ · C<sub>l</sub> · A · |<b>v</b><sub>отн</sub>|<sup>2</sup> · <b>n</b> &nbsp; (<b>n</b> ⊥ <b>v</b><sub>отн</sub>)<br>"
            "<b>F</b><sub>Арх</sub> = (0, +ρ(y) · g · V), &nbsp; V = ⁴⁄₃ · π · (d / 2)<sup>3</sup>"
            "</div>",
            "Обратное вращение (backspin, RPM > 0) создаёт подъёмную силу вверх, прямое (topspin, RPM < 0) — прижимает вниз. "
            "Сила Архимеда выталкивает лёгкие снаряды вверх.",
        )

        card_collision, self.badge_collision = _make_theory_card(
            "5. Поверхность земли, отскоки и рикошеты",
            "<div style='line-height:1.65'>"
            "Наклон: y<sub>з</sub>(x) = x·tg θ &nbsp;│&nbsp; Холмы: + A·sin(2πx / λ)<br>"
            "Нормаль: <b>n</b> = (−y'<sub>з</sub>, 1) / √(1 + y'<sub>з</sub><sup>2</sup>)<br>"
            "v'<sub>n</sub> = −e · (<b>v</b> · <b>n</b>), &nbsp; v'<sub>t</sub> = 0.98 · (<b>v</b> · <b>t</b>)"
            "</div>",
            "Непрерывный поиск пересечения отрезка шага с профилем земли и повёрнутыми мишенями "
            "исключает «пролёт сквозь» на сверхзвуковых скоростях; e ∈ [0, 1] — коэффициент восстановления.",
        )

        card_integrators, self.badge_integrators = _make_theory_card(
            "6. Численные интеграторы и энергия",
            "<div style='line-height:1.65'>"
            "Эйлер: v<sub>n+1</sub> = v<sub>n</sub> + a<sub>n</sub>Δt, &nbsp; r<sub>n+1</sub> = r<sub>n</sub> + v<sub>n+1</sub>Δt<br>"
            "Верле: r<sub>n+1</sub> = r<sub>n</sub> + v<sub>n</sub>Δt + ½a<sub>n</sub>Δt<sup>2</sup>, &nbsp; v<sub>n+1</sub> = v<sub>n</sub> + ½(a<sub>n</sub>+a<sub>n+1</sub>)Δt<br>"
            "РК4: s<sub>n+1</sub> = s<sub>n</sub> + (Δt/6)(k<sub>1</sub> + 2k<sub>2</sub> + 2k<sub>3</sub> + k<sub>4</sub>)<br>"
            "E<sub>к</sub> = ½m|<b>v</b>|<sup>2</sup>, &nbsp; E<sub>п</sub> = mgy, &nbsp; M = |<b>v</b>| / 340.29"
            "</div>",
            "Симплектический Эйлер (1-й порядок), скоростной Верле с предиктором (2-й порядок) и классический "
            "метод Рунге–Кутты 4-го порядка для максимальной точности.",
        )

        ref_grid.addWidget(card_newton, 0, 0)
        ref_grid.addWidget(card_vacuum, 0, 1)
        ref_grid.addWidget(card_drag, 1, 0)
        ref_grid.addWidget(card_magnus, 1, 1)
        ref_grid.addWidget(card_collision, 2, 0)
        ref_grid.addWidget(card_integrators, 2, 1)

        self._content_layout.addLayout(ref_grid)
        self._content_layout.addStretch(1)

        self.scroll.setWidget(content)
        root.addWidget(self.scroll, 1)

    def plain_text(self) -> str:
        """Возвращает текстовое представление текущих расчётов и ключевых заголовков."""
        return (self._plain_text + "\n"
                "1. Уравнение движения (2-й закон Ньютона)\n"
                "2. Начальные условия и аналитика в вакууме\n"
                "3. Сопротивление воздуха и атмосфера\n"
                "4. Эффект Магнуса и сила Архимеда\n"
                "5. Поверхность земли, отскоки и рикошеты\n"
                "6. Численные интеграторы и энергия")

    def update_theory(self, config: SimulationConfig,
                      result: SimulationResult | None = None,
                      run_name: str | None = None,
                      color: str = "#4c8bf5",
                      t_index: int | None = None):
        data = shot_structured_data(config, result=result, run_name=run_name,
                                    color=color, t_index=t_index)
        self._plain_text = data["plain_text"]

        self.live_dot.setText("●" if data["has_result"] else "◌")
        self.live_dot.setStyleSheet(f"color: {data['color']}; font-size: 13px;")
        self.live_title.setText(f"Живая подстановка: {data['title']}")

        while self._tags_row.count():
            w = self._tags_row.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for tag in data["tags"][:5]:
            chip = QLabel(tag)
            chip.setTextFormat(Qt.TextFormat.RichText)
            chip.setProperty("class", "tag_chip")
            self._tags_row.addWidget(chip)

        _populate_kv_rows(self._rows_params, data["card_params"])
        _populate_kv_rows(self._rows_launch, data["card_launch"])
        _populate_kv_rows(self._rows_forces, data["card_forces"], highlight_row=data["instant_row"])
        _populate_kv_rows(self._rows_results, data["card_results"])

        fl = data["flags"]
        _set_badge(self.badge_newton, True, "Всегда активно")
        _set_badge(self.badge_vacuum, True, "С уклоном" if fl["slope"] else "Эталон")
        _set_badge(self.badge_drag, fl["drag"], "Активно", "Вакуум")
        if fl["magnus"] and fl["buoyancy"]:
            _set_badge(self.badge_magnus, True, "Магнус + Архимед")
        elif fl["magnus"]:
            _set_badge(self.badge_magnus, True, "Магнус активен")
        elif fl["buoyancy"]:
            _set_badge(self.badge_magnus, True, "Архимед активен")
        else:
            _set_badge(self.badge_magnus, False, "", "Отключено")
        _set_badge(self.badge_collision, fl["slope"] or fl["bounces"] or fl["targets"],
                   "Используется", "Ровная земля")
        _set_badge(self.badge_integrators, True, data["integrator_name"])

    def _copy_report(self):
        if not self._plain_text:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._plain_text)
        self.btn_copy_report.setText("Скопировано ✓")
        QTimer.singleShot(1400, lambda: self.btn_copy_report.setText("Копировать расчёт для отчёта"))
