"""用确定性合成信号检查检索对照、语音传输与弱网恢复，不访问付费服务。"""

import asyncio
import json
import struct

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain import seed
from app.retrieval import Hybrid, split_articles
from app.rtc import validate_offer
from app.voice import (
    FRAME,
    Network,
    Playout,
    parity,
    simulate,
    synthesize,
    transcribe,
    wav,
)


@pytest.fixture(autouse=True)
def catalog(session: Session) -> None:
    """用临时 Session 写入本店合成知识，无返回，数据库异常向上传递。"""
    seed(session, "shop-a")
    session.commit()


def test_index(client: TestClient, visitor_client: TestClient) -> None:
    """用管理员及访客客户端校验真实量化、索引层次、切块和实验权限，返回 None，失败抛断言。"""
    assert visitor_client.post("/api/experiments/retrieval").status_code == 403
    data = client.post("/api/experiments/retrieval").raise_for_status().json()
    result = {item["name"]: item for item in data["items"]}
    quantized = result["HNSW_INT8"]
    base = result["HNSW_RERANK"]
    assert quantized["vector_bytes"] * 4 == base["vector_bytes"]
    assert quantized["index_bytes"] < base["index_bytes"] and quantized["recall_at_2"] == 1
    assert quantized["details"][-1]["actual"] == [] and data["repeats"] == 3
    rows = [{"id": str(i), "question": f"SKU-RIVER-{i} 如何兑换", "text": f"请凭 SKU-RIVER-{i} 兑换码激活。"}
            for i in range(48)]
    graph = Hybrid(rows, 64, True)
    assert len(graph.graph.layers) > 1 and graph.vectors[0].typecode == "b"
    assert graph.search("SKU-RIVER-37 如何兑换")[0]["id"] == "37"
    chunks = split_articles([{"id": "x", "text": "首次使用。\n第二段。"}, {"id": "y", "text": "注意事项。"}])
    assert [(item["id"], item["part"]) for item in chunks] == [("x", 0), ("x", 1), ("y", 0)]
    print("检索报告", json.dumps(data, ensure_ascii=False))


def test_metrics(client: TestClient, visitor_client: TestClient) -> None:
    """通过管理与访客端验证冷暖索引、预算与客户端时间分层统计，无返回，失败抛断言。"""
    assert client.get("/api/metrics").json()["budget_95"] is None
    for i in range(3):
        turn = visitor_client.post("/api/chat", json={
            "message": "有几份手册", "channel": "voice", "request_id": f"voice-{i}"
        }).raise_for_status().json()
    data = client.get("/api/metrics").json()
    assert data["index_hits"] >= 2 and data["prefix_hits"] >= 2 and data["budget_covered"] == 3
    assert data["provider_observations"] == 0 and data["latency_ms"]["first_audio_ms"]["p95"] is None
    url = f"/api/messages/{turn['id']}/timing"
    timings = {"first_text_ms": 20.1, "complete_ms": 30.4, "first_audio_ms": 98.4}
    assert client.post(url, json=timings).status_code == 404
    assert visitor_client.post(url, json=timings).status_code == 200
    assert visitor_client.post(url, json={**timings, "complete_ms": 39.}).status_code == 409
    assert visitor_client.post(url, json={**timings, "complete_ms": 1.}).status_code == 422
    assert client.get("/api/metrics").json()["latency_ms"]["first_audio_ms"]["p95"] == 98.4


@pytest.mark.parametrize("burst", [False, True])
def test_loss(client: TestClient, burst: bool) -> None:
    """按客户端及布尔丢包分布比较同一序列下的恢复前后帧，返回 None，失败抛断言。"""
    before, after = [client.post("/api/experiments/network", json={
        "seed": 42, "loss": .5, "burst": burst, "fec": value
    }).raise_for_status().json() for value in (False, True)]
    assert before["lost"] == after["lost"] > 0
    assert before["missing"] >= after["missing"] and before["recovered"] == 0
    assert after["intelligibility"] is None and after["stall_ms"] == 20 * after["missing"]
    assert after["recovered"] == (0 if burst else after["lost"] - after["missing"])
    assert after["integrity"] == (after["frames"] - after["missing"]) / after["frames"]
    print("弱网报告", before, after)


