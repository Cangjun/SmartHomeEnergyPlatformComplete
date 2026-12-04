"""Monthly household budgets and deduplicated household alerts."""

from datetime import date, timedelta

from billing import month_bounds
from database import RequestError
from operations import numeric


MONTH_TOTAL = """SELECT COALESCE(SUM(total_kwh),0) FROM daily_energy_summary
                 WHERE home_id={home} AND summary_date>={start} AND summary_date<={end}"""

SCOPED_ALERTS = """SELECT a.*,d.device_name FROM rooms r JOIN devices d USING(room_id)
                   JOIN alerts a USING(device_id) WHERE r.home_id=?
                   UNION ALL
                   SELECT a.*,h.home_name AS device_name FROM alerts a JOIN homes h USING(home_id)
                   WHERE a.home_id=? AND a.budget_month IS NOT NULL"""


def budget_alert_statement(home,month):
    total=MONTH_TOTAL.format(home="b.home_id",start="b.budget_month||'-01'",end="date('now','localtime')")
    return f"""INSERT INTO alerts(home_id,budget_month,alert_type_id,severity,message,created_at)
               SELECT b.home_id,b.budget_month,t.alert_type_id,t.default_severity,
                      'Monthly energy has reached the budget warning threshold (' || b.budget_month || ')',
                      datetime('now','localtime')
               FROM energy_budgets b CROSS JOIN alert_types t
               WHERE b.home_id={home} AND b.budget_month={month}
               AND b.budget_month=strftime('%Y-%m','now','localtime') AND t.type_code='BUDGET_THRESHOLD'
               AND ({total}) >= b.limit_kwh*b.warn_ratio
               ON CONFLICT(home_id,budget_month) WHERE budget_month IS NOT NULL DO NOTHING"""


def install_budget_checks(connection):
    for event in ("INSERT","UPDATE"):
        connection.execute(f"""CREATE TRIGGER budget_after_{event.lower()} AFTER {event} ON energy_budgets
          BEGIN {budget_alert_statement("NEW.home_id","NEW.budget_month")}; END""")
    connection.execute(f"""CREATE TRIGGER budget_after_summary AFTER INSERT ON daily_energy_summary
       BEGIN {budget_alert_statement("NEW.home_id","substr(NEW.summary_date,1,7)")}; END""")


def budget_view(connection,home,month=None):
    today=date.today()
    current=today.isoformat()[:7]
    if month is None:
        month=current
    start,end,_=month_bounds(month)
    if month>current:
        raise RequestError("Future months are unavailable")
    cutoff=today.isoformat() if month==current else (date.fromisoformat(end)-timedelta(days=1)).isoformat()
    budget=connection.execute("""SELECT limit_kwh,warn_ratio FROM energy_budgets
                                 WHERE home_id=? AND budget_month=?""",(home,month)).fetchone()
    sql=MONTH_TOTAL.format(home="?",start="?",end="?")
    used=connection.execute(sql,(home,start,cutoff)).fetchone()[0]
    alert=connection.execute("SELECT alert_id,status FROM alerts WHERE home_id=? AND budget_month=?",
                             (home,month)).fetchone()
    return {"month":month,"used_kwh":round(used,6),"budget":dict(budget) if budget else None,
            "alert":dict(alert) if alert else None}


def save_budget(connection,home,data):
    month=date.today().isoformat()[:7]
    limit=numeric(data.get("limit_kwh"),"Monthly energy budget (kWh)",0.000001,1_000_000_000)
    ratio=numeric(data.get("warn_ratio"),"Warning ratio",0.000001,1)
    connection.execute("""INSERT INTO energy_budgets(home_id,budget_month,limit_kwh,warn_ratio) VALUES(?,?,?,?)
                          ON CONFLICT(home_id,budget_month) DO UPDATE
                          SET limit_kwh=excluded.limit_kwh,warn_ratio=excluded.warn_ratio""",(home,month,limit,ratio))
    return budget_view(connection,home)
