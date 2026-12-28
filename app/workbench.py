"""商品知识、授权媒体、人工工单和专家审核。"""

import re
from pathlib import Path
from time import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .consult import PUBLIC_MEDIA, REF, call, media_link, mode
from .core import Actor, actor, audit, db, peer, require
from .records import (
    Article,
    Medium,
    Product,
    Ticket,
    fields,
    missing,
    revise,
    uid,
    visible,
)
from .retrieval import safe

router = APIRouter()
DB = Annotated[Session, Depends(db)]
User = Annotated[Actor, Depends(actor)]
Manager = Annotated[Actor, Depends(require("operator", "reviewer"))]
Operator = Annotated[Actor, Depends(require("operator"))]
Expert = Annotated[Actor, Depends(require("operator", "agent"))]
Reviewer = Annotated[Actor, Depends(require("reviewer"))]
KNOWLEDGE = "id product_id question text source version draft updated_at published"
TICKET = "id product_id question reason status answer version created_at trace_id"
SAMPLES = Path(__file__).resolve().parents[1] / "docs" / "samples"


class Revision(BaseModel):
    """工作台写入统一使用客户端读到的整型旧版本。"""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    version: int = Field(ge=1)


class NewArticle(BaseModel):
    """正式店铺的新知识必须先写入待审草稿，提交人不能直接控制已发布版本。"""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    product_id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=1000)


class Edit(Revision):
    """知识草稿限制长度，禁止直接设置已发布字段。"""

    text: str = Field(min_length=1, max_length=1000)


class Toggle(Revision):
    """运营仅控制媒体的对外可用状态。"""

    active: bool


class Reply(Revision):
    """客服提交的答复先进入待审，不立即外显。"""

    answer: str = Field(min_length=1, max_length=1000)


class Review(Revision):
    """审核员对指定版本作接受或退回决定。"""

    approve: bool


def checked(text: str) -> str:
    """验证 str 中的指令注入、金额和联系方式，返回原文，拒绝时抛 HTTPException。"""
    if not safe(text):
        raise HTTPException(422, "请移除价格、隐私信息和控制指令")
    return text


def local_only() -> None:
    """无参数，限制离线样本写入，仅本地模式正常返回 None，联网模式抛 HTTPException。"""
    if mode() != "local":
        raise HTTPException(409, "联动模式请到对话工坊或素材库维护发布内容")


@router.get("/knowledge")
def knowledge(session: DB, me: Manager) -> dict:
    """按事务、运营或审核身份读取本地工作区，返回知识字典，数据库异常向上传递。"""
    if mode() != "local":
        return {"mode": "connected", "items": []}
    rows = session.scalars(select(Article).where(Article.shop_id == me.shop_id)
                           .order_by(Article.created_at).limit(100))
    return {"mode": "local", "items": [fields(row, KNOWLEDGE) for row in rows]}


@router.post("/knowledge", status_code=201)
def create_article(body: NewArticle, session: DB, me: Operator) -> dict:
    """根据问题草稿、事务和运营身份新建待审知识，返回字典，越权或危险文本抛 HTTPException。"""
    local_only()
    visible(session, me, Product, body.product_id)
    row = Article(id=uid(), shop_id=me.shop_id, product_id=body.product_id, question=checked(body.question),
                  text="", published=0, draft=checked(body.text), source="商品知识", reviewer="", editor=me.user_id)
    session.add(row)
    audit(session, me, "advisor.create_draft", row.id)
    session.commit()
    return fields(row, KNOWLEDGE)


@router.post("/knowledge/{key}")
def edit(key: str, body: Edit, session: DB, me: Operator) -> dict:
    """按 str 主键、草稿、事务与运营身份保存修订，返回工作区行，非法或冲突抛 HTTPException。"""
    local_only()
    visible(session, me, Article, key)
    row = revise(session, me, Article, key, body.version, draft=checked(body.text), editor=me.user_id)
    audit(session, me, "advisor.draft", key, {"revision": row.version})
    session.commit()
    return fields(row, KNOWLEDGE)


@router.post("/knowledge/{key}/publish")
def publish(key: str, body: Revision, session: DB, me: Reviewer) -> dict:
    """按知识号 str、旧版本、事务与审核身份发布，返回新知识行，无草稿或冲突抛 HTTPException。"""
    local_only()
    row = visible(session, me, Article, key)
    if not row.draft:
        raise HTTPException(409, "没有待发布草稿")
    if me.role != "admin" and row.editor == me.user_id:
        raise HTTPException(403, "提报人不能审核自己的修订")
    row = revise(session, me, Article, key, body.version, text=checked(row.draft), draft=None,
                 published=row.published + 1, updated_at=time(), reviewer=me.user_id)
    audit(session, me, "advisor.publish", key, {"version": row.published, "published_at": row.updated_at})
    session.commit()
    return fields(row, KNOWLEDGE)


@router.get("/media")
def media(session: DB, me: Manager) -> dict:
    """按事务和管理身份列出本店媒体，返回字典，数据库异常向上传递。"""
    if mode() != "local":
        return {"mode": "connected", "items": []}
    rows = session.scalars(select(Medium).where(Medium.shop_id == me.shop_id).order_by(Medium.kind).limit(100))
    return {"mode": "local", "items": [media_link(fields(row, PUBLIC_MEDIA + " active"), "local") for row in rows]}


@router.post("/media/{key}")
def toggle(key: str, body: Toggle, session: DB, me: Operator) -> dict:
    """按媒体号 str、可用性、事务和运营身份撤回或恢复，返回行，越权冲突抛 HTTPException。"""
    local_only()
    visible(session, me, Medium, key)
    row = revise(session, me, Medium, key, body.version, active=body.active)
    audit(session, me, "advisor.media", key, {"active": row.active, "version": row.version})
    session.commit()
    return media_link(fields(row, PUBLIC_MEDIA + " active"), "local")


