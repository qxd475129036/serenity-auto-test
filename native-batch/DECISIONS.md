# DECISIONS.md — native-batch 决策记录

记录本项目**已经拍板**的决策，以及被否掉的替代方案。目的：后续任何人（含 AI agent）不再重复讨论已定事项，
也不会因为没看到上下文而悄悄推翻既有决定。

## 使用规则

- **记录顺序：最新在上。** 新决策插入到「决策列表」最前面，编号继续递增。
- 每条记录必须写全五项：**日期 / 决策 / 理由 / 被否掉的替代方案 / 影响范围**。
- 只记录**决策**，不记录讨论过程；讨论细节放 [docs/design.md](docs/design.md)。
- 决策变更不删旧记录，而是新增一条，并在新记录里注明 `取代 D-xxx`，同时把旧记录标记为「已被取代」。
- 设计文档里未拍板的事项留在 design.md 第 12 章「待确认项」；一旦拍板，就从待确认表移除并在此登记。

## 记录模板

```markdown
### D-00X 标题

| 项 | 内容 |
| --- | --- |
| 日期 | YYYY-MM-DD |
| 状态 | 生效 / 已被 D-00Y 取代 |
| 对应待确认项 | P-0XX（如适用） |

**决策**：

**理由**：

**被否掉的替代方案**：

**影响范围 / 后续需要跟着调整的地方**：
```

---

## 决策列表

### D-005 启动时不执行任何 .sql 脚本

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-17 |
| 状态 | 生效 |
| 对应待确认项 | 修订 D-002 中启动期 DDL 执行方式 |

**决策**：

- 批处理启动时**不执行任何 .sql 脚本**：`spring.sql.init.mode=never`，主库不自动跑 `schema.sql`；
  命名数据源也不再注册 `DataSourceScriptDatabaseInitializer`，`batch.datasource.<name>.schema` 配置与
  `BatchDataSourceSupport.schemaInitializer(...)` 移除。
- 表结构由外部/DBA 预先创建与管理；仓库内的 `schema*.sql` 仅作为 DDL 参考与测试夹具，不参与应用启动。
- 测试需要表结构时，由测试代码显式执行 DDL（`ResourceDatabasePopulator`），不依赖启动期自动初始化。

**理由**：

- 生产库表结构由 DBA/发布流程统一管理，应用启动期执行 DDL 存在权限与变更风险。
- 启动阶段不再触碰任何表结构，减少启动依赖与失败面。

**被否掉的替代方案**：

- 保留 `spring.sql.init.mode=always` / 命名数据源自动执行 DDL：每次启动都执行 DDL，需要建表权限且变更不可控。
- 改为可配置开关（默认关闭、按项目开启）：需求是统一不执行，开关增加理解成本。

**影响范围 / 后续需要跟着调整的地方**：

- `batch-defaults.yml`：`spring.sql.init.mode: never`。
- `batch-multi-datasource` 的 `RobinDataSourceConfiguration` / `RslDataSourceConfiguration` 去掉 initializer Bean；
  `application.yml` 去掉 `batch.datasource.<name>.schema`。
- `BatchDataSourceSupport` 移除 `schemaInitializer(...)`。
- 测试改为显式执行 `schema*.sql`；`batch-sample` 测试断言启动后主库无表。
- 文档与 skills 同步；D-002 中“启动期执行 schema*.sql”的部分以本条为准。

### D-004 主数据源改为 H2 内存库，命名数据源按前缀共享配置

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-17 |
| 状态 | 生效 |
| 对应待确认项 | P-02（取代 D-001） |

**决策**：

- 主数据源统一为 **H2 内存库**：`spring.datasource.url: jdbc:h2:mem:${spring.application.name};DB_CLOSE_DELAY=-1`，
  驱动 `org.h2.Driver`；库名按应用隔离，进程退出即销毁，只承载中间/临时数据，最终结果写入命名数据源。
- 其余数据库按**命名前缀**配置：`batch.datasource.<name>.*`（如 `robin`、`rsl`）。
  连接信息（`url`/`driver-class-name`/`hikari.*`）所有项目相同，统一收口到 `batch-defaults.yml`；
  `schema` 脚本与 `@Configuration`/`@MapperScan` 留在各项目。
