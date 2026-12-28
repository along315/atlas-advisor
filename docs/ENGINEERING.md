# P06 智能商品顾问工程说明

> 文中测试数量是各模块开发时的阶段记录。整仓构建、浏览器场景和补充专项测试见[版本验收记录](VERIFICATION.md)。

访客在本店咨询商品、看图及视频、获取独立核价的报价卡，再明确确认一笔模拟意向。价格与知识均可热更新。无可靠来源时进入人工审核。

本仓依据需求说明和验收清单中第 6 页的线索独立实现。无法复核原有索引厂商、模型、网络设备、性能样本与业务规模。以下数字只描述本仓测试。模拟意向不收款、不发货。主要复杂度来自跨系统证据撤销、并发核价、模型输出约束和语音重连。

## 一次咨询如何提交

```mermaid
sequenceDiagram
    participant V as 本店访客
    participant A as 顾问 API
    participant D as 业务数据库
    participant G as 身份与风险
    participant R as 审核知识和素材
    participant M as 表达模型
    V->>A: 消息、商品或会话、请求号
    A->>D: 绑定用户、商品代数、轮次和过期租约
    A->>G: 输入审核
    A->>R: 只取本店商品的已发布证据
    A->>M: 脱敏问题、受控提示与批准资料
    A->>G: 输出检查与报价授权
    A->>D: 复核会话与租约，取锁核价
    A->>D: 同一事务保存答复、快照、必要工单、审计
    A-->>V: 已审正文、媒体代理地址、报价引用
    V->>A: 确认报价引用及新的请求号
    A->>D: 串行复核商品代数、有效期、版本及金额
    alt 报价条件发生变化
        A-->>V: 新卡等待再次明确确认
    else 仍有效
        A->>D: 按唯一报价引用插入意向
        A-->>V: 返回新意向或该次操作原回执
    end
```

- 入口为 [domain.py](../app/domain.py) 的 `chat`、`claim`、`as_message`、`confirm`。首次请求提交租约，后续计算不持有会话写锁。租约 180 秒，过期后原身份、原键、原内容可重新领取。新一轮抢占同一会话的在途轮次。客户端停止会阻断最终写入，已经发出的模型请求未必能撤销。
- [records.py](../app/records.py) 为 SQLAlchemy 表定义。业务表前缀为 `advisor_`。conversation 的 revision 保护当前轮，generation 在切换商品时递增。turn 的 shop_id、owner、request_id 联合唯一，保存请求摘要、证据版本、工具耗时与引用。原请求重放不会新建报价、工单或意向。用户传入 shop_id、role、price_cents 等额外字段会被请求模型拒绝。
- product 的复合主键为店铺和商品。每次改价、暂停和恢复使用 version 条件更新。quote 保存归属、币种、整数分、版本和 600 秒有效期。decision 按店铺、用户、请求号去重，intent 对 quote_id 设唯一约束。确认先条件锁会话再锁商品，锁内完成复价和落库。SQLite 依赖写锁，PostgreSQL 通过行锁串行化同会话写入。当前实跑只覆盖 SQLite。核价查询在保存点内执行，PostgreSQL 使用 NOWAIT 避免等待调价事务。读价超过两秒即丢弃结果，数据库明确的锁冲突或语句取消也按超时处理。咨询可继续提交已审答复与工单，确认则返回 503，不消费幂等键。两秒是结果采信时限，驱动本身的网络阻塞仍需部署方设置超时。
- ticket 按 trace_id 唯一，客服可领取 15 分钟，也可直接提交未领取工单。reply 进入 pending，未审正文不对访客公开。只有缺知识的工单审核通过后可进入本地知识或远端 P02 待审。故障工单不会改写商品政策。operator 不能审核，reviewer 不能改价。演示管理员具备全操作权限，正式岗位应分配独立账号。
- feedback 一轮一条。好评按有效引用重新核验，再由审核员送 P02。纠错说明可送 P03 作为期望答案。回执成功后重复点击只读原结果。P02 使用稳定 external_id，P03 返回不确定时停在 uncertain，需先查对端记录。进程在发送期间退出可能留下 sending，当前没有自动跨系统对账进程。
- 业务日志只写 trace_id、耗时与是否转人工。来源、审核、撤回、调价、提示切换和拒绝有独立审计。不可见资源统一 404，响应头 `X-Trace-Id` 可关联 `advisor.denied`。删除本人的会话清除消息、答复、指标和请求摘要，原订单、审计及独立业务处理记录继续保留。应在部署侧明确独立记录的留存期限。

