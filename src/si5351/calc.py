"""Exact frequency synthesis calculations for Si5351A/B/C-B (zero third-party deps).

Uses ``fractions.Fraction`` and exact integer arithmetic to satisfy AN619 equations
without floating-point rounding drift or the fixed ``c = 1048575`` truncation error.
"""

from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction

from .models import (
    ConfigurationError,
    FrequencyRangeError,
    MultiSynthConfig,
    PllConfig,
    SynthSolution,
)
from .registers import (
    FB_MAX_A,
    FB_MAX_DENOM,
    FB_MIN_A,
    MS67_MAX_DIV,
    MS67_MIN_DIV,
    MS_MAX_DENOM,
    MS_MAX_DIV,
    MS_MIN_FRAC_DIV,
    OUT_MAX_HZ,
    OUT_MIN_HZ,
    OUT_R_DIV_THRESHOLD_HZ,
    VALID_R_DIVIDERS,
    VCO_MAX_HZ,
    VCO_MIN_HZ,
)

FrequencyLike = int | float | Decimal | Fraction

_VCO_MIN_FRAC = Fraction(VCO_MIN_HZ)
_VCO_MAX_FRAC = Fraction(VCO_MAX_HZ)
_MS67_MIN_HZ = _VCO_MIN_FRAC / (MS67_MAX_DIV * VALID_R_DIVIDERS[-1])
_MS67_MAX_HZ = _VCO_MAX_FRAC / MS67_MIN_DIV


