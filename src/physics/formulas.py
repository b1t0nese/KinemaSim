"""Генерация формул и пошаговых вычислений для конкретного выстрела и справочника.

Все вычисления берут реальные числа из SimulationConfig / SimulationResult и compute_forces(),
а отображаемые формулы используют корректную RichText-разметку (<sub>, <sup>) без сырых подчёркиваний."""

from math import cos, hypot, pi, radians, sin, sqrt, tan

from .config import (
    SimulationConfig,
    INTEGRATOR_NAMES,
    GROUND_TYPE_NAMES,
    SOUND_SPEED,
)
from .engine import SimulationResult, compute_forces


def _fn(v: float, digits: int = 2) -> str:
    """Компактное форматирование числа для формул."""
    if abs(v) < 1e-12:
        return "0"
    av = abs(v)
    if av >= 1000:
        s = f"{v:,.1f}".replace(",", " ")
    elif av >= 100:
        s = f"{v:.1f}"
    elif av >= 1:
        s = f"{v:.{digits}f}"
    elif av >= 0.01:
        s = f"{v:.3f}"
    elif av >= 1e-4:
        s = f"{v:.5f}"
    else:
        return f"{v:.2e}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _signed(v: float, unit: str = "") -> str:
    sign = "+" if v > 0 else ("−" if v < 0 else "")
    text = f"{sign}{_fn(abs(v))}"
    return f"{text} {unit}".strip()


def _is_pure_vacuum(cfg: SimulationConfig) -> bool:
    has_air = cfg.air_density > 0.0
    drag_on = cfg.use_drag and has_air and cfg.drag_coefficient > 0.0 and cfg.diameter > 0.0
    magnus_on = cfg.use_magnus and has_air and abs(cfg.spin_rpm) > 1e-9 and cfg.diameter > 0.0
    buoy_on = cfg.use_buoyancy and has_air and cfg.diameter > 0.0
    return not (drag_on or magnus_on or buoy_on)


def _active_model_tags(cfg: SimulationConfig, result: SimulationResult | None) -> list[str]:
    """Теги активных моделей с корректной HTML-разметкой (без подчёркиваний)."""
    tags = [INTEGRATOR_NAMES.get(cfg.integrator, cfg.integrator)]
    dt = result.dt if result else (cfg.suggest_dt() if cfg.auto_dt else cfg.dt)
    tags.append(f"Δt = {dt:.3g} с")
    if cfg.use_drag and cfg.air_density > 0:
        tags.append(f"Сопротивление (C<sub>d</sub> = {_fn(cfg.drag_coefficient)})")
    else:
        tags.append("Вакуум")
    if cfg.use_magnus and abs(cfg.spin_rpm) > 1e-9 and cfg.air_density > 0:
        tags.append(f"Магнус ({_fn(cfg.spin_rpm, 0)} об/мин)")
    if cfg.use_buoyancy and cfg.air_density > 0:
        tags.append("Архимед")
    if abs(cfg.wind_speed) > 1e-9 and cfg.air_density > 0:
        tags.append(f"Ветер {_signed(cfg.wind_speed, 'м/с')}")
    if cfg.ground_type != "slope" or abs(cfg.ground_slope_deg) > 1e-9:
        if cfg.ground_type == "slope":
            tags.append(f"Уклон {_signed(cfg.ground_slope_deg, '°')}")
        else:
            tags.append(GROUND_TYPE_NAMES.get(cfg.ground_type, cfg.ground_type))
    if result and result.target_hits:
        tags.append(f"Рикошетов: {len(result.target_hits)}")
    elif any(t.enabled for t in cfg.targets):
        tags.append(f"Мишеней: {sum(1 for t in cfg.targets if t.enabled)}")
    return tags


def _ground_equation_html(cfg: SimulationConfig) -> str:
    slope_part = f"x·tg({_fn(cfg.ground_slope_deg)}°)" if abs(cfg.ground_slope_deg) > 1e-9 else ""
    if cfg.ground_type == "slope":
        return f"y<sub>з</sub>(x) = {slope_part}" if slope_part else "y<sub>з</sub>(x) = 0 (горизонтальная)"
    if cfg.ground_type == "hill":
        base = f"{slope_part} + " if slope_part else ""
        return f"y<sub>з</sub>(x) = {base}{_fn(cfg.ground_amplitude)}·sin(2πx / {_fn(cfg.ground_wavelength)})"
    if cfg.ground_type == "step":
        base = f"{slope_part} + " if slope_part else ""
        return f"y<sub>з</sub>(x) = {base}({_fn(cfg.ground_amplitude)} м при x ≥ {_fn(cfg.ground_wavelength)} м)"
    return "y<sub>з</sub>(x) = 0"


