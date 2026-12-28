"""Advanced synthesis helpers: spread spectrum, phase offset, and multi-output planning.

All calculations follow Skyworks AN619 (Rev. 0.8) Sections 2, 5, and 6.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from fractions import Fraction

from .calc import (
    FrequencyLike,
    calculate_multisynth_for_vco,
    calculate_pll_for_vco,
    calculate_single_output,
    effective_xtal_hz,
    to_fraction,
)
from .models import (
    ConfigurationError,
    FrequencyPlan,
    FrequencyRangeError,
    MultiSynthConfig,
    OutputPlan,
    PllConfig,
    SpreadSpectrumConfig,
)
from .registers import (
    OUT_MS_INT_ONLY_THRESHOLD_HZ,
    PHOFF_MASK,
    PLL,
    SSC_CENTER_MODE_BIT,
    SSC_DENOM,
    SSC_ENABLE_BIT,
    SSC_MOD_RATE_HZ,
    SpreadSpectrumMode,
)
from .variants import SI5351A_10MSOP, Si5351Variant


def _encode_ssc_frac(value: float) -> tuple[int, int, int]:
    """Split non-negative SSC float into ``(p1, p2, p3)`` with ``p3 = 32767``."""
    p1 = math.floor(value)
    p2 = round(SSC_DENOM * (value - p1))
    if p2 >= SSC_DENOM:
        p1 += 1
        p2 = 0
    if not (0 <= p1 <= 0x0FFF):
        raise FrequencyRangeError(f"Spread spectrum P1 out of 12-bit range: {p1}")
    if not (0 <= p2 <= 0x7FFF):
        raise FrequencyRangeError(f"Spread spectrum P2 out of 15-bit range: {p2}")
    return p1, p2, SSC_DENOM


def calculate_spread_spectrum(
    pll: PllConfig,
    pfd_hz: FrequencyLike,
    amplitude_percent: float,
    *,
    mode: SpreadSpectrumMode = SpreadSpectrumMode.DOWN,
) -> SpreadSpectrumConfig:
    """Compute PLLA spread spectrum parameters per AN619 Section 5.

    Valid ranges (Si5351-B.pdf Table 5):
    - Down spread: ``0.1% .. 2.5%``
    - Center spread: ``0.1% .. 1.5%``
    """
    if not math.isfinite(amplitude_percent):
        raise ConfigurationError(
            f"Spread spectrum amplitude must be finite, got {amplitude_percent}"
        )
    amp_pct = abs(amplitude_percent)
    if mode == SpreadSpectrumMode.DOWN:
        if not (0.1 <= amp_pct <= 2.5):
            raise ConfigurationError(
                f"Down spread amplitude must be 0.1..2.5%, got {amplitude_percent}%"
            )
    elif mode == SpreadSpectrumMode.CENTER:
        if not (0.1 <= amp_pct <= 1.5):
            raise ConfigurationError(
                f"Center spread amplitude must be 0.1..1.5%, got {amplitude_percent}%"
            )
    else:
        raise ConfigurationError(f"Invalid spread spectrum mode: {mode!r}")

    pfd = float(to_fraction(pfd_hz))
    ssudp = math.floor(pfd / (4 * SSC_MOD_RATE_HZ))
    if not (1 <= ssudp <= 0x0FFF):
        raise FrequencyRangeError(f"SSUDP out of valid 12-bit range (1..4095): {ssudp}")

    ratio = pll.a + pll.b / pll.c
    amp = amp_pct / 100.0

    if mode == SpreadSpectrumMode.DOWN:
        ssdn = 64.0 * ratio * amp / ((1.0 + amp) * ssudp)
        ssdn_p1, ssdn_p2, ssdn_p3 = _encode_ssc_frac(ssdn)
        ssup_p1, ssup_p2, ssup_p3 = 0, 0, 1
    else:
        ssup = 128.0 * ratio * amp / ((1.0 - amp) * ssudp)
        ssdn = 128.0 * ratio * amp / ((1.0 + amp) * ssudp)
        ssup_p1, ssup_p2, ssup_p3 = _encode_ssc_frac(ssup)
        ssdn_p1, ssdn_p2, ssdn_p3 = _encode_ssc_frac(ssdn)

    return SpreadSpectrumConfig(
        mode=mode,
        amplitude_percent=amp_pct,
        ssudp=ssudp,
        ssdn_p1=ssdn_p1,
        ssdn_p2=ssdn_p2,
        ssdn_p3=ssdn_p3,
        ssup_p1=ssup_p1,
        ssup_p2=ssup_p2,
        ssup_p3=ssup_p3,
    )


def encode_spread_spectrum_registers(
    cfg: SpreadSpectrumConfig, *, enable: bool = True
) -> list[int]:
    """Encode ``SpreadSpectrumConfig`` into the 13-byte block for Registers 149..161."""
    reg149 = (SSC_ENABLE_BIT if enable else 0) | ((cfg.ssdn_p2 >> 8) & 0x7F)
    reg150 = cfg.ssdn_p2 & 0xFF
    mode_bit = SSC_CENTER_MODE_BIT if cfg.mode == SpreadSpectrumMode.CENTER else 0
    reg151 = mode_bit | ((cfg.ssdn_p3 >> 8) & 0x7F)
    reg152 = cfg.ssdn_p3 & 0xFF
    reg153 = cfg.ssdn_p1 & 0xFF
    reg154 = (((cfg.ssudp >> 8) & 0x0F) << 4) | ((cfg.ssdn_p1 >> 8) & 0x0F)
    reg155 = cfg.ssudp & 0xFF
    reg156 = (cfg.ssup_p2 >> 8) & 0x7F
    reg157 = cfg.ssup_p2 & 0xFF
    reg158 = (cfg.ssup_p3 >> 8) & 0x7F
    reg159 = cfg.ssup_p3 & 0xFF
    reg160 = cfg.ssup_p1 & 0xFF
    reg161 = (cfg.ssup_p1 >> 8) & 0x0F  # SS_NCLK[3:0] must be 0000b
    return [
        reg149,
        reg150,
        reg151,
        reg152,
        reg153,
        reg154,
        reg155,
        reg156,
        reg157,
        reg158,
        reg159,
        reg160,
        reg161,
    ]


def calculate_phase_offset_seconds(desired_sec: float, vco_hz: FrequencyLike) -> int:
    """Compute ``CLKx_PHOFF[6:0]`` register value from a desired delay in seconds (AN619 Sec. 6)."""
    if not math.isfinite(desired_sec) or desired_sec < 0:
        raise ConfigurationError(f"Phase offset delay must be finite and >= 0, got {desired_sec}")
    vco = float(to_fraction(vco_hz))
    steps = round(desired_sec * 4.0 * vco)
    if not (0 <= steps <= PHOFF_MASK):
        raise FrequencyRangeError(
            f"Phase offset {steps} exceeds 7-bit CLKx_PHOFF range (0..{PHOFF_MASK})"
        )
    return steps


def calculate_phase_offset_deg(desired_deg: float, ms: MultiSynthConfig) -> int:
    """Compute ``CLKx_PHOFF[6:0]`` register value for a phase shift in degrees.

    Requires MS0-MS5 in fractional mode (``MSx_INT = 0``) with divider > 8.
    For 90 deg quadrature with ``R = 1`` and integer ``d``, this evaluates to ``phoff = d``.
    """
    if ms.is_ms67:
        raise ConfigurationError("Phase offset is only supported on CLK0..CLK5")
    if ms.divby4 or (ms.d <= 8 and ms.e == 0):
        raise ConfigurationError("Phase offset requires MS divider > 8")
    if not math.isfinite(desired_deg):
        raise ConfigurationError(f"Phase offset degrees must be finite, got {desired_deg}")
    norm_deg = desired_deg % 360.0
    ms_ratio = Fraction(ms.d) + Fraction(ms.e, ms.f)
    steps = round((to_fraction(norm_deg) / Fraction(360)) * 4 * ms_ratio * ms.r)
    if not (0 <= steps <= PHOFF_MASK):
        raise FrequencyRangeError(
            f"Phase offset of {desired_deg} deg requires {steps} Tvco/4 steps "
            f"(max {PHOFF_MASK}). Use a lower VCO or smaller MS divider."
        )
    return steps


def _try_share_pll(
    entries: Sequence[tuple[int, Fraction]],
    ref_f: Fraction,
    pll: PLL,
) -> tuple[PllConfig, dict[int, OutputPlan]] | None:
    """Try to synthesize all ``entries`` from a single shared PLL."""
    if not entries:
        return None
    # Anchor on the highest frequency (most constraining on VCO / MS divider)
    sorted_entries = sorted(entries, key=lambda item: item[1], reverse=True)
    anchor_out, anchor_freq = sorted_entries[0]
    anchor_sol = calculate_single_output(anchor_freq, ref_f, is_ms67=(anchor_out >= 6))

    # Candidate VCOs: anchor solution first, plus 600/750/800/900 MHz for flexible sharing
    candidate_vcos: list[PllConfig] = [anchor_sol.pll]
    for fallback_vco in (750_000_000, 800_000_000, 600_000_000, 900_000_000):
        try:
            candidate_vcos.append(calculate_pll_for_vco(fallback_vco, ref_f))
        except FrequencyRangeError:
            continue

    best_score: tuple[float, int] | None = None
    best_result: tuple[PllConfig, dict[int, OutputPlan]] | None = None

    for pll_cfg in candidate_vcos:
        vco_f = to_fraction(pll_cfg.vco_hz)
        outputs: dict[int, OutputPlan] = {}
        ok = True
        total_err = 0.0
        int_count = 0
        for out_idx, freq in entries:
            try:
                ms = calculate_multisynth_for_vco(freq, vco_f, is_ms67=(out_idx >= 6))
            except (FrequencyRangeError, ConfigurationError):
                ok = False
                break
            actual = float(vco_f / ((Fraction(ms.d) + Fraction(ms.e, ms.f)) * ms.r))
            err = actual - float(freq)
            total_err += abs(err)
            if ms.integer_mode:
                int_count += 1
            outputs[out_idx] = OutputPlan(
                output=out_idx,
                pll=pll,
                target_hz=float(freq),
                actual_hz=actual,
                error_hz=err,
                multisynth=ms,
            )
        if ok:
            score = (total_err, -int_count)
            if best_score is None or score < best_score:
                best_score = score
                best_result = (pll_cfg, outputs)
                if total_err == 0.0 and int_count == len(entries):
                    return best_result
    return best_result


def plan_frequencies(
    targets: Mapping[int, FrequencyLike],
    xtal_hz: FrequencyLike = 25_000_000,
    *,
    crystal_ppm: float = 0.0,
    variant: Si5351Variant = SI5351A_10MSOP,
    spread_spectrum_outputs: Sequence[int] = (),
) -> FrequencyPlan:
    """Create a multi-output frequency plan assigning outputs to PLLA and/or PLLB.

    Constraints enforced (Si5351-B.pdf Table 7 Note 1, AN619 Section 2):
    - All output indices must belong to ``variant.output_indices``.
    - At most 2 unique frequencies above 112.5 MHz can be generated simultaneously.
    - Outputs listed in ``spread_spectrum_outputs`` are pinned to ``PLL.A``.
    """
    if not targets:
        return FrequencyPlan(plla=None, pllb=None, outputs={})

    ref_f = effective_xtal_hz(xtal_hz, crystal_ppm)
    entries: list[tuple[int, Fraction]] = []
    for out_idx, freq in sorted(targets.items()):
        if out_idx not in variant.output_indices:
            raise ConfigurationError(
                f"Output CLK{out_idx} is not available on {variant.name} "
                f"(valid: {variant.output_indices})"
            )
        entries.append((out_idx, to_fraction(freq)))

    high_freqs = {f for _, f in entries if f > OUT_MS_INT_ONLY_THRESHOLD_HZ}
    if len(high_freqs) > 2:
        raise FrequencyRangeError(
            "Si5351 can simultaneously generate at most 2 unique frequencies above 112.5 MHz "
            f"(got {len(high_freqs)})"
        )

    ssc_set = set(spread_spectrum_outputs)
    for out_idx in ssc_set:
        if out_idx not in targets:
            raise ConfigurationError(f"Spread spectrum output CLK{out_idx} is not in targets")

    # Fast path: single PLL if no hard split required and all outputs fit cleanly
    if len(entries) == 1:
        res = _try_share_pll(entries, ref_f, PLL.A)
        assert res is not None
        return FrequencyPlan(plla=res[0], pllb=None, outputs=res[1])

    # Partition: high frequencies (>112.5 MHz) & SSC outputs dictate PLL assignment.
    # If an SSC output has a high frequency, assign it to PLLA first so the other
    # high frequency can use PLLB without conflict.
    group_a: list[tuple[int, Fraction]] = []
    group_b: list[tuple[int, Fraction]] = []

    ssc_high_freqs = sorted(
        {f for out_idx, f in entries if out_idx in ssc_set and f > OUT_MS_INT_ONLY_THRESHOLD_HZ},
        reverse=True,
    )
    if len(ssc_high_freqs) > 1:
        raise ConfigurationError(
            "Cannot assign more than one unique frequency above 112.5 MHz to PLLA "
            "for spread spectrum"
        )
    other_high_freqs = sorted(
        (f for f in high_freqs if f not in ssc_high_freqs),
        reverse=True,
    )
    if ssc_high_freqs:
        high_a: Fraction | None = ssc_high_freqs[0]
        high_b: Fraction | None = other_high_freqs[0] if other_high_freqs else None
    else:
        high_a = other_high_freqs[0] if other_high_freqs else None
        high_b = other_high_freqs[1] if len(other_high_freqs) > 1 else None

    unassigned: list[tuple[int, Fraction]] = []
    for item in entries:
        out_idx, freq = item
        if out_idx in ssc_set:
            if high_b is not None and freq == high_b:
                raise ConfigurationError(
                    f"Cannot assign high frequency {float(freq) / 1e6:.3f} MHz on CLK{out_idx} "
                    "to PLLA while another high frequency is also required on PLLA"
                )
            group_a.append(item)
        elif high_a is not None and freq == high_a:
            group_a.append(item)
        elif high_b is not None and freq == high_b:
            group_b.append(item)
        else:
            unassigned.append(item)

    # First check if a single PLL gives exact 0 Hz error for everything when allowed
    # (skip when SSC is requested so non-SSC outputs can stay unmodulated on PLLB).
    if not group_b and not ssc_set:
        single_try = _try_share_pll(entries, ref_f, PLL.A)
        if single_try is not None and all(p.error_hz == 0.0 for p in single_try[1].values()):
            return FrequencyPlan(plla=single_try[0], pllb=None, outputs=single_try[1])

    # When SSC is enabled, prefer putting non-SSC unassigned outputs onto PLLB.
    if ssc_set and unassigned:
        group_b.extend(unassigned)
        unassigned = []

    # Put highest remaining frequency into group_b (if empty) to give independent PLLs
    if not group_b and unassigned:
        unassigned_sorted = sorted(unassigned, key=lambda x: x[1], reverse=True)
        group_b.append(unassigned_sorted.pop(0))
        if not group_a and unassigned_sorted:
            group_a.append(unassigned_sorted.pop(0))
        unassigned = unassigned_sorted

    # Assign any remaining outputs to whichever group gives better accuracy / integer MS
    for item in unassigned:
        res_a = _try_share_pll([*group_a, item], ref_f, PLL.A)
        res_b = _try_share_pll([*group_b, item], ref_f, PLL.B)
        if res_a is None and res_b is None:
            raise FrequencyRangeError(
                f"Cannot fit CLK{item[0]} ({float(item[1]):.2f} Hz) onto either PLLA or PLLB"
            )
        if res_a is None:
            group_b.append(item)
        elif res_b is None:
            group_a.append(item)
        else:
            err_a = sum(abs(p.error_hz) for p in res_a[1].values())
            err_b = sum(abs(p.error_hz) for p in res_b[1].values())
            if err_a <= err_b:
                group_a.append(item)
            else:
                group_b.append(item)

    res_a = _try_share_pll(group_a, ref_f, PLL.A) if group_a else None
    res_b = _try_share_pll(group_b, ref_f, PLL.B) if group_b else None
    if group_a and res_a is None:
        raise FrequencyRangeError("Failed to synthesize PLLA output group")
    if group_b and res_b is None:
        raise FrequencyRangeError("Failed to synthesize PLLB output group")

    merged_outputs: dict[int, OutputPlan] = {}
    if res_a is not None:
        merged_outputs.update(res_a[1])
    if res_b is not None:
        merged_outputs.update(res_b[1])

    return FrequencyPlan(
        plla=res_a[0] if res_a is not None else None,
        pllb=res_b[0] if res_b is not None else None,
        outputs=dict(sorted(merged_outputs.items())),
    )
