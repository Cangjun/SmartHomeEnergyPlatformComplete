"""Tariff schedules and frozen monthly bills."""

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from database import RequestError, now, rows, text
from operations import numeric


BILL_SOURCE = """FROM rooms r JOIN devices d USING(room_id) JOIN energy_consumption e USING(device_id)
                 WHERE r.home_id=? AND e.recorded_at>=? AND e.recorded_at<?"""
EFFECTIVE_PLAN = """(SELECT plan_id FROM pricing_plans WHERE effective_from<=substr(e.recorded_at,1,10)
     ORDER BY effective_from DESC,plan_id DESC LIMIT 1)"""
MINUTE = "(CAST(substr(e.recorded_at,12,2) AS INTEGER)*60+CAST(substr(e.recorded_at,15,2) AS INTEGER))"
BILL_QUERY = f"""WITH source AS (
                   SELECT substr(e.recorded_at,1,10) sample_day,e.energy_kwh,{MINUTE} minute,{EFFECTIVE_PLAN} plan_id
                   {BILL_SOURCE}
                 )
                 SELECT plan.plan_id,plan.plan_name,plan.effective_from,p.period_name,p.price_per_kwh,
                        CASE WHEN p.plan_id IS NULL THEN source.sample_day END missing_day,
                        ROUND(SUM(source.energy_kwh),8) kwh
                 FROM source LEFT JOIN pricing_periods p
                   ON p.plan_id=source.plan_id AND source.minute>=p.start_minute AND source.minute<p.end_minute
                 LEFT JOIN pricing_plans plan ON plan.plan_id=p.plan_id
                 GROUP BY plan.plan_id,p.period_name,p.price_per_kwh,missing_day
                 ORDER BY plan.effective_from,plan.plan_id,MIN(p.start_minute),p.period_name"""


def month_bounds(value):
    if not isinstance(value, str) or len(value)!=7:
        raise RequestError("Enter a month as YYYY-MM")
    try:
        start=date.fromisoformat(value+"-01")
        end=start.replace(year=start.year+(start.month==12),month=start.month%12+1)
    except ValueError:
        raise RequestError("Enter a valid billing month") from None
    previous=f"{start.year-(start.month==1):04d}-{(start.month-2)%12+1:02d}"
    return start.isoformat(),end.isoformat(),previous


def time_value(value, *, end=False):
    if isinstance(value,str) and len(value)==5 and value[2]==":" and value[:2].isascii() and value[3:].isascii() and value[:2].isdigit() and value[3:].isdigit():
        h,m=int(value[:2]),int(value[3:])
        if h<24 and m<60 or end and h==24 and m==0:
            return h*60+m
    raise RequestError("Enter a valid time as HH:MM. Use 24:00 only as an end time.")


def parse_periods(data):
    supplied=data.get("periods")
    if supplied is None and "price_per_kwh" in data:
        supplied=[{"period_name":"All day","start":"00:00","end":"24:00",
                   "price_per_kwh":data["price_per_kwh"]}]
    if not isinstance(supplied,list) or not 1<=len(supplied)<=48:
        raise RequestError("Supply 1 to 48 tariff periods")
    periods=[]
    for period in supplied:
        if not isinstance(period,dict):
            raise RequestError("Expected a tariff period")
        periods.append((
            time_value(period.get("start")),time_value(period.get("end"),end=True),
            text(period.get("period_name"),"Period name",60),
            numeric(period.get("price_per_kwh"),"Price per kWh",0,1_000_000),
        ))
    periods.sort()
    cursor=0
    for start,end,_,_ in periods:
        if start!=cursor or end<=start:
            raise RequestError("Tariff periods must cover the day without gaps or overlaps. Split at midnight.")
        cursor=end
    if cursor!=1440:
        raise RequestError("Tariff periods must end at 24:00")
    return periods


