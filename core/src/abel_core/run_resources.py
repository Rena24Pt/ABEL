"""Fixture-only limits. Each attempt has one potentially priced submission."""

from dataclasses import dataclass

from abel_core.desk_store import MAX_AGENTS, DeskError

DAY = 86_400_000  # UTC milliseconds


@dataclass(frozen=True)
class Limits:
    daily: int = 200
    profile: int = 200
    per_run: int = 200

    def __post_init__(self):
        if any(type(n) is not int or not 0 <= n <= 1_000_000 for n in vars(self).values()):
            raise ValueError("Invalid synthetic budget.")


def budgets(run, role, limits):
    return (("daily", limits.daily), ("profile:" + role, limits.profile), ("run:" + run, limits.per_run))


def slots(db):
    used = {row[0] for row in db.execute(
        "SELECT resource FROM run_reservations WHERE kind='slot' AND state!='released'")}
    manual = db.execute("SELECT count(*) FROM terminals WHERE ended IS NULL AND kind='agent'").fetchone()[0]
    return used, manual + len(used)


def reserved(db, key, scope, limits):
    money = db.execute("""SELECT resource,maximum FROM run_reservations
                          WHERE run=? AND attempt=? AND kind='money'""", key)
    if dict(money) != {name: scope.maximum for name, _ in budgets(key[0], scope.role, limits)}:
        return False
    if scope.role == "cloud":
        return True
    live = dict(db.execute("""SELECT kind,resource FROM run_reservations WHERE run=? AND attempt=?
                              AND kind!='money' AND state='reserved'""", key))
    return "slot" in live and live.get("checkout") == scope.checkout and slots(db)[1] <= MAX_AGENTS


def affordable(db, run, scope, limits, now, *, additional):
    for key, cap in budgets(run, scope.role, limits):
        # Unsettled liabilities follow the operation across midnight. A Run
        # ceiling spans days. Any excess freezes the shared account.
        spent, excess = db.execute("""
            SELECT coalesce(sum(coalesce(charged,maximum)),0), max(charged>maximum)
            FROM run_reservations WHERE kind='money' AND resource=?
            AND (charged IS NULL OR charged>maximum OR day=? OR resource LIKE 'run:%')
        """, (key, now // DAY)).fetchone()
        if excess or spent + additional > cap:
            return False
    return True


def reserve(db, run, attempt, scope, limits, now):
    if not affordable(db, run, scope, limits, now, additional=scope.maximum):
        raise DeskError("budget_exceeded", "Insufficient synthetic budget.")
    args = (run, attempt)
    for key, _ in budgets(run, scope.role, limits):
        db.execute("""INSERT INTO run_reservations(run,attempt,kind,resource,state,maximum,day)
                      VALUES(?,?,'money',?,'reserved',?,?)""", (*args, key, scope.maximum, now // DAY))
    if scope.role == "cloud":  # A competing synthetic priced call has no local process.
        return
    used, count = slots(db)
    if count >= MAX_AGENTS:
        raise DeskError("full", "All agent slots are reserved.")
    if db.execute("""SELECT 1 FROM run_reservations WHERE kind='checkout' AND resource=?
                     AND state!='released'""", (scope.checkout,)).fetchone():
        raise DeskError("busy_folder", "This fixture is still reserved.")
    slot = next(str(n) for n in range(MAX_AGENTS) if str(n) not in used)
    db.executemany("""INSERT INTO run_reservations(run,attempt,kind,resource,state)
                      VALUES(?,?,?,?,'reserved')""",
                   [(*args, "slot", slot), (*args, "checkout", scope.checkout)])


def release(db, key, kind, proof):
    db.execute("""UPDATE run_reservations SET state='released',proof=?
                  WHERE run=? AND attempt=? AND kind=? AND state!='released'""", (proof, *key, kind))


def settle(db, key, cents, proof, now):
    rows = db.execute("""SELECT charged,maximum FROM run_reservations
                         WHERE run=? AND attempt=? AND kind='money'""", key).fetchall()
    if len(rows) != 3 or any(row[0] not in (None, cents) for row in rows):
        raise DeskError("conflict", "Conflicting usage receipt.")
    if rows[0][0] is not None:
        return False
    db.execute("""UPDATE run_reservations SET charged=?,day=?,state='settled',proof=?
                  WHERE run=? AND attempt=? AND kind='money'""", (cents, now // DAY, proof, *key))
    return True
