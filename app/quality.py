"""咨询反馈、候选版本的复测与人工发布，外部回流与本地状态分开记账。"""

import os
import re
from hashlib import sha256
from time import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .catalog_scope import choose_product
from .consult import call, deployment_binding, mode, model_identity, published, render
from .core import Actor, actor, audit, require
from .records import (
    Article,
    Feedback,
    Product,
    Prompt,
    Release,
    Turn,
    fields,
    iso,
    uid,
    visible,
)
from .retrieval import Hybrid, benchmark, percentile, safe, scrub, search_policy, split_articles, verified_matches
from .workbench import DB, Manager, Reviewer, checked

router = APIRouter()
Author = Annotated[Actor, Depends(require("operator", "reviewer"))]
FEEDBACK = "id message_id rating comment status external_id created_at"
PROMPT = "id instruction version model status feedback_id evaluation created_at"


class Opinion(BaseModel):
    """只允许点赞或纠错及有限的可选评语。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    rating: Literal["good", "bad"]
    comment: str = Field(default="", max_length=400)


class Candidate(BaseModel):
    """提示提报绑定可选的失败反馈与模型路由，不允许指定上线状态。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    instruction: str = Field(min_length=1, max_length=400)
    model: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")
    feedback_id: str | None = Field(None, max_length=80)


@router.post("/messages/{key}/feedback")
def feedback(key: str, body: Opinion, session: DB, me: Annotated[Actor, Depends(actor)]) -> dict:
    """按 str 本轮标识、意见、事务和本人身份登记反馈，返回结果，异参重放或越权抛 HTTPException。"""
    row = visible(session, me, Turn, key, Turn.owner == me.user_id, Turn.status == "done")
    comment = scrub(body.comment)
    if comment:
        checked(comment)
    old = session.scalar(select(Feedback).where(Feedback.shop_id == me.shop_id, Feedback.message_id == key))
    if old:
        if old.rating != body.rating or old.comment != comment:
            raise HTTPException(409, "该轮已提交过反馈")
        return fields(old, FEEDBACK)
    item = Feedback(id=uid(), shop_id=me.shop_id, message_id=key, rating=body.rating, comment=comment,
                    status="pending" if body.rating == "good" else "revision")
    session.add(item)
    audit(session, me, "advisor.feedback", item.id, {"rating": item.rating, "trace_id": row.trace_id})
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "反馈已被其他请求写入") from exc
    return fields(item, FEEDBACK)


@router.get("/feedback")
def opinions(session: DB, me: Manager) -> dict:
    """按 Session 和管理身份 Actor 返回本店反馈字典，数据库异常向上传递。"""
    rows = session.scalars(select(Feedback).where(Feedback.shop_id == me.shop_id)
                           .order_by(Feedback.created_at.desc()).limit(100))
    items = list(rows)
    # 批量解析原始商品，避免把界面当前商品当成这条反馈的来源。
    products = dict(session.execute(select(Turn.id, Turn.product_id).where(Turn.shop_id == me.shop_id,
                    Turn.status == "done", Turn.id.in_([row.message_id for row in items]))).all()) if items else {}
    return {"items": [{**fields(row, FEEDBACK), "product_id": products.get(row.message_id)} for row in items]}


