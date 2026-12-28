"""验证无合成商品的正式目录、知识发布与版本复测使用同一店铺的真实资料。"""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import AuditEvent
from app.records import Article, Product, Prompt, Release

SKU = "GARDEN-PASS"
PRODUCT = {"id": SKU, "name": "植物园通行证", "currency": "CNY", "price_cents": 6801, "available": True}
QUESTION = "通行证如何激活？"
ANSWER = "在植物园入口扫码激活。"


def create_draft(browser: TestClient, sku: str, answer: str) -> dict:
    """用已授权的 TestClient、商品号和本地说明两个 str 建立未发布资料，返回字典，接口失败抛 HTTPStatusError。"""
    return browser.post("/api/knowledge", json={
        "product_id": sku, "question": QUESTION, "text": answer,
    }).raise_for_status().json()


def candidate_path(browser: TestClient, feedback: str | None = None) -> str:
    """按 TestClient 和可选反馈号 str 创建候选，返回其接口前缀字符串，接口失败抛 HTTPStatusError。"""
    candidate = browser.post("/api/prompts", json={
        "instruction": "使用简短表达，严格引用审核事实。", "model": "local-brief", "feedback_id": feedback,
    }).raise_for_status().json()
    return "/api/prompts/" + candidate["id"]


def test_first_catalog_version(client: TestClient, operator_client: TestClient, reviewer_client: TestClient,
                               visitor_client: TestClient, session: Session) -> None:
    """借管理、运营、审核和访客 TestClient 及 Session 核验草稿隔离和首个商品复测闭环，无返回，失败抛 AssertionError。"""
    assert session.scalar(select(Release)) is None and session.scalar(select(Product)) is None
    operator_client.post("/api/products", json=PRODUCT).raise_for_status()
    initial = client.get("/api/prompts").json()["items"]
    assert [(item["version"], item["status"]) for item in initial] == [(1, "active")]
    assert visitor_client.get("/api/products").json()["items"] == [{"id": SKU, "name": PRODUCT["name"]}]
    article = create_draft(operator_client, SKU, ANSWER)
    path = candidate_path(operator_client)
    failed = reviewer_client.post(path + "/test").raise_for_status().json()
    assert failed["status"] == "failed" and "已发布知识" in failed["evaluation"]["reason"]
    assert reviewer_client.post(path + "/activate").status_code == 409
    article_path = "/api/knowledge/" + article["id"]
    live = reviewer_client.post(article_path + "/publish", json={"version": article["version"]}).raise_for_status().json()
    # 草稿迭代不应改变复测证据，也不能污染线上回答。
    operator_client.post(article_path, json={"version": live["version"], "text": "未审核的入园方式。"}).raise_for_status()
    result = reviewer_client.post(path + "/test").raise_for_status().json()
    cases = result["evaluation"]["cases"]
    assert result["status"] == "tested" and len(cases) == 3
    assert {case["product_id"] for case in cases} == {SKU}
    assert [row["channel"] for row in cases[:2]] == ["text", "voice"]
    assert all(row["source_versions"] == [{"id": article["id"], "version": 1}] for row in cases[:2])
    assert all(row["passed"] for row in cases)
    assert operator_client.post(path + "/activate").status_code == 403
    assert reviewer_client.post(path + "/activate").raise_for_status().json()["status"] == "active"
    turn = visitor_client.post("/api/chat", json={"request_id": "opening", "product_id": SKU,
                               "message": "通行证如何激活，多少钱？"}).raise_for_status().json()
    assert turn["prompt_version"] == 2 and ANSWER in turn["answer"] and "未审核" not in turn["answer"]
    assert turn["quote"]["price_cents"] == 6801 and turn["quote"]["currency"] == "CNY"
    assert "6801" not in turn["answer"] and "68.01" not in turn["answer"]
    assert session.get(Release, "shop-a").prompt_id == result["id"]


