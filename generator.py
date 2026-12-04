"""Seed master data and generate deterministic hourly smart-home facts."""
from __future__ import annotations
import hashlib, math, random, sqlite3
from datetime import datetime, timedelta

def digest(value: str) -> str: return hashlib.sha256(value.encode()).hexdigest()

def seed(conn: sqlite3.Connection, days: int=90) -> None:
    users=[('13800000001',digest('user123'),'Alice Chen','alice@example.com','RESIDENT','ACTIVE'),('13800000002',digest('user123'),'Bob Lin','bob@example.com','RESIDENT','ACTIVE'),('admin',digest('admin123'),'Platform Admin','admin@example.com','ADMIN','ACTIVE')]
    conn.executemany('INSERT INTO users(phone,password_hash,display_name,email,role,status) VALUES(?,?,?,?,?,?)',users)
    conn.executemany('INSERT INTO homes(home_name,address) VALUES(?,?)',[('Alice Home','1 Harbour Road'),('Bob Home','2 Garden Street')])
    conn.executemany('INSERT INTO home_members VALUES(?,?,?)',[(1,1,'OWNER'),(2,1,'MEMBER'),(2,2,'OWNER')])
    conn.executemany('INSERT INTO rooms(home_id,floor_no,room_name) VALUES(?,?,?)',[(1,1,'Living Room'),(1,1,'Bedroom'),(1,1,'Kitchen'),(2,1,'Living Room'),(2,1,'Study')])
    types=[('Air Conditioner','snow',1200),('Light','bulb',12),('Smart Plug','plug',180),('Temperature Sensor','thermometer',1),('Water Heater','heater',1500),('Door Lock','lock',2),('Light','bulb',13)]
    conn.executemany('INSERT INTO device_types(type_name,icon,rated_power_w) VALUES(?,?,?)',types)
    devices=[(1,1,'Living Room AC','ON'),(1,2,'Living Room Light','ON'),(2,7,'Bedroom Light','OFF'),(3,3,'Kitchen Plug','ON'),(1,4,'Living Room Sensor','ONLINE'),(3,5,'Kitchen Water Heater','OFF'),(4,1,'Bob Living Room AC','ON'),(4,2,'Bob Living Room Light','ON'),(5,4,'Study Sensor','ONLINE'),(5,3,'Study Plug','OFF'),(2,6,'Bedroom Door Lock','OFFLINE')]
    conn.executemany('INSERT INTO devices(room_id,type_id,device_name,status) VALUES(?,?,?,?)',devices)
    first_day=(datetime.now()-timedelta(days=days)).date().isoformat()
    conn.execute('INSERT INTO pricing_plans(plan_name,price_per_kwh,active,effective_from) VALUES(?,?,?,?)',('Standard residential tariff',0.62,1,first_day))
    conn.executemany('INSERT INTO notification_preferences(user_id,energy_alert,device_off_alert,weekly_report,comfort_temperature) VALUES(?,?,?,?,?)',[(1,1,1,1,28),(2,1,1,0,27),(3,0,0,0,28)])
    conn.executemany('INSERT INTO alert_types(type_code,type_name,default_severity) VALUES(?,?,?)',[('HIGH_TEMP','High temperature','HIGH'),('HIGH_ENERGY','High energy use','MEDIUM'),('OFFLINE','Device offline','HIGH')])
    conn.executemany('INSERT INTO scenes(home_id,scene_name,icon,published,created_by) VALUES(?,?,?,?,?)',[(1,'Leave Home','home',1,1),(1,'Movie Time','movie',1,1),(1,'Night Mode','moon',1,1),(1,'Energy Saving','leaf',1,1),(2,'Study Mode','book',1,2),(1,'Welcome Home','sun',1,1)])
    conn.executemany('INSERT INTO scene_actions VALUES(?,?,?,?)',[(1,1,2,'OFF'),(1,2,4,'OFF'),(2,1,1,'OFF'),(2,2,2,'ON'),(3,1,3,'OFF'),(4,1,1,'OFF'),(4,2,6,'OFF'),(5,1,10,'ON'),(6,1,2,'ON')])
    conn.executemany('INSERT INTO automation_rules(home_id,parent_rule_id,rule_name,condition_description,enabled) VALUES(?,?,?,?,?)',[(1,None,'High temperature cooling','Temperature exceeds 30 C',1),(1,None,'Away mode','Owner activates away mode',1),(1,2,'Away security follow-up','Runs after Away mode',1),(2,None,'Night light off','Time is after 23:00',1)])
    conn.executemany('INSERT INTO rule_actions VALUES(?,?,?,?)',[(1,1,1,'TURN_ON'),(2,1,2,'TURN_OFF'),(2,2,4,'TURN_OFF'),(3,1,11,'NOTIFY'),(4,1,8,'TURN_OFF')])
    conn.executemany('INSERT INTO threshold_configs(threshold_key,threshold_value,unit,updated_at,updated_by) VALUES(?,?,?,?,?)',[('high_temperature',31,'C',datetime.now().isoformat(' '),3),('daily_energy',20,'kWh',datetime.now().isoformat(' '),3),('offline_hours',2,'hours',datetime.now().isoformat(' '),3)])
    conn.executemany('INSERT INTO system_settings(setting_key,setting_value,updated_at,updated_by) VALUES(?,?,?,?)',[('site_name','Smart Home Energy Platform',datetime.now().isoformat(' '),3),('maintenance_mode','false',datetime.now().isoformat(' '),3)])
    generate_facts(conn,days)