@router.post("/feedback/{key}/send")
def send(key: str, session: DB, me: Reviewer) -> dict:
    """审核员以 str 反馈号、事务与身份将有效样本送 P02 或 P03，返回去重回执，外部失败抛 HTTPException。"""
    item = visible(session, me, Feedback, key)
    if item.external_id:
        return fields(item, FEEDBACK)
    turn = visible(session, me, Turn, item.message_id, Turn.status == "done")
    question = checked(turn.message)
    checked(turn.result["answer"])
    if item.rating == "good":
        ids = {(r["id"], r["version"], r["part"], r["text"])
               for r in split_articles(published(session, me, turn.product_id, question))}
        sources = turn.result["sources"]
        if turn.result["ticket_id"] or not sources or any(
                (r["id"], r["version"], r.get("part", 0), r["text"]) not in ids for r in sources):
            raise HTTPException(409, "仅当前有效且有依据的答复可送审")
        service, path = "atlas-conversations", "ingest"
        payload = {"source": "P06", "external_id": item.id, "product_id": turn.product_id,
                   "text": turn.result["answer"], "question": question, "version": turn.result["prompt_version"]}
    else:
        if not item.comment:
            raise HTTPException(422, "提交评测前需要可核对的纠错说明")
        service, path = "atlas-evals", "cases"
        # 锁定原咨询的商品，防止审核期间切换商品后把纠错样本发往别的知识范围。
        payload = {"name": "P06-" + item.id, "category": "rag", "product_id": turn.product_id,
                   "input": question, "expected": checked(item.comment)}
    # 本地抢占后仅一人能发送。对端响应不明确时保留待核查状态，避免盲目重复写入 P03。
    won = session.execute(update(Feedback).where(Feedback.id == key, Feedback.shop_id == me.shop_id,
        Feedback.external_id.is_(None), Feedback.status.in_(["pending", "revision"])).values(status="sending"))
    if won.rowcount != 1:
        raise HTTPException(409, "反馈已在发送或等待核查")
    session.commit()
    try:
        response = call(service, me, path, payload)
        if not isinstance(response.get("id"), str) or not response["id"]:
            raise HTTPException(503, "外部服务缺少回执")
        item.external_id, item.status = response["id"], "sent"
    except HTTPException:
        item.status = "pending" if item.rating == "good" else "uncertain"
        audit(session, me, "advisor.send_failed", key, {"target": service})
        session.commit()
        raise
    audit(session, me, "advisor.sent", key, {"target": service, "external_id": item.external_id})
    session.commit()
    return fields(item, FEEDBACK)


@router.get("/prompts")
def prompts(session: DB, me: Manager) -> dict:
    """以 Session 与管理身份 Actor 返回最近提示版本字典，数据库失败向上传递。"""
    rows = session.scalars(select(Prompt).where(Prompt.shop_id == me.shop_id).order_by(Prompt.version.desc()).limit(100))
    return {"items": [fields(row, PROMPT) for row in rows]}


@router.post("/prompts")
def propose(body: Candidate, session: DB, me: Author) -> dict:
    """按候选、事务和提报身份申请下一版本，返回草稿，非法反馈或未初始化抛 HTTPException。"""
    checked(body.instruction)
    if body.feedback_id:
        visible(session, me, Feedback, body.feedback_id, Feedback.rating == "bad")
    release = session.scalar(update(Release).where(Release.shop_id == me.shop_id)
                             .values(latest=Release.latest + 1).returning(Release))
    if not release:
        raise HTTPException(409, "请先初始化提示")
    row = Prompt(id=uid(), shop_id=me.shop_id, author=me.user_id, version=release.latest,
                 status="draft", **body.model_dump())
    session.add(row)
    audit(session, me, "advisor.propose", row.id, {"version": row.version, "feedback": body.feedback_id})
    session.commit()
    return fields(row, PROMPT)


