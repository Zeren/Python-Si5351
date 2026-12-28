"""Smoke tests for Phase 1: packaging layout, variants, models, and transports."""

from __future__ import annotations

import pytest

import si5351
from si5351 import (
    I2C_ADDRESS_ALT,
    I2C_ADDRESS_DEFAULT,
    SI5351A_10MSOP,
    SI5351A_20QFN,
    SI5351B_20QFN,
    SI5351C_20QFN,
    VARIANTS,
    CrystalLoad,
    I2CTransport,
    MemoryI2CTransport,
    MultiSynthConfig,
    PllConfig,
)


def test_version_and_exports() -> None:
    assert si5351.__version__ == "0.2.0"
    assert SI5351A_10MSOP.name in VARIANTS
    assert len(VARIANTS) == 7


def test_si5351a_10msop_profile() -> None:
    assert SI5351A_10MSOP.num_outputs == 3
    assert SI5351A_10MSOP.output_indices == (0, 1, 2)
    assert SI5351A_10MSOP.unused_output_indices == (3, 4, 5, 6, 7)
    assert SI5351A_10MSOP.valid_i2c_addresses == (I2C_ADDRESS_DEFAULT,)
    assert SI5351A_10MSOP.shared_vddo is True
    assert SI5351A_10MSOP.has_clkin is False
    assert SI5351A_10MSOP.has_vcxo is False
    assert SI5351A_10MSOP.has_oeb_pin is False
    assert SI5351A_10MSOP.has_ssen_pin is False
    assert SI5351A_10MSOP.has_intr_pin is False


def test_other_variant_profiles() -> None:
    assert I2C_ADDRESS_ALT in SI5351A_20QFN.valid_i2c_addresses
    assert SI5351B_20QFN.has_vcxo is True
    assert SI5351C_20QFN.has_clkin is True
    assert SI5351C_20QFN.has_intr_pin is True


def test_crystal_load_encoding() -> None:
    assert CrystalLoad.PF_6 == 0x40
    assert CrystalLoad.PF_8 == 0x80
    assert CrystalLoad.PF_10 == 0xC0


def test_pll_and_ms_integer_p_equations() -> None:
    pll = PllConfig(a=24, b=0, c=1, vco_hz=600e6, integer_mode=True)
    assert (pll.p1, pll.p2, pll.p3) == (2560, 0, 1)

    ms4 = MultiSynthConfig(d=4, e=0, f=1, r=1, integer_mode=True, divby4=True)
    assert (ms4.p1, ms4.p2, ms4.p3) == (0, 0, 1)

    ms_frac = MultiSynthConfig(d=12, e=55, f=91, r=1, integer_mode=False)
    # 128*55 // 91 = 7040 // 91 = 77; rem = 7040 - 91*77 = 33
    assert ms_frac.p1 == 128 * 12 + 77 - 512
    assert ms_frac.p2 == 33
    assert ms_frac.p3 == 91


def test_memory_transport_protocol_and_burst() -> None:
    bus = MemoryI2CTransport({0: 0x05})
    assert isinstance(bus, I2CTransport)
    assert bus.read_byte(0) == 0x05

    bus.write_block(26, [1, 2, 3, 4, 5, 6, 7, 8])
    assert bus.read_block(26, 8) == [1, 2, 3, 4, 5, 6, 7, 8]
    assert bus.writes[-1] == (26, [1, 2, 3, 4, 5, 6, 7, 8])

    bus.write_byte(183, 0xD2)
    assert bus.read_byte(183) == 0xD2

    with pytest.raises(ValueError):
        bus.read_block(0, -1)

    bus.close()
    assert bus.closed is True
