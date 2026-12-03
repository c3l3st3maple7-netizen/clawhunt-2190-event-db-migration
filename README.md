# S3-MINI-046 活动报名域数据表：报名、电子票、签到模型与迁移

会员空间平台 · 会员小程序 v1 · 活动报名链路的三张业务表：SQLAlchemy 2 模型 + Alembic 迁移（含 downgrade），
以及状态枚举、约束单元测试与字段/索引/约束说明。

- **不建 `events` 表**：活动主表由工作台活动管理侧维护，本单只用 `event_id` 引用；对方表在库里时迁移顺手补上
  `event_id` 外键，不在库里时留纯 `uuid` 列，因此本迁移在对方迁移 **之前或之后**都能应用（见「events 对接点」）。
- 全部 3 张表含 7 个统一字段（`id` UUID、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`）。
- 金额不涉及；`form_snapshot` 不存任何联系方式（校验函数递归检查任何层级，中英文写法都能识别：
  `phone`/`手机号`、`email`/`邮箱`、`wechat`/`微信`、`phoneNumber`/`phone_no` 等，并在模型赋值时即拒绝）。
- 虚拟测试数据，不含客户名称、不含真实个人信息。

## 本单遵循的平台约定

| 约定 | 本单的落实 |
| --- | --- |
| Python 3.11+ / SQLAlchemy 2 / Alembic / PostgreSQL 16（pgvector） | 模型用 SQLAlchemy 2 声明式（`Mapped` / `mapped_column`），迁移为 Alembic revision；实机验证在 PostgreSQL 16.2，离线 DDL 按 PostgreSQL 16 渲染。已验证版本见「已验证环境」 |
| 业务表 7 个统一字段 | 3 张表全部具备，类型固定（见下表与 `tests/test_data_conventions.py`） |
| 金额以「分」存整数 | 本单不涉及金额，无金额列 |
| 配置与密钥只从环境变量读取 | `migrations/env.py` 只读 `DATABASE_URL`（或 `-x url=`）；仓库内无 `.env`、无密钥、无密码 |
| 不得引入向境外发送数据的第三方 SDK | 运行期依赖只有 SQLAlchemy / Alembic / psycopg；无外呼网络、无 SDK；`test_delivery_contract.py` 会拦截 |
| 依赖其他工单的接口先用桩/mock 并在 README 写明对接点 | `events`、会员（S2-IAM）、企业（S2-CRM）都以 UUID 引用；`events` 在库里时迁移补上外键，其余用纯 UUID + 测试桩；对接点见「events 对接点」与「依赖工单对接点」两节 |
| FastAPI 服务层 | 本单是数据模型工单，不含服务层；`SignupStatus`/`CheckinMethod` 与 `app/models/validation.py` 供服务层直接调用 |

## 快速开始

```bash
pip install -r requirements.txt

# 1) 不装数据库也能跑：SQLite
DATABASE_URL=sqlite:///./poc.db alembic upgrade head
DATABASE_URL=sqlite:///./poc.db alembic downgrade base
DATABASE_URL=sqlite:///./poc.db alembic upgrade head
DATABASE_URL=sqlite:///./poc.db alembic check        # No new upgrade operations detected.
python -m pytest -q                                  # PostgreSQL 专用检查自动 skip

