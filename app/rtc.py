"""单轮 WebRTC 数据通道。只接收主动授权的合成音频，传输超时和识别失败均保留文字入口。"""

import asyncio
import ipaddress
import json
import os
import struct
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .core import Actor, SessionLocal, resolve_actor
from .records import Conversation, Product, uid, visible
from .voice import BLOCK, FRAME, MAX_FRAMES, STEP, Playout, synthesize, transcribe
from .workbench import DB, User

router = APIRouter()
connections: dict[str, Any] = {}


class Offer(BaseModel):
    """一次合成语音咨询的信令信息，不接受身份、任意服务器地址或客户端答复。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    sdp: str = Field(min_length=16, max_length=32768)
    type: Literal["offer"]
    consent: Literal["synthetic"]
    request_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    session_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    product_id: str = Field(default="TRAVEL-01", pattern=r"^[A-Za-z0-9_.:-]{1,128}$")


def validate_offer(sdp: str) -> None:
    """按环境白名单检查 str 会话描述，只准单一数据通道及受信 UDP 候选，无返回，不符合抛 HTTPException。"""
    try:
        network = ipaddress.ip_network(os.getenv("ADVISOR_RTC_NET", "127.0.0.0/8"))
        lines = sdp.splitlines()
        media = [line for line in lines if line.startswith("m=")]
        candidates = [line.split() for line in lines if line.startswith("a=candidate:")]
        if len(media) != 1 or not media[0].startswith("m=application ") or not 1 <= len(candidates) <= 8:
            raise ValueError
        for parts in candidates:
            if (len(parts) < 8 or parts[2].lower() != "udp" or parts[7] != "host" or
                    ipaddress.ip_address(parts[4]) not in network or not 1024 <= int(parts[5]) <= 65535):
                raise ValueError
    except ValueError as exc:
        raise HTTPException(422, "仅允许受信实验网段的数据通道，请切换文字") from exc


def handle_pcm(raw: bytes, count: int, body: Offer, request: Request, me: Actor) -> dict:
    """按合成 PCM、帧数、信令、原请求和身份完成识别与同一咨询链，返回答复，断权或不可靠识别抛 HTTPException。"""
    from .domain import Chat, chat

    if len(raw) != count * FRAME:
        raise HTTPException(422, "音频不完整")
    with SessionLocal() as session:
        if resolve_actor(request, session) != me:
            raise HTTPException(403, "身份已变化")
    text = transcribe(raw)
    with SessionLocal() as session:
        if resolve_actor(request, session) != me:
            raise HTTPException(403, "身份已变化")
        return chat(Chat(message=text, product_id=body.product_id, session_id=body.session_id,
                         channel="voice", request_id=body.request_id), session, me)


async def close_after(key: str) -> None:
    """根据 str 连接号在限时后释放 RTC 资源，无返回，连接关闭异常交由事件循环记录。"""
    try:
        await asyncio.sleep(60)
    finally:
        if key in connections:
            connection, _ = connections.pop(key)
            await connection.close()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """接收 FastAPI 应用，返回产出 None 的异步上下文，在退出时等待所有数据通道回收，关闭错误不影响其他通道。"""
    try:
        yield
    finally:
        active = list(connections.values())
        connections.clear()
        for _, task in active:
            task.cancel()
        await asyncio.gather(*(pc.close() for pc, _ in active), return_exceptions=True)
        await asyncio.gather(*(task for _, task in active), return_exceptions=True)


@router.post("/voice/offer")
async def offer(body: Offer, request: Request, session: DB, me: User) -> dict:
    """用 SDP 请求、HTTP 上下文、数据库和身份协商限时 WebRTC，返回应答字典，未授权、不可用或信令错误抛 HTTPException。"""
    if os.getenv("ADVISOR_RTC") != "1" or not os.getenv("ADVISOR_SPEECH_BASE_URL"):
        raise HTTPException(503, "实时语音尚未启用，请继续使用文字")
    try:
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
    except ImportError as exc:
        raise HTTPException(503, "未安装 WebRTC 运行依赖，请使用文字") from exc
    validate_offer(body.sdp)
    visible(session, me, Product, body.product_id)
    if body.session_id:
        visible(session, me, Conversation, body.session_id, Conversation.owner == me.user_id,
                Conversation.deleted.is_(False))
    session.commit()
    if len(connections) >= 12:
        raise HTTPException(429, "语音连接已满，请切换文字")
    pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=[]))
    key = uid()
    connections[key] = (pc, asyncio.create_task(close_after(key)))
    bound = False

    @pc.on("connectionstatechange")
    async def state() -> None:
        """无参数，回收失败或断开的对等连接，无返回，关闭异常交由事件循环。"""
        if pc.connectionState in {"failed", "closed"} and key in connections:
            _, timer = connections.pop(key)
            if timer is not asyncio.current_task():
                timer.cancel()
            if pc.connectionState != "closed":
                await pc.close()

    @pc.on("datachannel")
    def attach(channel: Any) -> None:
        """接收单个 RTCDataChannel 并绑定帧解析器，无返回，异常由连接状态处理。"""
        nonlocal bound
        if bound or channel.label != "advisor-pcm-v1":
            channel.close()
            return
        bound = True
        receiver = Playout(True, True, 0)
        origin = None
        ended = False

        @channel.on("message")
        async def receive(message: bytes | str) -> None:
            """接收二进制音频帧或结束 JSON 字符串，发送受检文字和分块 WAV，无返回，错误转文字降级。"""
            nonlocal ended, origin
            if ended or channel.readyState != "open":
                return
            try:
                if isinstance(message, bytes):
                    if len(message) != FRAME + 3:
                        raise ValueError
                    kind, seq = struct.unpack("!BH", message[:3])
                    if kind not in {0, 1}:
                        raise ValueError
                    # 首帧之前可能等待用户开麦，播放时钟不能取信令完成时间。
                    arrival = perf_counter() * 1000
                    if origin is None:
                        origin = arrival - (seq + (BLOCK - 1 if kind else 0)) * STEP
                    receiver.push(seq, message[3:], arrival - origin, bool(kind))
                    return
                ended = True
                if len(message) > 128:
                    raise ValueError
                count = json.loads(message)["frames"]
                if type(count) is not int or not 10 <= count <= MAX_FRAMES:
                    raise ValueError
                pcm, stats = receiver.drain(count)
                if stats["integrity"] < .75:
                    raise ValueError
                # 先下发受检文字和独立卡片。TTS 失败不重复提交本轮，断线可按原请求号恢复。
                result = await asyncio.to_thread(handle_pcm, pcm, count, body, request, me)
                if channel.readyState != "open":
                    return
                channel.send(json.dumps({"type": "text", "turn": result, "network": stats}, ensure_ascii=False))
                audio = await asyncio.to_thread(synthesize, result["answer"])
                for offset in range(0, len(audio), 16384):
                    while channel.readyState == "open" and channel.bufferedAmount > 262144:
                        await asyncio.sleep(.01)
                    if channel.readyState != "open":
                        return
                    channel.send(audio[offset:offset + 16384])
                channel.send(json.dumps({"type": "done"}))
            except (KeyError, TypeError, ValueError, HTTPException, OSError):
                ended = True
                if channel.readyState == "open":
                    channel.send(json.dumps({"type": "fallback", "request_id": body.request_id,
                                             "reason": "语音中断，请切换文字"}, ensure_ascii=False))

    try:
        async with asyncio.timeout(8):
            await pc.setRemoteDescription(RTCSessionDescription(sdp=body.sdp, type="offer"))
            await pc.setLocalDescription(await pc.createAnswer())
    except Exception as exc:
        if key in connections:
            _, timer = connections.pop(key)
            timer.cancel()
        await pc.close()
        raise HTTPException(422, "语音协商失败，请使用文字") from exc
    return {"id": key, "type": "answer", "sdp": pc.localDescription.sdp, "max_seconds": 60}
