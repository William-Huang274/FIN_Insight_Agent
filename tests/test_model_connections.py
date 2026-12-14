import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from apps.workbench.backend import model_connections as con
from sec_agent.agent_runtime.personal_research_keys import ResearchKeys


@pytest.fixture
def keys(tmp_path):
    key = tmp_path / "key"
    key.write_bytes(Fernet.generate_key())
    return ResearchKeys(tmp_path, key)


def config(**values):
    return dict(
        dict(url=con.DS, name="research", model="deepseek-v4-flash", role="chat"),
        **values,
    )


def test_binding(keys):
    def storage(op, **values):
        return con.storage(keys, "alice", op, values)

    row = storage("save", **config(), secret="private-sample-123")
    assert storage("list")[0]["active"]
    assert "private-sample-123" not in str(storage("list"))
    assert b"private-sample-123" not in keys.database.read_bytes()
    assert not con.storage(keys, "bob", "list", {})
    with pytest.raises(HTTPException):
        con.storage(keys, "bob", "probe", row)
    with pytest.raises(HTTPException):
        storage("save", **row, **config(url=con.ROUTER))
    with pytest.raises(HTTPException):
        storage("save", **row, **config(url="http://localhost"))
    with pytest.raises(HTTPException):
        storage("save", **row, **config(role="embedding"))
    row2 = storage("save", **row, **config(model="deepseek-v4-pro"))
    assert storage("probe", **row2)[1] == "private-sample-123"
    with pytest.raises(HTTPException):
        storage("delete", **row)
    storage("delete", **row2)
    assert not storage("list")


def test_safety_and_balance():
    calls = []

    def serve(req):
        calls.append(req)
        if req.url.path.endswith("models"):
            return httpx.Response(302, headers={"location": "https://example.org"})
        if req.url.path.endswith("credits"):
            return httpx.Response(
                200, json={"data": {"total_credits": "3.23", "total_usage": "2.8"}}
            )
        return httpx.Response(
            200,
            json={
                "is_available": True,
                "balance_infos": [
                    {
                        "currency": "CNY",
                        "total_balance": "4.13",
                        "granted_balance": "1.13",
                        "topped_up_balance": "3",
                    }
                ],
            },
        )

    def go(op, **kwargs):
        return con.call(
            config(**kwargs), "test", op, transport=httpx.MockTransport(serve)
        )

    assert go("probe")["http"] == 302 and len(calls) == 1
    assert go("balance")["balances"][0]["total"] == "4.13"
    assert go("balance", url=con.ROUTER)["balances"][0]["total"] == "0.43"
    assert go("balance", url="https://api.openai.com/v1")["status"] == "unsupported"
    assert len(calls) == 3 and all(req.method == "GET" for req in calls)


def test_network_and_auth():
    def offline(req):
        raise httpx.ConnectError("secret")

    def denied(req):
        return httpx.Response(403, text="secret")

    for transport, proxy in [(offline, True), (denied, False)]:
        info = con.call(
            config(), "private", "probe", transport=httpx.MockTransport(transport)
        )
        assert ("代理" in info["note"]) == proxy and "secret" not in str(info)


@pytest.mark.parametrize(
    "role,path,data",
    [
        ("chat", "chat/completions", {"choices": [{"message": {"content": "OK"}}]}),
        ("embedding", "embeddings", {"data": [{"embedding": [1, 2, 3]}]}),
        (
            "rerank",
            "rerank",
            {
                "results": [
                    {"index": 0, "relevance_score": 0.6},
                    {"index": 1, "relevance_score": 0.1},
                ]
            },
        ),
    ],
)
def test_three_separate_protocols(role, path, data):
    def serve(req):
        assert req.method == "POST" and req.url.path.endswith(path)
        return httpx.Response(200, json=data)

    info = con.call(
        config(url="https://api.siliconflow.cn/v1", role=role),
        "test",
        "sample",
        transport=httpx.MockTransport(serve),
    )
    assert info["status"] == "ok"


def test_private_comparison_and_user_input_limits():
    pair = con.trial_input(
        {"query": "现金", "documents": ["经营现金", "折旧"]}, "embedding"
    )
    with pytest.raises(HTTPException):
        con.trial_input({"query": "test", "documents": ["x", ""]}, "rerank")

    def embed(req):
        import json

        assert json.loads(req.content)["input"] == ["现金", "经营现金", "折旧"]
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": i, "embedding": v}
                    for i, v in [(2, [0, 3]), (0, [1, 0]), (1, [5, 0])]
                ]
            },
        )

    row = con.call(
        config(role="embedding"),
        "test",
        "trial",
        trial=pair,
        transport=httpx.MockTransport(embed),
    )
    assert row["scores"] == [1.0, 0.0]
    with pytest.raises(ValueError):
        con.scores({"data": []})


