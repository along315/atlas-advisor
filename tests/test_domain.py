"""通过真实认证、隔离数据库和 HTTP 重放验证咨询业务。"""

from concurrent.futures import ThreadPoolExecutor
from time import sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from app.core import AuditEvent
from app.domain import seed
from app.records import Intent, Quote, Ticket, Turn


@pytest.fixture(autouse=True)
def catalog(session: Session) -> None:
    """为每例的 Session 准备两店，返回 None，持久化失败向上抛出。"""
    seed(session, "shop-a")
    seed(session, "shop-a")
    seed(session, "shop-b")
    session.commit()


def ask(browser: TestClient, message: str, **kwargs) -> dict:
    """接受测试客户端、问题字符串及附加字段，返回成功咨询字典，状态异常抛 HTTPStatusError。"""
    return browser.post("/api/chat", json={"message": message, "request_id": str(uuid4()), **kwargs}).raise_for_status().json()


def test_flow(client: TestClient, other_client: TestClient, visitor_client: TestClient, session: Session) -> None:
    """用甲乙管理端、甲访客和数据库验证原轮重放、改价核价与订单，失败抛断言，无返回。"""
    text = "里面有几份指南？能看看图和讲解视频吗？今天多少钱？"
    first = ask(visitor_client, text, request_id="once")
    assert first == ask(visitor_client, text, request_id="once")
    assert "两份" in first["answer"] and first["quote"]["price_cents"] == 248000
    assert {m["kind"]: m["start_seconds"] for m in first["media"]} == {"image": 0, "video": 125}
    assert first["sources"][0]["version"] == 1
    assert visitor_client.post("/api/chat", json={"request_id": "once", "message": "改键"}).status_code == 409
    assert client.get(f"/api/sessions/{first['session_id']}/messages").status_code == 404
    assert session.scalar(select(func.count()).select_from(Turn)) == 1
    assert "248000" not in str(session.scalar(select(Turn)).result)
    session.rollback()
    data = {"version": 1, "price_cents": 258000, "available": True}
    path = "/api/products/TRAVEL-01/price"
    assert visitor_client.post(path, json=data).status_code == 403
    assert client.post(path, json=data).status_code == 200
    assert client.post(path, json=data).status_code == 409
    latest = ask(visitor_client, "现在买要多少，附几本说明？", session_id=first["session_id"])
    assert latest["quote"]["price_cents"] == 258000 and "两份" in latest["answer"]
    assert ask(other_client, "指南多少钱？")["quote"]["price_cents"] == 318000
    params = {"request_id": "buy", "quote_id": first["quote"]["id"]}
    url = "/api/orders/confirm"
    denied = other_client.post(url, json=params)
    assert denied.status_code == 404 and denied.headers["X-Trace-Id"]
    changed = visitor_client.post(url, json=params).json()
    assert changed["status"] == "reconfirm" and changed["quote"]["price_cents"] == 258000
    assert visitor_client.post(url, json=params).json() == changed
    assert not visitor_client.get("/api/orders").json()["items"]
    params["quote_id"] = changed["quote"]["id"]
    assert visitor_client.post(url, json=params).status_code == 409
    params["request_id"] = "confirm"
    bought = visitor_client.post(url, json=params).raise_for_status().json()
    assert bought == visitor_client.post(url, json=params).json()
    assert [bought["order"]] == visitor_client.get("/api/orders").json()["items"]
    assert session.get(Quote, first["quote"]["id"]).price_cents == 248000
    assert session.scalar(select(func.count()).select_from(Intent)) == 1
    assert any(event.detail.get("trace_id") == denied.headers["X-Trace-Id"] for event in
               session.scalars(select(AuditEvent).where(AuditEvent.action == "advisor.denied")))


