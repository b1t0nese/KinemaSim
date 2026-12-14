from dataclasses import dataclass, field, asdict
from math import cos, hypot, pi, radians, sin, tan


INTEGRATORS = ("euler", "verlet", "rk4")
INTEGRATOR_NAMES = {"euler": "Эйлер", "verlet": "Верле", "rk4": "Рунге–Кутта 4"}
GROUND_TYPES = ("slope", "hill", "step")
GROUND_TYPE_NAMES = {
    "slope": "Ровная / наклонная",
    "hill": "Холмы (синусоида)",
    "step": "Уступ / ступень",
}
TARGET_SHAPES = ("rect", "circle")
TARGET_SHAPE_NAMES = {"rect": "Щит / стена", "circle": "Круглая мишень"}
SOUND_SPEED = 340.29  # скорость звука при 15 °C на уровне моря, м/с


@dataclass
class TargetObject:
    """Интерактивная мишень / препятствие, от которого снаряд рикошетит."""
    id: int = 1
    x: float = 20.0           # координата центра X, м
    y: float = 5.0            # координата центра Y, м
    width: float = 1.2        # ширина (или диаметр для circle), м
    height: float = 4.0       # высота (для rect), м
    angle: float = 0.0        # поворот против часовой стрелки, градусы
    shape: str = "rect"       # rect | circle
    restitution: float = 0.8  # коэффициент восстановления при отскоке (0..1)
    enabled: bool = True
    name: str = ""

    def __post_init__(self):
        if self.shape not in TARGET_SHAPES:
            raise ValueError(f"Неизвестная форма мишени: {self.shape}")
        if self.width <= 0:
            raise ValueError(f"Ширина мишени должна быть больше 0 ({self.width})")
        if self.height <= 0:
            raise ValueError(f"Высота мишени должна быть больше 0 ({self.height})")
        if not (0.0 <= self.restitution <= 1.0):
            raise ValueError(f"Упругость мишени должна быть в диапазоне [0, 1] ({self.restitution})")
        if not self.name:
            prefix = "Щит" if self.shape == "rect" else "Круг"
            self.name = f"{prefix} {self.id}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TargetObject":
        if not isinstance(data, dict):
            raise ValueError("Описание мишени должно быть JSON-объектом")
        valid_fields = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in valid_fields})

    def copy(self) -> "TargetObject":
        return TargetObject(**asdict(self))


