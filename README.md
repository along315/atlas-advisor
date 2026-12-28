# 智能商品顾问

从一个商品问题追到对应知识、图片、视频时间点和有效报价。客服可以接手无依据的问题，运营可以调价、发布说明并回放顾客反馈。

[查看实机操作视频 · 20.0 秒](docs/media/walkthrough.mp4)　[五轮复审与复验](docs/RELEASE.md)　[快速启动](docs/QUICKSTART.md)　[接口清单](docs/API.md)　[工程实现](docs/ENGINEERING.md)　[验收记录](docs/VERIFICATION.md)

![智能商品顾问的操作工作台](docs/media/overview.png)

## 运行自己的实例

需要 Linux、Bash、Docker Engine 和 Compose 插件、Buildx、Python 3、OpenSSL、GNU coreutils 与 flock。公开仓库可以直接克隆。Docker 会构建前后端并准备 PostgreSQL，首次启用 CLI 时会下载本地模型。无需在宿主机安装 Node 或单独维护 PostgreSQL。

```bash
git clone https://github.com/along315/atlas-advisor.git
cd atlas-advisor
./scripts/atlas.sh up
./scripts/atlas.sh admin owner shop-a 管理员
./scripts/atlas.sh status
curl -fsS http://127.0.0.1:8616/health
```

