"""ChatGPT and Claude: who may connect, and that they get exactly the person's permissions."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest
from core.models import AuditEvent, Connection
from django.test import Client
from modules.finance.models import Bill

pytestmark = pytest.mark.django_db
BACK = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()


@pytest.fixture(autouse=True)
def server(settings):
    settings.MCP = True


def post(c, url, data):
    return c.post(url, json.dumps(data), "application/json")


def ask(**changes):
    client_id = post(Client(), "/oauth/register", {"client_name": "X", "redirect_uris": [BACK]}).json()["client_id"]
    return {
        "client_id": client_id,
        "redirect_uri": BACK,
        "response_type": "code",
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "state": "s1",
        "resource": "http://testserver/mcp",
    } | changes


def approve(client, org, write=True):
    q = ask()
    r = post(client, "/api/v1/connections", {**q, "org": str(org), "write": write})
    assert r.status_code == 201, r.content
    back = parse_qs(urlparse(r.json()["redirect"]).query)
    assert back["state"] == ["s1"]
    return {
        "grant_type": "authorization_code",
        "code": back["code"][0],
        "client_id": q["client_id"],
        "redirect_uri": BACK,
        "code_verifier": VERIFIER,
    }


class Assistant:
    def __init__(self, tokens):
        self.auth = {"Authorization": f"Bearer {tokens['access_token']}"}

    def rpc(self, method, params=None):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        return Client().post("/mcp", json.dumps(body), "application/json", headers=self.auth)

    def use(self, name, ok=True, **args):
        r = self.rpc("tools/call", {"name": name, "arguments": args}).json()["result"]
        assert bool(r.get("isError")) is not ok, r["content"][0]["text"][:600]
        return r["structuredContent"] if ok else r["content"][0]["text"]


@pytest.fixture
def connect(client, practice):
    def make(write=True, org=None):
        r = Client().post("/oauth/token", approve(client, org or practice.pk, write))
        assert r.status_code == 200, r.content
        return Assistant(r.json())

    return make


def test_only_exists_on_a_server(settings, client):
    settings.MCP = False
    for path in ("/mcp", "/oauth/token", "/oauth/register", "/.well-known/oauth-protected-resource"):
        assert Client().post(path).status_code == 404
    assert client.get("/api/v1/connections").status_code == 404


def test_discovery_leads_to_the_approval_screen():
    r = Client().post("/mcp", "{}", "application/json")
    assert r.status_code == 401 and "/.well-known/oauth-protected-resource" in r["WWW-Authenticate"]
    meta = Client().get("/.well-known/oauth-protected-resource/mcp").json()
    assert meta["resource"] == "http://testserver/mcp"
    server = Client().get("/.well-known/oauth-authorization-server").json()
    assert server["authorization_endpoint"].endswith("/oauth/authorize")
    assert server["code_challenge_methods_supported"] == ["S256"]


@pytest.mark.parametrize(
    "uri",
    [
        "https://evil.example/x",
        "http://claude.ai/x",
        "https://claude.ai.evil.example/x",
        "https://claude.ai@evil.example/x",
        "javascript:alert(1)",
        "https://claude.ai/x#f",
        "https://[",
    ],
)
def test_the_answer_only_travels_to_known_assistants(uri):
    assert post(Client(), "/oauth/register", {"redirect_uris": [uri]}).status_code == 400


def test_a_request_that_was_changed_is_refused(client, practice):
    for change in (
        {"redirect_uri": "https://chatgpt.com/other"},
        {"client_id": "x"},
        {"code_challenge_method": "plain"},
        {"code_challenge": ""},
        {"resource": "https://other.example/mcp"},
    ):
        q = ask(**change)
        assert client.get("/api/v1/connections/request", q).status_code == 400
        assert post(client, "/api/v1/connections", {**q, "org": str(practice.pk)}).status_code == 400
    assert client.get("/api/v1/connections/request", ask()).json() == {"name": "Claude"}
    assert post(client, "/api/v1/connections", {**ask(), "org": "x"}).status_code == 404
    assert not Connection.objects.exists()


def test_approval_needs_the_persons_session_and_its_csrf_token(owner, practice):
    body = {**ask(), "org": str(practice.pk)}
    assert post(Client(), "/api/v1/connections", body).status_code in (401, 403)
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(owner)
    assert post(strict, "/api/v1/connections", body).status_code == 403


def test_a_code_works_once_and_only_with_its_verifier(client, practice):
    form = approve(client, practice.pk)
    assert Client().post("/oauth/token", form | {"code_verifier": "x" * 50}).status_code == 400
    assert Client().post("/oauth/token", form | {"client_id": "x"}).status_code == 400
    tokens = Client().post("/oauth/token", form).json()
    assert Client().post("/oauth/token", form).status_code == 400
    again = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": form["client_id"]}
    assert Client().post("/oauth/token", again).status_code == 200
    # One kind of token never works as another, and a session is not a token.
    assert Assistant({"access_token": tokens["refresh_token"]}).rpc("ping").status_code == 401
    assert client.post("/mcp", "{}", "application/json").status_code == 401


def test_disconnecting_ends_it_at_once(client, connect):
    a = connect()
    assert a.rpc("ping").status_code == 200
    row = client.get("/api/v1/connections").json()["results"][0]
    assert row["name"] == "Claude" and row["write"]
    assert client.delete(f"/api/v1/connections/{row['id']}").status_code == 200
    assert a.rpc("ping").status_code == 401


def test_changing_the_password_disconnects(client, connect):
    a = connect()
    client.delete("/api/v1/session/others")
    assert a.rpc("ping").status_code == 401


def test_read_only_cannot_write(connect, practice):
    a = connect(write=False)
    names = {t["name"] for t in a.rpc("tools/list").json()["result"]["tools"]}
    assert "get_record" in names and not names & {"create_record", "update_record", "run_action", "upload_file"}
    before = Bill.objects.count()
    a.use("create_record", ok=False, resource="bills", fields={})
    a.use("run_action", ok=False, action="tasks/refresh")
    assert Bill.objects.count() == before


def test_handshake(connect):
    a = connect()
    r = a.rpc("initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert r["protocolVersion"] == "2025-06-18" and "get_guide" in r["instructions"]
    assert a.rpc("nope").json()["error"]["code"] == -32601
    note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert Client().post("/mcp", json.dumps(note), "application/json", headers=a.auth).status_code == 202
    odd = Client().post("/mcp", "{}", "application/json", headers={**a.auth, "Origin": "https://evil.example"})
    assert odd.status_code == 403


def test_everything_can_be_read(connect):
    from core.api import QUERIES, RESOURCES

    a = connect()
    guide = a.use("get_guide")
    profiles = [p["id"] for p in guide["profiles"]]
    seen, asked = set(), set()
    for p in profiles:
        a.use("switch_profile", profile=p)
        guide = a.use("get_guide")
        for r in guide["resources"]:
            if r["resource"] in seen:
                continue
            seen.add(r["resource"])
            assert a.use("get_guide", resource=r["resource"])["fields"]
            rows = a.use("list_records", resource=r["resource"], page_size=1)["results"]
            if rows:
                assert a.use("get_record", resource=r["resource"], id=rows[0]["id"])["version"]
        for q in guide["queries"]:
            if "{" not in q["query"] and q["query"] not in asked:
                asked.add(q["query"])
                a.use("run_query", query=q["query"], params={"q": "agua"} if q["query"] == "search" else {})
    assert seen == set(RESOURCES)
    assert asked >= {q for q in QUERIES if "{" not in q} - {"meta"}
    a.use("get_today")
    a.use("run_action", action="tasks/refresh")
    assert a.use("list_tasks")["count"]


def test_every_action_is_offered_to_someone(connect):
    from core.api import COMMANDS
    from modules.work.mcp import HIDDEN, OUTSIDE

    a = connect()
    offered = set()
    for p in a.use("get_guide")["profiles"]:
        a.use("switch_profile", profile=p["id"])
        guide = a.use("get_guide")
        offered |= {x["action"] for x in guide["actions_without_resource"]}
        for r in guide["resources"]:
            offered |= {x["action"] for x in a.use("get_guide", resource=r["resource"])["actions"]}
    assert offered == (set(COMMANDS) - HIDDEN) | set(OUTSIDE)
    for action in HIDDEN:
        a.use("run_action", ok=False, action=action)


def test_a_bill_from_its_file_to_approval_by_another_person(connect, practice):
    a = connect()
    who = {p["name"].split()[0]: p["id"] for p in a.use("get_guide")["profiles"]}
    a.use("switch_profile", profile=who["Diana"])
    xml = a.use("run_query", query="practice/files/{key}", key="factura-xml")["text"]
    doc = a.use("upload_file", filename="factura.xml", purpose="document", text=xml)["results"][0]

    def act(action, record, ok=True, **fields):
        resource = action.split("/")[0]
        version = a.use("get_record", resource=resource, id=record)["version"]
        return a.use("run_action", ok=ok, action=action, id=record, version=version, fields=fields)

    project = a.use("list_records", resource="projects", filters={"code": "RC-01"})["results"][0]["id"]
    bill = act("documents/{id}/review", doc["id"], project=project, no_order_reason="Compra directa")
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 16).decode()
    a.use(
        "upload_file",
        filename="ok.png",
        purpose="attachment",
        base64_content=png,
        resource="bills",
        id=bill["id"],
        options={"purpose": "conformity"},
    )
    assert act("bills/{id}/submit", bill["id"])["status"] == "review"
    assert "forbidden" in act("bills/{id}/post", bill["id"], ok=False)
    a.use("switch_profile", profile=who["Marta"])
    stale = a.use("run_action", ok=False, action="bills/{id}/post", id=bill["id"], version=1)
    assert "version_conflict" in stale and "current_version" in stale
    assert act("bills/{id}/post", bill["id"])["status"] == "posted"
    events = AuditEvent.objects.filter(org=practice, origin="asistente", object_id=bill["id"])
    assert {e.actor for e in events} == {"Diana Rojas", "Marta Quintero"}


def test_a_real_company_keeps_its_password_and_profile_limits(real, client, connect):
    a = connect(org=real.org)
    assert a.use("get_guide")["profiles"] == []
    a.use("switch_profile", ok=False, profile="00000000-0000-0000-0000-000000000000")
    party = a.use("create_record", resource="parties", fields={"name": "Uno", "nit": "900555111"})
    from core.api import COMMANDS

    assert COMMANDS["party-accounts/{id}/verify"]["risky"]
    account = a.use(
        "create_record",
        resource="party-accounts",
        fields={"party": party["id"], "bank": "Banco Uno", "account_number": "123456789", "holder_id": "900555111"},
    )
    said = a.use(
        "run_action",
        ok=False,
        action="party-accounts/{id}/verify",
        id=account["id"],
        version=account["version"],
        fields={"reason": "Llamé al número conocido"},
    )
    assert "dentro de Cauce" in said and "contraseña" in said


def test_another_company_does_not_exist(connect, real, practice):
    a = connect(org=real.org)
    theirs = Bill.objects.filter(org=practice).first()
    assert "not_found" in a.use("get_record", ok=False, resource="bills", id=str(theirs.pk))
    for odd in ("../meta", "x/y", ""):
        a.use("get_record", ok=False, resource="bills", id=odd)


def test_the_host_sends_these_addresses_to_the_program():
    import re
    from pathlib import Path

    rules = json.loads((Path(__file__).resolve().parents[1] / "vercel.json").read_text("utf-8"))["rewrites"]

    def goes(path):
        return next(r["destination"] for r in rules if re.fullmatch(r["source"], path))

    for path in ("/mcp", "/oauth/token", "/oauth/register", "/.well-known/oauth-protected-resource/mcp"):
        assert goes(path) == "/api/index"
    assert goes("/oauth/authorize") == goes("/hoy") == "/index.html"
