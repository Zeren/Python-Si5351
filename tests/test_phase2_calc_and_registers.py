"""Comprehensive tests for Phase 2: exact frequency synthesis and AN619 register encoding."""

from __future__ import annotations

import pytest

from si5351 import (
    PLL,
    SI5351A_10MSOP,
    SI5351A_20QFN,
    ConfigurationError,
    CrystalLoad,
    DisableState,
    DriveStrength,
    FrequencyRangeError,
    MemoryI2CTransport,
    MultiSynthConfig,
    OutputOptions,
    PllConfig,
    Si5351,
    TransportError,
    calculate_multisynth_for_vco,
    calculate_pll_for_vco,
    calculate_single_output,
    encode_p_registers,
    r_divider_to_code,
    select_r_divider,
)
from si5351.registers import (
    CLK_CTRL_INT_BIT,
    CLK_CTRL_MS_SRC_PLLB_BIT,
    CLK_CTRL_PDN_BIT,
    PLL_RESET_PLLA_BIT,
    PLL_RESET_PLLB_BIT,
    REG_CLK0_CTRL,
    REG_CLK3_0_DISABLE_STATE,
    REG_CLK6_7_OUTPUT_DIV,
    REG_CLK6_CTRL,
    REG_CLK7_CTRL,
    REG_CRYSTAL_LOAD,
    REG_DEVICE_STATUS,
    REG_INT_STATUS_MASK,
    REG_MS0_BASE,
    REG_MS6_PARAMS,
    REG_MS7_PARAMS,
    REG_MSNA_BASE,
    REG_MSNB_BASE,
    REG_OUTPUT_ENABLE_CTRL,
    REG_PLL_RESET,
    STATUS_SYS_INIT_MASK,
    XTAL_CL_RESERVED_VALUE,
)

# All classic problematic frequencies from revize.md Section 4.1 plus edge cases
EDGE_FREQUENCIES = [
    2_500,
    3_906.25,
    4_000,
    8_000,
    8_192,
    10_000,
    32_768,
    500_000,
    750_000,
    999_999,
    1_000_000,
    7_074_000,
    10_000_000,
    14_074_000,
    14_318_180,
    24_576_000,
    25_000_000,
    25_000_000.0001,
    27_000_000,
    48_000_000,
    74_250_000,
    74_250_000 / 1.001,
    100_000_000,
    110_000_000,
    112_500_000,
    113_000_000,
    120_000_000,
    125_000_000,
    149_999_000,
    150_000_000,
    160_000_000,
    199_999_900,
    199_999_999.999,
    200_000_000,
]


@pytest.mark.parametrize("f_out", EDGE_FREQUENCIES)
def test_single_output_invariants_25mhz(f_out: float) -> None:
    sol = calculate_single_output(f_out, 25_000_000)

    # VCO strictly inside 600..900 MHz (fixes the old `or` tautology!)
    assert 600_000_000 <= sol.pll.vco_hz <= 900_000_000, f"{f_out}: VCO={sol.pll.vco_hz}"

    # PLL divider bounds & no b == c overflow
    assert 15 <= sol.pll.a <= 90
    assert 0 <= sol.pll.b < sol.pll.c <= 1_048_575
    if sol.pll.a == 90:
        assert sol.pll.b == 0
    assert sol.pll.integer_mode == (sol.pll.b == 0 and sol.pll.a % 2 == 0)

    # MS divider bounds & MSx_INT only for even integer d
    ms = sol.multisynth
    assert ms.r in (1, 2, 4, 8, 16, 32, 64, 128)
    assert 0 <= ms.e < ms.f <= 1_048_575
    if ms.divby4:
        assert ms.d == 4 and ms.r == 1 and ms.integer_mode is True
    else:
        assert ms.d == 6 or 8 <= ms.d <= 2048
        assert ms.integer_mode == (ms.e == 0 and ms.d % 2 == 0)

    # Very high accuracy across entire range (well below 0.01 Hz)
    assert abs(sol.error_hz) < 0.01, f"{f_out}: err={sol.error_hz} Hz"


