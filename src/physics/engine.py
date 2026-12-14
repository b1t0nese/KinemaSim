"""Численный движок симуляции: сила тяжести, сопротивление воздуха (квадратичное,
с моделью плотности атмосферы по высоте), ветер, эффект Магнуса, сила Архимеда,
рельефная/наклонная поверхность земли, рикошеты от множества мишеней и три интегратора
(Эйлер, Верле, Рунге–Кутта 4)."""

from dataclasses import dataclass, field
from math import atan2, cos, degrees, exp, hypot, pi, radians, sin, sqrt, tan

from .config import SimulationConfig, TargetObject

MAX_STEPS = 2_000_000      # защита от зависания при крошечном dt
MAX_TARGET_HITS = 60       # защита от бесконечных рикошетов между близкими стенами
BOUNCE_STOP_SPEED = 0.4    # м/с: ниже — снаряд считается остановившимся на земле
PREVIEW_MAX_STEPS = 800    # лимит шагов для быстрого предпросмотра при перетаскивании


@dataclass
class SimulationResult:
    """Результат одного запуска: траектория и вычисленные итоги."""
    config: SimulationConfig
    t: list = field(default_factory=list)
    x: list = field(default_factory=list)
    y: list = field(default_factory=list)
    vx: list = field(default_factory=list)
    vy: list = field(default_factory=list)
    ax: list = field(default_factory=list)
    ay: list = field(default_factory=list)
    bounces: list = field(default_factory=list)       # точки отскоков от земли (t, x, y)
    target_hits: list = field(default_factory=list)   # рикошеты от интерактивных мишеней
    dt: float = 0.001
    status: str = ""       # чем закончилась симуляция
    flight_time: float = 0.0
    results: dict = field(default_factory=dict)

    def speed_at(self, index: int) -> float:
        return hypot(self.vx[index], self.vy[index])

    def accel_at(self, index: int) -> float:
        return hypot(self.ax[index], self.ay[index])

    def time_index(self, time: float) -> int:
        """Индекс точки, ближайшей к заданному времени (бинарный поиск)."""
        if not self.t:
            return 0
        lo, hi = 0, len(self.t) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if self.t[mid] < time:
                lo = mid + 1
            else:
                hi = mid
        if lo > 0 and abs(self.t[lo - 1] - time) < abs(self.t[lo] - time):
            lo -= 1
        return lo