## 初始化与事实来源

按仓库运行说明安装 Python 3.12 依赖及初始化账号。应用启动或 `python -m app.bootstrap` 通过 Base 元数据创建缺失表。业务字段在 [records.py](../app/records.py) 声明。没有针对历史生产数据库的自动升级脚本，部署已有库前应比对表结构、备份和验证恢复。

**合成演示**使用单独的空库，显式指定 `ATLAS_LLM_MODE=offline`、`ADVISOR_MODE=local`、随机的 `ATLAS_SEED_PASSWORD` 后执行 `python -m app.bootstrap --seed`。A 店远行服务包 USD 2,480、两份指南，B 店同编码 USD 3,180、一份指南。甲店才绑定仓内合成介绍图与 130 秒视频。城市探索包可用于切换上下文。新建独立库可重复演练，无须覆盖旧业务数据。

**正式空库**通过现有管理员或运营账号登记商品。下面是同源登录后的请求，按顺序执行，无需 seed。

| 接口 | 正文或动作 | 核验 |
| --- | --- | --- |
| POST /api/products | `{"id":"GARDEN-PASS","name":"植物园通行证","currency":"CNY","price_cents":6801,"available":true}` | 返回 201。仅首次登记安装固定安全基线，不创建合成商品。省略 available 时默认暂停 |
| POST /api/knowledge | `{"product_id":"GARDEN-PASS","question":"通行证如何激活？","text":"在植物园入口扫码激活。"}` | 本地草稿 published 为 0，查询不到正文 |
| POST /api/knowledge/{id}/publish | 审核员提交 `{"version":1}` | 发布版本为 1。联动模式改在 P02 审核 |
| POST /api/chat | `{"product_id":"GARDEN-PASS","request_id":"visit-a","message":"如何激活，多少钱？"}` | 答案带证据，金额只出现在 quote |
| POST /api/orders/confirm | 传入响应中的 quote_id 和新 request_id | 返回 confirmed，GET /api/orders 可查原意向 |

**联动**设置 `ADVISOR_MODE=connected`，按通用配置给每个目标、每家店分别绑定服务凭据。未指定模式时若配置包含 atlas-conversations 则启用联动。混合部署建议显式配置。不要在浏览器或仓库中放服务密钥。

| 来源 | 调用与失败策略 |
| --- | --- |
| P01 atlas-agentsafety | POST /api/check 带 trace_id、session_id。布尔 allowed 必须为真。输入、输出或报价授权失败时阻断对应交付，价格仍取本店事务表 |
| P04 atlas-harness | POST /api/runs 提交脱敏消息、会话、商品与追踪号，读取工具选择及 run_id。故障保留步骤状态，受权限保护的独立证据查询可继续 |
| P02 atlas-conversations | GET /api/knowledge/search 获取批准版本，POST /api/ingest 送审。失败时不查本地样本。联动专家答复仍须在 P02 单独批准后才能检索 |
| P08 atlas-assets | GET /api/search 按授权商品补全省略主语的追问。图片和视频阈值分别含 0.40 和 0.42，最多三图一视频。GET /api/media/peer/{id} 以本店服务身份请求原媒体，转发单段 Range，保留数字秒锚点，拒绝任意地址及无效类型 |
| P05 atlas-gateway | POST /api/v1/chat/completions 传入固定规则、问题和已审事实。只采纳可校验的称呼及事实原文。不能核准的回复改为直接引用，记录 style_rejected，候选复测不通过 |
| P11 atlas-tuning | 审核切换至 p11 后 POST /api/preview，仅传 question、fact、channel。模型从对端已批准部署获取，不传任意 run_id，保留 model 与 deployment_revision |
| P03 atlas-evals | 以 P03 的店铺服务凭证 POST /api/chat 重放。服务身份获得稳定英文 tool 代号。审核员通过 POST /api/feedback/{id}/send 送出脱敏纠错用例，P03 执行结果独立验收 |