# 2) 客户环境（PostgreSQL 16）：一条命令跑完迁移往返 + 全套测试
#    ⚠️ 必须指向专用测试库：脚本会 TRUNCATE 三张表并 downgrade base
TEST_DATABASE_URL='postgresql+psycopg://user:pass@host:5432/dbname' sh scripts/verify_postgres.sh
```

## 交付清单

| 交付物 | 文件 |
| --- | --- |
| 3 个模型文件 | `app/models/signup.py`、`app/models/ticket.py`、`app/models/checkin.py` |
| 状态枚举定义 | `app/models/base.py`（`SignupStatus`、`CheckinMethod`、`EnumValue`） |
| 共用约定（7 个统一字段、GUID 类型） | `app/models/base.py`（`TenantMixin`、`GUID`） |
| 校验与票号生成 | `app/models/validation.py` |
| Alembic 迁移（含 downgrade） | `migrations/versions/31b663ebd386_event_signup_domain.py` |
| 模型与约束单元测试 | `tests/test_event_signup_domain.py`（AC1–AC4 与边界） |
| PostgreSQL DDL 离线断言 | `tests/test_postgres_ddl.py` |
| PostgreSQL 16 实机检查 | `tests/test_postgres.py` |
| README ↔ 数据库一致性 | `tests/test_readme_schema.py` |
| 一条命令的 PG 验证脚本 | `scripts/verify_postgres.sh` |
| CI（pgvector/pgvector:pg16） | `.github/workflows/postgres-verify.yml` |
| events 本地桩（不属于迁移） | `scripts/events_stub.sql` |
| 离线渲染的 PG DDL | `docs/postgres-ddl.sql` |

## 表结构

### event_signups（报名）

<!-- schema:event_signups -->
| 列 | 类型（PostgreSQL） | NULL | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `event_id` | uuid | NOT NULL | | 活动 id；对方表存在时迁移补 `fk_event_signups_event_id` 外键（见「events 对接点」） |
| `member_id` | uuid | NOT NULL | | 会员 id（S2-IAM 侧对象，本单不建外键） |
| `company_id` | uuid | NULL | | 会员企业 id（S2-CRM 侧对象，可空） |
| `status` | varchar(32) | NOT NULL | | `pending_review` / `confirmed` / `waitlisted` / `rejected` / `cancelled` |
| `waitlist_seq` | integer | NULL | | 候补序号，仅候补行使用 |
| `form_snapshot` | jsonb | NOT NULL | | 姓名、企业、职位与自定义问题答案快照；不含任何联系方式 |
| `review_note` | text | NULL | | 审核备注 |
| `reviewed_by` | varchar(64) | NULL | | 审核人（`varchar(64)` 与全平台 `created_by` 同类型，可放 UUID 字符串或服务账号名） |
| `reviewed_at` | timestamptz | NULL | | 审核时间 |
| `cancelled_at` | timestamptz | NULL | | 取消时间 |
| `cancel_reason` | text | NULL | | 取消原因 |
| `promoted_at` | timestamptz | NULL | | 候补转正时间 |
| `id` | uuid | NOT NULL | `gen_random_uuid()`（迁移设置；ORM 侧默认 `uuid4`） | 主键 |
| `org_id` | uuid | NOT NULL | | 组织（多租户隔离） |
| `site_id` | uuid | NOT NULL | | 站点 |
| `created_at` | timestamptz | NOT NULL | `now()` | 创建时间 |
| `created_by` | varchar(64) | NOT NULL | `'system'` | 创建者 |
| `updated_at` | timestamptz | NOT NULL | `now()` | 更新时间（ORM `onupdate`） |
| `deleted_at` | timestamptz | NULL | | 软删除时间 |
<!-- /schema:event_signups -->

<!-- constraints:event_signups -->
| 名称 | 种类 | 定义 |
| --- | --- | --- |
| `event_signups_pkey` | PRIMARY KEY | `(id)` |
| `ck_event_signups_status` | CHECK | `status IN ('pending_review','confirmed','waitlisted','rejected','cancelled')` |
| `uq_event_signups_active` | 部分唯一索引 | `(event_id, member_id) WHERE status IN ('pending_review','confirmed','waitlisted') AND deleted_at IS NULL` |
| `ix_event_signups_event_status_seq` | INDEX | `(event_id, status, waitlist_seq)` |
| `ix_event_signups_member_id` | INDEX | `(member_id)`（小程序「我的报名」） |
| `ix_event_signups_org_id` | INDEX | `(org_id)`（多租户过滤） |
<!-- /constraints:event_signups -->

`uq_event_signups_active` 是本单的核心规则：同一会员对同一活动只能有一条**有效**报名。
已取消（`cancelled`）、未通过（`rejected`）或软删除的行不占名额，因此可以再次报名；两条并发提交由数据库唯一索引拦截，
不是靠应用层先查后写。

### event_tickets（电子票）

<!-- schema:event_tickets -->
| 列 | 类型（PostgreSQL） | NULL | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `signup_id` | uuid | NOT NULL | | 报名 id（外键 `event_signups.id`，一人一票） |
| `ticket_no` | varchar(12) | NOT NULL | | 12 位大写字母数字票号（唯一） |
| `token_version` | integer | NOT NULL | `1` | 作废重签时 +1；旧二维码凭版本号失效 |
| `issued_at` | timestamptz | NOT NULL | `now()` | 发票时间 |
| `revoked_at` | timestamptz | NULL | | 作废时间 |
| `id` | uuid | NOT NULL | `gen_random_uuid()`（迁移设置；ORM 侧默认 `uuid4`） | 主键 |
| `org_id` | uuid | NOT NULL | | 组织 |
| `site_id` | uuid | NOT NULL | | 站点 |
| `created_at` | timestamptz | NOT NULL | `now()` | 创建时间 |
| `created_by` | varchar(64) | NOT NULL | `'system'` | 创建者 |
| `updated_at` | timestamptz | NOT NULL | `now()` | 更新时间（ORM `onupdate`） |
| `deleted_at` | timestamptz | NULL | | 软删除时间 |
<!-- /schema:event_tickets -->

<!-- constraints:event_tickets -->
| 名称 | 种类 | 定义 |
| --- | --- | --- |
| `event_tickets_pkey` | PRIMARY KEY | `(id)` |
| `fk_event_tickets_signup_id` | FOREIGN KEY | `(signup_id) → event_signups (id)` |
| `uq_event_tickets_signup_id` | UNIQUE | `(signup_id)` |
| `uq_event_tickets_ticket_no` | UNIQUE | `(ticket_no)` |
| `ck_event_tickets_ticket_no_length` | CHECK | `length(ticket_no) = 12` |
| `ck_event_tickets_ticket_no_case` | CHECK | `ticket_no = upper(ticket_no)` |
| `ck_event_tickets_ticket_no_charset` | CHECK（PostgreSQL 专用） | `ticket_no ~ '^[A-Z0-9]{12}$'` |
| `ck_event_tickets_token_version` | CHECK | `token_version >= 1` |
| `ix_event_tickets_org_id` | INDEX | `(org_id)` |
<!-- /constraints:event_tickets -->

票号的后两条 CHECK 是分开的：`length` 与 `upper` 在 PostgreSQL 和 SQLite 上都能建，
`~` 是 PostgreSQL 语法，只在客户环境（迁移里判断 dialect 后 `ALTER TABLE ... ADD CONSTRAINT`）追加，
所以部署库里连标点符号也进不来。

### event_checkins（签到）

<!-- schema:event_checkins -->
| 列 | 类型（PostgreSQL） | NULL | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `event_id` | uuid | NOT NULL | | 活动 id；对方表存在时迁移补 `fk_event_checkins_event_id` 外键（现场统计按活动查） |
| `signup_id` | uuid | NOT NULL | | 报名 id（外键，唯一 = 一人一次签到） |
| `ticket_id` | uuid | NULL | | 所验电子票（外键，可空：手动补签可无票） |
| `method` | varchar(16) | NOT NULL | | `qr` / `manual` |
| `operator_id` | varchar(64) | NULL | | 签到员工 id |
| `checked_in_at` | timestamptz | NOT NULL | `now()` | 签到时间 |
| `device_note` | varchar(200) | NULL | | 设备备注（闸机号、离线补签原因） |
| `id` | uuid | NOT NULL | `gen_random_uuid()`（迁移设置；ORM 侧默认 `uuid4`） | 主键 |
| `org_id` | uuid | NOT NULL | | 组织 |
| `site_id` | uuid | NOT NULL | | 站点 |
| `created_at` | timestamptz | NOT NULL | `now()` | 创建时间 |
| `created_by` | varchar(64) | NOT NULL | `'system'` | 创建者 |
| `updated_at` | timestamptz | NOT NULL | `now()` | 更新时间（ORM `onupdate`） |
| `deleted_at` | timestamptz | NULL | | 软删除时间 |
<!-- /schema:event_checkins -->

<!-- constraints:event_checkins -->
| 名称 | 种类 | 定义 |
| --- | --- | --- |
| `event_checkins_pkey` | PRIMARY KEY | `(id)` |
| `fk_event_checkins_signup_id` | FOREIGN KEY | `(signup_id) → event_signups (id)` |
| `fk_event_checkins_ticket_id` | FOREIGN KEY | `(ticket_id) → event_tickets (id)` |
| `uq_event_checkins_signup_id` | UNIQUE | `(signup_id)` |
| `ck_event_checkins_method` | CHECK | `method IN ('qr','manual')` |
| `ix_event_checkins_event_checked_in` | INDEX | `(event_id, checked_in_at)`（现场签到看板） |
| `ix_event_checkins_org_id` | INDEX | `(org_id)` |
<!-- /constraints:event_checkins -->

`tests/test_readme_schema.py` 会解析上面这些表格，和模型 metadata 以及（在 PostgreSQL 上）`information_schema` /
`pg_indexes` / `pg_constraint` 逐列、逐约束比对：README 与迁移 DDL 不一致时测试失败。

## 验收标准对照

| 验收标准 | 用例 |
| --- | --- |
| 1. `upgrade head` → `downgrade -1` → 再 `upgrade head` 成功，`alembic check` 无新操作 | `test_ac1_migration_roundtrip`（SQLite 文件库上按验收原文跑 `upgrade head` → `downgrade -1` → `upgrade head`，再跑 `downgrade base` → `upgrade head` → `check`）；PG 上 `test_alembic_check_finds_no_new_operations_on_postgresql`、`test_downgrade_base_leaves_no_object_behind_and_upgrade_rebuilds_it`、`scripts/verify_postgres.sh` 第 2–5 步 |
| 2. 同会员同活动第二条 `confirmed` 触发唯一约束；已取消后可再报名 | `test_ac2_second_confirmed_signup_rejected`、`test_ac2_resignup_after_cancel_allowed`；另含 `pending_review` / `waitlisted` 各自拦截、`rejected` 不拦、软删除不拦、跨活动允许、跨会员允许，以及 PG 上**两条并发事务只有一条提交成功**的 `test_two_concurrent_submissions_leave_exactly_one_active_signup` |
| 3. `event_checkins` 同一 `signup_id` 二次插入失败 | `test_ac3_second_checkin_for_same_signup_fails`、`test_ac3_ticket_unique_per_signup_and_number`、`test_ac3_two_tickets_may_not_share_a_number`、`test_the_database_refuses_a_second_checkin_for_one_signup` |
| 4. 三张表均含 7 个统一字段；`form_snapshot` 样例不含 phone / email / wechat 键 | `test_ac4_three_tables_have_seven_unified_fields`（3 个模型参数化）、`test_ac4_form_snapshot_has_no_contact_keys`（8 个联系方式键各一条拒绝用例）、`test_ac4_contact_key_check_covers_chinese_and_camel_case_keys`、`test_ac4_contact_keys_are_found_when_nested`、`test_ac4_the_model_itself_refuses_a_snapshot_with_contact_fields`、`test_the_three_tables_carry_the_seven_unified_columns_in_the_catalogue`（PG 目录级） |

## events 对接点

`events`（活动主表）属于工作台活动管理侧的工单，本单**不建这张表**；`event_signups.event_id` 与
`event_checkins.event_id` 是 `uuid` 列，对方表在库里时由本迁移补上外键（`fk_event_signups_event_id`、
`fk_event_checkins_event_id`），不在库里时就是纯 `uuid`，等对方合入后一条 `ALTER` 加。规格原文是
「本单只建 event_id 外键引用；若对方迁移尚未合入，用最小桩表并在 README 写明对接点」，落实方式如下：

- **对方表已在库里**（对方迁移先合入，或本地/联调库跑过 `scripts/events_stub.sql`）：`alembic upgrade head`
  在同一个 revision 里 `ADD CONSTRAINT ... FOREIGN KEY (event_id) REFERENCES events (id)`，两条都建；此后数据库
  自己拒绝引用不存在活动的报名/签到（`test_event_id_becomes_a_foreign_key_once_the_events_table_exists` 实测）。
- **对方表还不在库里**：迁移照常成功，`event_id` 保持纯 `uuid`（不引用一张还不存在的表），随后用下面两条
  `ALTER TABLE` 追加即可（不改本单迁移）。
- **为什么不在迁移里建「最小桩表」**：桩表会让两种合并顺序都出事——本迁移先建桩表，对方再
  `CREATE TABLE events` 直接报 `relation already exists`；对方先建，本迁移的桩表又撞车。所以桩表只作为
  本地/联调夹具放在 `scripts/events_stub.sql`，迁移只做「表在就加外键」这一件事，任何顺序都不冲突。

对方 `events` 表合入后，若数据库里还没有这两条外键（本单迁移早于对方表落地），执行：

```sql
ALTER TABLE event_signups
  ADD CONSTRAINT fk_event_signups_event_id FOREIGN KEY (event_id) REFERENCES events (id);
