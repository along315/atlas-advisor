"""以受控服务回执验证正式部署的复测、发布、回退和在线调用均核对实际模型来源。"""

import json

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import consult, llm
from app.core import Actor
from app.domain import seed
from app.records import Prompt, Release, Turn

FACT = "附两份使用指南。"
QUESTION = "附几份使用指南？"


@pytest.fixture
def deployment(client: TestClient, monkeypatch: pytest.MonkeyPatch, session: Session) -> dict:
    """按客户端、环境替身和隔离会话准备本店受控上下游状态字典，意外外部调用抛 AssertionError。"""
    seed(session, "shop-a")
    session.commit()
    monkeypatch.setenv("ATLAS_ENV", "production")
    monkeypatch.setenv("ADVISOR_MODE", "connected")
    state = {"mode": "external", "provider": "primary", "policy": 3, "source": "upstream",
             "model": "v1-model", "version": 4, "environment": "production", "revision": 6,
             "deployed": True, "calls": 0}

    def call(service: str, me: Actor, path: str, payload: dict, *, read: bool = False) -> dict:
        """按服务标识、店铺身份、路径、请求字典和只读标记返回受控回执，意外契约抛 AssertionError。"""
        assert me.shop_id == "shop-a"
        if service == "atlas-conversations":
            assert read and path == "knowledge/search"
            sku = payload["product_id"]
            if "冥王星" in payload["q"]:
                return {"items": []}
            return {"items": [{"id": "guide", "version": state["version"], "shop_id": me.shop_id,
                               "product_id": sku, "question": QUESTION, "text": FACT}]}
        state["calls"] += 1
        if service == "atlas-tuning":
            assert not read and path == "preview"
            reply = {"answer": FACT, "model": "style/dpo/v7", "revision": state["revision"],
                     "deployed": state["deployed"], "channel": payload["channel"]}
            if state["environment"] is not None:
                reply["environment"] = state["environment"]
            return reply
        assert not read and service == "atlas-gateway" and path == "v1/chat/completions"
        return {"choices": [{"message": {"content": FACT}}], "model": state["model"],
                "gateway": {"mode": state["mode"], "source": state["source"], "provider": state["provider"],
                            "policy_version": state["policy"], "logical_model": payload["model"]}}

    monkeypatch.setattr(consult, "call", call)
    return state


def candidate(client: TestClient, model: str = "atlas-auto") -> str:
    """用管理客户端和模型字符串提报候选，返回访问前缀字符串，提交失败抛 HTTPStatusError。"""
    result = client.post("/api/prompts", json={"model": model, "instruction": "简短表达，严格引用依据。"})
    return "/api/prompts/" + result.raise_for_status().json()["id"]


def test_local_configuration_drift(
    client: TestClient, deployment: dict, monkeypatch: pytest.MonkeyPatch, session: Session,
) -> None:
    """用客户端、受控服务、环境替身与会话验证本地模型配置漂移和安全回退，返回空，失败抛 AssertionError。"""
    monkeypatch.setenv("ADVISOR_MODE", "local")
    baseline = session.get(Release, "shop-a").prompt_id
    path = candidate(client, "local-brief")
    proof = client.post(path + "/test").raise_for_status().json()["evaluation"]
    assert proof["binding"]["source"] == "offline" and proof["cases"][0]["identity"]["model_source"] == "offline"
    monkeypatch.setenv("ATLAS_LLM_MODE", "cli")
    monkeypatch.setenv("ATLAS_LLM_MODEL", "first-model")
    assert client.post(path + "/activate").status_code == 409
    assert client.get("/api/prompts").json()["items"][0]["status"] == "failed"

    def complete(body: dict) -> dict:
        """按模型请求字典返回测试表达选择结果，输入不符抛 AssertionError。"""
        assert body["response_format"]["type"] == "json_schema"
        return {"source": "cli", "model": "first-model",
                "choices": [{"message": {"content": json.dumps({"style": "brief"})}}]}

    monkeypatch.setattr(llm, "complete", complete)
    assert client.post(path + "/test").json()["status"] == "tested"
    monkeypatch.setenv("ATLAS_LLM_MODEL", "second-model")
    assert client.post(path + "/activate").status_code == 409
    monkeypatch.setenv("ATLAS_LLM_MODEL", "first-model")
    assert client.post(path + "/test").json()["status"] == "tested"
    assert client.post(path + "/activate").json()["status"] == "active"
    monkeypatch.setenv("ADVISOR_MODE", "connected")
    assert client.post(f"/api/prompts/{baseline}/activate").status_code == 409
    monkeypatch.setenv("ADVISOR_MODE", "local")
    assert client.post(f"/api/prompts/{baseline}/activate").json()["status"] == "active"
    assert deployment["calls"] == 0