def test_real_routes_and_explicit_binding(keys, monkeypatch):
    from fastapi.testclient import TestClient
    from fastapi import FastAPI, APIRouter

    monkeypatch.setattr(con, "service_owner", lambda: "reader")
    monkeypatch.setattr(ResearchKeys, "configured", lambda: keys)

    def check(request):
        if request.headers.get("x-workbench-request") != "1":
            raise HTTPException(403)

    app = FastAPI()
    router = APIRouter(prefix="/model-access")
    con.install(router, check)
    app.include_router(router)
    prefix = "/model-access/connections"
    with TestClient(app) as c:
        assert c.post(prefix + "/save", json=config()).status_code == 403
        c.headers.update({"X-Workbench-Request": "1"})
        row = c.post(
            prefix + "/save", json={**config(), "secret": "test-only-in-memory"}
        ).json()
        listing = c.get(prefix)
        assert "no-store" in listing.headers["Cache-Control"]
        assert "test-only-in-memory" not in listing.text
        assert listing.json()["items"][0]["id"] == row["id"]
        for op in ["sample", "trial", "delete", "personal"]:
            assert c.post(prefix + "/" + op, json=row).status_code == 409
        assert not keys.contains("reader")
        assert (
            c.post(prefix + "/personal", json={**row, "confirm": True}).status_code
            == 200
        )
        assert keys.read("reader").get_secret_value() == "test-only-in-memory"
        assert (
            c.post(prefix + "/delete", json={**row, "confirm": True}).status_code == 200
        )
        assert c.get(prefix).json()["items"] == []
        assert keys.contains("reader")


def test_measure_compare_and_disclose_only_safe_compatibility(keys, monkeypatch):
    from sec_agent.agent_runtime.embedding_health import read_health, grant

    monkeypatch.setattr(ResearchKeys, "configured", lambda: keys)
    monkeypatch.setenv("FINSIGHT_PROVIDER_ENDPOINTS", "https://private-gateway.test/v1")
    details = config(
        role="embedding", url="https://private-gateway.test/v1", model="v1"
    )

    def send(path, obj):
        return con.storage(keys, "alice", path, obj)

    row = send("save", {**details, "secret": "ephemeral-only"})

    def measure(row, vec, model):
        data = {"model": model, "data": [{"embedding": vec}]}
        reply = con.call(
            details,
            "ephemeral-only",
            "sample",
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=data)),
        )
        assert reply["dimensions"] == len(vec)
        return dict(
            id=row["id"],
            rev=send("record", {**row, "measurement": reply["measurement"]}),
        )

    first = measure(row, [1, 2, 3], "v1")
    with pytest.raises(HTTPException):
        measure(row, [1, 2, 3], "outdated")
    assert not read_health(keys, "bob")
    assert read_health(keys, "alice")[0]["state"] == "unknown"
    second = measure(first, [1, 2, 3], "v1")
    assert read_health(keys, "alice")[0]["state"] == "consistent"
    third = measure(second, [3, 2, 1], "v1")
    assert read_health(keys, "alice")[0]["state"] == "drift"
    changed = send("save", {**third, **details, "model": "v2"})
    final = measure(changed, [3, 2, 1], "v2")
    report = grant("alice").tool.invoke({})
    assert "维度相同" in report and "rebuild" in report
    assert not any(
        x in report for x in ("ephemeral-only", "private-gateway", "fingerprint")
    )
    measure(final, [3, 2], "v2")
    assert "维度不同" in read_health(keys, "alice")[0]["reason"]


def test_balance_refresh_preserves_directory_and_never_invokes_a_model(monkeypatch):
    from sec_agent.agent_runtime import provider_catalog as catalog

    clock = [0]
    monkeypatch.setattr(catalog.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(catalog, "_cache", {})
    monkeypatch.setattr(catalog, "_balance_attempt", {})
    hits = []

    def metadata(*args):
        hits.append("directory")
        return dict(status="ok", models=["a"])

    monkeypatch.setattr(catalog, "fetch", metadata)
    original = catalog.renew_balance

    def handler(req):
        hits.append(req.url.path)
        assert req.method == "GET"
        return httpx.Response(
            200,
            json={
                "is_available": True,
                "balance_infos": [
                    {
                        "currency": "CNY",
                        "total_balance": "2",
                        "granted_balance": "1",
                        "topped_up_balance": "1",
                    }
                ],
            },
        )

    monkeypatch.setattr(
        catalog,
        "renew_balance",
        lambda row, key: original(row, key, httpx.MockTransport(handler)),
    )

    def get():
        return catalog.cached(("account", "alice"), "deepseek", "sandbox", False)

    get()
    clock[0] = 25
    assert get()["balances"][0]["total"] == "2"
    assert get()["models"] == ["a"]
    assert hits == ["directory", "/user/balance"]
    clock[0] = 301
    get()
    assert hits[-1] == "directory"
