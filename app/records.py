"""顾问业务的租户隔离表、快照和事务辅助。所有时间按 UTC 存取。"""

from datetime import UTC, datetime
from time import time
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import JSON, UniqueConstraint, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from .core import Actor, Base, audit


def uid() -> str:
    """分配不可预测的业务引用。无参数，返回 str，系统熵源错误向上抛出。"""
    return str(uuid4())


def iso(epoch: float) -> str:
    """按 epoch 浮点秒返回 UTC ISO 字符串，越界抛出 ValueError 或 OverflowError。"""
    return datetime.fromtimestamp(epoch, UTC).isoformat()


class Entity:
    """为跨店不可复用的资源分配全局标识、租户列和创建时间。"""

    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    shop_id: Mapped[str] = mapped_column(index=True)
    created_at: Mapped[float] = mapped_column(default=time)


class Product(Base):
    """本店独立定价与服务可用性，版本防止并发调价覆盖。"""

    __tablename__ = "advisor_product"
    shop_id: Mapped[str] = mapped_column(primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    price_cents: Mapped[int]
    currency: Mapped[str] = mapped_column(default="USD")
    available: Mapped[bool] = mapped_column(default=True)
    version: Mapped[int] = mapped_column(default=1)


class Article(Entity, Base):
    """按商品和问题保存审核事实，独立维护草稿锁与对外版本。"""

    __tablename__ = "advisor_article"
    product_id: Mapped[str]
    question: Mapped[str]
    text: Mapped[str]
    source: Mapped[str]
    reviewer: Mapped[str]
    draft: Mapped[str | None]
    editor: Mapped[str | None]
    version: Mapped[int] = mapped_column(default=1)
    published: Mapped[int] = mapped_column(default=1)
    updated_at: Mapped[float] = mapped_column(default=time)


class Medium(Entity, Base):
    """本地批准的媒体引用与撤回开关，文件路径由后端白名单决定。"""

    __tablename__ = "advisor_media"
    product_id: Mapped[str]
    kind: Mapped[str]
    text: Mapped[str]
    start_seconds: Mapped[int] = mapped_column(default=0)
    active: Mapped[bool] = mapped_column(default=True)
    version: Mapped[int] = mapped_column(default=1)


class Conversation(Entity, Base):
    """保存本人当前商品，跨商品切换会提升代数使所有旧卡失效。"""

    __tablename__ = "advisor_conversation"
    owner: Mapped[str]
    product_id: Mapped[str]
    generation: Mapped[int] = mapped_column(default=1)
    revision: Mapped[int] = mapped_column(default=1)
    updated_at: Mapped[float] = mapped_column(default=time)
    deleted: Mapped[bool] = mapped_column(default=False)


class Turn(Entity, Base):
    """持久化一轮请求及可恢复租约，答复只存证据和报价引用。"""

    __tablename__ = "advisor_turn"
    __table_args__ = (UniqueConstraint("shop_id", "owner", "request_id"),)
    owner: Mapped[str]
    request_id: Mapped[str]
    fingerprint: Mapped[str]
    session_id: Mapped[str] = mapped_column(index=True)
    trace_id: Mapped[str] = mapped_column(unique=True, default=uid)
    product_id: Mapped[str]
    generation: Mapped[int]
    revision: Mapped[int]
    channel: Mapped[str]
    message: Mapped[str]
    status: Mapped[str] = mapped_column(default="running")
    lease: Mapped[str] = mapped_column(default=uid)
    deadline: Mapped[float]
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)


class Quote(Entity, Base):
    """不可变报价卡，与用户、会话代数、商品、定价版本及过期时刻绑定。"""

    __tablename__ = "advisor_quote"
    owner: Mapped[str]
    session_id: Mapped[str]
    generation: Mapped[int]
    product_id: Mapped[str]
    version: Mapped[int]
    price_cents: Mapped[int]
    currency: Mapped[str]
    expires_at: Mapped[float]
    trace_id: Mapped[str]


