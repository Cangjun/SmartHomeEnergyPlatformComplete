"""Run HTTP regression checks using a disposable backup of the demo database."""

import argparse
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app
from database import database, now
from schema import migrate


class QuietApp(app.App):
    def log_message(self, *_):
        pass


class Client:
    def __init__(self, port):
        self.base = f"http://127.0.0.1:{port}/api"
        self.token = ""

    def request(self, path, *, method="GET", data=None, home=None, status=200):
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}
        if home is not None:
            headers["X-Home-Id"] = str(home)
        payload = json.dumps(data).encode() if data is not None else None
        request = Request(self.base + path, method=method, headers=headers, data=payload)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            result = json.load(response)
            expected=status if isinstance(status,tuple) else (status,)
            assert response.status in expected, (method, path, status, response.status, result)
            return result

    def login(self, account, *, admin=False):
        data = {"account": account, "password": "admin123" if admin else "user123", "admin": admin}
        self.token = self.request("/login", method="POST", data=data)["token"]
        assert self.request("/me")["role"] == ("ADMIN" if admin else "RESIDENT")


def check_access(alice, bob, admin):
    assert [home["home_id"] for home in bob.request("/me")["homes"]] == [2, 1]
    assert bob.request("/settings", home=1)["home"]["member_role"] == "MEMBER"
    assert bob.request("/settings", home=2)["home"]["member_role"] == "OWNER"
    alice.request("/devices", home=2, status=403)
    alice.request("/device/7", method="PUT", data={"status": "OFF"}, home=1, status=403)
    alice.request("/rule/4", method="PUT", data={"enabled": False}, home=1, status=403)
    alice.request("/scene/5/run", method="POST", home=1, status=403)
    alice.request("/admin/users", status=403)
    admin.request("/devices", status=403)
    list_before = bob.request("/settings", home=1)["rooms"]
    for method, data in (
        ("POST", {"room": {"room_name": "Unauthorized"}}),
        ("PUT", {"room": {"room_id": 1, "room_name": "Unauthorized"}}),
        ("DELETE", {"remove_room": 1}),
        ("POST", {"add_member": "13800000002"}),
        ("DELETE", {"remove_member": 2}),
    ):
        bob.request("/settings", method=method, data=data, home=1, status=403)
    assert bob.request("/settings", home=1)["rooms"] == list_before
    alice.request("/settings", method="POST", data={"room": {"room_name": "Regression Room"}})
    rooms = alice.request("/settings")["rooms"]
    room = next(entry["room_id"] for entry in rooms if entry["room_name"] == "Regression Room")
    alice.request("/settings", method="PUT", data={"room": {
        "room_id": room, "room_name": "Regression Room Edited", "floor_no": 2,
    }})
    assert any(item["room_id"] == room and item["floor_no"] == 2 for item in alice.request("/settings")["rooms"])
    alice.request("/settings", method="DELETE", data={"remove_room": room})
    alice.request("/settings", method="POST", data={"room":{"room_name":"Basement Check","floor_no":-1}})
    basement=next(item for item in alice.request("/settings")["rooms"] if item["room_name"]=="Basement Check")
    assert basement["floor_no"]==-1
    alice.request("/settings", method="DELETE", data={"remove_room":basement["room_id"]})
    alice.request("/settings", method="DELETE", data={"remove_room": 1}, status=409)
    lookup="/settings/member-lookup?phone=13800000002"
    bob.request(lookup,home=1,status=403)
    assert alice.request(lookup)["status"]=="member"
    assert alice.request("/settings/member-lookup?phone=12345678")["status"]=="not_found"
    alice.request("/settings", method="DELETE", data={"remove_member": 2})
    bob.request("/settings", home=1, status=403)
    assert alice.request(lookup)["member"]["user_id"]==2
    alice.request("/settings", method="POST", data={"add_member": "13800000002"})
    assert bob.request("/settings", home=1)["home"]["member_role"] == "MEMBER"