def publish_tariff(connection,data):
    name=text(data.get("plan_name","Updated tariff"),"Tariff name")
    periods=parse_periods(data)
    today=date.today().isoformat()
    flat_rate=periods[0][3]
    connection.execute("UPDATE pricing_plans SET active=0 WHERE active=1")
    plan=connection.execute(
        "INSERT INTO pricing_plans(plan_name,price_per_kwh,active,effective_from) VALUES(?,?,1,?)",
        (name,flat_rate,today),
    ).lastrowid
    connection.executemany(
        "INSERT INTO pricing_periods(plan_id,start_minute,end_minute,period_name,price_per_kwh) VALUES(?,?,?,?,?)",
        [(plan,*period) for period in periods],
    )
    return plan,today


def with_periods(connection, plans):
    for plan in plans:
        plan["periods"]=rows(connection,"SELECT * FROM pricing_periods WHERE plan_id=? ORDER BY start_minute",(plan["plan_id"],))
    return plans


def bill_amount(kwh,rate):
    return int((Decimal(str(kwh))*Decimal(str(rate))*100).quantize(Decimal("1"),rounding=ROUND_HALF_UP))


def estimate(connection,home,month):
    start,end,_=month_bounds(month)
    if month==date.today().isoformat()[:7]:
        end=(date.today()+timedelta(days=1)).isoformat()
    lines=rows(connection,BILL_QUERY,(home,start,end))
    missing_dates=sorted(line["missing_day"] for line in lines if line["missing_day"])
    total_kwh=round(sum(line["kwh"] for line in lines),8)
    lines=[line for line in lines if line["missing_day"] is None]
    for index,line in enumerate(lines,start=1):
        del line["missing_day"]
        line["line_no"]=index
        line["amount"]=bill_amount(line["kwh"],line["price_per_kwh"])
    return {"home_id":home,"bill_month":month,"status":"PREVIEW","lines":lines,
            "total_kwh":total_kwh,"missing_dates":missing_dates,
            "total_amount":None if missing_dates else sum(line["amount"] for line in lines)}


def issued_bill(connection,home,month):
    row=connection.execute(
        "SELECT * FROM monthly_bills WHERE home_id=? AND bill_month=? AND status='ISSUED'",(home,month)
    ).fetchone()
    if row is None:
        return None
    return {**dict(row),"lines":rows(connection,"SELECT * FROM bill_lines WHERE bill_id=? ORDER BY line_no",(row["bill_id"],))}


def bill_view(connection,home,month):
    _,_,previous=month_bounds(month)
    if month>date.today().isoformat()[:7]:
        raise RequestError("Future months are unavailable")
    current=issued_bill(connection,home,month) or estimate(connection,home,month)
    earlier=connection.execute(
        "SELECT bill_month,total_kwh,total_amount FROM monthly_bills WHERE home_id=? AND bill_month=? AND status='ISSUED'",
        (home,previous),
    ).fetchone()
    return {**current,"previous":dict(earlier) if earlier else None,
            "can_issue":current["status"]=="PREVIEW" and month<date.today().isoformat()[:7] and bool(current["lines"]) and not current.get("missing_dates")}


def issue_bill(connection,home,month,admin):
    month_bounds(month)
    if month>=date.today().isoformat()[:7]:
        raise RequestError("Only a completed month can be issued",409)
    if issued_bill(connection,home,month):
        raise RequestError("This home already has an issued bill for that month",409)
    bill=estimate(connection,home,month)
    if bill["missing_dates"]:
        raise RequestError("Missing tariff for: "+", ".join(bill["missing_dates"]),409)
    if not bill["lines"]:
        raise RequestError("There are no energy records for that month",409)
    ident=connection.execute(
        "INSERT INTO monthly_bills(home_id,bill_month,status,total_kwh,total_amount) VALUES(?,?,'DRAFT',?,?)",
        (home,month,bill["total_kwh"],bill["total_amount"]),
    ).lastrowid
    connection.executemany(
        """INSERT INTO bill_lines(bill_id,line_no,plan_id,plan_name,effective_from,period_name,kwh,price_per_kwh,amount)
           VALUES(:bill_id,:line_no,:plan_id,:plan_name,:effective_from,:period_name,:kwh,:price_per_kwh,:amount)""",
        [{**line,"bill_id":ident} for line in bill["lines"]],
    )
    connection.execute(
        "UPDATE monthly_bills SET status='ISSUED',issued_at=?,issued_by=? WHERE bill_id=?",(now(),admin,ident)
    )
    return issued_bill(connection,home,month)
