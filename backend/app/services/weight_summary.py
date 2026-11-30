"""Arithmetic for declared loading items in a common vessel coordinate system."""
from collections import defaultdict
from collections.abc import Sequence
from math import fsum
from typing import Protocol


class WeightItem(Protocol):
    @property
    def item_id(self) -> str: ...
    @property
    def kind(self) -> str: ...
    @property
    def mass_kg(self) -> float: ...
    @property
    def position(self) -> dict | None: ...


def summarize_weights(items: Sequence[WeightItem], has_convention: bool) -> dict[str, object]:
    masses_by_kind: dict[str, list[float]] = defaultdict(list)
    positioned: list[tuple[float, dict]] = []
    missing_positions = []
    axes = ("x_m", "y_m", "z_m")
    for item in items:
        masses_by_kind[item.kind].append(item.mass_kg)
        if item.position is None or any(item.position.get(axis) is None for axis in axes):
            missing_positions.append(item.item_id)
        else:
            positioned.append((item.mass_kg, item.position))

    total_mass = fsum(item.mass_kg for item in items)
    lightship_count = len(masses_by_kind.get("lightship", []))
    center = None
    if has_convention and lightship_count == 1 and not missing_positions and total_mass > 0:
        center = {
            axis: fsum(mass * position[axis] for mass, position in positioned) / total_mass
            for axis in axes
        }
    return {
        "mass_kg": total_mass,
        "mass_by_kind_kg": {kind: fsum(masses) for kind, masses in masses_by_kind.items()},
        "center_m": center,
        "missing_positions": missing_positions,
        "lightship_count": lightship_count,
        "coordinate_convention": has_convention,
    }