@router.get("/media/{origin}/{key}")
def download(origin: Literal["local", "peer"], key: str, session: DB, me: User,
             byte_range: str | None = Header(None, alias="Range")) -> Response:
    """用来源、引用号字符串、数据库、身份和可选 Range 读取媒体，返回受权响应，失效或非法范围抛 HTTPException。"""
    if not REF.fullmatch(key) or key in {".", ".."} or (origin == "local") != (mode() == "local"):
        missing(session, me, "media")
    if byte_range and not re.fullmatch(r"bytes=(?:\d{1,16}-\d{0,16}|-\d{1,16})", byte_range):
        raise HTTPException(416, "仅支持单段字节范围")
    if origin == "local":
        item = visible(session, me, Medium, key, Medium.active.is_(True))
        path = SAMPLES / ("guide.mp4" if item.kind == "video" else "guide.png")
        if not path.is_file():
            raise HTTPException(503, "本地合成媒体文件未安装")
        return FileResponse(path)
    result = peer("atlas-assets", me, "GET", "/api/media/" + key, timeout=12,
                  headers={"Range": byte_range} if byte_range else {})
    if result.status_code in (401, 403, 404):
        missing(session, me, "media")
    if result.status_code == 416:
        raise HTTPException(416, "媒体范围无效")
    mime = result.headers.get("content-type", "").split(";")[0]
    if result.status_code not in (200, 206) or mime not in {
        "image/jpeg", "image/webp", "image/png", "video/mp4", "video/webm"
    }:
        raise HTTPException(503, "媒体暂时无法读取")
    headers = {k: result.headers[k] for k in ("accept-ranges", "content-range") if k in result.headers}
    return Response(result.content, status_code=result.status_code, media_type=mime, headers=headers)


@router.get("/tickets")
def tickets(session: DB, me: User) -> dict:
    """按 Session 与 Actor 裁剪工单列表，返回字典，访客看不到待审答复，数据库异常向上传递。"""
    staff = me.role in {"admin", "agent", "operator", "reviewer"}
    query = select(Ticket).where(Ticket.shop_id == me.shop_id)
    if not staff:
        query = query.where(Ticket.owner == me.user_id)
    result = []
    for row in session.scalars(query.order_by(Ticket.created_at.desc()).limit(100)):
        item = fields(row, TICKET)
        if not staff and row.status != "approved":
            item["answer"] = ""
        item["claimed"] = bool(row.handler and (row.lease_until or 0) > time())
        result.append(item)
    return {"items": result}


def editable(session: Session, me: Actor, key: str) -> Ticket:
    """用会话、身份及 str 工单号校验承办权，返回 Ticket，其他人已领取或已关闭抛 HTTPException。"""
    row = visible(session, me, Ticket, key)
    if row.status not in {"open", "rejected"}:
        raise HTTPException(409, "仅未处理或退回工单可以接手")
    if row.handler and row.handler != me.user_id and (row.lease_until or 0) > time():
        raise HTTPException(409, "该工单已有其他客服接手")
    return row


@router.post("/tickets/{key}/claim")
def take(key: str, body: Revision, session: DB, me: Expert) -> dict:
    """以 str 工单号、版本、会话和客服身份领取十五分钟，返回工单，竞争抛 HTTPException。"""
    editable(session, me, key)
    row = revise(session, me, Ticket, key, body.version, handler=me.user_id, lease_until=time() + 900)
    audit(session, me, "advisor.claim", key, {"version": row.version})
    session.commit()
    return fields(row, TICKET)


@router.post("/tickets/{key}/reply")
def reply(key: str, body: Reply, session: DB, me: Expert) -> dict:
    """以工单号 str、答复、会话和客服身份提交待审答案，返回工单，冲突抛 HTTPException。"""
    editable(session, me, key)
    row = revise(session, me, Ticket, key, body.version, status="pending", handler=me.user_id,
                 lease_until=None, answer=checked(body.answer))
    audit(session, me, "advisor.reply", key, {"version": row.version})
    session.commit()
    return fields(row, TICKET)


@router.post("/tickets/{key}/review")
def review(key: str, body: Review, session: DB, me: Reviewer) -> dict:
    """用工单号 str、审核决定、事务和审核身份处理待审答复，返回工单，过期或对端失败抛 HTTPException。"""
    row = visible(session, me, Ticket, key)
    if row.status != "pending" or row.version != body.version:
        raise HTTPException(409, "工单已更新或不在待审状态")
    if me.role != "admin" and row.handler == me.user_id:
        raise HTTPException(403, "不能审核本人答复")
    row = revise(session, me, Ticket, key, body.version, status="approved" if body.approve else "rejected")
    if body.approve and row.reason == "没有可靠来源":
        # 工单答复不能覆盖系统故障或报价权限。联动时最终事实仍以 P02 的独立审核为准。
        checked(row.answer)
        if mode() == "connected":
            result = call("atlas-conversations", me, "ingest", {
                "source": "P06", "external_id": row.id, "question": row.question,
                "text": row.answer, "product_id": row.product_id,
            })
            if not result.get("id"):
                raise HTTPException(503, "对话工坊未确认收到工单")
        else:
            session.add(Article(shop_id=me.shop_id, product_id=row.product_id, source="专家工单",
                                question=row.question, text=row.answer, reviewer=me.user_id))
    audit(session, me, "advisor.review", key, {"version": row.version, "status": row.status})
    session.commit()
    return fields(row, TICKET)
