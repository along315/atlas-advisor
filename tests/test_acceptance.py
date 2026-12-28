"""独立验收 P06。验证报价快照、订单去重、商品切换和人工审核。"""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain import seed
from app.records import Intent, Quote, Turn


def test_reprice_and_confirm_once(
    client: TestClient, visitor_client: TestClient, other_client: TestClient, session: Session
) -> None:
    """验收调价重核和跨店重放。参数为甲店管理员、访客、乙店管理员客户端及隔离会话。无返回值，断言失败抛 AssertionError。"""
    for shop in ("shop-a", "shop-b"):
        seed(session, shop)
    session.commit()
    chat = {"request_id": "qa-chat-first", "message": "请问指南有几份，能看图和讲解视频吗？今天多少钱？"}
    turn = visitor_client.post("/api/chat", json=chat).raise_for_status().json()
    assert "两份" in turn["answer"] and turn["sources"]
    assert {"image", "video"} <= {item["kind"] for item in turn["media"]}
    assert any(item["kind"] == "video" and item["start_seconds"] == 125 for item in turn["media"])
    old = turn["quote"]
    assert (old["currency"], old["price_cents"]) == ("USD", 248000)
    assert visitor_client.post("/api/chat", json=chat).json()["id"] == turn["id"]
    assert other_client.get(f"/api/sessions/{turn['session_id']}/messages").status_code == 404
    confirm = "/api/orders/confirm"
    stale = {"quote_id": old["id"], "request_id": "qa-order-first"}
    assert other_client.post(confirm, json=stale).status_code in (403, 404)
    path = "/api/products/TRAVEL-01/price"
    update = {"version": old["version"], "price_cents": 258000, "available": True}
    assert visitor_client.post(path, json=update).status_code == 403
    client.post(path, json=update).raise_for_status()
    assert client.post(path, json=update).status_code == 409
    change = visitor_client.post(confirm, json=stale).raise_for_status().json()
    assert change["status"] == "reconfirm" and change["quote"]["price_cents"] == 258000
    assert session.scalars(select(Intent)).all() == []
    session.rollback()
    request = {"quote_id": change["quote"]["id"], "request_id": "qa-order-reconfirmed"}
    accepted = visitor_client.post(confirm, json=request).json()
    assert accepted["status"] == "confirmed"
    assert visitor_client.post(confirm, json=request).json()["order"]["id"] == accepted["order"]["id"]
    # 新会话查询快照和意向表，排除缓存返回相同 ID 却重复落单。
    intent = session.scalars(select(Intent)).one()
    assert (intent.id, intent.quote_id, intent.price_cents) == (accepted["order"]["id"], request["quote_id"], 258000)
    assert session.get(Quote, old["id"]).price_cents == 248000
    assert session.scalars(select(Turn).where(Turn.request_id == chat["request_id"])).one().id == turn["id"]
    b = other_client.post("/api/chat", json={"request_id": "qa-shop-b", "message": "远行服务包多少钱？"}).json()
    assert b["quote"]["price_cents"] == 318000


def test_price_outage_never_uses_previous_turn(client: TestClient, visitor_client: TestClient, session: Session) -> None:
    """验证停价时同会话不会回退到旧卡。参数为管理员、访客客户端和隔离会话。无返回值，断言失败抛 AssertionError。"""
    seed(session, "shop-a")
    session.commit()
    first = visitor_client.post("/api/chat", json={"message": "今天多少钱？", "request_id": "qa-online"}).json()
    client.post("/api/products/TRAVEL-01/price", json={
        "version": first["quote"]["version"], "price_cents": 248000, "available": False,
    }).raise_for_status()
    failed = visitor_client.post("/api/chat", json={
        "message": "现在报价是多少？", "request_id": "qa-offline", "session_id": first["session_id"],
    }).raise_for_status().json()
    assert failed["quote"] is None and failed["ticket_id"]
    assert "2480" not in failed["answer"].replace(",", "")
    assert any(row["id"] == failed["ticket_id"] for row in client.get("/api/tickets").json()["items"])


def test_expert_reply_requires_independent_review(
    visitor_client: TestClient, operator_client: TestClient, reviewer_client: TestClient, session: Session
) -> None:
    """验证待审答复无法成为事实。参数为访客、运营、审核员客户端及隔离会话。无返回值，断言失败抛 AssertionError。"""
    seed(session, "shop-a")
    session.commit()
    question = "能寄送纸质发票吗？"
    turn = visitor_client.post("/api/chat", json={"message": question, "request_id": "qa-invoice-1"}).json()
    ticket = next(item for item in operator_client.get("/api/tickets").json()["items"] if item["id"] == turn["ticket_id"])
    path = "/api/tickets/" + ticket["id"]
    reply = operator_client.post(path + "/reply", json={
        "version": ticket["version"], "answer": "纸质发票请在蓝色服务台申请。",
    }).raise_for_status().json()
    review = {"version": reply["version"], "approve": True}
    assert operator_client.post(path + "/review", json=review).status_code == 403
    pending = visitor_client.post("/api/chat", json={"message": question, "request_id": "qa-invoice-2"}).json()
    assert "蓝色服务台" not in pending["answer"]
    reviewer_client.post(path + "/review", json=review).raise_for_status()
    live = visitor_client.post("/api/chat", json={"message": question, "request_id": "qa-invoice-3"}).json()
    assert "蓝色服务台" in live["answer"] and live["sources"]
