"""Load, write, and validate declarative Cnuas facility JSON files."""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path
from typing import Any, TypeVar

from . import catalog, plan, power, spec
from .layout import Rect

T = TypeVar("T")
_USD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ConfigError(ValueError):
    """A configuration cannot be converted into a valid campus."""


def _object(cls: type[T], raw: object, where: str, **overrides: object) -> T:
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be an object")
    fields = {field.name for field in dataclasses.fields(cls)}
    unknown = set(raw) - fields - set(overrides)
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ConfigError(f"{where} has unknown field(s): {names}")
    try:
        return cls(**{**raw, **overrides})
    except TypeError as error:
        raise ConfigError(f"{where}: {error}") from error


def _register_rack_types(raw: object) -> None:
    if raw is None:
        return
    if not isinstance(raw, list):
        raise ConfigError("rack_types must be an array")
    for index, entry in enumerate(raw):
        rack = _object(catalog.RackType, entry, f"rack_types[{index}]")
        existing = catalog.RACK_TYPES.get(rack.name)
        if existing is not None:
            if existing == rack:
                continue
            raise ConfigError(f"rack type {rack.name!r} already exists")
        if rack.power_kw <= 0 or min(rack.width_m, rack.depth_m, rack.height_m) <= 0:
            raise ConfigError(f"rack type {rack.name!r} dimensions and power must be positive")
        if rack.cooling not in power.PUE_BY_COOLING:
            raise ConfigError(
                f"rack type {rack.name!r} cooling must be one of "
                f"{', '.join(sorted(power.PUE_BY_COOLING))}"
            )
        catalog.RACK_TYPES[rack.name] = rack


def _yard(
    raw: object,
    index: int,
    buildings: dict[str, spec.BuildingSpec],
    pue: float,
) -> spec.Yard:
    if not isinstance(raw, dict):
        raise ConfigError(f"yards[{index}] must be an object")
    values = dict(raw)
    owner = values.pop("building", None)
    count = values.get("count", 0)
    if count == "auto":
        if not isinstance(owner, str) or owner not in buildings:
            raise ConfigError(
                f"yards[{index}] with count 'auto' needs a valid building name"
            )
        load = power.building_load(buildings[owner], pue)
        kind = values.get("kind")
        if kind == "generators":
            values["count"] = power.generator_count(load)
            values.setdefault("item", "Generator")
        elif kind == "cooling":
            values["count"] = power.cooler_count(load)
            values.setdefault("item", "IndirectEvapCooler")
        else:
            raise ConfigError(
                f"yards[{index}] automatic count supports generators or cooling"
            )
    elif owner is not None:
        raise ConfigError(f"yards[{index}].building is only valid with count 'auto'")
    return _object(spec.Yard, values, f"yards[{index}]")


def _load_campus(path: str | Path) -> spec.CampusSpec:
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except OSError as error:
        raise ConfigError(f"cannot read {source}: {error}") from error
    except json.JSONDecodeError as error:
        raise ConfigError(
            f"{source}:{error.lineno}:{error.colno}: {error.msg}"
        ) from error
    if not isinstance(raw, dict):
        raise ConfigError("the configuration root must be an object")

    values = dict(raw)
    _register_rack_types(values.pop("rack_types", None))

    building_values = values.pop("buildings", [])
    if not isinstance(building_values, list):
        raise ConfigError("buildings must be an array")
    buildings: list[spec.BuildingSpec] = []
    for index, entry in enumerate(building_values):
        if not isinstance(entry, dict):
            raise ConfigError(f"buildings[{index}] must be an object")
        building_raw = dict(entry)
        hall = _object(
            spec.DataHallSpec,
            building_raw.pop("hall", {}),
            f"buildings[{index}].hall",
        )
        buildings.append(
            _object(
                spec.BuildingSpec,
                building_raw,
                f"buildings[{index}]",
                hall=hall,
            )
        )

    values["buildings"] = buildings
    values["lakes"] = [
        _object(spec.Lake, entry, f"lakes[{index}]")
        for index, entry in enumerate(values.get("lakes", []))
    ]
    values["groves"] = [
        _object(spec.Grove, entry, f"groves[{index}]")
        for index, entry in enumerate(values.get("groves", []))
    ]

    yard_values = values.pop("yards", [])
    if not isinstance(yard_values, list):
        raise ConfigError("yards must be an array")
    by_name = {building.name: building for building in buildings}
    values["yards"] = [
        _yard(entry, index, by_name, float(values.get("pue", 1.15)))
        for index, entry in enumerate(yard_values)
    ]

    campus = _object(spec.CampusSpec, values, "campus")
    errors = validate_campus(campus)
    if errors:
        raise ConfigError("\n".join(errors))
    return campus


def load_campus(path: str | Path) -> spec.CampusSpec:
    """Load a strict JSON campus specification and validate it."""
    try:
        return _load_campus(path)
    except ConfigError:
        raise
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as error:
        raise ConfigError(f"invalid value: {error}") from error


def _inside(site: Rect, rect: Rect) -> bool:
    return (
        site.x <= rect.x
        and rect.x1 <= site.x1
        and site.y <= rect.y
        and rect.y1 <= site.y1
    )