def test_concurrent_once(client: TestClient, session: Session) -> None:
    """用甲客户端和 Session 验证并发同卡确认只落一笔，返回 None，失败抛断言。"""
    quote_id = ask(client, "查价")["quote"]["id"]

    def submit(idx: int) -> str:
        """按并发序号 int 提交两个不同请求键，返回订单号 str，失败抛 HTTPStatusError。"""
        return client.post("/api/orders/confirm", json={
            "request_id": f"retry-{idx % 2}", "quote_id": quote_id
        }).raise_for_status().json()["order"]["id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = set(pool.map(submit, range(8)))
    assert len(ids) == 1 and session.scalar(select(func.count()).select_from(Intent)) == 1


def test_context(client: TestClient, session: Session) -> None:
    """以管理员客户端和 Session 检查切换后的引用、价格、失效及恢复，返回 None，失败抛断言。"""
    first = ask(client, "几份指南，报价？")
    sid = first["session_id"]
    city = ask(client, "几份指南，报价？", product_id="CITY-02", session_id=sid)
    assert "城市" in city["answer"] and city["quote"]["price_cents"] == 128000
    assert all(row["product_id"] == "CITY-02" for row in city["sources"])
    assert ask(client, "报价", session_id=sid)["product_id"] == "CITY-02"
    ask(client, "回远行", product_id="TRAVEL-01", session_id=sid)
    assert client.post("/api/orders/confirm", json={
        "request_id": "revived", "quote_id": first["quote"]["id"]
    }).status_code == 409
    assert "event: done" in client.get("/api/chat/" + city["request_id"] + "/events", headers={"Last-Event-ID": "2"}).text
    assert client.delete(f"/api/sessions/{sid}").json()["deleted"] == 4
    assert not any(row.message for row in session.scalars(select(Turn)))
    assert not client.get("/api/sessions").json()["items"]


def test_outage(client: TestClient, session: Session) -> None:
    """用本店客户端与数据库验证故障不读旧价，工单可追溯，返回 None，失败抛断言。"""
    first = ask(client, "今天售价？")
    client.post("/api/products/TRAVEL-01/price", json={"version": 1, "price_cents": 249000, "available": False})
    later = ask(client, "上次 USD 2,480，现在的报价？", session_id=first["session_id"])
    assert not later["quote"] and "暂不可报价" in later["answer"] and "2,480" not in str(later)
    assert session.get(Ticket, later["ticket_id"]).trace_id == later["trace_id"]
    assert client.post("/api/orders/confirm", json={
        "quote_id": first["quote"]["id"], "request_id": "outage"
    }).status_code == 503


def test_slow_price(client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """用 TestClient、隔离 Session 和计时补丁 MonkeyPatch 验证核价超时、工单及恢复重试，无返回，失败抛断言。"""
    first = ask(client, "报价")
    params = {"quote_id": first["quote"]["id"], "request_id": "slow"}
    engine = session.get_bind()

    def delay(conn: Connection, cursor: object, statement: str, parameters: object,
              context: object, executemany: bool) -> None:
        """按 Connection 和 SQL 文本 str 延迟核价回包，游标、实参、上下文及批量布尔位由驱动提供，无返回，无业务异常。"""
        # 只延迟真实保存点内的商品查询，商品保持启用，避免把运营暂停误测为慢读故障。
        if conn.in_nested_transaction() and "FROM advisor_product" in statement:
            sleep(.025)

    event.listen(engine, "after_cursor_execute", delay)
    try:
        with monkeypatch.context() as timing:
            timing.setattr("app.domain.PRICE_DEADLINE_S", .01)
            later = ask(client, "上次 USD 2480，现在呢，有几本指南，多少钱？", session_id=first["session_id"])
            assert later["quote"] is None and "两份" in later["answer"] and "暂不可报价" in later["answer"]
            assert "2480" not in str(later["answer"]) and "2480" not in later["message"]
            assert any(s["tool"] == "quote" and s["status"] == "timeout" for s in later["steps"])
            assert client.post("/api/orders/confirm", json=params).status_code == 503
    finally:
        event.remove(engine, "after_cursor_execute", delay)
    assert session.get(Ticket, later["ticket_id"]).reason == "定价服务超时"
    assert session.scalar(select(func.count()).select_from(Quote)) == 1
    assert session.scalar(select(func.count()).select_from(Intent)) == 0
    session.rollback()
    result = client.post("/api/orders/confirm", json=params).raise_for_status().json()
    assert result["status"] == "confirmed" and session.scalar(select(func.count()).select_from(Intent)) == 1


def test_review(client: TestClient, visitor_client: TestClient, operator_client: TestClient,
                reviewer_client: TestClient, other_client: TestClient) -> None:
    """使用五个隔离角色验证承办、复审和跨店范围，返回 None，失败抛断言。"""
    question = "可否补寄纸质指南？"
    turn = ask(visitor_client, question)
    assert turn["ticket_id"] and not turn["sources"]
    path = "/api/tickets/" + turn["ticket_id"]
    assert not other_client.get("/api/tickets").json()["items"]
    assert other_client.post(path + "/claim", json={"version": 1}).status_code == 404
    assert operator_client.post(path + "/claim", json={"version": 1}).json()["version"] == 2
    assert client.post(path + "/claim", json={"version": 2}).status_code == 409
    body = {"version": 2, "answer": "可联系服务台补寄一次纸质指南。"}
    assert operator_client.post(path + "/reply", json=body).json()["status"] == "pending"
    assert not visitor_client.get("/api/tickets").json()["items"][0]["answer"]
    assert ask(visitor_client, question)["ticket_id"]
    review = {"version": 3, "approve": True}
    assert operator_client.post(path + "/review", json=review).status_code == 403
    assert reviewer_client.post(path + "/review", json=review).json()["status"] == "approved"
    assert reviewer_client.post(path + "/review", json=review).status_code == 409
    assert "服务台" in ask(visitor_client, "纸质使用手册能补发吗")["answer"]
    assert ask(other_client, question)["ticket_id"]


def test_publish_media(client: TestClient, visitor_client: TestClient, other_client: TestClient) -> None:
    """用三客户端检查草稿热更、失效媒体及断点续读，返回 None，失败抛断言。"""
    first = ask(visitor_client, "几份指南，能看图和视频吗？")
    source = first["sources"][0]
    path = "/api/knowledge/" + source["id"]
    assert other_client.post(path, json={"version": 1, "text": "别店"}).status_code == 404
    assert client.post(path, json={"version": 1, "text": "旧报价 USD 1,980"}).status_code == 422
    draft = client.post(path, json={"version": 1, "text": "远行服务包附三份使用指南。"}).json()
    assert draft["published"] == 1
    assert "两份" in ask(visitor_client, "几本手册？")["answer"]
    assert client.post(path + "/publish", json={"version": draft["version"]}).json()["published"] == 2
    image, video = first["media"]
    assert visitor_client.get(image["url"]).content.startswith(b"\x89PNG")
    assert other_client.get(image["url"]).status_code == 404
    content = visitor_client.get(video["url"], headers={"Range": "bytes=0-31"})
    assert content.status_code == 206 and len(content.content) == 32
    assert client.post("/api/media/" + image["id"], json={"version": 1, "active": False}).status_code == 200
    assert visitor_client.get(image["url"]).status_code == 404
    new = ask(visitor_client, "给张图，指南有几份")
    assert not new["media"] and "三份" in new["answer"] and new["sources"][0]["version"] == 2
    history = visitor_client.get(f"/api/sessions/{first['session_id']}/messages").json()["items"][0]
    assert not history["sources"] and history["media"] == [video]


def test_release(client: TestClient, operator_client: TestClient, reviewer_client: TestClient,
                 visitor_client: TestClient, session: Session) -> None:
    """用管理、提报、审核、访客端及事务验证失败到发布和回退，返回 None，失败抛断言。"""
    turn = ask(visitor_client, "指南有几份")
    first = client.get("/api/prompts").json()["items"][0]
    path = f"/api/messages/{turn['id']}/feedback"
    body = {"rating": "bad", "comment": "表达应简洁"}
    assert client.post(path, json=body).status_code == 404
    feedback = visitor_client.post(path, json=body).json()
    assert visitor_client.post(path, json=body).json() == feedback
    candidate = {"feedback_id": feedback["id"], "instruction": "采用简短表达。", "model": "no-provider"}
    failed = operator_client.post("/api/prompts", json=candidate).json()
    prefix = "/api/prompts/" + failed["id"]
    assert client.post(prefix + "/test").json()["status"] == "failed"
    assert reviewer_client.post(prefix + "/activate").status_code == 409
    candidate["model"] = "local-brief"
    version = operator_client.post("/api/prompts", json=candidate).json()
    url = "/api/prompts/" + version["id"]
    assert reviewer_client.post(url + "/activate").status_code == 409
    tested = operator_client.post(url + "/test").json()
    assert tested["status"] == "tested" and tested["evaluation"]["baseline_trace_id"] == turn["trace_id"]
    assert operator_client.post(url + "/activate").status_code == 403
    assert reviewer_client.post(url + "/activate").json()["status"] == "active"
    assert ask(visitor_client, "指南呢", channel="voice")["model"] == "local-brief"
    reviewer_client.post(f"/api/prompts/{first['id']}/activate").raise_for_status()
    assert ask(visitor_client, "指南几份")["prompt_version"] == 1
    assert session.scalar(select(AuditEvent).where(AuditEvent.action == "advisor.rollback"))


def test_invalid_reference(client: TestClient, other_client: TestClient) -> None:
    """检查媒体跨店、跨商品、撤回与无权输入，参数为两店客户端，无返回，失败抛断言。"""
    asset = client.get("/api/media").json()["items"][0]
    body = {"message": "看这个，多少钱", "media_id": asset["id"], "request_id": "invalid"}
    assert other_client.post("/api/chat", json=body).status_code == 404
    assert client.post("/api/chat", json={**body, "product_id": "CITY-02"}).status_code == 404
    assert client.post("/api/chat", json={**body, "shop_id": "shop-b"}).status_code == 422
    assert client.post("/api/media/" + asset["id"], json={"version": 1, "active": False}).status_code == 200
    assert client.post("/api/chat", json=body).status_code == 404
    assert not client.get("/api/sessions").json()["items"]