def check_writes(path, alice, bob, admin):
    with database(path,write=True) as c:
        targets = {}
        for home in (1, 2):
            targets[home] = c.execute(
                """SELECT a.alert_id FROM alerts a JOIN devices d USING(device_id) JOIN rooms r USING(room_id)
                   WHERE r.home_id=? ORDER BY a.created_at DESC,a.alert_id DESC LIMIT 1""",(home,)
            ).fetchone()
            if targets[home] is None:
                device_id = c.execute(
                    "SELECT device_id FROM devices JOIN rooms USING(room_id) WHERE home_id=? LIMIT 1",(home,)
                ).fetchone()[0]
                inserted = c.execute(
                    "INSERT INTO alerts(device_id,alert_type_id,severity,message,created_at) VALUES(?,1,'HIGH',?,?)",
                    (device_id,"Regression alert",now()),
                )
                targets[home] = inserted.lastrowid
            else:
                targets[home] = targets[home][0]
            c.execute("UPDATE alerts SET status='OPEN',resolved_at=NULL,resolved_by=NULL WHERE alert_id=?",(targets[home],))
    alice.request(f"/alert/{targets[2]}",method="PUT",status=403)
    alert = targets[1]
    all_items = alice.request("/alerts?status=ALL")
    assert any(item["alert_id"] == alert for item in all_items["items"])
    assert all(item["status"] == "OPEN" for item in alice.request("/alerts?status=OPEN")["items"])
    page2 = alice.request("/alerts?status=ALL&page=2")
    assert all_items["high"] == page2["high"] and all_items["total"] == page2["total"]
    if all_items["pages"]>1:
        assert not ({item["alert_id"] for item in all_items["items"]} & {item["alert_id"] for item in page2["items"]})
    else:
        assert all_items["items"]==page2["items"]
    alice.request(f"/alert/{alert}",method="PUT")
    assert any(item["alert_id"] == alert for item in alice.request("/alerts?status=RESOLVED")["items"])
    assert not any(item["alert_id"] == alert for item in alice.request("/alerts?status=OPEN")["items"])

    admin.request("/admin/scene/1",method="PUT",data={"published":False})
    assert 1 not in [item["scene_id"] for item in bob.request("/scenes",home=1)["scenes"]]
    bob.request("/scene/1/run",method="POST",home=1,status=409)
    admin.request("/admin/scene/1",method="PUT",data={"published":True})
    assert bob.request("/scene/1/run",method="POST",home=1)["actions"] == 2

    def snapshot():
        with database(path) as c:
            return tuple(c.execute(
                """SELECT (SELECT COUNT(*) FROM devices WHERE device_id=2),
                          (SELECT COUNT(*) FROM device_readings WHERE device_id=2),
                          (SELECT COUNT(*) FROM admin_logs)"""
            ).fetchone())
    before = snapshot()
    admin.request("/admin/device/2",method="DELETE",status=403)
    assert before == snapshot()
    admin.request("/admin/devices",method="POST",data={"room_id":1,"type_id":2,"device_name":"Rollback Check"})
    assert any(device["device_name"] == "Rollback Check" for device in admin.request("/admin/users")["devices"])
    admin.request("/logout",method="POST")
    admin.request("/me",status=401)
    admin.login("admin",admin=True)


def check_sessions(alice, bob, admin):
    admin.request("/admin/setting",method="PUT",data={"key":"maintenance_mode","value":True})
    try:
        assert alice.request("/site")["maintenance_mode"] is True
        alice.login("13800000001")
        alice.request("/settings")
        alice.request("/settings",method="POST",data={"room":{"room_name":"Read-only"}},status=503)
        alice.request("/logout",method="POST")
        alice.request("/me",status=401)
        alice.login("13800000001")
    finally:
        admin.request("/admin/setting",method="PUT",data={"key":"maintenance_mode","value":False})
    admin.request("/admin/user/2",method="PUT",data={"status":"DISABLED"})
    bob.request("/me",status=401)
    assert alice.request("/settings/member-lookup?phone=13800000002")["status"]=="disabled"
    admin.request("/admin/user/2",method="PUT",data={"status":"ACTIVE"})
    bob.request("/me",status=401)
    bob.login("13800000002")


def check_energy_and_devices(path, bob, admin):
    summary = """FROM energy_consumption e JOIN devices d USING(device_id)
                 JOIN rooms r USING(room_id) JOIN device_types dt USING(type_id)
                 WHERE r.home_id=? AND e.recorded_at>=? AND e.recorded_at<?"""
    start = datetime.now().replace(hour=0,minute=0,second=0,microsecond=0)
    with database(path,write=True) as c:
        c.executemany(
            "INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(1,?,?)",
            [(start.isoformat(" "),1.125),((start+timedelta(days=1)).isoformat(" "),100000)],
        )
    with database(path) as c:
        for home in (1,2):
            for period,days,buckets in (("day",1,24),("week",7,7),("month",30,30)):
                data=bob.request("/energy?period="+period,home=home)
                assert len(data["trend"])==buckets
                assert datetime.fromisoformat(data["end_at"])-datetime.fromisoformat(data["start_at"])==timedelta(days=days)
                parameters=(home,data["start_at"],data["end_at"])
                total=c.execute("SELECT SUM(e.energy_kwh) "+summary,parameters).fetchone()[0]
                assert data["total"]==round(total or 0,4) and data["total"]<100000
                assert abs(sum(item["kwh"] for item in data["trend"])-data["total"])<0.002
                assert abs(sum(item["kwh"] for item in data["mix"])-data["total"])<0.002
                ranking=c.execute(
                    "SELECT d.device_name,ROUND(SUM(e.energy_kwh),4) kwh "+summary+
                    " GROUP BY d.device_id ORDER BY SUM(e.energy_kwh) DESC,d.device_id LIMIT 5",parameters,
                )
                assert data["top"]==[dict(row) for row in ranking]
            devices=bob.request("/devices",home=home)["items"]
            sensor=next(device for device in devices if device["type_name"]=="Temperature Sensor")
            assert [sample["metric"] for sample in sensor["readings"]]==["temperature_c"]
            powers=[reading["metric_value"] for device in devices if device["enabled"]
                    for reading in device["readings"] if reading["metric"]=="power_w"]
            dashboard=bob.request("/dashboard",home=home)
            assert dashboard["current_power_w"]==round(sum(powers),2)
            assert dashboard["today_kwh"]==bob.request("/energy?period=day",home=home)["total"]
    all_devices=admin.request("/admin/devices")["items"]
    for query,condition in (
        ("?room=1",lambda device:device["room_id"]==1),
        ("?type=2",lambda device:device["type_id"]==2),
        ("?room=1&type=2",lambda device:device["room_id"]==1 and device["type_id"]==2),
        ("?room=999999",lambda device:False),
    ):
        assert admin.request("/admin/devices"+query)["items"]==list(filter(condition,all_devices))