def generate_facts(conn: sqlite3.Connection,days:int) -> None:
    random.seed(5003); end=datetime.now().replace(minute=0,second=0,microsecond=0); start=end-timedelta(days=days)+timedelta(hours=1)
    rows=conn.execute('SELECT d.device_id,dt.type_name,dt.rated_power_w,r.home_id FROM devices d JOIN device_types dt USING(type_id) JOIN rooms r USING(room_id)').fetchall()
    high_temperature=conn.execute("SELECT threshold_value FROM threshold_configs WHERE threshold_key='high_temperature'").fetchone()[0]
    readings=[]; energy=[]; alerts=[]; daily={}
    t=start
    while t<=end:
        temp=26+5*math.sin((t.hour-14)*math.pi/12)
        for did,typ,rated,home in rows:
            stamp=t.strftime('%Y-%m-%d %H:%M:%S')
            if typ=='Temperature Sensor':
                value=round(temp+random.uniform(-1,1),2); readings.append((did,stamp,'temperature_c',value))
                if value>high_temperature: alerts.append((did,1,'HIGH','OPEN','Temperature exceeds safe threshold',stamp,None,None))
            elif typ in {'Air Conditioner','Light','Smart Plug','Water Heater'}:
                factor=.30 if t.hour<17 else .78
                if typ=='Air Conditioner': factor=.82 if temp>28 else .22
                if typ=='Water Heater': factor=.62 if t.hour in (6,7,20,21) else .08
                value=round(rated*factor*random.uniform(.82,1.12),2); kwh=round(value/1000,4)
                readings.append((did,stamp,'power_w',value)); energy.append((did,stamp,kwh)); daily[(home,stamp[:10])]=daily.get((home,stamp[:10]),0)+kwh
                if value>rated*.96 and random.random()<.018: alerts.append((did,2,'MEDIUM','OPEN','Unusually high power usage',stamp,None,None))
        t+=timedelta(hours=1)
    conn.executemany('INSERT INTO device_readings(device_id,recorded_at,metric,metric_value) VALUES(?,?,?,?)',readings)
    conn.executemany('INSERT INTO energy_consumption(device_id,recorded_at,energy_kwh) VALUES(?,?,?)',energy)
    conn.executemany('INSERT INTO alerts(device_id,alert_type_id,severity,status,message,created_at,resolved_at,resolved_by) VALUES(?,?,?,?,?,?,?,?)',alerts)
    conn.executemany('INSERT INTO daily_energy_summary(home_id,summary_date,total_kwh,estimated_cost) VALUES(?,?,?,?)',[(h,d,round(v,3),round(v*.62,2)) for (h,d),v in daily.items()])
    runs=[(rule,(start+timedelta(days=i,hours=18)).strftime('%Y-%m-%d %H:%M:%S'),'SUCCESS') for rule in range(1,5) for i in range(0,days,3)]
    conn.executemany('INSERT INTO rule_runs(rule_id,triggered_at,result) VALUES(?,?,?)',runs)
