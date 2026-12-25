"""The public trial: one disposable company per visitor, without disk or worker."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from core.models import AuditEvent, Job, Organization, User
from django.test import Client
from django.utils import timezone
from modules.files.models import FileContent, StoredFile
from modules.files.storage import read

pytestmark = pytest.mark.django_db
DEMO = "/api/v1/session/demo"


@pytest.fixture
def demo(settings, tmp_path):
    settings.DEMO = True
    settings.FILES_DIR = tmp_path / "no-disk"


def visit():
    c = Client()
    r = c.post(DEMO)
    assert r.status_code == 201, r.content[:500]
    c.org = r.json()["companies"][0]["id"]
    c.base = f"/api/v1/organizations/{c.org}/"
    return c


def test_only_exists_in_the_trial():
    assert Client().post(DEMO).status_code == 404
    assert Client().get(DEMO + "/spares").status_code == 404
    assert Client().get("/api/v1/session").json()["demo"] is False


def test_each_visitor_has_an_isolated_company(demo):
    a, b = visit(), visit()
    assert a.org != b.org
    assert a.get(a.base + "meta").status_code == 200
    assert a.get(b.base + "meta").status_code == 404
    assert a.post(DEMO).json()["companies"][0]["id"] == a.org  # opening the link again keeps the same one


def test_a_visitor_cannot_reach_the_installation(demo):
    a = visit()
    real = a.post("/api/v1/organizations", {"mode": "real", "name": "Otra"}, "application/json")
    assert real.status_code == 403
    for path in ("backups", "diagnostics"):
        assert a.get(f"/api/v1/{path}").status_code == 403
    caps = a.get(a.base + "meta").json()["me"]["caps"]
    assert "bill.write" in caps and "backup.run" not in caps


SIGNUP = "/api/v1/session/signup"
PERSON = {"display_name": "Eva Ruiz", "username": "Eva.Ruiz", "password": "lluvia sobre el tejado"}


def join(**changes):
    c = Client()
    return c, c.post(SIGNUP, PERSON | changes, "application/json")


def test_anyone_can_open_an_account_and_their_own_company(demo):
    c, r = join()
    assert r.status_code == 201 and r.json()["recovery_code"] and r.json()["companies"] == []
    assert r.json()["visitor"] is False and r.json()["idle_minutes"] == 60
    org = c.post("/api/v1/organizations", {"mode": "real", "name": "Aguas Eva", "lines": ["lab"]}, "application/json")
    assert org.status_code == 201
    base = f"/api/v1/organizations/{org.json()['id']}/"
    assert c.get(base + "meta").json()["org"]["mode"] == "real"
    assert c.get(base + "tasks").status_code == 200
    assert c.post(base + "export/everything").status_code == 200  # there are no copies here, so this is their way out
    # A copy holds everybody's companies, whatever permissions someone has in their own.
    for path in ("backups", "backups/file/x.cauce", "diagnostics"):
        assert c.get(f"/api/v1/{path}").status_code == 403
    for path in ("backups", "backups/restore", "backups/schedule", "backups/resume"):
        assert c.post(f"/api/v1/{path}", {"password": "x" * 12, "days": 1}, "application/json").status_code == 403
    assert "backup.run" not in c.get(base + "meta").json()["me"]["caps"]
    other, _ = join(username="otra.persona")
    assert other.get(base + "meta").status_code == 404 and visit().get(base + "meta").status_code == 404
    back = Client().post("/api/v1/session/login", PERSON, "application/json")
    assert back.json()["companies"][0]["name"] == "Aguas Eva"


def test_strangers_on_the_same_server_cannot_be_named(demo):
    (a, mine), (b, theirs) = join(), join(username="otra.persona", display_name="Persona Ajena")
    base = {}
    for c in (a, b):
        r = c.post("/api/v1/organizations", {"mode": "real", "name": "E", "lines": ["hydraulic"]}, "application/json")
        base[c] = f"/api/v1/organizations/{r.json()['id']}/"
    client = b.post(base[b] + "parties", {"name": "Cliente ajeno", "nit": "900111222"}, "application/json")
    assert client.status_code == 201, client.content
    own = a.post(base[a] + "parties", {"name": "Cliente propio", "nit": "900111333"}, "application/json").json()["id"]
    project = {"code": "P1", "name": "Obra", "party": own}
    for key, bad in (
        ("director", {"director": theirs.json()["user"]["id"]}),
        ("team", {"team": [theirs.json()["user"]["id"]]}),
        ("party", {"party": client.json()["id"]}),
    ):
        r = a.post(base[a] + "projects", project | bad, "application/json")
        assert r.status_code == 400 and list(r.json()["field_errors"]) == [key], r.content
    ok = a.post(base[a] + "projects", project | {"team": [mine.json()["user"]["id"]]}, "application/json")
    assert ok.status_code == 201, ok.content


def test_an_account_outlives_the_cleaning_and_a_visitor_can_become_one(demo):
    v = visit()
    r = v.post(SIGNUP, PERSON, "application/json")
    assert r.status_code == 201 and r.json()["companies"] == []
    v.post("/api/v1/organizations", {"mode": "real", "name": "Aguas Eva"}, "application/json")
    v.post("/api/v1/organizations", {"mode": "practice"}, "application/json")
    User.objects.update(date_joined=timezone.now() - timedelta(days=400))
    visit()
    assert {x["mode"] for x in v.get("/api/v1/session").json()["companies"]} == {"real", "practice"}


def company(c, name="E"):
    r = c.post("/api/v1/organizations", {"mode": "real", "name": name, "lines": ["hydraulic"]}, "application/json")
    assert r.status_code == 201, r.content
    return f"/api/v1/organizations/{r.json()['id']}/"


def leave(c, password=PERSON["password"]):
    return c.delete("/api/v1/session/account", {"password": password}, "application/json")


def test_an_account_goes_with_everything_only_it_had(demo):
    (a, mine), (b, _) = join(), join(username="otra.persona")
    base, other = company(a, "Aguas Eva"), company(b, "Ajena")
    a.post("/api/v1/organizations", {"mode": "practice"}, "application/json")
    assert a.post(base + "parties", {"name": "Cliente", "nit": "900111333"}, "application/json").status_code == 201
    assert len(a.get("/api/v1/session/account").json()["close"]) == 2
    assert leave(a, "no es esta clave").status_code == 401 and Organization.objects.filter(name="Aguas Eva").exists()
    assert leave(a).json()["authenticated"] is False
    me = mine.json()["user"]["id"]
    assert (
        not User.objects.filter(pk=me).exists() and not User.objects.filter(username__startswith="practica-").exists()
    )
    assert list(Organization.objects.values_list("name", flat=True)) == ["Ajena"]
    assert not AuditEvent.objects.filter(actor_id=me).exists()
    assert b.get(other + "meta").status_code == 200
    assert Client().post("/api/v1/session/login", PERSON, "application/json").status_code == 401
    assert join()[1].status_code == 201  # the name is free again


def test_a_shared_company_survives_and_never_loses_its_manager(demo):
    a, mine = join()
    base = company(a, "Compartida")
    person = {"username": "luis.mesa", "display_name": "Luis", "password": "piedra bajo el puente", "active": True}
    r = a.post(base + "members/save", person | {"roles": ["tesoreria"]}, "application/json")
    assert r.status_code == 200, r.content
    assert a.get("/api/v1/session/account").json()["blocked"] == ["Compartida"]
    assert leave(a).status_code == 409 and User.objects.filter(username="eva.ruiz").exists()
    boss = {"membership": r.json()["id"], "roles": ["gerencia"], "active": True}
    assert a.post(base + "members/save", boss, "application/json").status_code == 200
    assert leave(a).status_code == 200
    shell = User.objects.get(pk=mine.json()["user"]["id"])
    assert shell.username.startswith("borrada-") and shell.display_name == "Cuenta borrada" and not shell.is_active
    assert not shell.recovery_hash and not shell.memberships.exists()
    luis = Client()
    luis.post("/api/v1/session/login", person, "application/json")
    assert luis.get(base + "meta").status_code == 200


def test_only_a_hosted_account_can_be_deleted_from_the_app(demo, settings):
    v = visit()
    assert v.get("/api/v1/session/account").status_code == 404 and leave(v).status_code == 404
    a, _ = join()
    settings.DEMO = False
    assert leave(a).status_code == 404 and User.objects.filter(username="eva.ruiz").exists()


def test_reserved_repeated_and_weak_accounts_are_refused(demo, monkeypatch):
    assert join()[1].status_code == 201
    for name in ("eva.ruiz", "demo-eva", "Practica-1-ana"):
        assert "username" in join(username=name)[1].json()["field_errors"]
    assert "password" in join(username="corta", password="corta")[1].json()["field_errors"]
    monkeypatch.setattr("core.identity.SIGNUPS_PER_HOUR", 1)
    visit()  # visitors do not use up the places of those who sign up
    assert join(username="tarde")[1].status_code == 429


def test_signup_does_not_exist_on_an_installation():
    assert join()[1].status_code == 404


def test_a_company_cannot_fill_the_shared_database(demo, settings):
    from core.errors import DomainError
    from modules.files.storage import store

    org = Organization.objects.get(pk=visit().org)
    settings.HOSTED_COMPANY_BYTES = sum(StoredFile.objects.filter(org=org).values_list("size", flat=True)) + 10
    with pytest.raises(DomainError, match="llegó a los"):
        store(org, "a.csv", b"nombre,valor\nuno,1\n")


def test_files_live_in_the_database(demo, settings):
    a = visit()
    stored = StoredFile.objects.filter(org=a.org)
    assert stored and FileContent.objects.count() == stored.count()
    assert len(read(stored[0])) == stored[0].size
    assert not settings.FILES_DIR.exists()


def test_opening_the_work_list_does_the_waiting_work(demo):
    a, b = visit(), visit()
    assert a.get(a.base + "tasks").json()["count"] > 0
    due = Job.objects.filter(state="queued", run_after__lte=timezone.now() + timedelta(seconds=10))
    assert not due.filter(org=a.org).exists()
    assert due.filter(org=b.org).exists() or b.get(b.base + "tasks").json()["count"] > 0


def test_old_visits_disappear_completely(demo):
    old = visit()
    User.objects.filter(username__startswith="demo-").update(date_joined=timezone.now() - timedelta(days=4))
    keep = visit()
    assert not Organization.objects.filter(pk=old.org).exists()
    assert not StoredFile.objects.filter(org=old.org).exists()
    assert FileContent.objects.count() == StoredFile.objects.filter(org=keep.org).count()
    assert User.objects.count() == Organization.objects.get(pk=keep.org).memberships.count()
    assert old.get("/api/v1/session").json()["authenticated"] is False


def test_a_ready_company_is_handed_over_once(demo, monkeypatch):
    monkeypatch.setattr("modules.work.demo.SPARES", 2)
    assert Client().get(DEMO + "/spares").json() == {"ready": 2}
    waiting = {str(o.pk) for o in Organization.objects.all()}
    a, b, c = visit(), visit(), visit()
    assert {a.org, b.org} == waiting and c.org not in waiting
    assert Client().get("/api/v1/session").json()["authenticated"] is False


def test_a_full_trial_says_so(demo, monkeypatch):
    monkeypatch.setattr("modules.work.demo.PER_HOUR", 1)
    visit()
    r = Client().post(DEMO)
    assert r.status_code == 429 and r.json()["next_action"]


def test_the_static_site_keeps_the_content_policy():
    from core.middleware import CSP

    config = json.loads((Path(__file__).resolve().parents[1] / "vercel.json").read_text("utf-8"))
    sent = {h["key"]: h["value"] for rule in config["headers"] for h in rule["headers"]}
    assert sent["Content-Security-Policy"] == CSP
