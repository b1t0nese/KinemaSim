"""Самопроверка движка: аналитика в вакууме, формулы, интеграторы, отскоки и граничные случаи.
Запуск: python tests/test_engine.py (из папки проекта)."""
import sys
import os
from math import cos, sin, tan, radians, sqrt

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from physics.config import SimulationConfig, TargetObject
from physics.engine import simulate, simulate_preview, compute_forces
from physics.formulas import shot_calculations, build_theory_html


def close(a, b, tol=0.02):
    """Относительная близость в tol (или абсолютные 2 см)."""
    return abs(a - b) <= max(tol * max(abs(a), abs(b)), 0.02)


def test_vacuum_analytic():
    """Без воздуха дальность/высота/время/vacuum_range должны сходиться с формулами."""
    for height in (0.0, 15.0, 100.0):
        for angle in (-30.0, 0.0, 30.0, 45.0, 60.0):
            if height == 0.0 and angle <= 0.0:
                continue
            cfg = SimulationConfig(speed=50, angle=angle, height=height, gravity=9.81,
                                   air_density=0, use_drag=False, use_magnus=False,
                                   auto_dt=False, dt=0.001)
            res = simulate(cfg)
            v, a, g = cfg.speed, radians(cfg.angle), cfg.gravity
            vx0, vy0 = v * cos(a), v * sin(a)
            t_exact = (vy0 + sqrt(vy0 ** 2 + 2 * g * height)) / g
            r_exact = vx0 * t_exact
            h_exact = height + (vy0 ** 2 / (2 * g) if vy0 > 0 else 0.0)
            assert close(res.results["max_height"], h_exact, 0.01), (height, angle, res.results)
            assert close(res.results["range"], r_exact, 0.01), (height, angle, res.results)
            assert close(res.results["flight_time"], t_exact, 0.01), (height, angle, res.results)
            assert close(res.results["vacuum_range"], r_exact, 1e-4), (height, angle, res.results)
            assert res.results["drag_loss"] < 0.05, (height, angle, res.results["drag_loss"])
    print("✓ вакуум: аналитика и vacuum_range сходятся при разных высотах и углах")


def test_time_interpolation_and_accelerations():
    """Время приземления интерполируется; ускорения на старте и при ударе не зануляются."""
    cfg = SimulationConfig(speed=20.0, angle=45.0, gravity=9.81, air_density=0.0,
                           use_drag=False, auto_dt=False, dt=0.05)
    res = simulate(cfg)
    t_exact = 2 * 20.0 * sin(radians(45.0)) / 9.81
    assert abs(res.flight_time - t_exact) < 0.003, (res.flight_time, t_exact)

    bullet = SimulationConfig(mass=0.0162, diameter=0.0086, drag_coefficient=0.26,
                              speed=915.0, angle=1.0)
    bres = simulate(bullet)
    assert bres.ax[0] < -400.0, f"Неверное начальное ускорение: {bres.ax[0]}"
    assert abs(bres.ax[-1]) > 10.0, f"Ускорение при ударе не вычислено: {bres.ax[-1]}"
    print("✓ интерполяция времени при касании и ускорения в крайних точках корректны")


def test_integrators_agree():
    """Все три интегратора при мелком шаге дают близкие результаты с сопротивлением."""
    answers = []
    for integrator in ("euler", "verlet", "rk4"):
        cfg = SimulationConfig(mass=0.145, diameter=0.074, drag_coefficient=0.34,
                               speed=45, angle=30, auto_dt=False, dt=0.0002,
                               integrator=integrator, use_magnus=False)
        answers.append(simulate(cfg).results["range"])
    assert max(answers) - min(answers) < 1.0, answers
    print("✓ интеграторы согласованы: дальности %s" % ["%.2f" % a for a in answers])


