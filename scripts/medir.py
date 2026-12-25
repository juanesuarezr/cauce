"""Measures the app with volume: 10,000 documents, 50,000 journal lines and 1,000 lab orders, all synthetic.

Uses a temporary data folder and leaves the result in docs/desempeno.json. Run: .venv/bin/python scripts/medir.py
"""

import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ |= {
    "CAUCE_DATA_DIR": os.environ.get("CAUCE_DATA_DIR") or tempfile.mkdtemp(prefix="cauce-medir-"),
    "DJANGO_SETTINGS_MODULE": "cauce.settings",
}
sys.path[:0] = [str(ROOT / "apps/server"), str(ROOT / "apps/desktop")]

import cauce_desktop  # noqa: E402

cauce_desktop.prepare()

from core.context import acting  # noqa: E402
from core.models import SearchEntry, User, search_text  # noqa: E402
from django.db import connection, transaction  # noqa: E402
from django.test import Client  # noqa: E402
from modules.files.models import Document  # noqa: E402
from modules.finance.models import Party  # noqa: E402
from modules.lab.models import ServiceOrder  # noqa: E402
from modules.ledger.models import Account, JournalEntry, JournalLine, Period  # noqa: E402
from modules.work.practice import open_practice  # noqa: E402

DOCS, ENTRIES, ORDERS, ROUNDS = 10_000, 25_000, 1_000, 30


def entries_of(org, rows):
    label = type(rows[0])._meta.label_lower
    SearchEntry.objects.bulk_create(
        [SearchEntry(org=org, model=label, object_id=r.pk, title=str(r)[:200], text=search_text(r)) for r in rows], 1000
    )


def seed(user):
    org = open_practice(user)
    today = date.today()
    with acting(org=org, user=user), transaction.atomic():
        parties = [
            Party(
                org=org, name=f"Proveedor Sintético {i}", nit=str(900_100_000 + i), is_supplier=True, is_customer=True
            )
            for i in range(200)
        ]
        Party.objects.bulk_create(parties)
        entries_of(org, parties)
        docs = [
            Document(
                org=org,
                issuer_nit=parties[i % 200].nit,
                issuer_name=parties[i % 200].name,
                number=f"FV-{i}",
                issue_date=today - timedelta(i % 700),
                subtotal=Decimal(100_000 + i),
                total=Decimal(119_000 + i),
                description=f"Servicio sintético {i}",
                semantic_key=f"bill:{parties[i % 200].nit}:FV{i}",
                status=("review" if i % 50 == 0 else "registered"),
            )
            for i in range(DOCS)
        ]
        Document.objects.bulk_create(docs, 1000)
        entries_of(org, docs)
        a, b = (
            Account.objects.filter(org=org, kind="cost").first(),
            Account.objects.filter(org=org, semantic="suppliers").get(),
        )
        days = [today - timedelta(d) for d in range(700)]
        periods = {
            (d.year, d.month): Period.objects.get_or_create(org=org, year=d.year, month=d.month)[0] for d in days
        }
        made = [
            JournalEntry(
                org=org,
                number=f"V-{i:06}",
                date=(d := days[i % 700]),
                memo=f"Asiento sintético {i}",
                period=periods[d.year, d.month],
                purpose="post",
                rule_version="1",
            )
            for i in range(ENTRIES)
        ]
        JournalEntry.objects.bulk_create(made, 1000)
        entries_of(org, made)
        lines = []
        for i, e in enumerate(made):
            value, party = Decimal(1_000 + i), parties[i % 200]
            lines += [
                JournalLine(org=org, entry=e, date=e.date, account=a, debit=value, party=party),
                JournalLine(org=org, entry=e, date=e.date, account=b, credit=value, party=party),
            ]
        JournalLine.objects.bulk_create(lines, 1000)
        orders = [
            ServiceOrder(
                org=org, number=f"OV-{i:05}", kind="external", party=parties[i % 200], date=days[i % 700], status="open"
            )
            for i in range(ORDERS)
        ]
        ServiceOrder.objects.bulk_create(orders)
        entries_of(org, orders)
    with connection.cursor() as c:
        c.execute("ANALYZE")
    return org


def cold_start():
    """From launching the process on the full database until it answers."""
    began = time.perf_counter()
    p = subprocess.Popen(  # noqa: S603
        [sys.executable, str(ROOT / "apps/desktop/cauce_desktop.py"), "--sin-ventana"],
        stdout=subprocess.PIPE,
        text=True,
    )
    p.stdout.readline()
    took = time.perf_counter() - began
    p.terminate()
    p.wait(20)
    return took


def main():
    user = User.objects.create(username="medida", display_name="Medida", is_superuser=True)
    began = time.perf_counter()
    org = seed(user)
    seeding = time.perf_counter() - began
    client = Client(SERVER_NAME="127.0.0.1")
    client.force_login(user)
    base = f"/api/v1/organizations/{org.pk}/"
    marta = org.memberships.get(user__username__endswith="-marta").pk
    s = client.session
    s["persona"] = str(marta)
    s.save()
    doc = Document.objects.filter(org=org, number="FV-7777").get().pk
    cases = {
        "Lista de documentos, primera página": ("documents?status=registered", 500),
        "Lista de documentos, página 100": ("documents?page=100", 500),
        "Lista de asientos, primera página": ("entries", 500),
        "Lista de órdenes, primera página": ("lab-orders", 500),
        "Abrir un documento": (f"documents/{doc}", 500),
        "Búsqueda general por nombre": ("search?q=sintetico%20150", 1000),
        "Búsqueda general por valor": ("search?q=126.777", 1000),
        "Búsqueda en documentos": ("documents?q=FV-7777", 1000),
        "Hoy": ("today", 1000),
        "Resultados del año": (f"reports/pnl?since={date.today().year}-01-01&until={date.today()}", 1000),
        "Balance de prueba": (f"reports/trial_balance?until={date.today()}", 1000),
    }
    out = []
    for name, (path, goal) in cases.items():
        client.get(base + path)
        times = []
        for _ in range(ROUNDS):
            t = time.perf_counter()
            r = client.get(base + path)
            times.append((time.perf_counter() - t) * 1000)
            assert r.status_code == 200, (path, r.content[:300])
        p95 = statistics.quantiles(times, n=20)[-1]
        out.append(
            {
                "case": name,
                "p50_ms": round(statistics.median(times)),
                "p95_ms": round(p95),
                "goal_ms": goal,
                "ok": p95 < goal,
            }
        )
        print(f"{'cumple' if p95 < goal else 'NO    '} {name}: p95 {p95:.0f} ms (objetivo {goal})")
    start = cold_start()
    print(f"Inicio con la base llena: {start:.1f} s; carga de datos: {seeding:.0f} s")
    report = {
        "date": date.today().isoformat(),
        "machine": f"{platform.system()} {platform.release()} {platform.machine()}, {os.cpu_count()} núcleos, Python {platform.python_version()}",
        "database": connection.vendor,
        "volume": {
            "documents": Document.objects.count(),
            "journal_lines": JournalLine.objects.count(),
            "orders": ServiceOrder.objects.count(),
        },
        "start_s": round(start, 1),
        "results": out,
    }
    if "--guardar" in sys.argv:
        (ROOT / "docs").mkdir(exist_ok=True)
        (ROOT / "docs/desempeno.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