def check_automation(path, alice, admin):
    payload={"scene_name":"Regression Scene","actions":[{"device_id":2,"target_status":"OFF"}]}
    scene=alice.request("/scenes",method="POST",data=payload)["scene_id"]
    scene_path=f"/scene/{scene}"
    alice.request(scene_path,method="PUT",data={
        "scene_name":"Cross-home Scene","actions":[{"device_id":7,"target_status":"OFF"}],
    },status=403)
    with database(path,write=True) as c:
        c.execute(f"""CREATE TRIGGER verify_scene_transaction BEFORE INSERT ON scene_actions
                      WHEN NEW.scene_id={scene} AND NEW.action_no=2
                      BEGIN SELECT RAISE(ABORT,'Regression forced second action failure'); END""")
    alice.request(scene_path,method="PUT",data={"scene_name":"Should roll back","actions":payload["actions"]*2},status=409)
    with database(path,write=True) as c:
        c.execute("DROP TRIGGER verify_scene_transaction")
        assert c.execute("SELECT scene_name FROM scenes WHERE scene_id=?",(scene,)).fetchone()[0]==payload["scene_name"]
        assert c.execute("SELECT COUNT(*) FROM scene_actions WHERE scene_id=?",(scene,)).fetchone()[0]==1
        try:
            c.execute("INSERT INTO scene_actions VALUES(?,2,7,'OFF')",(scene,))
        except sqlite3.IntegrityError as error:
            assert "same home" in str(error)
        else:
            raise AssertionError("SQLite accepted a scene action outside the scene's home")
    alice.request(scene_path,method="PUT",data={**payload,"scene_name":"Edited Scene"})
    admin.request("/admin/device/2",method="PUT",data={"enabled":False})
    alice.request(scene_path+"/run",method="POST",status=409)
    admin.request("/admin/device/2",method="PUT",data={"enabled":True})
    assert alice.request(scene_path+"/run",method="POST")["actions"]==1
    assert alice.request(scene_path,method="DELETE")["archived"]
    assert all(item["scene_id"]!=scene for item in alice.request("/scenes")["scenes"])
    with database(path) as c:
        assert c.execute("SELECT COUNT(*) FROM scene_runs WHERE scene_id=?",(scene,)).fetchone()[0]==1

    rule_body={"rule_name":"Regression Rule","condition_description":"A regression condition",
               "actions":[{"device_id":2,"action_name":"TURN_OFF"}]}
    rule=alice.request("/rules",method="POST",data=rule_body)["rule_id"]
    child=alice.request("/rules",method="POST",data={**rule_body,"parent_rule_id":rule})["rule_id"]
    alice.request(f"/rule/{rule}",method="PUT",data={**rule_body,"parent_rule_id":child},status=409)
    alice.request(f"/rule/{rule}",method="PUT",data={**rule_body,"parent_rule_id":4},status=403)
    alice.request(f"/rule/{rule}",method="PUT",data={**rule_body,"rule_name":"Rule edited"})
    assert alice.request(f"/rule/{rule}",method="DELETE")["archived"] is False
    assert alice.request("/rule/1",method="DELETE")["archived"] is True
    with database(path) as c:
        assert c.execute("SELECT COUNT(*) FROM rule_runs WHERE rule_id=1").fetchone()[0]>0
        assert c.execute("SELECT parent_rule_id FROM automation_rules WHERE rule_id=?",(child,)).fetchone()[0] is None


