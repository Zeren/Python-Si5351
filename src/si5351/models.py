"""Data models and exception hierarchy for Si5351 configuration and telemetry."""

from __future__ import annotations

from dataclasses import dataclass

from .registers import (
    MS67_MAX_DIV,
    MS67_MIN_DIV,
    PLL,
    VALID_R_DIVIDERS,
    ClockSource,
    DisableState,
    DriveStrength,
    SpreadSpectrumMode,
)


class Si5351Error(Exception):
    """Base exception for all Si5351 library errors."""


class FrequencyRangeError(Si5351Error, ValueError):
    """Raised when a requested frequency or divider lies outside hardware limits."""


class ConfigurationError(Si5351Error, ValueError):
    """Raised when a requested device feature or option is invalid for the variant."""


class TransportError(Si5351Error, OSError):
    """Raised when an I2C bus transaction fails or the bus is unavailable."""


@dataclass(frozen=True, slots=True)
class PllConfig:
    """Feedback Multisynth (MSNA / MSNB) divider parameters: ratio = a + b / c."""

    a: int
    b: int
    c: int
    vco_hz: float
    integer_mode: bool

    def __post_init__(self) -> None:
        if self.c <= 0:
            raise FrequencyRangeError(f"PLL denominator c must be > 0, got {self.c}")
        if not (0 <= self.b < self.c):
            raise FrequencyRangeError(
                f"PLL numerator b must satisfy 0 <= b < c, got {self.b}/{self.c}"
            )

    @property
    def p1(self) -> int:
        q = (128 * self.b) // self.c
        return 128 * self.a + q - 512

    @property
    def p2(self) -> int:
        q = (128 * self.b) // self.c
        return 128 * self.b - self.c * q

    @property
    def p3(self) -> int:
        return self.c


@dataclass(frozen=True, slots=True)
class MultiSynthConfig:
    """Output Multisynth (MS0-MS5 or MS6-MS7) and R divider parameters.

    For MS6/MS7 (``is_ms67=True``), ``d`` must be an even integer in 6..254,
    ``e == 0``, ``f == 1``, and ``p1`` encodes ``d`` directly per AN619 Section 4.1.2.
    """

    d: int
    e: int
    f: int
    r: int
    integer_mode: bool
    divby4: bool = False
    is_ms67: bool = False

    def __post_init__(self) -> None:
        if self.r not in VALID_R_DIVIDERS:
            raise FrequencyRangeError(f"R divider must be one of {VALID_R_DIVIDERS}, got {self.r}")
        if self.divby4:
            if self.is_ms67:
                raise ConfigurationError("DIVBY4 is not supported on MS6/MS7")
            if self.d != 4:
                raise FrequencyRangeError(f"divby4=True requires d=4, got d={self.d}")
            return
        if self.f <= 0:
            raise FrequencyRangeError(f"MS denominator f must be > 0, got {self.f}")
        if not (0 <= self.e < self.f):
            raise FrequencyRangeError(
                f"MS numerator e must satisfy 0 <= e < f, got {self.e}/{self.f}"
            )
        if self.is_ms67 and (
            self.e != 0 or self.d < MS67_MIN_DIV or self.d > MS67_MAX_DIV or self.d % 2 != 0
        ):
            raise FrequencyRangeError(
                f"MS6/MS7 divider must be an even integer in {MS67_MIN_DIV}..{MS67_MAX_DIV}, "
                f"got {self.d}"
            )

    @property
    def p1(self) -> int:
        if self.divby4:
            return 0
        if self.is_ms67:
            return self.d
        q = (128 * self.e) // self.f
        return 128 * self.d + q - 512

    @property
    def p2(self) -> int:
        if self.divby4 or self.is_ms67:
            return 0
        q = (128 * self.e) // self.f
        return 128 * self.e - self.f * q

    @property
    def p3(self) -> int:
        if self.divby4 or self.is_ms67:
            return 1
        return self.f


@dataclass(frozen=True, slots=True)
class SynthSolution:
    """Complete single-output synthesis solution (PLL + Multisynth + R divider)."""

    target_hz: float
    actual_hz: float
    error_hz: float
    pll: PllConfig
    multisynth: MultiSynthConfig

    @property
    def error_ppm(self) -> float:
        return (self.error_hz / self.target_hz) * 1e6 if self.target_hz else 0.0


@dataclass(frozen=True, slots=True)
class OutputOptions:
    """Output driver configuration flags for CLKx."""

    drive_strength: DriveStrength = DriveStrength.MA_8
    invert: bool = False
    clock_source: ClockSource = ClockSource.MS_OWN
    disable_state: DisableState = DisableState.LOW
    power_down: bool = False


@dataclass(frozen=True, slots=True)
class SpreadSpectrumConfig:
    """Spread spectrum parameters applied to PLLA (AN619 Section 5)."""

    mode: SpreadSpectrumMode
    amplitude_percent: float
    ssudp: int
    ssdn_p1: int
    ssdn_p2: int
    ssdn_p3: int
    ssup_p1: int
    ssup_p2: int
    ssup_p3: int


@dataclass(frozen=True, slots=True)
class DeviceStatus:
    """Decoded contents of Register 0 (Device Status)."""

    sys_init: bool
    lol_b: bool
    lol_a: bool
    los_clkin: bool
    los_xtal: bool
    rev_id: int
    raw: int


@dataclass(frozen=True, slots=True)
class OutputPlan:
    """Assigned PLL and synthesis configuration for one output channel."""

    output: int
    pll: PLL
    target_hz: float
    actual_hz: float
    error_hz: float
    multisynth: MultiSynthConfig
    phase_offset_deg: float = 0.0


@dataclass(frozen=True, slots=True)
class FrequencyPlan:
    """Multi-output frequency plan sharing PLLA and/or PLLB."""

    plla: PllConfig | None
    pllb: PllConfig | None
    outputs: dict[int, OutputPlan]