@pytest.mark.parametrize(
    "f_out",
    [10_000, 750_000, 125_000_000, 100_000_000, 150_000_000, 200_000_000],
)
def test_integer_integer_mode_found(f_out: float) -> None:
    sol = calculate_single_output(f_out, 25_000_000)
    assert sol.pll.b == 0
    assert sol.multisynth.e == 0
    assert sol.multisynth.d % 2 == 0
    assert sol.error_hz == 0.0


def test_48mhz_exact_with_valid_vco() -> None:
    # lcm(25 MHz, 48 MHz) = 1200 MHz > 900 MHz, so integer-integer is impossible on 25 MHz XTAL.
    # Optimal solution: exact fractional PLL (c=25), even integer MS (MSx_INT=1), 0 Hz error.
    sol = calculate_single_output(48_000_000, 25_000_000)
    assert 600_000_000 <= sol.pll.vco_hz <= 900_000_000
    assert sol.multisynth.e == 0 and sol.multisynth.d % 2 == 0
    assert sol.multisynth.integer_mode is True
    assert sol.error_hz == 0.0


def test_exact_zero_error_examples_from_review() -> None:
    for f_out in (149_999_000, 199_999_900, 24_576_000, 14_318_180):
        sol = calculate_single_output(f_out, 25_000_000)
        assert abs(sol.error_hz) < 1e-6, f"{f_out}: err={sol.error_hz}"
        assert sol.multisynth.integer_mode is True

    # 10 kHz must have integer d (previously 468.75!)
    sol_10k = calculate_single_output(10_000, 25_000_000)
    assert sol_10k.multisynth.r == 64 or sol_10k.multisynth.r == 128
    assert isinstance(sol_10k.multisynth.d, int)
    assert sol_10k.error_hz == 0.0

    # 2.5 kHz datasheet minimum must succeed
    sol_2k5 = calculate_single_output(2_500, 25_000_000)
    assert sol_2k5.multisynth.r == 128
    assert 600_000_000 <= sol_2k5.pll.vco_hz <= 900_000_000
    assert abs(sol_2k5.error_hz) < 1e-6


def test_ntsc_and_27mhz_crystal() -> None:
    sol_ntsc = calculate_single_output(74_250_000 / 1.001, 25_000_000)
    assert abs(sol_ntsc.error_hz) < 0.001
    assert sol_ntsc.multisynth.d == 12

    sol_27 = calculate_single_output(27_000_000, 27_000_000)
    assert sol_27.pll.b == 0 and sol_27.multisynth.e == 0
    assert sol_27.error_hz == 0.0
    assert sol_27.multisynth.integer_mode == (sol_27.multisynth.d % 2 == 0)


def test_crystal_ppm_calibration() -> None:
    sol_0 = calculate_single_output(10_000_000, 25_000_000, crystal_ppm=0.0)
    sol_p = calculate_single_output(10_000_000, 25_000_000, crystal_ppm=20.0)
    assert sol_0.pll.vco_hz != sol_p.pll.vco_hz or sol_0.pll.b != sol_p.pll.b
    assert abs(sol_p.error_hz) < 0.001


def test_out_of_range_and_r_divider() -> None:
    with pytest.raises(FrequencyRangeError):
        calculate_single_output(2_499, 25_000_000)
    with pytest.raises(FrequencyRangeError):
        calculate_single_output(200_000_001, 25_000_000)
    assert select_r_divider(1_000_000) == 1
    assert select_r_divider(500_000) == 1
    assert select_r_divider(250_000) == 2
    assert select_r_divider(2_500) == 128
    assert [r_divider_to_code(r) for r in (1, 2, 4, 8, 16, 32, 64, 128)] == list(range(8))