@dataclass
class SimulationConfig:
    """Все параметры одного запуска снаряда.

    Единицы измерения — СИ: метры, секунды, килограммы, углы в градусах,
    обороты задаются в об/мин.
    """
    # Снаряд
    mass: float = 0.45          # масса, кг
    diameter: float = 0.22      # диаметр (снаряд считается шаром), м
    drag_coefficient: float = 0.25  # коэффициент лобового сопротивления Cd
    spin_rpm: float = 0.0       # вращение, об/мин (>0 — backspin, подъёмная сила)

    # Параметры запуска
    speed: float = 25.0         # начальная скорость, м/с
    angle: float = 45.0         # угол к горизонту, градусы (-180..180)
    height: float = 0.0         # начальная высота над землёй, м
    start_x: float = 0.0        # начальная координата X, м

    # Окружающая среда
    gravity: float = 9.81       # ускорение свободного падения, м/с²
    air_density: float = 1.225  # плотность воздуха у земли, кг/м³
    density_scale_height: float = 8400.0  # высота однородной атмосферы, м
    wind_speed: float = 0.0     # скорость ветра, м/с (>0 — попутный, <0 — встречный)

    # Поверхность земли
    ground_type: str = "slope"      # slope | hill | step
    ground_slope_deg: float = 0.0   # угол наклона земли, градусы (-60..60)
    ground_amplitude: float = 2.0   # амплитуда холмов / высота ступени, м
    ground_wavelength: float = 30.0 # период холмов / позиция ступени по X, м

    # Физическая модель
    integrator: str = "rk4"     # euler | verlet | rk4
    dt: float = 0.001           # шаг интегрирования, с
    auto_dt: bool = True        # подбирать шаг автоматически
    max_time: float = 120.0     # предел времени симуляции, с
    use_drag: bool = True       # сопротивление воздуха
    use_magnus: bool = True     # эффект Магнуса (подъёмная сила от вращения)
    use_buoyancy: bool = False  # сила Архимеда
    use_bounces: bool = False   # отскоки от земли
    restitution: float = 0.5    # коэффициент восстановления при отскоке (0..1)
    max_bounces: int = 8        # максимум отскоков

    # Контрольная вертикальная плоскость (классическая мишень)
    target_enabled: bool = False
    target_distance: float = 100.0  # дистанция до цели, м
    target_height: float = 1.0      # высота центра цели, м
    target_size: float = 0.5        # размер (высота) мишени, м

    # Интерактивные мишени / препятствия с рикошетом
    targets: list[TargetObject] = field(default_factory=list)

    def __post_init__(self):
        if self.integrator not in INTEGRATORS:
            raise ValueError(f"Неизвестный интегратор: {self.integrator}")
        if self.ground_type not in GROUND_TYPES:
            raise ValueError(f"Неизвестный тип поверхности: {self.ground_type}")
        if not (-60.0 <= self.ground_slope_deg <= 60.0):
            raise ValueError(f"Угол наклона земли должен быть в [-60°, 60°] ({self.ground_slope_deg})")
        if self.ground_type == "hill" and abs(self.ground_wavelength) < 0.1:
            raise ValueError(f"Период холмов должен быть не меньше 0.1 м ({self.ground_wavelength})")
        if self.mass <= 0:
            raise ValueError(f"Масса должна быть больше 0 (получено {self.mass})")
        if self.diameter < 0:
            raise ValueError(f"Диаметр не может быть отрицательным (получено {self.diameter})")
        if self.drag_coefficient < 0:
            raise ValueError(f"Коэффициент сопротивления Cd не может быть отрицательным ({self.drag_coefficient})")
        if self.gravity < 0:
            raise ValueError(f"Гравитация не может быть отрицательной ({self.gravity})")
        if self.air_density < 0:
            raise ValueError(f"Плотность воздуха не может быть отрицательной ({self.air_density})")
        if self.density_scale_height <= 0:
            raise ValueError(f"Высота однородной атмосферы должна быть больше 0 ({self.density_scale_height})")
        if self.dt <= 0:
            raise ValueError(f"Шаг Δt должен быть больше 0 ({self.dt})")
        if self.max_time <= 0:
            raise ValueError(f"Предел времени должен быть больше 0 ({self.max_time})")
        if not (0.0 <= self.restitution <= 1.0):
            raise ValueError(f"Коэффициент восстановления должен быть в диапазоне [0, 1] ({self.restitution})")
        if self.max_bounces < 0:
            raise ValueError(f"Максимум отскоков не может быть отрицательным ({self.max_bounces})")
        if self.target_size <= 0:
            raise ValueError(f"Размер мишени должен быть больше 0 ({self.target_size})")

        normalized_targets: list[TargetObject] = []
        for item in self.targets:
            if isinstance(item, TargetObject):
                normalized_targets.append(item.copy())
            elif isinstance(item, dict):
                normalized_targets.append(TargetObject.from_dict(item))
            else:
                raise ValueError(f"Некорректный объект мишени: {item!r}")
        self.targets = normalized_targets

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "SimulationConfig":
        if not isinstance(data, dict):
            raise ValueError("Файл настроек должен содержать JSON-объект")
        valid_fields = set(cls.__dataclass_fields__)
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        if "targets" in filtered and isinstance(filtered["targets"], list):
            filtered["targets"] = [
                t if isinstance(t, TargetObject) else TargetObject.from_dict(t)
                for t in filtered["targets"]
            ]
        return cls(**filtered)

    @property
    def cross_section_area(self) -> float:
        """Площадь поперечного сечения шара, м²."""
        radius = self.diameter / 2
        return pi * radius * radius

    @property
    def volume(self) -> float:
        """Объём шара, м³ (нужен для силы Архимеда)."""
        radius = self.diameter / 2
        return 4 / 3 * pi * radius ** 3

    def ground_y(self, x: float) -> float:
        """Высота поверхности земли в точке x."""
        base = x * tan(radians(self.ground_slope_deg)) if self.ground_slope_deg != 0.0 else 0.0
        if self.ground_type == "hill":
            period = max(abs(self.ground_wavelength), 0.1)
            return base + self.ground_amplitude * sin(2.0 * pi * x / period)
        if self.ground_type == "step":
            return base + (self.ground_amplitude if x >= self.ground_wavelength else 0.0)
        return base

    def ground_normal(self, x: float) -> tuple[float, float]:
        """Единичная внешняя нормаль (направленная вверх) к поверхности земли в точке x."""
        slope = tan(radians(self.ground_slope_deg)) if self.ground_slope_deg != 0.0 else 0.0
        if self.ground_type == "hill":
            period = max(abs(self.ground_wavelength), 0.1)
            slope += self.ground_amplitude * (2.0 * pi / period) * cos(2.0 * pi * x / period)
        inv_len = 1.0 / hypot(slope, 1.0)
        return -slope * inv_len, inv_len

    def launch_y(self) -> float:
        """Абсолютная координата Y точки запуска: высота height над землёй в start_x."""
        return self.ground_y(self.start_x) + self.height

    def is_flat_ground(self) -> bool:
        return (self.ground_type == "slope" and abs(self.ground_slope_deg) < 1e-9)

    def suggest_dt(self) -> float:
        """Автоматический шаг: за шаг снаряд смещается не более чем на ~1/40 диаметра,
        но не мельче 100 мкс — точности РК4 этого хватает с запасом, а чистый Python
        при меньших шагах считает секунды (притормаживает интерфейс)."""
        flow_time = self.diameter / max(self.speed, 0.1)
        dt = flow_time / 40
        return min(max(dt, 1e-4), 0.005)