def test_feedback_pins_correct_product(client: TestClient, other_client: TestClient, visitor_client: TestClient) -> None:
    """用两店管理和甲店访客的 TestClient 验证复测按反馈锁定原商品与原店，无返回，失败抛 AssertionError。"""
    for browser, answer in ((client, ANSWER), (other_client, "由展馆人工柜台激活。")):
        browser.post("/api/products", json=PRODUCT).raise_for_status()
        draft = create_draft(browser, SKU, answer)
        browser.post("/api/knowledge/" + draft["id"] + "/publish", json={"version": 1}).raise_for_status()
    turn = visitor_client.post("/api/chat", json={
        "product_id": SKU, "message": QUESTION, "request_id": "feedback-1",
    }).raise_for_status().json()
    feedback = visitor_client.post("/api/messages/" + turn["id"] + "/feedback",
                                   json={"rating": "bad", "comment": "表达可以更简洁"}).raise_for_status().json()
    # 后登记的新商品有更新的证据，复测仍须回到原反馈的商品和店铺。
    client.post("/api/products", json={**PRODUCT, "id": "HALL-PASS", "name": "展馆通行证"}).raise_for_status()
    newest = create_draft(client, "HALL-PASS", "到展馆入口激活。")
    client.post("/api/knowledge/" + newest["id"] + "/publish", json={"version": 1}).raise_for_status()
    path = candidate_path(client, feedback["id"])
    assert other_client.post(path + "/test").status_code == 404
    evaluation = client.post(path + "/test").raise_for_status().json()["evaluation"]
    assert evaluation["passed"] and evaluation["baseline_trace_id"] == turn["trace_id"]
    assert len(evaluation["cases"]) == 4 and {item["product_id"] for item in evaluation["cases"]} == {SKU}
    assert {source["id"] for item in evaluation["cases"] for source in item.get("source_versions", [])} == {
        turn["sources"][0]["id"],
    }


def test_registration_rejects_overrides(client: TestClient, reviewer_client: TestClient, session: Session) -> None:
    """以管理员、审核员 TestClient 和 Session 核对建档边界与拒绝后零写入，无返回，失败抛 AssertionError。"""
    assert reviewer_client.post("/api/products", json=PRODUCT).status_code == 403
    for invalid in ({"shop_id": "shop-b"}, {"currency": "JPY"}, {"price_cents": 1.1}, {"price_cents": True},
                    {"price_cents": 0}, {"available": "false"}, {"id": "../invalid"}, {"name": "隐私 13500001111"}):
        assert client.post("/api/products", json={**PRODUCT, **invalid}).status_code == 422
    for table in (Product, Prompt, Release, Article):
        assert session.scalar(select(table)) is None
    assert session.scalar(select(AuditEvent).where(AuditEvent.action == "advisor.initialize")) is None


def test_parallel_first_registration(client: TestClient, operator_client: TestClient, session: Session) -> None:
    """通过管理员和运营 TestClient 并发注册相同商品，使用 Session 查验唯一初始化，无返回，失败抛 AssertionError。"""
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = [pool.submit(browser.post, "/api/products", json=PRODUCT)
                     for browser in (client, operator_client)]
        assert sorted(task.result(timeout=20).status_code for task in responses) == [201, 409]
    assert session.scalars(select(Product)).one().id == SKU
    assert session.scalars(select(Release)).one().prompt_id == session.scalars(select(Prompt)).one().id
    assert session.scalars(select(AuditEvent).where(AuditEvent.action == "advisor.register")).one().resource == SKU


def test_connected_replay_uses_authorized_documents(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """以 TestClient 和 pytest 环境替换器验证联动复测只取受权远端商品资料，无返回，失败抛 AssertionError。"""
    import httpx

    from app import consult, quality
    from app.core import Actor

    client.post("/api/products", json=PRODUCT).raise_for_status()
    local = create_draft(client, SKU, "本地说明不得充当远端资料。")
    client.post("/api/knowledge/" + local["id"] + "/publish", json={"version": 1}).raise_for_status()
    monkeypatch.setenv("ADVISOR_MODE", "connected")
    calls = []

    def lookup(service: str, me: Actor, method: str, path: str, **kwargs: object) -> httpx.Response:
        """接收服务名、Actor、方法和路径字符串及请求选项，返回合成受权 HTTP 响应，调用越界抛 AssertionError。"""
        assert (service, me.shop_id, method, path) == ("atlas-conversations", "shop-a", "GET", "/api/knowledge/search")
        params = kwargs["params"]
        assert isinstance(params, dict) and params["product_id"] == SKU
        calls.append(params["q"])
        return httpx.Response(200, json={"items": [
            {"id": "remote-article", "product_id": SKU, "question": QUESTION, "text": ANSWER, "version": 5},
        ]})

    def expression(me: Actor, probe: object, candidate: Prompt, sources: list[dict]) -> tuple[str, str, dict]:
        """接收 Actor、探测轮次、候选 Prompt 和证据列表，返回受控表达与预算元组，证据不符抛 AssertionError。"""
        assert me.shop_id == "shop-a" and [item["id"] for item in sources] == ["remote-article"]
        return ANSWER, "controlled", {"price_isolated": True, "budget_ok": True}

    monkeypatch.setattr(consult, "peer", lookup)
    monkeypatch.setattr(quality, "render", expression)
    evaluation = client.post(candidate_path(client) + "/test").raise_for_status().json()["evaluation"]
    assert evaluation["passed"] and calls[:3] == ["", QUESTION, QUESTION]
    assert evaluation["cases"][0]["source_versions"] == [{"id": "remote-article", "version": 5}]
