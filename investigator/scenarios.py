"""The labelled incidents used as a benchmark.

Every scenario names one fault, the service it lives in and, when a change caused
it, what that change looked like. The agent never sees this file's labels: it only
sees the telemetry that `simulator.py` produces from them.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace

SERVICES = ("gateway", "catalog", "checkout", "payments", "worker", "db", "cache")

CATEGORIES = {
    "connection_leak": "Code takes database connections and does not return them, so the pool runs dry.",
    "slow_query": "A query became expensive (for example a lost index) and overloads the database.",
    "bad_config": "A wrong configuration value: address, timeout, limit or similar. The service is the one whose setting is wrong.",
    "expired_certificate": "A TLS certificate passed its expiry date, so callers refuse to connect. The service is the one whose certificate expired.",
    "provider_outage": "An external third-party provider is failing on its own side.",
    "memory_leak": "A service's memory grows until it is killed and restarted, again and again.",
    "disk_full": "A disk ran out of space, so writes fail.",
    "cache_down": "The cache server itself is unavailable, pushing its load to the database.",
    "traffic_spike": "Far more requests than usual arrived and overloaded the system.",
    "code_bug": "A logic error makes certain requests fail. Only if no more specific category fits.",
    "bad_credentials": "A service's password or key is rejected.",
    "consumer_stalled": "The background worker stopped processing, so the queue keeps growing.",
    "retry_storm": "Aggressive retries multiply a small failure into a self-inflicted overload.",
}

FIXES = {
    "rollback_change": "Undo a specific change (needs change_id).",
    "restart_service": "Restart the service.",
    "renew_certificate": "Issue and install a new certificate.",
    "restore_credentials": "Put a working password or key back in place.",
    "free_disk_space": "Delete or move data to free disk space.",
    "scale_out": "Add capacity.",
    "failover_provider": "Switch to the backup external provider.",
}


@dataclass(frozen=True)
class Change:
    service: str
    kind: str  # deploy | config | migration | secret
    title: str
    diff: str


@dataclass(frozen=True)
class Scenario:
    id: str
    category: str
    service: str
    mode: str  # which concrete version of the fault the simulator applies
    onset: int  # minute at which the fault starts
    fixes: tuple[str, ...]
    change: Change | None = None
    decoy_gap: int = 25  # minutes between the nearest unrelated change and the onset
    seed: int = 0
    public_id: str = ""  # neutral name shown to the agent, so the id gives nothing away

    @property
    def split(self) -> str:
        """Variant 'a' of each fault is for development; 'b' and 'c' are held out."""
        return "dev" if self.id.endswith("a") else "test"


_DEFS: list[tuple[str, str, str, tuple[str, ...], list[tuple[str, Change | None]]]] = []


def _add(prefix: str, category: str, fixes: tuple[str, ...], variants: list) -> None:
    _DEFS.append((prefix, category, "", fixes, variants))


_add("leak", "connection_leak", ("rollback_change",), [
    ("checkout", "leak", Change("checkout", "deploy", "Refactor order repository", """\
--- a/checkout/orders/repository.py
+++ b/checkout/orders/repository.py
@@ def save_order(order):
-    with pool.connection() as conn:
-        conn.execute(INSERT_ORDER, order.row())
+    conn = pool.getconn()
+    conn.execute(INSERT_ORDER, order.row())
+    if order.is_gift:
+        return order.id
+    pool.putconn(conn)
     return order.id""")),
    ("catalog", "leak", Change("catalog", "deploy", "Add related products to search", """\
--- a/catalog/search.py
+++ b/catalog/search.py
@@ def search(term):
     rows = run_search(term)
+    conn = pool.getconn()
+    related = conn.execute(RELATED, [r.id for r in rows]).fetchall()
+    if not related:
+        return rows
+    pool.putconn(conn)
+    return merge(rows, related)
-    return rows""")),
    ("payments", "leak", Change("payments", "deploy", "Store payment receipts", """\
