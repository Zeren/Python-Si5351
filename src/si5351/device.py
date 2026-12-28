"""High-level Si5351A/B/C-B device driver built on top of I2CTransport."""

from __future__ import annotations

import logging
import time
import warnings
from collections.abc import Iterable

from .calc import (
    FrequencyLike,
    calculate_single_output,
    effective_xtal_hz,
    encode_p_registers,
    r_divider_to_code,
    to_fraction,
)
from .models import (
    ConfigurationError,
    DeviceStatus,
    FrequencyPlan,
    MultiSynthConfig,
    OutputOptions,
    PllConfig,
    SpreadSpectrumConfig,
    SynthSolution,
    TransportError,
)
from .planning import (
    calculate_phase_offset_deg,
    calculate_phase_offset_seconds,
    calculate_spread_spectrum,
    encode_spread_spectrum_registers,
)
from .registers import (
    CLK_CTRL_IDRV_MASK,
    CLK_CTRL_INT_BIT,
    CLK_CTRL_INV_BIT,
    CLK_CTRL_MS_SRC_PLLB_BIT,
    CLK_CTRL_PDN_BIT,
    CLK_CTRL_SRC_SHIFT,
    CLKIN_DIV_MASK,
    CLKIN_DIV_SHIFT,
    FANOUT_CLKIN_BIT,
    FANOUT_MS_BIT,
    FANOUT_XO_BIT,
    I2C_ADDRESS_DEFAULT,
    MS_BASE_ADDRESSES,
    PHOFF_MASK,
    PLL,
    PLL_INPUT_PLLA_SRC_BIT,
    PLL_INPUT_PLLB_SRC_BIT,
    PLL_RESET_BOTH_DATASHEET,
    PLL_RESET_PLLA_BIT,
    PLL_RESET_PLLB_BIT,
    REG_CLK0_CTRL,
    REG_CLK0_PHOFF,
    REG_CLK3_0_DISABLE_STATE,
    REG_CLK6_7_OUTPUT_DIV,
    REG_CLK6_CTRL,
    REG_CLK7_4_DISABLE_STATE,
    REG_CLK7_CTRL,
    REG_CRYSTAL_LOAD,
    REG_DEVICE_STATUS,
    REG_FANOUT_ENABLE,
    REG_INT_STATUS_MASK,
    REG_INT_STATUS_STICKY,
    REG_MS6_PARAMS,
    REG_MS7_PARAMS,
    REG_MSNA_BASE,
    REG_MSNB_BASE,
    REG_OUTPUT_ENABLE_CTRL,
    REG_PLL_INPUT_SOURCE,
    REG_PLL_RESET,
    REG_SSC_BASE,
    REG_SSC_ENABLE,
    SSC_ENABLE_BIT,
    STATUS_LOL_A_MASK,
    STATUS_LOL_B_MASK,
    STATUS_LOS_CLKIN_MASK,
    STATUS_LOS_XTAL_MASK,
    STATUS_REVID_MASK,
    STATUS_SYS_INIT_MASK,
    XTAL_CL_MASK,
    XTAL_CL_RESERVED_VALUE,
    XTAL_FREQ_25MHZ,
    ClkinDiv,
    ClockSource,
    CrystalLoad,
    DisableState,
    PllSource,
    SpreadSpectrumMode,
)
from .transport import I2CTransport, SMBusTransport
from .variants import SI5351A_10MSOP, Si5351Variant

logger = logging.getLogger(__name__)


