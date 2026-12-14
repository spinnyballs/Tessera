"""The dual-fan reference design as its tests use it.

Since the staged import (docs/research/part-identity-in-eda.md section 6), a part with no tile is
SKIPPED by default: it stays in simulation but takes no bay. The dual-fan's regulators, fan drivers
and I2C level shifter have no catalog tile; its reference results (two Sub-CCTs on tessera-24, five
on Rev-1) reserve blank-tile bays for them, the way a user does with the per-part Blank tile option.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict

DUAL_FAN = Path(__file__).resolve().parents[2] / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"

#: parts the reference results reserve blank tiles for (per-part override, part class BLANK)
DUAL_FAN_BLANK_TILES: Dict[str, str] = {
    "XLDO1": "BLANK", "XLDO3": "BLANK", "XDRV1": "BLANK", "XDRV2": "BLANK", "XLS": "BLANK",
}


def overrides_for(path) -> Dict[str, str]:
    """The reference overrides when ``path`` is the dual-fan deck, else none."""
    return dict(DUAL_FAN_BLANK_TILES) if Path(str(path)).name == DUAL_FAN.name else {}
