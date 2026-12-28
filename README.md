# 智能商品顾问

从一个商品问题追到对应知识、图片、视频时间点和有效报价。客服可以接手无依据的问题，运营可以调价、发布说明并回放顾客反馈。

[查看实机操作视频 · 26.0 秒](docs/media/walkthrough.mp4)　[快速启动](docs/QUICKSTART.md)　[接口清单](docs/API.md)　[工程实现](docs/ENGINEERING.md)　[验收记录](docs/VERIFICATION.md)

![智能商品顾问的操作工作台](docs/media/overview.png)

## 运行自己的实例

需要 Linux、Bash、Docker Engine 和 Compose 插件、Buildx、Python 3、OpenSSL、GNU coreutils 与 flock。使用能读取此私有仓库的 GitHub 账号。Docker 会构建前后端并准备 PostgreSQL，首次启用 CLI 时会下载本地模型。无需在宿主机安装 Node 或单独维护 PostgreSQL。

```bash
git clone https://github.com/along315/atlas-advisor.git
cd atlas-advisor
./scripts/atlas.sh up
./scripts/atlas.sh admin owner shop-a 管理员
./scripts/atlas.sh status
curl -fsS http://127.0.0.1:8616/health
```

打开 [本机工作台](http://127.0.0.1:8616/)，使用刚创建的账号和交互输入的口令登录。默认仅监听回环地址。远程部署需要 HTTPS 代理，按[正式部署与恢复](docs/QUICKSTART.md)初始化。

空店从「商品与定价」登记 SKU、币种和金额。在「知识与媒体」提交说明草稿，由审核身份发布，再启用商品。访客问价后用有效报价确认意向。完整步骤见开店手册。

[空店开通](docs/CATALOG.md) · [合成媒体](docs/samples/README.md) · [跨仓回归](integration/README.md)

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

[完整克隆与依赖说明](integration/README.md)包含兄弟仓库批量克隆脚本和 11 项进程回归。把 11 个仓库并排放在同一目录中，准备好本仓 Python 3.12 依赖和 Docker 后，可在本仓执行下面的命令。脚本只在独立快照初始化合成样本，模型固定为 offline。各服务保留自己的数据库、凭据和代码版本。首次启动与检查须输入同一份新口令。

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
| 专项依赖 | 混合检索、媒体 Range、aiortc、WebRTC、报价版本与幂等意向单 |
| 模型 | Ollama CLI 默认使用 `qwen2.5:3b`，也支持兼容 Chat Completions 的 AppKey |
| 发布 | Docker 多阶段构建、非 root 运行、Compose 健康检查、GitHub Actions |

```mermaid
flowchart LR
    A["咨询与权限核验"] --> B["检索知识和媒体、独立核价"] --> C["明确确认、工单与回放"]
    B --> D["本店业务记录与审计"]
```

独立模式让 CLI 或 AppKey 选择表达风格，事实正文来自已审知识，报价来自独立定价事务。connected 模式经 P04、P05 等服务协作。模型超时后只能引用已有的审核事实或转人工。

模型参数存放在本机 `runtime.env`。使用 AppKey 时，先执行 `./scripts/atlas.sh init --mode appkey --model 模型名`，通过安全编辑器设置 `ATLAS_LLM_BASE_URL` 和 `ATLAS_LLM_APPKEY`，再执行 `./scripts/atlas.sh up`。已有实例直接编辑原配置。禁止提交密钥。详见[模型接入和失败语义](docs/MODELS.md)。

## 执行脚本

| 命令 | 作用 |
|---|---|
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

订单是可追踪的购买意向，未接支付扣款、仓储履约或物流。RTC 回环和模拟丢包不代表公网弱网表现。真实语音设备、ASR、TTS 及正式用户身份源仍需单独接入。

- [产品目标与权限](docs/PRODUCT.md) · [分项验收设计](docs/DELIVERY.md) · [前端版本说明](web/docs/features/README.md)
- [后端版本与建库](versions/f-261228-atlas-advisor/update.md) · [OpenAPI 文件](docs/openapi.json) · [运维手册](docs/OPERATIONS.md)
- 可选关联仓库　[智能体安全审计](https://github.com/along315/atlas-agentsafety) · [对话数据工坊](https://github.com/along315/atlas-conversations) · [智能体评测](https://github.com/along315/atlas-evals) · [工具运行时](https://github.com/along315/atlas-harness) · [模型治理网关](https://github.com/along315/atlas-gateway) · [多模态素材库](https://github.com/along315/atlas-assets) · [模型训练与对齐](https://github.com/along315/atlas-tuning)
- 实现参考　[hnswlib](https://github.com/nmslib/hnswlib) · [aiortc](https://github.com/aiortc/aiortc)。具体采用范围和取舍见[工程说明](docs/ENGINEERING.md)。