--- a/payments/ledger.py
+++ b/payments/ledger.py
@@ def record(payment):
+    conn = pool.getconn()
+    try:
+        conn.execute(INSERT_RECEIPT, payment.row())
+    except UniqueViolation:
+        return None
+    pool.putconn(conn)""")),
])

_add("slow", "slow_query", ("rollback_change",), [
    ("db", "orders", Change("db", "migration", "Clean up indexes on orders", """\
-- 0142_cleanup_orders_indexes.sql
DROP INDEX CONCURRENTLY idx_orders_status;
DROP INDEX CONCURRENTLY idx_orders_customer_id;""")),
    ("db", "products", Change("db", "migration", "Change products.name column type", """\
-- 0143_products_name_type.sql
ALTER TABLE products ALTER COLUMN name TYPE text;
DROP INDEX idx_products_name_trgm;
-- TODO: recreate index after the type change""")),
    ("db", "orders", Change("db", "migration", "Merge customer tables", """\
-- 0151_merge_customers.sql
ALTER TABLE orders RENAME COLUMN customer_id TO account_id;
CREATE VIEW customer_orders AS
  SELECT * FROM orders o JOIN accounts a ON lower(a.ref) = lower(o.account_id::text);""")),
])

_add("conf", "bad_config", ("rollback_change",), [
    ("payments", "provider_host", Change("payments", "config", "Move provider settings to the new config file", """\
--- a/payments/settings.yaml
+++ b/payments/settings.yaml
-provider_url: https://api.paygate.example
+provider_url: https://api.pay-gate.example
 provider_timeout_ms: 2000""")),
    ("catalog", "cache_host", Change("catalog", "config", "Rename internal hosts", """\
--- a/catalog/settings.yaml
+++ b/catalog/settings.yaml
-cache_host: cache.internal
+cache_host: cache-01.internal
 cache_ttl_s: 600""")),
    ("checkout", "timeout", Change("checkout", "config", "Use seconds in timeout settings", """\
--- a/checkout/settings.yaml
+++ b/checkout/settings.yaml
-payments_timeout_ms: 3000
+payments_timeout_ms: 3
 max_items: 100""")),
])

_add("cert", "expired_certificate", ("renew_certificate",), [
    ("payments", "cert", None), ("catalog", "cert", None), ("checkout", "cert", None),
])

_add("prov", "provider_outage", ("failover_provider",), [
    ("payments", "503", None), ("payments", "timeout", None), ("payments", "partial", None),
])

_add("mem", "memory_leak", ("rollback_change",), [
    ("catalog", "mem", Change("catalog", "deploy", "Keep recent searches for suggestions", """\
--- a/catalog/search.py
+++ b/catalog/search.py
+RECENT = {}
@@ def search(term, session):
     rows = run_search(term)
+    RECENT[(session, time.time())] = rows
     return rows""")),
    ("checkout", "mem", Change("checkout", "deploy", "Add audit trail for baskets", """\
--- a/checkout/audit.py
+++ b/checkout/audit.py
+_events = []
+def track(event):
+    _events.append(copy.deepcopy(event))
+    if len(_events) > MAX and flush():
+        _events.clear()
+def flush():
+    return False  # wired up in the next release""")),
    ("payments", "mem", Change("payments", "deploy", "Reuse HTTP sessions per customer", """\
--- a/payments/client.py
+++ b/payments/client.py
+_sessions = {}
+def session_for(request_id):
+    if request_id not in _sessions:
+        _sessions[request_id] = build_session(buffer_mb=1)
+    return _sessions[request_id]""")),
])

_add("disk", "disk_full", ("free_disk_space",), [
    ("db", "db_disk", None), ("worker", "worker_disk", None), ("db", "db_disk", None),
])

_add("cache", "cache_down", ("restart_service",), [
    ("cache", "refused", None), ("cache", "loading", None), ("cache", "refused", None),
])

_add("load", "traffic_spike", ("scale_out",), [
    ("gateway", "campaign", None), ("gateway", "crawler", None), ("gateway", "campaign", None),
])

