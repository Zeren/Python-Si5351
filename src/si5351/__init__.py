"""Modern Python library for programming Si5351A/B/C clock generators."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from .calc import (
    calculate_multisynth_for_vco,
    calculate_pll_for_vco,
    calculate_single_output,
    effective_xtal_hz,
    encode_p_registers,
    r_divider_to_code,
    select_r_divider,
)
from .device import Si5351
from .models import (
    ConfigurationError,
    DeviceStatus,
    FrequencyPlan,
    FrequencyRangeError,
    MultiSynthConfig,
    OutputOptions,
    OutputPlan,
    PllConfig,
    Si5351Error,
    SpreadSpectrumConfig,
    SynthSolution,
    TransportError,
)
from .planning import (
    calculate_phase_offset_deg,
    calculate_phase_offset_seconds,
    calculate_spread_spectrum,
    encode_spread_spectrum_registers,
    plan_frequencies,
)
from .registers import (
    I2C_ADDRESS_ALT,
    I2C_ADDRESS_DEFAULT,
    PLL,
    XTAL_FREQ_25MHZ,
    XTAL_FREQ_27MHZ,
    ClkinDiv,
    ClockSource,
    CrystalLoad,
    DisableState,
    DriveStrength,
    PllSource,
    SpreadSpectrumMode,
)
from .transport import I2CTransport, MemoryI2CTransport, SMBusTransport
from .variants import (
    SI5351A_10MSOP,
    SI5351A_16QFN,
    SI5351A_20QFN,
    SI5351B_16QFN,
    SI5351B_20QFN,
    SI5351C_16QFN,
    SI5351C_20QFN,
    VARIANTS,
    Si5351Variant,
)

try:
    __version__ = version("python-si5351")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "0.2.0"

__all__ = [
    "I2C_ADDRESS_ALT",
    "I2C_ADDRESS_DEFAULT",
    "PLL",
    "SI5351A_10MSOP",
    "SI5351A_16QFN",
    "SI5351A_20QFN",
    "SI5351B_16QFN",
    "SI5351B_20QFN",
    "SI5351C_16QFN",
    "SI5351C_20QFN",
    "VARIANTS",
    "XTAL_FREQ_25MHZ",
    "XTAL_FREQ_27MHZ",
    "ClkinDiv",
    "ClockSource",
    "ConfigurationError",
    "CrystalLoad",
    "DeviceStatus",
    "DisableState",
    "DriveStrength",
    "FrequencyPlan",
    "FrequencyRangeError",
    "I2CTransport",
    "MemoryI2CTransport",
    "MultiSynthConfig",
    "OutputOptions",
    "OutputPlan",
    "PllConfig",
    "PllSource",
    "SMBusTransport",
    "Si5351",
    "Si5351Error",
    "Si5351Variant",
    "SpreadSpectrumConfig",
    "SpreadSpectrumMode",
    "SynthSolution",
    "TransportError",
    "__version__",
    "calculate_multisynth_for_vco",
    "calculate_phase_offset_deg",
    "calculate_phase_offset_seconds",
    "calculate_pll_for_vco",
    "calculate_single_output",
    "calculate_spread_spectrum",
    "effective_xtal_hz",
    "encode_p_registers",
    "encode_spread_spectrum_registers",
    "plan_frequencies",
    "r_divider_to_code",
    "select_r_divider",
]
