"""Platform settings and alert evaluation over stored readings."""

from math import isfinite

from database import RequestError, now


THRESHOLDS = {
    "high_temperature": (-50, 100, "°C"),
    "daily_energy": (0.01, 1_000_000, "kWh"),
    "offline_hours": (0.01, 8760, "hours"),
}


def numeric(value, label, minimum, maximum=None):
    try:
        if isinstance(value, bool):
            raise ValueError
        amount = float(value)
    except (TypeError, ValueError, OverflowError):
        raise RequestError(f"{label} must be a number") from None
    if not isfinite(amount) or amount < minimum or (maximum is not None and amount > maximum):
        range_label = f"between {minimum:g} and {maximum:g}" if maximum is not None else f"at least {minimum:g}"
        raise RequestError(f"{label} must be {range_label}")
    return amount


def set_threshold(connection, key, value, admin_id):
    if key not in THRESHOLDS:
        raise RequestError("Unknown threshold", 404)
    minimum, maximum, unit = THRESHOLDS[key]
    value = numeric(value, f"Threshold ({unit})", minimum, maximum)
    changed = connection.execute(
        """UPDATE threshold_configs SET threshold_value=?,updated_at=?,updated_by=?
           WHERE threshold_key=?""", (value, now(), admin_id, key)
    )
    if not changed.rowcount:
        raise RequestError("Threshold not found", 404)
    return value


def evaluate_alerts(connection):
    """Evaluate persisted thresholds once, without duplicating alerts for a sample."""
    date_time = now()
    today = date_time[:10]
    thresholds = dict(connection.execute("SELECT threshold_key,threshold_value FROM threshold_configs"))
    if THRESHOLDS.keys() - thresholds.keys():
        raise RequestError("Alert thresholds are missing", 409)
    candidates = connection.execute(
        """WITH latest_temperature AS (
             SELECT d.device_id,x.recorded_at,x.metric_value
             FROM devices d JOIN device_readings x ON x.reading_id=(
               SELECT reading_id FROM device_readings WHERE device_id=d.device_id AND metric='temperature_c'
                 AND recorded_at<=? ORDER BY recorded_at DESC,reading_id DESC LIMIT 1
             ) WHERE d.enabled=1
           ), by_device AS (
             SELECT r.home_id,e.device_id,SUM(e.energy_kwh) kwh,MAX(e.recorded_at) last_at
             FROM energy_consumption e JOIN devices d USING(device_id) JOIN rooms r USING(room_id)
             WHERE e.recorded_at>=? AND e.recorded_at<date(?,'+1 day')
             GROUP BY r.home_id,e.device_id
           ), daily AS (
             SELECT *,SUM(kwh) OVER (PARTITION BY home_id) AS home_kwh,
               ROW_NUMBER() OVER (PARTITION BY home_id ORDER BY kwh DESC,device_id) AS rank
             FROM by_device
           ), offline AS (
             SELECT device_id,COALESCE((SELECT MAX(recorded_at) FROM device_readings r
                                          WHERE r.device_id=d.device_id AND r.recorded_at<=?),installed_at) last_at
             FROM devices d WHERE enabled=1 AND connection_status='OFFLINE'
           )
           SELECT device_id,recorded_at,'HIGH_TEMP','Temperature is above the configured threshold'
           FROM latest_temperature WHERE metric_value>?
           UNION ALL
           SELECT device_id,last_at,'HIGH_ENERGY','Home daily energy is above the configured threshold'
           FROM daily WHERE rank=1 AND home_kwh>?
           UNION ALL
           SELECT device_id,last_at,'OFFLINE','Device has been offline beyond the configured threshold'
           FROM offline WHERE (julianday(?)-julianday(last_at))*24>=?""",
        (date_time,today,today,date_time,thresholds["high_temperature"],thresholds["daily_energy"],
         date_time,thresholds["offline_hours"]),
    ).fetchall()
    inserted = 0
    for device, recorded, kind, message in candidates:
        result = connection.execute(
            """INSERT INTO alerts(device_id,alert_type_id,severity,status,message,created_at)
               SELECT ?,t.alert_type_id,t.default_severity,'OPEN',?,?
               FROM alert_types t WHERE t.type_code=? AND NOT EXISTS (
                 SELECT 1 FROM alerts a WHERE a.device_id=? AND a.alert_type_id=t.alert_type_id
                   AND a.created_at=? AND a.message=?
               )""", (device,message,recorded,kind,device,recorded,message)
        )
        inserted += result.rowcount
    return inserted
