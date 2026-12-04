CREATE TABLE energy_budgets (
  home_id INTEGER NOT NULL REFERENCES homes(home_id),
  budget_month TEXT NOT NULL CHECK(length(budget_month)=7),
  limit_kwh REAL NOT NULL CHECK(limit_kwh>0),
  warn_ratio REAL NOT NULL CHECK(warn_ratio>0 AND warn_ratio<=1),
  PRIMARY KEY(home_id,budget_month)
);

ALTER TABLE alerts RENAME TO alerts_device_only;

CREATE TABLE alerts (
  alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
  device_id INTEGER REFERENCES devices(device_id),
  alert_type_id INTEGER NOT NULL REFERENCES alert_types(alert_type_id),
  severity TEXT NOT NULL CHECK(severity IN ('LOW','MEDIUM','HIGH')),
  status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN','RESOLVED')),
  message TEXT NOT NULL,
  created_at TEXT NOT NULL,
  resolved_at TEXT,
  resolved_by INTEGER REFERENCES users(user_id),
  home_id INTEGER,
  budget_month TEXT,
  FOREIGN KEY(home_id,budget_month) REFERENCES energy_budgets(home_id,budget_month),
  CHECK((device_id IS NOT NULL AND home_id IS NULL AND budget_month IS NULL)
     OR (device_id IS NULL AND home_id IS NOT NULL AND budget_month IS NOT NULL))
);

INSERT INTO alerts(alert_id,device_id,alert_type_id,severity,status,message,created_at,resolved_at,resolved_by)
SELECT alert_id,device_id,alert_type_id,severity,status,message,created_at,resolved_at,resolved_by FROM alerts_device_only;

UPDATE sqlite_sequence SET seq=MAX(seq,COALESCE((SELECT seq FROM sqlite_sequence WHERE name='alerts_device_only'),0))
WHERE name='alerts';

DROP TABLE alerts_device_only;

CREATE INDEX idx_alerts_open_time ON alerts(created_at DESC) WHERE status='OPEN';
CREATE INDEX idx_alerts_device_time ON alerts(device_id,created_at DESC);
CREATE UNIQUE INDEX idx_alert_budget_once ON alerts(home_id,budget_month) WHERE budget_month IS NOT NULL;

INSERT INTO alert_types(type_code,type_name,default_severity)
VALUES ('BUDGET_THRESHOLD','Monthly energy budget','MEDIUM'),
       ('RULE_NOTIFICATION','Rule notification','LOW');

ALTER TABLE rule_runs ADD COLUMN trigger_source TEXT NOT NULL DEFAULT 'DEMO'
CHECK(trigger_source IN ('DEMO','MANUAL'));
ALTER TABLE rule_runs ADD COLUMN executed_by INTEGER REFERENCES users(user_id);
ALTER TABLE rule_runs ADD COLUMN failure_reason TEXT;
CREATE INDEX idx_rule_runs_latest ON rule_runs(rule_id,triggered_at DESC,run_id DESC);
