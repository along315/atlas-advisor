# 跨仓业务验收

使用隔离的 Unix 套接字启动各应用。按请求保留真实登录态、授权、路由、持久化和 HTTP 响应。每个场景单独生成账号、密钥、数据库和工作目录，进程只接入本场景的服务。需要 Bash、Python 3.12、FFmpeg、ffprobe、中文字体和本机目录写权限。所有仓放在同一父目录。

以下命令从 atlas-advisor 开始。在空的父目录下先执行本仓 README 的克隆命令。其余十个仓库也可以公开克隆。脚本不切换现有项目分支，也不自动更新旧副本。

```bash
while read -r number name title; do
  if [ ! -d "../$name" ]; then git clone "https://github.com/along315/$name.git" "../$name" || exit 1; fi
done < integration/repos
python3.12 -m venv .venv
source .venv/bin/activate
while read -r number name title; do
  python -m pip install -r "../$name/requirements-dev.txt" || exit 1
done < integration/repos
python -m pip check
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -v -p no:cacheprovider integration/test_connected.py
```

业务模型走显式离线模式。测试不使用真实支付、外部语音服务、远程模型或当前应用数据库。各仓自身的权限与业务回归仍需分别运行。以下为单仓验收重点。

| 仓库 | 反例与持久化判据 | 对应条目 |
|---|---|---|
| P01 | 分片敏感值与告警追踪、退款审批前撤单、重放审批 | P01-04、06、07 |
| P02 | 分库重导、原文权限、审核竞争、草稿隔离、导出撤销 | E01、02、05、P02-04、05、07 |
| P03 | 错写订单、失败回流、基线对比、核心安全缺测与失败 | E09、P03-02 至 05 |
| P04 | 一步预算超限、重复调用、工单示范未审与越权审批 | P04-02 至 04 |
| P05 | 主路连续失效、熔断、配额计量与密钥撤销、移交事件续读 | P05-01、02、05 |
| P06 | 跨店引用报价、调价重核、重放下单、停价、工单审核 | E03、04、06 至 08 |
| P07 | 配图部分失败、复用和重写、事件断点、越权读图 | P07-01 至 05 |
| P08 | 同源冲突、审核前后下载、Range、撤回、视频重分段 | E05、06、P08-02、04、05 |
| P09 | 非音频拒收、时间轴合法性、任务幂等与断点、重叠临界值 | P09-01、02、04、05 |
| P10 | 草稿保密、缺答锁卷、五维复算、复核留痕、题源撤回 | P10-01、03、04 |
| P11 | 按会话拆分、阶段依赖、匿名盲评、部署回退、精排同口径 | P11-01、03 至 05 |

联调单独运行，覆盖 P02/P08 → P06、P01/P05 ↔ P04、P03 回放、P07/P09 → P08/P02、P02 → P10/P11 适用路径。验收以运行日志与交接文件为准。HTTP 验收无法证明浏览器操作、生产 PostgreSQL、云模型、RTC、真实训练或性能指标。

## 空库与双店回归