class _Physics:
    """Силы, действующие на снаряд, в одинаковой форме для всех интеграторов."""

    def __init__(self, config: SimulationConfig):
        self.cfg = config
        self.g = config.gravity
        self.wind = config.wind_speed
        self.area = config.cross_section_area
        self.spin = config.spin_rpm / 60.0 * 2.0 * pi  # рад/с
        self.radius = config.diameter / 2.0
        self.volume = config.volume
        self.mass = config.mass

    def air_density(self, height: float) -> float:
        """Плотность воздуха на высоте: экспоненциальная модель атмосферы."""
        if self.cfg.air_density <= 0.0:
            return 0.0
        h_clamped = max(height, -1000.0)
        return self.cfg.air_density * exp(-max(h_clamped, 0.0) / self.cfg.density_scale_height)

    def forces_breakdown(self, x: float, y: float, vx: float, vy: float) -> dict:
        """Детальная раскладка всех сил и ускорений в точке (x, y) со скоростью (vx, vy)."""
        rho = self.air_density(y)
        rvx, rvy = vx - self.wind, vy
        rel_speed = hypot(rvx, rvy)

        fg_x, fg_y = 0.0, -self.mass * self.g
        fd_x, fd_y = 0.0, 0.0
        fm_x, fm_y = 0.0, 0.0
        fb_x, fb_y = 0.0, 0.0
        cl = 0.0
        spin_ratio = 0.0

        if rel_speed > 1e-9 and rho > 0.0:
            if self.cfg.use_drag:
                q_drag = 0.5 * rho * self.cfg.drag_coefficient * self.area * rel_speed
                fd_x = -q_drag * rvx
                fd_y = -q_drag * rvy
            if self.cfg.use_magnus and abs(self.spin) > 1e-9:
                spin_ratio = abs(self.spin) * self.radius / rel_speed
                cl = min(spin_ratio / (2.0 + spin_ratio), 0.45)
                fm_mag = 0.5 * rho * cl * self.area * rel_speed * rel_speed
                nx, ny = -rvy / rel_speed, rvx / rel_speed
                if self.spin < 0:
                    nx, ny = -nx, -ny
                fm_x = fm_mag * nx
                fm_y = fm_mag * ny

        if self.cfg.use_buoyancy and rho > 0.0:
            fb_y = rho * self.g * self.volume

        fx = fg_x + fd_x + fm_x + fb_x
        fy = fg_y + fd_y + fm_y + fb_y
        return {
            "rho": rho,
            "rel_speed": rel_speed,
            "spin_ratio": spin_ratio,
            "cl": cl,
            "fg": abs(fg_y), "fg_x": fg_x, "fg_y": fg_y,
            "fd": hypot(fd_x, fd_y), "fd_x": fd_x, "fd_y": fd_y,
            "fm": hypot(fm_x, fm_y), "fm_x": fm_x, "fm_y": fm_y,
            "fb": abs(fb_y), "fb_x": fb_x, "fb_y": fb_y,
            "fx": fx, "fy": fy,
            "ax": fx / self.mass, "ay": fy / self.mass,
        }

    def acceleration(self, x: float, y: float, vx: float, vy: float) -> tuple[float, float]:
        """Суммарное ускорение снаряда в точке (x, y) со скоростью (vx, vy)."""
        ax, ay = 0.0, -self.g
        rvx, rvy = vx - self.wind, vy  # скорость относительно воздуха
        speed = hypot(rvx, rvy)
        rho = self.air_density(y)

        if speed > 1e-9 and rho > 0.0:
            # Квадратичное сопротивление: F = -0.5 ρ Cd A |v|² v̂
            if self.cfg.use_drag:
                drag_factor = 0.5 * rho * self.cfg.drag_coefficient * self.area * speed / self.mass
                ax -= drag_factor * rvx
                ay -= drag_factor * rvy
            # Эффект Магнуса: F = 0.5 ρ Cl A |v|² n̂, n̂ перпендикулярно скорости
            if self.cfg.use_magnus and abs(self.spin) > 1e-9:
                spin_ratio = abs(self.spin) * self.radius / speed
                lift_coeff = min(spin_ratio / (2.0 + spin_ratio), 0.45)
                magnus_factor = 0.5 * rho * lift_coeff * self.area * speed * speed / self.mass
                nx, ny = -rvy / speed, rvx / speed  # поворот v̂ на +90° (backspin — вверх)
                if self.spin < 0:  # topspin — сила в противоположную сторону
                    nx, ny = -nx, -ny
                ax += magnus_factor * nx
                ay += magnus_factor * ny
        # Сила Архимеда: F = ρ g V, направлена вверх
        if self.cfg.use_buoyancy and rho > 0.0:
            ay += rho * self.g * self.volume / self.mass
        return ax, ay


def compute_forces(config: SimulationConfig, x: float, y: float,
                   vx: float, vy: float) -> dict:
    """Публичный расчёт всех действующих сил в заданном состоянии."""
    return _Physics(config).forces_breakdown(x, y, vx, vy)


def _step_euler(p: _Physics, state: tuple, dt: float) -> tuple:
    """Симплектический (полунеявный) Эйлер: сначала скорость, затем координата."""
    x, y, vx, vy = state
    ax, ay = p.acceleration(x, y, vx, vy)
    vx_new = vx + ax * dt
    vy_new = vy + ay * dt
    return x + vx_new * dt, y + vy_new * dt, vx_new, vy_new