- 命名数据源支持不同类型（混合）：示例中 `robin` 为 H2 内存库、`rsl` 为 SQLite 文件库；
  各库 DDL 按各自方言书写。
- 凭据不写进 `batch-defaults.yml`，一律通过环境变量注入。
- 每个命名数据源仍需显式 `@Configuration` + `@MapperScan`（Bean 定义构建期确定，保 AOT/native），
  不按配置动态注册。

**理由**：

- 主库只做作业过程数据，内存库零清理、每次启动即空库，避免跨运行残留。
- 多个项目共享同一批命名库连接，集中到公共默认值避免重复配置；按前缀命名便于区分多个外部库。

**被否掉的替代方案**：

- 保留 D-001 的 SQLite 文件主库：主库需要落盘与清理，与“过程数据用完即弃”不符。
- 每个项目各写一份命名数据源连接配置：连接信息所有项目相同，重复维护易漂移。
- 按配置动态注册命名数据源：AOT/native 反模式（C3），且 `@MapperScan` 绑定退化为运行期碰运气。

**影响范围 / 后续需要跟着调整的地方**：

- [batches/pom.xml](batches/pom.xml) 增加 `com.h2database:h2`（`runtime`，Boot BOM 管理）；
  `sqlite-jdbc` 保留供 SQLite 命名库使用。
- `batch-defaults.yml` 改为 H2 主库默认值 + 共享的 `batch.datasource.robin/rsl`；
  SQLite 专属 `PRAGMA busy_timeout` 只保留在 `rsl` 下。
- 主库 `schema.sql` 改为 H2 方言；`robin`/`rsl` 分别用 `schema-robin.sql` / `schema-rsl.sql`。
- 测试中 H2 内存库无需临时文件，SQLite 命名库仍用 `temporaryDatabase(...)` 指向 `target/` 临时文件。
- `BatchDataSourceDirectoryPostProcessor` 会为所有 SQLite 命名库 URL 准备目录；公共默认值里的 `rsl`
  会让未使用 rsl 的应用也创建 `./data` 空目录（可接受）。
- H2 在 GraalVM native 下的可达性元数据需在首次 native 构建时验证（沿用 P-09 流程）。
- 文档（README / AGENTS.md / design.md / skills）同步更新。

### D-003 不内置实例互斥锁，并发防护交给调用方

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-17 |
| 状态 | 生效 |
| 对应待确认项 | P-07 |

**决策**：

`batch-common` **不提供**实例互斥能力（不做文件锁/单实例锁，也不新增强制退出码）。
同一作业的重复触发与并发执行防护，由**调用方与作业自身**负责：调度侧不重叠触发
（systemd `oneshot` 串行、k8s CronJob `concurrencyPolicy: Forbid`、控制面调度、外层脚本锁等），
作业侧保证写侧幂等。

**理由**：

- 锁的形态与部署方式强绑定（cron / systemd / k8s / 控制面各有取舍），当前触发方式尚未定（P-04），
  在公共层先造一个锁等于为一个未定场景提前设计。
- 锁失败需要独立退出码（原设计的 `3`）才能与业务失败区分，会给退出码契约引入一个新维度；
  当前契约只有"0=成功，非 0 失败"这一条运维假设。
- 现有骨架与样例都没有出现过并发重叠的实际需求；幂等这一侧可由各项目自己表达得更准确。

**被否掉的替代方案**：

- **文件锁 + 退出码 3**（原设计 5.8）：需要新增锁目录配置、跨平台语义、持有者信息输出，
  并且把"调度配置错误"变成一个新的运行期失败分支。
- **数据库行锁 / 唯一约束防重**：要求所有项目共用一个元数据库，与 D-002（不建元数据表）直接冲突。

**影响范围 / 后续需要跟着调整的地方**：

- 运维文档与 README 必须明确：**重叠触发的防护由调度侧配置承担**，公共层不做兜底。
- 作业的写侧幂等（`INSERT OR REPLACE`、先删后插、自有水位表）从"建议"升级为**必需**。
- 若后续真的出现重叠导致的事故，需新增决策重新引入锁，并同步定义退出码与锁目录配置。

### D-002 不启用 `BATCH_*` 元数据表，不引入迁移框架

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-17 |
| 状态 | 生效（启动期执行 DDL 的部分已由 D-005 修订） |
| 对应待确认项 | P-06 |

