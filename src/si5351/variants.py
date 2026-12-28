"""Hardware variant profiles for the Si5351A/B/C-B device family.

Note: AN619 covers 10-MSOP and 20-QFN packages. For 16-QFN (GM1) specifics, see AN1234.
"""

from __future__ import annotations

from dataclasses import dataclass

from .registers import I2C_ADDRESS_ALT, I2C_ADDRESS_DEFAULT


@dataclass(frozen=True, slots=True)
class Si5351Variant:
    """Describes pinout capabilities and limits for a specific Si5351 part."""

    name: str
    package: str
    num_outputs: int
    valid_i2c_addresses: tuple[int, ...]
    has_clkin: bool = False
    has_vcxo: bool = False
    has_oeb_pin: bool = False
    has_ssen_pin: bool = False
    has_intr_pin: bool = False
    shared_vddo: bool = False
    all_output_indices: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6, 7)

    @property
    def output_indices(self) -> tuple[int, ...]:
        """Clock output indices physically bonded on this package."""
        return tuple(range(self.num_outputs))

    @property
    def unused_output_indices(self) -> tuple[int, ...]:
        """Internal clock drivers not bonded on this package (should be powered down)."""
        return tuple(i for i in self.all_output_indices if i >= self.num_outputs)


# Primary target: Si5351A-B-GTR (10-MSOP, blank, tape & reel)
SI5351A_10MSOP = Si5351Variant(
    name="Si5351A-10MSOP",
    package="10-MSOP",
    num_outputs=3,
    valid_i2c_addresses=(I2C_ADDRESS_DEFAULT,),
    shared_vddo=True,
)

SI5351A_16QFN = Si5351Variant(
    name="Si5351A-16QFN",
    package="16-QFN",
    num_outputs=4,
    valid_i2c_addresses=(I2C_ADDRESS_DEFAULT, I2C_ADDRESS_ALT),
    has_oeb_pin=True,
)

SI5351A_20QFN = Si5351Variant(
    name="Si5351A-20QFN",
    package="20-QFN",
    num_outputs=8,
    valid_i2c_addresses=(I2C_ADDRESS_DEFAULT, I2C_ADDRESS_ALT),
    has_oeb_pin=True,
    has_ssen_pin=True,
)

SI5351B_16QFN = Si5351Variant(
    name="Si5351B-16QFN",
    package="16-QFN",
    num_outputs=4,
    valid_i2c_addresses=(I2C_ADDRESS_DEFAULT,),
    has_vcxo=True,
    has_oeb_pin=True,
)

SI5351B_20QFN = Si5351Variant(
    name="Si5351B-20QFN",
    package="20-QFN",
    num_outputs=8,
    valid_i2c_addresses=(I2C_ADDRESS_DEFAULT,),
    has_vcxo=True,
    has_oeb_pin=True,
    has_ssen_pin=True,
)

SI5351C_16QFN = Si5351Variant(
    name="Si5351C-16QFN",
    package="16-QFN",
    num_outputs=4,
    valid_i2c_addresses=(I2C_ADDRESS_DEFAULT,),
    has_clkin=True,
    has_oeb_pin=True,
)

SI5351C_20QFN = Si5351Variant(
    name="Si5351C-20QFN",
    package="20-QFN",
    num_outputs=8,
    valid_i2c_addresses=(I2C_ADDRESS_DEFAULT,),
    has_clkin=True,
    has_oeb_pin=True,
    has_intr_pin=True,
)

VARIANTS: dict[str, Si5351Variant] = {
    v.name: v
    for v in (
        SI5351A_10MSOP,
        SI5351A_16QFN,
        SI5351A_20QFN,
        SI5351B_16QFN,
        SI5351B_20QFN,
        SI5351C_16QFN,
        SI5351C_20QFN,
    )
}
