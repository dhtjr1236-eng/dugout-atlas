import asyncio
import os
from types import SimpleNamespace

import pytest
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtWidgets import QApplication

from controllers.app_controller import AppController
from database.sqlite_manager import SQLiteManager
from models.game import GameSummary, TeamRef
from services import team_rank_history as history
from services.fangraphs_service import FanGraphsService
from services.mlb_api import MLBApiService
from services.team_player_leaders import team_fangraphs_war
from ui.main_window import MainWindow


def game(pk, day="2024-06-02", *, hour=16, number=1, double="N", state="F", game_type="R"):
    return {"gamePk":pk,"season":"2024","gameType":game_type,"officialDate":day,
            "gameDate":f"{day}T{hour}:00:00Z","gameNumber":number,"doubleHeader":double,
            "status":{"abstractGameState":"Final","codedGameState":state},
            "teams":{"home":{"team":{"id":117,"name":"Houston"}},
                     "away":{"team":{"id":141,"name":"Toronto"}}}}


def schedule(*rows):
    return {"dates":[{"games":list(rows)}],"totalGames":len(rows)}


def stint(pid, pk, value, team=117, role="hitting", typ="R"):
    return {"season":"2024","team":{"id":team},"player":{"id":pid},"gameType":typ,
            "game":{"gamePk":pk},"stat":{history.METRICS[role][1]:value}}


def person(pid, *rows, role="hitting"):
    return {"id":pid,"stats":[{"type":{"displayName":"gameLog"},
                               "group":{"displayName":role},"splits":list(rows)}]}


def test_fg_discards_total_wrong_year_and_ambiguous(monkeypatch):
    service=FanGraphsService(None)
    calls=[]
    def fetch(url, params):
        calls.append(dict(params))
        assert params["team"]=="21" and params["season"]==params["season1"]==2024
        def fg(pid,war,team=21,year=2024,pa=100):
            return dict(xMLBAMID=pid,WAR=war,teamid=team,Season=year,PA=pa)
        rows=[fg(1,1.4),fg(1,3.6,0),fg(2,2.2,14),fg(3,2.1,year=2023),fg(4,0.9),
              fg(4,0.2),fg(5,-0.3),fg(6,None),fg(None,0.8),fg(7,0,pa=0)]
        return {"data":rows,"totalCount":len(rows)}
    monkeypatch.setattr(service,"_request_json",fetch)
    data=asyncio.run(team_fangraphs_war(service,117,2024))
    assert data["hitting"]["rows"]=={1:1.4,5:-0.3}
    assert data["pitching"]["rows"]=={1:1.4,5:-0.3,7:0}
    assert {p["stats"] for p in calls}=={"bat","pit"}
    asyncio.run(team_fangraphs_war(service,117,2024))
    assert len(calls)==2
    assert asyncio.run(team_fangraphs_war(service,117,1997))["hitting"]["status"]=="unavailable"


def test_schedule_sorts_doubleheader_and_ignores_cancelled():
    g1,g2=game(15,hour=20,double="Y"),game(12,hour=18,number=2,double="Y")
    denied=[game(20,state="C"),game(21,state="P"),game(22,game_type="P")]
    rows=history._games(schedule(g2,g1,*denied),117,2024)
    assert [(g["pk"],g["number"]) for g in rows]==[(15,1),(12,2)]
    with pytest.raises(ValueError):
        history._games(dict(schedule(g2,g1),totalGames=3),117,2024)


def test_strict_crossing_after_tie_initial_lead_no_event():
    games=history._games(schedule(*(game(i,f"2024-06-0{i}") for i in range(1,6))),117,2024)
    players={22:{},11:{},33:{}}
    increments={1:{11:2},2:{22:2},3:{22:1},4:{11:1},5:{11:1}}
    events=history._replay(games,players,increments)
    assert [(e["pk"],e["id"],e["passed"]) for e in events]==[(3,22,[11]),(5,11,[22])]
    assert (events[0]["before"],events[0]["after"])==(2,3)
    assert (events[0]["from_rank"],events[0]["to_rank"])==(1,1)


