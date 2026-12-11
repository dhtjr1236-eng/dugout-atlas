"""Numeric and identity rules shared by the season and split adapters."""
from __future__ import annotations

import math
import unicodedata

import pandas as pd

WRC_PLUS = ("wRC+", "wRC_plus", "wrcplus")
MLB_IDS = ("xMLBAMID", "MLBAMID", "mlbam_id", "key_mlbam", "mlb_ID", "mlb_id", "mlbID")
FG_IDS = ("IDfg", "playerid", "PlayerId")
TEAM = ("Team", "Tm", "team", "tm", "team_ID", "TeamName", "TeamId", "team_id")


def finite(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def points(value, *, unit="points"):
    if isinstance(value, str) and value.strip().endswith("%"):
        value, unit = value.strip()[:-1], "points"
    number = finite(value)
    if number is None:
        return None
    if unit == "fraction":
        number *= 100
    elif unit != "points":
        raise ValueError(unit)
    return number if 0 <= number <= 100 else None


def metric(raw, aliases, parse=finite):
    """Case is immaterial. Punctuation and units are significant."""
    names = {a.casefold() for a in aliases}
    values = {parse(v) for k, v in raw.items() if str(k).strip().casefold() in names}
    values.discard(None)
    return values.pop() if len(values) == 1 else None


def series(frame, aliases, parse=finite):
    names = {a.casefold() for a in aliases}
    part = frame.loc[:, [str(c).strip().casefold() in names for c in frame.columns]]
    if not len(part.columns) or not part.columns.is_unique:
        return []
    if len(part.columns) == 1:
        return [x for v in part.iloc[:, 0] if (x := parse(v)) is not None]
    return [x for row in part.to_dict("records") if (x := metric(row, aliases, parse)) is not None]


def scoped(frame, season=None, pitcher=None):
    if frame is None or frame.empty:
        return pd.DataFrame()
    for name in ("Season", "season", "year", "year_ID", "year_id"):
        if season is not None and name in frame:
            frame = frame[pd.to_numeric(frame[name], errors="coerce").eq(season)]
    for name in ("role", "Role", "player_type", "type"):
        if pitcher is not None and name in frame:
            roles = frame[name].astype(str).str.strip().str.lower()
            pit = {"p", "pit", "pitcher", "pitching", "sp", "rp"}
            bat = {"b", "bat", "batter", "hitter", "hitting", "batting"}
            if roles.isin(pit | bat).any():
                frame = frame[roles.isin(pit if pitcher else bat)]
    return frame


def _name(value):
    return "".join(c for c in unicodedata.normalize("NFKD", str(value)).casefold() if c.isalnum())


def _ids(frame, columns):
    ids = frame[[c for c in columns if c in frame]].astype("string")
    for col in ids:
        ids[col] = ids[col].str.strip().str.replace(r"\.0+$", "", regex=True).replace("", pd.NA)
    return ids


def player_rows(frame, player_id, name, provider_ids, lookup, db, known=None):
    """Prefer explicit MLBAM. Never repair an explicit mismatch with a name."""
    if frame.empty:
        return frame
    empty = frame.iloc[:0]
    present = [c for c in MLB_IDS if c in frame]
    if len(present) == 1 and not any(c in frame for c in provider_ids):
        raw = frame[present[0]]
        matched = pd.to_numeric(raw, errors="coerce").eq(player_id)
        if matched.any() or not raw.isna().any():
            return frame[matched]
    mlb = _ids(frame, MLB_IDS)
    direct = mlb.eq(str(player_id)).any(axis=1)
    unknown = mlb.isna().all(axis=1)
    foreign = (mlb.notna() & mlb.ne(str(player_id))).any(axis=1)
    provider = _ids(frame, provider_ids)
    if direct.any():
        if (direct & foreign).any():
            return empty
        candidates = frame[direct]
        keys = set(provider[direct].stack().dropna())
        if len(keys) > 1 or (keys and known is not None and str(known) not in keys):
            return empty
        if keys and provider[foreign].isin(keys).any(axis=None):
            return empty
        return candidates
    if not unknown.any():
        return empty
    if len(provider.columns):
        key = known if known is not None else lookup(player_id)
        if key is not None:
            matched = provider.eq(str(key)).any(axis=1)
            if (matched & foreign).any():
                return empty
            eligible = unknown & matched
            if eligible.any():
                return frame[eligible] if set(provider[eligible].stack().dropna()) == {str(key)} else empty
            unknown &= provider.isna().all(axis=1)
    # An ID-less record needs an independently verified date of birth and a unique match.
    dob = next((c for c in ("BirthDate", "birth_date", "birthDate", "DOB", "birthdate") if c in frame), None)
    label = next((c for c in ("Name", "PlayerName", "name_common") if c in frame), None)
    if not dob or not label or not name or not hasattr(db, "player_birth_date"):
        return empty
    birth = db.player_birth_date(player_id)
    if not birth:
        return empty
    rows = frame[unknown & frame[label].map(_name).eq(_name(name)) & frame[dob].astype(str).eq(birth)]
    return rows if len(rows) == 1 else empty


def season_row(rows):
    """One official total, or only additive measures from disjoint stints."""
    if rows.empty:
        return None
    if len(rows) == 1:
        return rows.iloc[0]
    rows = rows.drop_duplicates()
    if len(rows) == 1:
        return rows.iloc[0]
    keys = [c for c in TEAM if c in rows]
    if not keys:
        return None
    team = rows[keys].astype("string").apply(lambda col: col.str.strip().str.upper())
    total = team.apply(lambda col: col.str.fullmatch(r"(?:\d+\s*(?:TM|TEAMS?)|TOT|TOTAL|-\s*-\s*-)", na=False)).any(axis=1)
    if total.any():
        totals = rows[total].drop(columns=keys).drop_duplicates()
        return rows[total].sort_values(keys, key=lambda x: x.astype(str)).iloc[0] if len(totals) == 1 else None
    stint = next((c for c in ("stint_ID", "stint", "Stint") if c in rows), None)
    key = team.bfill(axis=1).iloc[:, 0]
    if key.isna().any() or key.eq("").any():
        return None
    if stint and rows[stint].notna().all():
        key = key + "/" + rows[stint].astype(str)
    if key.duplicated().any():
        return None
    result = {}
    for col in ("WAR", "PA", "AB", "HR", "RBI", "SB", "CS", "BF", "SO", "BB"):
        if col in rows:
            values = [finite(v) for v in rows[col]]
            if None not in values:
                result[col] = math.fsum(values)
    for col in (*MLB_IDS, *FG_IDS, "player_ID", "season", "Season", "year_ID"):
        if col in rows and rows[col].nunique() == 1:
            result[col] = rows[col].dropna().iloc[0]
    return pd.Series(result, dtype=object)


def pitcher_rate(bundle, label):
    bf = finite(bundle.basic.get("battersFaced"))
    count = finite(bundle.basic.get("strikeOuts" if label == "K%" else "baseOnBalls"))
    if (bf is not None and bf > 0 and bf.is_integer() and count is not None
            and count.is_integer() and 0 <= count <= bf):
        return count / bf * 100, f"MLB · {int(count)}/{int(bf)} BF"
    rate = points(bundle.fangraphs.get(label))
    return (rate, "FanGraphs") if rate is not None else (None, "")