本地知识与媒体由 [workbench.py](../app/workbench.py) 维护。编辑草稿提升写锁 version，线上使用 published。发布后新请求同步构建或选择新索引，无需重启。撤回图片使新消息、重读历史及旧下载地址失效。历史来源版本不再可见时隐藏正文并保留快照引用。合成媒体的画面内容独立于知识，政策变化时要复核并撤回不再准确的媒体。

## 按第 6 页验收项复跑

| 编号 | 实现与入口 | 本仓证据与剩余边界 |
| --- | --- | --- |
| P06-01 | [retrieval.py](../app/retrieval.py) 的 split_articles、Hybrid、Graph、benchmark，POST /api/experiments/retrieval | 同义词、SKU、无答案、跨店、量化、图层及独立检索变体见 test_index、test_flow、test_conflict。手写分层图适合小快照，未接特定厂商的索引引擎 |
| P06-02 | 会话、报价、下单、媒体、工单、撤回、历史和重连 | [test_domain.py](../tests/test_domain.py)、[test_domain_peers.py](../tests/test_domain_peers.py)、[test_domain_provision.py](../tests/test_domain_provision.py)。E03–E08 按下表覆盖。跨仓真实联调与浏览器验收需另对照环境记录 |
| P06-03 | [consult.py](../app/consult.py) 的 prepare、render、snapshot，POST /api/experiments/prompt、GET /api/metrics | 语音 64 维、4 个候选、0.65 稠密权重，文字 128 维、8 个候选、0.55。test_tiered、test_metrics 验证预算分母和计时。客户端上报与供应商命中分列 |
| P06-04 | [voice.py](../app/voice.py)、[rtc.py](../app/rtc.py) 的 Playout、offer、transcribe、synthesize，POST /api/experiments/network | [test_domain_voice.py](../tests/test_domain_voice.py) 真实本机 WebRTC 数据通道、合成 PCM、ASR/TTS 替身与网络损失对照。尚无真实麦克风、授权人声可懂度或付费语音验证 |
| P06-05 | [quality.py](../app/quality.py) 的 feedback、send、replay、activate、import_pilot | test_release、test_p11_route、test_pilot_import、test_reviewed_send。审核员发布和回退有版本、调用和结果。未调用外部 PromptPilot、AppKey 或训练服务 |

| 场景 | 输入与预期 | 检查方式 |
| --- | --- | --- |
| E03 | 询问指南、图、讲解视频和价格 | test_flow 断言两份、图片、125 秒、独立 USD 2,480 卡。test_publish_media 验证 PNG 文件和视频 Range |
| E04 | 同会话调价为 258000 分，再换说法 | 原卡仍是 248000 分，乙店 318000 分。test_cross_contract 和 test_governed_expression 对出站载荷检查历史价格隔离 |
| E05 | 撤图，草稿改为三份，审核发布 | test_publish_media 核验新旧版本、下载、历史、有效媒体。知识引用包含 updated_at 和版本，turn.created_at 可定位首轮查询 |
| E06 | 使用异店资源、别人的会话或旧媒体 | test_invalid_reference、test_flow、test_closed 核验拒绝、脱敏审计、授权失败不再调工具 |
| E07 | 暂停定价、注入核价延迟，询问未覆盖的纸质指南补寄 | test_outage、test_slow_price、test_review 验证不读旧价、故障工单、恢复后重试、工单占用、未审隐藏、审核后同义复问 |
| E08 | 旧卡、过期、重放、跨商品和并发确认 | test_recover_cancel、test_context、test_concurrent_once 按真实记录核验。四线程共八次提交、两个键共享一张卡，最终一笔意向 |
| E09 | 错误反馈提交评测 | 本仓验证去标识回流、回执去重与服务回放入口。基线与修复的效果由 P03 独立报告 |

### 请求恢复与反馈操作

`POST /api/chat` 的 channel 取 text 或 voice，media_id 可选。首次省略 session_id，此后可省略 product_id 继续上次商品。重试保留原请求和正文。GET /api/chat/{request_id}/events 支持 Last-Event-ID 或 after，序号依次为 accepted、answer、done。停止用 POST /api/chat/{request_id}/cancel。SSE 补发已保存的状态与完整答复，当前没有逐 Token 交付。GET /api/sessions/{id}/messages 返回最近五十轮，DELETE /api/sessions/{id} 注销本人会话。