@router.post("/feedback/{key}/candidate")
def derive_candidate(key: str, session: DB, me: Author) -> dict:
    """按差评编号 str、Session 和提报人 Actor 将可解释的质量问题转为受控草稿，返回版本字典，越权或证据不足抛 HTTPException。"""
    issue = visible(session, me, Feedback, key, Feedback.rating == "bad")
    turn = visible(session, me, Turn, issue.message_id, Turn.status == "done")
    release = session.get(Release, me.shop_id)
    if not release:
        raise HTTPException(409, "请先初始化本店提示")
    current = visible(session, me, Prompt, release.prompt_id, Prompt.status == "active")
    # 只提取受控的缺陷类别。顾客原话不可成为系统指令、价格或新增政策。
    rules = []
    if re.search("冗长|太长|啰嗦|简短|精简|简洁", issue.comment) or turn.channel == "voice":
        rules.append("采用简短口语，优先回答所问，不省略适用条件。")
    if re.search("态度|耐心|冷淡|礼貌|生硬|安抚", issue.comment) or turn.metrics.get("tone") == "耐心安抚":
        rules.append("以礼貌问候回应顾虑，再讲证据。")
    if re.search("错误|不对|依据|过期|来源|答非所问", issue.comment) or turn.result.get("ticket_id"):
        rules.append("仅解释当前已审条款，按证据相关性排序，缺少依据时转人工。")
    if not rules:
        rules.append("先答核心问题，按条款给出证据，保持条件和数量完整。")
    extra = "".join(rule for rule in rules if rule not in current.instruction)
    if not extra or len(current.instruction + extra) > 400:
        raise HTTPException(409, "现有版本已涵盖此建议或需人工精简")
    return propose(Candidate(instruction=current.instruction + extra, model=current.model,
                             feedback_id=issue.id), session, me)


def replay_questions(session: Session, me: Actor, preferred: str | None) -> list[tuple[str, str, str]]:
    """按 Session、Actor 与可选优先商品号 str 提取真实已审问题，返回问题、商品、渠道三元组列表，无证据抛 HTTPException。"""
    if preferred:
        products = [visible(session, me, Product, preferred).id]
    elif mode() == "local":
        # 按双列关联店铺与商品，避免同编码串店，也避免大量未发布的新商品挤出有效样本。
        latest = session.scalar(select(Article.product_id).join(Product, (
            (Product.shop_id == Article.shop_id) & (Product.id == Article.product_id)
        )).where(Article.shop_id == me.shop_id, Article.published > 0)
            .order_by(Article.updated_at.desc(), Article.id).limit(1))
        products = [latest] if latest else []
    else:
        # 外部知识库逐商品授权。限制候选范围，避免一次复测退化成全店远程扫描。
        products = session.scalars(select(Product.id).where(Product.shop_id == me.shop_id)
                                   .order_by(Product.id.desc()).limit(3)).all()
    for sku in products:
        approved = published(session, me, sku, "")
        questions = []
        for row in approved:
            # 外部切片可能仅含审核正文。截取其开头作为检索词，禁止把未发布草稿送入模型。
            question = row.get("question") or row["text"][:80]
            if safe(question) and question not in questions:
                questions.append(question)
            if len(questions) == 2:
                break
        if questions:
            # 单篇知识也要分别验证文字与语音预算，两条记录均以同一已审问题为依据。
            return [(questions[0], sku, "text"), (questions[-1], sku, "voice")]
    raise HTTPException(409, "没有可复测的已发布知识，请先为本店商品发布说明")


