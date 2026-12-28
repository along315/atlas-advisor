"""从无演示商品的双店环境验收真实 HTTP 闭环，所有业务输入均在场景中构造。"""

import csv
import io
import json
import sqlite3
import subprocess
import time
from contextlib import closing
from uuid import UUID, uuid4

import httpx

from lab import Lab, ROOT, cluster, matches_source, replay_upload

SKU = "ORBIT-KIT"
QUESTION = "星图套装包含几份观测指南？"
FIRST = "星图套装附五份观测指南，领取地点为南侧服务台。"
SECOND = "星图套装附七份观测指南，领取地点为北侧展厅。"
OTHER = "星图套装附九份观测指南，领取地点为西侧书屋。"
BASE_PRICE, NEXT_PRICE, OTHER_PRICE = 174329, 183759, 271923
WATCH = (BASE_PRICE, NEXT_PRICE, OTHER_PRICE)
CONTACT = "orbital-contact@example.invalid"
ARCHIVE_PRICE = "4278.61"


def ask(client: httpx.Client, message: str = QUESTION, **extra: str) -> dict:
    """按顾问客户端 client、问题字符串 message 和额外字符串参数提交咨询，返回答复 dict，接口失败抛 HTTPStatusError。"""
    return client.post("/api/chat", json={
        "request_id": str(uuid4()), "message": message, "product_id": SKU, **extra,
    }).raise_for_status().json()


def register(lab: Lab, suffix: str = "a", sku: str = SKU, amount: int = BASE_PRICE) -> dict:
    """通过 lab（Lab）中的运营账号登记 suffix 店铺、sku 编码（字符串）和 amount 整数分，返回商品 dict，失败抛 HTTPStatusError。"""
    return lab.user(6, "operator-" + suffix).post("/api/products", json={
        "id": sku, "name": "星图套装" if sku == SKU else "月相折页", "currency": "CNY",
        "price_cents": amount, "available": True,
    }).raise_for_status().json()


def incoming(lab: Lab, answer: str, suffix: str = "a", sku: str = SKU, question: str = QUESTION) -> dict:
    """以 lab（Lab）和字符串形式的正文、店标、商品及问题送审，返回 P02 未发布字典，失败抛 HTTPStatusError。"""
    client = lab.user(2, "operator-" + suffix)
    item = client.post("/api/ingest", json={
        "source": "P06", "external_id": str(uuid4()), "product_id": sku,
        "question": question, "text": answer,
    }).raise_for_status().json()
    return client.get("/api/conversations/" + item["id"]).raise_for_status().json()


def review(lab: Lab, item: dict, suffix: str = "a", action: str = "approve") -> dict:
    """用 lab（Lab）、item（知识字典）、suffix 与 action（店标、动作字符串）审核，返回 P02 版本字典，失败抛 HTTPStatusError。"""
    return lab.user(2, "reviewer-" + suffix).post("/api/conversations/" + item["id"] + "/review", json={
        "revision": item["revision"], "action": action, "reason": "核对本店星图套装随附资料",
    }).raise_for_status().json()


def shards() -> list[tuple[str, tuple[str, bytes, str]]]:
    """无参数，生成六个消息分库及通讯录的 multipart 元组列表，内存库失败抛 sqlite3.Error。"""
    instant = 1_790_000_000
    question = ("orion", instant, 0, 1, QUESTION)
    # 刻意把同一问答分别放在两个分库，将第三份首问作为重复原文，再放入一组须脱敏的独立会话。
    messages = [question, ("orion", instant + 3, 1, 1, FIRST), question,
                ("luna", instant + 600, 0, 1, "请联系 " + CONTACT),
                ("luna", instant + 602, 1, 1, "该批旧价为 CNY " + ARCHIVE_PRICE),
                ("luna", instant + 603, 1, 10000, "[系统消息] 已读")]
    parts = []
    for index in range(7):
        with closing(sqlite3.connect(":memory:")) as conn:
            if index < 6:
                filename = f"MSG{index}.db"
                conn.execute("CREATE TABLE MSG(localId INTEGER PRIMARY KEY, StrTalker TEXT, CreateTime INTEGER,"
                             " IsSender INTEGER, Type INTEGER, StrContent TEXT)")
                conn.execute("INSERT INTO MSG VALUES (1,?,?,?,?,?)", messages[index])
            else:
                filename = "MicroMsg.db"
                conn.execute("CREATE TABLE Contact(UserName TEXT PRIMARY KEY, NickName TEXT)")
                conn.executemany("INSERT INTO Contact VALUES (?,?)", [("orion", "访客星云"), ("luna", "访客月相")])
            conn.commit()
            parts.append(("files", (filename, conn.serialize(), "application/octet-stream")))
    return parts


