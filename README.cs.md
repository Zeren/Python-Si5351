# Python-Si5351

[English](README.md) | [Čeština](README.cs.md)

Moderní Python knihovna a CLI pro programování generátorů hodin **Si5351A / Si5351B / Si5351C** na linuxových SBC deskách (Raspberry Pi, Orange Pi apod.).

Primárně optimalizováno pro **`Si5351A-B-GTR`** (10-MSOP, 3 výstupy `CLK0–CLK2`, pevná I2C adresa `0x60`), se zachováním podpory pro celou rodinu Si5351A/B/C (16-QFN a 20-QFN).

## Vlastnosti

- **Přesný výpočet frekvence bez `numpy`** (`fractions.Fraction` + `limit_denominator(1_048_575)`):
  - rozsah `2.5 kHz – 200 MHz` (MS0–MS5) a `~18.5 kHz – 150 MHz` (MS6–MS7),
  - striktní kontrola VCO `600–900 MHz`, `b < c`, `e < f`,
  - automatická preference *Integer-Integer* módu (`FBA_INT`/`FBB_INT` + `MSx_INT` jen pro sudé `d`),
  - korekce krystalu v **ppm** a nastavení interní kapacity **6 / 8 / 10 pF** (Reg 183 včetně povinných bitů `0x12`),
  - atomické I2C burst zápisy (`write_i2c_block_data`), čekání na `SYS_INIT`, oficiální startovací sekvence a vypnutí nepoužitých výstupů (`CLK3–CLK7` u `Si5351A-B-GTR`).
- **Multi-output plánovač** (`plan_frequencies`) se sdílením PLL a kontrolou limitu max. 2 unikátních frekvencí nad `112.5 MHz`.
- **Pokročilé funkce IC:**
  - initial phase offset a helper pro **90° kvadraturní I/Q pár** (`set_quadrature_iq`),
  - **spread spectrum** na PLLA (down −0.1 až −2.5 %, center ±0.1 až ±1.5 %),
  - drive strength (2/4/6/8 mA), inverze výstupů (180°), disable states (`LOW`/`HIGH`/`Hi-Z`/`NEVER`),
  - čtení a mazání stavového registru (`SYS_INIT`, `LOL_A/B`, `LOS_XTAL`, `LOS_CLKIN`, `REVID`),
  - fanout bypass a výběr `CLKIN` (pro `Si5351C`).
- **Připraveno pro `uv`**, typované API (`py.typed`), CLI nástroj `si5351` a `MemoryI2CTransport` pro testování bez hardwaru.

## Instalace (`uv`)

```bash
uv sync                # vývojové prostředí vč. pytest a ruff
uv run pytest          # spuštění testů (nevyžaduje I2C HW)
uv run ruff check      # kontrola kódu
```

Přidání jako závislost do jiného projektu:

```bash
uv add "python-si5351 @ git+https://github.com/Zeren/Python-Si5351.git"
```

## Zapojení na SBC (`Si5351A-B-GTR`)

- I2C sběrnice: obvykle `/dev/i2c-1` (na Raspberry Pi vyžaduje povolené I2C a člena skupiny `i2c`).
- 7bit adresa: pevně **`0x60`** (pouzdro 10-MSOP nemá pin `A0`).
- Ověření komunikace: `i2cdetect -y 1` (měla by se zobrazit adresa `60`).
- Napájení: `VDDO` musí naběhnout před nebo současně s `VDD`; pull-up rezistory na SDA/SCL minimálně 1 kΩ (např. 4.7 kΩ na 3.3 V).

## Použití v Pythonu

### Jednoduché nastavení výstupů (`Si5351A-B-GTR`)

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

### 90° kvadraturní I/Q výstup (SDR)

```python
from si5351 import PLL, Si5351

with Si5351(address=0x60, i2c_bus=1) as synt:
    synt.initialize()
    sol, phoff = synt.set_quadrature_iq(0, 1, 14_074_000, pll=PLL.A)
    print(f"I/Q @ {sol.actual_hz / 1e6:.6f} MHz, CLK1 PHOFF={phoff}")
```

### Offline výpočet bez hardwaru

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

## Referenční dokumentace

- Skyworks *Si5351A/B/C-B Datasheet*, Rev. 1.3
- Skyworks *AN619: Manually Generating an Si5351 Register Map for 10-MSOP and 20-QFN Devices*, Rev. 0.8 (pro 16-QFN viz *AN1234*)

## Licence

[CC0 1.0 Universal](LICENSE)
