"""Installation-wide behaviour: migrations, copies, sessions, permissions, exports, tasks and automations."""

import io
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest
from conftest import ROOT, Api
from core.errors import DomainError
from core.models import Membership, Organization, User

MANAGE = [sys.executable, str(ROOT / "apps" / "server" / "manage.py")]


# --- Install and upgrade -------------------------------------------------------------------------------------------
def machine(home) -> dict:
    """Environment of a separate computer: its own folder and, on Postgres, its own empty database."""
    env = {**os.environ, "CAUCE_DATA_DIR": str(home)}
    if url := os.environ.get("DATABASE_URL"):
        import psycopg

        name = f"maquina_{uuid.uuid4().hex[:8]}"
        with psycopg.connect(url, autocommit=True) as con:
            con.execute(f"CREATE DATABASE {name}")
        env["DATABASE_URL"] = url.rpartition("/")[0] + "/" + name
    return env


def test_real_migrations_and_no_pending_changes(tmp_path):
    env = machine(tmp_path)
    subprocess.run([*MANAGE, "migrate", "-v0"], env=env, check=True)
    subprocess.run([*MANAGE, "makemigrations", "--check", "--dry-run", "-v0"], env=env, check=True)
    assert "DATABASE_URL" in env or (tmp_path / "cauce.sqlite3").exists()
    if os.name == "posix":
        assert (tmp_path / "config" / "secret.key").stat().st_mode & 0o077 == 0


# --- Copies (E29) --------------------------------------------------------------------------------------------------
KEY = "una clave de copia larga"