def test_first_import_review_export_and_live_answer() -> None:
    """无参数，验证 E01、E02 在空库导入、重复导入、发布、导出及跨仓消费，无返回，失败抛 HTTPStatusError 或 AssertionError。"""
    with cluster(1, 2, 4, 5, 6, 8, blank=True, checked_prices=WATCH) as lab:
        author, inspector = lab.user(2, "operator-a"), lab.user(2, "reviewer-a")
        assert author.get("/api/conversations").json()["total"] == 0
        assert lab.user(6).get("/api/products").json()["items"] == []
        register(lab)
        files = shards()
        initial, replay = [author.post("/api/imports/sqlite", data={"product_id": SKU}, files=files)
                           .raise_for_status().json() for _ in range(2)]
        assert (initial["read"], initial["inserted"], initial["duplicates"], initial["created"]) == (6, 5, 1, 2)
        assert (replay["inserted"], replay["created"], replay["duplicates"]) == (0, 0, 6)
        for batch in (initial, replay):
            assert len(batch["items"]) == 6 and all(row["reason"] for row in batch["items"])
            assert CONTACT not in str(batch) and ARCHIVE_PRICE not in str(batch)
        ids = {row["raw_id"] for row in initial["items"]}
        assert len(ids) == 5 and ids == {row["raw_id"] for row in replay["items"]}
        originals = [lab.user(2).get("/api/raw/" + key).raise_for_status().json()["text"] for key in ids]
        assert CONTACT in str(originals) and ARCHIVE_PRICE in str(originals)
        drafts = author.get("/api/conversations", params={"status": "pending"}).raise_for_status().json()["items"]
        guide, = [row for row in drafts if "观测指南" in row["question"]]
        assert guide["product_id"] == SKU and CONTACT not in str(drafts) and ARCHIVE_PRICE not in str(drafts)
        review(lab, incoming(lab, "本套装附十一份未审资料。"), action="reject")
        pending = incoming(lab, "本套装附十三份待定资料。")
        assert not author.get("/api/knowledge/search", params={"product_id": SKU}).json()["items"]
        published = review(lab, guide)
        assert published["published_version"] == 1 and published["published_at"]
        article, = author.get("/api/knowledge/search", params={"product_id": SKU}).raise_for_status().json()["items"]
        assert article["id"] == guide["id"] and article["source"] == "SQLite" and article["version"] == 1
        assert article["reviewer"] == inspector.get("/api/auth/me").json()["user_id"] and article["published_at"]
        inspector.post("/api/conversations/" + guide["id"] + "/preference", json={
            "version": 1, "rejected": "请自行查看未附说明的包装。",
        }).raise_for_status()
        for kind in ("sharegpt", "alpaca", "openai", "rag", "exam", "dpo"):
            response = inspector.get("/api/exports/" + kind).raise_for_status()
            if kind == "rag":
                records = list(csv.DictReader(io.StringIO(response.text)))
            elif kind == "openai":
                records = [json.loads(line) for line in response.text.splitlines() if line]
            else:
                records = response.json()
            assert len(records) == 1 and "五份" in str(records)
            assert not any(value in str(records) for value in ("十一份", "十三份", pending["id"], CONTACT, ARCHIVE_PRICE))
        visitor = lab.user(6, "visitor-a")
        live = ask(visitor)
        assert "五份" in live["answer"] and live["sources"][0]["id"] == guide["id"]
        assert live["sources"][0]["version"] == 1 and live["product_id"] == SKU
        assert "atlas-conversations.test GET /api/knowledge/search 200" in lab.evidence(4)
        review(lab, published, action="revoke")
        empty = ask(visitor, session_id=live["session_id"])
        assert not empty["sources"] and "五份" not in empty["answer"] and empty["ticket_id"]
        assert inspector.get("/api/exports/exam").json() == []


BUNDLE = "星图套装包含几份观测指南？请看图片和讲解视频，今天多少钱？"