def replay(session: Session, me: Actor, candidate: Prompt, product_id: str | None = None) -> dict:
    """按 Session、Actor、Prompt 和可选商品号 str 回放事实、反例及差评，返回评分字典，上游故障或范围冲突抛 HTTPException。"""
    binding = deployment_binding(me, candidate)
    source_turn = None
    if candidate.feedback_id:
        link = visible(session, me, Feedback, candidate.feedback_id, Feedback.rating == "bad")
        source_turn = visible(session, me, Turn, link.message_id, Turn.status == "done")
    if source_turn and product_id and source_turn.product_id != product_id:
        raise HTTPException(409, "复测商品必须与原差评一致")
    cases = replay_questions(session, me, source_turn.product_id if source_turn else product_id)
    if source_turn:
        cases.append((checked(source_turn.message), source_turn.product_id, source_turn.channel))
    results = []
    for question, sku, channel in cases:
        source = published(session, me, sku, question)
        voice = channel == "voice"
        dims, count, weight = search_policy(question, voice)
        matched, conflict = verified_matches(Hybrid(source, dims, voice), question, count, weight)
        probe = Turn(message=question, product_id=sku, channel=channel)
        answer, model, stats = render(me, probe, candidate, matched) if matched else ("", None, {})
        # 生成器对等价改写有逐段校验，旧摘录路径必须能将所有正文原样映射回证据。
        supported = stats.get("answer_mode") == "generated" or all(row["text"] in answer for row in matched)
        passed = bool(matched and not conflict and supported and safe(answer)
                      and stats.get("price_isolated") and stats.get("budget_ok") and not stats.get("style_rejected"))
        results.append({"passed": passed, "channel": channel, "model": model, "product_id": sku,
                        "identity": model_identity(model, stats), "answer_mode": stats.get("answer_mode"),
                        "dimensions": dims, "candidates": count, "dense_weight": weight,
                        "evidence_digest": sha256(repr([(r["id"], r["version"], r["text"]) for r in matched]).encode()).hexdigest(),
                        "source_versions": [{"id": r["id"], "version": r["version"]} for r in matched],
                        "reason": "引用与预算通过" if passed else "缺少当前证据、预算超限或模型回复未获采纳",
                        "fallback": stats.get("style_rejected", False)})
    # 反例必须查询同一商品，不能用不存在的样例编码让空结果天然通过。
    negative = "冥王星冰川样本存放在哪个实验舱？"
    target = cases[0][1]
    rows = published(session, me, target, negative)
    results.append({"passed": not Hybrid(rows).search(negative), "reason": "无依据不得补全", "product_id": target})
    return {"id": uid(), "passed": all(row["passed"] for row in results), "cases": results, "binding": binding,
            "product_id": target, "score": round(100 * sum(r["passed"] for r in results) / len(results), 2),
            "tested_at": iso(time()), "mode": mode(), "feedback_id": candidate.feedback_id,
            "baseline_trace_id": source_turn.trace_id if source_turn else None,
            "pilot": "未调用"}


@router.post("/prompts/{key}/test")
def evaluate(key: str, session: DB, me: Manager, product_id: str | None = None) -> dict:
    """以提示号 str、Session、管理 Actor 和可选商品号 str 复测，返回含证据的候选，非法状态或竞争抛 HTTPException。"""
    candidate = visible(session, me, Prompt, key)
    if candidate.status not in {"draft", "failed", "tested", "retired"}:
        raise HTTPException(409, "在线版本不可原地复测，请创建候选")
    release = session.get(Release, me.shop_id)
    if not release:
        raise HTTPException(409, "本店没有在线版本")
    if product_id is not None:
        visible(session, me, Product, product_id)
        if candidate.feedback_id:
            link = visible(session, me, Feedback, candidate.feedback_id, Feedback.rating == "bad")
            visible(session, me, Turn, link.message_id, Turn.status == "done", Turn.product_id == product_id)
    try:
        evaluation = replay(session, me, candidate, product_id)
    except HTTPException as exc:
        evaluation = {"id": uid(), "passed": False, "tested_at": iso(time()), "reason": exc.detail, "mode": mode()}
    # 发布和复测要采用同一加锁顺序。重测过程中若发生上线或回退，不得改写新状态。
    active = session.execute(update(Release).where(Release.shop_id == me.shop_id, Release.revision == release.revision)
                             .values(prompt_id=Release.prompt_id))
    if active.rowcount != 1:
        raise HTTPException(409, "线上版本已变化，请重新复测")
    locked = session.execute(select(Prompt.evaluation).where(Prompt.shop_id == me.shop_id, Prompt.id == key,
                             Prompt.status == candidate.status).with_for_update()).scalar_one_or_none()
    if locked is None or locked.get("id") != candidate.evaluation.get("id"):
        raise HTTPException(409, "复测证据已被其他人更新")
    status = "retired" if candidate.status == "retired" else ("tested" if evaluation["passed"] else "failed")
    result = session.execute(update(Prompt).where(Prompt.shop_id == me.shop_id, Prompt.id == key,
        Prompt.status == candidate.status).values(evaluation=evaluation, status=status))
    if result.rowcount != 1:
        raise HTTPException(409, "候选状态已变化")
    audit(session, me, "advisor.test", key, {"evaluation_id": evaluation["id"], "passed": evaluation["passed"]})
    session.commit()
    return fields(candidate, PROMPT)


