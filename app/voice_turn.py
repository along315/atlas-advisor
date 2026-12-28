"""统一处理实时与上传语音，检查身份、会话版本和重放，使用原有聊天事务和可见性规则。"""

import asyncio
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from time import perf_counter
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from .catalog_scope import choose_product
from .core import Actor, SessionLocal, audit, resolve_actor
from .records import Conversation, Turn, visible
from .voice import FRAME, MAX_FRAMES, backend, capabilities, synthesize, transcribe
from .workbench import DB, User

router = APIRouter()
Consent = Literal["synthetic", "authorized"]
Ref = Annotated[str, Query(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]


@dataclass(frozen=True)
class Binding:
    """记录接收音频前确定的店内商品、会话修订和授权类别，禁止识别阶段改变业务身份。"""

    product: str
    session_id: str | None
    revision: int | None
    request_id: str
    consent: Consent
    explicit_product: str | None


def allow(consent: Consent) -> None:
    """验证音频来源字符串和部署授权开关，无返回，未授权抛 HTTPException。"""
    if consent != "synthetic" and (consent != "authorized" or os.getenv("ADVISOR_AUTHORIZED_VOICE") != "1"):
        raise HTTPException(403, "当前服务未开启授权音频接待")


def bind(session: Session, me: Actor, product: str | None, conversation: str | None,
         request_id: str, consent: Consent) -> Binding:
    """由 Session、Actor、可选商品和会话号 str、请求号 str、授权类别 str 返回 Binding，越权或配置错误抛 HTTPException。"""
    allow(consent)
    current = visible(session, me, Conversation, conversation, Conversation.owner == me.user_id,
                      Conversation.deleted.is_(False)) if conversation else None
    sku = choose_product(session, me, product, current)
    result = Binding(sku, conversation, current.revision if current else None, request_id, consent, product)
    # 等待上行音频和 ASR 期间不得占用认证事务。后续提交按修订号重新核验。
    session.commit()
    return result


def identity(request: Request, session: Session, me: Actor) -> None:
    """用原始 Request、独立 Session 和初始 Actor 复核当前登录，无返回，登录失效或角色变化抛 HTTPException。"""
    if resolve_actor(request, session) != me:
        raise HTTPException(403, "登录身份已变化")


def receive_pcm(raw: bytes, bound: Binding, request: Request, me: Actor, recognize: Callable[[bytes], str],
                transport: str) -> dict:
    """提交 PCM bytes、Binding、Request、Actor、转写函数与传输标签 str，返回聊天字典，重放冲突、越权或不可靠语音抛 HTTPException。"""
    from .domain import Chat, as_message, find_turn, run_chat

    allow(bound.consent)
    if len(raw) % FRAME or not 10 * FRAME <= len(raw) <= MAX_FRAMES * FRAME:
        raise HTTPException(422, "语音需按二十毫秒分帧，时长为零点二至三十秒")
    # 绑定原始输入与显式商品。重试既不需再次识别，也不依赖识别模型恰好两次返回相同标点。
    header = json.dumps(["pcm-v1", bound.request_id, bound.explicit_product, bound.session_id, bound.consent]).encode()
    digest = sha256(header + b"\0" + raw).hexdigest()
    with SessionLocal() as session:
        identity(request, session, me)
        previous = find_turn(session, me, bound.request_id)
        if previous:
            if previous.fingerprint != digest or previous.status in {"deleted", "cancelled"}:
                raise HTTPException(409, "语音请求标识冲突或已停止")
            if previous.status == "done":
                return as_message(session, me, previous)
            if previous.product_id != bound.product:
                raise HTTPException(409, "语音请求绑定的商品已经变化")
        if bound.session_id:
            convo = visible(session, me, Conversation, bound.session_id, Conversation.owner == me.user_id,
                            Conversation.deleted.is_(False))
            if convo.revision != bound.revision:
                raise HTTPException(409, "会话已更新，请重新录入语音")
    source = backend("asr")
    # 拒绝数字静音，避免低信息量输入触发识别模型的无依据补全。
    if not any(raw):
        raise HTTPException(422, "未检测到有效语音")
    start = perf_counter()
    text = recognize(raw)
    observations = {"transport": transport, "asr": source, "consent": bound.consent,
                    "duration_ms": len(raw) // FRAME * 20, "asr_ms": round(1000 * (perf_counter() - start), 3),
                    "emotion": getattr(text, "emotion", "unknown"), "confidence": getattr(text, "confidence", None)}
    with SessionLocal() as session:
        allow(bound.consent)
        identity(request, session, me)
        return run_chat(Chat(message=text, product_id=bound.product, session_id=bound.session_id,
                             channel="voice", request_id=bound.request_id), session, me,
                        {"digest": digest, "revision": bound.revision, "observations": observations})


def approved_text(key: str, request: Request, me: Actor) -> tuple[str, bool]:
    """按轮次号 str、登录 Request 和 Actor 返回本人当前有效正文与安抚开关，删除、撤回或跨用户抛 HTTPException。"""
    from .domain import as_message

    with SessionLocal() as session:
        identity(request, session, me)
        row = visible(session, me, Turn, key, Turn.owner == me.user_id, Turn.status == "done")
        turn = as_message(session, me, row)
        if row.result["answer"] != turn["answer"] or (row.result["sources"] and not turn["sources"]):
            raise HTTPException(409, "知识来源已改变，请重新咨询")
        return turn["answer"], row.metrics.get("tone") == "耐心安抚"


def speak_turn(key: str, request: Request, me: Actor, synth: Callable[..., bytes]) -> bytes:
    """按轮次号 str、Request、Actor 与合成函数返回 WAV 字节，权限或知识变化、合成故障抛 HTTPException。"""
    text, calm = approved_text(key, request, me)
    started = perf_counter()
    data = synth(text, calm=True) if calm else synth(text)
    # TTS 调用期间可能退出或撤回知识，再检查一次后才交付，无需重新执行聊天或核价。
    if approved_text(key, request, me) != (text, calm):
        raise HTTPException(409, "语音来源已变化")
    with SessionLocal() as session:
        audit(session, me, "advisor.speech", key, {"source": backend("tts"), "calm": calm,
              "elapsed_ms": round(1000 * (perf_counter() - started), 3)})
        session.commit()
    return data


@router.get("/voice/capabilities")
def settings(me: User) -> dict:
    """对当前登录 Actor 返回可用语音能力字典，不显示目录或服务凭证，未登录由依赖抛 HTTPException。"""
    return capabilities()


@router.post("/voice/consult")
async def listen(request: Request, me: User, session: DB, request_id: Ref, consent: Consent,
                 product_id: Ref | None = None, session_id: Ref | None = None) -> dict:
    """用 Request、Actor、Session、请求号和授权类别 str 及可选商品会话号 str 返回咨询字典，输入超限或服务失败抛 HTTPException。"""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise HTTPException(415, "只接受单声道 PCM16")
    bound = await asyncio.to_thread(bind, session, me, product_id, session_id, request_id, consent)
    raw = bytearray()
    try:
        async with asyncio.timeout(35):
            async for chunk in request.stream():
                if len(raw) + len(chunk) > FRAME * MAX_FRAMES:
                    raise HTTPException(413, "单轮语音超过三十秒")
                raw.extend(chunk)
    except (TimeoutError, ClientDisconnect) as exc:
        raise HTTPException(408, "语音上传中断") from exc
    return await asyncio.to_thread(receive_pcm, bytes(raw), bound, request, me, transcribe, "pcm")


@router.post("/messages/{key}/speech")
def playback(key: str, request: Request, me: User) -> Response:
    """按消息号 str、Request、Actor 返回禁止缓存的 WAV 响应，越权、引用过期、额外输入或合成错误抛 HTTPException。"""
    if request.headers.get("content-length", "0") != "0" or request.headers.get("transfer-encoding"):
        raise HTTPException(422, "语音播放仅接受消息引用")
    return Response(speak_turn(key, request, me, synthesize), media_type="audio/wav",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
