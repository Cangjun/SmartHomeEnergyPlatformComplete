"""Household energy aggregation and metric-specific device readings."""

from datetime import datetime, time, timedelta

from database import RequestError, rows


PERIOD_DAYS = {"day": 1, "week": 7, "month": 30}
METRICS = ("power_w", "temperature_c", "humidity_pct", "battery_pct")
LATEST_READING = """SELECT reading_id FROM device_readings latest
                    WHERE latest.device_id=d.device_id AND latest.metric=m.metric AND latest.recorded_at<=?
                    ORDER BY latest.recorded_at DESC,latest.reading_id DESC LIMIT 1"""


def energy_report(connection, home, period, date):
    if period not in PERIOD_DAYS:
        raise RequestError("Unknown energy period")
    days = PERIOD_DAYS[period]
    midnight = datetime.combine(date, time.min)
    start = midnight - timedelta(days=days-1)
    end = midnight + timedelta(days=1)
    hourly = period == "day"
    label = "%Y-%m-%d %H:00" if hourly else "%Y-%m-%d"
    start_at, end_at = start.isoformat(" "), end.isoformat(" ")
    aggregates = rows(
        connection,
        """WITH scoped AS (
             SELECT e.recorded_at,e.energy_kwh,d.device_id,d.device_name,x.type_name
             FROM energy_consumption e JOIN devices d USING(device_id)
             JOIN energy_sample_context x ON x.energy_id=e.energy_id
             JOIN rooms r ON r.room_id=x.room_id
             WHERE r.home_id=? AND e.recorded_at>=? AND e.recorded_at<?
           )
           SELECT 'trend' section,strftime(?,recorded_at) bucket,NULL name,SUM(energy_kwh) kwh
           FROM scoped GROUP BY bucket
           UNION ALL SELECT 'total',NULL,NULL,COALESCE(SUM(energy_kwh),0) FROM scoped
           UNION ALL SELECT 'device',device_id,device_name,SUM(energy_kwh)
           FROM scoped GROUP BY device_id,device_name
           UNION ALL SELECT 'type',type_name,type_name,SUM(energy_kwh)
           FROM scoped GROUP BY type_name""",
        (home,start_at,end_at,label),
    )
    groups = {section: [] for section in ("trend","total","device","type")}
    for item in aggregates:
        groups[item["section"]].append(item)
    by_time = {item["bucket"]: item["kwh"] for item in groups["trend"]}
    step = timedelta(hours=1) if hourly else timedelta(days=1)
    labels = [(start+step*i).strftime(label) for i in range(24 if hourly else days)]
    devices = sorted(groups["device"],key=lambda row:(-row["kwh"],row["bucket"]))[:5]
    types = sorted(groups["type"],key=lambda row:(-row["kwh"],row["bucket"]))
    return {
        "period":period,"start_at":start_at,"end_at":end_at,"has_data":bool(by_time),
        "trend":[{"bucket":bucket,"kwh":round(by_time.get(bucket,0),4)} for bucket in labels],
        "total":round(groups["total"][0]["kwh"],4),
        "top":[{"device_name":row["name"],"kwh":round(row["kwh"],4)} for row in devices],
        "mix":[{"type_name":row["name"],"kwh":round(row["kwh"],4)} for row in types],
    }
