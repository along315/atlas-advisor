# f-261228-atlas-advisor · 智能商品顾问

从一个商品问题追到对应知识、图片、视频时间点和有效报价。客服可以接手无依据的问题，运营可以调价、发布说明并回放顾客反馈。

## 首次部署

使用 [Compose 脚本](../../docs/QUICKSTART.md) 时空库可自动建表。需要分离建表权限的正式环境可先由数据库管理员准备独立 PostgreSQL 17、vector 扩展和应用角色。再由目标表所有者在空库执行下列 SQL 文件。命令通过本机 libpq 的 PGHOST、PGDATABASE、PGUSER 和受限凭据文件选择目标。

```bash
psql -X -v ON_ERROR_STOP=1 -f versions/f-261228-atlas-advisor/ddl.sql
python -m app.schema_check
```

运行检查前将 `DATABASE_URL` 设置为同一数据库的 SQLAlchemy 连接地址。核对成功后设置 `ATLAS_BOOTSTRAP_SCHEMA=0`。SQL 文件与自动建表二选一。脚本以事务执行，遇到已存在的表会停止，不能用于覆盖旧库。应用首次启动时第三方组件可另行维护自身的检查点结构。

## 业务初始化与升级

顾问显示回答生成方式和引用依据。模型异常、引文不符、报价超时和知识撤回有独立处理。本机可用 sherpa-onnx 接入识别与语音合成。购买意向不会扣款、发货。正式语音需获授权的模型、明确告知、设备和实际网络验收。

从 `f5bd087441` 更新时，先在隔离副本执行 `./scripts/verify-release.sh upgrade`。具体见[数据迁移与回退](../../docs/UPGRADE.md)。更新后需重新登录。首次运行自己的商品请按 [README](../../README.md) 操作，合成样本只允许独立演练空库。

[接口结构](../../docs/API.md) · [业务复核](../../docs/BUSINESS_REVIEW.md) · [页面复核](../../docs/FRONTEND_REVIEW.md) · [实测与限制](../../docs/VERIFICATION.md)