def validate_campus(campus: spec.CampusSpec) -> list[str]:
    """Return actionable errors without writing a USD stage."""
    errors: list[str] = []
    if min(campus.site_w, campus.site_d) <= 0:
        errors.append("site dimensions must be positive")
    if campus.pue < 1.0:
        errors.append("pue must be at least 1.0")
    if campus.road_width_m <= 0 or campus.loop_road_inset_m <= 0:
        errors.append("road width and loop-road inset must be positive")
    if campus.site_w <= 2 * campus.loop_road_inset_m:
        errors.append("site width must exceed twice the loop-road inset")
    if campus.site_d <= 2 * campus.loop_road_inset_m:
        errors.append("site depth must exceed twice the loop-road inset")
    if not 0 < campus.service_spine_x_m < campus.site_w:
        errors.append("service_spine_x_m must lie inside the site")
    if not campus.buildings:
        errors.append("at least one building is required")

    named: list[tuple[str, str]] = []
    for building in campus.buildings:
        named.append(("building", building.name))
        if building.shape.upper() not in {"I", "H", "E"}:
            errors.append(f"building {building.name}: shape must be I, H, or E")
        if min(building.halls_per_wing, building.hall.rows, building.hall.racks_per_row) <= 0:
            errors.append(f"building {building.name}: hall and rack counts must be positive")
        if building.hall.rack_type not in catalog.RACK_TYPES:
            errors.append(
                f"building {building.name}: unknown rack type "
                f"{building.hall.rack_type!r}"
            )
        if building.cnuas_racks > building.hall.rack_count:
            errors.append(f"building {building.name}: too many Cnuas racks")
        if building.cnuas_racks and not building.detailed_hall:
            errors.append(
                f"building {building.name}: Cnuas racks require detailed_hall"
            )
        if building.detailed_hall:
            valid = {f"DH{i}" for i in range(1, building.hall_count + 1)}
            if building.detailed_hall not in valid:
                errors.append(
                    f"building {building.name}: detailed_hall must be one of "
                    f"{', '.join(sorted(valid))}"
                )

    for kind, entries in (
        ("lake", campus.lakes),
        ("grove", campus.groves),
        ("yard", campus.yards),
    ):
        named.extend((kind, entry.name) for entry in entries)
    for kind, name in named:
        if not _USD_NAME.fullmatch(name):
            errors.append(f"{kind} name {name!r} is not a valid USD identifier")
    duplicates = {name for _, name in named if sum(n == name for _, n in named) > 1}
    if duplicates:
        errors.append(f"site element names must be unique: {', '.join(sorted(duplicates))}")

    for yard in campus.yards:
        if min(yard.w, yard.d) <= 0 or min(yard.x, yard.y) < 0:
            errors.append(f"yard {yard.name}: position and dimensions must be non-negative")
        if yard.count < 0 or yard.rows <= 0:
            errors.append(f"yard {yard.name}: count must be non-negative and rows positive")
        if yard.count and yard.item not in catalog.PLANT_ITEMS:
            errors.append(f"yard {yard.name}: unknown plant item {yard.item!r}")

    if errors:
        return errors

    try:
        planned = plan.plan_campus(campus)
    except (KeyError, ValueError, ZeroDivisionError) as error:
        return [f"layout cannot be planned: {error}"]

    site = Rect(0.0, 0.0, campus.site_w, campus.site_d)
    rectangles: list[tuple[str, Rect]] = [
        (f"building {building.spec.name}", building.bounds)
        for building in planned.buildings
    ]
    rectangles.extend(
        (f"yard {yard.name}", Rect(yard.x, yard.y, yard.w, yard.d))
        for yard in campus.yards
    )
    rectangles.extend(
        (f"grove {grove.name}", Rect(grove.x, grove.y, grove.w, grove.d))
        for grove in campus.groves
    )
    rectangles.extend(
        (
            f"lake {lake.name}",
            Rect(lake.cx - lake.rx, lake.cy - lake.ry, 2 * lake.rx, 2 * lake.ry),
        )
        for lake in campus.lakes
    )
    rectangles.extend((f"road {road.name}", road.rect) for road in planned.roads)

    for name, rect in rectangles:
        if not _inside(site, rect):
            errors.append(f"{name} lies outside the site boundary")
    for index, first in enumerate(rectangles):
        for second in rectangles[index + 1 :]:
            if first[1].overlaps(second[1]) and not (
                first[0].startswith("road ") and second[0].startswith("road ")
            ):
                errors.append(f"{first[0]} overlaps {second[0]}")
    return errors


def campus_dict(campus: spec.CampusSpec) -> dict[str, Any]:
    """Serialize a campus, preserving automatic reference plant sizing."""
    result = dataclasses.asdict(campus)
    for yard in result["yards"]:
        name = yard["name"]
        if name.startswith("GeneratorYard"):
            yard["count"] = "auto"
            yard["building"] = name.removeprefix("GeneratorYard")
        elif name.startswith("CoolingYard"):
            yard["count"] = "auto"
            yard["building"] = name.removeprefix("CoolingYard")
    return result


def write_template(path: str | Path) -> None:
    """Write the reference campus as an editable JSON configuration."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(campus_dict(spec.default_campus()), indent=2) + "\n",
        encoding="utf-8",
    )