打开 [本机工作台](http://127.0.0.1:8616/)，使用刚创建的账号和交互输入的口令登录。默认仅监听回环地址。远程部署需要 HTTPS 代理，按[正式部署与恢复](docs/QUICKSTART.md)初始化。

## 用自己的商品走完一次咨询和意向确认

1. 运营或管理员进入「商品与定价」→「登记新商品」，编码填 `GARDEN-PASS`，名称填“植物园通行证”，币种选 CNY，金额填 `68.01`，勾选「允许报价」后登记。
2. 独立模式在「知识与媒体」→「新增商品知识」中选中该商品，录入“植物园通行证如何激活？”和“在植物园入口扫码激活。”。保存后由审核员或管理员「审核发布」。联动模式在 P02 发布同店同商品知识，展示图和视频另由 P08 审核。
3. 用同店访客登录。若只有管理员，可先运行 `./scripts/atlas.sh account create guest-garden shop-a visitor 访客` 并按提示设口令，店铺参数应与管理员一致。在「商品咨询」选中通行证，发送“植物园通行证如何激活，多少钱？”。核对来源中的扫码说明和独立的 CNY 68.01 报价卡。默认文字 CLI 只参与表达，价格来自店铺定价记录。
4. 在报价卡点「确认意向」，核对商品和金额再提交。若价格变化，先确认新报价。到「意向单」按编号查回本人记录，重复点击前先检查是否已登记。这里只记录购买意向，不会扣款或发货。

[空店开通](docs/CATALOG.md) · [合成媒体](docs/samples/README.md) · [跨仓回归](integration/README.md)

[空库跨仓用例](integration/FRESH_CHAIN.md)

## 证据约束回答与本机语音

顾问显示回答生成方式和引用依据。模型异常、引文不符、报价超时和知识撤回有独立处理。本机可用 sherpa-onnx 接入识别与语音合成。

购买意向不会扣款、发货。正式语音需获授权的模型、明确告知、设备和实际网络验收。

[业务复核](docs/BUSINESS_REVIEW.md) · [页面复核](docs/FRONTEND_REVIEW.md) · [部署与账号](docs/DEPLOYMENT_REVIEW.md) · [升级和回退](docs/UPGRADE.md) · [就绪检查](docs/READINESS.md)

下图来自本机 HTTPS 配置，使用独立空库创建管理员后登录。没有导入演练数据。部署时先用 `/health` 确认进程存活，再检查 `/ready` 和管理员接口 `/api/admin/readiness`。上游凭据及模型效果另行验收。

![智能商品顾问首次登录](docs/media/production.png)

## 复现视频中的案例

在另一份全新克隆的仓库目录里运行下面的命令。若本机已运行当前项目，先停止前一实例或在首次启动时加上 `--port 新端口`。样本只写入全新的本机验收库，不能导入已经创建管理员的实例。

```bash
./scripts/atlas.sh up --offline
./scripts/atlas.sh seed --prompt
./scripts/atlas.sh status
```

用 `admin-a` 和刚设置的样本口令登录。B 店账号为 `admin-b`，两店数据彼此隔离。录制使用合成数据和显式离线的模型配置。录制使用 P01、P02、P04、P05、P08 联调服务。单仓亦可用本地资料和报价，追踪步骤会相应减少。

1. 新建会话并选择「远行服务包」，点击「了解服务内容」，发送「里面有几份指南？能看看图和讲解视频吗？今天多少钱？」
2. 查看资料来源、商品图、讲解视频和独立报价卡。打开「咨询追踪」，核对工具步骤与报价快照。
3. 点击「确认意向」，在模拟下单窗口核对金额，提交并查看列表回读结果。

录制只登记合成商品的购买意向，不修改商品定价，不触发扣款。价格发生变化时停止提交。

[打开或下载 MP4](docs/media/walkthrough.mp4) · [重跑浏览器场景](e2e/README.md)

![智能商品顾问的案例结果](docs/media/result.png)

## 启动十一仓联调

[完整克隆与依赖说明](integration/README.md)包含兄弟仓库批量克隆脚本和 18 项进程回归，其中 7 项从没有业务样本的双店空库开始。详见[空店验收](integration/FRESH_CHAIN.md)。把 11 个仓库并排放在同一目录中，准备好本仓 Python 3.12 依赖和 Docker 后，可在本仓执行下面的命令。脚本只在独立快照初始化合成样本，模型固定为 offline。各服务保留自己的数据库、凭据和代码版本。首次启动与检查须输入同一份新口令。

```bash
python integration/stack.py init --base-port 18600
python integration/stack.py up
python integration/stack.py check
```

打开 [联调工作台](http://127.0.0.1:18606/)，使用 `admin-a` 登录。检查会发起一次真实 HTTP 咨询，核对已审知识、图片、125 秒的视频片段和独立报价。停止时运行 `python integration/stack.py down`，保留数据卷。联调快照不会随原目录修改自动更新，正式上线请按各仓独立的生产部署说明配置。

## 技术栈与调用链

| 层次 | 实现 |
|---|---|
| 浏览器 | React 19、TypeScript、Vite、Node.js 22 构建，依赖见 [package-lock.json](web/package-lock.json) |
| 应用 | Python 3.12、FastAPI、SQLAlchemy、psycopg、httpx、Argon2，会话与页面同源 |
| 数据 | PostgreSQL 17、pgvector，独立数据库与文件卷。SQLite 用于隔离回归 |
| 专项依赖 | 混合检索、媒体 Range、aiortc、WebRTC、sherpa-onnx、报价版本与幂等意向单 |
| 模型 | Ollama CLI 默认使用 `qwen2.5:3b`，也支持兼容 Chat Completions 的 AppKey |
| 发布 | Docker 多阶段构建、非 root 运行、Compose 健康检查、GitHub Actions |

```mermaid
flowchart LR
    A["咨询与权限核验"] --> B["检索知识和媒体、独立核价"] --> C["明确确认、工单与回放"]
    B --> D["本店业务记录与审计"]
```

独立模式用 CLI 或 AppKey 基于已审知识组织正文并核对引用，报价来自独立定价事务。connected 模式经 P04、P05 等服务协作。模型超时后只能引用已有的审核事实或转人工。

模型参数存放在本机 `runtime.env`。使用 AppKey 时，先执行 `./scripts/atlas.sh init --mode appkey --model 模型名`，通过安全编辑器设置 `ATLAS_LLM_BASE_URL` 和 `ATLAS_LLM_APPKEY`，再执行 `./scripts/atlas.sh up`。已有实例直接编辑原配置。禁止提交密钥。详见[模型接入和失败语义](docs/MODELS.md)。

## 执行脚本

| 命令 | 作用 |
|---|---|
| `./scripts/verify-release.sh fresh` | 用正式配置从版本 SQL 建立独立空库，检查两店权限、会话与本仓业务 |
| `./scripts/verify-release.sh upgrade` | 通过 Git 历史恢复上版结构，带数据升级并执行相同检查 |
| `./scripts/atlas.sh account create editor shop-a operator 运营` | 交互创建独立岗位账号 |
| `./scripts/atlas.sh account revoke editor shop-a operator` | 撤销该账号已有会话 |
| `./scripts/atlas.sh config` | 校验配置，不输出完整密钥 |
| `./scripts/atlas.sh test` | 构建页面并在隔离容器中运行后端测试 |
| `./scripts/atlas.sh logs app` | 查看近期应用日志 |
| `./scripts/atlas.sh backup` | 短暂停止业务，备份数据库和文件卷 |
| `./scripts/atlas.sh restore 备份目录 restore-check` | 在新项目和空卷里恢复，不覆盖原实例 |
| `./scripts/atlas.sh down` | 停止本仓容器，保留数据卷 |

直接开发可先安装[系统依赖](docs/OPERATIONS.md)，再运行以下命令。前端构建结果由 FastAPI 托管。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
(cd web && npm ci && npm run build)
```

## 交付范围

订单是可追踪的购买意向，未接支付扣款、仓储履约或物流。RTC 回环和模拟丢包不代表公网弱网表现。本地识别与合成需安装权重，真实语音设备及正式用户身份源仍需验证。

- [产品目标与权限](docs/PRODUCT.md) · [分项验收设计](docs/DELIVERY.md) · [前端版本说明](web/docs/features/README.md)
- [后端版本与建库](versions/f-261228-atlas-advisor/update.md) · [OpenAPI 文件](docs/openapi.json) · [运维手册](docs/OPERATIONS.md)
- 可选关联仓库　[智能体安全审计](https://github.com/along315/atlas-agentsafety) · [对话数据工坊](https://github.com/along315/atlas-conversations) · [智能体评测](https://github.com/along315/atlas-evals) · [工具运行时](https://github.com/along315/atlas-harness) · [模型治理网关](https://github.com/along315/atlas-gateway) · [多模态素材库](https://github.com/along315/atlas-assets) · [模型训练与对齐](https://github.com/along315/atlas-tuning)
- 实现参考　[hnswlib](https://github.com/nmslib/hnswlib) · [aiortc](https://github.com/aiortc/aiortc)。具体采用范围和取舍见[工程说明](docs/ENGINEERING.md)。
