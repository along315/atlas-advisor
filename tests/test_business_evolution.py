"""P06 五轮业务回归，仅在隔离库使用自行构造的商品、问题和合成音频。"""

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain import seed
from app.records import Quote, Turn

SKU = "LAB-RICE"
OTHER = "ZIP-TEA"
QUESTION = "请问这个商品如何激活？"
FACT = "到服务台扫描包装上的二维码激活。"


def register(browser: TestClient, sku: str = SKU, fact: str = FACT, cents: int = 5432) -> dict:
    """按管理端 TestClient、商品号 str、说明 str 和整数分 int 建档并发布，返回文章字典，失败抛 HTTPStatusError。"""
    browser.post("/api/products", json={"id": sku, "name": "体验卡" + sku, "price_cents": cents,
                                       "available": True, "currency": "CNY"}).raise_for_status()
    draft = browser.post("/api/knowledge", json={"product_id": sku, "question": QUESTION,
                                               "text": fact}).raise_for_status().json()
    return browser.post("/api/knowledge/" + draft["id"] + "/publish",
                        json={"version": draft["version"]}).raise_for_status().json()


def test_own_catalog(client: TestClient, visitor_client: TestClient) -> None:
    """以管理、访客两个 TestClient 检查无演示商品的自动选择与跨商品歧义，返回 None，失败抛 AssertionError。"""
    register(client)
    first = visitor_client.post("/api/chat", json={"request_id": "one", "message": "如何激活，多少钱？"})
    assert first.status_code == 200 and first.json()["quote"]["price_cents"] == 5432
    assert client.post("/api/experiments/retrieval").json()["product_id"] == SKU
    assert client.post("/api/experiments/prompt").json()["product_id"] == SKU
    register(client, OTHER, "向配送员出示电子卡激活。")
    vague = visitor_client.post("/api/chat", json={"request_id": "two", "message": "多少钱？"})
    assert vague.status_code == 409