ALTER TABLE event_checkins
  ADD CONSTRAINT fk_event_checkins_event_id FOREIGN KEY (event_id) REFERENCES events (id);
```

本地要连真实活动行做联调：`psql "$DATABASE_URL" -f scripts/events_stub.sql` 建桩表后再跑迁移，外键随迁移一起就位。

服务层还负责两条跨表不变量（数据库没有用复合外键强制，理由见下）：`event_checkins.event_id` 必须等于其
`signup_id` 所属活动的 id；`ticket_id` 非空时必须是同一 `signup_id` 的票。

## 依赖工单对接点（S2-IAM / S2-CRM）

本单不建会员、企业、员工表，也不加外键：这些工单的迁移可能先合入也可能后合入，本单不能把合并顺序变成自己的
前置条件。测试里直接用 UUID 充当这些对象的桩（`tests/conftest.py` 的 `ids`），不需要对方任何表存在。

| 本单字段 | 所属工单 | 对接约定 |
| --- | --- | --- |
| `event_signups.member_id`（签到行经 `signup_id` 关联到报名人） | S2-IAM（身份、角色与数据范围） | 会员 id，原生 `uuid`，与 S2-IAM 主键同值；本单不存姓名、手机号等身份信息，展示时由 S2-IAM 提供 |
| `event_signups.company_id` | S2-CRM（CRM 核心对象） | 会员企业 id，可空（个人会员或尚未归属企业），同样纯 `uuid` |
| `event_signups.reviewed_by`、`event_checkins.operator_id` | S2-IAM | 审核人 / 签到员工标识，`varchar(64)`，与全平台 `created_by` 同类型：既能放 UUID 字符串，也能放服务账号名 |
| `org_id`、`site_id` | 平台租户模型 | 每行必填；所有查询带 `org_id` 过滤（`ix_*_org_id`） |
| `events.id` | 工作台活动管理侧 | 见上一节；`event_id` 在对方表已存在时由迁移补上外键，否则纯 `uuid` + `ALTER` |

## 设计说明（评审可能会问的地方）

| 问题 | 决定与理由 |
| --- | --- |
| 为什么 `event_id` 的外键是「表在才建」 | 订单要求外键引用，但 `events` 的合并顺序不完全由本单决定：对方表已在库里时迁移当场加外键（`DO` 块内 `to_regclass` 判断），不在时不能引用一张不存在的表，留给 README 里那两条 `ALTER`。不在迁移里建桩表，两种合并顺序都不会撞车。 |
| 为什么不用 `CREATE TABLE IF NOT EXISTS events` 桩表 | Alembic 迁移里建对方的表，会让对方迁移失败；桩表放在 `scripts/events_stub.sql`，只给本地/联调。 |
| 为什么不用复合外键约束签到与报名/票的一致性 | 会让本单的迁移依赖两条业务链路的写序（手工补签、补票），集成期容易误伤；唯一性由数据库保证，一致性由服务层保证。 |
| 为什么 `form_snapshot` 是 NOT NULL | 报名快照是「谁以什么身份报的名」的审计依据，允许为空等于允许无来源报名。API 层必须在创建报名时写入快照。 |
| 为什么「不得含联系方式」没有做成 DB CHECK | 键名是业务规则（中英文两种写法、驼峰、嵌套层级），写进 DDL 既穷举不全，又会把中文拼写固化在迁移里；改为在模型赋值时递归校验（`validate_form_snapshot`，`tests/test_event_signup_domain.py` 有模型级用例）。绕过 ORM 的原始 SQL 写入不在模型控制范围，README 写明由接入方负责。 |
| 为什么 `waitlist_seq` 没有唯一约束 | 候补序号在转正、取消、补位时会被重排；唯一性会与重排冲突。顺序读取由 `(event_id, status, waitlist_seq)` 索引支持。 |
| 为什么 `status` 用 `varchar` + CHECK 而不是 PG `ENUM` 类型 | PG 原生 enum 加值需要 `ALTER TYPE`（不能在事务里降级），且 downgrade 要额外 DROP TYPE；`varchar(32)` + CHECK 让 downgrade 保持纯 `DROP TABLE`，仍由数据库拒绝非法值。 |
| 为什么 `id` 在迁移里加 `gen_random_uuid()` 默认值 | psql、数据迁移、其他服务直接 INSERT 时也能拿到主键；ORM 侧仍用 `uuid4`（SQLite 无此函数）。 |
| 时间戳为什么是 `timestamptz` | 多站点、跨时区写入；naive 时间戳会丢偏移量，和平台其余业务表一致。 |

## PostgreSQL 16 实机验证

客户环境是 PostgreSQL 16（pgvector）。SQLite 只用于让评审不必装库；PostgreSQL 专属部分（部分唯一索引、JSONB、
原生 uuid、正则 CHECK、`gen_random_uuid()`、并发唯一性）在实机上验证：

```bash
# 一条命令：服务器版本 → upgrade head → alembic check → 目录断言 → downgrade base
# → 残留对象断言（0 件）→ upgrade head → pytest 全套（含并发与合并顺序）
TEST_DATABASE_URL='postgresql+psycopg://user:pass@host:5432/dbname' sh scripts/verify_postgres.sh
```

> ⚠️ `scripts/verify_postgres.sh` 与 `pytest`（设了 `TEST_DATABASE_URL` 时）会 `TRUNCATE` 这三张表，
> 脚本还会 `downgrade base`。请指向专用测试库（最好是新建的空库），不要指向已有数据的开发库或生产库。

- `tests/test_postgres.py`：服务器确为 16.x、迁移建出的表覆盖模型 metadata（客户库已有 `events` 时不误报）、`form_snapshot` 是 `jsonb`、
  标识符是原生 `uuid`、部分唯一索引带 `WHERE` 谓词、并发双提交只有一条成功、一人一签、一票一号、
  大写/数字正则 CHECK、`events` 先建后本迁移仍可应用且 downgrade 不动 `events`（对方表在时两条 `event_id` 外键随之建立、
  引用不存在活动的报名被数据库拒绝；对方表不在时列为纯 uuid、迁移照常成功）、`downgrade base` 残留对象 0 件、
  `alembic check` 无新操作、原始 SQL 不带 id 也能插入。
- `tests/test_postgres_ddl.py`：把迁移离线渲染成 PostgreSQL DDL（不需要服务器），断言上述对象确实出现在 DDL 里。
- `.github/workflows/postgres-verify.yml`：在 `pgvector/pgvector:pg16` 服务容器上执行同样的步骤，日志作为 artifact。

实机结果（PostgreSQL 16.2，独立集群只开 unix socket，数据库 `event_domain_r2`，2026-12-04 00:34 KST；
干净 venv：`python -m venv` → `pip install -r requirements.txt`）：

```
$ TEST_DATABASE_URL='postgresql+psycopg://postgres@/event_domain_r2?host=<socket>' sh scripts/verify_postgres.sh
server_version: 16.2            server_version_num: 160002          dialect: postgresql
alembic upgrade head            exit=0
alembic check                   No new upgrade operations detected.   exit=0
schema after upgrade            events 不在表集合中；三张表各 7 个统一字段；id 默认 gen_random_uuid()
                                form_snapshot = jsonb；部分唯一索引带 WHERE 谓词；票号 3 条 CHECK 全部存在
