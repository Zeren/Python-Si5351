"""Command-line interface for Si5351 calculation, planning, and SBC I2C control."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence

from .calc import calculate_single_output
from .device import Si5351
from .models import OutputOptions, Si5351Error
from .planning import plan_frequencies
from .registers import (
    I2C_ADDRESS_DEFAULT,
    XTAL_FREQ_25MHZ,
    CrystalLoad,
    DriveStrength,
)
from .variants import SI5351A_10MSOP, VARIANTS

_FREQ_RE = re.compile(
    r"^\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)\s*([kKmMgG]?)(?:[hH][zZ])?\s*$"
)
_UNIT_MULT = {"": 1.0, "k": 1e3, "m": 1e6, "g": 1e9}

_LOAD_MAP = {6: CrystalLoad.PF_6, 8: CrystalLoad.PF_8, 10: CrystalLoad.PF_10}
_DRIVE_MAP = {
    2: DriveStrength.MA_2,
    4: DriveStrength.MA_4,
    6: DriveStrength.MA_6,
    8: DriveStrength.MA_8,
}


def parse_frequency_str(text: str) -> float:
    """Parse human-friendly frequency strings like ``10MHz``, ``14.074M``, ``455k``, ``25e6``."""
    match = _FREQ_RE.match(text)
    if not match:
        raise ValueError(f"Invalid frequency format: {text!r}")
    value = float(match.group(1))
    unit = match.group(2).lower()
    return value * _UNIT_MULT[unit]


def _parse_int_auto(text: str) -> int:
    return int(text, 0)


def _add_hw_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bus", type=int, default=1, help="Linux I2C bus number (default: 1)")
    parser.add_argument(
        "--addr",
        type=_parse_int_auto,
        default=I2C_ADDRESS_DEFAULT,
        help="7-bit I2C address (default: 0x60)",
    )
    parser.add_argument(
        "--variant",
        choices=sorted(VARIANTS),
        default=SI5351A_10MSOP.name,
        help=f"Si5351 device variant (default: {SI5351A_10MSOP.name})",
    )


def _add_ref_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--xtal",
        type=parse_frequency_str,
        default=float(XTAL_FREQ_25MHZ),
        help="Crystal frequency, e.g. 25MHz or 27MHz (default: 25MHz)",
    )
    parser.add_argument(
        "--ppm",
        type=float,
        default=0.0,
        help="Crystal calibration offset in ppm (default: 0.0)",
    )


def _collect_clks(args: argparse.Namespace) -> dict[int, float]:
    targets: dict[int, float] = {}
    for idx in range(8):
        val = getattr(args, f"clk{idx}", None)
        if val is not None:
            targets[idx] = val
    return targets


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="si5351",
        description="Si5351A/B/C frequency calculator, planner, and I2C programmer.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # calc
    p_calc = sub.add_parser("calc", help="Calculate PLL/MS parameters for one frequency (offline)")
    p_calc.add_argument("freq", type=parse_frequency_str, help="Target frequency, e.g. 14.074MHz")
    _add_ref_args(p_calc)
    p_calc.add_argument(
        "--ms67", action="store_true", help="Calculate for MS6/MS7 (even int 6..254)"
    )

    # plan
    p_plan = sub.add_parser("plan", help="Create a multi-output frequency plan (offline)")
    _add_ref_args(p_plan)
    p_plan.add_argument(
        "--variant",
        choices=sorted(VARIANTS),
        default=SI5351A_10MSOP.name,
        help=f"Si5351 device variant (default: {SI5351A_10MSOP.name})",
    )
    for idx in range(8):
        p_plan.add_argument(f"--clk{idx}", type=parse_frequency_str, default=None)

    # set
    p_set = sub.add_parser("set", help="Program one or more output frequencies over I2C")
    _add_hw_args(p_set)
    _add_ref_args(p_set)
    p_set.add_argument(
        "--load-pf", type=int, choices=[6, 8, 10], default=10, help="Internal XTAL load pF"
    )
    p_set.add_argument(
        "--drive-ma", type=int, choices=[2, 4, 6, 8], default=8, help="Output drive strength mA"
    )
    p_set.add_argument(
        "--init", action="store_true", help="Run full startup sequence before programming"
    )
    for idx in range(8):
        p_set.add_argument(f"--clk{idx}", type=parse_frequency_str, default=None)

    # status
    p_status = sub.add_parser("status", help="Read Register 0 device status over I2C")
    _add_hw_args(p_status)

    # disable
    p_dis = sub.add_parser("disable", help="Disable all clock outputs (Reg 3 = 0xFF)")
    _add_hw_args(p_dis)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "calc":
            sol = calculate_single_output(
                args.freq, args.xtal, crystal_ppm=args.ppm, is_ms67=args.ms67
            )
            print(f"Target:  {sol.target_hz:,.3f} Hz")
            print(
                f"Actual:  {sol.actual_hz:,.3f} Hz "
                f"(err {sol.error_hz:+.6f} Hz / {sol.error_ppm:+.4f} ppm)"
            )
            print(
                f"PLL:     a={sol.pll.a} b={sol.pll.b} c={sol.pll.c} "
                f"VCO={sol.pll.vco_hz / 1e6:.6f} MHz int={sol.pll.integer_mode}"
            )
            print(
                f"MS:      d={sol.multisynth.d} e={sol.multisynth.e} f={sol.multisynth.f} "
                f"R={sol.multisynth.r} int={sol.multisynth.integer_mode} "
                f"divby4={sol.multisynth.divby4}"
            )
            return 0

        if args.command == "plan":
            targets = _collect_clks(args)
            if not targets:
                parser.error("Specify at least one --clk0..--clk7 frequency")
            plan = plan_frequencies(
                targets, args.xtal, crystal_ppm=args.ppm, variant=VARIANTS[args.variant]
            )
            if plan.plla:
                print(
                    f"PLLA: a={plan.plla.a} b={plan.plla.b} c={plan.plla.c} "
                    f"VCO={plan.plla.vco_hz / 1e6:.6f} MHz int={plan.plla.integer_mode}"
                )
            if plan.pllb:
                print(
                    f"PLLB: a={plan.pllb.a} b={plan.pllb.b} c={plan.pllb.c} "
                    f"VCO={plan.pllb.vco_hz / 1e6:.6f} MHz int={plan.pllb.integer_mode}"
                )
            for out_idx, op in plan.outputs.items():
                print(
                    f"CLK{out_idx}: PLL={op.pll.name} target={op.target_hz:,.3f} Hz "
                    f"actual={op.actual_hz:,.3f} Hz err={op.error_hz:+.6f} Hz "
                    f"d={op.multisynth.d} e={op.multisynth.e} f={op.multisynth.f} "
                    f"R={op.multisynth.r}"
                )
            return 0

        variant = VARIANTS[args.variant]

        if args.command == "status":
            with Si5351(address=args.addr, i2c_bus=args.bus, variant=variant) as dev:
                st = dev.read_status()
            print(
                f"Status 0x{st.raw:02X}: SYS_INIT={st.sys_init} LOL_A={st.lol_a} "
                f"LOL_B={st.lol_b} LOS_XTAL={st.los_xtal} LOS_CLKIN={st.los_clkin} "
                f"REVID={st.rev_id}"
            )
            return 0

        if args.command == "disable":
            with Si5351(address=args.addr, i2c_bus=args.bus, variant=variant) as dev:
                dev.disable_all_outputs()
            print("All outputs disabled.")
            return 0

        if args.command == "set":
            targets = _collect_clks(args)
            if not targets:
                parser.error("Specify at least one --clk0..--clk7 frequency")
            plan = plan_frequencies(targets, args.xtal, crystal_ppm=args.ppm, variant=variant)
            opts = OutputOptions(drive_strength=_DRIVE_MAP[args.drive_ma])
            with Si5351(
                address=args.addr,
                i2c_bus=args.bus,
                variant=variant,
                xtal_freq=args.xtal,
                crystal_load=_LOAD_MAP[args.load_pf],
                crystal_ppm=args.ppm,
            ) as dev:
                dev.apply_plan(plan, initialize_first=args.init, options=opts, enable=True)
            for out_idx, op in plan.outputs.items():
                print(
                    f"CLK{out_idx} -> {op.actual_hz:,.3f} Hz "
                    f"(PLL{op.pll.name}, err {op.error_hz:+.6f} Hz)"
                )
            return 0

    except (Si5351Error, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