def test_mlb_logs_validate_scope_and_total(monkeypatch):
    calls=[]
    books={
        11:person(11,stint(11,1,1),stint(11,2,3,team=141),stint(11,2,4,typ="P")),
        22:person(22,stint(22,2,2)),
        33:person(33),
    }
    async def fetch(url,params,**_):
        calls.append((url,params))
        if url.endswith("/schedule"):
            return schedule(game(1),game(2,"2024-06-03"))
        if "/teams/" in url:
            return {"stats":[{"group":{"displayName":"hitting"},"type":{"displayName":"season"},
                              "splits":[{"season":"2024","team":{"id":117},"stat":{"homeRuns":3}}]}]}
        if url.endswith("/stats"):
            return {"stats":[{"group":{"displayName":"hitting"},"splits":[
                {"season":"2024","team":{"id":117},"player":{"id":pid,"fullName":f"Name {pid}"},
                 "stat":{"homeRuns":count}} for pid,count in ((11,1),(22,2),(33,0))]}]}
        assert params["personIds"]=="11,22"
        assert "season=2024,gameType=R" in params["hydrate"]
        return {"people":[books[i] for i in (11,22)]}
    monkeypatch.setattr(history,"async_get_json",fetch)
    monkeypatch.setattr("services.team_player_leaders.async_get_json",fetch)
    mlb=SimpleNamespace(base="fixture")
    data=asyncio.run(history.team_rank_history(mlb,117,2024,"hitting"))
    assert data["status"]=="ok" and data["games"]==2
    assert [r["pk"] for r in data["rows"]]==[2]
    nc=len(calls)
    assert asyncio.run(history.team_rank_history(mlb,117,2024,"hitting"))==data
    assert len(calls)==nc
    books[22]=person(22,stint(22,2,1))
    other=SimpleNamespace(base="fixture")
    partial=asyncio.run(history.team_rank_history(other,117,2024,"hitting"))
    assert partial["status"]=="unavailable" and not partial["rows"]


def test_game_button_uses_exact_selected_gameday(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    win=MainWindow(); win.resize(1000,640)
    ctl=AppController(win,SQLiteManager(tmp_path/"db.sqlite3")); win.controller=ctl
    monkeypatch.setattr(ctl,"load_league",lambda:None)
    # Schedule puts the wrong game first, demonstrating exact gamePK navigation.
    away=TeamRef(id=141,name="Toronto")
    home=TeamRef(id=117,name="Houston")
    def summary(pk):
        return GameSummary(game_pk=pk,game_date="2024-06-02T16:00:00Z",
                           status="Final",detailed_status="Final",away=away,home=home)
    def run(channel,key,task,success,failure):
        board={"rows":[{"id":22,"name":"Player","bWAR":1.3,"PA":99}],"mlb_ok":True,"has_war":True,"as_of":""}
        if channel=="team-player-board":
            success({"hitting":board,"pitching":board})
        elif channel=="team-fangraphs-war":
            role={"status":"ok","rows":{22:-0.7},"as_of":"2024-09-01"}
            success({"hitting":role,"pitching":role})
        elif channel=="team-rank-history-hitting":
            success({"status":"ok","games":2,"names":{22:"Player",11:"Veteran"},"rows":[{
                "pk":102,"day":"2024-06-02","number":2,"double":True,"opponent":"Toronto","id":22,
                "before":0,"after":2,"from_rank":2,"to_rank":1,"passed":[11]}]})
        elif channel=="schedule":
            success([summary(101),summary(102)])
        else:
            pytest.fail(channel)
    monkeypatch.setattr(ctl,"_run_latest",run)
    opened=[]
    monkeypatch.setattr(ctl,"load_game_detail",opened.append)
    view=win.league_view
    win.tabs.setCurrentWidget(view)
    view.set_standings([dict(team_id=117,team="Houston Astros",wins=80)],2024)
    win.show(); app.processEvents()
    t=view.standings_table
    pos=t.visualItemRect(t.item(0,0)).center()
    QApplication.sendEvent(t.viewport(),QContextMenuEvent(QContextMenuEvent.Reason.Mouse,pos,t.viewport().mapToGlobal(pos)))
    board=view._rank_dialog
    assert board.tables["hitting"].item(0,2).text()=="-0.70"
    board.history_button.click()
    assert board.history_tables["hitting"].item(0,0).text().endswith("(2)")
    assert board.open_game_button.isEnabled()
    board.open_game_button.click()
    assert win.tabs.currentWidget() is win.game_view
    assert win.date_edit.date().toString("yyyy-MM-dd")=="2024-06-02"
    assert win.game_list.currentRow()==1 and opened==[102]
    assert view._rank_dialog is None
    win.close()


@pytest.mark.skipif(os.environ.get("DUGOUT_LIVE_TEAM_SMOKE")!="1",reason="requires official MLB and FanGraphs")
def test_live_houston_fangraphs_team_and_gameday():
    async def live():
        m=MLBApiService()
        fg=FanGraphsService(None)
        hou, tor = await asyncio.gather(team_fangraphs_war(fg,117,2024),team_fangraphs_war(fg,141,2024))
        assert round(hou["pitching"]["rows"][579328],2)==1.40
        assert round(tor["pitching"]["rows"][579328],2)==2.21
        assert round(hou["hitting"]["rows"][670541],2)==5.23
        assert 579328 not in hou["hitting"]["rows"]
        hits, arms = await asyncio.gather(*(history.team_rank_history(m,117,2024,role) for role in ("hitting","pitching")))
        for data in (hits,arms):
            assert data["status"]=="ok" and data["games"]==161 and data["rows"]
            game = await m.get_live_game(data["rows"][-1]["pk"])
            assert game.game_pk==data["rows"][-1]["pk"] and 117 in {game.home.id,game.away.id}
    asyncio.run(live())