**决策**：

- 保持 Spring Batch 6 的**无资源 `JobRepository`**：`spring.batch.jdbc.initialize-schema=never`，不创建任何 `BATCH_*` 表。
- **不做**断点续跑、不保留运行历史、不做基于元数据的重复执行防护。
- 表结构由各项目自己的**幂等** `schema*.sql` 定义（启动时不自动执行，见 D-005），**不引入** Flyway / Liquibase。
- 重跑 = 完整重跑一次；写侧幂等由各项目保证。

**理由**：

- 与样例既定的 Batch 规则一致（每次启动都是一次新跑，失败直接终止），语义最简单。
- 零元数据维护：不需要 `BATCH_*` 表结构演进、不需要清理历史数据。
- 一次性批任务的 DDL 用 `CREATE TABLE IF NOT EXISTS` + 去重写入即可满足，引入迁移框架会带来
  版本表、启动顺序、锁表等额外复杂度，且与"启动即建表"的定位冲突。
- 运行维度的历史由 `BATCH_RUN` 摘要日志 + 退出码承担，已经够用（第 9 章）。

**被否掉的替代方案**：

- **JDBC `JobRepository`**（`initialize-schema=always/embedded`）：引入 `BATCH_*` 表与 schema 演进，
  并把"重跑"变成"重启失败作业"的复杂语义。
- **Flyway / Liquibase**：需要版本表与迁移脚本目录，增加启动期依赖与失败面。
- **各项目自建 `batch_run_log` 运行历史表**：当前没有消费方（谁查、怎么查、保留多久都未定），属于提前建设。

**影响范围 / 后续需要跟着调整的地方**：

- 失败后**不能断点续跑**，只能整批重跑，因此写侧幂等是**硬约束**，各项目 README 必须写明幂等策略。
- 运维与告警只能以"退出码 + `BATCH_RUN` 摘要 + 日志文件"为判据，不能查作业历史库。
- 若将来确需运行历史或断点续跑，需新增决策（并说明为何不用 JDBC JobRepository）。

### D-001 生产数据库统一使用 SQLite 文件库

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-17 |
| 状态 | 已被 D-004 取代 |
| 对应待确认项 | P-02 |

**决策**：

- 生产数据库就是 **SQLite 文件库**，每个批处理项目使用**独立**的库文件（不允许多项目共写同一文件）。
- 主数据源沿用 `spring.datasource.*`（Boot 自动配置），其余数据源用 `batch.datasource.<name>.*`，
  由各项目显式声明 `@Configuration`（Bean 定义必须构建期确定，保 AOT/native）。
- 连接池固定为小值（`maximum-pool-size: 1`），并设置 `connection-init-sql: 'PRAGMA busy_timeout=5000'`。
- 不主动开启 WAL，保持默认日志模式；如需并发读再单独评估。

**理由**：

- 样例已验证 SQLite + Spring Batch 6（无资源 `JobRepository`）+ GraalVM native 的全链路可运行。
- 单文件零运维，契合"一次性批任务 + 单写者"的写入模式；没有独立的数据库服务需要部署与备份。
- 驱动版本由 Spring Boot BOM 管理（当前 3.53.4.0），升级 Boot 时一并跟随，native 元数据也随 BOM 对齐。

**被否掉的替代方案**：

- **MySQL / Oracle 等服务型数据库**：需要额外的实例运维、账号与网络放通，驱动在 native 下的可用性需另行验证，
  连接池与事务参数也要重定；当前没有任何需求证据支持这些成本。
- **H2 文件库**：持久化与并发语义不同于 SQLite，样例未验证，且 native 支持需要额外配置。

**影响范围 / 后续需要跟着调整的地方**：

- [batches/pom.xml](batches/pom.xml) 统一引入 `sqlite-jdbc`（`runtime`），项目不再各自选驱动。
- `PRAGMA busy_timeout` 与连接池大小属于公共默认值，项目按需覆盖。
- 备份靠文件拷贝或 `VACUUM INTO`（停机或只读快照），运维文档按此写。
- 单写者约束：同一库文件不允许多进程并发写；跨项目共享数据只能通过各自库 + 应用层完成。
- 若改用服务型数据库，需新增决策，并同步：驱动、连接池/事务参数、native 元数据与构建方式。
