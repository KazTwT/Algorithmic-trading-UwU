"""Inspect the surviving V6 bytecode, since the source is gone.

The .pyc is all that's left of strategy_v6. Dump its structure: module-level
names, class/function names, and the string constants that reveal what the
strategy actually did.
"""

from __future__ import annotations

import dis
import marshal
import sys
from pathlib import Path

PYC = Path(r"K:\Student\Documents\Algorithmic-trading-in-python\trading\services"
           r"\__pycache__\strategy_v6.cpython-315.pyc")


def walk(code, depth=0, out=None):
    if out is None:
        out = []
    out.append((depth, code.co_name, code.co_firstlineno,
                len(code.co_code), code.co_varnames[:12]))
    for c in code.co_consts:
        if hasattr(c, "co_code"):
            walk(c, depth + 1, out)
    return out


def main() -> None:
    raw = PYC.read_bytes()
    print(f"pyc size {len(raw)} bytes, magic {raw[:4].hex()}")
    code = marshal.loads(raw[16:])

    print(f"\nmodule: {code.co_name}")
    print(f"module-level names ({len(code.co_names)}):")
    print("  " + ", ".join(code.co_names[:60]))

    funcs = walk(code)
    print(f"\ncode objects: {len(funcs)}")
    for depth, name, line, nbytes, varnames in funcs[:45]:
        pad = "  " * depth
        print(f"{pad}{name}  (line {line}, {nbytes}B)  vars={list(varnames)[:8]}")

    # string constants often reveal thresholds, tickers, indicator names
    strs = [c for c in code.co_consts if isinstance(c, str)]
    print(f"\nmodule string constants ({len(strs)}):")
    for s in strs[:70]:
        if len(s) < 120:
            print(f"  {s!r}")


if __name__ == "__main__":
    main()
