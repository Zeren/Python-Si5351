# Revize projektu Python-Si5351

**Datum revize:** 2026-12-29  
**Revize repozitáře:** `868e0ec` (`main`)  
**Cílový obvod:** primárně `Si5351A-B-GTR` (10-MSOP, 3 výstupy), s návrhem pro celou rodinu Si5351A/B/C  
**Referenční dokumentace:** `Datasheet/Si5351-B.pdf` (Rev. 1.3, 2021-08-27), `Datasheet/AN619.pdf` (Rev. 0.8, 2021-09-23)

---

## 1. Shrnutí (Executive Summary)

Projekt je minimalistická knihovna z roku 2021 (jediný modul [Si5351/Si5351.py](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py), 416 řádků), která poskytuje základní výpočet parametrů a I2C zápis do obvodu Si5351.

V aktuálním stavu však **není vhodná pro spolehlivé nasazení na SBC deskách ani pro správu přes `uv`**, a obsahuje několik **kritických chyb ve výpočtu frekvencí i v zápisu do registrů**:

- **Kritické chyby výpočtu:** tautologie `or` místo `and` v kontrole rozsahu VCO vede k neplatným VCO frekvencím (např. `48 MHz` → VCO **1200 MHz**, `110 MHz` → VCO **1100 MHz**); chyba v dělení `R` způsobuje necelé číslo `d` (např. `10 kHz` → `d = 468.75`); napevno zafixovaný jmenovatel `c = 1048575` zbytečně zhoršuje přesnost (chyba > 1 Hz místo **0 ppm**) a může způsobit přetečení `b == c`.
- **Kritické chyby zápisu do registrů:** volání `setup_multisynth` pro `CLK6/CLK7` tiše přepíše registry `0..7` a bity `FBA_INT`/`FBB_INT`; `MSx_INT` se nastavuje i pro liché dělitele `d`; nikdy se nenastavuje `FBA_INT`/`FBB_INT` pro PLL; nikdy se nezapisuje `crystal_load` (Reg 183) ani nepoužívá `crystal_ppm`; resetují se vždy **obě** PLL najednou.
- **Packaging a běhové náležitosti:** chybí `pyproject.toml`, `uv.lock`, `.gitignore`, testy, typování, CLI a mock/abstrakce I2C sběrnice; projekt závisí zbytečně na `numpy`; příklad v `README.md` nefunguje kvůli chybějícím exportům v `__init__.py`.
- **Nevyužité schopnosti IC:** chybí spread spectrum, phase offset (včetně 90° I/Q), nastavení drive strength, inverze výstupů, disable states, power-down nepoužitých výstupů (důležité pro `Si5351A-B-GTR`), čtení stavového registru (`SYS_INIT`, `LOL_A/B`, `LOS_XTAL`, `REVID`), CLKIN/VCXO/fanout a atomický I2C burst write.

---

## 2. Cílový obvod: specifika `Si5351A-B-GTR`

Podle `Si5351-B.pdf` (kap. 1, 10.7, 11 / Fig. 23–24) kód **`Si5351A-B-GTR`** znamená:

| Část kódu | Význam | Dopad na knihovnu |
|---|---|---|
| `Si5351A` | Pouze XTAL vstup (25 nebo 27 MHz), bez VCXO a bez `CLKIN` | PLL zdroj je vždy XTAL (`PLLA_SRC = PLLB_SRC = 0`); `VCXO` a `CLKIN` jsou pro A variantu zakázané |
| `-B` | Produktová revize B | Odpovídá datasheetu `Si5351-B.pdf` a `AN619.pdf` |
| *(bez `XXXXX`)* | **Blank** (nenaprogramovaná NVM/OTP) | Po zapnutí nutná plná inicializace přes I2C včetně vypnutí nepoužitých driverů |
| `GT` | Pouzdro **10-MSOP**, 3 výstupy (`CLK0`, `CLK1`, `CLK2`) | Nemá piny `A0`, `OEB`, `SSEN`, `INTR`; pevná 7bit I2C adresa **`0x60`**; sdílené napájení `VDDO` |
| `R` | Balení Tape and Reel | Bez vlivu na firmware |