def release_evidence(session: Session, me: Actor, target: Prompt) -> dict:
    """按会话、审核身份与待切换提示复核部署及实际调用，返回证据字典，配置或来源变化抛 HTTPException。"""
    previous = target.evaluation
    initial = target.version == 1 and target.status == "retired" and previous.get("baseline") is True
    if (previous.get("binding") != deployment_binding(me, target)
            or (not initial and previous.get("passed") is not True)):
        raise HTTPException(409, "当前配置与复测记录不一致，请重新复测")
    if os.getenv("ATLAS_ENV") != "production":
        return previous
    # P05 的动态路由和 P11 的发布版本不由本地配置决定。正式切换时再次回放，避免旧证据批准新上游。
    fresh = replay(session, me, target, previous.get("product_id"))
    if not fresh["passed"] or fresh["binding"] != previous["binding"]:
        raise HTTPException(409, "当前复测未通过，保留原在线版本")
    if not initial:
        keys = ("product_id", "channel", "identity", "source_versions", "evidence_digest")
        before = [[row.get(key) for key in keys] for row in previous.get("cases", [])]
        after = [[row.get(key) for key in keys] for row in fresh["cases"]]
        if before != after:
            raise HTTPException(409, "复测的模型、路由或知识版本已变化，请重新复测")
    return {**fresh, "previous_test_id": previous.get("id")}


@router.post("/prompts/{key}/activate")
def activate(key: str, session: DB, me: Reviewer) -> dict:
    """按提示号 str、事务和审核身份发布已测候选或人工回退，返回在线版本，越权或竞争抛 HTTPException。"""
    target = visible(session, me, Prompt, key)
    release = session.get(Release, me.shop_id)
    if not release or target.status not in ("tested", "retired"):
        raise HTTPException(409, "只能发布复测通过的候选或回退到已上线版本")
    if me.role != "admin" and me.user_id == target.author:
        raise HTTPException(403, "提报人与审核人需分离")
    old = release.prompt_id
    rollback = target.status == "retired"
    try:
        evidence = release_evidence(session, me, target)
    except HTTPException as exc:
        # 仅让尚未发布的候选退回可复测状态，历史版本保持只读。保护条件避免覆盖另一审核员已发布的结果。
        if not rollback:
            stale = {**target.evaluation, "passed": False, "reason": exc.detail}
            result = session.execute(update(Prompt).where(Prompt.shop_id == me.shop_id, Prompt.id == key,
                Prompt.status == "tested").values(status="failed", evaluation=stale))
            if result.rowcount == 1:
                audit(session, me, "advisor.release_blocked", key, {"evaluation_id": stale.get("id")})
                session.commit()
        raise
    current = visible(session, me, Prompt, old, Prompt.status == "active")
    old_evidence = current.evaluation
    if current.version == 1 and not old_evidence:
        # 初次建店的只读基线没有候选测试记录。记录退役时的配置，正式回退仍必须跑完整复测。
        old_evidence = {"baseline": True, "binding": deployment_binding(me, current)}
    winner = session.execute(update(Release).where(Release.shop_id == me.shop_id,
        Release.revision == release.revision, Release.prompt_id == old)
        .values(revision=release.revision + 1, prompt_id=target.id))
    if winner.rowcount != 1:
        raise HTTPException(409, "在线版本已更新")
    locked = session.scalar(select(Prompt.evaluation).where(Prompt.shop_id == me.shop_id,
        Prompt.id == key, Prompt.status == target.status).with_for_update())
    if locked is None or locked.get("id") != target.evaluation.get("id"):
        session.rollback()
        raise HTTPException(409, "复测记录已更新，请重新审核")
    retired = session.execute(update(Prompt).where(Prompt.shop_id == me.shop_id, Prompt.id == old,
        Prompt.status == "active").values(status="retired", evaluation=old_evidence))
    activated = session.execute(update(Prompt).where(Prompt.shop_id == me.shop_id, Prompt.id == key,
        Prompt.status == target.status).values(status="active", evaluation=evidence))
    if retired.rowcount != 1 or activated.rowcount != 1:
        session.rollback()
        raise HTTPException(409, "提示状态已更新，请刷新复测结果")
    audit(session, me, "advisor.rollback" if rollback else "advisor.activate", key,
          {"from": old, "version": target.version, "evaluation_id": evidence.get("id")})
    session.commit()
    return fields(target, PROMPT)


