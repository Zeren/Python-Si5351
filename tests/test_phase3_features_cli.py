"""Tests for Phase 3: spread spectrum, phase offset, I/Q, planning, SMBus mocks, and CLI."""

from __future__ import annotations

import sys
import types

import pytest

from si5351 import (
    PLL,
    SI5351A_10MSOP,
    SI5351A_20QFN,
    SI5351C_20QFN,
    ClkinDiv,
    ConfigurationError,
    FrequencyRangeError,
    MemoryI2CTransport,
    PllConfig,
    PllSource,
    Si5351,
    SMBusTransport,
    SpreadSpectrumMode,
    TransportError,
    calculate_phase_offset_deg,
    calculate_phase_offset_seconds,
    calculate_single_output,
    calculate_spread_spectrum,
    encode_spread_spectrum_registers,
    plan_frequencies,
)
from si5351.cli import main as cli_main
from si5351.cli import parse_frequency_str
from si5351.registers import (
    CLK_CTRL_INT_BIT,
    CLKIN_DIV_SHIFT,
    FANOUT_CLKIN_BIT,
    FANOUT_MS_BIT,
    FANOUT_XO_BIT,
    PLL_INPUT_PLLA_SRC_BIT,
    REG_CLK0_CTRL,
    REG_CLK0_PHOFF,
    REG_CLK1_PHOFF,
    REG_CLK6_CTRL,
    REG_FANOUT_ENABLE,
    REG_INT_STATUS_STICKY,
    REG_OUTPUT_ENABLE_CTRL,
    REG_PLL_INPUT_SOURCE,
    REG_PLL_RESET,
    REG_SSC_BASE,
    REG_SSC_ENABLE,
    REG_SSC_MODE,
    SSC_CENTER_MODE_BIT,
    SSC_ENABLE_BIT,
)


def test_spread_spectrum_down_and_center() -> None:
    pll = PllConfig(a=24, b=0, c=1, vco_hz=600e6, integer_mode=True)

    # AN619 Section 5.1: fPFD = 25 MHz -> SSUDP = floor(25e6 / (4*31500)) = 198
    cfg_down = calculate_spread_spectrum(pll, 25_000_000, 1.0, mode=SpreadSpectrumMode.DOWN)
    assert cfg_down.ssudp == 198
    assert cfg_down.ssdn_p3 == 0x7FFF
    assert (cfg_down.ssup_p1, cfg_down.ssup_p2, cfg_down.ssup_p3) == (0, 0, 1)

    regs = encode_spread_spectrum_registers(cfg_down, enable=True)
    assert len(regs) == 13
    assert regs[0] & SSC_ENABLE_BIT
    assert (regs[2] & SSC_CENTER_MODE_BIT) == 0
    assert (regs[12] & 0xF0) == 0  # SS_NCLK[3:0] must be 0

    cfg_ctr = calculate_spread_spectrum(pll, 25_000_000, 1.0, mode=SpreadSpectrumMode.CENTER)
    regs_ctr = encode_spread_spectrum_registers(cfg_ctr, enable=True)
    assert regs_ctr[2] & SSC_CENTER_MODE_BIT
    assert cfg_ctr.ssup_p3 == 0x7FFF and cfg_ctr.ssdn_p3 == 0x7FFF

    with pytest.raises(ConfigurationError):
        calculate_spread_spectrum(pll, 25_000_000, 2.6, mode=SpreadSpectrumMode.DOWN)
    with pytest.raises(ConfigurationError):
        calculate_spread_spectrum(pll, 25_000_000, 1.6, mode=SpreadSpectrumMode.CENTER)