**Důležité požadavky pro `Si5351A-B-GTR` podle `AN619.pdf`:**
- Nepoužité výstupy `CLK3`–`CLK7` by měly být vypnuty (`CLKx_PDN = 1`, bit 7 v registrech 19–23) pro snížení spotřeby a přeslechů (AN619 sekce 4.2.5 a popisy registrů 22–23).
- Ačkoli 10-MSOP nemá fyzický pin `SSEN`, spread spectrum na `PLLA` přes registr `SSC_EN` (Reg 149 bit 7) na `Si5351A` funguje (AN619 sekce 5; `Si5351-B.pdf` sekce 4.4).
- Protože všechny tři výstupy sdílí jedno `VDDO` (pin 7), nelze na 10-MSOP používat různé logické úrovně výstupů per banka.
- `A0` pin chybí → adresa je vždy `0x60` (pro 16-QFN/20-QFN varianty `Si5351A` může být i `0x61`).
- V kódu se hodí definovat **varianty/profily čipu** (např. `SI5351A_10MSOP`, `SI5351A_16QFN`, `SI5351A_20QFN`, `SI5351B_16QFN`, `SI5351B_20QFN`, `SI5351C_16QFN`, `SI5351C_20QFN`), aby bylo možné validovat dostupné výstupy, I2C adresy a funkce, a přitom udržet knihovnu obecnou.
- Poznámka: Pro 16-QFN (`GM1`) odkazuje `AN619.pdf` na samostatnou aplikační poznámku **AN1234**.

---

## 3. Revize kódu a práce s registry

### 3.1 Kritické chyby (Bugs)

1. **`setup_multisynth()` při `output` = 6 nebo 7 ničí registry `0..7` a `FBA_INT`/`FBB_INT`**  
   - Soubor: [Si5351.py:L218-L263](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L218-L263)  
   - `multisynth_base_addresses.get(output, 0)` tiše vrátí adresu **`0`** pro `output=6` nebo `7` a zapíše 8 bajtů do `Reg 0..7` (kde jsou `DEVICE_STATUS`, `INT_STATUS`, `OEB` a rezervované registry!).  
   - Podle AN619 (sekce 4.1.2, Reg 90–92) mají MS6/MS7 zcela jinou strukturu: jednobajtové `MS6_P1[7:0]` (Reg 90) / `MS7_P1[7:0]` (Reg 91), pouze **sudá celá čísla 6..254**, a `R6_DIV`/`R7_DIV` jsou v Reg 92.  
   - Navíc `setup_multisynth` bez kontroly přepíše bit 6 v Reg 22 a Reg 23, což u `CLK6/7` **není** `MS6_INT`/`MS7_INT`, ale **`FBA_INT` a `FBB_INT`**!

2. **`MSx_INT` se chybně nastavuje i pro liché dělitele `d`**  
   - Soubor: [Si5351.py:L255-L256](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L255-L256)  
   - Kód dělá `if e == 0: clk_control_reg |= 1 << 6`.  
   - Podle AN619 sekce 4.1.2.1 smí být `MSx_INT = 1` pouze tehdy, když je `d` **sudé celé číslo** (`e == 0 and d % 2 == 0`). V kódu se chybně zapíná i pro liché `d` (např. `27 MHz → d=25`, `8192 Hz → d=573`, `32768 Hz → d=573`, `14.31818 MHz → d=45`, `999999 Hz → d=301`).  
   - Stejně tak AN619 sekce 6 vyžaduje `MSx_INT = 0`, pokud má výstup používat phase offset.

3. **`FBA_INT` / `FBB_INT` se nikdy nenastavuje**  
   - Registry 22 a 23, bit 6 (AN619 sekce 3.2.1): pokud je zpětnovazební dělič PLL sudé celé číslo (a není zapnuté spread spectrum na PLLA), zapnutí `FBA_INT`/`FBB_INT` zlepšuje jitter.

4. **`self.crystal_load` se nikdy nezapisuje do registru 183**  
   - Soubor: [Si5351.py:L135](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L135)  
   - Registr 183 (`XTAL_CL`) není v celé knihovně použit, přestože je jeho konstanta definována.  
   - Podle AN619 Reg 183 musí mít bity `5:0` hodnotu **`0b010010` (`0x12`)** a bity `7:6` hodnotu kapacity (`01` = 6 pF, `10` = 8 pF, `11` = 10 pF; `00` je rezervováno!).

5. **`self.crystal_ppm` se nikdy nepoužívá**  
   - Soubor: [Si5351.py:L136](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L136)  
   - Hodnota `30` je jen mrtvý atribut. Pro přesnou práci (SDR, referenční generátor, měřicí technika) by měla být možnost zadat skutečnou korekci v ppm (kladnou i zápornou) a započítat ji do efektivní frekvence krystalu: `f_xtal_eff = f_xtal * (1 + ppm * 1e-6)`.