def _step_verlet(p: _Physics, state: tuple, dt: float) -> tuple:
    """Скоростной Верле (Velocity Verlet) с предиктором скорости для сил, зависящих от v."""
    x, y, vx, vy = state
    ax, ay = p.acceleration(x, y, vx, vy)
    x_new = x + vx * dt + 0.5 * ax * dt * dt
    y_new = y + vy * dt + 0.5 * ay * dt * dt
    # Предиктор скорости на t + dt обеспечивает 2-й порядок точности и при сопротивлении
    ax_new, ay_new = p.acceleration(x_new, y_new, vx + ax * dt, vy + ay * dt)
    vx_new = vx + 0.5 * (ax + ax_new) * dt
    vy_new = vy + 0.5 * (ay + ay_new) * dt
    return x_new, y_new, vx_new, vy_new


def _step_rk4(p: _Physics, state: tuple, dt: float) -> tuple:
    """Классический Рунге–Кутта 4-го порядка: максимальная точность."""
    def deriv(s):
        return s[2], s[3], *p.acceleration(s[0], s[1], s[2], s[3])

    k1 = deriv(state)
    s2 = tuple(state[i] + 0.5 * dt * k1[i] for i in range(4))
    k2 = deriv(s2)
    s3 = tuple(state[i] + 0.5 * dt * k2[i] for i in range(4))
    k3 = deriv(s3)
    s4 = tuple(state[i] + dt * k3[i] for i in range(4))
    k4 = deriv(s4)
    return tuple(state[i] + dt / 6.0 * (k1[i] + 2.0 * k2[i] + 2.0 * k3[i] + k4[i]) for i in range(4))


_STEPS = {"euler": _step_euler, "verlet": _step_verlet, "rk4": _step_rk4}


def _lerp(a: float, b: float, f: float) -> float:
    return a + (b - a) * f


# ─── Непрерывное обнаружение столкновений ────────────────────────────

def _intersect_segment_rect(x0: float, y0: float, x1: float, y1: float,
                            target: TargetObject, radius: float):
    """Пересечение отрезка (x0,y0)->(x1,y1) с повёрнутым прямоугольником (расширенным на radius).
    Возвращает (f, nx, ny) или None."""
    theta = radians(target.angle)
    c, s = cos(theta), sin(theta)

    dx0, dy0 = x0 - target.x, y0 - target.y
    lx0 = dx0 * c + dy0 * s
    ly0 = -dx0 * s + dy0 * c

    dx1, dy1 = x1 - target.x, y1 - target.y
    lx1 = dx1 * c + dy1 * s
    ly1 = -dx1 * s + dy1 * c

    dlx = lx1 - lx0
    dly = ly1 - ly0
    hw = target.width * 0.5 + radius
    hh = target.height * 0.5 + radius

    t_min = -1e30
    t_max = 1e30
    hit_nx, hit_ny = 0.0, 0.0

    # Проверка X-слаба [-hw, hw]
    if abs(dlx) < 1e-12:
        if lx0 < -hw or lx0 > hw:
            return None
    else:
        tx1 = (-hw - lx0) / dlx
        tx2 = (hw - lx0) / dlx
        if tx1 <= tx2:
            t_enter_x, t_exit_x, nx_x = tx1, tx2, -1.0
        else:
            t_enter_x, t_exit_x, nx_x = tx2, tx1, 1.0
        if t_enter_x > t_min:
            t_min = t_enter_x
            hit_nx, hit_ny = nx_x, 0.0
        t_max = min(t_max, t_exit_x)

    # Проверка Y-слаба [-hh, hh]
    if abs(dly) < 1e-12:
        if ly0 < -hh or ly0 > hh:
            return None
    else:
        ty1 = (-hh - ly0) / dly
        ty2 = (hh - ly0) / dly
        if ty1 <= ty2:
            t_enter_y, t_exit_y, ny_y = ty1, ty2, -1.0
        else:
            t_enter_y, t_exit_y, ny_y = ty2, ty1, 1.0
        if t_enter_y > t_min:
            t_min = t_enter_y
            hit_nx, hit_ny = 0.0, ny_y
        t_max = min(t_max, t_exit_y)

    if t_min <= t_max and 0.0 <= t_min <= 1.0:
        if dlx * hit_nx + dly * hit_ny < 0.0:
            # Обратный поворот локальной нормали в мировые координаты
            nx = hit_nx * c - hit_ny * s
            ny = hit_nx * s + hit_ny * c
            return t_min, nx, ny
    return None


