"""Register map, bit masks, hardware limits, and enums for Si5351A/B/C-B.

References:
- Skyworks Si5351A/B/C-B Datasheet, Rev. 1.3 (2021-08-27)
- Skyworks AN619: Manually Generating an Si5351 Register Map for 10-MSOP and 20-QFN, Rev. 0.8
"""

from __future__ import annotations

from enum import IntEnum

# ---------------------------------------------------------------------------
# I2C addresses (7-bit)
# ---------------------------------------------------------------------------
I2C_ADDRESS_DEFAULT = 0x60
I2C_ADDRESS_ALT = 0x61  # Only on 16-QFN / 20-QFN Si5351A with A0 pulled high

# ---------------------------------------------------------------------------
# Frequency & divider limits (Si5351-B.pdf Tables 5-7, AN619 Sections 2-6)
# ---------------------------------------------------------------------------
VCO_MIN_HZ = 600_000_000
VCO_MAX_HZ = 900_000_000

OUT_MIN_HZ = 2_500
OUT_MAX_HZ = 200_000_000
OUT_DIVBY4_THRESHOLD_HZ = 150_000_000
OUT_MS_INT_ONLY_THRESHOLD_HZ = 112_500_000  # 900 MHz / 8
OUT_R_DIV_THRESHOLD_HZ = 500_000

FB_MIN_A = 15
FB_MAX_A = 90
FB_MAX_DENOM = 1_048_575  # 2**20 - 1

MS_MIN_FRAC_DIV = 8
MS_MAX_DIV = 2048
MS_MAX_DENOM = 1_048_575  # 2**20 - 1
MS67_MIN_DIV = 6
MS67_MAX_DIV = 254

CLKIN_MIN_HZ = 10_000_000
CLKIN_MAX_HZ = 100_000_000
PFD_MIN_HZ = 10_000_000
# Conservative limit from Si5351-B.pdf Section 4.1.2 (30 MHz); AN619 Section 3.1.2 states 40 MHz.
PFD_MAX_HZ = 30_000_000

XTAL_FREQ_25MHZ = 25_000_000
XTAL_FREQ_27MHZ = 27_000_000

VALID_R_DIVIDERS: tuple[int, ...] = (1, 2, 4, 8, 16, 32, 64, 128)

# ---------------------------------------------------------------------------
# Register addresses (AN619 Section 8.1 & 9)
# ---------------------------------------------------------------------------
REG_DEVICE_STATUS = 0
REG_INT_STATUS_STICKY = 1
REG_INT_STATUS_MASK = 2
REG_OUTPUT_ENABLE_CTRL = 3
REG_OEB_PIN_ENABLE_MASK = 9
REG_PLL_INPUT_SOURCE = 15

REG_CLK0_CTRL = 16
REG_CLK1_CTRL = 17
REG_CLK2_CTRL = 18
REG_CLK3_CTRL = 19
REG_CLK4_CTRL = 20
REG_CLK5_CTRL = 21
REG_CLK6_CTRL = 22
REG_CLK7_CTRL = 23

REG_CLK3_0_DISABLE_STATE = 24
REG_CLK7_4_DISABLE_STATE = 25

REG_MSNA_BASE = 26  # 26..33 (8 bytes)
REG_MSNB_BASE = 34  # 34..41 (8 bytes)

REG_MS0_BASE = 42  # 42..49 (8 bytes)
REG_MS1_BASE = 50  # 50..57 (8 bytes)
REG_MS2_BASE = 58  # 58..65 (8 bytes)
REG_MS3_BASE = 66  # 66..73 (8 bytes)
REG_MS4_BASE = 74  # 74..81 (8 bytes)
REG_MS5_BASE = 82  # 82..89 (8 bytes)
REG_MS6_PARAMS = 90  # 1 byte (even integer 6..254)
REG_MS7_PARAMS = 91  # 1 byte (even integer 6..254)
REG_CLK6_7_OUTPUT_DIV = 92

REG_SSC_BASE = 149  # 149..161 (13 bytes)
REG_SSC_ENABLE = 149
REG_SSC_MODE = 151

REG_VCXO_BASE = 162  # 162..164 (3 bytes)

REG_CLK0_PHOFF = 165
REG_CLK1_PHOFF = 166
REG_CLK2_PHOFF = 167
REG_CLK3_PHOFF = 168
REG_CLK4_PHOFF = 169
REG_CLK5_PHOFF = 170

REG_PLL_RESET = 177
REG_CRYSTAL_LOAD = 183
REG_FANOUT_ENABLE = 187

MS_BASE_ADDRESSES: tuple[int, ...] = (
    REG_MS0_BASE,
    REG_MS1_BASE,
    REG_MS2_BASE,
    REG_MS3_BASE,
    REG_MS4_BASE,
    REG_MS5_BASE,
)