def test_fixed_vco_multisynth_and_pll_helpers() -> None:
    pll = calculate_pll_for_vco(750_000_000, 25_000_000)
    assert (pll.a, pll.b, pll.c, pll.integer_mode) == (30, 0, 1, True)

    ms_int = calculate_multisynth_for_vco(25_000_000, 750_000_000)
    assert (ms_int.d, ms_int.e, ms_int.f, ms_int.integer_mode) == (30, 0, 1, True)

    ms_frac = calculate_multisynth_for_vco(14_074_000, 750_000_000)
    actual = 750_000_000 / (ms_frac.d + ms_frac.e / ms_frac.f)
    assert abs(actual - 14_074_000) < 0.01
    assert ms_frac.integer_mode is False

    # DIVBY4 at 187.5 MHz from 750 MHz VCO
    ms4 = calculate_multisynth_for_vco(187_500_000, 750_000_000)
    assert ms4.divby4 is True and ms4.d == 4 and ms4.r == 1


def test_encode_p_registers_roundtrip() -> None:
    # Example: P1 = 0x12345 (18-bit), P2 = 0xABCDE (20-bit), P3 = 0xF1234 (20-bit), R=8 (code 3)
    buf = encode_p_registers(0x12345, 0xABCDE, 0xF1234, r_code=3, divby4=False)
    assert len(buf) == 8
    p3 = ((buf[5] & 0xF0) << 12) | (buf[0] << 8) | buf[1]
    p1 = ((buf[2] & 0x03) << 16) | (buf[3] << 8) | buf[4]
    p2 = ((buf[5] & 0x0F) << 16) | (buf[6] << 8) | buf[7]
    r_code = (buf[2] >> 4) & 0x07
    divby4 = (buf[2] >> 2) & 0x03
    assert (p1, p2, p3, r_code, divby4) == (0x12345, 0xABCDE, 0xF1234, 3, 0)

    buf_div4 = encode_p_registers(0, 0, 1, r_code=0, divby4=True)
    assert (buf_div4[2] >> 2) & 0x03 == 0b11


def test_initialize_sequence_and_crystal_load() -> None:
    bus = MemoryI2CTransport({REG_DEVICE_STATUS: 0x00})
    dev = Si5351(variant=SI5351A_10MSOP, crystal_load=CrystalLoad.PF_8, transport=bus)
    dev.initialize()

    assert bus.registers[REG_OUTPUT_ENABLE_CTRL] == 0xFF
    assert [bus.registers[REG_CLK0_CTRL + i] for i in range(8)] == [CLK_CTRL_PDN_BIT] * 8
    assert bus.registers[REG_INT_STATUS_MASK] == 0xF8
    # Reg 183 = 8 pF (0x80) | reserved 0x12 = 0x92
    assert bus.registers[REG_CRYSTAL_LOAD] == (CrystalLoad.PF_8 | XTAL_CL_RESERVED_VALUE)


def test_wait_for_init_timeout() -> None:
    bus = MemoryI2CTransport({REG_DEVICE_STATUS: STATUS_SYS_INIT_MASK})
    dev = Si5351(transport=bus)
    with pytest.raises(TransportError):
        dev.wait_for_init(timeout_s=0.01, poll_interval_s=0.002)