alembic downgrade base          exit=0
schema after downgrade          objects left after downgrade: []     alembic_version rows: 0
pytest (PostgreSQL 16)          88 passed in 109.78s
all PostgreSQL 16 checks passed
```

同一套命令在 SQLite（同一个干净 venv，`pip install -r requirements.txt` 后）上：**57 passed, 31 skipped**（31 件是等待 PostgreSQL 的检查，
未设 `TEST_DATABASE_URL` 时明确 skip，不是静默通过）。原始日志：`deliver/postgres-20261203T153443Z/`（服务器版本、迁移、目录断言、
残留对象、pytest），`docs/postgres-live.txt` 是同一轮的 `pytest -v` 全量输出，`docs/test-results.txt` 是同一干净 venv 的 SQLite 全量输出，
`docs/postgres-ddl.sql` 是离线渲染的 DDL。

已验证环境：

| 组件 | 版本 |
| --- | --- |
| Python | 3.12.16（要求 3.11+） |
| PostgreSQL | 16.2（pgvector 镜像同版本，见 CI） |
| SQLAlchemy | 2.1.9 |
| Alembic | 1.20.1 |
| psycopg | 3.3.9 |
| pytest | 9.2.0 |

## 目录

| 文件 | 内容 |
| --- | --- |
| `app/models/signup.py` | `event_signups`（部分唯一索引、状态 CHECK、候补序号索引、`member_id` 索引） |
| `app/models/ticket.py` | `event_tickets`（一人一票、12 位票号三条 CHECK、`reissue()`） |
| `app/models/checkin.py` | `event_checkins`（`signup_id` 唯一 = 一人一次） |
| `app/models/base.py` | `GUID`、`TenantMixin`（7 个统一字段）、`SignupStatus`、`CheckinMethod`、`EnumValue` |
| `app/models/validation.py` | `form_snapshot` 递归联系方式校验、票号生成与校验 |
| `migrations/versions/31b663ebd386_event_signup_domain.py` | Alembic 迁移（upgrade / downgrade，含 PG 专用部分） |
| `tests/test_event_signup_domain.py` | AC1–AC4、边界与枚举用例 |
| `tests/test_postgres_ddl.py` | PostgreSQL DDL 离线断言 |
| `tests/test_postgres.py` | PostgreSQL 16 实机检查 |
| `tests/test_readme_schema.py` | README 表格 ↔ 模型/数据库一致性 |
| `tests/test_data_conventions.py` | 跨工单统一字段类型约定 |
| `tests/test_delivery_contract.py` | 交付契约（依赖声明、README 命令、无境外 SDK） |
| `scripts/verify_postgres.sh` | 一条命令的 PG 验证 |
| `scripts/events_stub.sql` | 本地/联调用的 events 桩（不属于迁移） |
| `docs/postgres-ddl.sql` | 迁移离线渲染的 PostgreSQL DDL |