def test_drag_reduces_range():
    """Сопротивление воздуха заметно уменьшает дальность."""
    vacuum = simulate(SimulationConfig(speed=45, angle=30, air_density=0, use_drag=False))
    air = simulate(SimulationConfig(speed=45, angle=30, air_density=1.225, use_drag=True))
    assert air.results["range"] < vacuum.results["range"] * 0.85
    assert air.results["drag_loss"] > 50.0
    print("✓ сопротивление: вакуум %.1f м → воздух %.1f м" %
          (vacuum.results["range"], air.results["range"]))


def test_magnus_lift():
    """Backspin увеличивает максимальную высоту (подъёмная сила Магнуса)."""
    plain = SimulationConfig(mass=0.0459, diameter=0.0427, drag_coefficient=0.24,
                             speed=70, angle=12, use_magnus=False, use_drag=True)
    spinning = SimulationConfig(**{**plain.__dict__, "spin_rpm": 3200, "use_magnus": True})
    h_plain = simulate(plain).results["max_height"]
    h_spin = simulate(spinning).results["max_height"]
    assert h_spin > h_plain * 1.1, (h_plain, h_spin)
    print("✓ Магнус: высота без вращения %.1f м → с backspin %.1f м" % (h_plain, h_spin))


def test_wind_and_target():
    """Попутный ветер увеличивает дальность; цель регистрирует попадание."""
    head = simulate(SimulationConfig(speed=40, angle=45, wind_speed=-8))
    tail = simulate(SimulationConfig(speed=40, angle=45, wind_speed=8))
    assert tail.results["range"] > head.results["range"]

    cfg = SimulationConfig(speed=40, angle=45, air_density=0, use_drag=False, auto_dt=False, dt=0.001,
                           target_enabled=True, target_distance=160, target_height=5, target_size=4)
    res = simulate(cfg)
    v, a, g = cfg.speed, radians(cfg.angle), cfg.gravity
    y_at = 160 * tan(a) - g * 160 ** 2 / (2 * v ** 2 * cos(a) ** 2)
    assert res.results["target_hit"] == (abs(y_at - 5) <= 2)
    print("✓ ветер и цель: встречный %.1f м < попутный %.1f м; попадание=%s" %
          (head.results["range"], tail.results["range"], res.results["target_hit"]))


def test_bounces_and_bullet():
    """Отскоки считаются корректно; при restitution=0 отскоков нет."""
    res_zero = simulate(SimulationConfig(speed=20, angle=45, use_bounces=True, restitution=0.0))
    assert res_zero.results["bounces"] == 0, res_zero.bounces
    res_tiny = simulate(SimulationConfig(speed=20, angle=45, use_bounces=True, restitution=0.005))
    assert res_tiny.results["bounces"] == 0, res_tiny.bounces

    res = simulate(SimulationConfig(speed=20, angle=45, use_bounces=True, restitution=0.6))
    assert res.results["bounces"] >= 1
    # Время отскоков должно строго расти
    for i in range(1, len(res.bounces)):
        assert res.bounces[i][0] > res.bounces[i - 1][0], res.bounces

    bullet = simulate(SimulationConfig(mass=0.0034, diameter=0.0057, drag_coefficient=0.28,
                                       speed=880, angle=1.5, max_time=10))
    assert bullet.results["range"] > 200
    assert bullet.results["max_height"] > 1
    print("✓ отскоки: 0 при e=0, %d при e=0.6; пуля 5.45: дальность %.0f м" %
          (res.results["bounces"], bullet.results["range"]))