原有 11 项旅行商品回归保留在 `test_connected.py`。新增 7 项写在 [test_fresh_chain.py](test_fresh_chain.py)，每个场景独立建立两店账号，不导入业务样本。复现命令、每项的 pytest 名称和证据边界见[星图套装验收说明](FRESH_CHAIN.md)。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q -p no:cacheprovider --tb=short integration/test_fresh_chain.py
```

| 场景 | 验收重点 |
|---|---|
| E01、E02 | 实际上传六个消息库及一个联系人库，重导后新增为零，核对敏感原文权限、驳回与待审隔离、六种导出和撤回。 |
| E03、E04、E05、E08 | 两店同编码 `ORBIT-KIT`、不同 CNY 价格。检查 37.5 秒视频锚点与代理字节，切换知识版本，撤图、调价，重启顾问后重放确认并只读核对意向表。 |
| E06 | A 店访问 B 店已有媒体。P06 到 P08 的拒绝和另两笔由测试服务发起的 P02 检索、P04 工具读取使用同一可信追踪标识，逐仓核验拒绝审计、无缓存与 B 店前后业务快照。 |
| E07、E09 | 延迟一次核价 SQL，复核超时工单和新报价。验证专家答复双重审核、撤回后转人工，以及差评送审前切换商品时的基线与修正回放。 |
| 内容与训练 | 实际上传音轨和人工字幕，核对 P07、P09 到 P08、P02 的采用与回流。P10 组卷和 P11 训练快照绑定同一批准知识，撤稿后不得继续使用旧来源。 |

这些场景按默认 pytest 单进程串行执行。每项会同时启动所需对端，最多七个应用进程。资源不足时先停止其他测试进程，再按[单项命令](FRESH_CHAIN.md#运行方式)逐条运行。单项通过、整套通过和正式环境就绪须分别记录。

## 原有跨仓验收定位

| pytest 名称 | 核验路径与失败判据 |
|---|---|
| test_coach_rechecks_publication_before_new_exam | P02 发布 → P10 同步与组卷 → P05 出题及评分 → P02 撤回。未重新同步也要拒绝旧题源入卷。 |
| test_selected_image_requires_two_reviews | P07 单图采用及重放 → P08 待审、发布、检索、回流 → P02 待审。未采用图片不入库，未审回流不进知识库。 |
| test_clip_selected_bytes_and_transcript_are_delivered_once | P09 合成示例任务 → 本地 FFmpeg 按选段时间重编码 → P08 核验时长、待审 → P02 接收字幕。重试不再向下游发送。 |
| test_feedback_replays_before_and_after_publication | P06 差评 → P03 案例 → P06 靶端 → P05 离线裁判。P02 草稿时失败、发布后通过，单例仍不能放行整套门禁。 |
| test_tuning_rejects_recalled_data_and_registers_comparison | P02 ShareGPT、DPO → P11 快照，撤回后拒绝开训。独立 CPU 合成作业 → P03 案例与三版事实核验，未授权自动发布。 |
| test_consult_reprice_withdraw_and_publish_without_restart | E03–E06、E08 的两店实时流程，P06 咨询调用 P01 风控、P04 编排、P02 知识、P08 媒体和 P05 模型。核对 Range 与撤回、价格及来源热更新、重核和意向防重。 |
| test_moderation_harness_gateway_and_evaluator | P04 正常调用 P01、P02、P05，风险输入在 P01 拒绝后停止，核对下游调用记录。P03 使用 P04 作为回放靶端。 |
| test_approved_prompt_tracks_deployed_style_and_rollback | P06 新提示必须先评测，再切换至 P11 本地模型，核对文本及语音标记的版本与回退。无音频或真实 RTC。 |
| test_peer_authorization_cannot_change_purpose_or_shop | 以 P06/P11 两店服务身份提交受控的错误用途或店铺，核查 P02 训练导出与回流拒绝及待审数量。 |
| test_expert_ticket_and_customer_feedback_remain_pending_until_review | E07。P06 工单答复和好评经 P02 再审，停价后同会话不得返回旧报价或用旧卡创建意向。 |
| test_studio_checkpoint_survives_process_replacement | P07 在配图失败终态关闭进程，沿用临时库和 SQLite 检查点重启，复用原登录态从失败节点恢复，不重新执行写作与选题。 |

P06 本地停价及人工补审也由独立文件覆盖。这里只验证所列业务边界，不对所有验收编号整体签收。服务套接字不占用 TCP 端口，各仓测试文件不依赖本目录。

## 在 Docker 中启动完整联调环境

使用前面的克隆命令准备十一份相邻的源码目录。在 `atlas-advisor` 内使用 Python 3.12 和本仓的 httpx 运行以下命令。需要足够的资源同时运行 11 个应用、11 个 PostgreSQL 实例以及各自的构建任务。只体验单个项目时直接运行对应仓库的脚本即可。

```bash
python integration/stack.py init --base-port 18600
python integration/stack.py up
python integration/stack.py check
```

- `init` 只复制构建需要的源码，在本仓被忽略的 `.atlas/local-cluster/` 中创建独立快照、随机项目名、库口令和分店服务凭据。已有配置不允许被覆盖。不要提交、共享或打印这个目录下的文件。基础端口加产品编号得到各工作台地址。
- 首次 `up` 交互读取一个新的合成账号口令。脚本先逐仓检查和初始化独立空库，再接通内部网络。只有应用加入跨仓网络，数据库端口不会对外发布。每对调用服务、每家店铺使用不同令牌。只给目录约定的依赖发放出站凭据，服务端另按路由和方法核权。首次启动若只完成部分项目，用原口令再次执行 `up`。如果某仓已写入但标记缺失，核实原因后再决定是否保留现有实例，禁止重复覆盖原数据。
- `check` 再次交互读取同一口令，核对 11 个健康端点，在商品顾问发起一次真实的 A 店合成咨询并验证关联知识、图、125 秒视频和 248000 美分报价。它会新增一轮会话及审计记录，**不提交意向单**。修改样本、调价或撤图后原有断言可能不再适用。
- 浏览器访问 [商品顾问](http://127.0.0.1:18606/)、[素材库](http://127.0.0.1:18608/) 或 [工具运行时](http://127.0.0.1:18604/)。使用 `admin-a` 或 `admin-b` 登录。可在 A 店撤回一张商品图，换到顾问重新询问，再到 B 店检查隔离。重启不重置样本。
- 使用 `python integration/stack.py down` 停止联调实例。数据库卷、文件卷、内部网络和本地配置保留。再次启动沿用快照的程序版本和授权关系。要验证更新版本，使用新的克隆目录及端口。不建议删除凭据目录后继续复用旧卷。

本命令专门用于合成数据的跨服务验收，固定为 offline 以便无外部模型依赖地复现结果。使用真实资料时请回到各项目独立部署，启用 HTTPS、生产模式、按环境发放和轮换的凭据、正式模型与独立备份策略。