def to_fraction(value: FrequencyLike) -> Fraction:
    """Convert a numeric frequency value to an exact ``Fraction`` without truncation."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise FrequencyRangeError(f"Frequency cannot be a bool, got {value!r}")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise FrequencyRangeError(f"Frequency must be finite, got {value!r}")
        return Fraction(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise FrequencyRangeError(f"Frequency must be finite, got {value!r}")
        return Fraction(str(value))
    raise TypeError(f"Unsupported frequency type: {type(value).__name__}")


def effective_xtal_hz(xtal_hz: FrequencyLike, crystal_ppm: float = 0.0) -> Fraction:
    """Return effective crystal frequency after applying PPM calibration offset."""
    base = to_fraction(xtal_hz)
    if base <= 0:
        raise ConfigurationError(f"Crystal frequency must be > 0, got {xtal_hz}")
    if not math.isfinite(crystal_ppm):
        raise ConfigurationError(f"Crystal PPM offset must be finite, got {crystal_ppm}")
    if crystal_ppm == 0.0:
        return base
    return base * (Fraction(1) + to_fraction(crystal_ppm) / Fraction(1_000_000))


def select_r_divider(
    f_out: FrequencyLike,
    *,
    min_ms_hz: FrequencyLike = OUT_R_DIV_THRESHOLD_HZ,
) -> int:
    """Select the smallest valid R divider (1..128) keeping MS output >= ``min_ms_hz``."""
    f = to_fraction(f_out)
    threshold = to_fraction(min_ms_hz)
    if f <= 0:
        raise FrequencyRangeError(f"Output frequency must be > 0, got {f_out}")
    for r in VALID_R_DIVIDERS:
        if f * r >= threshold:
            return r
    return VALID_R_DIVIDERS[-1]


def _rational_to_mixed(ratio: Fraction, max_denom: int) -> tuple[int, int, int]:
    """Approximate ``ratio`` as ``(a, b, c)`` with ``1 <= c <= max_denom`` and ``0 <= b < c``."""
    whole = ratio.numerator // ratio.denominator
    rem = ratio - whole
    if rem == 0:
        return whole, 0, 1
    approx = rem.limit_denominator(max_denom)
    num, den = approx.numerator, approx.denominator
    if num >= den:
        whole += 1
        num = 0
        den = 1
    return whole, num, den


def calculate_pll_for_vco(
    vco_hz: FrequencyLike,
    ref_hz: FrequencyLike,
    *,
    allow_fractional: bool = True,
) -> PllConfig:
    """Calculate Feedback Multisynth parameters (MSNA/MSNB) for a target VCO frequency."""
    vco = to_fraction(vco_hz)
    ref = to_fraction(ref_hz)
    if ref <= 0:
        raise ConfigurationError(f"Reference frequency must be > 0, got {ref_hz}")
    if not (_VCO_MIN_FRAC <= vco <= _VCO_MAX_FRAC):
        raise FrequencyRangeError(
            f"VCO frequency {float(vco) / 1e6:.6f} MHz is outside "
            f"{VCO_MIN_HZ / 1e6:.0f}-{VCO_MAX_HZ / 1e6:.0f} MHz"
        )

    ratio = vco / ref
    if not allow_fractional:
        if ratio.denominator != 1:
            raise FrequencyRangeError(
                f"Cannot reach VCO {float(vco) / 1e6:.6f} MHz with integer PLL "
                f"from {float(ref) / 1e6:.6f} MHz"
            )
        a, b, c = ratio.numerator, 0, 1
    else:
        a, b, c = _rational_to_mixed(ratio, FB_MAX_DENOM)

    actual_ratio = Fraction(a) + Fraction(b, c)
    actual_vco = ref * actual_ratio
    if a < FB_MIN_A or a > FB_MAX_A or (a == FB_MAX_A and b > 0):
        raise FrequencyRangeError(
            f"PLL divider {a} + {b}/{c} is outside valid range {FB_MIN_A}..{FB_MAX_A}"
        )
    if not (_VCO_MIN_FRAC <= actual_vco <= _VCO_MAX_FRAC):
        raise FrequencyRangeError(
            f"Resulting VCO frequency {float(actual_vco) / 1e6:.6f} MHz is outside "
            f"{VCO_MIN_HZ / 1e6:.0f}-{VCO_MAX_HZ / 1e6:.0f} MHz"
        )
    integer_mode = b == 0 and (a % 2 == 0)
    return PllConfig(a=a, b=b, c=c, vco_hz=float(actual_vco), integer_mode=integer_mode)


def calculate_multisynth_for_vco(
    f_out: FrequencyLike,
    vco_hz: FrequencyLike,
    *,
    is_ms67: bool = False,
    allow_fractional: bool = True,
    force_fractional: bool = False,
    r_divider: int | None = None,
) -> MultiSynthConfig:
    """Calculate Output Multisynth + R divider parameters for a fixed VCO frequency."""
    f = to_fraction(f_out)
    vco = to_fraction(vco_hz)
    if f < OUT_MIN_HZ or f > OUT_MAX_HZ:
        raise FrequencyRangeError(
            f"Output frequency {float(f)} Hz is outside valid range {OUT_MIN_HZ}..{OUT_MAX_HZ} Hz"
        )
    if not (_VCO_MIN_FRAC <= vco <= _VCO_MAX_FRAC):
        raise FrequencyRangeError(
            f"VCO frequency {float(vco) / 1e6:.6f} MHz is outside "
            f"{VCO_MIN_HZ / 1e6:.0f}-{VCO_MAX_HZ / 1e6:.0f} MHz"
        )

    default_min_ms = (_VCO_MIN_FRAC / MS67_MAX_DIV) if is_ms67 else OUT_R_DIV_THRESHOLD_HZ
    r = select_r_divider(f, min_ms_hz=default_min_ms) if r_divider is None else r_divider
    if r not in VALID_R_DIVIDERS:
        raise FrequencyRangeError(f"R divider must be one of {VALID_R_DIVIDERS}, got {r}")

    f_ms = f * r
    ratio = vco / f_ms

    if is_ms67:
        if force_fractional:
            raise ConfigurationError(
                "MS6/MS7 only support even integer dividers (no fractional/phase offset)"
            )
        if ratio.denominator != 1 or ratio.numerator % 2 != 0:
            raise FrequencyRangeError(
                f"MS6/MS7 requires an even integer divider, got {float(ratio):.6f}"
            )
        d = ratio.numerator
        if not (MS67_MIN_DIV <= d <= MS67_MAX_DIV):
            raise FrequencyRangeError(
                f"MS6/MS7 divider {d} is outside valid range {MS67_MIN_DIV}..{MS67_MAX_DIV}"
            )
        return MultiSynthConfig(d=d, e=0, f=1, r=r, integer_mode=False, divby4=False, is_ms67=True)

    # Special fixed DIVBY4 mode (required for 150 MHz < f_out <= 200 MHz, valid for f_ms = VCO/4)
    if ratio == 4:
        if force_fractional:
            raise ConfigurationError(
                "Phase offset / fractional MS mode is not supported with DIVBY4 (d=4)"
            )
        if r != 1:
            raise FrequencyRangeError("DIVBY4 mode requires R=1")
        return MultiSynthConfig(d=4, e=0, f=1, r=1, integer_mode=True, divby4=True)

    if ratio == 6:
        if force_fractional:
            raise ConfigurationError(
                "Phase offset / fractional MS mode requires divider > 8 (got d=6)"
            )
        return MultiSynthConfig(d=6, e=0, f=1, r=r, integer_mode=True, divby4=False)

    if not allow_fractional:
        if ratio.denominator != 1:
            raise FrequencyRangeError(
                f"Cannot obtain integer MS divider from VCO={float(vco) / 1e6:.6f} MHz / "
                f"f_ms={float(f_ms) / 1e6:.6f} MHz"
            )
        d, e, den = ratio.numerator, 0, 1
    else:
        d, e, den = _rational_to_mixed(ratio, MS_MAX_DENOM)

    actual_div = Fraction(d) + Fraction(e, den)
    if not (Fraction(MS_MIN_FRAC_DIV) <= actual_div <= Fraction(MS_MAX_DIV)):
        raise FrequencyRangeError(
            f"Output Multisynth divider {float(actual_div):.6f} is outside valid range "
            f"{MS_MIN_FRAC_DIV}..{MS_MAX_DIV} (plus 4 and 6)"
        )
    if force_fractional and actual_div <= MS_MIN_FRAC_DIV:
        raise ConfigurationError(
            f"Fractional/phase-offset mode requires MS divider > {MS_MIN_FRAC_DIV}, "
            f"got {float(actual_div):.6f}"
        )

    integer_mode = (not force_fractional) and (e == 0) and (d % 2 == 0)
    return MultiSynthConfig(d=d, e=e, f=den, r=r, integer_mode=integer_mode, divby4=False)


def _candidate_integer_ms_dividers(
    f_ms: Fraction,
    *,
    is_ms67: bool,
    even_only: bool,
    min_div_exclusive: int | None = None,
    max_div: int | None = None,
) -> list[int]:
    """Enumerate all valid integer output dividers ``d`` yielding 600..900 MHz VCO."""
    d_min = math.ceil(_VCO_MIN_FRAC / f_ms)
    d_max = math.floor(_VCO_MAX_FRAC / f_ms)
    if max_div is not None:
        d_max = min(d_max, max_div)
    candidates: list[int] = []

    if is_ms67:
        lo = max(MS67_MIN_DIV, d_min)
        hi = min(MS67_MAX_DIV, d_max)
        if lo % 2 != 0:
            lo += 1
        candidates.extend(range(lo, hi + 1, 2))
        return candidates

    # Special valid MS0-MS5 dividers 4 and 6
    if min_div_exclusive is None:
        for special in (4, 6):
            if d_min <= special <= d_max:
                candidates.append(special)

    min_regular = (
        MS_MIN_FRAC_DIV
        if min_div_exclusive is None
        else max(MS_MIN_FRAC_DIV, min_div_exclusive + 1)
    )
    lo = max(min_regular, d_min)
    hi = min(MS_MAX_DIV, d_max)
    if even_only:
        if lo % 2 != 0:
            lo += 1
        candidates.extend(range(lo, hi + 1, 2))
    else:
        candidates.extend(range(lo, hi + 1))
    return candidates


def _make_solution(
    target_f: Fraction,
    ref_f: Fraction,
    d: int,
    e: int,
    f_den: int,
    r: int,
    a: int,
    b: int,
    c: int,
    *,
    is_ms67: bool,
    force_fractional_ms: bool,
) -> SynthSolution:
    vco = ref_f * (Fraction(a) + Fraction(b, c))
    ms_div = Fraction(d) + Fraction(e, f_den)
    actual = vco / (ms_div * r)
    err = actual - target_f
    pll_cfg = PllConfig(
        a=a,
        b=b,
        c=c,
        vco_hz=float(vco),
        integer_mode=(b == 0 and a % 2 == 0),
    )
    divby4 = (not is_ms67) and (d == 4 and e == 0)
    ms_int = (not is_ms67) and (not force_fractional_ms) and (e == 0) and (d % 2 == 0)
    ms_cfg = MultiSynthConfig(
        d=d,
        e=e,
        f=f_den,
        r=r,
        integer_mode=ms_int,
        divby4=divby4,
        is_ms67=is_ms67,
    )
    return SynthSolution(
        target_hz=float(target_f),
        actual_hz=float(actual),
        error_hz=float(err),
        pll=pll_cfg,
        multisynth=ms_cfg,
    )


def _solve_for_dividers(
    target_f: Fraction,
    f_ms: Fraction,
    ref_f: Fraction,
    r: int,
    dividers: list[int],
    *,
    is_ms67: bool,
    force_fractional_ms: bool,
) -> SynthSolution | None:
    best_key: tuple[int, int, int, int, Fraction, int, Fraction] | None = None
    best_sol: SynthSolution | None = None

    for d in dividers:
        vco_ideal = f_ms * d
        ratio = vco_ideal / ref_f
        a, b, c = _rational_to_mixed(ratio, FB_MAX_DENOM)
        if a < FB_MIN_A or a > FB_MAX_A or (a == FB_MAX_A and b > 0):
            continue
        actual_vco = ref_f * (Fraction(a) + Fraction(b, c))
        if not (_VCO_MIN_FRAC <= actual_vco <= _VCO_MAX_FRAC):
            continue
        actual_f = actual_vco / (d * r)
        abs_err = abs(actual_f - target_f)

        # Ranking (lower is better):
        # 1. Zero error preferred (exact synthesis)
        # 2. Integer PLL preferred (b == 0)
        # 3. Even integer PLL preferred (enables FBA_INT/FBB_INT)
        # 4. Even MS divider preferred (enables MSx_INT)
        # 5. Smallest frequency error
        # 6. Smallest denominator c (cleaner fraction)
        # 7. Higher VCO within 600..900 MHz (generally lower jitter)
        key = (
            0 if abs_err == 0 else 1,
            0 if b == 0 else 1,
            0 if (b == 0 and a % 2 == 0) else 1,
            0 if d % 2 == 0 else 1,
            abs_err,
            c,
            -actual_vco,
        )
        if best_key is None or key < best_key:
            best_key = key
            best_sol = _make_solution(
                target_f,
                ref_f,
                d,
                0,
                1,
                r,
                a,
                b,
                c,
                is_ms67=is_ms67,
                force_fractional_ms=force_fractional_ms,
            )
    return best_sol


def calculate_single_output(
    f_out: FrequencyLike,
    xtal_hz: FrequencyLike,
    *,
    crystal_ppm: float = 0.0,
    is_ms67: bool = False,
    force_fractional_ms: bool = False,
    max_ms_div: int | None = None,
) -> SynthSolution:
    """Calculate an optimal single-output PLL + Multisynth + R divider solution.

    Priority order:
    1. Exact integer PLL + even integer MS divider (lowest jitter; FBA/FBB_INT + MSx_INT).
    2. Exact/minimal-error fractional PLL + even integer MS divider (MSx_INT enabled).
    3. Fallback to odd integer MS divider if no even divider fits (e.g. near edge limits).
    4. Fallback to fractional MS divider if an exact integer MS search yields no valid PLL.
    """
    target_f = to_fraction(f_out)
    ref_f = effective_xtal_hz(xtal_hz, crystal_ppm)

    if is_ms67:
        if force_fractional_ms:
            raise ConfigurationError("MS6/MS7 do not support fractional mode or phase offset")
        if target_f < _MS67_MIN_HZ or target_f > _MS67_MAX_HZ:
            raise FrequencyRangeError(
                f"MS6/MS7 output frequency {float(target_f):.2f} Hz is outside "
                f"{float(_MS67_MIN_HZ):.2f}..{float(_MS67_MAX_HZ):.2f} Hz"
            )
    elif target_f < OUT_MIN_HZ or target_f > OUT_MAX_HZ:
        raise FrequencyRangeError(
            f"Output frequency {float(target_f):.2f} Hz is outside {OUT_MIN_HZ}..{OUT_MAX_HZ} Hz"
        )

    min_ms_hz = (_VCO_MIN_FRAC / MS67_MAX_DIV) if is_ms67 else OUT_R_DIV_THRESHOLD_HZ
    r = select_r_divider(target_f, min_ms_hz=min_ms_hz)
    f_ms = target_f * r

    # Phase offset requires MS divider > 8 and MSx_INT = 0 (AN619 Section 6)
    min_excl = MS_MIN_FRAC_DIV if force_fractional_ms else None

    # First pass: even integer MS dividers (includes special 4 and 6 when allowed)
    even_divs = _candidate_integer_ms_dividers(
        f_ms,
        is_ms67=is_ms67,
        even_only=True,
        min_div_exclusive=min_excl,
        max_div=max_ms_div,
    )
    sol = _solve_for_dividers(
        target_f,
        f_ms,
        ref_f,
        r,
        even_divs,
        is_ms67=is_ms67,
        force_fractional_ms=force_fractional_ms,
    )
    if sol is not None:
        return sol

    if not is_ms67:
        # Second pass: include odd integer dividers (still valid, MSx_INT stays 0)
        all_divs = _candidate_integer_ms_dividers(
            f_ms,
            is_ms67=False,
            even_only=False,
            min_div_exclusive=min_excl,
            max_div=max_ms_div,
        )
        sol = _solve_for_dividers(
            target_f,
            f_ms,
            ref_f,
            r,
            all_divs,
            is_ms67=False,
            force_fractional_ms=force_fractional_ms,
        )
        if sol is not None:
            return sol

        # Third pass: fractional MS with mid-range integer PLL
        for a in range(FB_MIN_A, FB_MAX_A + 1):
            vco = ref_f * a
            if not (_VCO_MIN_FRAC <= vco <= _VCO_MAX_FRAC):
                continue
            try:
                ms = calculate_multisynth_for_vco(
                    target_f,
                    vco,
                    is_ms67=False,
                    allow_fractional=True,
                    force_fractional=force_fractional_ms,
                    r_divider=r,
                )
            except (FrequencyRangeError, ConfigurationError):
                continue
            if max_ms_div is not None and (ms.d > max_ms_div or (ms.d == max_ms_div and ms.e > 0)):
                continue
            actual = vco / ((Fraction(ms.d) + Fraction(ms.e, ms.f)) * r)
            pll = PllConfig(a=a, b=0, c=1, vco_hz=float(vco), integer_mode=(a % 2 == 0))
            return SynthSolution(
                target_hz=float(target_f),
                actual_hz=float(actual),
                error_hz=float(actual - target_f),
                pll=pll,
                multisynth=ms,
            )

    if force_fractional_ms:
        raise FrequencyRangeError(
            f"No valid fractional/phase-offset configuration for {float(target_f)} Hz: "
            f"requires MS divider > {MS_MIN_FRAC_DIV} (max ~112.5 MHz)"
        )
    raise FrequencyRangeError(
        f"No valid Si5351 synthesis configuration found for {float(target_f)} Hz "
        f"with reference {float(ref_f)} Hz (is_ms67={is_ms67})"
    )


def encode_p_registers(
    p1: int, p2: int, p3: int, *, r_code: int = 0, divby4: bool = False
) -> list[int]:
    """Encode (P1, P2, P3, R_DIV, DIVBY4) into the 8-byte AN619 register block."""
    if not (0 <= p1 <= 0x3FFFF):
        raise FrequencyRangeError(f"P1 out of 18-bit unsigned range: {p1}")
    if not (0 <= p2 <= 0xFFFFF):
        raise FrequencyRangeError(f"P2 out of 20-bit unsigned range: {p2}")
    if not (1 <= p3 <= 0xFFFFF):
        raise FrequencyRangeError(f"P3 out of 20-bit range (1..1048575): {p3}")
    if not (0 <= r_code <= 0x07):
        raise FrequencyRangeError(f"R divider code out of 3-bit range: {r_code}")

    divby4_bits = 0b11 if divby4 else 0b00
    byte2 = ((r_code & 0x07) << 4) | (divby4_bits << 2) | ((p1 >> 16) & 0x03)
    return [
        (p3 >> 8) & 0xFF,
        p3 & 0xFF,
        byte2,
        (p1 >> 8) & 0xFF,
        p1 & 0xFF,
        ((p3 >> 12) & 0xF0) | ((p2 >> 16) & 0x0F),
        (p2 >> 8) & 0xFF,
        p2 & 0xFF,
    ]


def r_divider_to_code(r: int) -> int:
    """Convert R divider value (1, 2, 4, ..., 128) to its 3-bit register code (0..7)."""
    if r not in VALID_R_DIVIDERS:
        raise FrequencyRangeError(f"Invalid R divider {r}; expected one of {VALID_R_DIVIDERS}")
    return VALID_R_DIVIDERS.index(r)
