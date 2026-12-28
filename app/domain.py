"""P06 业务入口。对话先取得可恢复租约，核价、工单及最终答复在同一事务提交。"""

import json
import logging
from hashlib import sha256
from time import perf_counter, time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from . import llm, quality, rtc, voice, voice_turn, workbench
from .catalog_scope import check_catalog, choose_product
from .consult import consult, guard, media_list, mode, published, step
from .core import Actor, actor, audit, db, require
from .records import (
    Article,
    Conversation,
    Decision,
    Intent,
    Medium,
    Product,
    Prompt,
    Quote,
    Release,
    Ticket,
    Turn,
    fields,
    missing,
    revise,
    uid,
    visible,
)
from .retrieval import safe, scrub, split_articles

router = APIRouter()
router.include_router(workbench.router)
router.include_router(quality.router)
router.include_router(voice.router)
router.include_router(rtc.router)
router.include_router(voice_turn.router)
lifespan = rtc.lifespan
logger = logging.getLogger(__name__)
DB = Annotated[Session, Depends(db)]
User = Annotated[Actor, Depends(actor)]
Operator = Annotated[Actor, Depends(require("operator"))]
Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]
PRODUCT = "id name price_cents currency available version"
CARD = "id product_id price_cents currency version expires_at"
ORDER = "id quote_id product_id price_cents currency created_at"
IDENTITY = "id request_id session_id product_id trace_id channel message created_at status"
PRICE_DEADLINE_S = 2.0


