from __future__ import annotations
import argparse, hashlib, json, secrets, sqlite3
from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from automation import remove_rule, remove_scene, run_rule, save_rule, save_scene, scene_and_rule_list
from billing import bill_view, issue_bill, publish_tariff, with_periods
from budgets import SCOPED_ALERTS, budget_view, save_budget
from database import RequestError, database, execute_scene, integer, now, page_window, rows, text
from energy import LATEST_READING, METRICS, energy_report
from operations import evaluate_alerts, numeric, set_threshold
from schema import migrate, refresh_summary_from


ROOT=Path(__file__).resolve().parent
DB=ROOT/'data'/'smart_home.db'


def device_type_taken(connection, name, power, ident=None):
 row=connection.execute('SELECT type_id FROM device_types WHERE type_name=? AND rated_power_w=?',(name,power)).fetchone()
 return row is not None and row['type_id']!=ident


class App(SimpleHTTPRequestHandler):
 def __init__(self,*args,**kwargs):
  super().__init__(*args,directory=str(ROOT/'static'),**kwargs)

 def json(self,data,status=200):
  payload=json.dumps(data,ensure_ascii=False).encode()
  self.send_response(status)
  self.send_header('Content-Type','application/json; charset=utf-8')
  self.send_header('Cache-Control','no-store')
  self.send_header('Content-Length',str(len(payload)))
  self.end_headers()
  self.wfile.write(payload)

 def body(self):
  size=int(self.headers.get('Content-Length','0'))
  if size<0:
   raise RequestError('Invalid request length')
  data=json.loads(self.rfile.read(size) or b'{}')
  if not isinstance(data,dict):
   raise RequestError('Expected a JSON object')
  return data

 def token(self):
  return self.headers.get('Authorization','').removeprefix('Bearer ').strip()

 def user(self,c,role=None):
  user=c.execute("""SELECT u.* FROM sessions s JOIN users u USING(user_id)
                    WHERE s.session_token=? AND s.expires_at>? AND u.status='ACTIVE'""",
                 (self.token(),now())).fetchone()
  if user is None:
   raise RequestError('Sign in to continue',401)
  if role and user['role']!=role:
   raise RequestError('This account role does not have access',403)
  return user

 def do_GET(self):
  url=urlparse(self.path)
  if url.path in ('/','/admin'):
   self.path='/index.html'
   return super().do_GET()
  if not url.path.startswith('/api/'):
   return super().do_GET()
  try:
   with database(DB) as c:
    result=self.read(c,url.path,parse_qs(url.query))
   self.json(result)
  except RequestError as error:
   self.json({'error':str(error)},error.status)
  except sqlite3.Error as error:
   self.json({'error':str(error)},500)

 def read(self,c,path,q):
  if path=='/api/health':
   return {'status':'ok','database':'SQLite'}
  if path=='/api/site':
   return self.site(c)
  if path=='/api/me':
   user=self.user(c)
   profile={key:user[key] for key in ('user_id','display_name','phone','email','role')}
   profile['homes']=self.homes(c,user) if user['role']=='RESIDENT' else []
   return profile
  if path.startswith('/api/admin/'):
   self.user(c,'ADMIN')
   if path=='/api/admin/dashboard': return self.admin_dashboard(c)
   if path=='/api/admin/users': return self.admin_users(c)
   if path=='/api/admin/devices': return self.admin_devices(c,q)
   if path=='/api/admin/config': return self.admin_config(c)
   if path=='/api/admin/scenes': return self.admin_scenes(c)
   if path=='/api/admin/logs': return self.admin_logs(c,q)
   if path=='/api/admin/billing-homes':
    return rows(c,'SELECT home_id,home_name FROM homes ORDER BY home_name,home_id')
   if path=='/api/admin/bills':
    h=self.billing_home(c,q.get('home',[''])[0])
    return bill_view(c,h,q.get('month',[datetime.now().strftime('%Y-%m')])[0])
  else:
   user=self.user(c,'RESIDENT')
   home=self.home(c,user)
   h=home['home_id']
   if path=='/api/dashboard': return self.dashboard(c,h)
   if path=='/api/devices': return self.devices(c,h,q)
   if path=='/api/energy': return self.energy(c,h,q)
   if path=='/api/bills':
    result=bill_view(c,h,q.get('month',[datetime.now().strftime('%Y-%m')])[0])
    selected=result['bill_month']
    return {**result,'budget':budget_view(c,h,selected),
            'can_set_budget':home['member_role']=='OWNER' and selected==datetime.now().strftime('%Y-%m')}
   if path=='/api/budget': return budget_view(c,h)
   if path=='/api/scenes': return scene_and_rule_list(c,h)
   if path=='/api/alerts': return self.alerts(c,h,q)
   if path=='/api/settings': return self.settings(c,home,user)
   if path=='/api/settings/member-lookup':
    if home['member_role']!='OWNER':
     raise RequestError('Only a home owner can add members',403)
    return self.member_lookup(c,h,q.get('phone',[''])[0])
  raise RequestError('Not found',404)

 def do_POST(self): self.write('POST')
 def do_PUT(self): self.write('PUT')
 def do_DELETE(self): self.write('DELETE')

 def write(self,method):
  try:
   data=self.body()
   with database(DB,write=True) as c:
    result=self.dispatch_write(c,urlparse(self.path).path,method,data)
   self.json(result)
  except RequestError as error:
   self.json({'error':str(error)},error.status)
  except sqlite3.IntegrityError as error:
   if str(error)=='FOREIGN KEY constraint failed':
    if self.command=='DELETE' and urlparse(self.path).path.startswith('/api/admin/device/'):
     message='This device is referenced by an alert, scene, or rule. Disable it to retain history.'
    else:
     message='The record is still referenced or the selected related record no longer exists.'
   else:
    message=str(error)
   self.json({'error':message},409)
  except (ValueError,TypeError,KeyError,OverflowError) as error:
   self.json({'error':str(error)},400)
  except sqlite3.OperationalError as error:
   status=503 if 'locked' in str(error) else 500
   self.json({'error':str(error)},status)
  except sqlite3.Error as error:
   self.json({'error':str(error)},500)

 def dispatch_write(self,c,path,method,d):
  if (path,method)==('/api/login','POST'):
   return self.login(c,d)
  if (path,method)==('/api/register','POST'):
   return self.register(c,d)
  if (path,method)==('/api/logout','POST'):
   c.execute('DELETE FROM sessions WHERE session_token=?',(self.token(),))
   return {'ok':True}
  if path.startswith('/api/admin/'):
   return self.admin_write(c,path,method,d,self.user(c,'ADMIN'))

  user=self.user(c,'RESIDENT')
  home=self.home(c,user)
  h=home['home_id']
  if self.site(c)['maintenance_mode']:
   raise RequestError('Maintenance mode is active. You can view data, and changes are paused.',503)
  if (path,method)==('/api/scenes','POST'):
   return save_scene(c,h,user['user_id'],d)
  if (path,method)==('/api/rules','POST'):
   return save_rule(c,h,d)
  if (path,method)==('/api/budget','PUT'):
   if home['member_role']!='OWNER':
    raise RequestError('Only a home owner can set its budget',403)
   return save_budget(c,h,d)
  segments=path.strip('/').split('/')
  if len(segments)==3:
   match segments[1],method:
    case 'device','PUT': return self.device_write(c,h,integer(segments[2],'Device'),d)
    case 'scene','PUT': return save_scene(c,h,user['user_id'],d,integer(segments[2],'Scene'))
    case 'scene','DELETE': return remove_scene(c,h,integer(segments[2],'Scene'))
    case 'rule','PUT': return save_rule(c,h,d,integer(segments[2],'Rule'))
    case 'rule','DELETE': return remove_rule(c,h,integer(segments[2],'Rule'))
    case 'alert','PUT': return self.alert_write(c,h,integer(segments[2],'Alert'),user)
  if len(segments)==4 and segments[3]=='run' and method=='POST':
   if segments[1]=='scene':
    return {'actions':execute_scene(c,h,integer(segments[2],'Scene'),user['user_id'])}
   if segments[1]=='rule':
    return run_rule(c,h,integer(segments[2],'Rule'),user['user_id'])
  if path=='/api/settings':
   return self.settings_write(c,home,method,d,user)
  raise RequestError('Not found',404)

 def site(self,c):
  settings=dict(c.execute("SELECT setting_key,setting_value FROM system_settings"))
  return {
   'site_name':settings.get('site_name','Smart Home Energy Platform'),
   'maintenance_mode':settings.get('maintenance_mode','false')=='true',
  }

 def homes(self,c,user):
  return rows(c, """SELECT h.home_id,h.home_name,h.address,hm.member_role
                   FROM home_members hm JOIN homes h USING(home_id)
                   WHERE hm.user_id=? ORDER BY hm.member_role='OWNER' DESC,h.home_id""",
              (user['user_id'],))

 def home(self,c,user):
  selected=self.headers.get('X-Home-Id')
  homes=self.homes(c,user)
  if selected is not None:
   ident=integer(selected,'Home')
   homes=[home for home in homes if home['home_id']==ident]
  if not homes:
   raise RequestError('You do not have access to the selected home',403)
  return homes[0]

 def billing_home(self,c,value):
  home=integer(value,'Home')
  if c.execute('SELECT 1 FROM homes WHERE home_id=?',(home,)).fetchone() is None:
   raise RequestError('Home not found',404)
  return home

 def login(self,c,d):
  account=text(d.get('account'),'Account')
  password=d.get('password')
  if not isinstance(password,str):
   raise RequestError('Invalid account or password',401)
  password_hash=hashlib.sha256(password.encode()).hexdigest()
  user=c.execute("SELECT * FROM users WHERE phone=? AND password_hash=? AND status='ACTIVE'",
                 (account,password_hash)).fetchone()
  if user is None:
   raise RequestError('Invalid account or password',401)
  if user['role']!=('ADMIN' if d.get('admin') else 'RESIDENT'):
   raise RequestError('Use the sign-in page for this account role',403)
  current=now()
  expires=(datetime.fromisoformat(current)+timedelta(hours=8)).isoformat(' ')
  token=secrets.token_urlsafe(24)
  c.execute('DELETE FROM sessions WHERE expires_at<=?',(current,))
  c.execute('INSERT INTO sessions VALUES(?,?,?,?)',(token,user['user_id'],current,expires))
  return {'token':token,'role':user['role'],'name':user['display_name']}

 def register(self,c,d):
  name=text(d.get('display_name'),'Display name')
  phone=d.get('phone')
  if not isinstance(phone,str) or not phone.strip().isdigit() or len(phone.strip())!=11:
   raise RequestError('Enter an 11-digit phone number')
  phone=phone.strip()
  email=d.get('email') or ''
  if not isinstance(email,str):
   raise RequestError('Enter a valid email address')
  email=email.strip()
  if email and (len(email)>254 or '@' not in email):
   raise RequestError('Enter a valid email address')
  password=d.get('password')
  if not isinstance(password,str) or not 6<=len(password)<=72:
   raise RequestError('Password must contain 6 to 72 characters')
  if c.execute('SELECT 1 FROM users WHERE phone=?',(phone,)).fetchone():
   raise RequestError('This phone is already registered',409)
  user_id=c.execute("""INSERT INTO users(phone,password_hash,display_name,email,role,status)
                       VALUES(?,?,?,?,'RESIDENT','ACTIVE')""",
                    (phone,hashlib.sha256(password.encode()).hexdigest(),name,email or None)).lastrowid
  c.execute("""INSERT INTO notification_preferences(user_id,energy_alert,device_off_alert,weekly_report,comfort_temperature)
               VALUES(?,1,1,1,28)""",(user_id,))
  return {'ok':True,'phone':phone,'display_name':name}

 def dashboard(self,c,h):
  today=datetime.now().date()
  report=energy_report(c,h,'day',today)
  active=c.execute("""SELECT COUNT(*) total,COUNT(CASE WHEN d.connection_status='ONLINE' AND d.enabled=1 THEN 1 END) online
                       FROM devices d JOIN rooms r USING(room_id) WHERE r.home_id=?""",(h,)).fetchone()
  power=rows(c,f"""SELECT d.device_id,d.device_name,d.connection_status,d.power_state,x.metric_value power_w,x.recorded_at
                   FROM devices d JOIN rooms r USING(room_id)
                   CROSS JOIN (SELECT 'power_w' metric) m
                   JOIN device_readings x ON x.reading_id=({LATEST_READING})
                   WHERE r.home_id=? AND d.enabled=1 ORDER BY x.metric_value DESC,d.device_id""",(now(),h))
  month_cost=c.execute("""SELECT CASE WHEN COUNT(*)=COUNT(estimated_cost) THEN COALESCE(SUM(estimated_cost),0) END FROM daily_energy_summary
                         WHERE home_id=? AND summary_date BETWEEN ? AND ?""",
                       (h,today.replace(day=1).isoformat(),today.isoformat())).fetchone()[0]
  rooms=rows(c,"""SELECT r.room_name,ROUND(SUM(e.energy_kwh),4) kwh
                  FROM energy_consumption e JOIN energy_sample_context x USING(energy_id) JOIN rooms r ON r.room_id=x.room_id
                  WHERE r.home_id=? AND e.recorded_at>=? AND e.recorded_at<?
                  GROUP BY r.room_id ORDER BY kwh DESC,r.room_id""",(h,report['start_at'],report['end_at']))
  alerts=rows(c,f"""SELECT a.alert_id,a.severity,a.message,a.device_name,a.created_at
                    FROM ({SCOPED_ALERTS}) a WHERE a.status='OPEN'
                    ORDER BY a.created_at DESC,a.alert_id DESC LIMIT 5""",(h,h))
  return {
   'today_kwh':report['total'],'trend':report['trend'],'rooms':rooms,'todos':alerts,
   'current_power_w':round(sum(item['power_w'] for item in power),2) if power else None,
   'power_sample_at':max((item['recorded_at'] for item in power),default=None),
   'common':power[:3],'online':active['online'],'devices':active['total'],'month_cost':round(month_cost,2) if month_cost is not None else None,
   'budget':budget_view(c,h),
  }

 def devices(self,c,h,q):
  sql=f"""WITH metrics(metric) AS (VALUES (?),(?),(?),(?))
          SELECT d.device_id,d.device_name,d.connection_status,d.power_state,d.enabled,r.room_name,dt.type_name,dt.rated_power_w,
                 x.metric,x.metric_value,x.recorded_at
          FROM devices d JOIN rooms r USING(room_id) JOIN device_types dt USING(type_id)
          CROSS JOIN metrics m LEFT JOIN device_readings x ON x.reading_id=({LATEST_READING})
          WHERE r.home_id=?"""
  params=[*METRICS,now(),h]
  for key,column in (('room','r.room_id'),('type','d.type_id')):
   if q.get(key):
    sql+=f' AND {column}=?'
    params.append(integer(q[key][0],key.capitalize()))
  if q.get('search'):
   sql+=' AND d.device_name LIKE ?'
   params.append('%'+q['search'][0]+'%')
  devices={}
  for row in c.execute(sql+' ORDER BY r.room_name,d.device_name,d.device_id',params):
   device=devices.setdefault(row['device_id'],{
    **{key:row[key] for key in ('device_id','device_name','connection_status','power_state','enabled','room_name','type_name','rated_power_w')},
    'readings':[],
   })
   if row['metric']:
    device['readings'].append({key:row[key] for key in ('metric','metric_value','recorded_at')})
  return {'items':list(devices.values()),'filters':{
   'rooms':rows(c,'SELECT room_id,room_name FROM rooms WHERE home_id=? ORDER BY room_name,room_id',(h,)),
   'types':rows(c,'SELECT type_id,type_name,rated_power_w FROM device_types ORDER BY type_name,rated_power_w,type_id'),
  }}

 def energy(self,c,h,q):
  return energy_report(c,h,q.get('period',['day'])[0],datetime.now().date())

 def alerts(self,c,h,q):
  status=q.get('status',['ALL'])[0]
  if status not in {'ALL','OPEN','RESOLVED'}:
   raise RequestError('Unknown alert status')
  source=f"FROM ({SCOPED_ALERTS}) a JOIN alert_types at USING(alert_type_id) WHERE 1=1"
  filtered=source if status=='ALL' else source+' AND a.status=?'
  params=(h,h) if status=='ALL' else (h,h,status)
  page,window=page_window(c,'SELECT COUNT(*) '+filtered,params,q)
  items=rows(c, """SELECT a.alert_id,a.severity,a.status,a.message,a.created_at,a.device_name,at.type_name """
             +filtered+' ORDER BY a.created_at DESC,a.alert_id DESC LIMIT ? OFFSET ?',(*params,*window))
  counts=rows(c,'SELECT a.status,COUNT(*) count '+source+' GROUP BY a.status',(h,h))
  high=c.execute("SELECT COUNT(*) "+source+" AND a.severity='HIGH'",(h,h)).fetchone()[0]
  return {'items':items,'counts':counts,'high':high,**page}

 def settings(self,c,home,user):
  h=home['home_id']
  preference=c.execute('SELECT * FROM notification_preferences WHERE user_id=?',(user['user_id'],)).fetchone()
  tariff=with_periods(c,rows(c,'SELECT * FROM pricing_plans WHERE active=1'))
  return {
   'profile':{key:user[key] for key in ('display_name','phone','email')},
   'home':home,
   'members':rows(c, """SELECT u.user_id,u.display_name,u.phone,hm.member_role
                       FROM home_members hm JOIN users u USING(user_id) WHERE hm.home_id=?
                       ORDER BY hm.member_role='OWNER' DESC,u.display_name""",(h,)),
   'rooms':rows(c,'SELECT * FROM rooms WHERE home_id=? ORDER BY floor_no,room_name',(h,)),
   'preference':dict(preference) if preference else {},
   'price':tariff[0] if tariff else None,
  }

 def member_lookup(self,c,h,phone):
  match=c.execute("""SELECT u.user_id,u.phone,u.display_name,u.status,hm.member_role
                     FROM users u LEFT JOIN home_members hm ON hm.user_id=u.user_id AND hm.home_id=?
                     WHERE u.phone=? AND u.role='RESIDENT'""",(h,text(phone,'Resident phone'))).fetchone()
  if match is None:
   return {'status':'not_found'}
  if match['status']!='ACTIVE':
   return {'status':'disabled'}
  if match['member_role']:
   return {'status':'member'}
  return {'status':'available','member':{key:match[key] for key in ('user_id','phone','display_name')}}

 def device_write(self,c,h,device_id,d):
  device=c.execute("""SELECT d.connection_status,d.power_state,d.enabled,d.device_name
                      FROM devices d JOIN rooms r USING(room_id) WHERE d.device_id=? AND r.home_id=?""",
                   (device_id,h)).fetchone()
  if device is None:
   raise RequestError('Device is outside the selected home',403)
  if not device['enabled']:
   raise RequestError('This device is disabled',409)
  if 'connection_status' in d:
   raise RequestError('Connectivity is reported by the device',403)
  power=device['power_state']
  if 'power_state' in d or 'status' in d:
   power=d.get('power_state',d.get('status'))
   if power not in {'ON','OFF'}:
    raise RequestError('Power state must be ON or OFF')
   if device['connection_status']=='OFFLINE':
    raise RequestError('This device is offline',409)
  name=text(d['device_name'],'Device name') if 'device_name' in d else device['device_name']
  c.execute('UPDATE devices SET device_name=?,power_state=? WHERE device_id=?',(name,power,device_id))
  return {'ok':True}

 def alert_write(self,c,h,alert_id,user):
  alert=c.execute("""SELECT a.status FROM alerts a LEFT JOIN devices d USING(device_id)
                    LEFT JOIN rooms r USING(room_id)
                    WHERE a.alert_id=? AND COALESCE(a.home_id,r.home_id)=?""",(alert_id,h)).fetchone()
  if alert is None:
   raise RequestError('Alert is outside the selected home',403)
  if alert['status']=='OPEN':
   c.execute("UPDATE alerts SET status='RESOLVED',resolved_at=?,resolved_by=? WHERE alert_id=?",
             (now(),user['user_id'],alert_id))
  return {'ok':True}

 def settings_write(self,c,home,method,d,user):
  h=home['home_id']
  if {'room','remove_room','add_member','remove_member'} & d.keys() and home['member_role']!='OWNER':
   raise RequestError('Only a home owner can manage its members and rooms',403)
  if method=='PUT' and 'profile' in d:
   profile=d['profile']
   if not isinstance(profile,dict):
    raise RequestError('Expected profile fields')
   name=text(profile.get('display_name',user['display_name']),'Display name')
   email=profile.get('email',user['email'])
   if email is not None and (not isinstance(email,str) or len(email)>254 or (email and '@' not in email)):
    raise RequestError('Enter a valid email address')
   c.execute('UPDATE users SET display_name=?,email=? WHERE user_id=?',(name,email or None,user['user_id']))
  elif method=='PUT' and 'preference' in d:
   preference=d['preference']
   if not isinstance(preference,dict):
    raise RequestError('Expected notification preference fields')
   keys=('energy_alert','device_off_alert','weekly_report')
   if any(not isinstance(preference.get(key),bool) for key in keys):
    raise RequestError('Notification switches must be true or false')
   temperature=numeric(preference.get('comfort_temperature',28),'Comfort temperature (°C)',5,40)
   c.execute("""INSERT INTO notification_preferences(user_id,energy_alert,device_off_alert,weekly_report,comfort_temperature)
                VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET energy_alert=excluded.energy_alert,
                device_off_alert=excluded.device_off_alert,weekly_report=excluded.weekly_report,
                comfort_temperature=excluded.comfort_temperature""",
             (user['user_id'],*(preference[key] for key in keys),temperature))
  elif method in ('POST','PUT') and 'room' in d:
   room=d['room']
   if not isinstance(room,dict):
    raise RequestError('Expected room fields')
   name=text(room.get('room_name'),'Room name')
   floor=integer(room.get('floor_no',1),'Floor',minimum=-2**63)
   if method=='POST':
    c.execute('INSERT INTO rooms(home_id,floor_no,room_name) VALUES(?,?,?)',(h,floor,name))
   elif not c.execute('UPDATE rooms SET floor_no=?,room_name=? WHERE home_id=? AND room_id=?',
                      (floor,name,h,integer(room.get('room_id'),'Room'))).rowcount:
    raise RequestError('Room is outside the selected home',403)
  elif method=='DELETE' and 'remove_room' in d:
   room_id=integer(d['remove_room'],'Room')
   if not c.execute('SELECT 1 FROM rooms WHERE room_id=? AND home_id=?',(room_id,h)).fetchone():
    raise RequestError('Room is outside the selected home',403)
   if c.execute('SELECT 1 FROM devices WHERE room_id=? LIMIT 1',(room_id,)).fetchone():
    raise RequestError('This room still contains devices',409)
   if c.execute('SELECT 1 FROM energy_sample_context WHERE room_id=? LIMIT 1',(room_id,)).fetchone():
    raise RequestError('This room has historical energy measurements',409)
   c.execute('DELETE FROM rooms WHERE room_id=?',(room_id,))
  elif method=='POST' and 'add_member' in d:
   candidate=self.member_lookup(c,h,d['add_member'])
   if candidate['status']=='member':
    return {'ok':True}
   if candidate['status']=='disabled':
    raise RequestError('This resident account is disabled',409)
   if candidate['status']=='not_found':
    raise RequestError('Active resident account was not found',404)
   c.execute("INSERT INTO home_members(user_id,home_id,member_role) VALUES(?,?,'MEMBER')",(candidate['member']['user_id'],h))
  elif method=='DELETE' and 'remove_member' in d:
   result=c.execute("DELETE FROM home_members WHERE user_id=? AND home_id=? AND member_role='MEMBER'",
                    (integer(d['remove_member'],'Member'),h))
   if not result.rowcount:
    raise RequestError('Only a member of the selected home can be removed',403)
  else:
   raise RequestError('No matching settings operation',400)
  return {'ok':True}

 def log(self,c,u,action,target,ident,details): c.execute('INSERT INTO admin_logs(admin_id,action_type,target_table,target_id,details,created_at) VALUES(?,?,?,?,?,?)',(u['user_id'],action,target,str(ident),details,now()))
 def admin_dashboard(self,c):
  return {'homes':c.execute('SELECT COUNT(*) FROM homes').fetchone()[0],'users':c.execute('SELECT COUNT(*) FROM users WHERE role="RESIDENT"').fetchone()[0],'devices':c.execute('SELECT COUNT(*) FROM devices').fetchone()[0],'open_alerts':c.execute('SELECT COUNT(*) FROM alerts WHERE status="OPEN"').fetchone()[0],'logs':rows(c,'SELECT l.created_at,l.action_type,l.details,u.display_name FROM admin_logs l JOIN users u ON u.user_id=l.admin_id ORDER BY l.created_at DESC LIMIT 10')}
 def admin_users(self,c):
  return {'users':rows(c,'SELECT user_id,display_name,phone,email,role,status,created_at FROM users ORDER BY user_id'),'homes':rows(c,'SELECT home_id,home_name,address FROM homes'),'rooms':rows(c,'SELECT room_id,room_name FROM rooms'),'types':rows(c,'SELECT type_id,type_name FROM device_types'),'devices':rows(c,'SELECT d.device_id,d.device_name,d.connection_status,d.power_state,r.room_name,dt.type_name FROM devices d JOIN rooms r USING(room_id) JOIN device_types dt USING(type_id)')}
 def admin_devices(self,c,q):
  sql="""SELECT d.device_id,d.device_name,d.connection_status,d.power_state,d.enabled,d.room_id,d.type_id,r.room_name,r.home_id,h.home_name,dt.type_name
         FROM devices d JOIN rooms r USING(room_id) JOIN homes h USING(home_id) JOIN device_types dt USING(type_id)
         WHERE 1=1"""
  params=[]
  for key,column in (('room','d.room_id'),('type','d.type_id')):
   if q.get(key):
    sql+=f' AND {column}=?'
    params.append(integer(q[key][0],key.capitalize()))
  return {
   'items':rows(c,sql+' ORDER BY h.home_name,r.room_name,d.device_name,d.device_id',params),
   'owners':rows(c, """SELECT hm.home_id,u.user_id,u.display_name FROM home_members hm
                       JOIN users u USING(user_id) WHERE hm.member_role='OWNER'
                       ORDER BY hm.home_id,u.user_id"""),
   'rooms':rows(c,"""SELECT r.room_id,r.room_name,r.home_id,h.home_name FROM rooms r JOIN homes h USING(home_id)
                       ORDER BY h.home_name,r.room_name,r.room_id"""),
   'types':rows(c,'SELECT type_id,type_name,rated_power_w FROM device_types ORDER BY type_name,rated_power_w,type_id'),
  }

 def admin_scenes(self,c):
  scenes=rows(c,"""SELECT s.scene_id,s.scene_name,s.published,s.archived_at,s.home_id,h.home_name,
                          s.created_by,u.display_name creator_name
                   FROM scenes s JOIN homes h USING(home_id) JOIN users u ON u.user_id=s.created_by
                   ORDER BY h.home_name,s.scene_name,s.scene_id""")
  grouped={}
  for action in rows(c,"""SELECT a.scene_id,a.action_no,a.device_id,a.target_status,d.device_name,d.enabled,r.room_name
                          FROM scene_actions a JOIN devices d USING(device_id) JOIN rooms r USING(room_id)
                          ORDER BY a.scene_id,a.action_no"""):
   grouped.setdefault(action['scene_id'],[]).append(action)
  for scene in scenes:
   scene['published']=bool(scene['published'])
   scene['actions']=grouped.get(scene['scene_id'],[])
  return {
   'scenes':scenes,
   'homes':rows(c,'SELECT home_id,home_name FROM homes ORDER BY home_name,home_id'),
  }
 def admin_config(self,c):
  return {'thresholds':rows(c,'SELECT threshold_key,threshold_value,unit,updated_at FROM threshold_configs'),'pricing':with_periods(c,rows(c,'SELECT * FROM pricing_plans ORDER BY effective_from DESC,plan_id DESC')),'settings':rows(c,'SELECT setting_key,setting_value,updated_at FROM system_settings'),'scenes':rows(c,"SELECT s.scene_id,s.scene_name,s.published,s.archived_at,h.home_name FROM scenes s JOIN homes h USING(home_id) ORDER BY h.home_name,s.scene_name")}
 def admin_logs(self,c,q):
  page,window=page_window(c,'SELECT COUNT(*) FROM admin_logs',(),q)
  page['items']=rows(c, """SELECT l.*,u.display_name FROM admin_logs l JOIN users u ON u.user_id=l.admin_id
                          ORDER BY l.created_at DESC,l.log_id DESC LIMIT ? OFFSET ?""",window)
  return page

 def admin_write(self,c,path,method,d,user):
  if path.startswith('/api/admin/user/') and method=='PUT':
   ident=integer(path.rsplit('/',1)[1],'User')
   status=d.get('status')
   if status not in {'ACTIVE','DISABLED'}:
    raise RequestError('Invalid account status')
   if not c.execute("UPDATE users SET status=? WHERE user_id=? AND role='RESIDENT'",(status,ident)).rowcount:
    raise RequestError('Resident account was not found',404)
   if status=='DISABLED':
    c.execute('DELETE FROM sessions WHERE user_id=?',(ident,))
   self.log(c,user,'UPDATE_STATUS','users',ident,status)
  elif path=='/api/admin/devices' and method=='POST':
   name=text(d.get('device_name'),'Device name')
   room_id=integer(d.get('room_id'),'Room')
   type_id=integer(d.get('type_id'),'Device type')
   cursor=c.execute("INSERT INTO devices(room_id,type_id,device_name,power_state) VALUES(?,?,?,'OFF')",(room_id,type_id,name))
   self.log(c,user,'CREATE','devices',cursor.lastrowid,name)
  elif path.startswith('/api/admin/device/') and method=='PUT':
   ident=integer(path.rsplit('/',1)[1],'Device')
   device=c.execute('SELECT * FROM devices WHERE device_id=?',(ident,)).fetchone()
   if not device:
    raise RequestError('Device not found',404)
   if {'status','connection_status','power_state'} & d.keys():
    raise RequestError('Administrators cannot change whether a device is on or off',403)
   name=text(d.get('device_name',device['device_name']),'Device name')
   room=integer(d.get('room_id',device['room_id']),'Room')
   kind=integer(d.get('type_id',device['type_id']),'Device type')
   enabled=d.get('enabled',bool(device['enabled']))
   if not isinstance(enabled,bool):
    raise RequestError('Enabled must be true or false')
   current_home=c.execute('SELECT home_id FROM rooms WHERE room_id=?',(device['room_id'],)).fetchone()
   target_room=c.execute('SELECT home_id FROM rooms WHERE room_id=?',(room,)).fetchone()
   if not target_room or target_room['home_id']!=current_home['home_id']:
    raise RequestError('A device cannot move to another home',403)
   c.execute('UPDATE devices SET device_name=?,room_id=?,type_id=?,enabled=? WHERE device_id=?',
             (name,room,kind,enabled,ident))
   self.log(c,user,'UPDATE','devices',ident,f'{name}, enabled={enabled}')
  elif path=='/api/admin/device-types' and method=='POST':
   name=text(d.get('type_name'),'Device type name')
   power=numeric(d.get('rated_power_w'),'Rated power (W)',0)
   if device_type_taken(c,name,power):
    raise RequestError('This type name already has that rated power',409)
   cursor=c.execute("INSERT INTO device_types(type_name,icon,rated_power_w) VALUES(?,'device',?)",(name,power))
   self.log(c,user,'CREATE','device_types',cursor.lastrowid,name)
  elif path.startswith('/api/admin/device-type/') and method in ('PUT','DELETE'):
   ident=integer(path.rsplit('/',1)[1],'Device type')
   if method=='DELETE':
    if c.execute('SELECT 1 FROM devices WHERE type_id=? LIMIT 1',(ident,)).fetchone():
     raise RequestError('This device type is still used by a device',409)
    changed=c.execute('DELETE FROM device_types WHERE type_id=?',(ident,))
    details='Deleted device type'
   else:
    name=text(d.get('type_name'),'Device type name')
    power=numeric(d.get('rated_power_w'),'Rated power (W)',0)
    if device_type_taken(c,name,power,ident):
     raise RequestError('This type name already has that rated power',409)
    changed=c.execute('UPDATE device_types SET type_name=?,rated_power_w=? WHERE type_id=?',(name,power,ident))
    details=name
   if not changed.rowcount:
    raise RequestError('Device type not found',404)
   self.log(c,user,'DELETE' if method=='DELETE' else 'UPDATE','device_types',ident,details)
  elif path.startswith('/api/admin/home/') and method in ('PUT','DELETE'):
   ident=integer(path.rsplit('/',1)[1],'Home')
   if method=='PUT':
    raise RequestError('Administrators cannot change a home name or address',403)
   if c.execute("""SELECT 1 FROM home_members WHERE home_id=?
                   UNION ALL SELECT 1 FROM rooms WHERE home_id=? LIMIT 1""",(ident,ident)).fetchone():
    raise RequestError('This home still has members or rooms',409)
   changed=c.execute('DELETE FROM homes WHERE home_id=?',(ident,))
   details='Deleted empty home'
   if not changed.rowcount:
    raise RequestError('Home not found',404)
   self.log(c,user,'DELETE' if method=='DELETE' else 'UPDATE','homes',ident,details)
  elif path.startswith('/api/admin/device/') and method=='DELETE':
   raise RequestError('Administrators cannot delete a device. Disable it to keep its history.',403)
  elif path.startswith('/api/admin/scene/') and method=='PUT':
   ident=integer(path.rsplit('/',1)[1],'Scene')
   if not isinstance(d.get('published'),bool):
    raise RequestError('Published must be true or false')
   if not c.execute('UPDATE scenes SET published=? WHERE scene_id=? AND archived_at IS NULL',(d['published'],ident)).rowcount:
    raise RequestError('Scene not found',404)
   self.log(c,user,'PUBLISH','scenes',ident,str(d['published']))
  elif path=='/api/admin/threshold' and method=='PUT':
   key=d.get('key')
   value=set_threshold(c,key,d.get('value'),user['user_id'])
   self.log(c,user,'UPDATE','threshold_configs',key,str(value))
  elif path=='/api/admin/alerts/evaluate' and method=='POST':
   count=evaluate_alerts(c)
   self.log(c,user,'EVALUATE','alerts','stored readings',f'{count} alerts created')
   return {'created':count}
  elif path=='/api/admin/pricing' and method=='PUT':
   plan,today=publish_tariff(c,d)
   refresh_summary_from(c,today)
   self.log(c,user,'PUBLISH','pricing_plans',plan,d.get('plan_name','Updated tariff'))
  elif path=='/api/admin/bills' and method=='POST':
   h=self.billing_home(c,d.get('home_id'))
   bill=issue_bill(c,h,d.get('bill_month'),user['user_id'])
   self.log(c,user,'ISSUE','monthly_bills',bill['bill_id'],bill['bill_month'])
   return bill
  elif path=='/api/admin/setting' and method=='PUT':
   key=d.get('key')
   value=d.get('value')
   if key=='maintenance_mode':
    if isinstance(value,bool):
     value='true' if value else 'false'
    elif value not in ('true','false'):
     raise RequestError('Maintenance mode must be true or false')
   elif key=='site_name':
    value=text(value,'Site name')
   else:
    raise RequestError('Setting not found',404)
   c.execute('UPDATE system_settings SET setting_value=?,updated_at=?,updated_by=? WHERE setting_key=?',
             (value,now(),user['user_id'],key))
   self.log(c,user,'UPDATE','system_settings',key,value)
  else:
   raise RequestError('Not found',404)
  return {'ok':True}

def main():
 global DB
 parser=argparse.ArgumentParser(description='Run the Smart Home Energy Platform')
 parser.add_argument('--database',type=Path,default=DB,help='Path to the SQLite database')
 parser.add_argument('--port',type=int,default=8000,help='Local HTTP port')
 args=parser.parse_args()
 DB=args.database.resolve()
 if not DB.is_file():
  parser.error('Database file is missing. Run python setup.py to create demo data.')
 migrate(DB)
 with ThreadingHTTPServer(('127.0.0.1',args.port),App) as server:
  port=server.server_port
  print(f'Open http://127.0.0.1:{port}  |  Admin: http://127.0.0.1:{port}/admin',flush=True)
  try:
   server.serve_forever()
  except KeyboardInterrupt:
   pass


if __name__=='__main__':
 main()