def test_config_validation():
    """Некорректные параметры конфига отклоняются с ValueError."""
    for bad in (dict(mass=0), dict(mass=-1), dict(diameter=-0.1),
                dict(density_scale_height=0), dict(dt=0), dict(max_time=0),
                dict(restitution=-0.1), dict(restitution=1.1), dict(target_size=0)):
        try:
            SimulationConfig(**bad)
            raise AssertionError(f"Ожидалась ошибка для {bad}")
        except ValueError:
            pass
    try:
        SimulationConfig.from_dict(["not", "a", "dict"])
        raise AssertionError("Ожидалась ошибка для списка вместо словаря")
    except ValueError:
        pass
    for bad_t in (dict(width=0), dict(height=-1), dict(shape="triangle"), dict(restitution=1.5)):
        try:
            TargetObject(**bad_t)
            raise AssertionError(f"Ожидалась ошибка для TargetObject({bad_t})")
        except ValueError:
            pass
    for bad_g in (dict(ground_type="lava"), dict(ground_slope_deg=75.0),
                  dict(ground_type="hill", ground_wavelength=0.0)):
        try:
            SimulationConfig(**bad_g)
            raise AssertionError(f"Ожидалась ошибка для {bad_g}")
        except ValueError:
            pass
    print("✓ валидация SimulationConfig и TargetObject отклоняет некорректные значения")


def test_ground_surfaces_and_start_x():
    """Наклонная земля сходится с аналитикой в вакууме; холмы, уступ и start_x работают корректно."""
    for slope_deg in (-20.0, 15.0):
        cfg = SimulationConfig(
            speed=35.0, angle=50.0, height=5.0, start_x=10.0,
            gravity=9.81, air_density=0.0, use_drag=False, use_magnus=False,
            ground_type="slope", ground_slope_deg=slope_deg,
            auto_dt=False, dt=0.001,
        )
        res = simulate(cfg)
        rad = radians(cfg.angle)
        vx0, vy0 = cfg.speed * cos(rad), cfg.speed * sin(rad)
        v_eff = vy0 - vx0 * tan(radians(slope_deg))
        t_exact = (v_eff + sqrt(v_eff ** 2 + 2 * cfg.gravity * cfg.height)) / cfg.gravity
        r_exact = vx0 * t_exact
        assert close(res.results["flight_time"], t_exact, 0.01), (slope_deg, res.results)
        assert close(res.results["range"], r_exact, 0.01), (slope_deg, res.results)
        assert close(res.results["vacuum_range"], r_exact, 1e-4)
        assert close(res.y[-1], cfg.ground_y(res.x[-1]), 0.01)

    # Отскок от наклонной поверхности
    sloped_bounce = simulate(SimulationConfig(
        speed=20.0, angle=30.0, height=2.0, ground_slope_deg=-15.0,
        use_bounces=True, restitution=0.7, use_drag=False, air_density=0.0,
    ))
    assert sloped_bounce.results["bounces"] >= 1

    # Холмы и вертикальная стенка уступа
    hill_res = simulate(SimulationConfig(
        speed=30.0, angle=45.0, ground_type="hill", ground_amplitude=3.0, ground_wavelength=25.0,
    ))
    assert close(hill_res.y[-1], hill_res.config.ground_y(hill_res.x[-1]), 0.02)

    step_wall = simulate(SimulationConfig(
        speed=30.0, angle=5.0, height=1.0, ground_type="step",
        ground_amplitude=10.0, ground_wavelength=15.0, use_drag=False, air_density=0.0,
    ))
    assert step_wall.status == "Столкновение с уступом", step_wall.status
    assert close(step_wall.x[-1], 15.0, 0.05)
    print("✓ наклонная земля (аналитика), холмы, стенка уступа и start_x работают корректно")


