# HTTP 接口索引

以下列表从应用路由生成。参数、请求结构和响应类型请导入 [OpenAPI 文档](openapi.json)。接口按会话授权，未登录返回 401，无操作权限时返回 403。浏览器修改请求须来自允许的来源，凭据不要放入 URL。

| 方法 | 路径 | 处理说明 |
|---|---|---|
| GET | `/health` | 无参数，检查数据库连通性后返回状态字典，数据库异常使探针失败 |
| POST | `/api/auth/login` | 校验 Login、Request 来源和 Session，给 Response 设置 Cookie，返回身份字典，失败抛 401 或 429 |
| POST | `/api/auth/logout` | 从 Request 读取令牌，在 Session 和 Response 同时撤销，返回状态字典，数据库异常回滚 |
| GET | `/api/auth/me` | 返回 Actor 身份字典，身份缺失由依赖抛 401 |
| GET | `/api/audit` | 按 Actor 店铺从 Session 分页读取审计，整数 limit 和 offset 限制范围，可选追踪串筛选；返回字典，越权或参数无效抛 HTTPException |
| GET | `/ready` | 接收 Request，仅返回包含 ready 布尔值的 JSONResponse，未就绪为 503，无预期异常 |
| GET | `/api/admin/readiness` | 按 Request 与已认证管理员 me（Actor）实时核验本店，返回字典，未登录或越权由依赖抛 HTTPException |
| GET | `/api/knowledge` | 按事务、运营或审核身份读取本地工作区，返回知识字典，数据库异常向上传递 |
| POST | `/api/knowledge` | 根据问题草稿、事务和运营身份新建待审知识，返回字典，越权或危险文本抛 HTTPException |
| POST | `/api/knowledge/{key}` | 按 str 主键、草稿、事务与运营身份保存修订，返回工作区行，非法或冲突抛 HTTPException |
| POST | `/api/knowledge/{key}/publish` | 按知识号 str、旧版本、事务与审核身份发布，返回新知识行，无草稿或冲突抛 HTTPException |
| GET | `/api/media` | 按事务和管理身份列出本店媒体，返回字典，数据库异常向上传递 |
| POST | `/api/media/{key}` | 按媒体号 str、可用性、事务和运营身份撤回或恢复，返回行，越权冲突抛 HTTPException |
| GET | `/api/media/{origin}/{key}` | 用来源、引用号字符串、数据库、身份和可选 Range 读取媒体，返回受权响应，失效或非法范围抛 HTTPException |
| GET | `/api/tickets` | 按 Session 与 Actor 裁剪工单列表，返回字典，访客看不到待审答复，数据库异常向上传递 |
| POST | `/api/tickets/{key}/claim` | 以 str 工单号、版本、会话和客服身份领取十五分钟，返回工单，竞争抛 HTTPException |
| POST | `/api/tickets/{key}/reply` | 以工单号 str、答复、会话和客服身份提交待审答案，返回工单，冲突抛 HTTPException |
| POST | `/api/tickets/{key}/review` | 用工单号 str、审核决定、事务和审核身份处理待审答复，返回工单，过期或对端失败抛 HTTPException |
| POST | `/api/messages/{key}/feedback` | 按 str 本轮标识、意见、事务和本人身份登记反馈，返回结果，异参重放或越权抛 HTTPException |
| GET | `/api/feedback` | 按 Session 和管理身份 Actor 返回本店反馈字典，数据库异常向上传递 |
| POST | `/api/feedback/{key}/send` | 审核员以 str 反馈号、事务与身份将有效样本送 P02 或 P03，返回去重回执，外部失败抛 HTTPException |
| GET | `/api/prompts` | 以 Session 与管理身份 Actor 返回最近提示版本字典，数据库失败向上传递 |
| POST | `/api/prompts` | 按候选、事务和提报身份申请下一版本，返回草稿，非法反馈或未初始化抛 HTTPException |
| POST | `/api/feedback/{key}/candidate` | 按差评编号 str、Session 和提报人 Actor 将可解释的质量问题转为受控草稿，返回版本字典，越权或证据不足抛 HTTPException |
| POST | `/api/prompts/{key}/test` | 以提示号 str、Session、管理 Actor 和可选商品号 str 复测，返回含证据的候选，非法状态或竞争抛 HTTPException |
| POST | `/api/prompts/{key}/activate` | 按提示号 str、事务和审核身份发布已测候选或人工回退，返回在线版本，越权或竞争抛 HTTPException |
| POST | `/api/experiments/retrieval` | 按事务、管理身份和商品号 str 对固定知识快照做对照，返回实测字典，空语料抛 HTTPException |
| GET | `/api/metrics` | 用事务和管理身份统计本店最近一千轮，返回实测分位和分母，缺测留空，数据库异常向上传递 |
| POST | `/api/prompts/import/pilot` | 按 ImportVersion、Session 与提报人 Actor 读取已绑定 PromptPilot 任务，返回草稿字典，非匹配或超时抛 HTTPException |
| POST | `/api/experiments/prompt` | 按数据库、管理身份及商品字符串运行有序证据和预算对照，返回样本级报告，无批准语料抛 HTTPException |
| POST | `/api/experiments/network` | 接受网络参数、数据库与管理身份，返回本次本地实验字典，数据库异常向上传递 |
| POST | `/api/messages/{key}/timing` | 按本轮号 str、客户端观测、事务和本人身份补充延迟，返回时刻字典，重复篡改抛 HTTPException |
| POST | `/api/voice/offer` | 用 SDP 请求、HTTP 上下文、数据库和身份协商限时 WebRTC，返回应答字典，未授权、不可用或信令错误抛 HTTPException |
| GET | `/api/voice/capabilities` | 对当前登录 Actor 返回可用语音能力字典，不显示目录或服务凭证，未登录由依赖抛 HTTPException |
| POST | `/api/voice/consult` | 用 Request、Actor、Session、请求号和授权类别 str 及可选商品会话号 str 返回咨询字典，输入超限或服务失败抛 HTTPException |
| POST | `/api/messages/{key}/speech` | 按消息号 str、Request、Actor 返回禁止缓存的 WAV 响应，越权、引用过期、额外输入或合成错误抛 HTTPException |
| GET | `/api/products` | 按 Session 和 Actor 读取商品列表，访客无预览价，返回字典，数据库异常向上传递 |
| POST | `/api/products` | 正式登记商品，首个商品同时安装固定基线 |
| POST | `/api/products/{sku}/price` | 按商品字符串、调价请求、事务和运营身份变更价格，返回新版本，冲突或越权抛 HTTPException |
| POST | `/api/chat` | 以 Chat 请求、数据库和身份完成咨询，返回持久化答复，重复冲突、撤销或无权访问抛 HTTPException |
| GET | `/api/sessions` | 用数据库及登录身份读取最近的本人会话，返回字典，数据库异常向上传递 |
| GET | `/api/sessions/{key}/messages` | 按 str 会话号、数据库和委托身份返回最近五十轮，越权抛 HTTPException |
| GET | `/api/traces/{trace_id}` | 按 str 追踪号、事务和身份取本人执行轨迹，返回脱敏字典，无权限抛 HTTPException |
| POST | `/api/chat/{request_id}/cancel` | 用 str 原请求号、事务和身份中止运行中的本人轮次，返回终态，冲突抛 HTTPException |
| GET | `/api/chat/{request_id}/events` | 按请求号、事务、本人身份及查询或头部序号恢复事件流，返回 SSE，不可见抛 HTTPException |
| DELETE | `/api/sessions/{key}` | 以 str 会话号、事务及本人身份注销会话并清空轮次正文，返回删除数量，越权抛 HTTPException |
| POST | `/api/orders/confirm` | 用确认请求、数据库和本人身份复核定价后写入唯一意向，返回结果，越权、故障或切换商品抛 HTTPException |
| GET | `/api/orders` | 按数据库和本人身份读取意向单列表，返回字典，数据库异常向上传递 |
