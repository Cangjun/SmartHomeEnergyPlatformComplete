UPDATE devices
SET device_name=(
  SELECT CASE dt.type_name
    WHEN 'Air Conditioner' THEN r.room_name||' AC'
    WHEN 'Temperature Sensor' THEN r.room_name||' Sensor'
    ELSE r.room_name||' '||dt.type_name
  END
  FROM rooms r JOIN device_types dt ON dt.type_id=devices.type_id
  WHERE r.room_id=devices.room_id
)
WHERE length(trim(device_name))=0;

CREATE TRIGGER device_name_required_insert BEFORE INSERT ON devices
WHEN length(trim(NEW.device_name))=0 OR length(trim(NEW.device_name))>120
BEGIN
  SELECT RAISE(ABORT,'Device name must contain 1 to 120 characters');
END;

CREATE TRIGGER device_name_required_update BEFORE UPDATE OF device_name ON devices
WHEN length(trim(NEW.device_name))=0 OR length(trim(NEW.device_name))>120
BEGIN
  SELECT RAISE(ABORT,'Device name must contain 1 to 120 characters');
END;