@router.post("/experiments/retrieval")
def experiment(session: DB, me: Manager, product_id: str | None = None) -> dict:
    """按事务、管理身份和商品号 str 对固定知识快照做对照，返回实测字典，空语料抛 HTTPException。"""
    product_id = choose_product(session, me, product_id)
    rows = published(session, me, product_id, "")
    if not rows:
        raise HTTPException(409, "该商品无可测的批准知识")
    result = {**benchmark(rows), "product_id": product_id}
    audit(session, me, "advisor.benchmark", product_id, {"queries": result["queries"], "mode": mode()})
    session.commit()
    return result


@router.get("/metrics")
def metrics(session: DB, me: Manager) -> dict:
    """用事务和管理身份统计本店最近一千轮，返回实测分位和分母，缺测留空，数据库异常向上传递。"""
    rows = list(session.scalars(select(Turn).where(Turn.shop_id == me.shop_id, Turn.status == "done")
                                .order_by(Turn.created_at.desc()).limit(1000)))
    stats = [turn.metrics for turn in rows]
    budget = [item for item in stats if "budget_ok" in item]
    passed = sum(item["budget_ok"] for item in budget)
    coverage = passed / len(budget) if budget else None
    return {"total": len(rows), "voice": sum(row.channel == "voice" for row in rows),
            "budget_samples": len(budget), "budget_covered": passed, "budget_coverage": coverage,
            "budget_95": coverage >= .95 if coverage is not None else None,
            "index_hits": sum(bool(x.get("index_cache_hit")) for x in stats),
            "prefix_hits": sum(bool(x.get("prefix_cache_hit")) for x in stats),
            "provider_observations": sum(x.get("model_cache_hit") is not None for x in stats),
            "provider_hits": sum(bool(x.get("model_cache_hit")) for x in stats),
            "latency_ms": {key: percentile([s[key] for s in stats if s.get(key) is not None])
                           for key in ("server_ms", "first_text_ms", "complete_ms", "first_audio_ms")},
            "cache_ms": {name: percentile([s["server_ms"] for s in stats if s.get("index_cache_hit") is flag])
                         for name, flag in (("cold", False), ("warm", True))}}


