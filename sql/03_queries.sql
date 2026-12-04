-- Q1 Dashboard: daily energy and estimated cost for one home.
SELECT summary_date, total_kwh, estimated_cost
FROM daily_energy_summary
WHERE home_id = :home_id AND summary_date BETWEEN :start_date AND :end_date
ORDER BY summary_date;

-- Q2 Top-K devices for a selected home and time range.
SELECT d.device_name, ROUND(SUM(e.energy_kwh),2) AS total_kwh
FROM energy_consumption e JOIN devices d USING(device_id) JOIN rooms r USING(room_id)
WHERE r.home_id = :home_id AND e.recorded_at >= :start_at AND e.recorded_at < :end_at
GROUP BY d.device_id, d.device_name ORDER BY SUM(e.energy_kwh) DESC,d.device_id LIMIT 5;

-- Q3 Rolling seven days (t - 7 days, t], with one-second source timestamps.
-- Calculate with the preceding samples before selecting the displayed interval.
WITH rolling AS (
  SELECT reading_id, recorded_at, metric_value,
         ROUND(AVG(metric_value) OVER (
           ORDER BY CAST(strftime('%s',recorded_at) AS INTEGER)
           RANGE BETWEEN 604799 PRECEDING AND CURRENT ROW
         ),2) AS moving_avg_power
  FROM device_readings
  WHERE device_id=:device_id AND metric='power_w'
    AND recorded_at>=datetime(:start_at,'-7 days') AND recorded_at<:end_at
)
SELECT recorded_at,metric_value,moving_avg_power FROM rolling
WHERE recorded_at>=:start_at ORDER BY recorded_at,reading_id;

-- Q4 Device alerts belong to a home through the room; budget alerts directly reference the home.
SELECT a.alert_id,a.severity,a.status,a.message,a.created_at,d.device_name,r.room_name,h.home_name
FROM alerts a
LEFT JOIN devices d ON d.device_id=a.device_id
LEFT JOIN rooms r ON r.room_id=d.room_id
JOIN homes h ON h.home_id=COALESCE(a.home_id,r.home_id)
WHERE h.home_id=:home_id AND a.status=:status ORDER BY a.created_at DESC,a.alert_id DESC;

-- Q5 Automation-rule execution statistics.
SELECT ar.rule_name, COUNT(rr.run_id) AS run_count,
       SUM(CASE WHEN rr.result='SUCCESS' THEN 1 ELSE 0 END) AS successful_runs
FROM automation_rules ar LEFT JOIN rule_runs rr USING(rule_id)
WHERE ar.home_id=:home_id GROUP BY ar.rule_id ORDER BY run_count DESC,ar.rule_id;

-- Index-plan evidence.
EXPLAIN QUERY PLAN SELECT * FROM device_readings
WHERE device_id=:device_id AND recorded_at>=:start_at ORDER BY recorded_at;