def check_maintenance_and_billing(path, admin):
    device=next(item["device_id"] for item in admin.request("/admin/devices")["items"] if item["device_name"]=="Rollback Check")
    admin.request(f"/admin/device/{device}",method="PUT",data={"room_id":4},status=403)
    admin.request(f"/admin/device/{device}",method="PUT",data={"status":"ON"},status=403)
    admin.request(f"/admin/device/{device}",method="PUT",data={"room_id":2,"device_name":"Edited device"})
    assert any(item["device_id"]==device for item in admin.request("/admin/devices?room=2")["items"])
    with database(path) as c:
        assert tuple(c.execute("SELECT device_name,power_state FROM devices WHERE device_id=?",(device,)).fetchone())==("Edited device","OFF")
    admin.request(f"/admin/device/{device}",method="DELETE",status=403)
    admin.request("/admin/device-type/2",method="DELETE",status=409)
    admin.request("/admin/device-types",method="POST",data={"type_name":"Test type","rated_power_w":-1},status=400)
    admin.request("/admin/device-types",method="POST",data={"type_name":"Test type","rated_power_w":25})
    kind=next(item["type_id"] for item in admin.request("/admin/devices")["types"] if item["type_name"]=="Test type")
    admin.request(f"/admin/device-type/{kind}",method="PUT",data={"type_name":"Test type edited","rated_power_w":30})
    admin.request(f"/admin/device-type/{kind}",method="DELETE")
    admin.request("/admin/home/1",method="DELETE",status=409)
    with database(path) as c:
        home=tuple(c.execute("SELECT home_name,address FROM homes WHERE home_id=1").fetchone())
    admin.request("/admin/home/1",method="PUT",data={"home_name":"Renamed home","address":"Regression address"},status=403)
    with database(path) as c:
        assert tuple(c.execute("SELECT home_name,address FROM homes WHERE home_id=1").fetchone())==home

    today=datetime.now().date().isoformat()
    test_day="2000-01-01"
    with database(path,write=True) as c:
        inserted=c.execute(
            "INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(1,?,1.5)",
            (test_day+" 00:00:00",),
        ).lastrowid
        assert c.execute("SELECT total_kwh FROM daily_energy_summary WHERE home_id=1 AND summary_date=?",(test_day,)).fetchone()[0]==1.5
        c.execute("UPDATE energy_consumption SET energy_kwh=2.5 WHERE energy_id=?",(inserted,))
        old=tuple(c.execute(
            "SELECT total_kwh,estimated_cost,plan_id FROM daily_energy_summary WHERE home_id=1 AND summary_date=?",(test_day,)
        ).fetchone())
        assert old[0]==2.5
    admin.request("/admin/pricing",method="PUT",data={"plan_name":"Invalid tariff","price_per_kwh":-1},status=400)
    admin.request("/admin/pricing",method="PUT",data={"plan_name":"Regression tariff","price_per_kwh":0.9})
    with database(path,write=True) as c:
        assert c.execute("SELECT COUNT(*) FROM pricing_plans WHERE active=1").fetchone()[0]==1
        assert old==tuple(c.execute(
            "SELECT total_kwh,estimated_cost,plan_id FROM daily_energy_summary WHERE home_id=1 AND summary_date=?",(test_day,)
        ).fetchone())
        current=c.execute("SELECT total_kwh,estimated_cost,plan_id FROM daily_energy_summary WHERE home_id=1 AND summary_date=?",(today,)).fetchone()
        assert current["estimated_cost"]==round(current["total_kwh"]*0.9,2) and current["plan_id"]!=old[2]
        c.execute("DELETE FROM energy_consumption WHERE energy_id=?",(inserted,))
        assert c.execute("SELECT 1 FROM daily_energy_summary WHERE summary_date=?",(test_day,)).fetchone() is None
        plan=c.execute("""EXPLAIN QUERY PLAN SELECT metric_value FROM device_readings
                          WHERE device_id=1 AND metric='power_w' AND recorded_at<=?
                          ORDER BY recorded_at DESC,reading_id DESC LIMIT 1""",(now(),)).fetchall()
        assert any("idx_readings_device_metric_time" in line["detail"] for line in plan)
        c.execute("INSERT INTO device_readings(device_id,recorded_at,metric,metric_value) VALUES(5,?,'temperature_c',32)",(now(),))
    admin.request("/admin/threshold",method="PUT",data={"key":"high_temperature","value":"NaN"},status=400)
    admin.request("/admin/threshold",method="PUT",data={"key":"high_temperature","value":100})
    admin.request("/admin/alerts/evaluate",method="POST")
    admin.request("/admin/threshold",method="PUT",data={"key":"high_temperature","value":31})
    assert admin.request("/admin/alerts/evaluate",method="POST")["created"]>=1
    assert admin.request("/admin/alerts/evaluate",method="POST")["created"]==0
    with database(path,write=True) as c:
        c.executemany("""INSERT INTO admin_logs(admin_id,action_type,target_table,details,created_at)
                         VALUES(3,'TEST','pagination','Page boundary',?)""",[(now(),)]*21)
    page_1=admin.request("/admin/logs")
    page_2=admin.request("/admin/logs?page=2")
    assert page_1["total"]==page_2["total"] and page_1["pages"]>=2
    assert not ({item["log_id"] for item in page_1["items"]} & {item["log_id"] for item in page_2["items"]})