class Input(BaseModel):
    """严格拒绝客户端追加店铺、角色或金额等未声明的字段。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Registration(Input):
    """合法运营创建新商品时明确提供本店编码、展示名、整数分和是否开放报价。"""

    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    name: str = Field(min_length=1, max_length=100)
    price_cents: int = Field(ge=1, le=2_000_000_000)
    currency: Literal["USD", "EUR", "CNY"] = "USD"
    available: bool = False


class ChangePrice(Input):
    """运营调价时必须携带界面展示的版本、服务状态和整数分。"""

    price_cents: int = Field(ge=1, le=2_000_000_000)
    version: int = Field(ge=1)
    available: bool


class Chat(Input):
    """一次可幂等重放的文本、媒体或语音咨询。"""

    message: str = Field(min_length=1, max_length=1000)
    request_id: Identifier
    session_id: Identifier | None = None
    product_id: Identifier | None = None
    media_id: Identifier | None = None
    channel: Literal["text", "voice"] = "text"


class Confirmation(Input):
    """确认只接受服务端报价引用和本次明确动作的幂等键。"""

    quote_id: Identifier
    request_id: Identifier


def seed(session: Session, shop_id: str) -> None:
    """用 Session 为指定 str 店铺幂等导入合成数据，不提交，无返回，数据库错误向上传递。"""
    if session.get(Release, shop_id):
        return
    is_b = shop_id == "shop-b"
    question = "远行服务包里面有几份指南，能看图和讲解视频吗？" if is_b else "远行服务包附几份使用指南？"
    for sku, name, amount in [("TRAVEL-01", "远行服务包", 318000 if is_b else 248000), ("CITY-02", "城市探索包", 128000)]:
        session.add(Product(shop_id=shop_id, id=sku, name=name, price_cents=amount))
    for sku, title, text in (
        ("TRAVEL-01", question, "远行服务包附一份使用指南。" if is_b else "远行服务包附两份使用指南。"),
        ("TRAVEL-01", "远行服务包如何激活？", "在订单服务页选择启用，按页面提示完成激活。"),
        ("TRAVEL-01", "有效期有多久？", "自启用之日起三十天内有效。"),
        ("CITY-02", "城市探索包有几份指南？", "城市探索包附一份城市漫步指南和一张街区地图。"),
    ):
        session.add(Article(shop_id=shop_id, product_id=sku, question=title, text=text,
                            reviewer="synthetic-review", source="合成商品说明"))
    # 合成媒体中明确提到两份指南，不能把甲店媒体也挂给乙店。
    if shop_id == "shop-a":
        for kind, text, start in (("image", "远行服务包介绍图", 0), ("video", "远行服务包使用指南讲解", 125)):
            session.add(Medium(shop_id=shop_id, product_id="TRAVEL-01", kind=kind, text=text, start_seconds=start))
    initialize_release(session, shop_id, "synthetic-review")
    session.flush()


def initialize_release(session: Session, shop: str, author: str) -> None:
    """为 Session 内的新店铺字符串安装只读基线，作者字符串供审核追踪，无返回，配置非法抛 HTTPException。"""
    key = uid()
    try:
        route = "atlas-auto" if mode() == "connected" or llm.mode() != "offline" else "local-extractive"
    except llm.ModelError as exc:
        raise HTTPException(503, "模型模式配置错误") from exc
    session.add(Prompt(id=key, shop_id=shop, version=1, instruction="依据来源提供简洁答复。",
                       model=route, author=author, status="active"))
    session.add(Release(shop_id=shop, prompt_id=key))


@router.post("/products", status_code=201)
def register(body: Registration, session: DB, me: Operator) -> dict:
    """正式登记商品，首个商品同时安装固定基线。参数为登记请求、会话与运营身份，返回商品字典，重复抛 HTTPException。"""
    workbench.checked(body.name)
    product = Product(shop_id=me.shop_id, **body.model_dump())
    session.add(product)
    try:
        if not session.get(Release, me.shop_id):
            initialize_release(session, me.shop_id, me.user_id)
            audit(session, me, "advisor.initialize", body.id, {"version": 1})
        audit(session, me, "advisor.register", body.id, {"available": body.available})
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "商品已登记或首个版本被并发初始化，请刷新") from exc
    return fields(product, PRODUCT)


@router.get("/products")
def products(session: DB, me: User) -> dict:
    """按 Session 和 Actor 读取商品列表，访客无预览价，返回字典，数据库异常向上传递。"""
    check_catalog(session, me)
    mask = PRODUCT if me.role in {"operator", "admin", "reviewer"} else "id name"
    rows = session.scalars(select(Product).where(Product.shop_id == me.shop_id).order_by(Product.id.desc()).limit(100))
    return {"items": [fields(row, mask) for row in rows], "mode": mode()}


@router.post("/products/{sku}/price")
def price(sku: str, body: ChangePrice, session: DB, me: Operator) -> dict:
    """按商品字符串、调价请求、事务和运营身份变更价格，返回新版本，冲突或越权抛 HTTPException。"""
    visible(session, me, Product, sku)
    row = revise(session, me, Product, sku, **body.model_dump())
    audit(session, me, "advisor.reprice", sku, {"version": row.version, "available": row.available})
    session.commit()
    return fields(row, PRODUCT)


def find_turn(session: Session, me: Actor, request_id: str) -> Turn | None:
    """用事务、身份与 str 请求号查本人咨询，返回 Turn 或 None，数据库异常向上传递。"""
    return session.scalar(select(Turn).where(
        Turn.shop_id == me.shop_id, Turn.owner == me.user_id, Turn.request_id == request_id
    ))


def claim(session: Session, me: Actor, body: Chat, voice_input: dict | None = None) -> Turn:
    """按 Session、Actor、Chat 和可选语音快照字典领取租约，返回 Turn，内容冲突或会话过期抛 HTTPException。"""
    check_catalog(session, me)
    fingerprint = voice_input["digest"] if voice_input else sha256(body.model_dump_json().encode()).hexdigest()
    previous = find_turn(session, me, body.request_id)
    now = time()
    if previous:
        if previous.fingerprint != fingerprint:
            raise HTTPException(409, "请求标识已用于其他内容")
        if previous.status == "done":
            return previous
        prior = session.scalar(update(Turn).where(
            Turn.id == previous.id, Turn.shop_id == me.shop_id, Turn.owner == me.user_id,
            Turn.status == "running", Turn.deadline <= now, Turn.lease == previous.lease
        ).values(lease=uid(), deadline=now + 180).returning(Turn).execution_options(populate_existing=True))
        if not prior:
            raise HTTPException(409, "请求执行中或已停止，请查看原轮状态")
        session.commit()
        return prior
    convo = None
    if body.session_id:
        convo = visible(session, me, Conversation, body.session_id,
                        Conversation.owner == me.user_id, Conversation.deleted.is_(False))
    if voice_input and convo and convo.revision != voice_input["revision"]:
        raise HTTPException(409, "语音期间会话已变化，请核对当前商品再试")
    sku = choose_product(session, me, body.product_id, convo)
    if body.media_id and mode() == "local":
        visible(session, me, Medium, body.media_id, Medium.product_id == sku, Medium.active.is_(True))
    if convo is None:
        convo = Conversation(shop_id=me.shop_id, owner=me.user_id, product_id=sku)
        session.add(convo)
        session.flush()
    else:
        # 新轮抢占旧轮，仅切换商品才废止同会话此前的所有报价。
        convo = session.scalar(update(Conversation).where(
            Conversation.id == convo.id, Conversation.owner == me.user_id, Conversation.shop_id == me.shop_id,
            Conversation.revision == convo.revision, Conversation.deleted.is_(False)
        ).values(revision=convo.revision + 1, product_id=sku, generation=convo.generation + (sku != convo.product_id),
                 updated_at=now).returning(Conversation).execution_options(populate_existing=True))
        if convo is None:
            raise HTTPException(409, "会话已更新，请重试")
        session.execute(update(Turn).where(Turn.shop_id == me.shop_id, Turn.session_id == convo.id,
                        Turn.owner == me.user_id, Turn.status == "running").values(status="cancelled"))
    turn = Turn(shop_id=me.shop_id, owner=me.user_id, request_id=body.request_id, fingerprint=fingerprint,
                product_id=sku, session_id=convo.id, revision=convo.revision, generation=convo.generation,
                channel=body.channel, message=scrub(body.message), deadline=now + 180)
    session.add(turn)
    session.commit()
    return turn


def quote(session: Session, me: Actor, product: Product, context: Quote | Turn) -> Quote:
    """用事务、身份、已锁商品和会话上下文签发新快照，返回 Quote，服务不可用抛 HTTPException。"""
    if not product.available:
        raise HTTPException(503, "暂不可报价，请稍后重新核价")
    card = Quote(id=uid(), owner=me.user_id, shop_id=me.shop_id, session_id=context.session_id,
                 generation=context.generation, price_cents=product.price_cents, currency=product.currency,
                 version=product.version, expires_at=time() + 600, product_id=product.id, trace_id=context.trace_id)
    session.add(card)
    audit(session, me, "advisor.quote", card.id, {"version": product.version, "trace_id": context.trace_id})
    return card


def current_product(session: Session, me: Actor, sku: str) -> Product:
    """用 Session、Actor 和商品号 str 锁定现价，返回 Product，超时抛 TimeoutError，商品缺失抛 HTTPException，其他数据库异常上抛。"""
    started = perf_counter()
    try:
        # 调价持锁时立即停止核价。保存点只回滚本次查询，使外层能继续提交故障工单。
        with session.begin_nested():
            row = session.scalar(select(Product).where(Product.shop_id == me.shop_id, Product.id == sku)
                                 .with_for_update(nowait=True).execution_options(populate_existing=True))
            # 驱动可能在网络阻塞后仍返回有效行。超出本次核价时限的读数不得签发新卡或写单。
            if perf_counter() - started >= PRICE_DEADLINE_S:
                raise TimeoutError("核价超过时限")
    except DBAPIError as exc:
        # 仅处理明确的锁冲突或语句取消。连接丢失、表结构错误等不能按普通超时吞掉。
        state = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        if exc.connection_invalidated or state not in {"55P03", "57014"}:
            raise
        raise TimeoutError("定价记录暂不可读") from exc
    if not row:
        missing(session, me, "product")
    return row


def as_message(session: Session, me: Actor, turn: Turn, *, recheck: bool = True) -> dict:
    """以事务、身份和原轮还原答复，recheck 开关控制历史来源复查，返回字典，权限异常抛 HTTPException。"""
    check_catalog(session, me)
    response = {**fields(turn, IDENTITY), **turn.result}
    if me.role == "service" and response.get("steps"):
        response["steps"] = [{**s, "name": s["tool"]} for s in response["steps"]]
    key = response.pop("quote_id", None)
    response["quote"] = None
    if key:
        card = visible(session, me, Quote, key, Quote.owner == me.user_id)
        response["quote"] = fields(card, CARD)
    if recheck and response.get("media"):
        try:
            response["media"] = media_list(session, me, turn.product_id, turn.message,
                {item["kind"] for item in response["media"]}, {item["id"] for item in response["media"]})
        except HTTPException:
            response["media"] = []
    if recheck and response.get("sources"):
        try:
            # 即使上游错误地复用了版本号，也不能继续展示或播报已撤回的旧正文。
            active = {(s["id"], s["version"], s["part"], s["text"])
                      for s in split_articles(published(session, me, turn.product_id, turn.message))}
        except HTTPException:
            active = set()
        if any((s["id"], s["version"], s.get("part", 0), s["text"]) not in active for s in response["sources"]):
            response.update(sources=[], citations=[], answer_mode="handoff", answer="原来源已更新或暂不可见，请重新咨询。")
    return response


@router.post("/chat")
def chat(body: Chat, session: DB, me: User) -> dict:
    """以 Chat 请求、数据库和身份完成咨询，返回持久化答复，重复冲突、撤销或无权访问抛 HTTPException。"""
    return run_chat(body, session, me)


def run_chat(body: Chat, session: Session, me: Actor, voice_input: dict | None = None) -> dict:
    """用 Chat、Session、Actor 和可选受信语音快照字典执行接待，返回持久化答复，状态竞争和越权抛 HTTPException。"""
    started = perf_counter()
    try:
        turn = claim(session, me, body, voice_input)
    except IntegrityError:
        session.rollback()
        if find_turn(session, me, body.request_id) is None:
            raise
        turn = claim(session, me, body, voice_input)
    if turn.status == "done":
        return as_message(session, me, turn)
    release = session.get(Release, me.shop_id)
    if not release:
        raise HTTPException(503, "请先初始化本店商品与提示版本")
    prompt = visible(session, me, Prompt, release.prompt_id)
    if voice_input:
        # 只供当前事务的受控语气识别，原声、转写原文和音频摘要不进入 JSON 观测。
        turn.voice_observations = voice_input["observations"]
    result, metrics, wants_price, reason = consult(session, me, turn, prompt, body.media_id)
    session.commit()
    # 先锁会话再锁轮次，所有路径保持同一顺序。旧租约、取消、删除和切商品均禁止迟到结果写入。
    locked = session.execute(update(Conversation).where(
        Conversation.shop_id == me.shop_id, Conversation.owner == me.user_id, Conversation.id == turn.session_id,
        Conversation.revision == turn.revision, Conversation.deleted.is_(False)
    ).values(updated_at=time()))
    valid = session.execute(update(Turn).where(
        Turn.id == turn.id, Turn.shop_id == me.shop_id, Turn.owner == me.user_id, Turn.status == "running",
        Turn.lease == turn.lease, Turn.deadline > time()
    ).values(status="done"))
    if locked.rowcount != 1 or valid.rowcount != 1:
        session.rollback()
        raise HTTPException(409, "咨询已中止、租约超时或已切换商品")
    if body.media_id and any(s["tool"] == "verify_media" and s["status"] == "denied" for s in result["steps"]):
        turn.status = "cancelled"
        audit(session, me, "advisor.denied", "media", {"trace_id": turn.trace_id})
        session.commit()
        raise HTTPException(404, "媒体不可见或已失效", headers={"X-Trace-Id": turn.trace_id})
    result.update(quote_id=None, ticket_id=None)
    if mode() == "local" and (result["sources"] or result["media"]):
        # 发布与撤回可能发生在检索之后，最终发送前复核版本并锁定本次引用。
        sources = result["sources"]
        if sources:
            versions = set(session.execute(select(Article.id, Article.published).where(
                Article.shop_id == me.shop_id, Article.product_id == turn.product_id,
                Article.id.in_([row["id"] for row in sources])).with_for_update()))
            if any((row["id"], row["version"]) not in versions for row in sources):
                result.update(sources=[], answer="资料已更新，已转交人工核实。")
                reason = "资料版本已变化"
        if result["media"]:
            ids = set(session.scalars(select(Medium.id).where(Medium.shop_id == me.shop_id,
                Medium.product_id == turn.product_id, Medium.active.is_(True),
                Medium.id.in_([m["id"] for m in result["media"]])).with_for_update()))
            result["media"] = [m for m in result["media"] if m["id"] in ids]
    if wants_price:
        mark = perf_counter()
        try:
            product = current_product(session, me, turn.product_id)
        except TimeoutError:
            product = None
        if product and product.available:
            result["quote_id"] = quote(session, me, product, turn).id
            step(result["steps"], "独立核价", mark, request_id=result["quote_id"])
        else:
            step(result["steps"], "独立核价", mark, "timeout" if product is None else "unavailable")
            result["answer"] = (result["answer"] if result["sources"] else "") + "暂不可报价，已转交人工核实。"
            reason = "定价服务超时" if product is None else "定价服务不可用"
    if reason:
        key = uid()
        session.add(Ticket(id=key, shop_id=me.shop_id, owner=me.user_id, trace_id=turn.trace_id,
                           question=turn.message if safe(turn.message) else "安全策略拦截", product_id=turn.product_id,
                           reason=reason))
        result["ticket_id"] = key
        if "人工" not in result["answer"]:
            result["answer"] += " 未能核实的内容已转交人工。"
    if voice_input:
        metrics["voice"] = result["voice"] = voice_input["observations"]
    result["answer_mode"] = metrics.get("answer_mode") if result["sources"] else ("handoff" if reason else "direct")
    result["citations"] = [{"id": row["id"], "version": row["version"], "part": row.get("part", 0)}
                           for row in result["sources"]]
    metrics["server_ms"] = round((perf_counter() - started) * 1000, 3)
    metrics["fallback"] = reason or None
    turn.result, turn.metrics = result, metrics
    audit(session, me, "advisor.chat", turn.id, {"trace_id": turn.trace_id, "prompt_version": prompt.version,
          "sources": [{"id": x["id"], "version": x["version"]} for x in result["sources"]],
          "media": [x["id"] for x in result["media"]], "handoff": bool(reason)})
    session.commit()
    logger.info("咨询完成 trace=%s elapsed_ms=%s handoff=%s", turn.trace_id, metrics["server_ms"], bool(reason))
    return as_message(session, me, turn, recheck=False)


@router.get("/sessions")
def sessions(session: DB, me: User) -> dict:
    """用数据库及登录身份读取最近的本人会话，返回字典，数据库异常向上传递。"""
    rows = session.scalars(select(Conversation).where(Conversation.shop_id == me.shop_id,
        Conversation.owner == me.user_id, Conversation.deleted.is_(False)).order_by(Conversation.updated_at.desc()).limit(100))
    return {"items": [fields(row, "id product_id updated_at") for row in rows]}


@router.get("/sessions/{key}/messages")
def history(key: str, session: DB, me: User) -> dict:
    """按 str 会话号、数据库和委托身份返回最近五十轮，越权抛 HTTPException。"""
    visible(session, me, Conversation, key, Conversation.owner == me.user_id, Conversation.deleted.is_(False))
    rows = session.scalars(select(Turn).where(Turn.shop_id == me.shop_id, Turn.owner == me.user_id,
        Turn.session_id == key, Turn.status == "done").order_by(Turn.revision.desc()).limit(50))
    return {"items": [as_message(session, me, row) for row in reversed(list(rows))]}


@router.get("/traces/{trace_id}")
def trace(trace_id: str, session: DB, me: User) -> dict:
    """按 str 追踪号、事务和身份取本人执行轨迹，返回脱敏字典，无权限抛 HTTPException。"""
    row = session.scalar(select(Turn).where(Turn.shop_id == me.shop_id, Turn.trace_id == trace_id,
                                         Turn.owner == me.user_id, Turn.status != "deleted"))
    if not row:
        missing(session, me, "trace")
    return {**as_message(session, me, row), "metrics": row.metrics}


@router.post("/chat/{request_id}/cancel")
def cancel(request_id: str, session: DB, me: User) -> dict:
    """用 str 原请求号、事务和身份中止运行中的本人轮次，返回终态，冲突抛 HTTPException。"""
    row = find_turn(session, me, request_id)
    if not row:
        missing(session, me, "turn")
    result = session.execute(update(Turn).where(Turn.shop_id == me.shop_id, Turn.owner == me.user_id,
        Turn.id == row.id, Turn.status == "running").values(status="cancelled"))
    if result.rowcount != 1:
        raise HTTPException(409, "当前轮次已经结束")
    audit(session, me, "advisor.cancel", row.id)
    session.commit()
    return {"status": "cancelled"}


@router.get("/chat/{request_id}/events")
def events(request_id: str, session: DB, me: User, after: int = Query(0, ge=0),
           cursor: int | None = Header(None, alias="Last-Event-ID", ge=0)) -> StreamingResponse:
    """按请求号、事务、本人身份及查询或头部序号恢复事件流，返回 SSE，不可见抛 HTTPException。"""
    row = find_turn(session, me, request_id)
    if not row or row.status == "deleted":
        missing(session, me, "turn")
    entries = [("accepted", {"id": row.id, "trace_id": row.trace_id})]
    if row.status == "done":
        final = as_message(session, me, row)
        entries.extend([("answer", {"text": final["answer"]}), ("done", final)])
    elif row.status == "cancelled":
        entries.append(("cancelled", {"id": row.id}))
    chunks = [f"id: {i}\nevent: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
              for i, (name, data) in enumerate(entries, 1) if i > max(after, cursor or 0)]
    return StreamingResponse(iter(chunks), media_type="text/event-stream")


@router.delete("/sessions/{key}")
def forget(key: str, session: DB, me: User) -> dict:
    """以 str 会话号、事务及本人身份注销会话并清空轮次正文，返回删除数量，越权抛 HTTPException。"""
    rows = session.execute(update(Conversation).where(Conversation.shop_id == me.shop_id, Conversation.id == key,
        Conversation.owner == me.user_id, Conversation.deleted.is_(False)).values(deleted=True))
    if rows.rowcount != 1:
        missing(session, me, "conversation")
    removed = session.execute(update(Turn).where(Turn.shop_id == me.shop_id, Turn.session_id == key,
        Turn.owner == me.user_id).values(message="", result={}, metrics={}, status="deleted", fingerprint=""))
    audit(session, me, "advisor.delete", key, {"turns": removed.rowcount})
    session.commit()
    return {"deleted": removed.rowcount}


def decision_view(session: Session, me: Actor, result: Decision) -> dict:
    """按事务、身份与确认映射读取原结果，返回订单或替换报价，越权抛 HTTPException。"""
    if result.order_id:
        order = visible(session, me, Intent, result.order_id, Intent.owner == me.user_id)
        return {"status": "confirmed", "order": fields(order, ORDER)}
    card = visible(session, me, Quote, result.replacement_id, Quote.owner == me.user_id)
    return {"status": "reconfirm", "quote": fields(card, CARD)}


def prior_decision(session: Session, me: Actor, body: Confirmation) -> Decision | None:
    """通过事务、身份、确认请求查幂等记录，返回 Decision 或空，同键异参抛 HTTPException。"""
    result = session.scalar(select(Decision).where(Decision.shop_id == me.shop_id, Decision.owner == me.user_id,
                                               Decision.request_id == body.request_id))
    if result and result.quote_id != body.quote_id:
        raise HTTPException(409, "确认标识已用于其他报价")
    return result


@router.post("/orders/confirm")
def confirm(body: Confirmation, session: DB, me: User) -> dict:
    """用确认请求、数据库和本人身份复核定价后写入唯一意向，返回结果，越权、故障或切换商品抛 HTTPException。"""
    check_catalog(session, me)
    prior = prior_decision(session, me, body)
    if prior:
        return decision_view(session, me, prior)
    card = visible(session, me, Quote, body.quote_id, Quote.owner == me.user_id)
    if not guard(me, "确认本店购买意向 " + card.product_id, "input", card.trace_id, card.session_id)["allowed"]:
        raise HTTPException(403, "购买意向未通过授权复核")
    # SQLite 用条件写入取得写锁，PostgreSQL 锁定对应会话行，随后读取商品锁。写入前不再访问网络。
    locked = session.execute(update(Conversation).where(
        Conversation.shop_id == me.shop_id, Conversation.id == card.session_id, Conversation.owner == me.user_id,
        Conversation.product_id == card.product_id, Conversation.generation == card.generation,
        Conversation.deleted.is_(False)).values(updated_at=Conversation.updated_at))
    if locked.rowcount != 1:
        raise HTTPException(409, "会话商品已变化，请重新询价")
    prior = prior_decision(session, me, body)
    if prior:
        return decision_view(session, me, prior)
    decision = Decision(shop_id=me.shop_id, owner=me.user_id, request_id=body.request_id, quote_id=card.id)
    existing = session.scalar(select(Intent).where(Intent.shop_id == me.shop_id, Intent.owner == me.user_id,
                                                 Intent.quote_id == card.id))
    if existing:
        decision.order_id = existing.id
    else:
        try:
            product = current_product(session, me, card.product_id)
        except TimeoutError as exc:
            raise HTTPException(503, "核价超时，尚未生成意向，请稍后重试") from exc
        if not product.available:
            raise HTTPException(503, "定价服务不可用，尚未生成意向")
        if (card.expires_at <= time() or card.version != product.version or
                card.price_cents != product.price_cents or card.currency != product.currency):
            decision.replacement_id = quote(session, me, product, card).id
        else:
            decision.order_id = uid()
            session.add(Intent(id=decision.order_id, shop_id=me.shop_id, owner=me.user_id, product_id=product.id,
                               price_cents=product.price_cents, currency=product.currency, quote_id=card.id))
    session.add(decision)
    audit(session, me, "advisor.confirm" if decision.order_id else "advisor.reconfirm", card.id,
          {"trace_id": card.trace_id, "order_id": decision.order_id})
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        prior = prior_decision(session, me, body)
        if not prior:
            raise
        decision = prior
    return decision_view(session, me, decision)


@router.get("/orders")
def orders(session: DB, me: User) -> dict:
    """按数据库和本人身份读取意向单列表，返回字典，数据库异常向上传递。"""
    check_catalog(session, me)
    rows = session.scalars(select(Intent).where(Intent.shop_id == me.shop_id, Intent.owner == me.user_id)
                           .order_by(Intent.created_at.desc()).limit(100))
    return {"items": [fields(row, ORDER) for row in rows]}