def _intersect_segment_circle(x0: float, y0: float, x1: float, y1: float,
                              target: TargetObject, radius: float):
    """Пересечение отрезка (x0,y0)->(x1,y1) с круглой мишенью (R = width/2 + radius)."""
    r_eff = target.width * 0.5 + radius
    fx, fy = x0 - target.x, y0 - target.y
    dx, dy = x1 - x0, y1 - y0
    a = dx * dx + dy * dy
    if a < 1e-18:
        return None
    b = 2.0 * (fx * dx + fy * dy)
    c = fx * fx + fy * fy - r_eff * r_eff
    disc = b * b - 4.0 * a * c
    if disc < 0.0:
        return None
    sqrt_d = sqrt(disc)
    t_hit = (-b - sqrt_d) / (2.0 * a)
    if 0.0 <= t_hit <= 1.0:
        hx = x0 + t_hit * dx
        hy = y0 + t_hit * dy
        nx = (hx - target.x) / r_eff
        ny = (hy - target.y) / r_eff
        if dx * nx + dy * ny < 0.0:
            return t_hit, nx, ny
    return None


def _intersect_segment_ground(x0: float, y0: float, x1: float, y1: float,
                              cfg: SimulationConfig):
    """Пересечение отрезка с поверхностью земли (наклон, холмы или вертикальная стенка ступени).
    Возвращает (f, x_hit, y_hit, nx, ny, is_wall) или None."""
    best = None

    # 1. Вертикальная стенка ступени
    if cfg.ground_type == "step" and abs(cfg.ground_amplitude) > 1e-9:
        sx = cfg.ground_wavelength
        if (x0 < sx <= x1) or (x1 <= sx < x0):
            dx = x1 - x0
            if abs(dx) > 1e-12:
                f_wall = (sx - x0) / dx
                y_wall = _lerp(y0, y1, f_wall)
                base_s = sx * tan(radians(cfg.ground_slope_deg)) if cfg.ground_slope_deg != 0.0 else 0.0
                y_lo = min(base_s, base_s + cfg.ground_amplitude)
                y_hi = max(base_s, base_s + cfg.ground_amplitude)
                if y_lo <= y_wall <= y_hi:
                    nx = -1.0 if dx > 0 else 1.0
                    # Если до стенки снаряд летел над нижней поверхностью — удар именно о стенку
                    if y0 >= cfg.ground_y(x0):
                        return (f_wall, sx, y_wall, nx, 0.0, True)
                    best = (f_wall, sx, y_wall, nx, 0.0, True)

    # 2. Поверхность земли y_ground(x)
    g1 = cfg.ground_y(x1)
    if y1 < g1:
        g0 = cfg.ground_y(x0)
        d0 = y0 - g0
        d1 = y1 - g1
        if cfg.ground_type == "slope":
            f_g = d0 / (d0 - d1) if d0 != d1 else 0.5
            f_g = min(max(f_g, 0.0), 1.0)
        else:
            if d0 <= 0.0:
                f_g = 0.0
            else:
                lo, hi = 0.0, 1.0
                for _ in range(14):
                    mid = 0.5 * (lo + hi)
                    xm = _lerp(x0, x1, mid)
                    ym = _lerp(y0, y1, mid)
                    if ym >= cfg.ground_y(xm):
                        lo = mid
                    else:
                        hi = mid
                f_g = 0.5 * (lo + hi)
        xh = _lerp(x0, x1, f_g)
        yh = cfg.ground_y(xh)
        nx, ny = cfg.ground_normal(xh)
        cand = (f_g, xh, yh, nx, ny, False)
        if best is None or cand[0] < best[0]:
            best = cand

    return best


