from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any


def season_roles(position: str, *, hitting: bool = False, pitching: bool = False) -> tuple[str, ...]:
    """An available batting line leads a two-way season; never add the two WARs."""
    position = position.strip().upper()
    if position == "TWP":
        if pitching:
            return ("batter", "pitcher") if hitting else ("pitcher",)
        return ("batter",)
    return ("pitcher",) if position in {"P", "SP", "RP"} else ("batter",)


@dataclass(slots=True)
class PlayerProfile:
    id: int
    full_name: str
    team: str = ""
    position: str = ""
    age: int | None = None
    bats: str = ""
    throws: str = ""
    birth_date: str = ""
    primary_number: str = ""

    # Seasonal projection only; the canonical MLB profile is never mutated.
    active_role: str = ""

    @property
    def is_two_way(self) -> bool:
        return self.position.strip().upper() == "TWP"

    @property
    def is_pitcher(self) -> bool:
        return (self.active_role or season_roles(self.position)[0]) == "pitcher"


@dataclass(slots=True)
class PlayerBundle:
    profile: PlayerProfile
    basic: dict[str, Any] = field(default_factory=dict)
    fangraphs: dict[str, Any] = field(default_factory=dict)
    bref: dict[str, Any] = field(default_factory=dict)
    statcast: dict[str, Any] = field(default_factory=dict)
    defense: dict[str, Any] = field(default_factory=dict)
    pitch_table: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    velocity_history: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # Season of these results, independent of the current navigation filter.
    season: int | None = None
    alternate_role: PlayerBundle | None = None

    def __post_init__(self) -> None:
        # Existing single-role snapshots may predate active_role.
        if self.profile.is_two_way and not self.profile.active_role:
            hitting = any(key in self.basic for key in ("plateAppearances", "atBats", "avg"))
            pitching = any(key in self.basic for key in ("battersFaced", "inningsPitched", "era"))
            role = season_roles(self.profile.position, hitting=hitting, pitching=pitching)[0]
            self.profile = replace(self.profile, active_role=role)
