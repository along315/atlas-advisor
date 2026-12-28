"""仅用于本机联调的单仓进程。业务应用和认证逻辑均使用本仓实现。"""

import json
import os
import re
import time
from pathlib import Path

import httpx
import uvicorn
from sqlalchemy import event

from app import domain
from app.access import hasher
from app.core import Account, Base, DATA_DIR, PRODUCT, SessionLocal, engine
from app.main import app


def seed_isolated() -> None:
    """建立双店测试库。无参数、无返回值，隔离检查失败抛 AssertionError，写入失败抛数据库异常。"""
    assert DATA_DIR.parent == Path.cwd() and engine.url.database == str(DATA_DIR / "atlas.db")
    Base.metadata.create_all(engine)
    password_hash = hasher.hash(os.environ.pop("QA_PASSWORD"))
    with SessionLocal.begin() as session:
        for suffix in ("a", "b"):
            for role in ("admin", "visitor", "reviewer", "operator"):
                username = role + "-" + suffix
                session.add(Account(username=username, name=username, role=role, shop_id="shop-" + suffix,
                                    password_hash=password_hash))
            session.flush()
            # 正式建档场景只建立登录身份，所有业务资料须经各仓公开接口写入。
            if os.getenv("QA_BLANK") != "1":
                domain.seed(session, "shop-" + suffix)


def restrict_transport() -> None:
    """把服务间 HTTP 限制在临时目录的套接字上。无参数、无返回值，缺失配置抛 KeyError。"""
    services = json.loads(os.environ.pop("QA_ROUTES"))
    sockets = {name: httpx.HTTPTransport(uds=dest, trust_env=False) for name, dest in services.items()}
    send = httpx.HTTPTransport.handle_request
    # 保留旧案例的完整金额匹配范围，新案例同时核对整数分和保留两位小数的展示值。
    watched = [r"(?:1980|2480|2580|3180)(?:00)?"]
    for cents in json.loads(os.environ.pop("QA_CHECK_PRICES", "[]")):
        watched.extend([str(cents), re.escape(f"{cents // 100}.{cents % 100:02d}")])
    sensitive = re.compile(r"(?<![a-zA-Z0-9])(?:" + "|".join(watched)
                           + r")(?![a-zA-Z0-9])|price_cents|amount_cents", re.I)

    def forward(_: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        """按目标转交真实 HTTP 请求。参数为原传输器与请求，返回响应，未知目标抛 ConnectError。"""
        target = request.url.host
        if target not in sockets:
            raise httpx.ConnectError("联调禁止外部访问", request=request)
        # 在模型调用之前只落布尔值，不把请求文本、凭证或金额写到普通日志。
        if request.url.path in {"/api/v1/chat/completions", "/api/preview"}:
            body = request.read().decode("utf-8")
            safe = not sensitive.search(body.replace(",", ""))
            with (DATA_DIR / "checks").open("a", encoding="utf-8") as output:
                print("clean" if safe else "leak", file=output)
        response = send(sockets[target], request)
        with (DATA_DIR / "calls").open("a", encoding="utf-8") as output:
            print(target, request.method, request.url.path, response.status_code, file=output)
        return response

    httpx.HTTPTransport.handle_request = forward


def monitor_pricing() -> None:
    """无参数，在隔离顾问进程为一次核价查询安装慢读开关，返回 None，注册失败抛 SQLAlchemy 异常。"""
    slow = DATA_DIR / "delay_one_price_read"

    @event.listens_for(engine, "before_cursor_execute")
    def delay_once(connection: object, cursor: object, statement: str, parameters: object,
                   context: object, many: bool) -> None:
        """接收连接、游标、SQL 字符串、参数对象、执行上下文和批量标志，仅延迟标记的核价读取，无返回，标记删除失败抛 OSError。"""
        if not slow.is_file() or "FROM advisor_product" not in statement:
            return
        # 普通商品查询和终态锁定均不应受影响。SQLite 方言省略 FOR UPDATE，须检查编译前的加锁查询属性。
        compiled = getattr(context, "compiled", None)
        lock = getattr(getattr(compiled, "statement", None), "_for_update_arg", None)
        if lock is not None and lock.nowait:
            slow.unlink()
            # 让真实查询超过业务时限，不替换数据库结果、业务函数或应用时钟。
            time.sleep(domain.PRICE_DEADLINE_S + 0.12)


if __name__ == "__main__":
    restrict_transport()
    if PRODUCT == "atlas-advisor" and os.getenv("QA_BLANK") == "1":
        monitor_pricing()
    if os.environ.get("QA_RECOVER") == "1":
        # 进程重启时禁用任何补种，确保测试确实恢复了旧记录。
        assert DATA_DIR.parent == Path.cwd() and (DATA_DIR / "atlas.db").is_file()
        os.environ.pop("QA_PASSWORD")
    else:
        seed_isolated()
    uvicorn.run(app, uds=str(Path.cwd() / (PRODUCT + ".sock")), access_log=False, log_level="warning")