def _run_simulation(config: SimulationConfig, dt: float, max_steps: int) -> SimulationResult:
    """Основной цикл интегрирования с обработкой мишеней и рельефа земли."""
    physics = _Physics(config)
    step = _STEPS[config.integrator]
    radius = config.diameter * 0.5
    active_targets = [t for t in config.targets if t.enabled]

    result = SimulationResult(config=config, dt=dt)
    y_start = config.launch_y()
    state = (config.start_x, y_start,
             config.speed * cos(radians(config.angle)),
             config.speed * sin(radians(config.angle)))
    t = 0.0
    bounces_done = 0
    target_hits_done = 0

    ax0, ay0 = physics.acceleration(*state)
    result.t.append(t); result.x.append(state[0]); result.y.append(state[1])
    result.vx.append(state[2]); result.vy.append(state[3])
    result.ax.append(ax0); result.ay.append(ay0)

    steps = min(int(config.max_time / dt) + 2, max_steps)
    for _ in range(steps):
        next_state = step(physics, state, dt)
        t_next = t + dt
        x0, y0, vx0, vy0 = state
        x1, y1, vx1, vy1 = next_state

        # Проверяем столкновения со всеми активными мишенями
        best_target = None  # (f, target, nx, ny)
        if active_targets:
            for target in active_targets:
                if target.shape == "circle":
                    hit = _intersect_segment_circle(x0, y0, x1, y1, target, radius)
                else:
                    hit = _intersect_segment_rect(x0, y0, x1, y1, target, radius)
                if hit is not None:
                    f_t, nx_t, ny_t = hit
                    if best_target is None or f_t < best_target[0]:
                        best_target = (f_t, target, nx_t, ny_t)

        # Проверяем столкновение с землёй
        ground_hit = _intersect_segment_ground(x0, y0, x1, y1, config)

        # Выбираем самое раннее событие на шаге
        event_is_target = False
        event_is_ground = False
        if best_target is not None and ground_hit is not None:
            if best_target[0] <= ground_hit[0]:
                event_is_target = True
            else:
                event_is_ground = True
        elif best_target is not None:
            event_is_target = True
        elif ground_hit is not None:
            event_is_ground = True

        # ─── Столкновение с интерактивной мишенью (рикошет) ───
        if event_is_target:
            f_t, target, nx, ny = best_target
            t_hit = _lerp(t, t_next, f_t)
            x_hit = _lerp(x0, x1, f_t)
            y_hit = _lerp(y0, y1, f_t)
            vx_hit = _lerp(vx0, vx1, f_t)
            vy_hit = _lerp(vy0, vy1, f_t)
            ax_hit, ay_hit = physics.acceleration(x_hit, y_hit, vx_hit, vy_hit)

            if t_hit > result.t[-1] + 1e-12:
                result.t.append(t_hit); result.x.append(x_hit); result.y.append(y_hit)
                result.vx.append(vx_hit); result.vy.append(vy_hit)
                result.ax.append(ax_hit); result.ay.append(ay_hit)

            # Отражение скорости относительно нормали (nx, ny)
            tx, ty = -ny, nx
            v_n = vx_hit * nx + vy_hit * ny
            v_t = vx_hit * tx + vy_hit * ty
            speed_in = hypot(vx_hit, vy_hit)
            v_n_new = -target.restitution * v_n
            v_t_new = 0.98 * v_t if target.restitution > 0.0 else 0.0
            vx_new = v_n_new * nx + v_t_new * tx
            vy_new = v_n_new * ny + v_t_new * ty
            speed_out = hypot(vx_new, vy_new)

            target_hits_done += 1
            result.target_hits.append({
                "target_id": target.id,
                "target_name": target.name,
                "t": t_hit,
                "x": x_hit,
                "y": y_hit,
                "speed_in": speed_in,
                "speed_out": speed_out,
                "nx": nx,
                "ny": ny,
            })

            if target.restitution == 0.0:
                result.flight_time = t_hit
                result.status = f"Попадание в «{target.name}»"
                break

            if target_hits_done >= MAX_TARGET_HITS:
                result.flight_time = t_hit
                result.status = "Достигнут лимит рикошетов"
                break

            eps = max(1e-5, radius * 1e-3)
            state = (x_hit + nx * eps, y_hit + ny * eps, vx_new, vy_new)
            t = t_hit
            continue

        # ─── Столкновение с землёй ───
        if event_is_ground:
            f_g, x_hit, y_hit, nx, ny, is_wall = ground_hit
            t_hit = _lerp(t, t_next, f_g)
            vx_hit = _lerp(vx0, vx1, f_g)
            vy_hit = _lerp(vy0, vy1, f_g)
            ax_hit, ay_hit = physics.acceleration(x_hit, y_hit, vx_hit, vy_hit)

            if t_hit > result.t[-1] + 1e-12:
                result.t.append(t_hit); result.x.append(x_hit); result.y.append(y_hit)
                result.vx.append(vx_hit); result.vy.append(vy_hit)
                result.ax.append(ax_hit); result.ay.append(ay_hit)

            # Отражение относительно нормали поверхности земли
            tx, ty = ny, -nx  # касательная вправо вдоль склона (для ровной земли (1, 0))
            v_n = vx_hit * nx + vy_hit * ny
            v_t = vx_hit * tx + vy_hit * ty
            v_n_after = -v_n * config.restitution

            if (config.use_bounces and bounces_done < config.max_bounces
                    and v_n < 0.0 and v_n_after > BOUNCE_STOP_SPEED):
                bounces_done += 1
                result.bounces.append((t_hit, x_hit, y_hit))
                v_t_after = v_t * 0.98
                vx_after = v_t_after * tx + v_n_after * nx
                vy_after = v_t_after * ty + v_n_after * ny
                eps = 1e-6
                state = (x_hit + nx * eps, y_hit + ny * eps, vx_after, vy_after)
                t = t_hit
                continue

            result.flight_time = t_hit
            result.status = "Столкновение с уступом" if is_wall else "Приземление"
            break

        # ─── Предел времени ───
        if t_next >= config.max_time:
            if t_next > config.max_time and t_next > t:
                f = (config.max_time - t) / (t_next - t)
                x1 = _lerp(x0, x1, f); y1 = _lerp(y0, y1, f)
                vx1 = _lerp(vx0, vx1, f); vy1 = _lerp(vy0, vy1, f)
                t_next = config.max_time
            result.t.append(t_next); result.x.append(x1); result.y.append(y1)
            result.vx.append(vx1); result.vy.append(vy1)
            ax, ay = physics.acceleration(x1, y1, vx1, vy1)
            result.ax.append(ax); result.ay.append(ay)
            result.flight_time = t_next
            result.status = "Достигнут предел времени"
            break

        state = next_state
        t = t_next
        result.t.append(t); result.x.append(x1); result.y.append(y1)
        result.vx.append(vx1); result.vy.append(vy1)
        ax, ay = physics.acceleration(x1, y1, vx1, vy1)
        result.ax.append(ax); result.ay.append(ay)
    else:
        result.flight_time = result.t[-1] if result.t else 0.0
        result.status = "Достигнут лимит шагов"

    _compute_results(result)
    return result