def test_reconstruction() -> None:
    """无参数，以按字节比对证明单包纠错和连续丢失降级，返回 None，失败抛断言。"""
    frames = [bytes([v]) * FRAME for v in (4, 5, 6, 7)]
    receiver = Playout(True, True)
    for i in (3, 0, 2):
        receiver.push(i, frames[i], 40 + i * 20)
    receiver.push(0, parity(frames), 108, True)
    receiver.push(2, bytes(FRAME), 129)
    pcm, stats = receiver.drain(4)
    assert pcm == b"".join(frames) and stats["recovered"] == 1
    assert simulate(Network(loss=1., frames=20))["missing"] == 20
    assert simulate(Network(loss=0., frames=20, jitter_ms=0))["missing"] == 0
    with pytest.raises(ValueError):
        receiver.push(0, b"short", 11)


def test_audio_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """通过环境替换器验证 ASR/TTS 请求、格式、超时和低置信度分支，无返回，失败抛断言。"""
    pcm = bytes(FRAME * 12)
    monkeypatch.delenv("ADVISOR_SPEECH_BASE_URL", raising=False)
    with pytest.raises(HTTPException):
        transcribe(pcm)
    monkeypatch.setenv("ADVISOR_SPEECH_BASE_URL", "http://127.0.0.1:10001/v1")
    confidence = .9

    def respond(self: httpx.Client, url: str, **kwargs) -> httpx.Response:
        """检查 HTTP 客户端、语音路径和参数，返回合成 WAV 或转写字典，请求错误抛断言。"""
        assert self.timeout.read == 12 and not self.follow_redirects
        if url.endswith("/transcriptions"):
            assert kwargs["files"]["file"][1] == wav(pcm)
            return httpx.Response(200, json={"text": "有几份指南？", "confidence": confidence})
        assert url.endswith("/speech") and kwargs["json"]["response_format"] == "wav"
        assert kwargs["json"]["input"] == "请查看已审说明。"
        return httpx.Response(200, content=wav(pcm))

    monkeypatch.setattr(httpx.Client, "post", respond)
    assert transcribe(pcm) == "有几份指南？" and synthesize("请查看已审说明。") == wav(pcm)
    confidence = .3
    with pytest.raises(HTTPException):
        transcribe(pcm)
    with pytest.raises(HTTPException):
        synthesize("旧价 USD 1980")


