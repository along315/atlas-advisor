"""按数据库中的店铺建档来源划分演示和正式范围，统一文本、语音与实验的选品规则。"""

import os

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .core import Actor
from .records import Conversation, Product, Prompt, visible


def check_catalog(session: Session, me: Actor) -> bool:
    """用 Session 和登录身份 Actor 返回本店是否为合成初始化，正式环境检测出样例抛 HTTPException，库异常上抛。"""
    # 原版本没有商品来源列。初建时不可编辑的首版作者能区分合成目录与自行建档，升级后也适用。
    author = session.scalar(select(Prompt.author).where(Prompt.shop_id == me.shop_id, Prompt.version == 1))
    demo = author == "synthetic-review"
    if demo and os.getenv("ATLAS_ENV") == "production":
        raise HTTPException(409, "当前店铺由演示数据初始化，正式接待需使用独立商品目录")
    return demo


def choose_product(session: Session, me: Actor, supplied: str | None, current: Conversation | None = None) -> str:
    """按 Session、Actor、可选商品号 str 和可选 Conversation 返回本店商品号，缺失、歧义或越权抛 HTTPException。"""
    demo = check_catalog(session, me)
    sku = supplied or (current.product_id if current else None)
    if sku:
        return visible(session, me, Product, sku).id
    # 自有目录只允许在确实只有一件商品时推断。样例首件沿用目录原有的降序展示规则。
    options = session.scalars(select(Product.id).where(Product.shop_id == me.shop_id)
                              .order_by(Product.id.desc()).limit(2)).all()
    if not options:
        raise HTTPException(409, "本店尚未登记商品")
    if len(options) > 1 and not demo:
        raise HTTPException(409, "请选择本次咨询的商品")
    return options[0]