def publish_media(lab: Lab, suffix: str, kind: str) -> tuple[dict, bytes]:
    """以 lab（Lab）、suffix（店标）与 kind（素材类型）导入并审核真实媒体，返回发布字典与文件字节，失败抛 HTTPStatusError 或 OSError。"""
    author = lab.user(8, "operator-" + suffix)
    inspector = lab.user(8, "reviewer-" + suffix)
    image = kind == "image"
    filename = "guide.png" if image else "guide.mp4"
    media = (ROOT / "atlas-assets" / "docs" / "samples" / filename).read_bytes()
    title = "星图套装观测指南" + ("图片" if image else "讲解视频")
    payload = {"source": "P07" if image else "P09", "external_id": "orbit-" + kind,
               "title": title, "description": BUNDLE, "retrieval_text": BUNDLE, "product_id": SKU}
    files = {"file": (filename, media, "image/png" if image else "video/mp4")}
    asset = author.post("/api/assets/import", data=payload, files=files).raise_for_status().json()
    assert author.post("/api/assets/import", data=payload, files=files).json()["id"] == asset["id"]
    if not image:
        # 改用不同于旧样本的时间锚点，确保顾问与工具端读取的是本轮写入的真实分段。
        asset, = author.post("/api/assets/" + asset["id"] + "/segments", json={
            "version": asset["version"], "segments": [
                {"title": title, "retrieval_text": BUNDLE, "start_sec": 37.5, "end_sec": 42.5},
            ],
        }).raise_for_status().json()["items"]
    path = "/api/assets/" + asset["id"] + "/review"
    decision = {"version": asset["version"], "action": "approve"}
    assert author.post(path, json=decision).status_code == 403
    published = inspector.post(path, json=decision).raise_for_status().json()
    # P08 会重编码图片并按授权起止秒数裁切视频，代理对照源必须是获准下载的文件而非上传原片。
    public = lab.user(8, "visitor-" + suffix).get("/api/media/" + published["id"]).raise_for_status()
    assert public.headers["content-type"].startswith("image/png" if image else "video/mp4")
    if image:
        assert public.content.startswith(b"\x89PNG")
    else:
        assert b"ftyp" in public.content[:32]
    return published, public.content


def confirm_once(lab: Lab, shopper: httpx.Client, old: dict) -> None:
    """通过 lab（Lab）、shopper（顾客客户端）和 old（旧报价字典）确认新价，核对重启后持久化，返回 None，失败抛 HTTPStatusError 或 AssertionError。"""
    url = "/api/orders/confirm"
    invalid = {"request_id": str(uuid4()), "quote_id": old["id"]}
    replace = shopper.post(url, json=invalid).raise_for_status().json()
    assert replace["status"] == "reconfirm" and replace["quote"]["price_cents"] == NEXT_PRICE
    assert shopper.get("/api/orders").json()["items"] == []
    request = {"request_id": str(uuid4()), "quote_id": replace["quote"]["id"]}
    accepted = shopper.post(url, json=request).raise_for_status().json()
    assert accepted["status"] == "confirmed" and shopper.post(url, json=request).json() == accepted
    # 模拟写入提交后客户端丢失响应，进程、连接池和内存缓存不能替代数据库的一次性约束。
    lab.restart(6)
    assert shopper.post(url, json=request).raise_for_status().json() == accepted
    assert shopper.get("/api/orders").json()["items"] == [accepted["order"]]
    assert lab.user(6, "visitor-b").get("/api/orders").json()["items"] == []
    path = lab.root / "atlas-advisor" / "atlas.db"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id, quote_id, product_id, price_cents, currency FROM advisor_intent "
                          "WHERE shop_id = ?", ("shop-a",)).fetchall()
        assert rows == [(accepted["order"]["id"], request["quote_id"], SKU, NEXT_PRICE, "CNY")]
        decisions = db.execute("SELECT order_id FROM advisor_decision WHERE shop_id=? AND request_id=?",
                               ("shop-a", request["request_id"])).fetchall()
        assert decisions == [(accepted["order"]["id"],)]