def test_device_spread_spectrum_clears_fba_int() -> None:
    bus = MemoryI2CTransport()
    dev = Si5351(variant=SI5351A_10MSOP, transport=bus)
    dev.initialize(wait_init=False)
    dev.set_frequency(0, 10_000_000, pll=PLL.A)
    assert bus.registers[REG_CLK6_CTRL] & CLK_CTRL_INT_BIT  # FBA_INT was 1

    dev.configure_spread_spectrum(1.0, mode=SpreadSpectrumMode.DOWN)
    # AN619 Sec 5: FBA_INT must be 0 when spread spectrum is enabled
    assert (bus.registers[REG_CLK6_CTRL] & CLK_CTRL_INT_BIT) == 0
    assert bus.registers[REG_SSC_ENABLE] & SSC_ENABLE_BIT
    assert (bus.registers[REG_SSC_MODE] & SSC_CENTER_MODE_BIT) == 0
    assert any(reg == REG_SSC_BASE and len(vals) == 13 for reg, vals in bus.writes)

    dev.disable_spread_spectrum()
    assert (bus.registers[REG_SSC_ENABLE] & SSC_ENABLE_BIT) == 0


def test_phase_offset_and_quadrature_iq() -> None:
    sol = calculate_single_output(10_000_000, 25_000_000, force_fractional_ms=True)
    assert sol.multisynth.integer_mode is False
    # For R=1 and integer d, 90 deg == d steps of Tvco/4
    steps = calculate_phase_offset_deg(90.0, sol.multisynth)
    assert steps == sol.multisynth.d
    assert calculate_phase_offset_seconds(1e-9, 750_000_000) == 3

    bus = MemoryI2CTransport()
    dev = Si5351(variant=SI5351A_10MSOP, transport=bus)
    dev.initialize(wait_init=False)
    bus.writes.clear()

    sol_iq, phoff_q = dev.set_quadrature_iq(0, 1, 14_074_000, pll=PLL.A)
    assert phoff_q == sol_iq.multisynth.d
    assert bus.registers[REG_CLK0_PHOFF] == 0
    assert bus.registers[REG_CLK1_PHOFF] == phoff_q
    # Both CLK0 and CLK1 must have MSx_INT = 0
    assert (bus.registers[REG_CLK0_CTRL] & CLK_CTRL_INT_BIT) == 0
    assert (bus.registers[REG_CLK0_CTRL + 1] & CLK_CTRL_INT_BIT) == 0
    # PLL reset was issued for deterministic phase alignment
    assert any(reg == REG_PLL_RESET for reg, _ in bus.writes)
    # Both CLK0 and CLK1 enabled
    assert (bus.registers[REG_OUTPUT_ENABLE_CTRL] & 0x03) == 0x00

    # Below ~4.76 MHz, 90 deg exceeds 7-bit PHOFF (127)
    with pytest.raises(FrequencyRangeError):
        dev.set_quadrature_iq(0, 1, 1_000_000)


def test_plan_frequencies_and_apply_plan() -> None:
    # 3 outputs on Si5351A-B-GTR (10-MSOP): 10 MHz, 25 MHz, 125 MHz
    plan = plan_frequencies(
        {0: 10_000_000, 1: 25_000_000, 2: 125_000_000},
        xtal_hz=25_000_000,
        variant=SI5351A_10MSOP,
    )
    assert set(plan.outputs) == {0, 1, 2}
    for op in plan.outputs.values():
        assert abs(op.error_hz) < 0.01

    bus = MemoryI2CTransport()
    dev = Si5351(variant=SI5351A_10MSOP, transport=bus)
    dev.apply_plan(plan, initialize_first=True)
    assert (bus.registers[REG_OUTPUT_ENABLE_CTRL] & 0x07) == 0x00

    # Max 2 unique frequencies > 112.5 MHz
    with pytest.raises(FrequencyRangeError, match=r"112\.5 MHz"):
        plan_frequencies(
            {0: 120_000_000, 1: 130_000_000, 2: 140_000_000},
            variant=SI5351A_10MSOP,
        )

    # Spread spectrum pins CLK1 to PLLA
    plan_ssc = plan_frequencies(
        {0: 10_000_000, 1: 25_000_000, 2: 14_074_000},
        variant=SI5351A_10MSOP,
        spread_spectrum_outputs=(1,),
    )
    assert plan_ssc.outputs[1].pll == PLL.A