@pytest.mark.parametrize("key,value", [
    ("mode", "offline"), ("mode", "unknown"), ("source", "offline"), ("policy", None), ("provider", None),
])
def test_gateway_proof_required(client: TestClient, deployment: dict, key: str, value: object) -> None:
    """以客户端、受控服务、故障字段字符串及测试值核对网络来源，返回空，错误放行抛 AssertionError。"""
    deployment[key] = value
    path = candidate(client)
    failed = client.post(path + "/test").raise_for_status().json()
    assert failed["status"] == "failed" and not failed["evaluation"]["passed"]
    assert "网关" in failed["evaluation"]["reason"]
    assert client.post(path + "/activate").status_code == 409


@pytest.mark.parametrize("change", [{"policy": 4}, {"model": "v2-model"}, {"version": 5}, {"source": "cli"}])
def test_gateway_evidence_stale(client: TestClient, deployment: dict, change: dict, session: Session) -> None:
    """用客户端、受控服务、变更字典和会话验证上游切换使旧回证失效，返回空，失败抛 AssertionError。"""
    path = candidate(client)
    proof = client.post(path + "/test").raise_for_status().json()["evaluation"]
    assert proof["passed"] and proof["cases"][0]["identity"]["gateway_policy_version"] == 3
    deployment.update(change)
    assert client.post(path + "/activate").status_code == 409
    assert session.get(Release, "shop-a").revision == 1
    assert client.post(path + "/test").json()["status"] == "tested"
    assert client.post(path + "/activate").json()["status"] == "active"
    active = session.scalar(select(Prompt).where(Prompt.status == "active"))
    me = Actor("visitor-a", "visitor", "shop-a", "验收访客")
    turn = Turn(channel="text", message=QUESTION, product_id="TRAVEL-01")
    source = [{"text": FACT}]
    assert consult.render(me, turn, active, source)[0] == FACT
    deployment["policy"] += 1
    with pytest.raises(HTTPException) as error:
        consult.render(me, turn, active, source)
    assert error.value.status_code == 503
    deployment["mode"] = "offline"
    with pytest.raises(HTTPException) as error:
        consult.render(me, turn, active, source)
    assert error.value.status_code == 503


def test_tuning_environment_revision_and_rollback(client: TestClient, deployment: dict) -> None:
    """按客户端和受控服务验证 P11 缺少正式声明、未发布及版本漂移时的拦截，返回空，失败抛 AssertionError。"""
    path = candidate(client, "p11")
    for environment in (None, "development", "test", "unverified"):
        deployment["environment"] = environment
        assert client.post(path + "/test").json()["status"] == "failed"
    deployment.update(environment="production", deployed=False)
    assert client.post(path + "/test").json()["status"] == "failed"
    deployment["deployed"] = True
    assert client.post(path + "/test").json()["status"] == "tested"
    deployment["revision"] += 1
    assert client.post(path + "/activate").status_code == 409
    assert client.post(path + "/test").json()["status"] == "tested"
    assert client.post(path + "/activate").json()["status"] == "active"
    second = candidate(client)
    assert client.post(second + "/test").json()["status"] == "tested"
    assert client.post(second + "/activate").json()["status"] == "active"
    deployment["revision"] += 1
    assert client.post(path + "/activate").status_code == 409
    versions = client.get("/api/prompts").json()["items"]
    assert [item["status"] for item in versions[:2]] == ["active", "retired"]