POST /api/messages/{id}/feedback 提交 good 或 bad 及 comment。POST /api/prompts 提交 instruction、model 和可选 feedback_id。POST /api/prompts/{id}/test 从本店实际已审知识选题，按反馈固定原商品，再测试无资料问题。失败版本可复测，只有 tested 或历史 retired 版本可经 reviewer/admin 调用 activate。release 记录唯一在线版本和竞争更新序号。GET /api/traces/{trace_id} 仅允许本人读，GET /api/audit 可由管理员复核审批历史。

可选的 PromptPilot 导入通过 ADVISOR_PILOT_JSON 按店铺配置 task_id、workspace_id 和 token。POST /api/prompts/import/pilot 提交 version、model，服务端固定调用 GetPromptTemplate，连接 3 秒、读 8 秒，禁止重定向。仅接受任务、指定版本完全匹配的单段纯文字提示，拒绝未展开变量，始终生成草稿。无云端调用授权的环境留空。外部导入契约使用替身测试，本地修订、复测、批准和回退使用真实事务。

## 检索、提示与语音实验

### 检索口径与实测

用 Python 3.12.16、Linux x86_64、Intel Core i3-10100、SQLite 的 A 店首版三条 TRAVEL-01 合成知识。固定三个原问题、两个同义问法和一个无资料反例，每问三次，最终 K=2。每个正例仅有一个标注目标，Recall@2 的分母为五个正例。反例另计准确率。按最近秩统计搜索耗时，不含构图、网络、授权和渲染。下表是一次隔离测试观测，机器并发负载未固定，18 次查询下 P95 和 P99 都会落到最大值。

| 方案 | Recall@2 | 索引字节 | 索引及段落字节 | P50 / P95 / P99 毫秒 |
| --- | ---: | ---: | ---: | --- |
| 词项通道 | 0.60 | 406 | 1267 | 0.209 / 2.206 / 2.206 |
| 稠密遍历 | 1.00 | 1536 | 2397 | 0.289 / 16.022 / 16.022 |
| 遍历混合 | 1.00 | 1942 | 2803 | 0.271 / 4.071 / 4.071 |
| HNSW_HYBRID | 1.00 | 2002 | 2863 | 0.373 / 8.095 / 8.095 |
| 加轻量重排 | 1.00 | 2002 | 2863 | 0.317 / 5.161 / 5.161 |
| 128 维 Int8 | 1.00 | 850 | 1711 | 0.269 / 5.950 / 5.950 |
| 64 维 Int8 | 1.00 | 658 | 1519 | 0.166 / 1.128 / 1.128 |
| 再改候选数为四 | 1.00 | 658 | 1519 | 0.158 / 0.224 / 0.224 |
| 再改稠密权重为 0.65 | 1.00 | 658 | 1519 | 0.158 / 0.259 / 0.259 |

业务行按段落和每 260 字切块，保留主键、商品、版本及 part。先由数据库或上游按店铺与商品筛选，之后按同义主题和中英词项构造固定符号投影的稠密向量。本仓以初版词典与投影规则为第一版，文字 128 维、语音 64 维，查询和索引共用同版同维规则，均按余弦计分。词项按文档频率逆向加权，图从高层贪心定位再到底层有界搜索。候选并集按权重融合，再检查主题覆盖、专名与问句相似度。图邻居按余弦分数裁剪，另有 48 条专名样本验证实际分层。没有训练语义编码器，专有同义词需维护。复合政策和非中文语料仍需扩展独立标注集。

本地限 100 行和 256 块，联动重排 P02 返回的至多 30 条。索引缓存键含店铺、身份角色、商品、通道和批准快照。体积口径为数组 bytes、图边定长整数及词项 JSON，另加段落 JSON 得逻辑总量，未包含进程对象、数据库页、媒体、备份或日志。128 维向量负载从 1536 字节降至 384 字节，整份索引从 2002 到 850 字节。小样本重排未检出召回增益，不能据此认定容量、四倍提速或全库降幅。

### 提示与可观测性

