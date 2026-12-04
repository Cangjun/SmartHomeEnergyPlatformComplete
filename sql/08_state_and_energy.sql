ALTER TABLE devices ADD COLUMN connection_status TEXT NOT NULL DEFAULT 'ONLINE'
  CHECK(connection_status IN ('ONLINE','OFFLINE'));
ALTER TABLE devices ADD COLUMN power_state TEXT CHECK(power_state IN ('ON','OFF'));
UPDATE devices SET connection_status=CASE status WHEN 'OFFLINE' THEN 'OFFLINE' ELSE 'ONLINE' END,
                  power_state=CASE WHEN status IN ('ON','OFF') THEN status END;
ALTER TABLE devices DROP COLUMN status;

-- One immutable-at-capture classification per measurement. Type labels and watts
-- survive subsequent changes to the device catalogue.
CREATE TABLE energy_sample_context (
  energy_id INTEGER PRIMARY KEY REFERENCES energy_consumption(energy_id) ON DELETE CASCADE,
  room_id INTEGER NOT NULL REFERENCES rooms(room_id),
  type_name TEXT NOT NULL,
  rated_power_w REAL NOT NULL CHECK(rated_power_w>=0)
);
CREATE INDEX idx_energy_context_room ON energy_sample_context(room_id,energy_id);
INSERT INTO energy_sample_context
SELECT e.energy_id,d.room_id,t.type_name,t.rated_power_w
FROM energy_consumption e JOIN devices d USING(device_id) JOIN device_types t USING(type_id);
CREATE TRIGGER energy_context_insert AFTER INSERT ON energy_consumption
BEGIN
  INSERT INTO energy_sample_context
  SELECT NEW.energy_id,d.room_id,t.type_name,t.rated_power_w
  FROM devices d JOIN device_types t USING(type_id) WHERE d.device_id=NEW.device_id;
END;
CREATE TRIGGER energy_context_device_update AFTER UPDATE OF device_id ON energy_consumption
WHEN NEW.device_id<>OLD.device_id
BEGIN
  UPDATE energy_sample_context SET (room_id,type_name,rated_power_w)=(
    SELECT d.room_id,t.type_name,t.rated_power_w FROM devices d JOIN device_types t USING(type_id)
    WHERE d.device_id=NEW.device_id
  ) WHERE energy_id=NEW.energy_id;
END;

DROP TRIGGER daily_energy_after_insert;
DROP TRIGGER daily_energy_after_update;
DROP TRIGGER daily_energy_after_delete;
DROP TRIGGER budget_after_insert;
DROP TRIGGER budget_after_update;
DROP TRIGGER budget_after_summary;
DROP TABLE daily_energy_summary;
CREATE TABLE daily_energy_summary (
  home_id INTEGER NOT NULL REFERENCES homes(home_id),
  summary_date TEXT NOT NULL,
  total_kwh REAL NOT NULL,
  estimated_cost REAL,
  plan_id INTEGER REFERENCES pricing_plans(plan_id),
  PRIMARY KEY(home_id,summary_date)
);
