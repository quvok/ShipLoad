"""Loading-condition input schemas.

Masses and coordinates are explicit SI values. The API never derives mass
from tank volume unless a separately reviewed density conversion is added.
"""
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.vessel import CoordinateConvention

PositiveMassKg = Annotated[float, Field(gt=0, le=1_000_000_000, allow_inf_nan=False)]
CoordinateM = Annotated[float, Field(allow_inf_nan=False, ge=-10_000, le=10_000)]


class LoadingItemKind(StrEnum):
    LIGHTSHIP = "lightship"
    CARGO = "cargo"
    BALLAST = "ballast"
    FUEL_OIL = "fuel_oil"
    DIESEL_OIL = "diesel_oil"
    FRESH_WATER = "fresh_water"
    LUBRICATING_OIL = "lubricating_oil"
    STORES = "stores"
    CREW_AND_EFFECTS = "crew_and_effects"
    OTHER = "other"


class WeightPosition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x_m: CoordinateM
    y_m: CoordinateM
    z_m: CoordinateM
    position_source: str = Field(min_length=3, max_length=500)


class TankSounding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sounding_m: float = Field(ge=0, le=150, allow_inf_nan=False)
    density: float = Field(gt=0, le=3, allow_inf_nan=False)
    trim_m: float = Field(ge=-20, le=20, allow_inf_nan=False)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class LoadingItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=240)
    kind: LoadingItemKind
    mass_kg: PositiveMassKg | None = None
    sounding: TankSounding | None = None
    position: WeightPosition | None = None
    tank_id: str | None = Field(default=None, min_length=1, max_length=80)
    source_reference: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def require_position_or_tank(self) -> "LoadingItemCreate":
        liquids = {
            LoadingItemKind.BALLAST, LoadingItemKind.FUEL_OIL, LoadingItemKind.DIESEL_OIL,
            LoadingItemKind.FRESH_WATER, LoadingItemKind.LUBRICATING_OIL,
        }
        if self.sounding is not None:
            if self.kind not in liquids or self.tank_id is None or self.mass_kg is not None or self.position is not None:
                raise ValueError("Замер указывают для зарегистрированного танка без ручной массы и центра.")
        elif self.mass_kg is None:
            raise ValueError("Укажите массу или замер танка.")
        if self.kind in liquids:
            if self.tank_id is None:
                raise ValueError("Liquid consumables must reference a defined tank")
        elif (self.position is None) == (self.tank_id is None):
            raise ValueError("Provide exactly one of position or tank_id")
        elif self.kind == LoadingItemKind.LIGHTSHIP and self.tank_id is not None:
            raise ValueError("Lightship must use a documented position")
        return self


class LoadingCoordinateConvention(CoordinateConvention):
    source_reference: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def validate_axes(self) -> "LoadingCoordinateConvention":
        if self.x_axis_direction not in {"positive_forward", "positive_aft"}:
            raise ValueError("X must be positive forward or aft")
        if self.y_axis_direction not in {"positive_port", "positive_starboard"}:
            raise ValueError("Y must be positive port or starboard")
        if self.z_axis_direction not in {"positive_up", "positive_down"}:
            raise ValueError("Z must be positive up or down")
        return self


class LoadingConditionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vessel_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    vessel_data_revision: str = Field(min_length=1, max_length=80)
    items: list[LoadingItemCreate] = Field(min_length=1, max_length=2000)
    notes: str | None = Field(default=None, max_length=2000)
    coordinate_convention: LoadingCoordinateConvention | None = None

    @model_validator(mode="after")
    def unique_item_ids(self) -> "LoadingConditionCreate":
        ids = [item.item_id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("item_id values must be unique within a loading condition")
        return self