def test_multiple_ricochet_targets():
    """Снаряд ударяется о щиты и круглые мишени, меняет направление и рикошетит цепочкой."""
    # 1. Вертикальный щит отражает снаряд обратно (vx меняет знак)
    shield = TargetObject(id=1, x=10.0, y=5.0, width=1.0, height=8.0, angle=0.0,
                          shape="rect", restitution=0.8)
    cfg = SimulationConfig(
        speed=25.0, angle=10.0, height=4.0, gravity=9.81,
        air_density=0.0, use_drag=False, use_magnus=False, targets=[shield],
    )
    res = simulate(cfg)
    assert len(res.target_hits) >= 1, "Снаряд должен удариться о вертикальный щит"
    assert res.vx[-1] < 0, f"После отскока от вертикального щита vx должно стать отрицательным ({res.vx[-1]})"

    # 2. Щит под 45° отражает горизонтальный выстрел вверх!
    ramp = TargetObject(id=1, x=10.0, y=5.0, width=4.0, height=0.6, angle=45.0,
                        shape="rect", restitution=0.95)
    cfg_ramp = SimulationConfig(
        speed=30.0, angle=0.0, height=5.0, gravity=0.0,
        air_density=0.0, use_drag=False, use_magnus=False, max_time=1.0, targets=[ramp],
    )
    res_ramp = simulate(cfg_ramp)
    assert len(res_ramp.target_hits) == 1
    assert res_ramp.vy[-1] > 20.0, f"Щит под 45° должен направить снаряд вверх (vy={res_ramp.vy[-1]})"

    # 3. Цепочка из двух мишеней: отражатель под 45° направляет снаряд вверх прямо в круглую мишень t2
    t1 = TargetObject(id=1, x=10.0, y=5.0, width=4.0, height=0.6, angle=45.0, shape="rect", restitution=0.95)
    t2 = TargetObject(id=2, x=10.0, y=12.0, width=4.0, height=4.0, shape="circle", restitution=0.9)
    cfg_chain = SimulationConfig(
        speed=30.0, angle=0.0, height=5.0, gravity=9.81,
        air_density=0.0, use_drag=False, use_magnus=False, targets=[t1, t2],
    )
    res_chain = simulate(cfg_chain)
    hit_ids = [h["target_id"] for h in res_chain.target_hits]
    assert 1 in hit_ids and 2 in hit_ids, f"Ожидались удары по обеим мишеням, получено {hit_ids}"

    # 4. Поглощающая мишень (e = 0)
    sticky = TargetObject(id=1, x=10.0, y=5.0, width=1.0, height=8.0, restitution=0.0)
    res_sticky = simulate(SimulationConfig(
        speed=25.0, angle=10.0, height=4.0, air_density=0.0, use_drag=False, targets=[sticky],
    ))
    assert "Попадание" in res_sticky.status

    # 5. Предпросмотр и сериализация JSON
    prev = simulate_preview(cfg_chain)
    assert len(prev.target_hits) >= 1
    restored = SimulationConfig.from_dict(cfg_chain.to_dict())
    assert len(restored.targets) == 2 and restored.targets[1].shape == "circle"
    print("✓ рикошеты от множества мишеней (щит, 45° отражатель, круг, цепочка, JSON) работают")


def test_forces_and_formulas():
    """compute_forces и shot_calculations возвращают точные согласованные формулы."""
    cfg = SimulationConfig(speed=30.0, angle=35.0, mass=0.5, diameter=0.1,
                           drag_coefficient=0.4, spin_rpm=1200, use_buoyancy=True)
    res = simulate(cfg)
    f0 = compute_forces(cfg, res.x[0], res.y[0], res.vx[0], res.vy[0])
    assert abs(f0["ax"] - res.ax[0]) < 1e-9 and abs(f0["ay"] - res.ay[0]) < 1e-9
    calc = shot_calculations(cfg, result=res, run_name="Тест #1")
    assert "Тест #1" in calc["title"] and "v<sub>0x</sub>" in calc["compact_html"]
    theory = build_theory_html(cfg, result=res, run_name="Тест #1")
    assert "Тест #1" in theory and "Рунге–Кутта 4" in theory
    print("✓ compute_forces, shot_calculations и build_theory_html согласованы")


if __name__ == "__main__":
    test_vacuum_analytic()
    test_time_interpolation_and_accelerations()
    test_integrators_agree()
    test_drag_reduces_range()
    test_magnus_lift()
    test_wind_and_target()
    test_bounces_and_bullet()
    test_config_validation()
    test_ground_surfaces_and_start_x()
    test_multiple_ricochet_targets()
    test_forces_and_formulas()
    print("\nВсе проверки движка пройдены.")