def test_set_frequency_selective_pll_reset_and_fba_int() -> None:
    bus = MemoryI2CTransport()
    dev = Si5351(variant=SI5351A_10MSOP, transport=bus)
    dev.initialize(wait_init=False)
    bus.writes.clear()

    # CLK0 -> 10 MHz on PLLA (even integer a=24, even integer d=60)
    sol0 = dev.set_frequency(0, 10_000_000, pll=PLL.A)
    assert sol0.pll.integer_mode is True
    assert sol0.multisynth.integer_mode is True

    # FBA_INT (Reg 22 bit 6) set while keeping CLK6_PDN (bit 7) set!
    assert bus.registers[REG_CLK6_CTRL] == (CLK_CTRL_PDN_BIT | CLK_CTRL_INT_BIT)
    # FBB_INT untouched
    assert bus.registers[REG_CLK7_CTRL] == CLK_CTRL_PDN_BIT
    # Only PLLA reset bit (0x20), NOT PLLB!
    reset_writes = [val[0] for reg, val in bus.writes if reg == REG_PLL_RESET]
    assert reset_writes == [PLL_RESET_PLLA_BIT]
    # Burst write of 8 bytes to MSNA (Reg 26) and MS0 (Reg 42)
    assert any(reg == REG_MSNA_BASE and len(val) == 8 for reg, val in bus.writes)
    assert any(reg == REG_MS0_BASE and len(val) == 8 for reg, val in bus.writes)
    # Only CLK0 enabled (bit 0 = 0)
    assert bus.registers[REG_OUTPUT_ENABLE_CTRL] == 0xFE

    # CLK1 -> 14.074 MHz on PLLB (fractional PLL, even integer d)
    bus.writes.clear()
    sol1 = dev.set_frequency(1, 14_074_000, pll=PLL.B)
    reset_writes = [val[0] for reg, val in bus.writes if reg == REG_PLL_RESET]
    assert reset_writes == [PLL_RESET_PLLB_BIT]
    assert any(reg == REG_MSNB_BASE and len(val) == 8 for reg, val in bus.writes)
    assert bus.registers[REG_CLK0_CTRL + 1] & CLK_CTRL_MS_SRC_PLLB_BIT
    assert (bus.registers[REG_CLK0_CTRL + 1] & CLK_CTRL_INT_BIT) == (
        CLK_CTRL_INT_BIT if sol1.multisynth.integer_mode else 0
    )
    assert bus.registers[REG_OUTPUT_ENABLE_CTRL] == 0xFC


def test_ms6_and_ms7_do_not_clobber_status_or_fba_fbb_int() -> None:
    bus = MemoryI2CTransport({REG_DEVICE_STATUS: 0x01, REG_INT_STATUS_MASK: 0x55})
    dev = Si5351(variant=SI5351A_20QFN, transport=bus)
    dev.initialize(wait_init=False)

    # First set both PLLs to even integer mode so FBA_INT and FBB_INT are set
    dev.configure_pll(PLL.A, PllConfig(a=24, b=0, c=1, vco_hz=600e6, integer_mode=True))
    dev.configure_pll(PLL.B, PllConfig(a=30, b=0, c=1, vco_hz=750e6, integer_mode=True))
    assert bus.registers[REG_CLK6_CTRL] & CLK_CTRL_INT_BIT
    assert bus.registers[REG_CLK7_CTRL] & CLK_CTRL_INT_BIT

    # Now configure CLK6 and CLK7
    ms6 = MultiSynthConfig(d=24, e=0, f=1, r=4, integer_mode=False, is_ms67=True)
    ms7 = MultiSynthConfig(d=100, e=0, f=1, r=16, integer_mode=False, is_ms67=True)
    dev.configure_multisynth(
        6, PLL.A, ms6, options=OutputOptions(drive_strength=DriveStrength.MA_4)
    )
    dev.configure_multisynth(
        7, PLL.B, ms7, options=OutputOptions(drive_strength=DriveStrength.MA_6)
    )

    # Registers 0..7 were NOT overwritten!
    assert bus.registers[REG_DEVICE_STATUS] == 0x01
    # Reg 90/91 hold even integer dividers directly
    assert bus.registers[REG_MS6_PARAMS] == 24
    assert bus.registers[REG_MS7_PARAMS] == 100
    # Reg 92 holds R6=4 (code 2) in bits 2:0 and R7=16 (code 4) in bits 6:4
    assert bus.registers[REG_CLK6_7_OUTPUT_DIV] == ((4 << 4) | 2)
    # FBA_INT / FBB_INT preserved!
    assert bus.registers[REG_CLK6_CTRL] & CLK_CTRL_INT_BIT
    assert bus.registers[REG_CLK7_CTRL] & CLK_CTRL_INT_BIT
    assert (bus.registers[REG_CLK6_CTRL] & 0x03) == DriveStrength.MA_4
    assert (bus.registers[REG_CLK7_CTRL] & 0x03) == DriveStrength.MA_6