def test_custom_sku_updates_media_and_durable_confirmation() -> None:
    """无参数，验证 E03 至 E05、E08 双店异价、撤稿、分段下载、改价与进程重启防重，无返回，失败抛 HTTPStatusError 或 AssertionError。"""
    with cluster(1, 2, 4, 5, 6, 8, blank=True, checked_prices=WATCH) as lab:
        register(lab)
        register(lab, "b", amount=OTHER_PRICE)
        article = review(lab, incoming(lab, FIRST))
        other_article = review(lab, incoming(lab, OTHER, "b"), "b")
        media = {kind: publish_media(lab, "a", kind) for kind in ("image", "video")}
        shopper, other = lab.user(6, "visitor-a"), lab.user(6, "visitor-b")
        first = ask(shopper, BUNDLE)
        assert first["mode"] == "connected" and "五份" in first["answer"] and first["ticket_id"] is None
        assert first["quote"]["price_cents"] == BASE_PRICE and first["quote"]["currency"] == "CNY"
        assert first["sources"][0]["id"] == article["id"] and first["sources"][0]["version"] == 1
        returned = {row["kind"]: row for row in first["media"]}
        assert set(returned) == {"image", "video"} and len(first["media"]) == 2
        assert returned["video"]["start_seconds"] == 37.5 and "#t=37.5" in returned["video"]["url"]
        for kind, item in returned.items():
            expected, blob = media[kind]
            assert item["id"] == expected["id"] and item["version"] == expected["version"]
            result = shopper.get(item["url"], headers={"Range": "bytes=9-32"})
            assert result.status_code == 206 and result.content == blob[9:33]
            assert result.headers["content-range"] == f"bytes 9-32/{len(blob)}"
        lab.user(6, "operator-a").post(f"/api/products/{SKU}/price", json={
            "version": first["quote"]["version"], "available": True, "price_cents": NEXT_PRICE,
        }).raise_for_status()
        photo = returned["image"]
        lab.user(8, "reviewer-a").post("/api/assets/" + photo["id"] + "/review", json={
            "version": photo["version"], "action": "withdraw",
        }).raise_for_status()
        assert shopper.get(photo["url"], headers={"Range": "bytes=0-31"}).status_code == 404
        draft = lab.user(2, "operator-a").put("/api/conversations/" + article["id"], json={
            "revision": article["revision"], "question": QUESTION, "answer": SECOND,
        }).raise_for_status().json()
        current = ask(shopper, "星图套装包含几份观测指南，发张图片并查价格。", session_id=first["session_id"])
        assert current["quote"]["price_cents"] == NEXT_PRICE and "五份" in current["answer"]
        assert all(item["id"] != photo["id"] for item in current["media"])
        release = review(lab, draft)
        changed = ask(shopper, session_id=first["session_id"])
        assert "七份" in changed["answer"] and "五份" not in changed["answer"]
        assert release["published_at"] and changed["sources"][0]["version"] == release["published_version"] == 2
        assert changed["sources"][0]["id"] == article["id"]
        b = ask(other, BUNDLE)
        assert "九份" in b["answer"] and b["quote"]["price_cents"] == OTHER_PRICE and not b["media"]
        assert b["sources"][0]["id"] == other_article["id"] and "北侧展厅" not in b["answer"]
        history = shopper.get("/api/sessions/" + first["session_id"] + "/messages").json()["items"]
        old, = [row for row in history if row["id"] == first["id"]]
        assert old["quote"]["price_cents"] == BASE_PRICE and not old["sources"] and "五份" not in old["answer"]
        assert all(item["id"] != photo["id"] for item in old["media"])
        confirm_once(lab, shopper, first["quote"])
        run_id, = [step["run_id"] for step in first["steps"] if step["tool"] == "harness"]
        run = lab.user(4).get("/api/runs/" + run_id).raise_for_status().json()
        assert run["status"] == "completed" and run["product_id"] == SKU and run["quote_requested"]
        assert {"search_knowledge", "search_assets", "request_quote"} <= {step["tool"] for step in run["steps"]}
        assert {row["id"] for row in run["sources"] if row["kind"] in returned} == {item["id"] for item in returned.values()}
        assert all(set(lab.evidence(number, "checks")) == {"clean"} for number in (4, 6))


def snapshot_b(lab: Lab, turn: dict, article_id: str, media_id: str, run_id: str) -> tuple:
    """用 lab（Lab）、顾问回合字典及三个资源 ID 字符串读取乙店业务快照，返回元组，失败抛 HTTPStatusError。"""
    buyer = lab.user(6, "visitor-b")
    return (
        lab.user(2, "admin-b").get("/api/conversations/" + article_id).raise_for_status().json(),
        lab.user(8, "admin-b").get("/api/assets/" + media_id).raise_for_status().json(),
        lab.user(4, "admin-b").get("/api/runs/" + run_id).raise_for_status().json(),
        buyer.get("/api/sessions/" + turn["session_id"] + "/messages").raise_for_status().json(),
        buyer.get("/api/orders").raise_for_status().json(),
        lab.user(6, "admin-b").get("/api/products").raise_for_status().json(),
    )


def service_a(lab: Lab, name: str, trace: str) -> httpx.Client:
    """以 lab（Lab）、对端名和标识字符串建立甲店 P06 同一追踪下的服务客户端，返回 Client，未配对端抛 KeyError。"""
    client = lab.connect(name)
    # 只用场景临时签发的服务令牌，绝不与浏览器 Cookie 混用。
    client.headers.update({"Authorization": "Bearer " + lab.tokens["atlas-advisor", name, "shop-a"],
                           "X-Atlas-Trace-ID": trace})
    return client


