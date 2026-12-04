CREATE UNIQUE INDEX idx_pricing_single_active ON pricing_plans(active) WHERE active=1;
CREATE INDEX idx_readings_device_metric_time ON device_readings(device_id,metric,recorded_at);

CREATE TRIGGER device_stay_in_home BEFORE UPDATE OF room_id ON devices
WHEN (SELECT home_id FROM rooms WHERE room_id=OLD.room_id)
  <> (SELECT home_id FROM rooms WHERE room_id=NEW.room_id)
BEGIN
  SELECT RAISE(ABORT,'A device cannot move to another home');
END;

CREATE TRIGGER device_keep_history BEFORE DELETE ON devices
WHEN EXISTS (SELECT 1 FROM device_readings WHERE device_id=OLD.device_id)
  OR EXISTS (SELECT 1 FROM energy_consumption WHERE device_id=OLD.device_id)
BEGIN
  SELECT RAISE(ABORT,'This device has historical readings or energy. Disable it to retain history.');
END;

CREATE TRIGGER room_stay_in_home BEFORE UPDATE OF home_id ON rooms
WHEN NEW.home_id<>OLD.home_id
BEGIN
  SELECT RAISE(ABORT,'A room cannot move to another home');
END;

CREATE TRIGGER scene_stay_in_home BEFORE UPDATE OF home_id ON scenes
WHEN NEW.home_id<>OLD.home_id
BEGIN
  SELECT RAISE(ABORT,'A scene cannot move to another home');
END;

CREATE TRIGGER rule_stay_in_home BEFORE UPDATE OF home_id ON automation_rules
WHEN NEW.home_id<>OLD.home_id
BEGIN
  SELECT RAISE(ABORT,'A rule cannot move to another home');
END;

CREATE TRIGGER scene_action_home_insert BEFORE INSERT ON scene_actions
WHEN (SELECT home_id FROM scenes WHERE scene_id=NEW.scene_id)
  <> (SELECT home_id FROM devices JOIN rooms USING(room_id) WHERE device_id=NEW.device_id)
BEGIN
  SELECT RAISE(ABORT,'The scene and its device must be in the same home');
END;

CREATE TRIGGER scene_action_home_update BEFORE UPDATE OF scene_id,device_id ON scene_actions
WHEN (SELECT home_id FROM scenes WHERE scene_id=NEW.scene_id)
  <> (SELECT home_id FROM devices JOIN rooms USING(room_id) WHERE device_id=NEW.device_id)
BEGIN
  SELECT RAISE(ABORT,'The scene and its device must be in the same home');
END;

CREATE TRIGGER rule_action_home_insert BEFORE INSERT ON rule_actions
WHEN (SELECT home_id FROM automation_rules WHERE rule_id=NEW.rule_id)
  <> (SELECT home_id FROM devices JOIN rooms USING(room_id) WHERE device_id=NEW.device_id)
BEGIN
  SELECT RAISE(ABORT,'The rule and its device must be in the same home');
END;

CREATE TRIGGER rule_action_home_update BEFORE UPDATE OF rule_id,device_id ON rule_actions
WHEN (SELECT home_id FROM automation_rules WHERE rule_id=NEW.rule_id)
  <> (SELECT home_id FROM devices JOIN rooms USING(room_id) WHERE device_id=NEW.device_id)
BEGIN
  SELECT RAISE(ABORT,'The rule and its device must be in the same home');
END;

CREATE TRIGGER rule_parent_insert BEFORE INSERT ON automation_rules
WHEN NEW.parent_rule_id IS NOT NULL
BEGIN
  SELECT RAISE(ABORT,'Parent rule must be in the same home')
  WHERE (SELECT home_id FROM automation_rules WHERE rule_id=NEW.parent_rule_id) IS NOT NEW.home_id;
  SELECT RAISE(ABORT,'Rule parents cannot form a cycle')
  WHERE NEW.parent_rule_id=NEW.rule_id;
END;

CREATE TRIGGER rule_parent_update BEFORE UPDATE OF parent_rule_id ON automation_rules
WHEN NEW.parent_rule_id IS NOT NULL
BEGIN
  SELECT RAISE(ABORT,'Parent rule must be in the same home')
  WHERE (SELECT home_id FROM automation_rules WHERE rule_id=NEW.parent_rule_id) IS NOT NEW.home_id;
  SELECT RAISE(ABORT,'Rule parents cannot form a cycle')
  WHERE NEW.rule_id IN (
    WITH RECURSIVE ancestors(rule_id) AS (
      SELECT NEW.parent_rule_id
      UNION
      SELECT r.parent_rule_id FROM automation_rules r JOIN ancestors a ON a.rule_id=r.rule_id
      WHERE r.parent_rule_id IS NOT NULL
    ) SELECT rule_id FROM ancestors
  );
END;