同店三条知识各使用五档问题长度，在语音模式保留相同必要证据，共十五条压力样本。固定 192 估算单位仅覆盖 3/15，最高 768 覆盖 12/15。使用 192、384、768、1024 四档后覆盖 15/15。额外超长样本仍会超限，返回受检原文并在真实统计里记为未覆盖。按中文单字符、英文连续四字符估算，未声称达到真实供应商 95% 分布目标。

一次冷启动下固定前缀缓存命中 14/15。合并证据的均值为 406.2 单位，多条重复规则的均值为 1106.6。将必要证据放首位时，问题及必要片段在 192 单位内的样本为 7/15，逆序为 6/15。前缀和图索引是进程缓存，供应商缓存必须出现实际 cached_tokens 字段才计观察。GET /api/metrics 返回最近千轮的分母、冷暖分组及 P50/P95/P99，缺测为 null。POST /api/messages/{id}/timing 仅接受本人的观测，客户端显示首字和完整答复为同一次整轮绘制，语音另计，缺音频事件不补零。

本地事实可使用共享 app.llm。显式 offline 使用抽取和语气规则。cli 和 appkey 请求结构化前缀类别，只向模型传已审文字，最终正文由服务端拼接。模型失败时标记 unavailable，直接引用经审核的现有事实。一次隔离 CLI 调用超时，后续在独立内存库用合成问题“有几本说明书？今天多少钱？”调用本地 qwen2.5:3b 成功，选择 brief、实际 226 Token、服务端耗时 49257.506 毫秒，含本地调用等待。该次返回两份指南与独立报价。未达到低延迟目标。AppKey 仅测请求契约与失败分支，未调用任何付费服务。

### 语音协议与网络对照

- 默认关闭 WebRTC。受控实验需配置 `ADVISOR_RTC=1`、`ADVISOR_RTC_NET` 和 `ADVISOR_SPEECH_BASE_URL`，可选 ADVISOR_SPEECH_KEY、ADVISOR_ASR_MODEL、ADVISOR_TTS_MODEL 和 ADVISOR_VOICE。只允许 HTTPS 或受控回环 HTTP 兼容语音根地址，根地址包含服务前缀。ASR 调用 /audio/transcriptions，TTS 调用 /audio/speech。连接 3 秒、读 12 秒，识别置信度存在且低于 0.65 则转文字。合成端点只接收受检答复字符串。原声只经过内存。
- POST /api/voice/offer 只允许 type 为 offer、consent 为 synthetic 的合成音频。服务端检查本店商品和会话，只允许限域的 UDP host 候选与单一应用数据通道。默认只接受 127.0.0.0/8，无外部 STUN 或 TURN。mDNS 候选、跨 NAT 或多网卡地址不符合实验网段时会拒绝并回文字。每进程最多十二路，限时六十秒。
- 通道名为 advisor-pcm-v1。16 kHz 单声道 PCM16 小端，每 20 毫秒 640 字节。包头为网络序一字节类型与两字节序号。类型 0 传原帧，类型 1 传每四帧的等长异或校验包，序号为组首。最后发送 `{"frames":总帧数}`，允许 10 至 1500 帧。完整帧比例低于 75% 时回 fallback。成功先下发 text 事件和原轮答复，再按最多 16384 字节传 WAV 分片，最后 done。断开后使用同请求号恢复已提交文字。当前按单轮结束后识别，尚无全双工流式 ASR。
- 收包采用到达时间差的绝对值做 1/16 平滑，目标缓冲为 20 毫秒加四倍抖动，最多 180 毫秒。纠错开启时至少等待 80 毫秒。按截止时刻判断迟到，单个缺失包只能由同组其余三帧和校验包恢复。弱网实验按实际字节核对恢复，不能用完整帧率推断语音可懂度。

固定种子 42，500 帧合成 PCM、10 秒、名义往返 80 毫秒、单向抖动范围 ±30 毫秒，名义丢包率 50%。独立随机与每八帧一组突发各执行一组开关对照，校验包也按同一名义丢包率单独抽样。相同分布的原始包使用同一随机序列。缺失和迟到按静音帧处理，连续的静音段计一次卡顿。以下为程序仿真，未使用人声或设备录音。