def simulate(config: SimulationConfig) -> SimulationResult:
    """Полная высокоточная симуляция от запуска до падения (или предела времени)."""
    dt = config.suggest_dt() if config.auto_dt else config.dt
    dt = min(max(dt, 1e-6), 0.1)
    return _run_simulation(config, dt, MAX_STEPS)


def simulate_preview(config: SimulationConfig) -> SimulationResult:
    """Быстрый предпросмотр (< 1 мс) для плавного отображения при перетаскивании в поле."""
    # Оцениваем длительность полёта в вакууме для подбора комфортного шага
    rad = radians(config.angle)
    vy0 = config.speed * sin(rad)
    g = max(config.gravity, 0.1)
    t_est = max((vy0 + sqrt(max(vy0 * vy0 + 2.0 * g * max(config.height, 0.0), 0.0))) / g, 0.5)
    t_est = min(t_est * 2.5, config.max_time)
    dt = max(t_est / 320.0, config.suggest_dt() * 3.0, 0.004)
    dt = min(dt, 0.05)
    preview_cfg = SimulationConfig(**config.to_dict())
    preview_cfg.integrator = "rk4"
    return _run_simulation(preview_cfg, dt, PREVIEW_MAX_STEPS)


def _compute_results(result: SimulationResult):
    """Сводка полёта: дальность, высота, апогей, скорость падения, цели, рикошеты и т.д."""
    cfg = result.config
    t, x, y, vx, vy = result.t, result.x, result.y, result.vx, result.vy
    if not t:
        return

    apogee_index = max(range(len(y)), key=y.__getitem__)
    impact_speed = hypot(vx[-1], vy[-1])
    impact_angle = degrees(atan2(-vy[-1], abs(vx[-1]))) if (vx[-1] != 0 or vy[-1] != 0) else 0.0
    max_accel = max((hypot(result.ax[i], result.ay[i]) for i in range(len(result.ax))), default=0.0)
    max_speed = max((hypot(vx[i], vy[i]) for i in range(len(vx))), default=0.0)

    horiz_range = x[-1] - cfg.start_x
    slope_dist = hypot(x[-1] - cfg.start_x, y[-1] - y[0])

    results = {
        "range": horiz_range,
        "slope_distance": slope_dist,
        "end_x": x[-1],
        "end_y": y[-1],
        "flight_time": result.flight_time,
        "max_height": y[apogee_index],
        "apogee_time": t[apogee_index],
        "apogee_distance": x[apogee_index],
        "impact_speed": impact_speed,
        "impact_angle": impact_angle,
        "impact_energy": cfg.mass * impact_speed ** 2 / 2.0,
        "max_speed": max_speed,
        "max_accel": max_accel,
        "bounces": len(result.bounces),
        "target_hits_count": len(result.target_hits),
        "targets_hit_unique": len({h["target_id"] for h in result.target_hits}),
    }

    if cfg.target_enabled:
        target = _check_target(result)
        results.update(target)

    # Аналитическая дальность в вакууме (с учётом угла наклона поверхности земли)
    if cfg.gravity > 0:
        rad = radians(cfg.angle)
        vx0, vy0 = cfg.speed * cos(rad), cfg.speed * sin(rad)
        tan_s = tan(radians(cfg.ground_slope_deg)) if cfg.ground_slope_deg != 0.0 else 0.0
        v_eff = vy0 - vx0 * tan_s
        disc = v_eff * v_eff + 2.0 * cfg.gravity * cfg.height
        t_vac = max((v_eff + sqrt(max(disc, 0.0))) / cfg.gravity, 0.0)
        results["vacuum_time"] = t_vac
        results["vacuum_range"] = vx0 * t_vac
        results["vacuum_max_height"] = cfg.launch_y() + (vy0 * vy0 / (2.0 * cfg.gravity) if vy0 > 0 else 0.0)
    else:
        results["vacuum_time"] = 0.0
        results["vacuum_range"] = 0.0
        results["vacuum_max_height"] = cfg.launch_y()

    results["drag_loss"] = max(results["vacuum_range"] - results["range"], 0.0)
    results["range_delta"] = results["range"] - results["vacuum_range"]
    result.results = results


def _check_target(result: SimulationResult) -> dict:
    """Проверка попадания в контрольную вертикальную плоскость при первом пересечении."""
    cfg = result.config
    for i in range(1, len(result.x)):
        if result.x[i - 1] < cfg.target_distance <= result.x[i]:
            f = (cfg.target_distance - result.x[i - 1]) / (result.x[i] - result.x[i - 1])
            y_cross = _lerp(result.y[i - 1], result.y[i], f)
            t_cross = _lerp(result.t[i - 1], result.t[i], f)
            v_cross = hypot(_lerp(result.vx[i - 1], result.vx[i], f),
                            _lerp(result.vy[i - 1], result.vy[i], f))
            deviation = y_cross - cfg.target_height
            hit = abs(deviation) <= cfg.target_size / 2.0
            return {
                "target_hit": hit,
                "target_deviation": deviation,
                "target_time": t_cross,
                "target_speed": v_cross,
                "target_y": y_cross,
            }
    return {"target_hit": False, "target_deviation": None,
            "target_time": None, "target_speed": None, "target_y": None}
