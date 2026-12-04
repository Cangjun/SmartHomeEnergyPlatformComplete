"""Read and maintain household scenes and rules with ordered actions."""

from sqlite3 import IntegrityError

from database import RequestError, integer, now, rows, text


SCENE_STATES = {"ON", "OFF"}
RULE_ACTIONS = {"TURN_ON", "TURN_OFF", "NOTIFY"}


def scene_and_rule_list(connection, home):
    scenes = rows(connection, """SELECT scene_id,scene_name,icon,published FROM scenes
                                 WHERE home_id=? AND published=1 AND archived_at IS NULL
                                 ORDER BY scene_id""", (home,))
    rules = rows(connection, """SELECT ar.rule_id,ar.rule_name,ar.condition_description,ar.parent_rule_id,ar.enabled,
                                       rr.triggered_at last_run_at,rr.result last_result,rr.trigger_source last_source
                                FROM automation_rules ar LEFT JOIN rule_runs rr ON rr.run_id=(
                                  SELECT r.run_id FROM rule_runs r WHERE r.rule_id=ar.rule_id
                                  ORDER BY r.triggered_at DESC,r.run_id DESC LIMIT 1
                                ) WHERE ar.home_id=? AND ar.archived_at IS NULL
                                ORDER BY ar.rule_id""", (home,))
    for scene in scenes:
        scene["actions"] = rows(connection, """SELECT action_no,device_id,target_status FROM scene_actions
                                               WHERE scene_id=? ORDER BY action_no""", (scene["scene_id"],))
    for rule in rules:
        rule["actions"] = rows(connection, """SELECT action_no,device_id,action_name FROM rule_actions
                                              WHERE rule_id=? ORDER BY action_no""", (rule["rule_id"],))
    devices = rows(connection, """SELECT device_id,device_name,enabled FROM devices JOIN rooms USING(room_id)
                                  WHERE home_id=? ORDER BY device_name,device_id""", (home,))
    return {"scenes": scenes, "rules": rules, "devices": devices}


def parse_actions(connection, home, payload, key, allowed):
    if not isinstance(payload, list) or not payload:
        raise RequestError("Add at least one device action")
    actions = []
    for i, action in enumerate(payload, start=1):
        if not isinstance(action, dict):
            raise RequestError("Expected a device action")
        device = integer(action.get("device_id"), "Device")
        value = action.get(key)
        if value not in allowed:
            raise RequestError("Unknown device action")
        selectable = connection.execute(
            """SELECT d.enabled FROM devices d JOIN rooms r USING(room_id)
               WHERE device_id=? AND home_id=?""", (device, home)
        ).fetchone()
        if not selectable:
            raise RequestError("Action device is outside the selected home", 403)
        if not selectable["enabled"]:
            raise RequestError("An action targets a disabled device", 409)
        actions.append((i, device, value))
    return actions


def find_scene(connection, home, ident):
    result = connection.execute(
        "SELECT * FROM scenes WHERE scene_id=? AND home_id=? AND archived_at IS NULL", (ident, home)
    ).fetchone()
    if result is None:
        raise RequestError("Scene is outside the selected home", 403)
    if not result["published"]:
        raise RequestError("This scene is unpublished", 409)
    return result


def save_scene(connection, home, user, data, scene_id=None):
    if scene_id is not None:
        find_scene(connection, home, scene_id)
    name = text(data.get("scene_name"), "Scene name")
    actions = parse_actions(connection, home, data.get("actions"), "target_status", SCENE_STATES)
    if scene_id is None:
        result = connection.execute(
            "INSERT INTO scenes(home_id,scene_name,icon,published,created_by) VALUES(?,?,'home',1,?)",
            (home, name, user),
        )
        scene_id = result.lastrowid
    else:
        connection.execute("UPDATE scenes SET scene_name=? WHERE scene_id=?", (name, scene_id))
        connection.execute("DELETE FROM scene_actions WHERE scene_id=?", (scene_id,))
    connection.executemany(
        "INSERT INTO scene_actions(scene_id,action_no,device_id,target_status) VALUES(?,?,?,?)",
        [(scene_id, *action) for action in actions],
    )
    return {"scene_id": scene_id}


def remove_scene(connection, home, scene_id):
    find_scene(connection, home, scene_id)
    archived = connection.execute(
        "SELECT 1 FROM scene_runs WHERE scene_id=? LIMIT 1", (scene_id,)
    ).fetchone() is not None
    if archived:
        connection.execute("UPDATE scenes SET archived_at=?,published=0 WHERE scene_id=?", (now(), scene_id))
    else:
        connection.execute("DELETE FROM scenes WHERE scene_id=?", (scene_id,))
    return {"archived": archived}


def find_rule(connection, home, ident):
    rule = connection.execute(
        "SELECT * FROM automation_rules WHERE rule_id=? AND home_id=? AND archived_at IS NULL", (ident, home)
    ).fetchone()
    if rule is None:
        raise RequestError("Rule is outside the selected home", 403)
    return rule


