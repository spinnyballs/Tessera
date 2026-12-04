"""Virtual Bench Track A Digital Twin & Simulation Suite."""

from .spec import (
    BoardSpec,
    PinDef,
    SwitchModel,
    TileDef,
    TILE_LIBRARY,
    SWITCH_MODELS,
    build_default_board_spec,
    export_tile_library_json,
)
from .erc import ERCError, ERCReport, run_erc
from .router import AutoRouter, LogicalNet, RouteAllocation, RoutingResult, benchmark_bus_sizing
from .bench_api import VirtualBench

__all__ = [
    "BoardSpec",
    "PinDef",
    "SwitchModel",
    "TileDef",
    "TILE_LIBRARY",
    "SWITCH_MODELS",
    "build_default_board_spec",
    "export_tile_library_json",
    "ERCError",
    "ERCReport",
    "run_erc",
    "AutoRouter",
    "LogicalNet",
    "RouteAllocation",
    "RoutingResult",
    "benchmark_bus_sizing",
    "VirtualBench",
]
