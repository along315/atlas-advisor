"""验证无合成种子的正式建档、真实模型适配边界和跨店素材限制。"""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import llm
from app.domain import seed
from app.records import Article, Prompt, Turn


def test_empty_shop(client: TestClient, operator_client: TestClient, visitor_client: TestClient,
                    reviewer_client: TestClient, other_client: TestClient, session: Session) -> None:
    """以两店及三个角色的客户端和真实事务完成无样例首单，无返回，失败抛断言。"""
    assert not client.get("/api/products").json()["items"]
    sku = "MUSEUM-QUIET"
    body = {"id": sku, "name": "博物馆随行包", "currency": "EUR", "price_cents": 6200}
    assert visitor_client.post("/api/products", json=body).status_code == 403
    item = operator_client.post("/api/products", json=body).raise_for_status().json()
    assert item["available"] is False and len(client.get("/api/prompts").json()["items"]) == 1
    assert client.post("/api/products", json=body).status_code == 409
    assert other_client.get("/api/products").json()["items"] == []
    assert client.get("/api/media").json()["items"] == []
    first = {"request_id": "unpublished", "product_id": sku, "message": "手册有几本？"}
    article = operator_client.post("/api/knowledge", json={
        "product_id": sku, "question": first["message"], "text": "随行包含一本鉴赏手册。"
    }).raise_for_status().json()
    assert article["published"] == 0 and not visitor_client.post("/api/chat", json=first).json()["sources"]
    reviewer_client.post(f"/api/knowledge/{article['id']}/publish", json={"version": 1}).raise_for_status()
    operator_client.post(f"/api/products/{sku}/price", json={"version": 1, "price_cents": 6200,
                                                           "available": True}).raise_for_status()
    turn = visitor_client.post("/api/chat", json={**first, "request_id": "published",
                                                "message": "手册有几本，报价多少？"}).raise_for_status().json()
    assert "鉴赏手册" in turn["answer"] and turn["quote"]["currency"] == "EUR"
    order = visitor_client.post("/api/orders/confirm", json={
        "request_id": "registration", "quote_id": turn["quote"]["id"]
    }).raise_for_status().json()["order"]
    assert order["price_cents"] == 6200 and order["product_id"] == sku
    assert session.scalars(select(Prompt)).one().status == "active"
    candidate = operator_client.post("/api/prompts", json={
        "instruction": "简短表达。", "model": "local-brief"
    }).raise_for_status().json()
    report = client.post(f"/api/prompts/{candidate['id']}/test").json()["evaluation"]
    assert report["passed"] and all(item["product_id"] == sku for item in report["cases"])


def test_media_scope(other_client: TestClient, session: Session) -> None:
    """用乙店客户端与事务验证同名商品不复用甲店画面，返回 None，失败抛断言。"""
    seed(session, "shop-b")
    session.commit()
    turn = other_client.post("/api/chat", json={"message": "指南数量？想看图和视频", "request_id": "shop-b"}).json()
    assert "一份" in turn["answer"] and not turn["media"] and not other_client.get("/api/media").json()["items"]


@pytest.mark.parametrize("source", ["cli", "appkey"])
def test_governed_expression(session: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    """以数据库、客户端、环境替换器和两种来源检查表达模型契约，返回 None，失败抛断言。"""
    monkeypatch.setenv("ATLAS_LLM_MODE", source)
    seed(session, "shop-a")
    session.commit()

    def complete(body: dict, timeout: float = 60) -> dict:
        """检查工具不可执行和裁剪后的请求字典及浮点超时，返回受限风格，失败抛断言。"""
        assert timeout == 60 and "tools" not in body
        text = json.dumps(body, ensure_ascii=False)
        for sensitive in ["1980", "2480", "price_cents", "visitor-a", "contact@example.invalid"]:
            assert sensitive not in text
        assert body["response_format"]["type"] == "json_schema"
        return {"source": source, "model": "test-expression", "usage": {"total_tokens": 90},
                "choices": [{"message": {"content": '{"style":"polite"}'}}]}

    monkeypatch.setattr(llm, "complete", complete)
    data = client.post("/api/chat", json={"request_id": "model", "message":
        "contact@example.invalid 上次 USD 1980，今天多少钱，几份指南？"}).raise_for_status().json()
    assert data["answer"].startswith("您好，") and data["quote"]["price_cents"] == 248000
    trace = client.get("/api/traces/" + data["trace_id"]).json()
    assert trace["metrics"]["model_source"] == source and data["model"] == "test-expression"
    assert "1980" not in session.scalar(select(Turn)).message

    def failed(body: dict, timeout: float = 60) -> dict:
        """接收请求字典和浮点秒数，模拟模型超时，无正常返回，必抛 ModelError。"""
        raise llm.ModelError("timeout")

    monkeypatch.setattr(llm, "complete", failed)
    retry = client.post("/api/chat", json={"request_id": "broken", "message": "指南有几份？"}).json()
    assert retry["model"] == "unavailable" and "两份" in retry["answer"]
    assert any(s["status"] == "extractive" for s in retry["steps"])


def test_conflict(session: Session, client: TestClient) -> None:
    """在隔离会话里加入冲突说明，用管理客户端验证拒绝拼接，返回 None，失败抛断言。"""
    seed(session, "shop-a")
    session.add(Article(shop_id="shop-a", product_id="TRAVEL-01", source="合成", question="指南有几份？",
                        text="远行服务包附三份使用指南。", reviewer="synthetic"))
    session.commit()
    data = client.post("/api/chat", json={"request_id": "conflict", "message": "指南有几份？"}).json()
    assert data["ticket_id"] and not data["sources"] and "三份" not in data["answer"]