| 分布 | FEC 与自适应缓冲 | 原包丢失 | 迟到 | 纠正 | 中断次数 | 中断毫秒 | 完整帧 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 独立随机 | 关闭 | 243 | 50 | 0 | 122 | 5860 | 41.4% |
| 独立随机 | 开启 | 243 | 0 | 14 | 117 | 4580 | 54.2% |
| 突发 | 关闭 | 248 | 37 | 0 | 44 | 5700 | 43.0% |
| 突发 | 开启 | 248 | 0 | 0 | 19 | 4960 | 50.4% |

实际合成回环使用两个 aiortc 对等端，传十二帧，故意漏发序号 1，验证逐字节恢复、同店语音咨询、返回答复、接收 WAV 及 SSE 回读。外部语音识别与合成在此用例替换为受控函数，另用独立 HTTP 契约测试请求映射和拒绝分支。真实听感、弱网设备表现、浏览器端识别与云服务仍未验证。

## 一手资料与工程取舍

- 核读 [hnswlib v0.8.0 的 hnswalg.h](https://github.com/nmslib/hnswlib/blob/v0.8.0/hnswlib/hnswalg.h#L1153-L1229) 中的 searchKnn 与 searchBaseLayerST，原项目采用 [Apache-2.0](https://github.com/nmslib/hnswlib/blob/v0.8.0/LICENSE)。参考其高层定位、底层候选扩展和构建宽度分离，在本仓独立实现小快照分层图。未复制其 C++ 内存布局或并发修改逻辑。另行实现词项召回和主题约束。
- 核读 [aiortc 1.18.0 的 jitterbuffer.py](https://github.com/aiortc/aiortc/blob/1.18.0/src/aiortc/jitterbuffer.py) 及 [BSD-3-Clause 许可](https://github.com/aiortc/aiortc/blob/1.18.0/LICENSE)。其 RTP 缓冲按序号重排和帧边界预取。本仓使用 aiortc 数据通道，独立实现有界 PCM 序列、时间截止与异或纠错，便于直接比对恢复字节。计时参考 [RFC 3550](https://www.rfc-editor.org/rfc/rfc3550#section-6.4.1)，恢复原则参考 [RFC 5109](https://www.rfc-editor.org/rfc/rfc5109)，自定义包头未宣称兼容 RTP FEC。
- 按 [PromptPilot 官方说明](https://docs.volcengine.com/docs/ark/prompt-management?lang=en) 和 [agent-pilot-sdk 0.1.2 发布包](https://pypi.org/project/agent-pilot-sdk/0.1.2/) 核对 agent_pilot/prompt.py 与 http_client.py 的 GetPromptTemplate、工作区字段和回包结构。发布包采用 Apache-2.0。本仓通过 httpx 独立映射，不沿用仅按任务号索引的进程缓存。语音协议参考[转写请求](https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create)和[语音生成请求](https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create)，仅用合成数据测兼容边界。

## 本次验证记录

在仓库根目录执行。测试使用独立 SQLite 和随机登录凭据。为避免改动共享运行环境，完整依赖使用临时 uv 环境。使用以下命令可同时复核领域测试、正式空店测试与独立首单验收。

```bash
uv run --isolated --no-project --no-cache --no-python-downloads --python "$(command -v python)" --with-requirements requirements-dev.txt python -m pytest -q tests/test_domain*.py tests/test_catalog.py tests/test_acceptance.py --tb=short
```

2026-12-28 加入慢速核价测试后，该命令通过 39 项，耗时 24.76 秒，无跳过。在共享环境运行 `pytest -q tests/test_domain*.py --tb=short` 通过 31 项，用时 18.40 秒。测试客户端提示 httpx 兼容层弃用，pytest-asyncio 提示默认事件循环作用域尚未配置。另在已安装仓库依赖的环境运行 `pytest -qs tests/test_domain_voice.py -k 'test_index or test_loss or test_tiered'` 可查看逐题检索、网络对照及预算原始输出。本次两种环境均已安装 aiortc。缺少 aiortc 时回环用例将明确跳过。

剩余验证包括 PostgreSQL 并发复核、正式存量库升级、跨服务故障期间的一致性、真实设备弱网及外部服务。历史列表在联动模式逐轮复核有效性，远端失败时隐藏失效引用，大量历史请求需要批量可见性接口与负载验证。生产规模、成本和历史性能成绩不能从这些小样本推出。