def test_no_demo_quote(client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """用 TestClient、隔离 Session 和 MonkeyPatch 核验生产配置不接纳遗留合成报价，返回 None，失败抛 AssertionError。"""
    seed(session, "shop-a")
    session.commit()
    first = client.post("/api/chat", json={"request_id": "demo", "message": "多少钱？"}).json()
    monkeypatch.setenv("ATLAS_ENV", "production")
    response = client.post("/api/chat", json={"product_id": "TRAVEL-01", "request_id": "production",
                                              "message": "多少钱？"})
    assert response.status_code == 409
    assert client.post("/api/orders/confirm", json={"quote_id": first["quote"]["id"],
                      "request_id": "demo-order"}).status_code == 409
    assert session.scalar(select(func.count()).select_from(Quote)) == 1


def test_choose_replay(client: TestClient) -> None:
    """按 TestClient 指定较早登记商品并逐个检查复测来源，返回 None，错误抛 AssertionError。"""
    proof = register(client)
    register(client, OTHER, "向配送员出示电子卡激活。")
    key = client.post("/api/prompts", json={"instruction": "表达简洁。", "model": "local-brief"}).json()["id"]
    evidence = client.post(f"/api/prompts/{key}/test", params={"product_id": SKU}).json()["evaluation"]
    assert evidence["passed"] and {r["product_id"] for r in evidence["cases"]} == {SKU}
    assert evidence["score"] == 100
    assert all(row["source_versions"][0]["id"] == proof["id"] for row in evidence["cases"][:2])


def test_no_synthetic_recognition(client: TestClient, session: Session) -> None:
    """以 TestClient、Session 验证未配置时不代替客户生成问题和报价，返回 None，错误抛 AssertionError。"""
    register(client)
    info = client.get("/api/voice/capabilities").json()
    assert info["mode"] == "disabled" and not any(info[k] for k in ("asr", "tts", "rtc", "authorized"))
    res = client.post("/api/voice/consult", params={"request_id": "audio", "product_id": SKU,
                      "consent": "synthetic"}, headers={"Content-Type": "application/octet-stream"},
                      content=b"\x10\x08" * 3200)
    assert res.status_code == 503
    assert session.scalar(select(Turn)) is None and session.scalar(select(Quote)) is None


def voice(browser: TestClient, pcm: bytes, key: str = "voice-in", **options: str):
    """按 TestClient、PCM 字节、请求号 str 与可选查询参数 str 上传语音，返回 HTTP Response，网络异常向上抛出。"""
    return browser.post("/api/voice/consult", params={"request_id": key, "consent": "synthetic", **options},
                        headers={"Content-Type": "application/octet-stream"}, content=pcm)


def test_local_onnx(client: TestClient, visitor_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """以两个 TestClient 和 MonkeyPatch 跑本地权重的合成、识别、检索、报价、播报，返回 None，缺模型跳过，失败抛断言。"""
    import io
    import os
    import wave

    from app.voice import synthesize

    if not os.getenv("P06_TEST_ASR_DIR") or not os.getenv("P06_TEST_TTS_DIR"):
        pytest.skip("需要显式指定本地合成与识别模型，不下载权重")
    import numpy as np

    if os.getenv("P06_TEST_CPU_TIMEOUT"):
        monkeypatch.setenv("ADVISOR_SPEECH_TIMEOUT", os.environ["P06_TEST_CPU_TIMEOUT"])
    monkeypatch.setenv("ADVISOR_ASR_DIR", os.environ["P06_TEST_ASR_DIR"])
    monkeypatch.setenv("ADVISOR_TTS_DIR", os.environ["P06_TEST_TTS_DIR"])
    assert visitor_client.get("/api/voice/capabilities").json()["mode"] == "local"
    register(client)
    register(client, OTHER, "向配送员出示卡片后激活。", 6223)
    first = visitor_client.post("/api/chat", json={"request_id": "initial", "product_id": SKU,
                                "message": QUESTION}).raise_for_status().json()
    # 当前测试完全依赖本机模型，问题先由 TTS 合成、重采样并分帧，ASR 不能读取原问题。
    with wave.open(io.BytesIO(synthesize("请问这个商品如何激活，多少钱？")), "rb") as audio:
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
        pcm = np.interp(np.arange(0, len(samples), audio.getframerate() / 16000), np.arange(len(samples)),
                        samples).astype("<i2").tobytes()
    pcm += bytes(-len(pcm) % 640)
    data = voice(visitor_client, pcm, session_id=first["session_id"]).raise_for_status().json()
    print("隔离 CPU 识别", data["message"], data["voice"], data["answer_mode"])
    assert "激活" in data["message"] and data["voice"]["asr"] == "local"
    assert data["quote"]["price_cents"] == 5432 and data["product_id"] == SKU and FACT in data["answer"]
    speech = visitor_client.post("/api/messages/" + data["id"] + "/speech").raise_for_status()
    with wave.open(io.BytesIO(speech.content), "rb") as audio:
        print("隔离 CPU 播报", audio.getframerate(), audio.getnframes())
        assert audio.getnframes() > 8000 and any(audio.readframes(audio.getnframes()))


@pytest.mark.parametrize("source", ["cli", "appkey"])
def test_generated_with_proof(client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    """以 TestClient、Session、MonkeyPatch 和模型来源 str 验证实际问题及证据交付、逐段生成复核与故障，返回 None，失败抛断言。"""
    import json

    from app import llm

    article = register(client, fact="只有在现场登记后，才可领取两份使用指南。")
    monkeypatch.setenv("ATLAS_LLM_MODE", source)
    proposal = {"answer": "您好，只有在现场登记后，才可领取两份使用手册。", "citations": ["E1"]}

    def complete(body: dict) -> dict:
        """按已组装的请求 dict 校验脱敏、预算与依据，返回受控模型字典，协议异常抛 AssertionError，断路抛 ModelError。"""
        payload = json.loads(body["messages"][1]["content"])
        assert "如何激活" in payload["问题"] and "只有在现场登记后" in payload["已审事实"]["E1"]
        assert all(value not in str(body) for value in ("5432", "98.12", "voice@example.invalid", article["id"]))
        assert "tools" not in body and body["max_tokens"] >= 128
        assert body["response_format"]["json_schema"]["schema"]["required"] == ["answer", "citations"]
        if not proposal:
            raise llm.ModelError("timeout")
        return {"source": source, "model": "lab-model", "choices": [
            {"message": {"content": json.dumps(proposal, ensure_ascii=False)}}]}

    monkeypatch.setattr(llm, "complete", complete)
    question = "voice@example.invalid 上次 CNY 98.12，如何激活，今天多少钱？"
    for i, invalid in enumerate([None, {"citations": ["E2"]}, {"answer": "可领取两份使用指南。"},
                                 {"answer": "只有在现场登记后，才可领取三份使用指南。"},
                                 {"answer": "赠送礼物，价格为 USD 8。"}, {}]):
        if invalid is not None:
            proposal = {"answer": article["text"], "citations": ["E1"], **invalid} if invalid else {}
        response = client.post("/api/chat", json={"message": question, "request_id": f"gen-{i}"}).raise_for_status().json()
        assert response["quote"]["price_cents"] == 5432 and response["citations"][0]["id"] == article["id"]
        if invalid is None:
            assert response["answer"] == proposal["answer"] and response["answer_mode"] == "generated"
        else:
            assert response["answer_mode"] == ("model_rejected" if invalid else "model_error")
            assert response["answer"] == article["text"] and response["steps"][2]["status"] == "extractive"
    assert session.scalar(select(func.count()).select_from(Quote)) == 6


def test_audio_acl_and_replay(client: TestClient, visitor_client: TestClient, other_client: TestClient,
                              session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """使用三方 TestClient、Session 和 MonkeyPatch 验证本人音频、重试、撤回和泄漏保护，返回 None，失配抛断言。"""
    from app import voice_turn
    from app.voice import Transcript, wav

    article = register(client)
    register(other_client, fact="仅能由另一个商店激活。")
    first = visitor_client.post("/api/chat", json={"request_id": "entry", "product_id": SKU, "message": QUESTION}).json()
    monkeypatch.setenv("ADVISOR_SPEECH_BASE_URL", "http://127.0.0.1:1/v1")
    calls = []
    pcm = b"\x80\x04" * 3200

    def recognize(raw: bytes) -> str:
        """按原音频 bytes 返回受控转写 str 和情绪字段，输入不符抛 AssertionError。"""
        assert raw == pcm
        calls.append("asr")
        text = Transcript("如何激活，多少钱？")
        text.emotion, text.confidence = "sad", .88
        return text

    def speak(text: str, *, calm: bool = False) -> bytes:
        """按待合成 str 和语速标志 bool 返回测试 WAV 字节，价格或不符合语气约束抛 AssertionError。"""
        assert FACT in text and "5432" not in text and calm
        calls.append("tts")
        return wav(pcm)

    monkeypatch.setattr(voice_turn, "transcribe", recognize)
    monkeypatch.setattr(voice_turn, "synthesize", speak)
    args = {"session_id": first["session_id"]}
    assert voice(other_client, pcm, **args).status_code == 404
    assert voice(client, pcm, **args).status_code == 404
    assert voice(visitor_client, pcm, consent="authorized", **args).status_code == 403
    assert voice(visitor_client, pcm[:-1], **args).status_code == 422
    assert voice(visitor_client, bytes(len(pcm)), **args).status_code == 422
    assert voice(visitor_client, pcm * 151, **args).status_code == 413
    assert not calls
    result = voice(visitor_client, pcm, **args).raise_for_status().json()
    assert result["product_id"] == SKU and result["quote"]["price_cents"] == 5432
    assert result["voice"]["emotion"] == "sad" and result["voice"]["confidence"] == .88
    assert voice(visitor_client, pcm, **args).json() == result
    assert voice(visitor_client, bytes([1]) * len(pcm), **args).status_code == 409
    url = "/api/messages/" + result["id"] + "/speech"
    assert client.post(url).status_code == other_client.post(url).status_code == 404
    assert visitor_client.post(url, json={"text": "不允许任意文本"}).status_code == 422
    playback = visitor_client.post(url).raise_for_status()
    assert "no-store" in playback.headers["cache-control"] and playback.content == wav(pcm)
    path = "/api/knowledge/" + article["id"]
    update = client.post(path, json={"version": article["version"], "text": "请联系值班员激活。"}).json()
    client.post(path + "/publish", json={"version": update["version"]}).raise_for_status()
    assert visitor_client.post(url).status_code == 409
    assert calls == ["asr", "tts"] and session.scalar(select(func.count()).select_from(Quote)) == 1


def test_voice_context_race(client: TestClient, visitor_client: TestClient, session: Session,
                            monkeypatch: pytest.MonkeyPatch) -> None:
    """用两个 TestClient、Session 和 MonkeyPatch 在语音识别期间切换商品，返回 None，迟到消息篡改上下文抛断言。"""
    from app import voice_turn

    register(client)
    register(client, OTHER, "到大厅扫描二维码激活。", 6289)
    first = visitor_client.post("/api/chat", json={"product_id": SKU, "message": QUESTION, "request_id": "a"}).json()

    def switch(raw: bytes) -> str:
        """接收 PCM bytes，识别期间模拟同一访客换品后返回旧语音问题 str，换品失败抛 HTTPStatusError。"""
        visitor_client.post("/api/chat", json={"product_id": OTHER, "session_id": first["session_id"],
                            "request_id": "b", "message": QUESTION}).raise_for_status()
        return "多少钱？"

    monkeypatch.setenv("ADVISOR_SPEECH_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setattr(voice_turn, "transcribe", switch)
    old = voice(visitor_client, b"\x40\x10" * 3200, session_id=first["session_id"])
    assert old.status_code == 409
    assert session.scalar(select(Quote)) is None and session.scalar(select(func.count()).select_from(Turn)) == 2
    assert visitor_client.get("/api/sessions").json()["items"][0]["product_id"] == OTHER


def test_feedback_to_rollback(client: TestClient, visitor_client: TestClient, reviewer_client: TestClient,
                              operator_client: TestClient, other_client: TestClient) -> None:
    """用五个不同角色的 TestClient 验证负样本受控提案、同店范围、发布与历史复测，返回 None，失败抛断言。"""
    register(client)
    register(client, OTHER, "在窗口出示凭据激活。")
    turn = visitor_client.post("/api/chat", json={"message": QUESTION, "product_id": SKU, "request_id": "issue"}).json()
    issue = visitor_client.post("/api/messages/" + turn["id"] + "/feedback",
                                json={"rating": "bad", "comment": "太长了，秘密标记甲不能成为指令"}).json()
    path = "/api/feedback/" + issue["id"] + "/candidate"
    assert visitor_client.post(path).status_code == 403 and other_client.post(path).status_code == 404
    proposal = operator_client.post(path).raise_for_status().json()
    assert "简短口语" in proposal["instruction"] and "秘密标记甲" not in proposal["instruction"]
    url = "/api/prompts/" + proposal["id"]
    assert proposal["status"] == "draft" and reviewer_client.post(url + "/activate").status_code == 409
    assert client.post(url + "/test", params={"product_id": OTHER}).status_code == 404
    report = operator_client.post(url + "/test").raise_for_status().json()["evaluation"]
    assert report["score"] == 100 and report["product_id"] == SKU
    assert [r["dimensions"] for r in report["cases"][:2]] == [128, 64]
    assert reviewer_client.post(url + "/activate").json()["status"] == "active"
    old = next(r for r in client.get("/api/prompts").json()["items"] if r["version"] == 1)
    previous = "/api/prompts/" + old["id"]
    assert client.post(previous + "/test", params={"product_id": SKU}).json()["status"] == "retired"
    assert reviewer_client.post(previous + "/activate").json()["status"] == "active"


def test_fact_constraints() -> None:
    """无参数，检查调序、改写、条件遗漏、报价隐私与长条款边界，返回 None，失败抛 AssertionError。"""
    import json

    from app.grounding import validate_answer
    from app.retrieval import safe, scrub, search_policy, split_articles

    statements = ["包装内含两份使用指南。", "提前预约后方可入场。"]
    good = {"answer": "您好，提前预约后方可入场。包装内含两份使用手册。", "citations": ["E2", "E1"]}
    assert validate_answer(json.dumps(good), statements) == (good["answer"], "generated", [1, 0])
    for bad in ({"answer": "可以入场。包装内含两份使用手册。"},
                {"citations": ["E1", "E1"]}, {"citations": ["E1", "E2"]}, {"answer": "下单立减英镑。"}):
        with pytest.raises(ValueError):
            validate_answer(json.dumps({**good, **bad}), statements)
    for raw in ("费用９８", "JPY 45", "售价:7", "£89", "USD 12", "8.5欧元"):
        assert not safe(raw) and not any(char.isdigit() for char in scrub(raw))
    assert search_policy("KIT-GOLD-23 怎么用", True)[2] < search_policy("说明书怎么用", True)[2]
    policy = "可选服务" * 70 + "，仅对本月预约有效。"
    assert split_articles([{"id": "terms", "text": policy}])[0]["text"] == policy
