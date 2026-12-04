PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE users (
  user_id INTEGER PRIMARY KEY AUTOINCREMENT,
  phone TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name TEXT NOT NULL,
  email TEXT,
  role TEXT NOT NULL DEFAULT 'RESIDENT' CHECK(role IN ('RESIDENT','ADMIN')),
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','DISABLED')),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE homes (
  home_id INTEGER PRIMARY KEY AUTOINCREMENT,
  home_name TEXT NOT NULL, address TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE home_members (
  user_id INTEGER NOT NULL, home_id INTEGER NOT NULL,
  member_role TEXT NOT NULL CHECK(member_role IN ('OWNER','MEMBER')),
  PRIMARY KEY(user_id,home_id), FOREIGN KEY(user_id) REFERENCES users(user_id), FOREIGN KEY(home_id) REFERENCES homes(home_id)
);
CREATE TABLE rooms (
  room_id INTEGER PRIMARY KEY AUTOINCREMENT, home_id INTEGER NOT NULL, floor_no INTEGER NOT NULL DEFAULT 1,
  room_name TEXT NOT NULL, UNIQUE(home_id,room_name), FOREIGN KEY(home_id) REFERENCES homes(home_id) ON DELETE CASCADE
);
CREATE TABLE device_types (
  type_id INTEGER PRIMARY KEY AUTOINCREMENT, type_name TEXT NOT NULL, icon TEXT NOT NULL, rated_power_w REAL NOT NULL CHECK(rated_power_w>=0),
  UNIQUE(type_name, rated_power_w)
);
CREATE TABLE devices (
  device_id INTEGER PRIMARY KEY AUTOINCREMENT, room_id INTEGER NOT NULL, type_id INTEGER NOT NULL,
  device_name TEXT NOT NULL CHECK(length(trim(device_name)) BETWEEN 1 AND 120), status TEXT NOT NULL DEFAULT 'ONLINE' CHECK(status IN ('ONLINE','OFFLINE','ON','OFF')),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN(0,1)), installed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(room_id) REFERENCES rooms(room_id), FOREIGN KEY(type_id) REFERENCES device_types(type_id)
);
CREATE TABLE device_readings (
  reading_id INTEGER PRIMARY KEY AUTOINCREMENT, device_id INTEGER NOT NULL, recorded_at TEXT NOT NULL,
  metric TEXT NOT NULL CHECK(metric IN ('power_w','temperature_c','humidity_pct','battery_pct')),
  metric_value REAL NOT NULL, FOREIGN KEY(device_id) REFERENCES devices(device_id) ON DELETE CASCADE
);
CREATE TABLE energy_consumption (
  energy_id INTEGER PRIMARY KEY AUTOINCREMENT, device_id INTEGER NOT NULL, recorded_at TEXT NOT NULL,
  energy_kwh REAL NOT NULL CHECK(energy_kwh>=0), FOREIGN KEY(device_id) REFERENCES devices(device_id) ON DELETE CASCADE
);
CREATE TABLE daily_energy_summary (
  home_id INTEGER NOT NULL, summary_date TEXT NOT NULL, total_kwh REAL NOT NULL, estimated_cost REAL NOT NULL,
  PRIMARY KEY(home_id,summary_date), FOREIGN KEY(home_id) REFERENCES homes(home_id)
);
CREATE TABLE pricing_plans (
  plan_id INTEGER PRIMARY KEY AUTOINCREMENT, plan_name TEXT NOT NULL, price_per_kwh REAL NOT NULL CHECK(price_per_kwh>=0),
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN(0,1)), effective_from TEXT NOT NULL
);
CREATE TABLE notification_preferences (
  user_id INTEGER PRIMARY KEY, energy_alert INTEGER NOT NULL DEFAULT 1, device_off_alert INTEGER NOT NULL DEFAULT 1,
  weekly_report INTEGER NOT NULL DEFAULT 1, comfort_temperature REAL NOT NULL DEFAULT 28,
  FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
);
CREATE TABLE scenes (
  scene_id INTEGER PRIMARY KEY AUTOINCREMENT, home_id INTEGER NOT NULL, scene_name TEXT NOT NULL, icon TEXT NOT NULL,
  published INTEGER NOT NULL DEFAULT 1 CHECK(published IN(0,1)), created_by INTEGER NOT NULL,
  FOREIGN KEY(home_id) REFERENCES homes(home_id), FOREIGN KEY(created_by) REFERENCES users(user_id)
);
CREATE TABLE scene_actions (
  scene_id INTEGER NOT NULL, action_no INTEGER NOT NULL, device_id INTEGER NOT NULL,
  target_status TEXT NOT NULL CHECK(target_status IN ('ON','OFF')),
  PRIMARY KEY(scene_id,action_no), FOREIGN KEY(scene_id) REFERENCES scenes(scene_id) ON DELETE CASCADE, FOREIGN KEY(device_id) REFERENCES devices(device_id)
);
CREATE TABLE scene_runs (
  scene_run_id INTEGER PRIMARY KEY AUTOINCREMENT, scene_id INTEGER NOT NULL, executed_by INTEGER NOT NULL,
  executed_at TEXT NOT NULL, result TEXT NOT NULL CHECK(result IN('SUCCESS','FAILED')),
  FOREIGN KEY(scene_id) REFERENCES scenes(scene_id), FOREIGN KEY(executed_by) REFERENCES users(user_id)
);
CREATE TABLE automation_rules (
  rule_id INTEGER PRIMARY KEY AUTOINCREMENT, home_id INTEGER NOT NULL, parent_rule_id INTEGER,
  rule_name TEXT NOT NULL, condition_description TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN(0,1)),
  FOREIGN KEY(home_id) REFERENCES homes(home_id), FOREIGN KEY(parent_rule_id) REFERENCES automation_rules(rule_id) ON DELETE SET NULL
);
CREATE TABLE rule_actions (
  rule_id INTEGER NOT NULL, action_no INTEGER NOT NULL, device_id INTEGER NOT NULL,
  action_name TEXT NOT NULL CHECK(action_name IN('TURN_ON','TURN_OFF','NOTIFY')),
  PRIMARY KEY(rule_id,action_no), FOREIGN KEY(rule_id) REFERENCES automation_rules(rule_id) ON DELETE CASCADE, FOREIGN KEY(device_id) REFERENCES devices(device_id)
);
CREATE TABLE rule_runs (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id INTEGER NOT NULL, triggered_at TEXT NOT NULL,
  result TEXT NOT NULL CHECK(result IN('SUCCESS','FAILED')), FOREIGN KEY(rule_id) REFERENCES automation_rules(rule_id)
);
CREATE TABLE alert_types (
  alert_type_id INTEGER PRIMARY KEY AUTOINCREMENT, type_code TEXT NOT NULL UNIQUE, type_name TEXT NOT NULL, default_severity TEXT NOT NULL CHECK(default_severity IN('LOW','MEDIUM','HIGH'))
);
CREATE TABLE alerts (
  alert_id INTEGER PRIMARY KEY AUTOINCREMENT, device_id INTEGER NOT NULL, alert_type_id INTEGER NOT NULL,
  severity TEXT NOT NULL CHECK(severity IN('LOW','MEDIUM','HIGH')), status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN('OPEN','RESOLVED')),
  message TEXT NOT NULL, created_at TEXT NOT NULL, resolved_at TEXT, resolved_by INTEGER,
  FOREIGN KEY(device_id) REFERENCES devices(device_id), FOREIGN KEY(alert_type_id) REFERENCES alert_types(alert_type_id), FOREIGN KEY(resolved_by) REFERENCES users(user_id)
);
CREATE TABLE threshold_configs (
  threshold_id INTEGER PRIMARY KEY AUTOINCREMENT, threshold_key TEXT NOT NULL UNIQUE, threshold_value REAL NOT NULL, unit TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by INTEGER NOT NULL,
  FOREIGN KEY(updated_by) REFERENCES users(user_id)
);
CREATE TABLE sessions (
  session_token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
);
CREATE TABLE admin_logs (
  log_id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER NOT NULL, action_type TEXT NOT NULL, target_table TEXT NOT NULL,
  target_id TEXT, details TEXT NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY(admin_id) REFERENCES users(user_id)
);
CREATE TABLE system_settings (
  setting_key TEXT PRIMARY KEY, setting_value TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by INTEGER NOT NULL,
  FOREIGN KEY(updated_by) REFERENCES users(user_id)
);