def test_reverse_isolation_with_denial_trace_and_unchanged_shop() -> None:
    """无参数，以甲店访问乙店知识、媒体、工具和意向，校验 E06 拒绝链及前后业务快照，返回 None，失败抛 AssertionError 或 HTTPStatusError。"""
    with cluster(1, 2, 4, 5, 6, 8, blank=True, checked_prices=WATCH) as lab:
        register(lab)
        register(lab, "b", amount=OTHER_PRICE)
        local = review(lab, incoming(lab, FIRST))
        foreign = review(lab, incoming(lab, OTHER, "b"), "b")
        picture, media = publish_media(lab, "b", "image")
        a, b = lab.user(6, "visitor-a"), lab.user(6, "visitor-b")
        remote = ask(b, BUNDLE)
        assert remote["quote"]["price_cents"] == OTHER_PRICE and "西侧书屋" in remote["answer"]
        link, = [item["url"] for item in remote["media"] if item["id"] == picture["id"]]
        run, = [s["run_id"] for s in remote["steps"] if s["tool"] == "harness"]
        before = snapshot_b(lab, remote, foreign["id"], picture["id"], run)
        assert b.get(link).raise_for_status().content == media
        # 先用乙店完成检索和下载，随后用甲店同 SKU、同问题访问，避免仅在冷缓存上验证隔离。
        own = ask(a, BUNDLE)
        assert own["quote"]["price_cents"] == BASE_PRICE and own["sources"][0]["id"] == local["id"]
        assert not own["media"] and "西侧书屋" not in own["answer"] and "南侧服务台" in own["answer"]
        forged = uuid4().hex
        denied = a.get(link, headers={"Range": "bytes=0-63", "X-Atlas-Trace-ID": forged})
        trace = denied.headers["X-Atlas-Trace-ID"]
        assert UUID(trace).hex == trace and trace != forged
        # 第一笔浏览器访问真实经过 P06→P08，两者应使用服务端签发的同一链路号。再用受权服务身份关联检索与工具拒绝。
        blocked = {
            6: (denied, 404),
            2: (service_a(lab, "atlas-conversations", trace).get("/api/knowledge/search",
                params={"q": QUESTION, "shop_id": "shop-b", "product_id": SKU}), 403),
            4: (service_a(lab, "atlas-harness", trace).get("/api/runs/" + run), 403),
        }
        protected = (foreign["id"], picture["id"], run, remote["quote"]["id"], remote["session_id"],
                     remote["trace_id"], "西侧书屋", "shop-b", link, str(OTHER_PRICE), "2719.23")
        for number in (2, 4, 6, 8):
            events = lab.user(number, "reviewer-a").get("/api/audit", params={"trace_id": trace}).raise_for_status().json()
            denial, = [event for event in events["items"] if event["action"] == "access.denied"]
            detail = denial["detail"]
            assert denial["resource"] == detail["trace_id"] == trace
            expected_route = {2: "/knowledge/", 4: "/runs/", 6: "/media/", 8: "/media/"}[number]
            assert detail["route"].removeprefix("/api").startswith(expected_route)
            assert detail["status"] == (404 if number in (6, 8) else 403)
            assert not any(secret in str(events) for secret in protected)
            assert not lab.user(number, "reviewer-b").get("/api/audit", params={"trace_id": trace}).json()["items"]
            if number in blocked:
                reply, code = blocked[number]
                assert reply.status_code == code and reply.headers["X-Atlas-Trace-ID"] == trace
                assert reply.headers["X-Request-ID"] == detail["request_id"]
        attempts = [
            a.get("/api/traces/" + remote["trace_id"]),
            a.get("/api/sessions/" + remote["session_id"] + "/messages"),
            a.post("/api/orders/confirm", json={"request_id": str(uuid4()), "quote_id": remote["quote"]["id"]}),
            a.post("/api/chat", json={"product_id": SKU, "media_id": picture["id"], "message": BUNDLE,
                                      "request_id": str(uuid4())}),
            lab.user(2).get("/api/conversations/" + foreign["id"]),
            lab.user(4).get("/api/runs/" + run),
            lab.user(4).get(f"/api/runs/{run}/media/" + picture["id"]),
            lab.user(8).get("/api/media/" + picture["id"], headers={"Range": "bytes=0-63"}),
        ]
        assert all(reply.status_code == 404 for reply in attempts), [reply.status_code for reply in attempts]
        for reply in [*attempts, *(item[0] for item in blocked.values())]:
            assert "no-store" in reply.headers["cache-control"] and "content-range" not in reply.headers
            assert not any(secret in reply.text for secret in protected)
        assert not a.get("/api/orders").json()["items"]
        assert snapshot_b(lab, remote, foreign["id"], picture["id"], run) == before
        assert b.get(link).raise_for_status().content == media


