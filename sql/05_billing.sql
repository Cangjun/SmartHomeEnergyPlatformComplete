CREATE TABLE pricing_periods (
  plan_id INTEGER NOT NULL REFERENCES pricing_plans(plan_id),
  period_name TEXT NOT NULL,
  start_minute INTEGER NOT NULL CHECK(start_minute BETWEEN 0 AND 1439),
  end_minute INTEGER NOT NULL CHECK(end_minute BETWEEN 1 AND 1440 AND end_minute>start_minute),
  price_per_kwh REAL NOT NULL CHECK(price_per_kwh>=0),
  PRIMARY KEY(plan_id,start_minute)
);

CREATE INDEX idx_pricing_effective_date ON pricing_plans(effective_from,plan_id);

INSERT INTO pricing_periods(plan_id,period_name,start_minute,end_minute,price_per_kwh)
SELECT plan_id,'All day',0,1440,price_per_kwh FROM pricing_plans;

CREATE TRIGGER pricing_period_no_overlap_insert BEFORE INSERT ON pricing_periods
WHEN EXISTS (SELECT 1 FROM pricing_periods p WHERE p.plan_id=NEW.plan_id
             AND p.start_minute<NEW.end_minute AND p.end_minute>NEW.start_minute)
BEGIN
  SELECT RAISE(ABORT,'Tariff periods overlap');
END;

CREATE TRIGGER pricing_period_no_overlap_update BEFORE UPDATE ON pricing_periods
WHEN EXISTS (SELECT 1 FROM pricing_periods p WHERE p.plan_id=NEW.plan_id
             AND (p.plan_id<>OLD.plan_id OR p.start_minute<>OLD.start_minute)
             AND p.start_minute<NEW.end_minute AND p.end_minute>NEW.start_minute)
BEGIN
  SELECT RAISE(ABORT,'Tariff periods overlap');
END;

CREATE TABLE monthly_bills (
  bill_id INTEGER PRIMARY KEY,
  home_id INTEGER NOT NULL REFERENCES homes(home_id),
  bill_month TEXT NOT NULL CHECK(length(bill_month)=7),
  status TEXT NOT NULL CHECK(status IN ('DRAFT','ISSUED')),
  total_kwh REAL NOT NULL CHECK(total_kwh>=0),
  total_amount INTEGER NOT NULL CHECK(total_amount>=0),
  issued_at TEXT,
  issued_by INTEGER REFERENCES users(user_id),
  CHECK((status='DRAFT' AND issued_at IS NULL AND issued_by IS NULL)
     OR (status='ISSUED' AND issued_at IS NOT NULL AND issued_by IS NOT NULL))
);

CREATE UNIQUE INDEX idx_monthly_bill_issued ON monthly_bills(home_id,bill_month) WHERE status='ISSUED';

CREATE TABLE bill_lines (
  bill_id INTEGER NOT NULL REFERENCES monthly_bills(bill_id) ON DELETE CASCADE,
  line_no INTEGER NOT NULL CHECK(line_no>0),
  plan_id INTEGER NOT NULL REFERENCES pricing_plans(plan_id),
  plan_name TEXT NOT NULL,
  effective_from TEXT NOT NULL,
  period_name TEXT NOT NULL,
  kwh REAL NOT NULL CHECK(kwh>=0),
  price_per_kwh REAL NOT NULL CHECK(price_per_kwh>=0),
  amount INTEGER NOT NULL CHECK(amount>=0),
  PRIMARY KEY(bill_id,line_no)
);

CREATE TRIGGER issued_bill_no_update BEFORE UPDATE ON monthly_bills WHEN OLD.status='ISSUED'
BEGIN
  SELECT RAISE(ABORT,'An issued bill is immutable');
END;

CREATE TRIGGER issued_bill_no_delete BEFORE DELETE ON monthly_bills WHEN OLD.status='ISSUED'
BEGIN
  SELECT RAISE(ABORT,'An issued bill is immutable');
END;

CREATE TRIGGER issued_line_no_insert BEFORE INSERT ON bill_lines
WHEN (SELECT status FROM monthly_bills WHERE bill_id=NEW.bill_id)='ISSUED'
BEGIN
  SELECT RAISE(ABORT,'Issued bill lines are immutable');
END;

CREATE TRIGGER issued_line_no_update BEFORE UPDATE ON bill_lines
WHEN EXISTS(SELECT 1 FROM monthly_bills WHERE bill_id IN (OLD.bill_id,NEW.bill_id) AND status='ISSUED')
BEGIN
  SELECT RAISE(ABORT,'Issued bill lines are immutable');
END;

CREATE TRIGGER issued_line_no_delete BEFORE DELETE ON bill_lines
WHEN (SELECT status FROM monthly_bills WHERE bill_id=OLD.bill_id)='ISSUED'
BEGIN
  SELECT RAISE(ABORT,'Issued bill lines are immutable');
END;