def test_fanout_pll_source_and_sticky_status() -> None:
    bus = MemoryI2CTransport({REG_INT_STATUS_STICKY: 0xA8})
    dev_a = Si5351(variant=SI5351A_10MSOP, transport=bus)
    st = dev_a.read_sticky_status()
    assert st.sys_init is True and st.lol_a is True and st.los_xtal is True
    dev_a.clear_sticky_status(0x80)
    assert bus.registers[REG_INT_STATUS_STICKY] == 0x28

    dev_a.set_fanout(xo=True, ms=True)
    assert bus.registers[REG_FANOUT_ENABLE] == (FANOUT_XO_BIT | FANOUT_MS_BIT)
    with pytest.raises(ConfigurationError):
        dev_a.set_fanout(clkin=True)
    with pytest.raises(ConfigurationError):
        dev_a.set_pll_input_source(PLL.A, PllSource.CLKIN)

    # Si5351C supports CLKIN
    dev_c = Si5351(variant=SI5351C_20QFN, transport=bus)
    dev_c.set_fanout(clkin=True, xo=True, ms=True)
    assert bus.registers[REG_FANOUT_ENABLE] == (FANOUT_CLKIN_BIT | FANOUT_XO_BIT | FANOUT_MS_BIT)
    dev_c.set_pll_input_source(PLL.A, PllSource.CLKIN, clkin_div=ClkinDiv.DIV_2)
    assert bus.registers[REG_PLL_INPUT_SOURCE] == (
        PLL_INPUT_PLLA_SRC_BIT | (int(ClkinDiv.DIV_2) << CLKIN_DIV_SHIFT)
    )

    # Si5351A-20QFN supports CLK6/CLK7 in planner
    plan_qfn = plan_frequencies({0: 25_000_000, 6: 12_500_000}, variant=SI5351A_20QFN)
    assert plan_qfn.outputs[6].multisynth.is_ms67 is True


def test_smbus_transport_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, tuple[object, ...]]] = []

    class FakeSMBus:
        def __init__(self, bus_num: int) -> None:
            calls.append(("open", (bus_num,)))
            self.short_read = False
            self.fail_next = False

        def read_byte_data(self, addr: int, reg: int) -> int:
            if self.fail_next:
                raise OSError("NACK")
            return 0x42

        def write_byte_data(self, addr: int, reg: int, val: int) -> None:
            calls.append(("wb", (addr, reg, val)))

        def read_i2c_block_data(self, addr: int, reg: int, length: int) -> list[int]:
            if self.short_read:
                return [1]
            return list(range(length))

        def write_i2c_block_data(self, addr: int, reg: int, data: list[int]) -> None:
            calls.append(("wblk", (addr, reg, len(data))))

        def close(self) -> None:
            calls.append(("close", ()))

    fake_mod = types.ModuleType("smbus2")
    fake_mod.SMBus = FakeSMBus  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "smbus2", fake_mod)

    with SMBusTransport(address=0x60, bus_num=1) as tr:
        assert tr.read_byte(0) == 0x42
        tr.write_block(10, [])  # no-op
        assert not any(c[0] == "wblk" for c in calls)
        tr.write_block(10, list(range(70)))  # 32 + 32 + 6
        assert [c for c in calls if c[0] == "wblk"] == [
            ("wblk", (0x60, 10, 32)),
            ("wblk", (0x60, 42, 32)),
            ("wblk", (0x60, 74, 6)),
        ]
        tr._bus.short_read = True
        with pytest.raises(TransportError, match="short read"):
            tr.read_block(0, 8)
        tr._bus.fail_next = True
        with pytest.raises(TransportError, match="NACK"):
            tr.read_byte(0)

    # Operations after close must raise TransportError
    with pytest.raises(TransportError, match="closed"):
        tr.read_byte(0)
    # Second close is idempotent
    tr.close()
    assert len([c for c in calls if c[0] == "close"]) == 1


def test_cli_offline_commands_and_parser(capsys: pytest.CaptureFixture[str]) -> None:
    assert parse_frequency_str("10MHz") == 10_000_000.0
    assert parse_frequency_str("14.074M") == 14_074_000.0
    assert parse_frequency_str("455kHz") == 455_000.0
    assert parse_frequency_str("2.5k") == 2_500.0
    assert parse_frequency_str("25e6") == 25_000_000.0
    with pytest.raises(ValueError):
        parse_frequency_str("abc")

    assert cli_main(["calc", "14.074MHz"]) == 0
    out = capsys.readouterr().out
    assert "Target:" in out and "PLL:" in out and "MS:" in out

    assert cli_main(["plan", "--clk0", "10MHz", "--clk1", "25MHz", "--clk2", "125MHz"]) == 0
    out = capsys.readouterr().out
    assert "CLK0:" in out and "CLK1:" in out and "CLK2:" in out

    # Reject incomplete Hz suffix
    with pytest.raises(ValueError):
        parse_frequency_str("10h")
    with pytest.raises(ValueError):
        parse_frequency_str("10z")


