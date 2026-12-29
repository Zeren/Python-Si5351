# Python-Si5351

[English](README.md) | [Čeština](README.cs.md)

Modern Python library and CLI for programming **Si5351A / Si5351B / Si5351C** clock generators on Linux SBCs (Raspberry Pi, Orange Pi, etc.).

Primarily targeting **`Si5351A-B-GTR`** (10-MSOP, 3 outputs `CLK0–CLK2`, fixed I2C address `0x60`), while supporting the full Si5351A/B/C family (16-QFN and 20-QFN).

## Features

- **Exact frequency synthesis without `numpy`** (`fractions.Fraction` + `limit_denominator(1_048_575)`):
  - frequency range `2.5 kHz – 200 MHz` (MS0–MS5) and `~18.5 kHz – 150 MHz` (MS6–MS7),
  - strict VCO bounds `600–900 MHz`, proper `b < c` and `e < f` handling,
  - automatic preference for *Integer-Integer* mode (`FBA_INT`/`FBB_INT` + `MSx_INT` for even `d` only),
  - crystal **ppm** calibration offset and internal load capacitance **6 / 8 / 10 pF** (Reg 183 including required bits `0x12`),
  - atomic I2C burst writes (`write_i2c_block_data`), `SYS_INIT` polling, datasheet startup sequence, and power-down of unused drivers (`CLK3–CLK7` on `Si5351A-B-GTR`).
- **Multi-output frequency planner** (`plan_frequencies`) with PLL sharing and enforcement of max 2 unique frequencies above `112.5 MHz`.
- **Advanced IC features:**
  - initial phase offset and **90° quadrature I/Q** helper (`set_quadrature_iq`),
  - **spread spectrum** on PLLA (down −0.1% to −2.5%, center ±0.1% to ±1.5%),
  - drive strength (2/4/6/8 mA), output invert (180°), disable states (`LOW`/`HIGH`/`Hi-Z`/`NEVER`),
  - reading/clearing device status (`SYS_INIT`, `LOL_A/B`, `LOS_XTAL`, `LOS_CLKIN`, `REVID`),
  - fanout bypass and `CLKIN` source selection (for `Si5351C`).
- **Ready for `uv`**, typed API (`py.typed`), `si5351` CLI, and `MemoryI2CTransport` for hardware-free testing.

## Installation (`uv`)

```bash
uv sync                # development environment including pytest and ruff
uv run pytest          # run unit tests (no I2C hardware required)
uv run ruff check      # lint checks
```

Add as a dependency to another project:

```bash
uv add "python-si5351 @ git+https://github.com/Zeren/Python-Si5351.git"
```

## SBC Wiring (`Si5351A-B-GTR`)

- I2C bus: typically `/dev/i2c-1` (on Raspberry Pi, enable I2C and add your user to the `i2c` group).
- 7-bit address: fixed **`0x60`** (the 10-MSOP package has no `A0` pin).
- Verify bus detection: `i2cdetect -y 1` (should show address `60`).
- Power sequencing: `VDDO` must power up before or simultaneously with `VDD`; use SDA/SCL pull-up resistors of at least 1 kΩ (e.g. 4.7 kΩ to 3.3 V).

## Python Usage

### Multi-output setup (`Si5351A-B-GTR`)

```python
from si5351 import (
    SI5351A_10MSOP,
    CrystalLoad,
    Si5351,
    plan_frequencies,
)

plan = plan_frequencies(
    {0: 10_000_000, 1: 25_000_000, 2: 14_074_000},
    xtal_hz=25_000_000,
    crystal_ppm=0.0,
    variant=SI5351A_10MSOP,
)

with Si5351(address=0x60, i2c_bus=1, crystal_load=CrystalLoad.PF_10) as synt:
    synt.apply_plan(plan, initialize_first=True)
    print(synt.read_status())
```

### 90° Quadrature I/Q Output (SDR)

```python
from si5351 import PLL, Si5351

with Si5351(address=0x60, i2c_bus=1) as synt:
    synt.initialize()
    sol, phoff = synt.set_quadrature_iq(0, 1, 14_074_000, pll=PLL.A)
    print(f"I/Q @ {sol.actual_hz / 1e6:.6f} MHz, CLK1 PHOFF={phoff}")
```

### Offline Calculation (No Hardware)

```python
from si5351 import calculate_single_output

sol = calculate_single_output(149_999_000, 25_000_000)
print(sol.pll, sol.multisynth, f"err={sol.error_hz:+.6f} Hz")
```

## CLI (`si5351`)

```bash
uv run si5351 calc 14.074MHz --xtal 25MHz --ppm 2.5
uv run si5351 plan --clk0 10MHz --clk1 25MHz --clk2 125MHz
uv run si5351 set --bus 1 --addr 0x60 --init --clk0 10MHz --clk1 25MHz
uv run si5351 status --bus 1 --addr 0x60
uv run si5351 disable --bus 1 --addr 0x60
```

## Reference Documentation

- Skyworks *Si5351A/B/C-B Datasheet*, Rev. 1.3
- Skyworks *AN619: Manually Generating an Si5351 Register Map for 10-MSOP and 20-QFN Devices*, Rev. 0.8 (for 16-QFN, see *AN1234*)

## License

[CC0 1.0 Universal](LICENSE)