def check_register(port):
    guest=Client(port)
    guest.request("/register",method="POST",data={"phone":"13800000001","display_name":"Duplicate","password":"user123"},status=409)
    guest.request("/register",method="POST",data={"phone":"13800000009","display_name":"Short","password":"123"},status=400)
    created=guest.request("/register",method="POST",data={
        "display_name":"New Resident","phone":"13800000009","email":"new@example.com","password":"user123",
    })
    assert created["phone"]=="13800000009"
    guest.login("13800000009")
    profile=guest.request("/me")
    assert profile["role"]=="RESIDENT" and profile["homes"]==[] and profile["display_name"]=="New Resident"


def check_no_home(path, alice):
    user_id=alice.request("/me")["user_id"]
    with database(path,write=True) as c:
        c.execute("DELETE FROM home_members WHERE user_id=?",(user_id,))
    assert alice.request("/me")["homes"]==[]
    alice.request("/dashboard",status=403)
    alice.request("/dashboard",home=1,status=403)


def check_bills(path,alice,bob,admin):
    current=datetime.now().date().replace(day=1)
    previous_end=current-timedelta(days=1)
    period=previous_end.replace(day=1)
    earlier=period-timedelta(days=1)
    month=period.isoformat()[:7]
    old_month=earlier.isoformat()[:7]
    with database(path,write=True) as c:
        home=c.execute("INSERT INTO homes(home_name,address) VALUES('Billing Check Home','Fixture')").lastrowid
        c.execute("INSERT INTO home_members VALUES(1,?,'OWNER')",(home,))
        room=c.execute("INSERT INTO rooms(home_id,room_name) VALUES(?,'Billing Check Room')",(home,)).lastrowid
        device=c.execute("INSERT INTO devices(room_id,type_id,device_name) VALUES(?,1,'Billing Check Device')",(room,)).lastrowid
        for effective,off,peak in ((earlier.isoformat(),0.62,0.62),(period.isoformat(),0.5,1.0),(period.replace(day=15).isoformat(),0.8,1.2)):
            tariff=c.execute("""INSERT INTO pricing_plans(plan_name,price_per_kwh,active,effective_from)
                                VALUES('Regression TOU',?,0,?)""",(off,effective)).lastrowid
            c.executemany("INSERT INTO pricing_periods VALUES(?,?,?,?,?)",
                          [(tariff,"Off-peak",0,480,off),(tariff,"Peak",480,1440,peak)])
        c.executemany("INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(?,?,?)",[
            (device,period.isoformat()+" 07:59:00",2),(device,period.isoformat()+" 08:00:00",3),
            (device,period.replace(day=15).isoformat()+" 07:00:00",4),
            (device,period.replace(day=15).isoformat()+" 08:00:00",1),
            (device,earlier.isoformat()+" 08:00:00",1),(device,current.isoformat()+" 00:00:00",1),
        ])
        daily=c.execute("SELECT estimated_cost FROM daily_energy_summary WHERE home_id=? AND summary_date=?",
                        (home,period.isoformat())).fetchone()
        assert daily[0]==4.0
    payload={"home_id":home,"bill_month":month}
    current_month=current.isoformat()[:7]
    admin.request("/admin/bills",method="POST",data={**payload,"bill_month":current_month},status=409)
    current_bill=alice.request("/bills?month="+current_month,home=home)
    assert current_bill["can_issue"] is False and current_bill["budget"]["month"]==current_month
    assert current_bill["can_set_budget"] is True
    bob.request("/bills?month="+month,home=home,status=403)
    alice.request("/admin/bills",method="POST",data=payload,status=403)
    earlier_bill=admin.request("/admin/bills",method="POST",data={**payload,"bill_month":old_month})
    preview=alice.request("/bills?month="+month,home=home)
    assert (preview["total_kwh"],preview["total_amount"],preview["status"])==(10,840,"PREVIEW")
    assert preview["budget"]["month"]==month and preview["budget"]["used_kwh"]==10
    assert preview["can_set_budget"] is False
    assert preview["previous"]["total_amount"]==earlier_bill["total_amount"]
    with database(path,write=True) as c:
        c.execute("""CREATE TRIGGER verify_bill_failure BEFORE INSERT ON bill_lines WHEN NEW.line_no=2
                     BEGIN SELECT RAISE(ABORT,'Regression billing failure'); END""")
    admin.request("/admin/bills",method="POST",data=payload,status=409)
    with database(path,write=True) as c:
        assert not c.execute("SELECT 1 FROM monthly_bills WHERE home_id=? AND bill_month=?",(home,month)).fetchone()
        c.execute("DROP TRIGGER verify_bill_failure")
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies=list(pool.map(lambda _:admin.request("/admin/bills",method="POST",data=payload,status=(200,409)),range(2)))
    assert sum(reply.get("status")=="ISSUED" for reply in replies)==1
    issued=alice.request("/bills?month="+month,home=home)
    assert len(issued["lines"])==4 and sum(line["amount"] for line in issued["lines"])==840
    with database(path,write=True) as c:
        try:
            c.execute("UPDATE bill_lines SET amount=0 WHERE bill_id=?",(issued["bill_id"],))
        except sqlite3.IntegrityError as error:
            assert "immutable" in str(error)
        else:
            raise AssertionError("Issued bill line was rewritten")
        c.execute("""UPDATE energy_consumption SET energy_kwh=20
                     WHERE device_id=? AND recorded_at=?""",(device,period.isoformat()+" 07:59:00"))
    off={"period_name":"Off-peak","start":"00:00","end":"08:00","price_per_kwh":0.6}
    peak={"period_name":"Peak","start":"08:00","end":"24:00","price_per_kwh":1.5}
    admin.request("/admin/pricing",method="PUT",data={"periods":[off,{**peak,"start":"07:59"}]},status=400)
    admin.request("/admin/pricing",method="PUT",data={"periods":[off,{**peak,"start":"08:01"}]},status=400)
    admin.request("/admin/pricing",method="PUT",data={"plan_name":"New time-of-use tariff","periods":[off,peak]})
    again=alice.request("/bills?month="+month,home=home)
    assert {key:again[key] for key in again if key!="budget"}=={key:issued[key] for key in issued if key!="budget"}
    assert again["budget"]["month"]==month and again["budget"]["used_kwh"]==28
    with database(path) as c:
        assert c.execute("SELECT COUNT(*) FROM pricing_plans WHERE active=1").fetchone()[0]==1