def _ground_equation_plain(cfg: SimulationConfig) -> str:
    slope_part = f"x*tg({_fn(cfg.ground_slope_deg)}°)" if abs(cfg.ground_slope_deg) > 1e-9 else ""
    if cfg.ground_type == "slope":
        return f"y_з(x) = {slope_part}" if slope_part else "y_з(x) = 0 (горизонтальная)"
    if cfg.ground_type == "hill":
        base = f"{slope_part} + " if slope_part else ""
        return f"y_з(x) = {base}{_fn(cfg.ground_amplitude)}*sin(2*pi*x / {_fn(cfg.ground_wavelength)})"
    if cfg.ground_type == "step":
        base = f"{slope_part} + " if slope_part else ""
        return f"y_з(x) = {base}({_fn(cfg.ground_amplitude)} м при x >= {_fn(cfg.ground_wavelength)} м)"
    return "y_з(x) = 0"


def shot_calculations(config: SimulationConfig,
                      result: SimulationResult | None = None,
                      run_name: str | None = None,
                      color: str = "#4c8bf5",
                      t_index: int | None = None) -> dict:
    """Строит краткие (над визуализатором), развёрнутые и текстовые вычисления для выстрела."""
    cfg = result.config if result is not None else config
    rad = radians(cfg.angle)
    vx0 = cfg.speed * cos(rad)
    vy0 = cfg.speed * sin(rad)
    y0 = cfg.launch_y()
    area = cfg.cross_section_area
    vol = cfg.volume
    omega = cfg.spin_rpm / 60.0 * 2.0 * pi
    f0 = compute_forces(cfg, cfg.start_x, y0, vx0, vy0)
    a0_mag = hypot(f0["ax"], f0["ay"])
    ek0 = 0.5 * cfg.mass * cfg.speed * cfg.speed
    ep0 = cfg.mass * cfg.gravity * y0
    e0 = ek0 + ep0
    mach0 = cfg.speed / SOUND_SPEED

    tan_s = tan(radians(cfg.ground_slope_deg)) if cfg.ground_slope_deg != 0.0 else 0.0
    if cfg.gravity > 0:
        v_eff = vy0 - vx0 * tan_s
        disc = max(v_eff * v_eff + 2.0 * cfg.gravity * cfg.height, 0.0)
        t_vac = max((v_eff + sqrt(disc)) / cfg.gravity, 0.0)
        l_vac = vx0 * t_vac
        h_vac = y0 + (vy0 * vy0 / (2.0 * cfg.gravity) if vy0 > 0 else 0.0)
    else:
        t_vac = l_vac = 0.0
        h_vac = y0

    pure_vac = _is_pure_vacuum(cfg)
    has_slope = abs(cfg.ground_slope_deg) > 1e-9
    has_terrain = cfg.ground_type != "slope"
    has_ricochets = bool(result and result.target_hits)
    has_bounces = bool(result and result.bounces)

    c_var = "#9aa6ba"
    c_val = "#edf1f7"
    c_acc = "#58a6ff"
    c_grn = "#3fb984"
    c_yel = "#e5c07b"
    c_org = "#d19a66"

    # Строка 1: Начальные условия и энергия
    pos_part = ""
    if abs(cfg.start_x) > 1e-6 or abs(cfg.height) > 1e-6:
        pos_part = (
            f" <span style='color:#434b5a'>│</span> "
            f"x<sub>0</sub>={_fn(cfg.start_x)} м, h={_fn(cfg.height)} м"
            + (f" (y<sub>0</sub>={_fn(y0)} м)" if abs(y0 - cfg.height) > 1e-3 else "")
        )
    e_formula = "½mv<sub>0</sub><sup>2</sup> + mgy<sub>0</sub>" if abs(y0) > 1e-6 else "½mv<sub>0</sub><sup>2</sup>"
    row1 = (
        f"<span style='color:{c_var}'>v<sub>0x</sub> = v<sub>0</sub>·cos α</span> = "
        f"{_fn(cfg.speed)}·cos({_fn(cfg.angle)}°) = <b style='color:{c_grn}'>{_fn(vx0)} м/с</b>"
        f" <span style='color:#434b5a'>│</span> "
        f"<span style='color:{c_var}'>v<sub>0y</sub> = v<sub>0</sub>·sin α</span> = "
        f"{_fn(cfg.speed)}·sin({_fn(cfg.angle)}°) = <b style='color:{c_grn}'>{_fn(vy0)} м/с</b>"
        f"{pos_part}"
        f" <span style='color:#434b5a'>│</span> "
        f"<span style='color:{c_var}'>E<sub>0</sub> = {e_formula}</span> = "
        f"<b style='color:{c_yel}'>{_fn(e0)} Дж</b>"
    )

    # Строка 2: Уравнение движения и действующие силы в t = 0
    eq_terms = ["<b>F</b><sub>тяж</sub>"]
    force_parts = [f"F<sub>тяж</sub> = <b style='color:{c_val}'>{_fn(f0['fg'])} Н</b>"]
    if cfg.use_drag and f0["rho"] > 0:
        eq_terms.append("<b>F</b><sub>сопр</sub>")
        force_parts.append(f"F<sub>сопр</sub> = ½ρC<sub>d</sub>Av<sup>2</sup> = <b style='color:{c_org}'>{_fn(f0['fd'])} Н</b>")
    if cfg.use_magnus and abs(cfg.spin_rpm) > 1e-9 and f0["rho"] > 0:
        eq_terms.append("<b>F</b><sub>Магн</sub>")
        force_parts.append(f"F<sub>Магн</sub> = <b style='color:{c_acc}'>{_fn(f0['fm'])} Н</b>")
    if cfg.use_buoyancy and f0["rho"] > 0:
        eq_terms.append("<b>F</b><sub>Арх</sub>")
        force_parts.append(f"F<sub>Арх</sub> = <b style='color:{c_val}'>{_fn(f0['fb'])} Н</b>")
    eq_str = "m·<b>a</b> = " + " + ".join(eq_terms)
    row2 = (
        f"<span style='color:{c_acc}'>{eq_str}</span>"
        f" <span style='color:#434b5a'>⇒</span> "
        + ", ".join(force_parts)
        + f" <span style='color:#434b5a'>│</span> "
        + f"<span style='color:{c_var}'>g</span> = <b style='color:{c_val}'>{_fn(cfg.gravity)} м/с<sup>2</sup></b>, "
        + f"<span style='color:{c_var}'>|a<sub>0</sub>|</span> = <b style='color:{c_org}'>{_fn(a0_mag)} м/с<sup>2</sup></b>"
    )

    # Строка 3: Итоговые расчёты
    if pure_vac and not has_terrain and not has_ricochets and not has_bounces:
        if has_slope:
            t_formula = "t = [v<sub>eff</sub> + √(v<sub>eff</sub><sup>2</sup> + 2gh)] / g"
        elif cfg.height > 1e-6:
            t_formula = "t = [v<sub>0y</sub> + √(v<sub>0y</sub><sup>2</sup> + 2gh)] / g"
        else:
            t_formula = "t = 2v<sub>0y</sub> / g"
        if result is not None:
            r = result.results
            row3 = (
                f"<span style='color:{c_var}'>{t_formula}</span> = <b style='color:{c_val}'>{_fn(r['flight_time'])} с</b>"
                f" <span style='color:#434b5a'>│</span> "
                f"<span style='color:{c_var}'>L = v<sub>0x</sub>·t</span> = <b style='color:{c_acc}'>{_fn(r['range'])} м</b>"
                f" <span style='color:#434b5a'>│</span> "
                f"<span style='color:{c_var}'>H<sub>max</sub> = y<sub>0</sub> + v<sub>0y</sub><sup>2</sup>/(2g)</span> = "
                f"<b style='color:{c_yel}'>{_fn(r['max_height'])} м</b>"
            )
            if has_slope:
                row3 += (
                    f" <span style='color:#434b5a'>│</span> "
                    f"<span style='color:{c_var}'>S<sub>скл</sub></span> = "
                    f"<b style='color:{c_val}'>{_fn(r['slope_distance'])} м</b>"
                )
        else:
            row3 = (
                f"<span style='color:{c_var}'>{t_formula}</span> = <b style='color:{c_val}'>{_fn(t_vac)} с</b>"
                f" <span style='color:#434b5a'>│</span> "
                f"<span style='color:{c_var}'>L = v<sub>0x</sub>·t</span> = <b style='color:{c_acc}'>{_fn(l_vac)} м</b>"
                f" <span style='color:#434b5a'>│</span> "
                f"<span style='color:{c_var}'>H<sub>max</sub> = y<sub>0</sub> + v<sub>0y</sub><sup>2</sup>/(2g)</span> = "
                f"<b style='color:{c_yel}'>{_fn(h_vac)} м</b>"
            )
    else:
        integrator_label = INTEGRATOR_NAMES.get(cfg.integrator, cfg.integrator)
        if result is not None:
            r = result.results
            delta_l = r["range"] - r["vacuum_range"]
            delta_str = _signed(delta_l, "м")
            extras = []
            if has_ricochets:
                extras.append(f"рикош.: {len(result.target_hits)}")
            if has_bounces:
                extras.append(f"отск.: {len(result.bounces)}")
            extra_html = f" ({', '.join(extras)})" if extras else ""
            row3 = (
                f"<span style='color:{c_var}'>Вакуум:</span> "
                f"L<sub>вак</sub> = {_fn(r['vacuum_range'])} м, t<sub>вак</sub> = {_fn(r['vacuum_time'])} с"
                f" <span style='color:#434b5a'>→</span> "
                f"<span style='color:{c_var}'>Итог:</span> "
                f"L = <b style='color:{c_acc}'>{_fn(r['range'])} м</b> "
                f"<span style='color:{c_org}'>(ΔL {delta_str})</span>, "
                f"H<sub>max</sub> = <b style='color:{c_yel}'>{_fn(r['max_height'])} м</b>, "
                f"t = <b style='color:{c_val}'>{_fn(r['flight_time'])} с</b>{extra_html}"
            )
        else:
            row3 = (
                f"<span style='color:{c_var}'>Оценка (вакуум):</span> "
                f"t<sub>вак</sub> = {_fn(t_vac)} с, L<sub>вак</sub> = {_fn(l_vac)} м, H<sub>вак</sub> = {_fn(h_vac)} м"
                f" <span style='color:#434b5a'>│</span> "
                f"<span style='color:{c_var}'>Метод:</span> {integrator_label} (нажмите «Запустить»)"
            )

    compact_html = (
        f"<div style='line-height:1.45; font-size:11px; color:#d6dae2;'>"
        f"<div>{row1}</div>"
        f"<div>{row2}</div>"
        f"<div>{row3}</div>"
        f"</div>"
    )

    # ─── Подробный разбор (раскрываемая секция + буфер обмена) ───────
    dt_used = result.dt if result is not None else (cfg.suggest_dt() if cfg.auto_dt else cfg.dt)
    detail_lines_html = []
    plain_lines = []

    title_plain = run_name if run_name else "Текущие параметры (предпросмотр)"
    plain_lines.append(f"=== Расчёт выстрела: {title_plain} ===")
    plain_lines.append("")

    detail_lines_html.append(
        f"<div style='color:#7ea8e6; font-weight:600; margin-top:2px;'>1. Параметры снаряда и среды</div>"
        f"<div>m = <b>{_fn(cfg.mass, 5)} кг</b>, d = <b>{_fn(cfg.diameter, 4)} м</b>, "
        f"A = π·(d/2)<sup>2</sup> = <b>{_fn(area, 5)} м<sup>2</sup></b>, "
        f"V = ⁴⁄₃π·(d/2)<sup>3</sup> = <b>{_fn(vol, 6)} м<sup>3</sup></b></div>"
        f"<div>g = <b>{_fn(cfg.gravity)} м/с<sup>2</sup></b>, "
        f"ρ<sub>0</sub> = <b>{_fn(cfg.air_density, 3)} кг/м<sup>3</sup></b>, "
        f"H<sub>атм</sub> = <b>{_fn(cfg.density_scale_height / 1000, 1)} км</b>, "
        f"v<sub>в</sub> = <b>{_fn(cfg.wind_speed)} м/с</b>, "
        f"ω = 2π·n/60 = <b>{_fn(omega)} рад/с</b></div>"
    )
    plain_lines.extend([
        "1. Параметры снаряда и среды:",
        f"   m = {_fn(cfg.mass, 5)} кг, d = {_fn(cfg.diameter, 4)} м, A = pi*(d/2)^2 = {_fn(area, 5)} м^2, V = (4/3)*pi*(d/2)^3 = {_fn(vol, 6)} м^3",
        f"   g = {_fn(cfg.gravity)} м/с^2, rho_0 = {_fn(cfg.air_density, 3)} кг/м^3, H = {_fn(cfg.density_scale_height)} м, v_wind = {_fn(cfg.wind_speed)} м/с, omega = {_fn(omega)} рад/с",
    ])

    ground_html = _ground_equation_html(cfg)
    ground_plain = _ground_equation_plain(cfg)
    detail_lines_html.append(
        f"<div style='color:#7ea8e6; font-weight:600; margin-top:6px;'>2. Начальные условия и поверхность земли</div>"
        f"<div>v<sub>0x</sub> = {_fn(cfg.speed)}·cos({_fn(cfg.angle)}°) = <b>{_fn(vx0)} м/с</b>; "
        f"v<sub>0y</sub> = {_fn(cfg.speed)}·sin({_fn(cfg.angle)}°) = <b>{_fn(vy0)} м/с</b>; "
        f"M<sub>0</sub> = v<sub>0</sub>/c = <b>{_fn(mach0, 3)}</b></div>"
        f"<div>x<sub>0</sub> = <b>{_fn(cfg.start_x)} м</b>, h = <b>{_fn(cfg.height)} м</b>, "
        f"y<sub>0</sub> = y<sub>з</sub>(x<sub>0</sub>) + h = <b>{_fn(y0)} м</b>; "
        f"E<sub>к0</sub> = <b>{_fn(ek0)} Дж</b>, E<sub>п0</sub> = <b>{_fn(ep0)} Дж</b>, E<sub>0</sub> = <b>{_fn(e0)} Дж</b></div>"
        f"<div>Поверхность: <span style='color:{c_acc}'>{ground_html}</span></div>"
    )
    plain_lines.extend([
        "2. Начальные условия и поверхность:",
        f"   v_0x = {_fn(cfg.speed)} * cos({_fn(cfg.angle)}°) = {_fn(vx0)} м/с",
        f"   v_0y = {_fn(cfg.speed)} * sin({_fn(cfg.angle)}°) = {_fn(vy0)} м/с",
        f"   x_0 = {_fn(cfg.start_x)} м, h = {_fn(cfg.height)} м, y_0 = {_fn(y0)} м, M_0 = {_fn(mach0, 3)}",
        f"   E_k0 = {_fn(ek0)} Дж, E_p0 = {_fn(ep0)} Дж, E_0 = {_fn(e0)} Дж",
        f"   Поверхность: {ground_plain}",
    ])

    detail_lines_html.append(
        f"<div style='color:#7ea8e6; font-weight:600; margin-top:6px;'>3. Силы и ускорения (t = 0 с)</div>"
        f"<div>ρ(y<sub>0</sub>) = ρ<sub>0</sub>·e<sup>−y<sub>0</sub>/H</sup> = <b>{_fn(f0['rho'], 4)} кг/м<sup>3</sup></b>; "
        f"|v<sub>отн</sub>| = √((v<sub>x</sub> − v<sub>в</sub>)<sup>2</sup> + v<sub>y</sub><sup>2</sup>) = <b>{_fn(f0['rel_speed'])} м/с</b></div>"
        f"<div>F<sub>тяж</sub> = m·g = <b>{_fn(f0['fg'])} Н</b>; "
        f"F<sub>сопр</sub> = ½ρC<sub>d</sub>A|v<sub>отн</sub>|<sup>2</sup> = <b>{_fn(f0['fd'])} Н</b>; "
        f"F<sub>Магн</sub> = ½ρC<sub>l</sub>A|v<sub>отн</sub>|<sup>2</sup> = <b>{_fn(f0['fm'])} Н</b> (C<sub>l</sub>={_fn(f0['cl'], 3)}); "
        f"F<sub>Арх</sub> = ρgV = <b>{_fn(f0['fb'])} Н</b></div>"
        f"<div>a<sub>x</sub>(0) = F<sub>x</sub>/m = <b>{_fn(f0['ax'])} м/с<sup>2</sup></b>, "
        f"a<sub>y</sub>(0) = F<sub>y</sub>/m = <b>{_fn(f0['ay'])} м/с<sup>2</sup></b>, "
        f"|a(0)| = <b>{_fn(a0_mag)} м/с<sup>2</sup></b></div>"
    )
    plain_lines.extend([
        "3. Силы и ускорения при t = 0:",
        f"   rho(y_0) = {_fn(f0['rho'], 4)} кг/м^3, |v_rel| = {_fn(f0['rel_speed'])} м/с",
        f"   F_g = {_fn(f0['fg'])} Н, F_drag = {_fn(f0['fd'])} Н, F_magnus = {_fn(f0['fm'])} Н (C_l={_fn(f0['cl'], 3)}), F_buoy = {_fn(f0['fb'])} Н",
        f"   a_x(0) = {_fn(f0['ax'])} м/с^2, a_y(0) = {_fn(f0['ay'])} м/с^2, |a(0)| = {_fn(a0_mag)} м/с^2",
    ])

    if result is not None and t_index is not None and 0 < t_index < len(result.t):
        ti = t_index
        tx, ty = result.x[ti], result.y[ti]
        tvx, tvy = result.vx[ti], result.vy[ti]
        ft = compute_forces(cfg, tx, ty, tvx, tvy)
        tv_mag = hypot(tvx, tvy)
        ta_mag = hypot(ft["ax"], ft["ay"])
        detail_lines_html.append(
            f"<div style='color:#58a6ff; font-weight:600; margin-top:6px;'>"
            f"3б. Мгновенный расчёт в текущей точке (t = {_fn(result.t[ti], 3)} с)</div>"
            f"<div><b>r</b> = ({_fn(tx)}; {_fn(ty)}) м; <b>v</b> = ({_fn(tvx)}; {_fn(tvy)}) м/с (|v| = <b>{_fn(tv_mag)} м/с</b>)</div>"
            f"<div>F<sub>сопр</sub> = <b>{_fn(ft['fd'])} Н</b>, F<sub>Магн</sub> = <b>{_fn(ft['fm'])} Н</b>, "
            f"<b>a</b> = (<b>{_fn(ft['ax'])}</b>; <b>{_fn(ft['ay'])}</b>) м/с<sup>2</sup>, |a| = <b>{_fn(ta_mag)} м/с<sup>2</sup></b></div>"
        )

    method_eq = {
        "euler": "v<sub>n+1</sub> = v<sub>n</sub> + a<sub>n</sub>·Δt;  r<sub>n+1</sub> = r<sub>n</sub> + v<sub>n+1</sub>·Δt",
        "verlet": "r<sub>n+1</sub> = r<sub>n</sub> + v<sub>n</sub>·Δt + ½a<sub>n</sub>·Δt<sup>2</sup>;  v<sub>n+1</sub> = v<sub>n</sub> + ½(a<sub>n</sub> + a<sub>n+1</sub>)·Δt",
        "rk4": "s<sub>n+1</sub> = s<sub>n</sub> + (Δt/6)·(k<sub>1</sub> + 2k<sub>2</sub> + 2k<sub>3</sub> + k<sub>4</sub>)",
    }.get(cfg.integrator, "")
    detail_lines_html.append(
        f"<div style='color:#7ea8e6; font-weight:600; margin-top:6px;'>4. Численный метод и итоги выстрела</div>"
        f"<div>Интегратор: <b>{INTEGRATOR_NAMES.get(cfg.integrator, cfg.integrator)}</b> (Δt = {dt_used:.3g} с) · "
        f"<span style='color:{c_var}'>{method_eq}</span></div>"
    )
    plain_lines.append(f"4. Интегратор: {INTEGRATOR_NAMES.get(cfg.integrator, cfg.integrator)}, dt = {dt_used:.3g} с")

    if result is not None:
        r = result.results
        detail_lines_html.append(
            f"<div>Дальность L = <b>{_fn(r['range'])} м</b> (в вакууме {_fn(r['vacuum_range'])} м, "
            f"ΔL = {_signed(r['range_delta'], 'м')}); макс. высота H<sub>max</sub> = <b>{_fn(r['max_height'])} м</b> "
            f"(при t = {_fn(r['apogee_time'])} с); время полёта t = <b>{_fn(r['flight_time'])} с</b></div>"
            f"<div>Удар: |v<sub>уд</sub>| = <b>{_fn(r['impact_speed'])} м/с</b>, "
            f"угол = <b>{_fn(r['impact_angle'])}°</b>, E<sub>уд</sub> = <b>{_fn(r['impact_energy'])} Дж</b>, "
            f"отскоков от земли: {r['bounces']}, рикошетов от мишеней: {r['target_hits_count']}</div>"
        )
        plain_lines.extend([
            f"   Дальность L = {_fn(r['range'])} м (вакуум: {_fn(r['vacuum_range'])} м, dL = {_signed(r['range_delta'], 'м')})",
            f"   Макс. высота H_max = {_fn(r['max_height'])} м (t_apogee = {_fn(r['apogee_time'])} с)",
            f"   Время полёта t = {_fn(r['flight_time'])} с, |v_impact| = {_fn(r['impact_speed'])} м/с, угол = {_fn(r['impact_angle'])}°, E_impact = {_fn(r['impact_energy'])} Дж",
            f"   Отскоков: {r['bounces']}, рикошетов от мишеней: {r['target_hits_count']}",
        ])
        if result.target_hits:
            hits_str = ", ".join(
                f"{h['target_name']} (t={_fn(h['t'])} с, v={_fn(h['speed_in'])}→{_fn(h['speed_out'])} м/с)"
                for h in result.target_hits[:6]
            )
            detail_lines_html.append(f"<div>Рикошеты: {hits_str}</div>")
            plain_lines.append(f"   Рикошеты: {hits_str}")

    detail_html = (
        "<div style='line-height:1.5; font-size:11.5px; color:#d0d5df;'>"
        + "".join(detail_lines_html)
        + "</div>"
    )

    return {
        "title": run_name if run_name else "Предпросмотр (текущие параметры)",
        "color": color if result is not None else "#7d8594",
        "tags": _active_model_tags(cfg, result),
        "compact_html": compact_html,
        "detail_html": detail_html,
        "plain_text": "\n".join(plain_lines),
    }