def save_rule(connection, home, data, rule_id=None):
    previous = find_rule(connection, home, rule_id) if rule_id is not None else None
    enabled = data.get("enabled", bool(previous["enabled"]) if previous else True)
    if not isinstance(enabled, bool):
        raise RequestError("Rule enabled must be true or false")
    if previous is not None and data.keys() == {"enabled"}:
        connection.execute("UPDATE automation_rules SET enabled=? WHERE rule_id=?", (enabled, rule_id))
        return {"rule_id": rule_id}

    name = text(data.get("rule_name"), "Rule name")
    condition = text(data.get("condition_description"), "Rule condition", 500)
    parent = data.get("parent_rule_id")
    if parent is not None:
        parent = integer(parent, "Parent rule")
        find_rule(connection, home, parent)
    actions = parse_actions(connection, home, data.get("actions"), "action_name", RULE_ACTIONS)
    if rule_id is None:
        result = connection.execute(
            """INSERT INTO automation_rules(home_id,parent_rule_id,rule_name,condition_description,enabled)
               VALUES(?,?,?,?,?)""", (home, parent, name, condition, enabled)
        )
        rule_id = result.lastrowid
    else:
        connection.execute(
            """UPDATE automation_rules SET parent_rule_id=?,rule_name=?,condition_description=?,enabled=?
               WHERE rule_id=?""", (parent, name, condition, enabled, rule_id)
        )
        connection.execute("DELETE FROM rule_actions WHERE rule_id=?", (rule_id,))
    connection.executemany(
        "INSERT INTO rule_actions(rule_id,action_no,device_id,action_name) VALUES(?,?,?,?)",
        [(rule_id, *action) for action in actions],
    )
    return {"rule_id": rule_id}


def remove_rule(connection, home, rule_id):
    find_rule(connection, home, rule_id)
    archived = connection.execute(
        "SELECT 1 FROM rule_runs WHERE rule_id=? LIMIT 1", (rule_id,)
    ).fetchone() is not None
    if archived:
        connection.execute("UPDATE automation_rules SET archived_at=?,enabled=0 WHERE rule_id=?", (now(), rule_id))
        connection.execute("UPDATE automation_rules SET parent_rule_id=NULL WHERE parent_rule_id=?", (rule_id,))
    else:
        connection.execute("DELETE FROM automation_rules WHERE rule_id=?", (rule_id,))
    return {"archived": archived}


def run_rule(connection,home,rule_id,user_id):
    rule=find_rule(connection,home,rule_id)
    if not rule["enabled"]:
        raise RequestError("Enable this rule before running it",409)
    actions=rows(connection, """SELECT a.device_id,a.action_name,d.enabled,d.connection_status,r.home_id
                                FROM rule_actions a JOIN devices d USING(device_id)
                                JOIN rooms r USING(room_id) WHERE a.rule_id=? ORDER BY a.action_no""",(rule_id,))
    if not actions:
        raise RequestError("This rule has no device actions",409)
    if any(action["home_id"]!=home for action in actions):
        raise RequestError("An action targets a different home",403)
    if any(not action["enabled"] for action in actions):
        raise RequestError("An action targets a disabled device",409)

    if any(a["action_name"] != "NOTIFY" and a["connection_status"] == "OFFLINE" for a in actions):
        raise RequestError("A rule action targets an offline device",409)

    failure=None
    when=now()
    connection.execute("SAVEPOINT manual_rule_actions")
    try:
        for action in actions:
            operation=action["action_name"]
            device=action["device_id"]
            if operation=="NOTIFY":
                changed=connection.execute(
                    """INSERT INTO alerts(device_id,alert_type_id,severity,message,created_at)
                       SELECT ?,alert_type_id,default_severity,?,? FROM alert_types WHERE type_code='RULE_NOTIFICATION'""",
                    (device,rule["rule_name"]+" requested a notification",when),
                )
                if not changed.rowcount:
                    raise RequestError("The notification type is missing",409)
            else:
                connection.execute("UPDATE devices SET power_state=? WHERE device_id=?",
                                   ("ON" if operation=="TURN_ON" else "OFF",device))
    except (IntegrityError,RequestError) as error:
        failure=str(error)
        connection.execute("ROLLBACK TO manual_rule_actions")
    connection.execute("RELEASE manual_rule_actions")
    result="FAILED" if failure is not None else "SUCCESS"
    run_id=connection.execute(
        """INSERT INTO rule_runs(rule_id,triggered_at,result,trigger_source,executed_by,failure_reason)
           VALUES(?,?,?,'MANUAL',?,?)""",(rule_id,when,result,user_id,failure),
    ).lastrowid
    return {"run_id":run_id,"result":result,"error":failure,"actions":len(actions) if failure is None else 0}