class Intent(Entity, Base):
    """按一次性报价唯一约束落库的模拟意向，独立保留确认快照。"""

    __tablename__ = "advisor_intent"
    owner: Mapped[str]
    quote_id: Mapped[str] = mapped_column(unique=True)
    product_id: Mapped[str]
    price_cents: Mapped[int]
    currency: Mapped[str]


class Decision(Entity, Base):
    """持久化确认请求和结果映射，响应丢失时支持精确重放。"""

    __tablename__ = "advisor_decision"
    __table_args__ = (UniqueConstraint("shop_id", "owner", "request_id"),)
    owner: Mapped[str]
    request_id: Mapped[str]
    quote_id: Mapped[str]
    order_id: Mapped[str | None]
    replacement_id: Mapped[str | None]


class Ticket(Entity, Base):
    """一次追踪最多创建一个脱敏工单，承办权与审核独立。"""

    __tablename__ = "advisor_ticket"
    trace_id: Mapped[str] = mapped_column(unique=True)
    owner: Mapped[str]
    question: Mapped[str]
    product_id: Mapped[str]
    reason: Mapped[str]
    handler: Mapped[str | None]
    lease_until: Mapped[float | None]
    answer: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(default="open")
    version: Mapped[int] = mapped_column(default=1)


class Feedback(Entity, Base):
    """反馈只保存脱敏描述和本轮引用，外发失败可凭原引用重试。"""

    __tablename__ = "advisor_feedback"
    message_id: Mapped[str] = mapped_column(unique=True)
    rating: Mapped[str]
    comment: Mapped[str]
    status: Mapped[str] = mapped_column(default="pending")
    external_id: Mapped[str | None]


class Prompt(Entity, Base):
    """记录表达约束、候选模型、复测证据与人工发布状态。"""

    __tablename__ = "advisor_prompt"
    __table_args__ = (UniqueConstraint("shop_id", "version"),)
    version: Mapped[int]
    instruction: Mapped[str]
    model: Mapped[str]
    author: Mapped[str]
    status: Mapped[str]
    feedback_id: Mapped[str | None]
    evaluation: Mapped[dict] = mapped_column(JSON, default=dict)


class Release(Base):
    """以单一行和乐观锁串行化本店候选编号及线上版本切换。"""

    __tablename__ = "advisor_release"
    shop_id: Mapped[str] = mapped_column(primary_key=True)
    prompt_id: Mapped[str]
    latest: Mapped[int] = mapped_column(default=1)
    revision: Mapped[int] = mapped_column(default=1)


def fields(record: object, names: str) -> dict:
    """按空格分隔的 str 白名单投影 ORM 对象，返回 dict，属性缺失抛 AttributeError。"""
    return {key: iso(getattr(record, key)) if key.endswith("_at") else getattr(record, key)
            for key in names.split()}


def missing(session: Session, me: Actor, kind: str, trace_id: str | None = None) -> None:
    """回滚并审计不可见资源。参数为 Session、Actor、资源类型 str 和可选追踪号 str，无正常返回，必抛 HTTPException。"""
    session.rollback()
    trace = trace_id or uid()
    audit(session, me, "advisor.denied", kind, {"trace_id": trace})
    session.commit()
    raise HTTPException(404, "资源不存在或无权访问", headers={"X-Trace-Id": trace})


def visible(session: Session, me: Actor, table: type, key: str, *conditions) -> object:
    """按 Session、Actor、表类型、str 标识及附加 SQL 条件查单行，返回 ORM 对象或抛 HTTPException。"""
    row = session.scalar(select(table).where(table.shop_id == me.shop_id, table.id == key, *conditions))
    if row is None:
        missing(session, me, table.__tablename__)
    return row


def revise(session: Session, me: Actor, table: type, key: str, version: int, **values) -> object:
    """以会话、身份、表、str 主键和 int 旧版本原子更新字段，返回新行，竞争抛 HTTPException。"""
    row = session.scalar(update(table).where(
        table.shop_id == me.shop_id, table.id == key, table.version == version
    ).values(**values, version=version + 1).returning(table).execution_options(populate_existing=True))
    if row is None:
        raise HTTPException(409, "版本已变化，请刷新后重试")
    return row