def check_budget_and_manual_runs(path,alice,bob,admin):
    with database(path,write=True) as c:
        home=c.execute("INSERT INTO homes(home_name,address) VALUES('Budget Check Home','Fixture')").lastrowid
        c.executemany("INSERT INTO home_members VALUES(?, ?, ?)",[(1,home,"OWNER"),(2,home,"MEMBER")])
        room=c.execute("INSERT INTO rooms(home_id,room_name) VALUES(?,'Budget Check Room')",(home,)).lastrowid
        device=c.execute("INSERT INTO devices(room_id,type_id,device_name,power_state) VALUES(?,1,'Budget Light','OFF')",(room,)).lastrowid
    budget={"limit_kwh":10,"warn_ratio":0.5}
    bob.request("/budget",method="PUT",data=budget,home=home,status=403)
    alice.request("/budget",method="PUT",data={**budget,"warn_ratio":1.1},home=home,status=400)
    result=alice.request("/budget",method="PUT",data=budget,home=home)
    assert result["used_kwh"]==0 and result["alert"] is None
    with database(path,write=True) as c:
        c.execute("INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(?,?,4)",(device,now()))
    assert bob.request("/budget",home=home)["alert"] is None
    with database(path,write=True) as c:
        c.execute("INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(?,?,1)",(device,now()))
    current=bob.request("/budget",home=home)
    assert current["used_kwh"]==5 and current["alert"]["status"]=="OPEN"
    alert=current["alert"]["alert_id"]
    assert any(entry["alert_id"]==alert and entry["device_name"]=="Budget Check Home"
               for entry in bob.request("/alerts?status=OPEN",home=home)["items"])
    assert any(entry["alert_id"]==alert for entry in alice.request("/dashboard",home=home)["todos"])
    bob.request(f"/alert/{alert}",method="PUT",home=2,status=403)
    bob.request(f"/alert/{alert}",method="PUT",home=home)
    alice.request("/budget",method="PUT",data=budget,home=home)
    with database(path,write=True) as c:
        c.execute("INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(?,?,1)",(device,now()))
        assert c.execute("SELECT COUNT(*) FROM alerts WHERE home_id=?",(home,)).fetchone()[0]==1
    assert bob.request("/budget",home=home)["alert"]=={"alert_id":alert,"status":"RESOLVED"}

    payload={"rule_name":"Manual fixtures","condition_description":"Manual test",
             "actions":[{"device_id":device,"action_name":"TURN_ON"},{"device_id":device,"action_name":"NOTIFY"}]}
    rule=alice.request("/rules",method="POST",data=payload,home=home)["rule_id"]
    route=f"/rule/{rule}/run"
    bob.request(route,method="POST",home=2,status=403)
    with database(path,write=True) as c:
        c.execute(f"""CREATE TRIGGER verify_rule_failure BEFORE INSERT ON alerts
                      WHEN NEW.device_id={device}
                      BEGIN SELECT RAISE(ABORT,'Regression rule action failure'); END""")
    failed=alice.request(route,method="POST",home=home)
    assert failed["result"]=="FAILED" and failed["actions"]==0
    with database(path,write=True) as c:
        assert c.execute("SELECT power_state FROM devices WHERE device_id=?",(device,)).fetchone()[0]=="OFF"
        assert c.execute("SELECT trigger_source FROM rule_runs WHERE run_id=?",(failed["run_id"],)).fetchone()[0]=="MANUAL"
        c.execute("DROP TRIGGER verify_rule_failure")
    finished=bob.request(route,method="POST",home=home)
    assert finished["result"]=="SUCCESS" and finished["actions"]==2
    assert any(entry["type_name"]=="Rule notification" for entry in bob.request("/alerts",home=home)["items"])
    admin.request(f"/admin/device/{device}",method="PUT",data={"enabled":False})
    bob.request(route,method="POST",home=home,status=409)
    with database(path) as c:
        assert c.execute("SELECT power_state FROM devices WHERE device_id=?",(device,)).fetchone()[0]=="ON"
        runs=c.execute("""SELECT result,executed_by FROM rule_runs WHERE rule_id=? ORDER BY run_id""",(rule,)).fetchall()
        assert [tuple(run) for run in runs]==[("FAILED",1),("SUCCESS",2)]