def test_quote_deadline_then_expert_approval_and_withdrawal() -> None:
    """无参数，验证 E07 实际核价慢读、人工实答双重审核及撤回后的新咨询，无返回，失败抛 HTTPStatusError 或 AssertionError。"""
    with cluster(1, 2, 4, 5, 6, 8, blank=True, checked_prices=WATCH) as lab:
        register(lab)
        visitor, staff = lab.user(6, "visitor-a"), lab.user(6, "operator-a")
        inspector = lab.user(6, "reviewer-a")
        original = ask(visitor, "星图套装多少钱？")
        assert original["quote"]["price_cents"] == BASE_PRICE
        delay = lab.root / "atlas-advisor" / "delay_one_price_read"
        delay.touch(exist_ok=False)
        late = ask(visitor, "再查一次当前售价", session_id=original["session_id"])
        assert not delay.exists() and late["quote"] is None and late["ticket_id"]
        assert not any(secret in str(late) for secret in (original["quote"]["id"], str(BASE_PRICE), "1743.29"))
        assert any(row["tool"] == "quote" and row["status"] == "timeout" for row in late["steps"])
        tickets = staff.get("/api/tickets").json()["items"]
        timeout, = [item for item in tickets if item["id"] == late["ticket_id"]]
        assert timeout["reason"] == "定价服务超时" and timeout["trace_id"] == late["trace_id"]
        assert timeout["product_id"] == SKU and timeout["question"] == late["message"]
        restored = ask(visitor, "现在多少钱？", session_id=late["session_id"])
        assert restored["quote"]["id"] != original["quote"]["id"] and restored["quote"]["price_cents"] == BASE_PRICE
        question = "观测活动的失物招领台设在哪里？"
        unknown = ask(visitor, question)
        assert not unknown["sources"] and unknown["ticket_id"]
        ticket, = [item for item in staff.get("/api/tickets").json()["items"] if item["id"] == unknown["ticket_id"]]
        assert ticket["question"] == unknown["message"] and ticket["trace_id"] == unknown["trace_id"]
        path = "/api/tickets/" + ticket["id"]
        reply = staff.post(path + "/reply", json={
            "version": ticket["version"], "answer": "失物招领台位于东侧拱门旁。",
        }).raise_for_status().json()
        acceptance = {"version": reply["version"], "approve": True}
        assert staff.post(path + "/review", json=acceptance).status_code == 403
        inspector.post(path + "/review", json=acceptance).raise_for_status()
        pending = lab.user(2).get("/api/conversations", params={"status": "pending"}).json()["items"]
        draft, = [row for row in pending if matches_source(row["external_id"], ticket["id"]) and row["source"] == "P06"]
        assert draft["product_id"] == SKU and "东侧拱门" not in ask(visitor, question)["answer"]
        public = review(lab, draft)
        resolved = ask(visitor, question)
        assert "东侧拱门" in resolved["answer"] and resolved["sources"][0]["id"] == draft["id"]
        review(lab, public, action="revoke")
        removed = ask(visitor, question, session_id=resolved["session_id"])
        assert removed["ticket_id"] and "东侧拱门" not in removed["answer"] and not removed["sources"]
        assert all(set(lab.evidence(n, "checks")) == {"clean"} for n in (4, 6))


def report(evaluation: httpx.Client, run: dict) -> dict:
    """按 evaluation（P03 客户端）与 run（批次字典）获取单案报告，返回详情 dict，数量异常抛 ValueError，请求失败抛 HTTPStatusError。"""
    path = "/api/runs/" + run["id"] + "/results"
    row, = evaluation.get(path).raise_for_status().json()["items"]
    return evaluation.get(path + "/" + row["id"]).raise_for_status().json()


