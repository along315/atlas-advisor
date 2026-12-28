# 从空库复验双店咨询与数据回流

[七项新场景](test_fresh_chain.py)覆盖 11 个仓库。各场景使用独立临时目录，只创建身份和表结构，跳过所有仓库的 `domain.seed`。商品、知识、媒体、工单和评测用例全部通过业务接口提交。新场景与[原有旅行商品回归](test_connected.py)互不依赖。

## 运行方式

按[联调环境说明](README.md)准备同级仓库和各自的开发依赖。从 `atlas-advisor` 根目录运行，使用 Python 3.12、FFmpeg、ffprobe 和中文字体。场景需要本地 Unix 套接字和临时文件写权限。

```bash
export PYTHONDONTWRITEBYTECODE=1
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
python -m pytest -p no:cacheprovider -q --tb=short integration/test_fresh_chain.py
python -m pytest -p no:cacheprovider -q --tb=short integration/test_connected.py
```

低内存环境按单项串行运行。以下命令只启动反向跨店测试用到的 6 个服务。若共享宿主机同时在构建容器或运行模型，建议等资源恢复后再跑。单一场景仍需同时运行其真实对端。

```bash
python -m pytest -p no:cacheprovider -q --tb=short \
  integration/test_fresh_chain.py::test_reverse_isolation_with_denial_trace_and_unchanged_shop
```

测试工作进程使用独立 SQLite 文件、随机口令与逐对逐店签发的服务令牌。服务间通过本机 Unix 套接字发送 HTTP 请求。未注册目标在测试传输器被拒绝。P04 通过 P05 选择工具，P10 通过 P05 组卷，P05 使用离线适配器。测试过程中无需接入个人账号、商业密钥或外部模型。任务完成或中止后回收本次临时集群。

## 场景与判据

| 单项名称 | 覆盖 | 可以复核的结果 |
| --- | --- | --- |
| `test_first_import_review_export_and_live_answer` | E01、E02、E05 | 向 P02 真实上传 6 个消息库与通讯录。6 条记录中首次写入 5 条，重复一条，生成两份待审稿。第二次新增原文和稿件均为零。管理员能回查原文，工作区看不到邮箱及旧价。六种导出的内容均只来自批准稿。P06 与 P04 读取发布后的指南，撤稿后新咨询转人工。 |
| `test_custom_sku_updates_media_and_durable_confirmation` | E03、E04、E05、E08 | A、B 店同编码 `ORBIT-KIT`。A 店先有五份指南和 CNY 1,743.29 报价，图片与视频取自 P08。视频锚点为 37.5 秒。知识修订为七份、价格改为 CNY 1,837.59 并撤图，B 店的九份及 CNY 2,719.23 保持不变。旧卡需重确认，新卡重放与重启后重试都只产生一笔意向。 |
| `test_reverse_isolation_with_denial_trace_and_unchanged_shop` | E06 | B 店先预热实际下载和咨询，A 店随后使用同编码、同问题和 B 店资源编号。核对检索、媒体、工具、会话、报价及追踪拒绝，检查无缓存、无正文和资源标识泄漏，比较 B 店前后业务快照与媒体字节。 |
| `test_quote_deadline_then_expert_approval_and_withdrawal` | E07 | 在实际核价 SQL 读取前增加一次超过业务时限的等待。检查超时工单、无旧价和下一轮重新报价。无资料问题经过 P06 审核和 P02 再审后首次可用，撤稿后重新转人工。 |
| `test_feedback_case_keeps_original_sku_across_replay` | E09 | 在反馈送审前将相同会话切换到 `LUNA-FOLD`。P03 向 P06 回放原商品问题，P05 判定。草稿时实际五份、期望七份，正式发布后命中七份。比较同一案例摘要、不同运行追踪、工具步骤及来源版本 1 与 2。单项成功不通过整套门禁。 |
| `test_creation_and_clip_feedback_require_independent_review` | P07、P08、P09、P02 | P07 只采用第二张图。P08 未审不能回流，批准后进入 P02 待审。P09 上传真实音轨与人工字幕，任务及反馈均重放。核对新商品归属、投递次数、跨店隐藏和未发布状态。 |
| `test_fresh_exam_and_training_invalidate_the_same_article` | P02、P05、P10、P11 | 新稿与另一商品并存，按商品筛选 P10 题源和 P11 训练快照。对照 OpenAI JSONL、ShareGPT 和 DPO，撤稿后无需先同步，旧源不能再次出卷或开训。 |

## 证据边界

- 反向隔离的第一笔请求是 A 店浏览器向 P06 请求 B 店媒体。P06 丢弃浏览器指定的追踪号，将服务端签发的 `X-Atlas-Trace-ID` 透传给 P08。测试再使用同一标识与经授权的 P06 服务身份分别请求 P02 跨店检索、P04 越权工具记录。四仓按追踪号检索 `access.denied`，比对各自独立的 `X-Request-ID`、路由模板和状态码。后两笔是相关的独立请求，不能解释成单次下载自然触发全部检索。
- 测试只在出站模型调用前记录 `clean` 或 `leak`。价格检测覆盖原合成金额、新案例的整数分、两位小数展示值和结构化价格字段。没有对任意表达形式或第三方日志作保证。
- P09 对并发上传限流。原请求已成功，重放碰到 429 时，仅当服务端明确返回 1 至 5 秒的整数 `Retry-After` 才按原业务编号与原文件再试一次。再次限流或其他错误按失败处理，成功后仍检查回执及下游投递次数。
- P08 会清除媒体元数据和重编码片段。Range 断言对照访客获准下载的文件及长度。原始样本用于验证传输与时码，画面内容没有作为星图领域识别证据。P09 手工输入了时间轴字幕，没有调用外部 ASR。
- 慢读通过测试进程的 SQLAlchemy 事件在目标核价读取前延迟一次。应用计时器、数据库查询结果、工单和报价逻辑保持原样。重启后另用只读 SQLite 连接核验意向表和确认请求表。没有支付、真实履约、生产锁等待或性能承诺。
- 上述结果只能说明本机合成场景。生产 PostgreSQL、高并发、外部模型、真实硬件与语音、真实训练或业务转化需分别验证。