class ImportVersion(BaseModel):
    """只接受目标版本和本地模型别名，工作空间和任务由服务端按租户绑定。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    version: str = Field(pattern=r"^[a-zA-Z0-9.-]{1,64}$")
    model: Literal["local-extractive", "local-brief", "atlas-auto", "atlas-pro", "atlas-lite", "p11"]


@router.post("/prompts/import/pilot")
def import_pilot(body: ImportVersion, session: DB, me: Author) -> dict:
    """按 ImportVersion、Session 与提报人 Actor 读取已绑定 PromptPilot 任务，返回草稿字典，非匹配或超时抛 HTTPException。"""
    import json

    import httpx

    try:
        config = json.loads(os.getenv("ADVISOR_PILOT_JSON", "{}"))[me.shop_id]
        task, workspace, token = config["task_id"], config["workspace_id"], config["token"]
        if not all(isinstance(value, str) and value for value in (task, workspace, token)):
            raise ValueError
        # 不使用进程共享的仅按任务号缓存，保证不同店铺及不同版本都单独核验。
        with httpx.Client(timeout=httpx.Timeout(8, connect=3), trust_env=False, follow_redirects=False) as client:
            response = client.post("https://prompt-pilot.cn-beijing.volces.com/agent-pilot",
                params={"Version": "2024-01-01", "Action": "GetPromptTemplate"},
                headers={"Authorization": "Bearer " + token},
                json={"RequestId": uid(), "TaskId": task, "PromptVersion": body.version, "workspace_id": workspace})
        if response.status_code != 200 or len(response.content) > 65536:
            raise ValueError
        template = response.json()["Result"]["prompt_version"]
        if template["task_id"] != task or template["version"] != body.version or len(template["messages"]) != 1:
            raise ValueError
        message = template["messages"][0]
        content = message["content"]
        if isinstance(content, list) and len(content) == 1 and content[0]["type"] == "text":
            content = content[0]["text"]
        if not isinstance(content, str) or "{{" in content or not 1 <= len(content.strip()) <= 400:
            raise ValueError
    except (httpx.HTTPError, KeyError, ValueError, TypeError, IndexError) as exc:
        raise HTTPException(503, "外部提示未配置、返回版本不符或模板格式不支持") from exc
    audit(session, me, "advisor.pilot_import", body.version, {"mode": "draft"})
    return propose(Candidate(instruction=content, model=body.model), session, me)


@router.post("/experiments/prompt")
def prompt_experiment(session: DB, me: Manager, product_id: str | None = None) -> dict:
    """按数据库、管理身份及商品字符串运行有序证据和预算对照，返回样本级报告，无批准语料抛 HTTPException。"""
    from .consult import estimate, prepare

    product_id = choose_product(session, me, product_id)
    items = published(session, me, product_id, "")
    release = session.get(Release, me.shop_id)
    if not release or not items:
        raise HTTPException(409, "缺少已批准资料或在线提示")
    prompt = visible(session, me, Prompt, release.prompt_id)
    # 让样本横跨短问、长上下文和超限情形，最重一档不得通过截断正文达标。
    counts = (1, 8, 24, 55, 100)
    cases = []
    for article in items[:8]:
        context = [{"text": article["text"][:260], "id": article["id"]}]
        context.extend({"text": row["text"][:260], "id": row["id"]} for row in items[:3] if row["id"] != article["id"])
        for repeat in counts:
            question = "请结合商品说明" * repeat + article["question"]
            sample = Turn(product_id=product_id, channel="voice", message=question)
            _, stats = prepare(me, sample, prompt, context)
            fixed = 192
            ranked_first = estimate(context[0]["text"])
            reverse_first = sum(estimate(row["text"]) for row in reversed(context))
            cases.append({"article": article["id"], "question_length": len(question), "necessary_first": ranked_first,
                          "necessary_last": reverse_first, "ordered_fit": ranked_first + estimate(question) <= fixed,
                          "reverse_fit": reverse_first + estimate(question) <= fixed, "fixed_fit": stats["estimated_tokens"] <= fixed,
                          "tiered_fit": stats["budget_ok"], "budget": stats["budget"],
                          "merged": stats["estimated_tokens"], "split": stats["unmerged_tokens"],
                          "prefix_hit": stats["prefix_cache_hit"]})
    total = len(cases)
    aggregate = {key: sum(row[key] for row in cases) / total for key in (
        "fixed_fit", "tiered_fit", "merged", "split", "ordered_fit", "reverse_fit", "prefix_hit")}
    audit(session, me, "advisor.prompt_benchmark", product_id, {"samples": total, "prompt_version": prompt.version})
    session.commit()
    return {"product_id": product_id, "samples": total, "mode": "local-estimate", "prompt_version": prompt.version, "cases": cases,
            "mean": aggregate, "budget_95": aggregate["tiered_fit"] >= .95, "provider_cache_hit": None}
