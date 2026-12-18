"""A simulated online shop that really degrades when a fault is applied.

Symptoms are not written by hand. Each minute, requests flow through
gateway -> catalog / checkout -> payments / db / cache / worker, and the fault only
changes one mechanism (a pool, an index, a certificate...). Slow databases fill
connection pools, a dead cache overloads the database, retries trip rate limits.
So the loudest symptom is often far from the cause, as in real systems.

Runs are deterministic for a given scenario.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .scenarios import SERVICES, Change, Scenario

START = datetime(2026, 3, 10, 13, 0, 0)
POOL = 20
SCALE = 20  # one simulated request stands for this many real ones
DB_CAPACITY = 1300.0
MEMORY_LIMIT = 512
PROVIDER_LIMIT = 145
LEAK_RATE = 1.6

TOPOLOGY = {
    "gateway": ["catalog", "checkout"],
    "catalog": ["cache", "db"],
    "checkout": ["db", "payments", "worker"],
    "payments": ["db", "paygate (external provider)"],
    "worker": ["smtp (external)"],
    "db": [],
    "cache": [],
}


def stamp(minute: float) -> str:
    return (START + timedelta(minutes=minute)).strftime("%H:%M:%S")


@dataclass
class Log:
    minute: float
    service: str
    level: str
    message: str

    def line(self) -> str:
        return f"{stamp(self.minute)} {self.level:<5} {self.service}: {self.message}"


@dataclass
class ChangeRecord:
    id: str
    minute: float
    change: Change


@dataclass
class Telemetry:
    """Everything an on-call engineer could look at. Contains no labels."""

    incident_id: str
    alert: str = ""
    alert_minute: int = 0
    now: int = 0
    logs: list[Log] = field(default_factory=list)
    metrics: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    changes: list[ChangeRecord] = field(default_factory=list)


DECOYS = [
    Change("gateway", "deploy", "Update footer links", "--- a/gateway/footer.html\n+++ b/gateway/footer.html\n-<a href=/help>Help</a>\n+<a href=/support>Support</a>"),
    Change("catalog", "deploy", "Fix typo in category names", '--- a/catalog/labels.py\n+++ b/catalog/labels.py\n-"Accesories"\n+"Accessories"'),
    Change("checkout", "deploy", "Add unit tests for address form", "--- /dev/null\n+++ b/checkout/tests/test_address.py\n+def test_postcode_is_trimmed():\n+    assert clean(' 10115 ') == '10115'"),
    Change("payments", "deploy", "Rename log field", '--- a/payments/log.py\n+++ b/payments/log.py\n-log.info("charged", id=pid)\n+log.info("charged", payment_id=pid)'),
    Change("worker", "config", "Change email sender name", '--- a/worker/settings.yaml\n+++ b/worker/settings.yaml\n-from_name: Shop\n+from_name: Shop Team'),
    Change("db", "config", "Raise log retention", "--- a/db/postgresql.conf\n+++ b/db/postgresql.conf\n-log_rotation_age = 1d\n+log_rotation_age = 7d"),
    Change("gateway", "config", "Allow new mobile app version", '--- a/gateway/settings.yaml\n+++ b/gateway/settings.yaml\n-allowed_apps: ["5.1"]\n+allowed_apps: ["5.1", "5.2"]'),
]

BACKGROUND = [
    ("payments", "WARN", "TLS certificate for payments.internal expires in 24 days"),
    ("db", "WARN", "disk usage at 61%, consider cleaning old partitions"),
    ("catalog", "WARN", "slow request: 812 ms for GET /search"),
    ("checkout", "WARN", "payments call failed once, retry succeeded"),
    ("gateway", "WARN", "client closed connection before response"),
    ("worker", "WARN", "email to invalid address dropped"),
    ("cache", "INFO", "background save completed"),
    ("db", "INFO", "automatic vacuum of table \"shop.sessions\" completed"),
    ("checkout", "WARN", "coupon expired, ignoring it"),
    ("payments", "ERROR", "card declined by issuer: insufficient funds"),
]


def simulate(sc: Scenario, fix: tuple[str, str | None] | None = None, after: int = 8) -> Telemetry:
    """Run the shop. `fix` is (action, change_id); it is applied at `now` and, if it is
    the right one, the fault ends. `after` is how many minutes follow the alert."""
    first = _run(sc, 95, None)
    alert_minute, alert = _find_alert(first)
    now = alert_minute + after
    if fix is None:
        _cut(first, now)
        first.alert, first.alert_minute, first.now = alert, alert_minute, now
        return first
    works = fix_resolves(sc, first, *fix)
    result = _run(sc, now + 20, now if works else None)
    result.alert, result.alert_minute, result.now = alert, alert_minute, now + 20
    _cut(result, now + 20)
    return result


def fix_resolves(sc: Scenario, tel: Telemetry, action: str, change_id: str | None) -> bool:
    if action not in sc.fixes:
        return False
    return action != "rollback_change" or change_id == culprit_id(sc, tel)


def culprit_id(sc: Scenario, tel: Telemetry) -> str | None:
    if sc.change is None:
        return None
    return next(c.id for c in tel.changes if c.change == sc.change)


def _cut(tel: Telemetry, now: int) -> None:
    tel.logs = sorted((x for x in tel.logs if x.minute < now), key=lambda x: x.minute)
    for series in tel.metrics.values():
        for name in series:
            series[name] = series[name][:now]


def _find_alert(tel: Telemetry) -> tuple[int, str]:
    gw, worker = tel.metrics["gateway"], tel.metrics["worker"]
    for t in range(31, len(gw["error_pct"])):
        if min(gw["error_pct"][t - 1 : t + 1]) > 4:
            return t, f"Shop error rate is {gw['error_pct'][t]:.0f}% (normal: under 1%)."
        if min(gw["p95_ms"][t - 1 : t + 1]) > 1500:
            return t, f"Shop is slow: p95 response time is {gw['p95_ms'][t]:.0f} ms (normal: about 300 ms)."
        if worker["queue_depth"][t] > 2500:
            return t, f"Customers are not getting order emails. {worker['queue_depth'][t]:.0f} jobs are waiting (normal: under 100)."
    raise RuntimeError(f"{tel.incident_id}: the fault never raised an alert")


def _changes(sc: Scenario, rng: random.Random) -> list[ChangeRecord]:
    decoys = rng.sample([d for d in DECOYS if not sc.change or d.service != sc.change.service], 3)
    items = [(sc.onset - sc.decoy_gap, decoys[0]), (rng.randint(2, 9), decoys[1]),
             (rng.randint(-40, -5), decoys[2])]
    if sc.change:
        lead = {"mem": 1, "retry": 4}.get(sc.mode, 1)
        items.append((sc.onset - lead, sc.change))
    items.sort(key=lambda x: x[0])
    base = rng.randint(2100, 8800)
    return [ChangeRecord(f"CHG-{base + i * 3}", m, c) for i, (m, c) in enumerate(items)]


def _p95(values: list[float]) -> float:
    return sorted(values)[int(len(values) * 0.95)] if values else 0.0


def _run(sc: Scenario, minutes: int, fixed_at: int | None) -> Telemetry:
    rng = random.Random(sc.seed)
    tel = Telemetry(sc.public_id, changes=_changes(sc, rng))
    cat, svc, mode = sc.category, sc.service, sc.mode

    def log(t: float, service: str, level: str, message: str) -> None:
        tel.logs.append(Log(t + rng.random() * 0.98, service, level, message))

    def metric(service: str, **values: float) -> None:
        series = tel.metrics.setdefault(service, {})
        for name, value in values.items():
            series.setdefault(name, []).append(round(float(value), 1))

    for rec in tel.changes:
        if rec.change.kind in ("deploy", "config") and rec.minute >= 0:
            tel.logs.append(Log(rec.minute, rec.change.service, "INFO", f"started, {rec.change.kind} {rec.id} active"))

    # state that carries over from one minute to the next
    leaked = 0.0
    warm = 0.92  # share of catalog lookups found in the cache
    db_backlog = 0.0
    memory = {s: 250.0 + rng.random() * 60 for s in SERVICES}
    down_until = dict.fromkeys(SERVICES, -1.0)
    restarts = dict.fromkeys(SERVICES, 0)
    queue = 40.0
    worker_disk, db_disk = 44.0, 61.0
    provider_calls = 45.0

    for t in range(minutes):
        age = t - sc.onset
        active = age >= 0 and (fixed_at is None or t < fixed_at)
        just_fixed = fixed_at is not None and t == fixed_at

        def on(category: str, at: str | None = None, m: str | None = None, live: bool = active) -> bool:
            return live and cat == category and at in (None, svc) and m in (None, mode)

        # --- traffic ---------------------------------------------------------
        load = 1.0 + 0.1 * rng.uniform(-1, 1)
        if on("traffic_spike"):
            load *= min(7.0, 2.5 + 1.5 * age)
        n = int(120 * load)
        browse = int(n * 0.65)
        orders = n - browse

        # --- cache -----------------------------------------------------------
        cache_up = not on("cache_down")
        cache_reachable = cache_up and not on("bad_config", m="cache_host")
        if not cache_reachable:
            warm = 0.0
        elif on("bad_credentials", "catalog"):
            warm *= 0.85  # entries expire and cannot be refilled
        else:
            warm = min(0.92, warm + 0.25)
        if on("cache_down"):
            for _ in range(3):
                log(t, "cache", "ERROR", "LOADING dataset in memory, not accepting commands, 0% done, load keeps restarting"
                    if mode == "loading" else "process exited with signal 11 (segmentation fault), restart failed")

        # --- database --------------------------------------------------------
        miss = browse * (1 - warm)
        product_cost = 6 * (14 if on("slow_query", m="products") else 1)
        order_cost = 14 if on("slow_query", m="orders") else 1
        work = miss * 3 * product_cost + orders * 5 * order_cost + 60
        db_cpu = work / DB_CAPACITY
        db_backlog = min(4.0, max(0.0, db_backlog + db_cpu - 1))
        query_ms = 8 / (1 - 0.85 * min(db_cpu, 1)) + db_backlog * 260
        if on("disk_full", "db") or (cat == "disk_full" and svc == "db" and age > -30 and not (fixed_at and t >= fixed_at)):
            db_disk = min(100.0, 100 + age * 1.3)
        elif just_fixed:
            db_disk = 55.0
        disk_blocked = on("disk_full", "db")
        if cat == "disk_full" and svc == "db" and -6 < age < 0:
            log(t, "db", "WARN", f"disk usage at {db_disk:.0f}%")
        if disk_blocked:
            for _ in range(2):
                log(t, "db", "ERROR", "could not extend file \"base/16384/2619\": No space left on device")
        slow_table = {"orders": "SELECT * FROM orders WHERE customer_id = $1", "products": "SELECT * FROM products WHERE name % $1"}
        if on("slow_query"):
            for _ in range(4):
                log(t, "db", "WARN", f"duration: {query_ms * rng.uniform(3, 5):.0f} ms  plan: Seq Scan  statement: {slow_table[mode]}")
        elif db_cpu > 1:
            for _ in range(2):
                log(t, "db", "WARN", f"duration: {query_ms * rng.uniform(1, 2):.0f} ms  plan: Index Scan  statement: {rng.choice(list(slow_table.values()))}")

        # --- memory ----------------------------------------------------------
        for s in ("gateway", "catalog", "checkout", "payments", "worker"):
            memory[s] += rng.uniform(-3, 3)
        if on("memory_leak") and t >= down_until[svc]:
            memory[svc] += 48
            if memory[svc] > MEMORY_LIMIT:
                log(t, svc, "ERROR", "killed by kernel: out of memory (limit 512 MB)")
                tel.logs.append(Log(t + 2.99, svc, "INFO", "started"))
                restarts[svc] += 1
                down_until[svc] = t + 3
                memory[svc] = 180.0
        if just_fixed and cat == "memory_leak":
            memory[svc], down_until[svc] = 270.0, -1

        # --- connection pools ------------------------------------------------
        if on("connection_leak"):
            leaked = min(POOL, leaked + LEAK_RATE)
        elif just_fixed:
            leaked = 0.0
        rates = {"catalog": miss, "checkout": orders, "payments": orders}
        queries = {"catalog": 3, "checkout": 4, "payments": 1}
        pool_used, pool_fail = {}, {}
        for s, per_minute in rates.items():
            want = 2 + per_minute * SCALE / 60 * queries[s] * query_ms / 1000 + (leaked if s == svc else 0)
            pool_used[s] = min(POOL, want)
            free = POOL - (leaked if s == svc else 0)
            need = want - (leaked if s == svc else 0)
            pool_fail[s] = 0.0 if want < POOL else min(0.97, 1 - max(0, free) / need)

        stats = {s: {"lat": [], "err": 0, "n": 0} for s in ("gateway", "catalog", "checkout", "payments")}
        calls_this_minute = 0
        throttled = provider_calls > PROVIDER_LIMIT

        def record(s: str, ms: float, ok: bool) -> None:
            stats[s]["lat"].append(ms)
            stats[s]["n"] += 1
            stats[s]["err"] += not ok

        def database(s: str) -> tuple[bool, float]:
            """One service's database work: (ok, milliseconds)."""
            if on("bad_credentials", s):
                log(t, s, "ERROR", f"database login failed: password authentication failed for user \"{s}_svc\"")
                return False, 12
            if rng.random() < pool_fail[s]:
                log(t, s, "ERROR", f"timeout after 3000 ms waiting for a database connection (pool size {POOL}, in use {POOL})")
                return False, 3000
            return True, queries[s] * query_ms * rng.uniform(0.7, 1.5)

        def reachable(caller: str, target: str) -> bool:
            if on("expired_certificate", target):
                log(t, caller, "ERROR", f"TLS handshake with {target}.internal failed: certificate has expired")
                return False
            if t < down_until[target]:
                log(t, caller, "ERROR", f"connection to {target}.internal refused")
                return False
            return True

        def provider() -> tuple[bool, float]:
            nonlocal calls_this_minute
            spent = 0.0
            attempts = 10 if on("retry_storm") else 3
            for _ in range(attempts):
                calls_this_minute += 1
                if on("bad_config", m="provider_host"):
                    log(t, "payments", "ERROR", "cannot resolve host api.pay-gate.example: name or service not known")
                    return False, spent + 20
                if throttled and rng.random() > 30 / provider_calls:
                    log(t, "payments", "WARN", "paygate answered 429 Too Many Requests")
                    spent += 40
                    continue
                blip = on("retry_storm") and 2 <= age <= 4 and rng.random() < 0.85
                if blip or (on("provider_outage", m="503")) or (on("provider_outage", m="partial") and rng.random() < 0.75):
                    log(t, "payments", "ERROR", "paygate answered 503 Service Unavailable")
                    spent += 90
                    continue
                if on("provider_outage", m="timeout"):
                    log(t, "payments", "ERROR", "no answer from paygate within 2000 ms")
                    spent += 2000
                    continue
                return True, spent + rng.uniform(110, 260)
            log(t, "payments", "ERROR", f"charge failed: gave up after {attempts} attempts")
            return False, spent

        # --- requests --------------------------------------------------------
        crowded = max(0.0, load - 4) * 0.06
        for i in range(n):
            ok, ms = True, rng.uniform(8, 25)
            if rng.random() < crowded:
                log(t, "gateway", "ERROR", "503 returned: all workers busy")
                record("gateway", ms, False)
                continue
            target = "catalog" if i < browse else "checkout"
            if not reachable("gateway", target):
                record("gateway", ms, False)
                log(t, "gateway", "ERROR", f"502 returned for {'GET /search' if target == 'catalog' else 'POST /checkout'}")
                continue
            inner = rng.uniform(15, 60)
            if target == "catalog":
                hit = rng.random() < warm
                if not cache_reachable and rng.random() < 0.15:
                    log(t, "catalog", "WARN", "cannot resolve host cache-01.internal, reading from database instead" if cache_up
                        else "cache.internal:6379 connection refused, reading from database instead")
                if not hit:
                    ok, spent = database("catalog")
                    inner += spent
                if ok and on("code_bug", "catalog") and rng.random() < 0.16:
                    log(t, "catalog", "ERROR", "unhandled IndexError: list index out of range at catalog/views.py in product_card")
                    ok = False
            else:
                ok, spent = database("checkout")
                inner += spent
                if ok and disk_blocked:
                    log(t, "checkout", "ERROR", "could not save order: database refused the write (53100)")
                    ok = False
                if ok and on("code_bug", "checkout") and rng.random() < 0.6:
                    log(t, "checkout", "ERROR", "unhandled AttributeError: 'NoneType' object has no attribute 'rule' at checkout/pricing.py in total")
                    ok = False
                if ok and reachable("checkout", "payments"):
                    ok, pay = database("payments")
                    if ok and on("code_bug", "payments") and rng.random() < 0.3:
                        log(t, "payments", "ERROR", f"unhandled KeyError: '{rng.choice(['INR', 'BRL', 'CAD'])}' at payments/money.py in to_minor_units")
                        ok = False
                    if ok:
                        ok, charge = provider()
                        pay += charge
                    record("payments", pay + 10, ok)
                    if ok and on("bad_config", m="timeout"):
                        log(t, "checkout", "ERROR", "payments did not answer within 3 ms, giving up")
                        ok, pay = False, 3
                    elif pay > 3000:
                        log(t, "checkout", "ERROR", "payments did not answer within 3000 ms, giving up")
                        ok, pay = False, 3000
                    inner += pay
                else:
                    ok = False
                if ok:
                    queue += SCALE
            record(target, inner, ok)
            if not ok:
                log(t, "gateway", "ERROR", f"500 returned for {'GET /search' if target == 'catalog' else 'POST /checkout'}")
            elif inner > 5000:
                log(t, "gateway", "ERROR", f"504 returned: {target} did not answer within 5000 ms")
                ok, inner = False, 5000
            elif rng.random() < 0.03:
                agent = "PriceCrawler/2.1" if on("traffic_spike", m="crawler") and rng.random() < 0.8 else rng.choice(["Mozilla/5.0", "ShopApp/5.2"])
                ref = " ref=newsletter-spring-sale" if on("traffic_spike", m="campaign") and rng.random() < 0.7 else ""
                log(t, "gateway", "INFO", f"200 {'GET /search' if target == 'catalog' else 'POST /checkout'} {inner + ms:.0f} ms agent={agent}{ref}")
            record("gateway", inner + ms, ok)
        provider_calls = float(max(1, calls_this_minute))

        # --- worker ----------------------------------------------------------
        if cat == "disk_full" and svc == "worker" and age > -30 and not (fixed_at and t >= fixed_at):
            worker_disk = min(100.0, 100 + age * 1.8)
        elif just_fixed:
            worker_disk = 35.0
        stalled = on("consumer_stalled") or on("disk_full", "worker")
        done = 0.0 if stalled else min(queue, 1500 * rng.uniform(0.9, 1.1))
        queue -= done
        if on("disk_full", "worker"):
            for _ in range(3):
                log(t, "worker", "ERROR", "cannot write /var/spool/mail/outgoing: No space left on device, job put back")
        if on("consumer_stalled", m="poison"):
            for _ in range(5):
                log(t, "worker", "ERROR", "job 88213 failed: cannot decode payload, putting it back at the front of the queue")
        if on("consumer_stalled", m="deadlock") and age < 2:
            log(t, "worker", "INFO", "processing job, waiting for outbox_lock")
        if not stalled and t % 5 == 0:
            log(t, "worker", "INFO", f"processed {done:.0f} jobs in the last minute")

        # --- everyday noise --------------------------------------------------
        for _ in range(2):
            log(t, *rng.choice(BACKGROUND))

        # --- metrics ---------------------------------------------------------
        for s, st in stats.items():
            served = max(1, st["n"])
            extra = {"db_pool_in_use": round(pool_used[s])} if s in pool_used else {}
            if s == "payments":
                extra["provider_calls_per_min"] = calls_this_minute * SCALE
            metric(s, requests_per_min=st["n"] * SCALE, error_pct=100 * st["err"] / served, p95_ms=_p95(st["lat"]),
                   cpu_pct=min(100, 18 * st["n"] / {"gateway": 120, "catalog": 78}.get(s, 42) + rng.uniform(0, 6)),
                   memory_mb=memory[s], restarts=restarts[s], **extra)
        metric("db", queries_per_min=(miss * 3 + orders * 5) * SCALE, avg_query_ms=query_ms,
               cpu_pct=min(100, 100 * db_cpu + rng.uniform(0, 3)), disk_used_pct=db_disk)
        metric("cache", up=int(cache_up), hit_pct=100 * warm if cache_reachable else 0,
               requests_per_min=browse * SCALE if cache_reachable else 0, memory_mb=410 if cache_up else 0)
        metric("worker", queue_depth=queue, processed_per_min=done, memory_mb=memory["worker"],
               cpu_pct=2 if stalled else 22 + rng.uniform(0, 6), disk_used_pct=worker_disk)
    return tel