class Si5351:
    """Driver for Si5351A/B/C-B clock generators.

    Defaults to ``SI5351A_10MSOP`` (matching ``Si5351A-B-GTR``: 3 outputs CLK0-CLK2,
    fixed I2C address 0x60, XTAL-only reference).
    """

    def __init__(
        self,
        address: int = I2C_ADDRESS_DEFAULT,
        i2c_bus: int = 1,
        *,
        variant: Si5351Variant = SI5351A_10MSOP,
        xtal_freq: FrequencyLike = XTAL_FREQ_25MHZ,
        crystal_load: CrystalLoad = CrystalLoad.PF_10,
        crystal_ppm: float = 0.0,
        transport: I2CTransport | None = None,
    ) -> None:
        if address not in variant.valid_i2c_addresses:
            allowed = ", ".join(f"0x{a:02X}" for a in variant.valid_i2c_addresses)
            raise ConfigurationError(
                f"I2C address 0x{address:02X} is invalid for {variant.name} (allowed: {allowed})"
            )
        xtal_frac = to_fraction(xtal_freq)
        if xtal_frac <= 0:
            raise ConfigurationError(f"Crystal frequency must be > 0, got {xtal_freq}")
        if not (25_000_000 <= float(xtal_frac) <= 27_000_000):
            warnings.warn(
                f"Crystal frequency {float(xtal_frac) / 1e6:.6f} MHz is outside datasheet "
                "specification (25-27 MHz).",
                UserWarning,
                stacklevel=2,
            )

        self.address = address
        self.i2c_bus = i2c_bus
        self.variant = variant
        self.xtal_freq = xtal_freq
        self.crystal_load = crystal_load
        self.crystal_ppm = crystal_ppm

        self.plla_config: PllConfig | None = None
        self.pllb_config: PllConfig | None = None
        self._output_pll: dict[int, PLL] = {}

        self._owns_transport = transport is None
        self.transport: I2CTransport = (
            SMBusTransport(address=address, bus_num=i2c_bus) if transport is None else transport
        )

    def __enter__(self) -> Si5351:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying I2C transport if owned by this instance."""
        if self._owns_transport:
            self.transport.close()

    # ------------------------------------------------------------------
    # Validation helpers
    # ------------------------------------------------------------------
    def _validate_output(self, output: int) -> None:
        if output not in self.variant.output_indices:
            raise ConfigurationError(
                f"Output CLK{output} is not available on {self.variant.name} "
                f"(valid: {self.variant.output_indices})"
            )

    @staticmethod
    def _validate_pll(pll: PLL) -> PLL:
        if pll not in (PLL.A, PLL.B):
            raise ConfigurationError(f"Invalid PLL selector: {pll!r}; expected PLL.A or PLL.B")
        return PLL(pll)

    # ------------------------------------------------------------------
    # Status & Initialization (Si5351-B.pdf Fig. 10, AN619 Reg 0 & 183)
    # ------------------------------------------------------------------
    def read_status(self) -> DeviceStatus:
        """Read and decode Register 0 (Device Status)."""
        raw = self.transport.read_byte(REG_DEVICE_STATUS)
        return DeviceStatus(
            sys_init=bool(raw & STATUS_SYS_INIT_MASK),
            lol_b=bool(raw & STATUS_LOL_B_MASK),
            lol_a=bool(raw & STATUS_LOL_A_MASK),
            los_clkin=bool(raw & STATUS_LOS_CLKIN_MASK),
            los_xtal=bool(raw & STATUS_LOS_XTAL_MASK),
            rev_id=raw & STATUS_REVID_MASK,
            raw=raw,
        )

    def wait_for_init(self, timeout_s: float = 0.1, poll_interval_s: float = 0.001) -> DeviceStatus:
        """Wait until SYS_INIT (Reg 0 bit 7) clears after power-up."""
        deadline = time.monotonic() + timeout_s
        while True:
            status = self.read_status()
            if not status.sys_init:
                return status
            if time.monotonic() >= deadline:
                raise TransportError(
                    f"Si5351 did not complete SYS_INIT within {timeout_s:.3f}s "
                    f"(status=0x{status.raw:02X})"
                )
            time.sleep(poll_interval_s)

    def set_crystal_load(self, load: CrystalLoad) -> None:
        """Write internal crystal load capacitance to Register 183 preserving bits 5:0 = 0x12."""
        value = (int(load) & XTAL_CL_MASK) | XTAL_CL_RESERVED_VALUE
        self.transport.write_byte(REG_CRYSTAL_LOAD, value)
        self.crystal_load = load

    def power_down_unused_outputs(self) -> None:
        """Power down output drivers not bonded on this package (AN619 Section 4.2.5)."""
        for idx in self.variant.unused_output_indices:
            reg = REG_CLK0_CTRL + idx
            current = self.transport.read_byte(reg)
            self.transport.write_byte(reg, current | CLK_CTRL_PDN_BIT)

    def initialize(
        self,
        *,
        wait_init: bool = True,
        interrupt_mask: int = 0xF8,
    ) -> None:
        """Execute the datasheet RAM configuration startup sequence (Si5351-B.pdf Fig. 10).

        Steps:
        1. Wait for SYS_INIT == 0 (optional, recommended after power-on).
        2. Disable all outputs (Reg 3 = 0xFF).
        3. Power down all output drivers (Reg 16..23 = 0x80).
        4. Set interrupt masks (Reg 2).
        5. Write internal crystal load capacitance (Reg 183 = XTAL_CL | 0x12).
        """
        if wait_init:
            self.wait_for_init()
        self.transport.write_byte(REG_OUTPUT_ENABLE_CTRL, 0xFF)
        self.transport.write_block(REG_CLK0_CTRL, [CLK_CTRL_PDN_BIT] * 8)
        self.transport.write_byte(REG_INT_STATUS_MASK, interrupt_mask & 0xFF)
        self.set_crystal_load(self.crystal_load)
        self.plla_config = None
        self.pllb_config = None
        self._output_pll.clear()

    # ------------------------------------------------------------------
    # PLL & Multisynth configuration
    # ------------------------------------------------------------------
    def _set_pll_int_bit(self, pll: PLL, integer_mode: bool) -> None:
        """Update FBA_INT (Reg 22 bit 6) or FBB_INT (Reg 23 bit 6) without clobbering other bits."""
        reg = REG_CLK6_CTRL if pll == PLL.A else REG_CLK7_CTRL
        current = self.transport.read_byte(reg)
        updated = (current | CLK_CTRL_INT_BIT) if integer_mode else (current & ~CLK_CTRL_INT_BIT)
        if updated != current:
            self.transport.write_byte(reg, updated)

    def configure_pll(self, pll: PLL, config: PllConfig, *, reset: bool = False) -> None:
        """Program Feedback Multisynth (MSNA or MSNB) atomically via burst write."""
        pll = self._validate_pll(pll)
        base = REG_MSNA_BASE if pll == PLL.A else REG_MSNB_BASE
        payload = encode_p_registers(config.p1, config.p2, config.p3)
        self.transport.write_block(base, payload)
        self._set_pll_int_bit(pll, config.integer_mode)
        if pll == PLL.A:
            self.plla_config = config
        else:
            self.pllb_config = config
        if reset:
            self.reset_pll(pll)

    def reset_pll(self, *plls: PLL, datasheet_seq: bool = False) -> None:
        """Soft-reset one or both PLLs via Register 177.

        When ``datasheet_seq=True``, writes ``0xAC`` per Si5351-B.pdf Figure 10.
        Otherwise sets only the requested PLL reset bits (``0x20`` for A, ``0x80`` for B).
        """
        if datasheet_seq:
            self.transport.write_byte(REG_PLL_RESET, PLL_RESET_BOTH_DATASHEET)
            return
        targets = plls if plls else (PLL.A, PLL.B)
        mask = 0
        for p in targets:
            p = self._validate_pll(p)
            mask |= PLL_RESET_PLLA_BIT if p == PLL.A else PLL_RESET_PLLB_BIT
        self.transport.write_byte(REG_PLL_RESET, mask)

    def configure_multisynth(
        self,
        output: int,
        pll: PLL,
        config: MultiSynthConfig,
        *,
        options: OutputOptions | None = None,
    ) -> None:
        """Program Output Multisynth (MS0-MS5 or MS6-MS7) and CLKx control register."""
        self._validate_output(output)
        pll = self._validate_pll(pll)
        opts = options if options is not None else OutputOptions()

        if opts.clock_source == ClockSource.MS_SHARED and output in (0, 4):
            raise ConfigurationError(f"ClockSource.MS_SHARED is reserved on CLK{output}")

        if output <= 5:
            if config.is_ms67:
                raise ConfigurationError(f"MS6/MS7 config cannot be applied to CLK{output}")
            r_code = 0 if config.divby4 else r_divider_to_code(config.r)
            payload = encode_p_registers(
                config.p1,
                config.p2,
                config.p3,
                r_code=r_code,
                divby4=config.divby4,
            )
            self.transport.write_block(MS_BASE_ADDRESSES[output], payload)

            ctrl = 0
            if opts.power_down:
                ctrl |= CLK_CTRL_PDN_BIT
            if config.integer_mode and config.e == 0 and config.d % 2 == 0:
                ctrl |= CLK_CTRL_INT_BIT
            if pll == PLL.B:
                ctrl |= CLK_CTRL_MS_SRC_PLLB_BIT
            if opts.invert:
                ctrl |= CLK_CTRL_INV_BIT
            ctrl |= (int(opts.clock_source) & 0x03) << CLK_CTRL_SRC_SHIFT
            ctrl |= int(opts.drive_strength) & CLK_CTRL_IDRV_MASK
            self.transport.write_byte(REG_CLK0_CTRL + output, ctrl)
        else:
            # MS6 / MS7: single-byte divider (Reg 90/91) + shared R6/R7 divider (Reg 92)
            if not config.is_ms67 and (
                config.e != 0 or config.d < 6 or config.d > 254 or config.d % 2 != 0
            ):
                raise ConfigurationError(
                    f"CLK{output} requires an even integer divider in 6..254, got {config.d}"
                )
            ms_reg = REG_MS6_PARAMS if output == 6 else REG_MS7_PARAMS
            self.transport.write_byte(ms_reg, config.d & 0xFF)

            r_code = r_divider_to_code(config.r)
            r_reg_val = self.transport.read_byte(REG_CLK6_7_OUTPUT_DIV)
            r_reg_val = (
                (r_reg_val & ~0x07) | r_code if output == 6 else (r_reg_val & ~0x70) | (r_code << 4)
            )
            self.transport.write_byte(REG_CLK6_7_OUTPUT_DIV, r_reg_val)

            # Preserve bit 6 (FBA_INT on Reg 22, FBB_INT on Reg 23)!
            ctrl_reg = REG_CLK6_CTRL if output == 6 else REG_CLK7_CTRL
            preserved_int = self.transport.read_byte(ctrl_reg) & CLK_CTRL_INT_BIT
            ctrl = preserved_int
            if opts.power_down:
                ctrl |= CLK_CTRL_PDN_BIT
            if pll == PLL.B:
                ctrl |= CLK_CTRL_MS_SRC_PLLB_BIT
            if opts.invert:
                ctrl |= CLK_CTRL_INV_BIT
            ctrl |= (int(opts.clock_source) & 0x03) << CLK_CTRL_SRC_SHIFT
            ctrl |= int(opts.drive_strength) & CLK_CTRL_IDRV_MASK
            self.transport.write_byte(ctrl_reg, ctrl)
        self.set_output_disable_state(output, opts.disable_state)
        self._output_pll[output] = pll

    # ------------------------------------------------------------------
    # Output enable / disable control
    # ------------------------------------------------------------------
    def enable_output(self, output: int, enabled: bool = True) -> None:
        """Enable or disable a single clock output via Register 3 (active low)."""
        self._validate_output(output)
        current = self.transport.read_byte(REG_OUTPUT_ENABLE_CTRL)
        bit = 1 << output
        updated = (current & ~bit) if enabled else (current | bit)
        self.transport.write_byte(REG_OUTPUT_ENABLE_CTRL, updated)

    def set_outputs_enabled(self, outputs: Iterable[int], *, exclusive: bool = False) -> None:
        """Enable the given set of outputs (and disable all others if ``exclusive=True``)."""
        target_mask = 0
        for out in outputs:
            self._validate_output(out)
            target_mask |= 1 << out
        if exclusive:
            reg_val = (~target_mask) & 0xFF
        else:
            current = self.transport.read_byte(REG_OUTPUT_ENABLE_CTRL)
            reg_val = current & ~target_mask
        self.transport.write_byte(REG_OUTPUT_ENABLE_CTRL, reg_val)

    def disable_all_outputs(self) -> None:
        """Disable all clock outputs via Register 3."""
        self.transport.write_byte(REG_OUTPUT_ENABLE_CTRL, 0xFF)

    # ------------------------------------------------------------------
    # Convenience high-level API
    # ------------------------------------------------------------------
    def set_frequency(
        self,
        output: int,
        freq_hz: FrequencyLike,
        *,
        pll: PLL | None = None,
        enable: bool = True,
        reset_pll: bool = True,
        options: OutputOptions | None = None,
    ) -> SynthSolution:
        """Calculate and program a single clock output frequency.

        Defaults to ``PLL.A`` for ``CLK0`` and ``PLL.B`` for ``CLK1..CLK7``.
        """
        self._validate_output(output)
        if pll is None:
            target_pll = PLL.A if output == 0 else PLL.B
            others = [o for o, p in self._output_pll.items() if p == target_pll and o != output]
            if others:
                logger.warning(
                    "Reprogramming PLL.%s implicitly for CLK%d; outputs %s using PLL.%s "
                    "will shift frequency. Pass pll= or use plan_frequencies() to avoid this.",
                    target_pll.name,
                    output,
                    others,
                    target_pll.name,
                )
        else:
            target_pll = self._validate_pll(pll)
        solution = calculate_single_output(
            freq_hz,
            self.xtal_freq,
            crystal_ppm=self.crystal_ppm,
            is_ms67=(output >= 6),
        )
        logger.debug(
            "Si5351 CLK%d -> %.6f MHz (actual %.6f MHz, err %+.6f Hz, VCO %.3f MHz, %s)",
            output,
            solution.target_hz / 1e6,
            solution.actual_hz / 1e6,
            solution.error_hz,
            solution.pll.vco_hz / 1e6,
            "INT" if solution.pll.integer_mode and solution.multisynth.integer_mode else "FRAC",
        )
        self.configure_pll(target_pll, solution.pll, reset=False)
        self.configure_multisynth(output, target_pll, solution.multisynth, options=options)
        if reset_pll:
            self.reset_pll(target_pll)
        if enable:
            self.enable_output(output, True)
        return solution

    def set_output_disable_state(self, output: int, state: DisableState) -> None:
        """Configure the output pin state when disabled via Reg 3 or OEB (Reg 24-25)."""
        self._validate_output(output)
        reg = REG_CLK3_0_DISABLE_STATE if output < 4 else REG_CLK7_4_DISABLE_STATE
        shift = (output % 4) * 2
        current = self.transport.read_byte(reg)
        updated = (current & ~(0x03 << shift)) | ((int(state) & 0x03) << shift)
        self.transport.write_byte(reg, updated)

    # ------------------------------------------------------------------
    # Phase 3: advanced IC features
    # ------------------------------------------------------------------
    def read_sticky_status(self) -> DeviceStatus:
        """Read and decode Register 1 (Interrupt Status Sticky)."""
        raw = self.transport.read_byte(REG_INT_STATUS_STICKY)
        return DeviceStatus(
            sys_init=bool(raw & STATUS_SYS_INIT_MASK),
            lol_b=bool(raw & STATUS_LOL_B_MASK),
            lol_a=bool(raw & STATUS_LOL_A_MASK),
            los_clkin=bool(raw & STATUS_LOS_CLKIN_MASK),
            los_xtal=bool(raw & STATUS_LOS_XTAL_MASK),
            rev_id=raw & STATUS_REVID_MASK,
            raw=raw,
        )

    def clear_sticky_status(self, mask: int = 0xF8) -> None:
        """Clear latched sticky bits in Register 1 (write 0 to clear selected bits)."""
        current = self.transport.read_byte(REG_INT_STATUS_STICKY)
        self.transport.write_byte(REG_INT_STATUS_STICKY, current & ~(mask & 0xF8))

    def set_phase_offset(self, output: int, offset_steps: int) -> None:
        """Write raw initial phase offset (0..127 steps of Tvco/4) to Reg 165..170."""
        self._validate_output(output)
        if output > 5:
            raise ConfigurationError("Initial phase offset is only supported on CLK0..CLK5")
        if not (0 <= offset_steps <= PHOFF_MASK):
            raise ConfigurationError(f"offset_steps must be 0..{PHOFF_MASK}, got {offset_steps}")
        self.transport.write_byte(REG_CLK0_PHOFF + output, offset_steps & PHOFF_MASK)

    def set_phase_offset_deg(self, output: int, ms_config: MultiSynthConfig, degrees: float) -> int:
        """Calculate and program initial phase offset in degrees for CLK0..CLK5."""
        if ms_config.integer_mode:
            raise ConfigurationError(
                "Phase offset requires MSx_INT = 0 (use force_fractional_ms=True)"
            )
        steps = calculate_phase_offset_deg(degrees, ms_config)
        self.set_phase_offset(output, steps)
        return steps

    def set_phase_offset_seconds(self, output: int, vco_hz: FrequencyLike, seconds: float) -> int:
        """Calculate and program initial phase offset in seconds for CLK0..CLK5."""
        steps = calculate_phase_offset_seconds(seconds, vco_hz)
        self.set_phase_offset(output, steps)
        return steps

    def set_quadrature_iq(
        self,
        output_i: int,
        output_q: int,
        freq_hz: FrequencyLike,
        *,
        pll: PLL = PLL.A,
        enable: bool = True,
        options: OutputOptions | None = None,
    ) -> tuple[SynthSolution, int]:
        """Configure two outputs as a 90-degree quadrature I/Q pair sharing one PLL.

        Valid when the resulting even MS divider satisfies ``10 <= d <= 126`` with ``R = 1``
        (approximately 4.76 MHz .. 90 MHz for a 600..900 MHz VCO).
        """
        self._validate_output(output_i)
        self._validate_output(output_q)
        if output_i == output_q:
            raise ConfigurationError("I and Q outputs must be different channels")
        if output_i > 5 or output_q > 5:
            raise ConfigurationError("Quadrature I/Q phase offset requires CLK0..CLK5")
        pll = self._validate_pll(pll)

        sol = calculate_single_output(
            freq_hz,
            self.xtal_freq,
            crystal_ppm=self.crystal_ppm,
            force_fractional_ms=True,
            max_ms_div=PHOFF_MASK,
        )
        if sol.multisynth.r != 1:
            raise ConfigurationError(
                "Quadrature I/Q phase offset requires R=1 (frequency >= ~4.76 MHz)"
            )
        phoff_q = calculate_phase_offset_deg(90.0, sol.multisynth)

        self.configure_pll(pll, sol.pll, reset=False)
        self.configure_multisynth(output_i, pll, sol.multisynth, options=options)
        self.configure_multisynth(output_q, pll, sol.multisynth, options=options)
        self.set_phase_offset(output_i, 0)
        self.set_phase_offset(output_q, phoff_q)
        # PLL reset is required for deterministic phase alignment (AN619 Section 6)
        self.reset_pll(pll)
        if enable:
            self.set_outputs_enabled((output_i, output_q), exclusive=False)
        return sol, phoff_q

    def configure_spread_spectrum(
        self,
        amplitude_percent: float,
        *,
        mode: SpreadSpectrumMode = SpreadSpectrumMode.DOWN,
        enable: bool = True,
    ) -> SpreadSpectrumConfig:
        """Configure PLLA spread spectrum (Reg 149..161) and clear FBA_INT (AN619 Sec. 5)."""
        if self.plla_config is None:
            raise ConfigurationError("PLLA must be configured before enabling spread spectrum")
        pfd = effective_xtal_hz(self.xtal_freq, self.crystal_ppm)
        cfg = calculate_spread_spectrum(self.plla_config, pfd, amplitude_percent, mode=mode)
        # AN619 Section 5: FBA_INT must be 0 when spread spectrum is enabled
        self._set_pll_int_bit(PLL.A, False)
        payload = encode_spread_spectrum_registers(cfg, enable=enable)
        self.transport.write_block(REG_SSC_BASE, payload)
        return cfg

    def disable_spread_spectrum(self) -> None:
        """Disable PLLA spread spectrum (clear SSC_EN bit in Register 149)."""
        current = self.transport.read_byte(REG_SSC_ENABLE)
        self.transport.write_byte(REG_SSC_ENABLE, current & ~SSC_ENABLE_BIT)

    def set_fanout(self, *, clkin: bool = False, xo: bool = False, ms: bool = False) -> None:
        """Enable bypass fanout paths in Register 187."""
        if clkin and not self.variant.has_clkin:
            raise ConfigurationError(f"CLKIN fanout is not available on {self.variant.name}")
        val = 0
        if clkin:
            val |= FANOUT_CLKIN_BIT
        if xo:
            val |= FANOUT_XO_BIT
        if ms:
            val |= FANOUT_MS_BIT
        self.transport.write_byte(REG_FANOUT_ENABLE, val)

    def set_pll_input_source(
        self,
        pll: PLL,
        source: PllSource,
        *,
        clkin_div: ClkinDiv = ClkinDiv.DIV_1,
    ) -> None:
        """Select XTAL or CLKIN as PLL reference source (Reg 15; CLKIN is Si5351C only)."""
        pll = self._validate_pll(pll)
        if source == PllSource.CLKIN and not self.variant.has_clkin:
            raise ConfigurationError(f"CLKIN input is not available on {self.variant.name}")
        current = self.transport.read_byte(REG_PLL_INPUT_SOURCE)
        bit = PLL_INPUT_PLLA_SRC_BIT if pll == PLL.A else PLL_INPUT_PLLB_SRC_BIT
        updated = (current | bit) if source == PllSource.CLKIN else (current & ~bit)
        if source == PllSource.CLKIN:
            updated = (updated & ~CLKIN_DIV_MASK) | ((int(clkin_div) & 0x03) << CLKIN_DIV_SHIFT)
        self.transport.write_byte(REG_PLL_INPUT_SOURCE, updated)

    def apply_plan(
        self,
        plan: FrequencyPlan,
        *,
        initialize_first: bool = False,
        enable: bool = True,
        options: OutputOptions | None = None,
    ) -> None:
        """Program a complete ``FrequencyPlan`` cleanly with a single PLL reset."""
        if initialize_first:
            self.initialize()
        used_plls: list[PLL] = []
        if plan.plla is not None:
            self.configure_pll(PLL.A, plan.plla, reset=False)
            used_plls.append(PLL.A)
        if plan.pllb is not None:
            self.configure_pll(PLL.B, plan.pllb, reset=False)
            used_plls.append(PLL.B)
        for out_idx, out_plan in plan.outputs.items():
            self.configure_multisynth(out_idx, out_plan.pll, out_plan.multisynth, options=options)
            if out_plan.phase_offset_deg != 0.0:
                self.set_phase_offset_deg(out_idx, out_plan.multisynth, out_plan.phase_offset_deg)
        if used_plls:
            self.reset_pll(*used_plls)
        if enable and plan.outputs:
            self.set_outputs_enabled(plan.outputs.keys(), exclusive=False)