def shot_structured_data(config: SimulationConfig,
                         result: SimulationResult | None = None,
                         run_name: str | None = None,
                         color: str = "#4c8bf5",
                         t_index: int | None = None) -> dict:
    """Структурированные RichText-данные для карточек вкладки «Формулы» (без сырых подчёркиваний)."""
    cfg = result.config if result is not None else config
    rad = radians(cfg.angle)
    vx0 = cfg.speed * cos(rad)
    vy0 = cfg.speed * sin(rad)
    y0 = cfg.launch_y()
    area = cfg.cross_section_area
    vol = cfg.volume
    omega = cfg.spin_rpm / 60.0 * 2.0 * pi
    f0 = compute_forces(cfg, cfg.start_x, y0, vx0, vy0)
    a0_mag = hypot(f0["ax"], f0["ay"])
    ek0 = 0.5 * cfg.mass * cfg.speed * cfg.speed
    ep0 = cfg.mass * cfg.gravity * y0
    e0 = ek0 + ep0
    mach0 = cfg.speed / SOUND_SPEED
    dt_used = result.dt if result is not None else (cfg.suggest_dt() if cfg.auto_dt else cfg.dt)

    tan_s = tan(radians(cfg.ground_slope_deg)) if cfg.ground_slope_deg != 0.0 else 0.0
    if cfg.gravity > 0:
        v_eff = vy0 - vx0 * tan_s
        disc = max(v_eff * v_eff + 2.0 * cfg.gravity * cfg.height, 0.0)
        t_vac = max((v_eff + sqrt(disc)) / cfg.gravity, 0.0)
        l_vac = vx0 * t_vac
        h_vac = y0 + (vy0 * vy0 / (2.0 * cfg.gravity) if vy0 > 0 else 0.0)
    else:
        t_vac = l_vac = 0.0
        h_vac = y0

    card_params = [
        ("Масса m / Диаметр d", f"{_fn(cfg.mass, 5)} кг &nbsp;·&nbsp; {_fn(cfg.diameter, 4)} м"),
        ("Сечение A = π·(d/2)<sup>2</sup>", f"{_fn(area, 5)} м<sup>2</sup>"),
        ("Объём V = ⁴⁄₃π·(d/2)<sup>3</sup>", f"{_fn(vol, 6)} м<sup>3</sup>"),
        ("Гравитация g / Плотность ρ<sub>0</sub>",
         f"{_fn(cfg.gravity)} м/с<sup>2</sup> &nbsp;·&nbsp; {_fn(cfg.air_density, 3)} кг/м<sup>3</sup>"),
        ("Масштаб H / Ветер v<sub>в</sub>",
         f"{_fn(cfg.density_scale_height / 1000, 1)} км &nbsp;·&nbsp; {_fn(cfg.wind_speed)} м/с"),
        ("Вращение ω = 2π·n/60", f"{_fn(omega)} рад/с ({_fn(cfg.spin_rpm, 0)} об/мин)"),
    ]

    card_launch = [
        ("v<sub>0x</sub> = v<sub>0</sub>·cos α", f"{_fn(cfg.speed)}·cos({_fn(cfg.angle)}°) = {_fn(vx0)} м/с"),
        ("v<sub>0y</sub> = v<sub>0</sub>·sin α", f"{_fn(cfg.speed)}·sin({_fn(cfg.angle)}°) = {_fn(vy0)} м/с"),
        ("Точка старта",
         f"x<sub>0</sub> = {_fn(cfg.start_x)} м, &nbsp;h = {_fn(cfg.height)} м, &nbsp;y<sub>0</sub> = {_fn(y0)} м"),
        ("Энергия E<sub>0</sub> = E<sub>к0</sub> + E<sub>п0</sub>", f"{_fn(ek0)} + {_fn(ep0)} = {_fn(e0)} Дж"),
        ("Начальный Мах M<sub>0</sub>", f"{_fn(mach0, 3)}"),
        ("Поверхность земли", _ground_equation_html(cfg)),
    ]

    card_forces = [
        ("Плотность ρ(y<sub>0</sub>) / |v<sub>отн</sub>|",
         f"{_fn(f0['rho'], 4)} кг/м<sup>3</sup> &nbsp;·&nbsp; {_fn(f0['rel_speed'])} м/с"),
        ("Сила тяжести F<sub>тяж</sub> = m·g", f"{_fn(f0['fg'])} Н"),
        ("Сопротивление F<sub>сопр</sub>(0)",
         f"{_fn(f0['fd'])} Н &nbsp;(C<sub>d</sub> = {_fn(cfg.drag_coefficient)})"),
        ("Магнус F<sub>Магн</sub>(0) / Архимед",
         f"{_fn(f0['fm'])} Н (C<sub>l</sub> = {_fn(f0['cl'], 3)}) &nbsp;·&nbsp; {_fn(f0['fb'])} Н"),
        ("Нач. ускорение a(0)",
         f"({_fn(f0['ax'])}; {_fn(f0['ay'])}) м/с<sup>2</sup>, &nbsp;|a<sub>0</sub>| = {_fn(a0_mag)} м/с<sup>2</sup>"),
    ]
    instant_row = None
    if result is not None and t_index is not None and 0 < t_index < len(result.t):
        ti = t_index
        tx, ty = result.x[ti], result.y[ti]
        tvx, tvy = result.vx[ti], result.vy[ti]
        ft = compute_forces(cfg, tx, ty, tvx, tvy)
        instant_row = (
            f"Точка t = {_fn(result.t[ti], 3)} с",
            f"|v| = {_fn(hypot(tvx, tvy))} м/с &nbsp;·&nbsp; F<sub>сопр</sub> = {_fn(ft['fd'])} Н<br>"
            f"<b>a</b> = ({_fn(ft['ax'])}; {_fn(ft['ay'])}) м/с<sup>2</sup> &nbsp;·&nbsp; "
            f"|a| = {_fn(hypot(ft['ax'], ft['ay']))} м/с<sup>2</sup>",
        )

    integrator_name = INTEGRATOR_NAMES.get(cfg.integrator, cfg.integrator)
    if result is not None:
        r = result.results
        card_results = [
            ("Интегратор и шаг", f"{integrator_name} &nbsp;(Δt = {dt_used:.3g} с)"),
            ("Дальность L / вакуум L<sub>вак</sub>",
             f"{_fn(r['range'])} м &nbsp;(вак. {_fn(r['vacuum_range'])} м, ΔL {_signed(r['range_delta'], 'м')})"),
            ("Макс. высота H<sub>max</sub> / время",
             f"{_fn(r['max_height'])} м (t<sub>ап</sub> = {_fn(r['apogee_time'])} с) &nbsp;·&nbsp; t = {_fn(r['flight_time'])} с"),
            ("Удар |v<sub>уд</sub>| / угол / E<sub>уд</sub>",
             f"{_fn(r['impact_speed'])} м/с &nbsp;·&nbsp; {_fn(r['impact_angle'])}° &nbsp;·&nbsp; {_fn(r['impact_energy'])} Дж"),
            ("Отскоки / рикошеты",
             f"от земли: {r['bounces']} &nbsp;·&nbsp; от мишеней: {r['target_hits_count']}"),
        ]
        if result.target_hits:
            hits_brief = ", ".join(
                f"{h['target_name']} ({_fn(h['t'])} с)" for h in result.target_hits[:4]
            )
            if len(result.target_hits) > 4:
                hits_brief += f" +{len(result.target_hits) - 4}"
            card_results.append(("Точки рикошетов", hits_brief))
    else:
        card_results = [
            ("Интегратор и шаг", f"{integrator_name} &nbsp;(Δt = {dt_used:.3g} с)"),
            ("Оценка дальности (вакуум)", f"L<sub>вак</sub> = {_fn(l_vac)} м"),
            ("Оценка высоты / времени", f"H<sub>вак</sub> = {_fn(h_vac)} м &nbsp;·&nbsp; t<sub>вак</sub> = {_fn(t_vac)} с"),
            ("Статус", "Предпросмотр — нажмите «Запустить» для полного расчёта"),
        ]

    has_air = cfg.air_density > 0
    return {
        "title": run_name if run_name else "Предпросмотр (текущие параметры)",
        "color": color if result is not None else "#7d8594",
        "has_result": result is not None,
        "tags": _active_model_tags(cfg, result),
        "integrator_name": integrator_name,
        "card_params": card_params,
        "card_launch": card_launch,
        "card_forces": card_forces,
        "instant_row": instant_row,
        "card_results": card_results,
        "flags": {
            "drag": cfg.use_drag and has_air,
            "magnus": cfg.use_magnus and has_air and abs(cfg.spin_rpm) > 1e-9,
            "buoyancy": cfg.use_buoyancy and has_air,
            "bounces": cfg.use_bounces,
            "slope": cfg.ground_type != "slope" or abs(cfg.ground_slope_deg) > 1e-9,
            "targets": any(t.enabled for t in cfg.targets),
        },
        "plain_text": shot_calculations(cfg, result=result, run_name=run_name,
                                        color=color, t_index=t_index)["plain_text"],
    }


def build_theory_html(config: SimulationConfig,
                      result: SimulationResult | None = None,
                      run_name: str | None = None,
                      t_index: int | None = None) -> str:
    """HTML-сводка формул (используется для экспорта и самопроверки)."""
    cfg = result.config if result is not None else config
    shot = shot_calculations(cfg, result=result, run_name=run_name, t_index=t_index)
    return (
        f"<html><body><h3>{shot['title']}</h3>"
        f"{shot['detail_html']}"
        f"<p>Интегратор: {INTEGRATOR_NAMES.get(cfg.integrator, cfg.integrator)}</p>"
        f"</body></html>"
    )
