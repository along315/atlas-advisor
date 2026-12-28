"""仅用于本机联调的单仓进程。业务应用和认证逻辑均使用本仓实现。"""

import json
import os
import re
from pathlib import Path

import httpx
import uvicorn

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
            domain.seed(session, "shop-" + suffix)


def restrict_transport() -> None:
    """把服务间 HTTP 限制在临时目录的套接字上。无参数、无返回值，缺失配置抛 KeyError。"""
    services = json.loads(os.environ.pop("QA_ROUTES"))
    sockets = {name: httpx.HTTPTransport(uds=dest, trust_env=False) for name, dest in services.items()}
    send = httpx.HTTPTransport.handle_request

    def forward(_: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        """按目标转交真实 HTTP 请求。参数为原传输器与请求，返回响应，未知目标抛 ConnectError。"""
        target = request.url.host
        if target not in sockets:
            raise httpx.ConnectError("联调禁止外部访问", request=request)
        # 在模型调用之前只落布尔值，不把请求文本、凭证或金额写到普通日志。
        if request.url.path in {"/api/v1/chat/completions", "/api/preview"}:
            body = request.read().decode("utf-8")
            safe = not re.search(r"(?<![a-zA-Z0-9])(?:1980|2480|2580|3180)(?:00)?(?![a-zA-Z0-9])|price_cents|amount_cents", body.replace(",", ""))
            with (DATA_DIR / "checks").open("a", encoding="utf-8") as output:
                print("clean" if safe else "leak", file=output)
        response = send(sockets[target], request)
        with (DATA_DIR / "calls").open("a", encoding="utf-8") as output:
            print(target, request.method, request.url.path, response.status_code, file=output)
        return response

    httpx.HTTPTransport.handle_request = forward


if __name__ == "__main__":
    restrict_transport()
    if os.environ.get("QA_RECOVER") == "1":
        # 进程重启时禁用任何补种，确保测试确实恢复了旧记录。
        assert DATA_DIR.parent == Path.cwd() and (DATA_DIR / "atlas.db").is_file()
        os.environ.pop("QA_PASSWORD")
    else:
        seed_isolated()
    uvicorn.run(app, uds=str(Path.cwd() / (PRODUCT + ".sock")), access_log=False, log_level="warning")