def test_rtc_disabled(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """用管理端及环境替换器验证默认不接收音频并拒绝网段外候选，无返回，失败抛断言。"""
    monkeypatch.delenv("ADVISOR_RTC", raising=False)
    sdp = "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\na=candidate:x 1 UDP 22 192.0.2.1 19999 typ host"
    assert client.post("/api/voice/offer", json={
        "type": "offer", "sdp": sdp, "consent": "synthetic", "request_id": "offer"
    }).status_code == 503
    monkeypatch.setenv("ADVISOR_RTC_NET", "127.0.0.0/8")
    with pytest.raises(HTTPException):
        validate_offer(sdp)


@pytest.mark.asyncio
async def test_rtc_loop(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """以 TestClient、MonkeyPatch 和本机 aiortc 对等端传合成 PCM，替换外部语音边界，返回 None，超时或断言失败向上传递。"""
    rtc = pytest.importorskip("aiortc", reason="共享测试环境未预装可选 WebRTC 依赖")
    monkeypatch.setenv("ADVISOR_RTC", "1")
    monkeypatch.setenv("ADVISOR_SPEECH_BASE_URL", "http://127.0.0.1:10001/v1")
    # 双方限制在回环地址，避免任何公网 STUN、TURN 或媒体传输。
    def loopback(*args, **kwargs) -> list[str]:
        """忽略地址族选择参数，只返回回环地址字符串列表，无异常。"""
        return ["127.0.0.1"]

    def asr(pcm: bytes) -> str:
        """核验传入的合成 PCM 完整性，返回固定测试转写字符串，错误抛断言。"""
        assert pcm == b"".join(frames)
        return "请问有几份指南？"

    def tts(text: str) -> bytes:
        """核验检索得到的已审文字，返回合成测试 WAV 字节，错误抛断言。"""
        assert "两份" in text
        return wav(b"".join(frames))

    monkeypatch.setattr("aioice.ice.get_host_addresses", loopback)
    monkeypatch.setattr("app.rtc.transcribe", asr)
    monkeypatch.setattr("app.rtc.synthesize", tts)
    frames = [bytes([i + 1]) * FRAME for i in range(12)]
    pc = rtc.RTCPeerConnection(configuration=rtc.RTCConfiguration(iceServers=[]))
    channel = pc.createDataChannel("advisor-pcm-v1")
    ready = asyncio.Event()
    complete = asyncio.Event()
    answer = {}
    audio = bytearray()
    channel.on("open", ready.set)

    @channel.on("message")
    def collect(data: str | bytes) -> None:
        """按控制 JSON 字符串和音频块字节分别收集结果，无返回，协议错误抛断言。"""
        if isinstance(data, bytes):
            audio.extend(data)
            return
        event = json.loads(data)
        if event["type"] == "text":
            answer.update(event)
        else:
            complete.set()

    try:
        await pc.setLocalDescription(await pc.createOffer())
        result = await asyncio.to_thread(client.post, "/api/voice/offer", json={
            "type": "offer", "sdp": pc.localDescription.sdp, "consent": "synthetic", "request_id": "rtc"
        })
        assert result.status_code == 200, result.text
        await pc.setRemoteDescription(rtc.RTCSessionDescription(sdp=result.json()["sdp"], type="answer"))
        await asyncio.wait_for(ready.wait(), 6)
        start = asyncio.get_running_loop().time()
        for seq, chunk in enumerate(frames):
            if seq != 1:
                channel.send(struct.pack("!BH", 0, seq) + chunk)
            if seq % 4 == 3:
                channel.send(struct.pack("!BH", 1, seq - 3) + parity(frames[seq-3:seq+1]))
            await asyncio.sleep(max(0, start + (seq + 1) * .02 - asyncio.get_running_loop().time()))
        channel.send(json.dumps({"frames": len(frames)}))
        await asyncio.wait_for(complete.wait(), 8)
        assert answer["network"]["recovered"] == 1 and answer["turn"]["channel"] == "voice"
        assert "两份" in answer["turn"]["answer"] and bytes(audio) == wav(b"".join(frames))
        assert "event: done" in client.get("/api/chat/rtc/events").text
    finally:
        await pc.close()


def test_tiered(client: TestClient) -> None:
    """用管理客户端核验超长问题保留在分母，且估计不冒充供应商命中，返回 None，失败抛断言。"""
    report = client.post("/api/experiments/prompt").raise_for_status().json()
    assert report["samples"] == 15 and report["mean"]["tiered_fit"] > report["mean"]["fixed_fit"]
    assert report["mean"]["merged"] < report["mean"]["split"]
    assert report["provider_cache_hit"] is None and report["budget_95"]
    print("提示对照", report["mean"])
    response = client.post("/api/chat", json={"message": "请结合商品说明" * 140 + "有几本指南", "channel": "voice",
                                              "request_id": "too-long"}).raise_for_status().json()
    assert response["model"] == "budget-extractive" and response["sources"]
    data = client.get("/api/metrics").json()
    assert data["budget_samples"] == 1 and data["budget_coverage"] == 0