6. **`setup_pll()` resetuje vždy OBĚ PLL**  
   - Soubor: [Si5351.py:L193-L195](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L193-L195)  
   - Zápis `(1 << 7) | (1 << 5)` do Reg 177 resetuje i PLL, které se vůbec neměnilo → zbytečný výpadek/glitch na druhém výstupu. Mělo by se resetovat jen příslušné PLL (a reset umožnit přeskočit při plynulých/glitchless úpravách, kdy to AN619/datasheet nevyžaduje).  
   - Poznámka k rozporu v dokumentaci: `Si5351-B.pdf` Fig. 10 zapisuje `Reg 177 = 0xAC`, zatímco `AN619.pdf` Reg 177 popisuje bity `4:0` jako *Leave as default* (`0xA0`). V praxi jsou ověřené oba zápisy; pro selektivní reset je standard `0x20` (PLLA) a `0x80` (PLLB), při plné inicializaci `0xAC` dle datasheetu (volitelně otestovat na konkrétním kusu `REVID`).

7. **Chybí kontrola `SYS_INIT` a oficiální startovací sekvence**  
   - `AN619.pdf` Reg 0 varuje, že po zapnutí napájení probíhá kopírování NVM → RAM a **nedoporučuje se číst/zapisovat RAM registry, dokud `SYS_INIT` (Reg 0 bit 7) neklesne na `0`**.  
   - `Si5351-B.pdf` Fig. 10 uvádí doporučenou inicializační sekvenci:
     1. Zakázat výstupy (`Reg 3 = 0xFF`).
     2. Vypnout všechny výstupní drivery (`Reg 16..23 = 0x80`).
     3. Nastavit interrupt masky (`Reg 2`).
     4. Zapsat novou konfiguraci (`Reg 15..92`, `Reg 149..170`, `Reg 183`, příp. `Reg 187`).
     5. Provést PLL soft reset (`Reg 177 = 0xAC`).
     6. Povolit požadované výstupy (`Reg 3`).

8. **Chybí ošetření `r` v `setup_multisynth()`**  
   - Soubor: [Si5351.py:L212-L216](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L212-L216)  
   - `r = int(np.log2(r))` nevaliduje, že `r` je v množině `{1, 2, 4, 8, 16, 32, 64, 128}`. Při neplatném `r` dojde k tichému oříznutí maskou `& 0x07`.

9. **Chybí ošetření `__init__` / `__del__` a ne-linuxového prostředí**  
   - Soubor: [Si5351.py:L14-L15](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L14-L15), [L141-L145](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L141-L145)  
   - Na non-Linux OS (např. při vývoji/testování na Windows/macOS) způsobí `SMBus(i2c_bus_num)` `NameError`.  
   - Pokud `__init__` selže před přiřazením `self.i2c_bus` (např. `PermissionError` na `/dev/i2c-1` nebo `FileNotFoundError`), následný `__del__` vyhodí sekundární `AttributeError: 'Si5351' object has no attribute 'i2c_bus'`.  
   - Chybí `close()` a context manager (`__enter__` / `__exit__`).

### 3.2 Drobné chyby a nekonzistence

- **Neatomický zápis parametrů:** [Si5351.py:L164-L190](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L164-L190) a [L227-L249](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L227-L249) provádějí 8 samostatných `write_byte_data` místo jednoho `write_i2c_block_data` (auto-increment burst write je v `Si5351-B.pdf` Fig. 7 výslovně podporován). Burst write je až 8× rychlejší a bezpečnější při živé změně frekvence.
- **Chybný rozsah validace výstupu:** `enable_outputs(output, ...)` nekontroluje `0 <= output < num_outputs`.
- **Názvy konstant:**
  - [Si5351.py:L40-L47](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L40-L47): `SI5351_REGISTER_26_MULTISYNTH_NB_PARAMETERS_1..8` mají v názvu `26` místo `34..41`.
  - [Si5351.py:L97](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L97): `SI5351_REGISTER_092_...` (nekonzistentní vedoucí nula).
  - [Si5351.py:L207](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L207): lokální proměnná `ms0_divby4` i pro MS1–MS5.