@pytest.mark.django_db(transaction=True)
def test_e29_restore_on_clean_install(tmp_path):
    """Runs in separate processes, like two different computers."""
    first, second = machine(tmp_path / "uno"), machine(tmp_path / "dos")
    script = ROOT / "tests" / "restore_steps.py"

    def step(env, name, *args):
        out = subprocess.run([sys.executable, str(script), name, *args], env=env, capture_output=True, text=True)
        assert out.returncode == 0, out.stderr[-3000:]
        return json.loads(out.stdout.splitlines()[-1])

    made = step(first, "create", KEY)
    restored = step(second, "restore", made["path"], KEY)
    assert (
        restored["facts"] == made["facts"] and restored["debt"] == made["debt"] and restored["files"] == made["files"]
    )
    assert restored["paused"] and restored["first_file_ok"]

    raw = bytearray(Path(made["path"]).read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    damaged = tmp_path / "danada.cauce"
    damaged.write_bytes(raw)
    cut = tmp_path / "cortada.cauce"
    cut.write_bytes(Path(made["path"]).read_bytes()[:-2000])
    for bad, password in ((damaged, KEY), (cut, KEY), (Path(made["path"]), "otra clave distinta")):
        r = step(second, "restore", str(bad), password)
        # A server only restores onto an empty database, so there it stops even earlier.
        assert r["error"] in ("bad_backup", "server_restore") and r["debt"] == made["debt"]
    if "DATABASE_URL" in os.environ:
        return
    newer = step(second, "newer", KEY)
    assert newer["error"] == "newer_backup" and "9.9.9" in newer["message"]


# --- Sessions ------------------------------------------------------------------------------------------------------
def post(client, path, **body):
    return client.post(f"/api/v1/{path}", json.dumps(body), "application/json")


def test_first_account_needs_the_launcher(db):
    from core.identity import LaunchSecret
    from django.test import Client

    c = Client()
    person = {"display_name": "Ana", "username": "ana", "password": "camino-largo-al-rio"}
    assert post(c, "session/setup", **person).status_code == 403
    secret = LaunchSecret.new()
    assert post(c, "session/claim", secret="otro").status_code == 403
    assert post(c, "session/claim", secret=secret).status_code == 200
    assert post(Client(), "session/claim", secret=secret).status_code == 403  # one use only
    assert post(c, "session/setup", **{**person, "password": "corta"}).status_code == 422
    made = post(c, "session/setup", **person)
    assert made.status_code == 201 and made.json()["recovery_code"]
    assert post(c, "session/setup", **person).status_code == 409

    other = Client()
    code = made.json()["recovery_code"]
    r = post(other, "session/recover", username="ana", code=code, password="otro-camino-largo")
    assert r.status_code == 200
    assert not c.get("/api/v1/session").json()["authenticated"]  # recovery closes every other session
    assert post(Client(), "session/recover", username="ana", code=code, password="otro-camino-largo").status_code == 401


def test_login_attempts_are_limited(owner):
    from django.test import Client

    c = Client()
    for _ in range(5):
        assert post(c, "session/login", username="duena", password="mal").status_code == 401
    assert post(c, "session/login", username="duena", password="una-frase-larga-7").status_code == 429


def test_risky_actions_ask_for_the_password_again(real, client):
    s = client.session
    s["reauth_at"] = time.time() - 3600
    s.save()
    body = {"username": "beto", "password": "una-clave-de-beto-1", "roles": ["contabilidad"]}
    r = real.do("members/save", body, status=403)
    assert r["code"] == "reauth_required"
    assert post(client, "session/reauth", password="una-frase-larga-7").status_code == 200
    made = real.do("members/save", body)
    r = real.do(
        "members/save",
        {"membership": str(Membership.objects.get(user__username="duena").pk), "roles": ["tesoreria"]},
        status=409,
    )
    assert r["code"] == "last_manager" and made["name"]


def test_csrf_is_enforced(owner):
    from django.test import Client

    c = Client(enforce_csrf_checks=True)
    c.force_login(owner)
    assert c.post("/api/v1/organizations", "{}", "application/json").status_code == 403


# --- Permissions ---------------------------------------------------------------------------------------------------
def test_every_command_and_query_checks_a_capability():
    import cauce.urls  # noqa: F401
    from core.api import COMMANDS, RESOURCES
    from core.permissions import ALL_CAPS

    assert len(COMMANDS) > 100
    assert {c["cap"] for c in COMMANDS.values()} <= ALL_CAPS
    assert {r.read for r in RESOURCES.values()} | {r.write for r in RESOURCES.values() if r.write} <= ALL_CAPS


def test_role_limits(who, practice):
    luisa, nora, ivan, elena, diana = (who(k) for k in ("luisa", "nora", "ivan", "elena", "diana"))
    slip_people = elena.list("employees")
    assert slip_people
    for api, path in (
        (nora, "bills"),
        (ivan, "invoices"),
        (diana, "employees"),
        (luisa, "payroll-runs"),
        (nora, "entries"),
        (diana, "entries"),
    ):
        api.get(path, status=403)
    assert not [r for r in nora.get("search?q=topografia")["results"] if r["resource"] in ("bills", "invoices")]
    names = [r["resource"] for r in diana.get("search?q=paula")["results"]]
    assert "employees" not in names
    camilo = who("camilo")
    for p in camilo.list("projects"):
        assert p["director__label"] == "Camilo Ortiz"
    assert practice


def test_delegation_never_approves_the_givers_work(who):
    from test_scenarios import one, prepared_payment

    p, _ = prepared_payment(who)
    luisa, andres, diana = who("luisa"), who("andres"), who("diana")
    members = {m["name"]: m["id"] for m in andres.get("members")["results"]}
    today = date.today()
    body = {
        "receiver": members["Luisa Ramos"],
        "capability": "payment.approve",
        "start": str(today),
        "end": str(today + timedelta(5)),
    }
    andres.do("delegations", body)
    luisa.do(f"payment-intents/{p['id']}/approve", status=409)  # prepared by Luisa
    diana.do("delegations", {**body, "capability": "payment.approve"}, status=403)  # not Diana's to give
    assert one(andres.get("members")["delegations"], capability="payment.approve")


# --- Exports -------------------------------------------------------------------------------------------------------
def test_exports_neutralize_formulas(who):
    from openpyxl import load_workbook

    diana = who("diana")
    evil = '=HYPERLINK("http://malo";"ver")'
    diana.new("parties", name=evil, nit="1234567")
    text = diana.raw("get", "export/resource/parties?format=csv").content.decode("utf-8-sig")
    assert "'=HYPERLINK" in text and "\n=HYPERLINK" not in text
    ws = load_workbook(io.BytesIO(diana.raw("get", "export/resource/parties?format=xlsx").content)).active
    cells = [c for row in ws.iter_rows() for c in row if c.value and "HYPERLINK" in str(c.value)]
    assert cells and all(c.data_type == "s" and c.value.startswith("'") for c in cells)


def test_every_report_exports_and_its_figures_open(who):
    marta = who("marta")
    keys = [r["key"] for r in marta.get("reports")["results"]]
    assert len(keys) >= 12
    account = next(a for a in marta.list("accounts") if a["semantic"] == "customers")["id"]
    for key in keys:
        extra = f"&account={account}" if key == "ledger" else ""
        for fmt, magic in (("csv", b"\xef\xbb\xbf"), ("xlsx", b"PK"), ("pdf", b"%PDF")):
            r = marta.raw("get", f"reports/{key}?format={fmt}{extra}")
            assert r.status_code == 200 and r.content.startswith(magic), (key, fmt, r.content[:200])
    checked = 0
    for key in (
        "pnl",
        "balance_sheet",
        "receivables",
        "payables",
        "projects",
        "lab_margin",
        "cash_flow",
        "trial_balance",
    ):
        rep = marta.get(f"reports/{key}")
        for row in rep["rows"]:
            for field, drill in _drills(rep, row):
                shown = row[field]
                r = marta.get(
                    f"reports/{key}/drilldown?" + "&".join(f"{k}={v}" for k, v in drill.items() if v is not None)
                )
                assert D(r["total"]) == D(shown), (key, row["label"], field, shown, r["total"])
                checked += 1
    assert checked > 25


def _drills(rep, row):
    if not row.get("drill"):
        return
    window = {"until": rep["until"], **({"since": rep["since"]} if rep.get("since") else {})}
    for c in rep["columns"]:
        if c["type"] == "money" and not c.get("average") and row.get(c["key"]) not in (None, ""):
            yield c["key"], {**window, "field": c["key"], "bucket": c["key"], **row["drill"]}


def test_business_pdfs_open(who):
    from test_scenarios import one, pdf_words, prepared_payment

    diana = who("diana")
    p, _ = prepared_payment(who)
    targets = {
        "invoices": one(diana.list("invoices"), number="RV-101"),
        "claims": diana.list("claims")[0],
        "offers": diana.list("offers")[0],
        "lab-quotes": diana.list("lab-quotes")[0],
        "payments": p,
    }
    for resource, obj in targets.items():
        words = pdf_words(diana.raw("get", f"pdf/{resource}/{obj['id']}").content)
        assert "Práctica, sin validez fiscal" in words, resource
    order = one(diana.list("lab-orders"), kind="external")
    assert diana.raw("get", f"labels/{order['id']}").content.startswith(b"%PDF")


# --- Tasks and automations -----------------------------------------------------------------------------------------
def test_tasks_are_detected_resolved_and_not_repeated(who, practice, drain):
    from modules.work.models import TaskRun

    marta, diana = who("marta"), who("diana")
    marta.do("tasks/refresh")
    count = TaskRun.objects.filter(org=practice).count()
    marta.do("tasks/refresh")
    assert TaskRun.objects.filter(org=practice).count() == count > 20
    rows = marta.get("tasks")["results"]
    with_findings = next(r for r in rows if r["count"])
    assert with_findings["why"] and with_findings["found"] and with_findings["next"]
    body = {"version": with_findings["version"], "state": "resolved", "decision": "Lo revisé"}
    r = marta.do(f"tasks/{with_findings['id']}/resolve", body, status=422)
    assert r["code"] == "findings_left"
    done = marta.do(
        f"tasks/{with_findings['id']}/resolve", {**body, "accept_findings": True, "decision": "Aceptado con soporte"}
    )
    assert done["state"] == "resolved" and done["decided_by"] == "Marta Quintero"
    assert (
        marta.do("tasks/refresh") and TaskRun.objects.filter(org=practice).count() == count
    )  # same findings, same decision
    assert all(t["role"] == "administracion" for t in diana.get("tasks")["results"])


def test_event_task_closes_itself_when_data_is_fixed(who, practice):
    from modules.work import engine
    from modules.work.catalog import definitions
    from modules.work.models import TaskRun
    from test_scenarios import pending_document

    diana = who("diana")
    doc = pending_document(diana)
    engine.refresh(practice)
    open_docs = [
        t
        for t in TaskRun.objects.filter(org=practice, state__in=engine.OPEN)
        if any(f["id"] == doc["id"] for f in t.findings)
    ]
    assert open_docs
    diana.do(f"documents/{doc['id']}/discard", {"reason": "Era una prueba"})
    engine.refresh(practice)
    for t in open_docs:
        t.refresh_from_db()
        assert not any(f["id"] == doc["id"] for f in t.findings), definitions()[t.definition]


def test_catalog_covers_all_tasks(practice):
    from modules.work.catalog import definitions
    from modules.work.detectors import DETECTORS

    defs = definitions()
    assert len(defs) == 215 and all(d.check.partition(":")[0] in DETECTORS for d in defs.values())
    assert practice


def test_recipes_run_once_per_event(who, practice, drain):
    from core.jobs import run_one
    from core.models import Job
    from modules.work.models import AutomationLog
    from test_scenarios import pending_document

    pending_document(who("diana"))
    drain()
    logs = AutomationLog.objects.filter(rule__org=practice, event="document.received")
    assert logs.count() == 2
    Job.objects.filter(org=practice, kind="document.received").update(state="queued", attempts=0)
    while run_one():
        pass
    assert logs.count() == 2
    assert who("diana").get("automation-logs")["count"] >= 2


def test_rule_editor_rejects_bad_rules(who, practice, drain):
    from test_scenarios import pending_document

    marta = who("marta")
    base = {
        "name": "Prueba",
        "trigger": "document.received",
        "conditions": [{"field": "total", "op": "lt", "value": "10000000"}],
        "action": "draft_bill",
        "params": {},
    }
    seen = marta.do("automation-preview", base)
    assert "affected" in seen
    for bad in (
        {"trigger": "x"},
        {"action": "borrar_todo"},
        {"action": "submit_bill"},
        {"conditions": [{"field": "org__name", "op": "eq", "value": "x"}]},
        {"conditions": [{"field": "total", "op": "lt", "value": "abc"}]},
    ):
        marta.do("automation-preview", {**base, **bad}, status=422)
    rule = marta.new("automations", **base)
    marta.do(f"automations/{rule['id']}/activate")
    marta.new("automations", status=409, **base)
    assert who("diana").raw("post", "automations", base).status_code == 403
    loop = marta.new(
        "automations",
        name="Vuelta",
        trigger="bill.submitted",
        action="return_bill",
        params={"message": "no"},
        conditions=[],
    )
    marta.do(f"automations/{loop['id']}/activate")
    r = marta.raw(
        "post",
        "automations",
        {"name": "Ciclo", "trigger": "bill.returned", "action": "submit_bill", "conditions": [], "params": {}},
    )
    assert r.status_code in (403, 409) and r.json()["code"] in ("cycle", "action_forbidden"), r.content

    doc = pending_document(who("diana"))
    drain()
    from modules.finance.models import Bill

    assert Bill.objects.get(org=practice, document=doc["id"]).status == "draft"


def test_paused_rule_keeps_its_events(who, practice, drain):
    from test_scenarios import pending_document

    marta = who("marta")
    rule = next(r for r in marta.list("automations") if r["name"].startswith("Leer y comparar"))
    marta.do(f"automations/{rule['id']}/pause")
    pending_document(who("diana"))
    drain()
    held = marta.get(f"automation-logs?rule={rule['id']}&state=held")["results"]
    assert len(held) == 1
    marta.do(f"automations/{rule['id']}/activate")
    assert marta.do(f"automation-logs/{held[0]['id']}/retry", on=False)["state"] in ("done", "exception")


def test_failed_job_is_bounded_and_reported(practice, monkeypatch):
    from core import jobs
    from core.models import Job

    monkeypatch.setitem(jobs.HANDLERS, "explota", [lambda job: 1 / 0])
    job = jobs.enqueue(practice, "explota", "1")
    for _ in range(jobs.MAX_ATTEMPTS):
        Job.objects.filter(pk=job.pk).update(run_after=job.created_at)
        jobs.run_one()
    job.refresh_from_db()
    assert (job.state, job.attempts, job.error) == ("failed", jobs.MAX_ATTEMPTS, "ZeroDivisionError")


# --- Today and assistant -------------------------------------------------------------------------------------------
def test_today_for_every_role(who):
    for key in ("diana", "marta", "andres", "luisa", "camilo", "nora", "ivan", "elena"):
        t = who(key).get("today")
        assert ("cash" in t) == (key in ("diana", "marta", "andres", "luisa"))
        assert ("payable" in t) == (key != "nora" and key != "ivan" and key != "elena")


def test_assistant_answers_from_services_and_respects_roles(who):
    diana, nora = who("diana"), who("nora")
    r = diana.do("assistant", {"question": "¿Cuánto nos deben?"})
    assert D(r["total"]) == D(diana.get("reports/receivables")["total"]["amount"]) and r["rows"] and r["date"]
    assert "total" not in nora.do("assistant", {"question": "¿Cuánto nos deben?"})
    assert who("marta").do("assistant", {"question": "¿Por qué bajó el margen?"})["text"]
    assert diana.get("assistant/metrics")["accuracy"] is None


def test_audit_is_append_only(who, practice):
    from core.models import AuditEvent

    e = AuditEvent.objects.filter(org=practice).first()
    for attempt in (
        lambda: AuditEvent.objects.filter(pk=e.pk).delete(),
        lambda: AuditEvent.objects.filter(pk=e.pk).update(reason="x"),
        lambda: e.save(),
    ):
        with pytest.raises(Exception):  # noqa: B017 - any refusal is right
            attempt()
    assert who("marta").get("audit/events")["count"] > 3


def test_full_export_contains_originals(who, practice, client):
    import zipfile

    from test_scenarios import pending_document

    pending_document(who("diana"))
    api = Api(client, practice.pk, Membership.objects.get(org=practice, user__username="duena").pk)
    r = api.raw("post", "export/everything")
    assert r.status_code == 200, r.content[:300]
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "registros/bills.json" in names and any(n.startswith("archivos/") and n.endswith(".xml") for n in names)


def test_real_company_starts_in_drafts(real):
    """Unknown fiscal answers never block drafts; they do stop calculations and create a question."""
    party = real.new("parties", name="Cliente Uno", nit="800111222", is_customer=True)
    inv = real.new("invoices", party=party["id"], date=str(date.today()))
    real.do(
        f"invoices/{inv['id']}/lines", {"lines": [{"description": "Servicio", "quantity": "1", "unit_price": "1000"}]}
    )
    r = real.do(f"invoices/{inv['id']}/prepare", status=422)
    assert r["field_errors"]["municipality"].startswith("Falta confirmar en qué municipio se prestó el servicio")
    assert real.get("tasks/to-confirm")["results"]
    org = Organization.objects.get(pk=real.org)
    assert org.fiscal("vat") == "unknown" and User.objects.count() == 1
    with pytest.raises(DomainError):
        from core.context import acting
        from modules.compliance.engine import apply

        with acting(org=org):
            apply(org, "tax.withholding_services", date.today(), {"base": D(1000000)})


def test_reports_accept_one_date_and_reject_nonsense(who):
    marta = who("marta")
    assert marta.get("reports/trial_balance?until=2026-12-25")["since"] == "2026-01-01"
    assert marta.get("reports/pnl?until=ayer", status=400)["code"] == "bad_date"


def test_automatic_copy_runs_on_its_day_and_opens_with_the_passphrase(practice):
    import json as json_
    from datetime import datetime

    from django.conf import settings
    from django.utils import timezone
    from modules.work import backup

    key = "piedra larga y segura"
    backup.schedule(1, key)
    assert backup.run_due() is None  # today's copy already exists
    state = settings.DATA_DIR / "config" / "backups.json"
    data = json_.loads(state.read_text())
    data["copies"][-1]["at"] = (
        datetime.fromisoformat(data["copies"][-1]["at"]) - timezone.timedelta(days=3)
    ).isoformat()
    state.write_text(json_.dumps(data))
    made = backup.run_due()
    assert backup.verify(Path(made["path"]), key)["facts"]
    assert key not in state.read_text() and key.encode() not in (settings.DATA_DIR / "config/copia.key").read_bytes()
    backup.schedule(0)
    assert backup.planned() is None and backup.run_due() is None