_add("bug", "code_bug", ("rollback_change",), [
    ("checkout", "coupon", Change("checkout", "deploy", "Simplify discount code", """\
--- a/checkout/pricing.py
+++ b/checkout/pricing.py
@@ def total(basket):
-    discount = basket.coupon.percent if basket.coupon else 0
+    discount = basket.coupon.rule.percent
     return basket.subtotal * (100 - discount) / 100""")),
    ("catalog", "image", Change("catalog", "deploy", "Serve smaller product images", """\
--- a/catalog/views.py
+++ b/catalog/views.py
@@ def product_card(p):
-    "image": p.images[0].url if p.images else PLACEHOLDER,
+    "image": resize_url(p.images[0].url, width=320),""")),
    ("payments", "currency", Change("payments", "deploy", "Support more currencies", """\
--- a/payments/money.py
+++ b/payments/money.py
@@ def to_minor_units(amount, currency):
-    return int(amount * 100)
+    return int(amount * 10 ** EXPONENT[currency])
+EXPONENT = {"USD": 2, "EUR": 2, "GBP": 2, "JPY": 0}""")),
])

_add("cred", "bad_credentials", ("restore_credentials",), [
    ("checkout", "cred", Change("checkout", "secret", "Scheduled rotation: checkout_svc database password", """\
secret/checkout/db_password  version 7 -> 8
rotated-by: security-bot
consumers notified: (none registered)""")),
    ("payments", "cred", None),
    ("catalog", "cred", Change("catalog", "secret", "Scheduled rotation: catalog_svc database password", """\
secret/catalog/db_password  version 3 -> 4
rotated-by: security-bot
consumers notified: (none registered)""")),
])

_add("queue", "consumer_stalled", ("restart_service", "rollback_change"), [
    ("worker", "poison", None),
    ("worker", "deadlock", Change("worker", "deploy", "Send emails in parallel", """\
--- a/worker/mailer.py
+++ b/worker/mailer.py
@@ def handle(msg):
-    send(msg)
+    with outbox_lock:
+        pool.submit(send, msg).result()
@@ def send(msg):
+    with outbox_lock:
+        smtp.send(msg)""")),
    ("worker", "silent", None),
])

_add("retry", "retry_storm", ("rollback_change",), [
    ("payments", "retry", Change("payments", "deploy", "Make provider calls more reliable", """\
--- a/payments/client.py
+++ b/payments/client.py
-MAX_ATTEMPTS = 3
-BACKOFF = exponential(base=0.5)
+MAX_ATTEMPTS = 10
+BACKOFF = None""")),
    ("payments", "retry", Change("payments", "config", "Tune provider client", """\
--- a/payments/settings.yaml
+++ b/payments/settings.yaml
-provider_max_attempts: 3
-provider_backoff_ms: 500
+provider_max_attempts: 10
+provider_backoff_ms: 0""")),
    ("payments", "retry", Change("payments", "deploy", "Switch HTTP client library", """\
--- a/payments/client.py
+++ b/payments/client.py
-from tenacity import retry, stop_after_attempt, wait_exponential
-@retry(stop=stop_after_attempt(3), wait=wait_exponential())
+@retry_until_ok(limit=10)
 def charge(payload):""")),
])


def _build() -> dict[str, Scenario]:
    out: dict[str, Scenario] = {}
    for n, (prefix, category, _, fixes, variants) in enumerate(_DEFS):
        for k, (service, mode, change) in enumerate(variants):
            sid = f"{prefix}-{'abc'[k]}"
            usable = tuple(f for f in fixes if f != "rollback_change" or change)
            out[sid] = Scenario(
                id=sid, category=category, service=service, mode=mode,
                onset=38 + (n * 7 + k * 5) % 18, fixes=usable, change=change,
                # 'c' variants hide a misleading, unrelated deploy right before the failure
                decoy_gap=(25, 12, 2)[k], seed=1000 + n * 10 + k,
            )
    return out


SCENARIOS = _build()


def _name_publicly() -> dict[str, Scenario]:
    ids = list(SCENARIOS)
    random.Random(7).shuffle(ids)
    for number, sid in enumerate(ids, start=101):
        SCENARIOS[sid] = replace(SCENARIOS[sid], public_id=f"INC-{number}")
    return {s.public_id: s for s in sorted(SCENARIOS.values(), key=lambda s: s.public_id)}


BY_PUBLIC_ID = _name_publicly()