- **Překlep v logu:** [Si5351.py:L282](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L282): `"Finding Si6361 setting..."` místo `Si5351`.
- **Chybí kontrola `pll` hodnoty:** `if pll == 1:` místo `if pll == SI5351_PLL_A:` a bez `else: raise ValueError(...)` pro neplatné `pll`.
- **Hardcoded `0x0F` v `clk_control_reg`:** napevno nastavuje `8 mA`, `not inverted`, `powered up`, `MSx source` — nelze nakonfigurovat sílu buzení, inverzi, ani přímý bypass XTAL/CLKIN/MS0/MS4.
- **`setup()` používá `SimpleNamespace` bez typů a validace**, a `output=0..5` vs `6..7` nijak neodlišuje.
- **Nekonzistentní verze:** `__version__ = "1.1"` v `Si5351/Si5351.py`, `__version__ = "0.1.0"` v `Si5351/__init__.py`, `version='0.1.0'` v `setup.py`.
- **Nefunkční příklad v `README.md`:** `Si5351/__init__.py` exportuje jen `Si5351`, nikoli `SI5351_PLL_A` / `SI5351_PLL_B`.
- **Poznámka k drobným tiskovým chybám v `AN619.pdf` (pro implementaci):**
  - V tabulce 8.1 je Reg 23 bit 5 omylem popsán jako `MS6_SRC`, ale v sekci 9 je správně `MS7_SRC`.
  - V sekci 6 je uvedeno `CLKx_PHOFF[4:0]`, zatímco tabulka 8.1 i sekce 9 (Reg 165–170) definují 7bitové pole `CLKx_PHOFF[6:0]` (0–127 kroků po $T_{VCO}/4$).
  - V sekci 9 Reg 45 je překlep *MultiSynth1* místo *MultiSynth0*.
  - V sekci 9 Reg 92 je v popisu `R6_DIV[2:0]` napsáno `1:0` místo `2:0`.

---

## 4. Revize výpočtu frekvence (`get_parameters`)

Aktuální implementace ([Si5351.py:L280-L390](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L280-L390)) byla otestována na reprezentativní sadě 32 frekvencí s `f_xtal = 25 MHz`. Nalezené problémy:

### 4.1 Konkrétní chyby zjištěné testem

| Vstupní frekvence | Výsledek současného kódu | Problém |
|---|---|---|
| `2 500 Hz` – `8 191 Hz` | `ValueError` | Datasheet `Si5351-B.pdf` Table 7 garantuje rozsah od **2.5 kHz** (při `R=128` a `d=1875` pro `f_vco=600 MHz` je to zcela platné). |
| **`48 MHz`** | `INT a=48, d=25, VCO=1200 MHz` | **KRITICKÉ:** VCO je 300 MHz nad limitem 900 MHz! Příčinou je `if 600e6 <= f_vco or f_vco <= 900e6:` (`or` místo `and`). |
| **`110 MHz`** | `INT a=44, d=10, VCO=1100 MHz` | **KRITICKÉ:** stejná tautologie `or` místo `and`. |
| **`10 kHz`** | `INT a=24, d=468.75, R=128` | **KRITICKÉ:** necelé `d` v integer módu! Protože se `R` nepromítlo před výpočtem `Fraction`. Při zápisu do `MSx_INT=1` vznikne reálně `10 016.03 Hz` (**chyba +1602 ppm!**). |
| **`199 999 999.999 Hz`** | `FRAC a=31, b=1048575, c=1048575` | **Přetečení `b == c`:** `np.round((fmd % 1) * c)` zaokrouhlilo až na `c`, bez přenosu `a += 1; b = 0`. |
| **`149.999 MHz`** | `FRAC err = +1.359 Hz` | Překročen limit přesnosti `0.1 Hz` kvůli fixnímu `c = 1048575`. |
| **`199.9999 MHz`** | `FRAC err = +1.328 Hz` | Totéž — překročen limit `0.1 Hz` (přitom s vhodným `c` je chyba **0 Hz**). |
| **`74.25/1.001 MHz`** | `FRAC err = +0.240 Hz` | Překročen limit `0.1 Hz` (přitom NTSC frekvence jde realizovat přesně `a=35, b=55, c=91, d=12` s chybou **0.000 Hz**!). |
| **`125 MHz`** | `FRAC a=30, b=0, c=1048575, d=6` | Je to čistý integer mode (`a=30, d=6`, obě sudá!), ale smyčka se zastavila příliš brzy při `fm0=25, fm1=5` (neplatné `d=5`). |
| **`750 kHz`** | `FRAC a=24, b=0, c=1048575, d=400` | Čistý integer mode nebyl nalezen kvůli nezačleněnému `R` do `Fraction`. |
| **`25 000 000.0001 Hz`** | `INT a=24, d=24, VCO=600 MHz` | `int(x[0])` tiše ořízlo desetinnou část `.0001 Hz`! |
| **`27 MHz`, `8192 Hz`, `32768 Hz`, `14.31818 MHz`** | `d` je liché (`25`, `573`, `573`, `45`), přesto `MSx_INT = 1` | Porušuje AN619 sekce 4.1.2.1 (`MSx_INT = 1` pouze pro sudé `d`). |