def test_variant_validation_and_disable_state() -> None:
    bus = MemoryI2CTransport()
    with pytest.raises(ConfigurationError):
        Si5351(address=0x61, variant=SI5351A_10MSOP, transport=bus)
    with pytest.raises(FrequencyRangeError):
        Si5351(xtal_freq=float("nan"), transport=bus)
    with pytest.raises(FrequencyRangeError):
        Si5351(xtal_freq=float("inf"), transport=bus)
    with pytest.raises(FrequencyRangeError):
        Si5351(xtal_freq=True, transport=bus)  # type: ignore[arg-type]

    dev = Si5351(variant=SI5351A_10MSOP, transport=bus)
    with pytest.raises(ConfigurationError):
        dev.set_frequency(3, 10_000_000)

    dev.set_output_disable_state(1, DisableState.HI_Z)
    assert bus.registers[REG_CLK3_0_DISABLE_STATE] == (DisableState.HI_Z << 2)


@pytest.mark.parametrize(
    "f_out",
    [
        18_455,
        20_000,
        32_768,
        100_000,
        500_000,
        1_000_000,
        2_000_000,
        2_362_204,
        10_000_000,
        150_000_000,
    ],
)
def test_ms67_full_frequency_range(f_out: float) -> None:
    sol = calculate_single_output(f_out, 25_000_000, is_ms67=True)
    assert sol.multisynth.is_ms67 is True
    assert 6 <= sol.multisynth.d <= 254
    assert sol.multisynth.d % 2 == 0
    assert sol.multisynth.e == 0
    assert sol.multisynth.integer_mode is False
    assert 600_000_000 <= sol.pll.vco_hz <= 900_000_000
    assert abs(sol.error_hz) < 0.05


def test_ms67_out_of_range_and_force_fractional() -> None:
    with pytest.raises(FrequencyRangeError):
        calculate_single_output(18_454, 25_000_000, is_ms67=True)
    with pytest.raises(FrequencyRangeError):
        calculate_single_output(150_000_001, 25_000_000, is_ms67=True)
    with pytest.raises(ConfigurationError):
        calculate_single_output(10_000_000, 25_000_000, is_ms67=True, force_fractional_ms=True)

    sol = calculate_single_output(10_000_000, 25_000_000, force_fractional_ms=True)
    assert sol.multisynth.integer_mode is False
    assert sol.multisynth.d > 8

    with pytest.raises(FrequencyRangeError, match="divider > 8"):
        calculate_single_output(112_500_000, 25_000_000, force_fractional_ms=True)


def test_encode_p_registers_limits_and_device_helpers() -> None:
    buf = encode_p_registers(0x3FFFF, 0xFFFFF, 0xFFFFF, r_code=7, divby4=True)
    assert buf == [0xFF, 0xFF, 0x7F, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF]
    with pytest.raises(FrequencyRangeError):
        encode_p_registers(0x40000, 0, 1)
    with pytest.raises(FrequencyRangeError):
        encode_p_registers(0, 0, 0)

    bus = MemoryI2CTransport()
    with Si5351(variant=SI5351A_10MSOP, transport=bus) as dev:
        dev.reset_pll(datasheet_seq=True)
        assert bus.writes[-1] == (REG_PLL_RESET, [0xAC])
        dev.power_down_unused_outputs()
        for idx in (3, 4, 5, 6, 7):
            assert bus.registers[REG_CLK0_CTRL + idx] & CLK_CTRL_PDN_BIT
    # Injected transport is NOT closed by Si5351.__exit__
    assert bus.closed is False
