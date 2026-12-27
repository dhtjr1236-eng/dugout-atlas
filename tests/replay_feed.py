"""A small, invented /feed/live response with the real field layout."""
from __future__ import annotations

from copy import deepcopy

COORDS = {"x0": -2.0, "y0": 50.0, "z0": 5.8, "vX0": 5.0, "vY0": -136.0, "vZ0": -5.0,
          "aX": -8.0, "aY": 28.0, "aZ": -16.0}


def pitch(call="C", balls=0, strikes=1, **extra):
    from services.game_replay import pitch_flight
    end = pitch_flight({"coordinates": COORDS, "extension": 6.5}).at(9)
    return {"isPitch": True, "type": "pitch",
            "details": {"call": {"code": call}, "description": "Pitch", "type": {"code": "FF", "description": "Four-Seam Fastball"}},
            "count": {"balls": balls, "strikes": strikes, "outs": 0},
            "pitchData": {"startSpeed": 95.1, "strikeZoneTop": 3.4, "strikeZoneBottom": 1.6, "extension": 6.5,
                          "breaks": {"spinRate": 2300}, "coordinates": {**COORDS, "pX": end[0], "pZ": end[2]}}, **extra}


HIT = {"launchSpeed": 104.0, "launchAngle": 27.0, "totalDistance": 410.0, "trajectory": "fly_ball",
       "coordinates": {"coordX": 125.42, "coordY": 40.0}}


def play(index, inning, half, event, outs, away, home, *, on=(), events=None, batter=101):
    matchup = {"batter": {"id": batter, "fullName": f"Batter {batter}"}, "pitcher": {"id": 201, "fullName": "Pitcher"},
               "batSide": {"code": "L"}, "pitchHand": {"code": "R"}}
    for base in on:
        matchup[f"postOn{base}"] = {"id": 1}
    return {"about": {"atBatIndex": index, "inning": inning, "halfInning": half, "isComplete": True},
            "result": {"event": event, "eventType": event.lower().replace(" ", "_"), "description": f"{event} described.",
                       "awayScore": away, "homeScore": home},
            "count": {"outs": outs}, "matchup": matchup, "playEvents": events if events is not None else [pitch()]}


def feed(plays=None, *, final=True, kind="R", pk=77):
    if plays is None:
        plays = [
            play(0, 8, "top", "Single", 0, 0, 0, on=("First",)),
            play(1, 8, "top", "Home Run", 0, 2, 0, events=[pitch(), pitch("X", 0, 1, hitData=HIT)]),
            play(2, 8, "top", "Double Play", 2, 2, 0),
            play(3, 8, "top", "Strikeout", 3, 2, 0, events=[pitch(), pitch("S", 0, 2), pitch("S", 0, 3)]),
            play(4, 9, "bottom", "Walk", 0, 2, 0, on=("First",), batter=102),
            play(5, 9, "bottom", "Single", 0, 2, 0, on=("First", "Second"), batter=103),
            play(6, 9, "bottom", "Home Run", 0, 2, 3, events=[pitch("X", 0, 0, hitData=HIT)], batter=104),
        ]
    return deepcopy({
        "gamePk": pk,
        "gameData": {"game": {"pk": pk, "season": "2026", "type": kind}, "datetime": {"officialDate": "2026-07-01"},
                     "status": {"abstractGameState": "Final" if final else "Live", "detailedState": "Final" if final else "In Progress"},
                     "teams": {"away": {"id": 1, "name": "Away Club", "abbreviation": "AWY"},
                               "home": {"id": 2, "name": "Home Club", "abbreviation": "HOM"}}},
        "liveData": {"plays": {"allPlays": plays, "currentPlay": plays[-1] if plays else {}},
                     "linescore": {"currentInning": 9, "inningState": "Bottom",
                                   "teams": {"away": {"runs": 2}, "home": {"runs": 3}}}, "boxscore": {}},
    })
