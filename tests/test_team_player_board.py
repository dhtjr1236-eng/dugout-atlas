import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from services import team_player_leaders as leaders
from services.bref_local_store import BRefLocalStore
from ui.league_view import LeagueView


def line(pid=579328, team=117, year="2024", **stats):
    return {"player":{"id":pid,"fullName":"Yusei Kikuchi" if pid==579328 else f"Player {pid}"},
            "team":{"id":team},"season":year,"stat":stats}

def bucket(role,*lines):
    return {"stats":[{"group":{"displayName":role},"totalSplits":len(lines),"splits":list(lines)}]}

def snapshot(root):
    store=BRefLocalStore(root)
    store.dataset_path(True).write_text(
        "year_ID,mlb_ID,name_common,team_ID,WAR,IPouts,stint_ID\n"
        "2024,579328,Yusei Kikuchi,HOU,1.42,180,2\n"
        "2024,579328,Yusei Kikuchi,TOR,0.17,347,1\n"
        "2024,7,Other,HOU,-0.20,5,1\n"
        "2024,8,Ambiguous,HOU,0.1,5,1\n"
        "2024,8,Ambiguous,HOU,0.3,8,3\n",encoding="utf-8")
    store.dataset_path(False).write_text(
        "year_ID,mlb_ID,name_common,team_ID,WAR,PA,stint_ID\n"
        "2024,579328,Two-way Example,HOU,0.23,50,1\n"
        "2024,9,Zero PA,HOU,0,0,1\n",encoding="utf-8")
    return store

def test_team_only_regular_lines():
    good=line(inningsPitched="60.0",strikeOuts=76,era="2.70")
    payload=bucket("pitching",good,line(team=141,inningsPitched="115.2"),line(year="2025"),
                   dict(good,gameType="P"),dict(good,numTeams=2),line(8,inningsPitched="0.0",era="0.00"))
    rows=leaders._mlb_lines(payload,117,2024,"pitching")
    assert rows[579328]["K"]==76 and rows[579328]["IP"]=="60.0"
    assert rows[8]["ERA"] is None
    assert not leaders._mlb_lines(bucket("pitching",good,good),117,2024,"pitching")
    with pytest.raises(ValueError):
        leaders._mlb_lines({"stats":[dict(payload["stats"][0],totalSplits=2000)]},117,2024,"pitching")

def test_live_merge_or_partial(tmp_path,monkeypatch):
    store=snapshot(tmp_path)
    async def fetch(url,params):
        assert params["teamId"]==117 and params["season"]==2024 and params["gameType"]=="R"
        if params["group"]=="hitting": raise ConnectionError()
        return bucket("pitching",line(inningsPitched="60.0",strikeOuts=76),line(8),line(6))
    monkeypatch.setattr(leaders,"async_get_json",fetch)
    result=asyncio.run(leaders.team_player_board(SimpleNamespace(base="offline"),store,117,2024))
    arms={r["id"]:r for r in result["pitching"]["rows"]}
    assert arms[579328]["bWAR"]==1.42 and arms[579328]["IP"]=="60.0"
    assert arms[8]["bWAR"] is None and arms[6].get("bWAR") is None
    assert 7 not in arms
    assert result["hitting"]["mlb_ok"] is False
    assert [(r["id"],r["bWAR"]) for r in result["hitting"]["rows"]]==[(579328,0.23)]

def test_stale_snapshot_and_franchise():
    assert leaders.bref_code(133,2024)=="OAK" and leaders.bref_code(133,2025)=="ATH"
    assert leaders.bref_code(120,2004)=="MON" and leaders.bref_code(119,1900) is None

def test_right_click_visible_row_and_keyboard(tmp_path):
    app=QApplication.instance() or QApplication([])
    view=LeagueView();view.resize(850,540);view.show()
    teams=[dict(team_id=117,team="Houston Astros",wins=80,wild_card_rank="2"),
           dict(team_id=141,team="Toronto Blue Jays",wins=90,wild_card_rank="1")]
    view.set_standings(teams,2024);view.set_league_stats(teams)
    selected=[];ranking=[]
    view.team_selected.connect(selected.append)
    view.team_players_requested.connect(lambda t,y:ranking.append((t,y)))
    for index in (0,1,2):
        view.tabs.setCurrentIndex(index);app.processEvents()
        table=view.tabs.currentWidget();table.setCurrentCell(0,0)
        target=table.item(1,0);pos=table.visualItemRect(target).center()
        QApplication.sendEvent(table.viewport(),QContextMenuEvent(QContextMenuEvent.Reason.Mouse,pos,
                                                                   table.viewport().mapToGlobal(pos)))
        assert ranking[-1]==(target.data(Qt.ItemDataRole.UserRole),2024)
        assert not selected
        board=view._rank_dialog; key=view.rank_key
        data={"rows":[{"name":"First","id":11,"bWAR":1.3,"PA":55},{"name":"Missing","id":12,"PA":51},
                      {"name":"Negative","id":13,"bWAR":-0.4,"PA":3}],"mlb_ok":True,"has_war":True,"as_of":"2024-09-01"}
        view.set_team_players((999,2024),{"hitting":data,"pitching":data})
        assert board.tables["hitting"].rowCount()==0
        view.set_team_players(key,{"hitting":data,"pitching":data})
        hits=board.tables["hitting"]
        assert [hits.item(r,1).text() for r in range(3)]==["1.30","-0.40","—"]
        hits.sortItems(1,Qt.SortOrder.AscendingOrder); assert hits.item(2,1).text()=="—"
        board.sample.setChecked(True);assert hits.rowCount()==2
        assert "2024-09-01" in board.note.text()
        player=[];view.ranked_player_requested.connect(lambda pid,yr:player.append((pid,yr)))
        hits.cellActivated.emit(0,0);assert player[-1]==(11,2024);app.processEvents()
    view.activateWindow();table.setCurrentCell(0,0);table.setFocus();app.processEvents()
    QTest.keyClick(table,Qt.Key.Key_Return);assert len(selected)==1
    view.rank_button.click();assert view.rank_key
    view.set_standings(teams,2025);assert view._rank_dialog is None
    view.close()

@pytest.mark.skipif(os.environ.get("DUGOUT_LIVE_TEAM_SMOKE")!="1",reason="requires public MLB and existing local official WAR import")
def test_real_houston_kikuchi_2024():
    from services.mlb_api import MLBApiService
    store=BRefLocalStore(Path(__file__).resolve().parents[1]/"data"/"bref")
    data=asyncio.run(leaders.team_player_board(MLBApiService(),store,117,2024))
    assert data["hitting"]["mlb_ok"] and data["pitching"]["mlb_ok"]
    k=next(r for r in data["pitching"]["rows"] if r["id"]==579328)
    assert (k["K"],k["IP"],k["bWAR"])==(76,"60.0",1.42)