CLK_CTRL_REGISTERS: tuple[int, ...] = (
    REG_CLK0_CTRL,
    REG_CLK1_CTRL,
    REG_CLK2_CTRL,
    REG_CLK3_CTRL,
    REG_CLK4_CTRL,
    REG_CLK5_CTRL,
    REG_CLK6_CTRL,
    REG_CLK7_CTRL,
)

CLK_PHOFF_REGISTERS: tuple[int, ...] = (
    REG_CLK0_PHOFF,
    REG_CLK1_PHOFF,
    REG_CLK2_PHOFF,
    REG_CLK3_PHOFF,
    REG_CLK4_PHOFF,
    REG_CLK5_PHOFF,
)

# ---------------------------------------------------------------------------
# Bit masks & fixed reserved values
# ---------------------------------------------------------------------------
# Register 0: Device Status
STATUS_SYS_INIT_MASK = 1 << 7
STATUS_LOL_B_MASK = 1 << 6
STATUS_LOL_A_MASK = 1 << 5
STATUS_LOS_CLKIN_MASK = 1 << 4
STATUS_LOS_XTAL_MASK = 1 << 3
STATUS_REVID_MASK = 0x03

# Register 15: PLL Input Source (AN619 Section 9)
CLKIN_DIV_SHIFT = 6
CLKIN_DIV_MASK = 0x03 << CLKIN_DIV_SHIFT
PLL_INPUT_PLLB_SRC_BIT = 1 << 3
PLL_INPUT_PLLA_SRC_BIT = 1 << 2

# Registers 16-23: CLKx Control
CLK_CTRL_PDN_BIT = 1 << 7
CLK_CTRL_INT_BIT = 1 << 6  # MSx_INT for CLK0..5; FBA_INT for CLK6; FBB_INT for CLK7
CLK_CTRL_MS_SRC_PLLB_BIT = 1 << 5
CLK_CTRL_INV_BIT = 1 << 4
CLK_CTRL_SRC_SHIFT = 2
CLK_CTRL_SRC_MASK = 0x03 << CLK_CTRL_SRC_SHIFT
CLK_CTRL_IDRV_MASK = 0x03

# Register 177: PLL Reset
PLL_RESET_PLLA_BIT = 1 << 5
PLL_RESET_PLLB_BIT = 1 << 7
PLL_RESET_BOTH_DATASHEET = 0xAC  # Si5351-B.pdf Figure 10

# Register 183: Crystal Internal Load Capacitance (bits 5:0 must be 0b010010 = 0x12)
XTAL_CL_RESERVED_VALUE = 0x12
XTAL_CL_MASK = 0xC0

# Register 187: Fanout Enable
FANOUT_CLKIN_BIT = 1 << 7
FANOUT_XO_BIT = 1 << 6
FANOUT_MS_BIT = 1 << 4

# Spread spectrum constants (AN619 Section 5)
SSC_ENABLE_BIT = 1 << 7
SSC_CENTER_MODE_BIT = 1 << 7
SSC_MOD_RATE_HZ = 31_500
SSC_DENOM = 32_767  # 0x7FFF

# Phase offset register mask (AN619 Reg 165-170: bits 6:0)
PHOFF_MASK = 0x7F


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class PLL(IntEnum):
    """Phase-locked loop selector."""

    A = 0
    B = 1


class CrystalLoad(IntEnum):
    """Internal crystal load capacitance values (Register 183 bits 7:6)."""

    PF_6 = 1 << 6
    PF_8 = 2 << 6
    PF_10 = 3 << 6


class DriveStrength(IntEnum):
    """Output driver current strength / rise-fall control (Registers 16-23 bits 1:0)."""

    MA_2 = 0
    MA_4 = 1
    MA_6 = 2
    MA_8 = 3


class DisableState(IntEnum):
    """Output state when disabled via Register 3 or OEB pin (Registers 24-25)."""

    LOW = 0b00
    HIGH = 0b01
    HI_Z = 0b10
    NEVER = 0b11


class ClockSource(IntEnum):
    """Input multiplexer source for CLKx output driver (Registers 16-23 bits 3:2)."""

    XTAL = 0b00
    CLKIN = 0b01
    MS_SHARED = 0b10  # MS0 for CLK1-3, MS4 for CLK5-7 (reserved on CLK0/CLK4)
    MS_OWN = 0b11  # MSx for CLKx


class PllSource(IntEnum):
    """Reference source for PLLA / PLLB (Register 15)."""

    XTAL = 0
    CLKIN = 1


class ClkinDiv(IntEnum):
    """CLKIN input divider (Register 15 bits 7:6, Si5351C only)."""

    DIV_1 = 0b00
    DIV_2 = 0b01
    DIV_4 = 0b10
    DIV_8 = 0b11


class SpreadSpectrumMode(IntEnum):
    """Spread spectrum modulation profile on PLLA (Register 151 bit 7)."""

    DOWN = 0
    CENTER = 1