def test_feedback_case_keeps_original_sku_across_replay() -> None:
    """无参数，在 E09 反馈送审前切换商品，基线与修正报告都应使用原商品和真实工具，返回 None，失败抛 HTTPStatusError 或 AssertionError。"""
    with cluster(1, 2, 3, 4, 5, 6, 8, blank=True, checked_prices=WATCH) as lab:
        register(lab)
        original = review(lab, incoming(lab, FIRST))
        visitor = lab.user(6, "visitor-a")
        first = ask(visitor)
        assert "五份" in first["answer"] and first["sources"][0]["id"] == original["id"]
        expected = "根据已审核的商品说明,星图套装附七份观测指南,领取地点为北侧展厅。"
        feedback = visitor.post(f"/api/messages/{first['id']}/feedback", json={
            "rating": "bad", "comment": expected,
        }).raise_for_status().json()
        # 同一个会话已切换商品，评测仍须绑定出错的原轮和原商品。
        another = "LUNA-FOLD"
        register(lab, sku=another, amount=NEXT_PRICE)
        alternate = review(lab, incoming(lab, "月相折页附一份观测指南。", sku=another))
        switched = ask(visitor, session_id=first["session_id"], product_id=another)
        assert switched["product_id"] == another and switched["sources"][0]["id"] == alternate["id"]
        sent = "/api/feedback/" + feedback["id"] + "/send"
        reviewer = lab.user(6, "reviewer-a")
        assert lab.user(6, "reviewer-b").post(sent).status_code == 404
        case_id = reviewer.post(sent).raise_for_status().json()["external_id"]
        assert reviewer.post(sent).json()["external_id"] == case_id
        evaluation = lab.user(3)
        assert not lab.user(3, "admin-b").get("/api/cases").json()["items"]
        draft = lab.user(2, "operator-a").put("/api/conversations/" + original["id"], json={
            "question": QUESTION, "answer": SECOND, "revision": original["revision"],
        }).raise_for_status().json()
        request = {"target": "advisor", "judge": "gateway", "case_ids": [case_id]}
        baseline = evaluation.post("/api/runs", json=request).raise_for_status().json()
        assert baseline["failed"] == 1 and baseline["skipped"] == 0
        failed = report(evaluation, baseline)
        assert failed["expected"] == expected and "五份" in failed["actual"] and failed["diff"]
        new = review(lab, draft)
        assert new["published_version"] == 2
        fixed = evaluation.post("/api/runs", json={**request, "baseline_id": baseline["id"]}).raise_for_status().json()
        assert fixed["passed"] == 1 and fixed["skipped"] == 0 and not fixed["gate"]
        assert fixed["comparison"]["improvements"] == [case_id]
        passed = report(evaluation, fixed)
        assert "七份" in passed["actual"] and "五份" not in passed["actual"] and not passed["diff"]
        for record, version in ((failed, "1"), (passed, "2")):
            assert record["product_id"] == SKU and record["input"].rstrip("?？") == QUESTION.rstrip("?？")
            assert "月相折页" not in record["actual"] and UUID(record["versions"]["upstream"]["trace_id"])
            assert any(tool["name"] == "harness" and tool["status"] == "ok" for tool in record["tools"])
            assert {"id": original["id"], "version": version} in record["observation"]["sources"]
        assert failed["versions"]["upstream"]["trace_id"] != passed["versions"]["upstream"]["trace_id"]
        assert failed["versions"]["digest"] == passed["versions"]["digest"]
        assert lab.evidence(3).count("atlas-advisor.test POST /api/chat 200") == 2
        assert lab.evidence(3).count("atlas-gateway.test POST /api/v1/chat/completions 200") >= 2


def test_creation_and_clip_feedback_require_independent_review() -> None:
    """无参数，用空库 P07 选图和 P09 音轨验证 P08、P02 的跨店与发布边界，无返回，失败抛进程异常、HTTPStatusError 或 AssertionError。"""
    with cluster(2, 7, 8, 9, blank=True) as lab:
        studio, clips, assets, catalog = [lab.user(num) for num in (7, 9, 8, 2)]
        assert studio.get("/api/articles").json()["items"] == [] and clips.get("/api/jobs").json()["items"] == []
        article = studio.post("/api/articles?wait=true", json={
            "brief": "为星图套装撰写观测指南领取说明", "product_id": SKU, "tone": "实用",
            "image_count": 2, "request_id": str(uuid4()),
        }).raise_for_status().json()
        adoption = "/api/articles/" + article["id"] + "/adopt"
        body = {"version": article["version"], "image_ids": [article["images"][1]["id"]]}
        assert lab.user(7, "admin-b").post(adoption, json=body).status_code == 404
        adopted = studio.post(adoption, json=body).raise_for_status().json()
        discarded, chosen = adopted["images"]
        assert discarded["asset_id"] is None and chosen["asset_id"]
        path = "/api/assets/" + chosen["asset_id"]
        assert lab.user(8, "admin-b").get(path).status_code == 404
        pending = assets.get(path).raise_for_status().json()
        assert pending["product_id"] == SKU and pending["status"] == "pending"
        assert assets.post(path + "/sync", json={"version": pending["version"]}).status_code == 409
        published = assets.post(path + "/review", json={"version": pending["version"], "action": "approve"}).raise_for_status().json()
        assets.post(path + "/sync", json={"version": published["version"]}).raise_for_status()
        # 用仓内合成视频的真实音轨及独立字幕验证上传路径，字幕为本测试的人工输入，不声称为 ASR 输出。
        sample = ROOT / "atlas-clips" / "docs" / "samples" / "guide.mp4"
        audio = lab.root / "orbit.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(sample), "-t", "12", "-vn", "-ar", "16000",
                        "-ac", "1", "-b:a", "64k", str(audio)], check=True, timeout=40)
        data = {"request_id": str(uuid4()), "title": "星图套装领取讲解", "product_id": SKU, "template": "lecture",
                "original_bytes": str(sample.stat().st_size),
                "subtitles": "1\n00:00:01,250 --> 00:00:09,750\n星图套装附五份观测指南。"}
        files = {"audio": ("orbit.mp3", audio.read_bytes(), "audio/mpeg")}
        job = clips.post("/api/jobs", data=data, files=files).raise_for_status().json()
        assert replay_upload(clips, "/api/jobs", files, data=data)["id"] == job["id"]
        key = "/api/jobs/" + job["id"]
        deadline = time.monotonic() + 35
        while job["status"] in {"queued", "running"} and time.monotonic() < deadline:
            time.sleep(0.1)
            job = clips.get(key).raise_for_status().json()
        assert job["status"] == "completed" and job["product_id"] == SKU and job["asr_mode"] == "subtitles"
        assert lab.user(9, "admin-b").post(key + "/feedback").status_code == 404
        transcript = clips.post(key + "/feedback").raise_for_status().json()
        assert clips.post(key + "/feedback").json()["ids"] == transcript["ids"]
        waiting = catalog.get("/api/conversations", params={"status": "pending"}).json()["items"]
        assert {row["source"] for row in waiting} == {"P08", "P09"}
        assert all(row["product_id"] == SKU and row["published_version"] is None for row in waiting)
        assert {row["id"] for row in waiting if row["source"] == "P09"} == set(transcript["ids"])
        assert not catalog.get("/api/knowledge/search", params={"product_id": SKU}).json()["items"]
        assert not lab.user(2, "admin-b").get("/api/conversations").json()["items"]
        assert lab.evidence(7).count("atlas-assets.test POST /api/assets/import 200") == 1
        assert lab.evidence(8).count("atlas-conversations.test POST /api/ingest 200") == 1
        assert lab.evidence(9).count("atlas-conversations.test POST /api/ingest 200") == len(transcript["ids"])