def example_queries():
    statements=[]
    statement=""
    for line in (app.ROOT/"sql"/"03_queries.sql").read_text(encoding="utf8").splitlines(keepends=True):
        statement+=line
        if sqlite3.complete_statement(statement):
            statements.append(statement)
            statement=""
    assert len(statements)==6 and not statement.strip()
    return statements


def check_v6(path,alice,admin):
    from energy import energy_report

    q1,q2,q3,q4,q5,plan=example_queries()
    stamp=now()
    with database(path,write=True) as c:
        home=c.execute("INSERT INTO homes(home_name,address) VALUES('State checks','Test')").lastrowid
        c.execute("INSERT INTO home_members VALUES(1,?,'OWNER')",(home,))
        room_a,room_b=[c.execute("INSERT INTO rooms(home_id,room_name) VALUES(?,?)",(home,n)).lastrowid
                       for n in ("Original room","New room")]
        kinds=[c.execute("INSERT INTO device_types(type_name,icon,rated_power_w) VALUES('Test lamp','bulb',?)",
                         (power,)).lastrowid for power in (12,13)]
        lamp,other=[c.execute("""INSERT INTO devices(room_id,type_id,device_name,power_state)
                                 VALUES(?,?,'Lamp','OFF')""",(room_a,kind)).lastrowid for kind in kinds]
        c.executemany("INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(?,?,?)",
                      [(lamp,stamp,2),(other,stamp,3),(lamp,"1900-01-01 00:00:00",4)])
        for date_string,value in (("1899-12-25",90),("1899-12-31",10),("1900-01-01",30)):
            c.execute("""INSERT INTO device_readings(device_id,recorded_at,metric,metric_value)
                         VALUES(?,?,'power_w',?)""",(lamp,date_string+" 00:00:00",value))
        params=dict(home_id=home,device_id=lamp,start_at="1900-01-01 00:00:00",end_at="1900-01-02",
                    start_date="1900-01-01",end_date="1900-01-01",status="OPEN")
        assert c.execute(q1,params).fetchone()["estimated_cost"] is None
        assert c.execute(q2,params).fetchone()["total_kwh"]==4
        assert c.execute(q3,params).fetchone()["moving_avg_power"]==20
        assert not c.execute(q5,params).fetchall()
        assert c.execute(plan,params).fetchall()
        c.execute("UPDATE devices SET connection_status='OFFLINE' WHERE device_id=?",(other,))
    missing=alice.request("/bills?month=1900-01",home=home)
    assert missing["missing_dates"]==["1900-01-01"] and missing["total_amount"] is None
    assert missing["total_kwh"]==4 and not missing["can_issue"]
    error=admin.request("/admin/bills",method="POST",data={"home_id":home,"bill_month":"1900-01"},status=409)
    assert "1900-01-01" in error["error"]
    # A second day with a valid rate must not conceal the unpriced first day.
    with database(path,write=True) as c:
        tariff=c.execute("""INSERT INTO pricing_plans(plan_name,price_per_kwh,active,effective_from)
                            VALUES('Boundary fixture',1,0,'1900-01-02')""").lastrowid
        c.execute("INSERT INTO pricing_periods VALUES(?,'All day',0,1440,1)",(tariff,))
        c.execute("INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(?,'1900-01-02 00:00:00',2)",(lamp,))
    partial=alice.request("/bills?month=1900-01",home=home)
    assert partial["total_kwh"]==6 and partial["total_amount"] is None and not partial["can_issue"]
    assert partial["missing_dates"]==["1900-01-01"] and partial["lines"][0]["amount"]==200
    before=alice.request("/dashboard",home=home)
    assert before["online"]==1
    assert alice.request("/energy?period=day",home=home)["mix"]==[{"type_name":"Test lamp","kwh":5.0}]
    types=alice.request("/devices",home=home)["filters"]["types"]
    assert [t["rated_power_w"] for t in types if t["type_name"]=="Test lamp"]==[12,13]
    actions=[{"device_id":device,"target_status":"ON"} for device in (lamp,other)]
    # Offline devices may belong to a scene; execution must reject the whole command.
    scene=alice.request("/scenes",method="POST",data={"scene_name":"Offline test","actions":actions},home=home)
    alice.request("/scene/"+str(scene["scene_id"])+"/run",method="POST",home=home,status=409)
    alice.request("/device/"+str(other),method="PUT",data={"power_state":"ON"},home=home,status=409)
    rule=alice.request("/rules",method="POST",home=home,data={"rule_name":"Offline test","condition_description":"Manual",
                       "actions":[{"device_id":d,"action_name":"TURN_ON"} for d in (lamp,other)]})
    alice.request("/rule/"+str(rule["rule_id"])+"/run",method="POST",home=home,status=409)
    with database(path) as c:
        assert [tuple(r) for r in c.execute("SELECT connection_status,power_state FROM devices WHERE device_id IN (?,?) ORDER BY device_id",
                                             (lamp,other))]==[("ONLINE","OFF"),("OFFLINE","OFF")]
    admin.request("/admin/device/"+str(lamp),method="PUT",data={"room_id":room_b,"type_id":1})
    admin.request("/admin/device-type/"+str(kinds[0]),method="PUT",data={"type_name":"Renamed","rated_power_w":99})
    assert alice.request("/dashboard",home=home)["rooms"]==before["rooms"]
    assert alice.request("/energy?period=day",home=home)["mix"]==[{"type_name":"Test lamp","kwh":5.0}]
    with database(path,write=True) as c:
        assert tuple(c.execute("""SELECT x.room_id,x.type_name,x.rated_power_w FROM energy_sample_context x
                                  JOIN energy_consumption e USING(energy_id) WHERE e.device_id=? LIMIT 1""",(lamp,)).fetchone())==(room_a,"Test lamp",12)
        c.execute("INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(?,?,1)",(lamp,stamp))
        assert energy_report(c,home,"day",datetime.now().date())["mix"][0]["kwh"]==5
    alice.request("/budget",method="PUT",home=home,data={"limit_kwh":1,"warn_ratio":0.5})
    with database(path,write=True) as c:
        c.execute("""INSERT INTO alerts(device_id,alert_type_id,severity,message,created_at)
                     VALUES(?,1,'HIGH','Context test',?)""",(lamp,stamp))
        sql_ids={r["alert_id"] for r in c.execute(q4,{"home_id":home,"status":"OPEN"})}
    api_ids={r["alert_id"] for r in alice.request("/alerts?status=OPEN",home=home)["items"]}
    assert len(sql_ids)==2 and sql_ids==api_ids


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database",type=Path,default=app.DB)
    source=parser.parse_args().database.resolve()
    initial_hash=hashlib.sha256(source.read_bytes()).digest()
    original=app.DB
    with TemporaryDirectory(prefix="smart-home-regression-") as folder:
        copy = Path(folder) / "regression.db"
        with (
            closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as reader,
            closing(sqlite3.connect(copy)) as destination,
        ):
            reader.backup(destination)
        migrate(copy)
        app.DB = copy
        try:
            with app.ThreadingHTTPServer(("127.0.0.1",0),QuietApp) as server:
                thread = Thread(target=server.serve_forever)
                thread.start()
                try:
                    alice,bob,admin = [Client(server.server_port) for _ in range(3)]
                    alice.login("13800000001")
                    bob.login("13800000002")
                    admin.login("admin",admin=True)
                    check_access(alice,bob,admin)
                    check_writes(copy,alice,bob,admin)
                    check_sessions(alice,bob,admin)
                    check_energy_and_devices(copy,bob,admin)
                    check_automation(copy,alice,admin)
                    check_maintenance_and_billing(copy,admin)
                    check_bills(copy,alice,bob,admin)
                    check_budget_and_manual_runs(copy,alice,bob,admin)
                    check_register(server.server_port)
                    check_v6(copy,alice,admin)
                    check_no_home(copy,alice)
                finally:
                    server.shutdown()
                    thread.join()
            with database(copy) as c:
                assert c.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        finally:
            app.DB = original
    assert hashlib.sha256(source.read_bytes()).digest()==initial_hash
    print("HTTP and SQLite regression checks passed on a disposable database backup.")


if __name__ == "__main__":
    main()