### 4.2 Další nedostatky algoritmu

1. **Zbytečně omezený rozsah výstupního děliče `d`:** kód odmítá `d > 900` ([Si5351.py:L381](file:///home/jan/DataSSD/GIT/My/Python-Si5351/Si5351/Si5351.py#L381)), přestože AN619 sekce 4.1.2 specifikuje pro MS0–MS5 rozsah **`8 + 1/1048575` až `2048`** (plus speciální hodnoty `4` a `6`). Limit `90` platí pro *feedback* MSNA/MSNB, nikoli `900` pro *output* MS0–MS5! (Kvůli tomu navíc nefungují frekvence 2.5–4 kHz při `R = 128`.)
2. **Nefunguje fractional výpočet `d = 8..2048` pro sdílené PLL:** `e = 0, f = 1` je napevno zadrátované. Při použití **jedné** PLL pro **více nezávislých výstupních frekvencí** (což je u Si5351A se 3 výstupy a 2 PLL naprosto klíčové!) je nutné držet VCO pevné a měnit zlomkový poměr `d + e/f` na dalších MultiSynth děličích. Současná metoda `get_parameters()` umí počítat jen „1 PLL = 1 frekvence“ a ruční změnu `d` z README lze použít jen pro celočíselné podíly téže frekvence.
3. **Nehodnocený výběr mezi `c` z řetězových zlomků vs `c = 1048575`:**  
   Pro porovnání — nahrazení fixního `c = 1048575` výrazem `Fraction(rem).limit_denominator(1_048_575)`:
   - `149.999 MHz (d=6)` → `a=35, b=12497, c=12500` (**err = 0.000000 Hz** místo `+1.359 Hz`)
   - `199.9999 MHz (d=4)` → `a=31, b=62499, c=62500` (**err = 0.000000 Hz** místo `+1.328 Hz`)
   - `74.25/1.001 MHz (d=12)` → `a=35, b=55, c=91` (**err = 0.000000 Hz** místo `+0.240 Hz`)
   - `24.576 MHz (d=30)` → `a=29, b=307, c=625` (**err = 0.000000 Hz** místo `+0.032 Hz`)
   - `14.31818 MHz (d=46)` → `a=26, b=215907, c=625000` (**err = 0.000000 Hz** místo `+0.036 Hz`)
4. **Neoptimální hledání `VCO` v `np.linspace(..., 1000)`:** pro `f_out <= 112.5 MHz` stačí přímo projít **všechna sudá celá čísla `d`** v rozsahu `d_min = ceil(600e6 / (f_out * r))` až `d_max = floor(900e6 / (f_out * r))` (omezeno na `{4, 6}` a `[8, 2048]`).
   - Je to **řádově rychlejší** (bez `numpy` a bez slepého krokování po 1000 bodech!).
   - Garantuje nalezení nejlepšího sudého `d` (nejnižší jitter, povoleno `MSx_INT = 1`), přičemž lze preferovat i sudé celé `a` (`FBA_INT = 1` / `FBB_INT = 1`) a vyšší nebo střední VCO frekvenci (např. `~750 MHz` nebo maximální pod `900 MHz` pro nejnižší jitter dle běžné praxe).
   - Umožní přesně ošetřit okrajové hodnoty `112.5 MHz` (`d=6` nebo `d=8`), `150 MHz` (`d=4` nebo `d=6`) a `f_out > 150 MHz` (`d=4`).
5. **Nevyužitá validace 2 frekvencí > 112.5 MHz:** podle `Si5351-B.pdf` Table 7 Note 1 a sekce 4.2 lze současně generovat **nejvýše dvě unikátní frekvence nad 112.5 MHz** (každá obsadí jednu PLL).
6. **Floatová nepresnost vstupu a dělení:** pro výpočet by se mělo pracovat s `Fraction` / `Decimal` (`Fraction(str(f_out))`), nikoli s `int(x[0])` nebo `np.floor(128.0 * b / c)` (pro `P1` a `P2` je přesné celočíselné dělení **`(128 * b) // c`** a **`(128 * b) % c`** — nula zaokrouhlovacích chyb!).

### 4.3 Doporučený algoritmus výpočtu frekvence

1. **Vstup:** `f_out` (převedené na přesný zlomek `Fraction`, podpora `int`/`float`/`Decimal`/`Fraction`), `f_xtal_eff = f_xtal * (1 + ppm * 1e-6)` (také jako `Fraction`), volitelně `fixed_vco` (při sdílení PLL), `require_integer_ms` / `require_even_ms` (pro nízký jitter nebo phase offset).
2. **Validace rozsahu:** `2_500 <= f_out <= 200_000_000` (pro MS0–MS5; pro MS6–MS7 jen sudé `d ∈ [6, 254]` → `min ≈ 18.4 kHz` při `R=128`, `max = 150 MHz`).
3. **Výběr `R` děliče:** nejmenší mocnina 2 z `{1, 2, 4, 8, 16, 32, 64, 128}` taková, aby `f_ms = f_out * R >= 500_000` Hz (tj. pro `f_out < 500 kHz` se zvýší `R`, až po `R=128` pro `2.5–3.9 kHz`, kde bude `f_ms = 320–500 kHz` a `d ≤ 2048` stále stačí!).
4. **Režim pevného VCO (`fixed_vco` zadán — více výstupů na jedné PLL):**
   - Spočítat `ratio = fixed_vco / f_ms`.
   - Pokud `ratio` je v `{4, 6}` nebo `[8, 2048]`, převést zlomkovou část pomocí `.limit_denominator(1_048_575)` (s přenosem při `e == f` → `d += 1, e = 0, f = 1`).
   - Pokud `ratio` je mimo `[8, 2048]` (a není `4` nebo `6`), nahlásit chybu (nelze sdílet tuto PLL).
5. **Režim volného VCO (preferuje Integer-Integer → Fractional-PLL + Even-Integer-MS → Fractional):**
   - **Krok A (Integer-Integer):** projít všechna platná **sudá** `d` (včetně `4`, `6`, `8, 10, ..., 2048`), pro která `600e6 <= d * f_ms <= 900e6`. Pokud `a = d * f_ms / f_xtal_eff` je sudé celé číslo v `[15, 90]`, vybrat (nejlepší jitter: `FBA_INT=1`, `MSx_INT=1`). Pokud neexistuje sudé `a`, přijmout i liché celé `a ∈ [15, 90]`.
   - **Krok B (Fractional-PLL + Even-Integer-MS):** z týchž sudých `d` najít `a + b/c = (d * f_ms) / f_xtal_eff` pomocí `limit_denominator(1_048_575)` s ošetřením `b == c`, kontrolou `15 <= a + b/c <= 90` a `600e6 <= f_vco <= 900e6`. Vybrat kandidáta s nejmenší frekvenční chybou (při shodě preferovat co nejnižší `c` a/nebo nejvyšší VCO v bezpečném rozmezí).
   - **Krok C (Fallback pro speciální případy, např. `d` liché celé číslo pro 112.5–150 MHz není nutné, případně pro phase offset kde `MSx_INT=0`):** umožnit i liché `d` nebo fractional MS (`e/f`).
6. **Multi-output plánovač (volitelně nadstavba `FrequencyPlan`):**
   - Zadá se slovník `{clk0: f0, clk1: f1, clk2: f2}` (příp. až `clk7`).
   - Automaticky najde optimální přiřazení k PLLA a PLLB tak, aby:
     - stejné nebo celočíselně dělitelné frekvence sdílely PLL,
     - frekvence > 112.5 MHz měly přednostně vlastní PLL (max 2 unikátní),
     - případný spread-spectrum výstup šel povinně na PLLA (a VCXO na PLLB),
     - byly preferovány sudé celočíselné dělitele pro minimální jitter.
7. **Přesný výpočet `P1`, `P2`, `P3` bez floatu:**
   ```python
   q = (128 * b) // c
   p1 = 128 * a + q - 512
   p2 = 128 * b - c * q
   p3 = c
   ```
   (Speciálně pro `d == 4`: `p1 = 0, p2 = 0, p3 = 1, divby4 = 0b11, r_reg = 0, ms_int = 1`.)

---

## 5. Nevyužité funkce a nastavení obvodu (dle datasheetu a AN619)

| Funkce | Registry / Bity | Podpora v `Si5351A-B-GTR` | Současný stav | Priorita |
|---|---|---|---|---|
| **Crystal load capacitance** | Reg 183 (`XTAL_CL[7:6]`, bity `5:0 = 0x12`) | Ano (6, 8, 10 pF) | Definována konstanta, **nikdy nezapsána** | **Vysoká** |
| **Crystal PPM calibration** | SW korekce `f_xtal` | Ano | Atribut existuje, **nepoužívá se** | **Vysoká** |
| **Power-down nepoužitých výstupů** | Reg 16–23 bit 7 (`CLKx_PDN`) | Ano (nutné pro `CLK3..7`!) | Chybí (tvrdě `0`) | **Vysoká** |
| **FBA_INT / FBB_INT** | Reg 22–23 bit 6 | Ano | Chybí (a přepisuje se při CLK6/7!) | **Vysoká** |
| **Device Status (`SYS_INIT`, `LOL_A/B`, `LOS_XTAL`, `REVID`)** | Reg 0 | Ano (čtení přes I2C) | Chybí | **Vysoká** |
| **Drive strength (`CLKx_IDRV`: 2/4/6/8 mA)** | Reg 16–23 bity `1:0` | Ano | Tvrdě `8 mA` | **Střední** |
| **Output disable state (`LOW`/`HIGH`/`Hi-Z`/`NEVER`)** | Reg 24–25 | Ano | Chybí | **Střední** |
| **Output invert (`CLKx_INV`, 180°)** | Reg 16–23 bit 4 | Ano (užitečné pro diferenciální páry) | Chybí | **Střední** |
| **Initial Phase Offset (`CLKx_PHOFF`, krok $T_{VCO}/4$)** | Reg 165–170 (bity `6:0`) | Ano (`CLK0..2` na 10-MSOP, nutné `MSx_INT=0` a `d > 8` resp. fractional MS) | Chybí (velmi cenné pro 90° I/Q!) | **Střední** |
| **Spread Spectrum (down −0.1 až −2.5 %, center ±0.1 až ±1.5 %, ~31.5 kHz)** | Reg 149–161 (jen PLLA, nutné `FBA_INT=0`) | Ano (přes I2C `SSC_EN`; nemá pin `SSEN`) | Chybí | **Střední** |
| **Clock Source / Fanout (XTAL / CLKIN / MS0 / MS4 bypass)** | Reg 16–23 bity `3:2`, Reg 187 | Ano (XTAL a MS0 bypass) | Tvrdě `MSx` | **Nízká** |
| **Interrupt Status Sticky & Mask** | Reg 1–2 | Částečně (čtení sticky; pin `INTR` je jen na Si5351C 20-QFN) | Chybí | **Nízká** |
| **MS6 / MS7 podpora + R6/R7 divider** | Reg 90–92 | Ne pro 10-MSOP; ano pro 20-QFN | **Rozbité** (přepisuje Reg 0–7!) | **Střední** (pro obecnost) |
| **OEB pin mask** | Reg 9 | Ne pro 10-MSOP (nemá pin OEB); ano pro QFN | Chybí | **Nízká** |
| **PLL input source & CLKIN divider** | Reg 15 | Ne pro Si5351A; ano pro Si5351C | Chybí | **Nízká** |
| **VCXO (`VCXO_Param`, `c = 10^6`)** | Reg 162–164 | Ne pro Si5351A; ano pro Si5351B | Chybí | **Nízká** |

---

## 6. Připravenost na `uv`, SBC provoz a kvalitu projektu

### 6.1 Co nyní chybí

| Oblast | Aktuální stav | Doporučení |
|---|---|---|
| **Packaging pro `uv`** | Pouze zastaralý [setup.py](file:///home/jan/DataSSD/GIT/My/Python-Si5351/setup.py) (setuptools, bez `pyproject.toml` a bez `uv.lock`) | Nahradit moderním `pyproject.toml` (PEP 621, build backend `hatchling` nebo `uv_build`), přidat `requires-python = ">=3.10"` (nebo `>=3.11`), commitnout `uv.lock` |
| **Závislosti** | `install_requires=['smbus2', 'numpy']` | **Odstranit `numpy`** (nahradit stdlib `math` + `fractions.Fraction`). `smbus2` dát jako platform-specific (`smbus2; sys_platform == "linux"`) nebo optional extra `[i2c]` |
| **Layout balíčku** | `Si5351/` (velké písmeno, modul `Si5351/Si5351.py` → import `from Si5351 import Si5351`) | Zvážit `src/` layout; pro čistší Python konvenci `si5351` (malým písmem) — pozn.: změna názvu rozbije zpětnou kompatibilitu se starými skripty, nutno rozhodnout |
| **Exporty a API** | `__init__.py` exportuje jen `Si5351` (příklad v README padá) | Exportovat všechny veřejné třídy, `IntEnum`/konstanty a výjimky přes `__all__` |
| **SBC použitelnost** | Jen Python API bez CLI a bez detekce/ošetření I2C chyb | Přidat `[project.scripts]` CLI nástroj (`si5351`), podporu `--bus`, `--addr`, `--xtal`, `--ppm`, `--load-pf`, subpříkazy `set`, `status`, `disable`, `calc`, `dump` |
| **Testovatelnost bez HW** | Nelze bezpečně importovat/instancovat mimo Linux s reálným `/dev/i2c-1` | Oddělit čistou matematiku (`calc` / `planner`), zavést `Protocol` pro I2C sběrnici (Dependency Injection) a přidat `FakeSMBus` / `InMemoryBus` pro testy |
| **Testy** | Žádné | `pytest` unit testy: (1) výpočet frekvencí přes celý rozsah `2.5 kHz – 200 MHz` vč. edge-cases, (2) přesné hodnoty zapisovaných registrů proti `AN619` (golden register maps z ClockBuilder Pro), (3) startovací sekvence a chyby |
| **Typová kontrola a linting** | Žádné type hints, žádný linter | Type annotations + `py.typed`, konfigurace `ruff` (lint + format) a volitelně `mypy`/`pyright` v `[dependency-groups]` (`dev`) |
| **`.gitignore`** | Chybí (hrozí commit `Datasheet/`, `debug.log`, `.venv/`, `__pycache__/`, `dist/`) | Přidat standardní Python + `uv` `.gitignore` (a zvážit, zda `Datasheet/` má být verzován nebo ignorován) |
| **Dokumentace** | Krátké a nefunkční `README.md` | Aktualizovat návod pro `uv` (`uv add`, `uv run`), příklady pro `Si5351A-B-GTR` (3 výstupy, zapojení I2C/napájení/pull-up na SBC, `i2cdetect`, oprávnění skupiny `i2c`), přehled funkcí |
| **CI / verze** | Bez CI, rozházené verze (`1.1` vs `0.1.0`) | Sjednotit verzi na jednom místě (`pyproject.toml` + `importlib.metadata`), přidat GitHub Actions workflow (`uv run ruff check`, `uv run pytest`) |
| **Licence** | CC0 1.0 Universal (`LICENSE`) | V pořádku, zapsat přesný SPDX identifikátor `license = "CC0-1.0"` v `pyproject.toml` |

---

## 7. Doporučený plán úprav (Roadmap)

### Fáze 1 — Základní infrastruktura pro `uv` a bezpečná architektura
1. Přidat `.gitignore` a `pyproject.toml` (PEP 621, `hatchling`, bez `numpy`, `smbus2` pro Linux, `[dependency-groups]` pro `pytest`/`ruff`, CLI entry point).
2. Oddělit čistou vrstvu (výpočet, registry, modely/typy, profily čipů) od I2C vrstvy (abstrakce `I2CTransport` + `SMBusTransport` s context managerem a burst zápisy).
3. Zavést profily variant čipu (výchozí obecný nebo `Si5351A_10MSOP` pro `Si5351A-B-GTR`).

### Fáze 2 — Oprava matematiky a kritických chyb registrů
1. Přepsat výpočet frekvence bez `numpy` pomocí `Fraction.limit_denominator(1_048_575)` a přesných celočíselných rovnic `P1/P2/P3`.
2. Opravit `or` → `and`, rozsah `2.5 kHz – 200 MHz`, `d ≤ 2048`, `R`-divider před výpočtem `Fraction`, přenos `b == c`.
3. Opravit `MSx_INT` (pouze pro **sudé** `d`), přidat `FBA_INT`/`FBB_INT`, opravit `MS6/MS7` (Reg 90–92).
4. Opravit zápis `XTAL_CL` (Reg 183 vč. bitů `5:0 = 0x12`), zapojit `crystal_ppm`, opravit selektivní PLL reset (Reg 177).
5. Implementovat správnou inicializační sekvenci (`SYS_INIT` polling → disable outputs → power-down drivers → config → PLL reset → enable outputs) a power-down nepoužitých výstupů (`CLK3..7` pro `Si5351A-B-GTR`).

### Fáze 3 — Testy, CLI a rozšířené funkce IC
1. Přidat komplexní `pytest` test suite (vč. parametrizovaných testů frekvencí, mock I2C registrů a kontroly bitových masek dle `AN619`).
2. Doplnit pokročilé funkce: `drive_strength`, `invert`, `disable_state`, `status` (Reg 0), `phase_offset` (vč. helperu pro 90° I/Q), `spread_spectrum`, `fanout`/`bypass`, `frequency_plan` (sdílení PLL pro více výstupů).
3. Přidat jednoduché CLI (`si5351`) pro rychlé ladění a skriptování na SBC deskách a aktualizovat `README.md`.
4. Vygenerovat `uv.lock`, ověřit `uv run ruff check` a `uv run pytest`.