def test_phase3_verifier_edge_cases(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 1. set_quadrature_iq across 4.8..6.0 MHz on 25 MHz XTAL (previously failed!)
    bus = MemoryI2CTransport()
    dev = Si5351(variant=SI5351A_10MSOP, transport=bus)
    dev.initialize(wait_init=False)
    for freq in (4_800_000, 5_000_000, 5_500_000, 6_000_000):
        sol_iq, phoff_q = dev.set_quadrature_iq(0, 1, freq, pll=PLL.A)
        assert 0 < phoff_q <= 127
        assert abs(sol_iq.error_hz) < 0.01

    # 2. _output_pll warning tracks target_pll accurately (CLK0 warns about CLK1/PLL.A, not PLL.B)
    bus2 = MemoryI2CTransport()
    dev2 = Si5351(variant=SI5351A_10MSOP, transport=bus2)
    dev2.initialize(wait_init=False)
    dev2.set_frequency(1, 25_000_000, pll=PLL.A)
    dev2.set_frequency(2, 10_000_000, pll=PLL.B)
    caplog.clear()
    with caplog.at_level("WARNING"):
        dev2.set_frequency(0, 12_000_000)
    assert "PLL.A" in caplog.text and "[1]" in caplog.text
    assert "PLL.B" not in caplog.text

    # 3. plan_frequencies with 2 high freqs (>112.5 MHz) and SSC on the lower one
    plan_hi = plan_frequencies(
        {0: 120_000_000, 1: 150_000_000, 2: 10_000_000},
        variant=SI5351A_10MSOP,
        spread_spectrum_outputs=(0,),
    )
    assert plan_hi.outputs[0].pll == PLL.A
    assert plan_hi.outputs[1].pll == PLL.B
    # Non-SSC output CLK2 stays isolated on PLL.B
    assert plan_hi.outputs[2].pll == PLL.B

    # 4. OutputOptions.disable_state is applied by apply_plan()
    from si5351 import DisableState, OutputOptions
    from si5351.registers import REG_CLK3_0_DISABLE_STATE

    dev2.apply_plan(plan_hi, options=OutputOptions(disable_state=DisableState.HI_Z))
    assert (bus2.registers[REG_CLK3_0_DISABLE_STATE] & 0x03) == DisableState.HI_Z

    # 5. CLI hardware commands (set / status / disable) via FakeSMBus
    shared_regs: dict[int, int] = {i: 0 for i in range(256)}

    class FakeSMBus:
        def __init__(self, bus_num: int) -> None:
            pass

        def read_byte_data(self, addr: int, reg: int) -> int:
            return shared_regs[reg]

        def write_byte_data(self, addr: int, reg: int, val: int) -> None:
            shared_regs[reg] = val

        def read_i2c_block_data(self, addr: int, reg: int, length: int) -> list[int]:
            return [shared_regs[reg + i] for i in range(length)]

        def write_i2c_block_data(self, addr: int, reg: int, data: list[int]) -> None:
            for i, val in enumerate(data):
                shared_regs[reg + i] = val

        def close(self) -> None:
            pass

    fake_mod = types.ModuleType("smbus2")
    fake_mod.SMBus = FakeSMBus  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "smbus2", fake_mod)

    assert cli_main(["set", "--init", "--clk0", "10MHz", "--clk1", "25MHz"]) == 0
    assert "CLK0 ->" in capsys.readouterr().out
    assert cli_main(["status"]) == 0
    assert "Status 0x" in capsys.readouterr().out
    assert cli_main(["disable"]) == 0
    assert "All outputs disabled." in capsys.readouterr().out
    assert shared_regs[REG_OUTPUT_ENABLE_CTRL] == 0xFF