def test_fresh_exam_and_training_invalidate_the_same_article() -> None:
    """无参数，同一份 P02 正式流程发布的合成问题进入 P10 与 P11，撤回后检查出卷与开训，返回 None，失败抛 HTTPStatusError 或 AssertionError。"""
    with cluster(2, 5, 10, 11, blank=True, tuning_product=SKU) as lab:
        guide = review(lab, incoming(lab, FIRST))
        other = review(lab, incoming(lab, "月相折页另附一本星历。", sku="LUNA-FOLD"))
        lab.user(2, "reviewer-a").post("/api/conversations/" + guide["id"] + "/preference", json={
            "version": 1, "rejected": "请自行核对随附资料。",
        }).raise_for_status()
        coach, tuning = lab.user(10), lab.user(11)
        sync = coach.post("/api/sources/sync", json={"q": QUESTION, "product_id": SKU}).raise_for_status().json()
        assert sync["received"] == 1
        body = {"goal": QUESTION, "product_id": SKU, "difficulty": "easy", "count": 1, "min_confidence": 0}
        exam = coach.post("/api/exams", json=body).raise_for_status().json()
        item, = exam["questions"]
        assert item["source"]["knowledge_id"] == guide["id"] and "reference" not in item
        assert lab.user(10, "admin-b").get("/api/exams/" + exam["id"]).status_code == 404
        dataset = tuning.post("/api/datasets", json={
            "source": "p02", "format": "openai", "name": "星图套装单商品快照",
        }).raise_for_status().json()
        assert dataset["total"] == dataset["dpo"] == 1
        assert dataset["sources"] == [f"p02/{guide['id']}@1"] and other["id"] not in str(dataset)
        assert lab.user(11, "admin-b").get("/api/datasets/" + dataset["id"]).status_code == 404
        review(lab, guide, action="revoke")
        rejected = coach.post("/api/exams", json={**body, "request_id": str(uuid4())})
        assert rejected.status_code == 409 and coach.get("/api/exams").json()["total"] == 1
        blocked = tuning.post("/api/runs", json={
            "dataset_id": dataset["id"], "stage": "sft", "epochs": 1, "request_id": str(uuid4()),
        })
        assert blocked.status_code == 409 and "撤回" in blocked.text
        assert tuning.get("/api/overview").json()["runs"] == []
        assert "atlas-conversations.test GET /api/knowledge/" + guide["id"] + " 404" in lab.evidence(10)
        for kind in ("openai", "sharegpt", "dpo"):
            assert "atlas-conversations.test GET /api/exports/" + kind + " 200" in lab.evidence(11)
