# AGENTS.md — native-batch AI 协作约束

本文件是 AI agent 与开发者在本仓库工作的入口约束。**事实来源优先级**：
[DECISIONS.md](DECISIONS.md)（已拍板） > [docs/design.md](docs/design.md)（设计与取舍） >
[README.md](README.md)（使用说明） > 代码（最终事实）。
文档与代码不一致时，先指出差异再动手，不自行取舍；未在本文件与上述文档中确认的内容，
一律视为假设，不得当作既定规则实现。

相关入口：

- 已定决策与决策模板：[DECISIONS.md](DECISIONS.md)
- 设计与待确认项：[docs/design.md](docs/design.md) 第 12 章
- 使用、配置与退出码说明：[README.md](README.md)
- 高频操作技能：`.agents/skills/batch-module-scaffold/`（新建模块）、
  `.agents/skills/batch-job-authoring/`（作业编写与多数据源）

## 1. 项目定位（不可改变的前提）

- 一个 Maven 聚合工程，内含 N 个**互不依赖、各自可独立发布**的 Spring Boot **一次性**批处理进程（非 Web）。
- 启动即跑批，跑完进程退出；**没有 HTTP 端点、没有 actuator、没有常驻调度能力**。
- 一个应用一个可执行产物；允许一个应用内有多个 Job，但 `spring.batch.job.name` 是单值，
  多 Job 时**必须**指定，否则启动直接失败。
- 主数据源是 **H2 内存库**（按应用名隔离，退出即销毁）；其他数据库按 `batch.datasource.<name>.*`
  前缀命名（如 robin、rsl），连接信息所有项目共用、收口在 `batch-defaults.yml`（D-004）。
- 不要把它改造成 Web 服务、常驻服务、自研批处理框架或 YAML/注解式作业 DSL。

## 2. 技术基线

| 项 | 版本来源 | 约束 |
| --- | --- | --- |
| JDK | 固定 25 | `maven-enforcer-plugin` 要求 `[25,26)`，不写兼容低版本的分支 |
| Spring Boot | 根 [pom.xml](pom.xml) 的 parent | 具体版本以根 POM 为准，文档不单独维护版本表 |
| Spring Batch | 随 Boot BOM | 当前为 Boot 4 / Batch 6 代际，使用无资源 `JobRepository`，不建 `BATCH_*` 表 |
| MyBatis-Plus | 根 POM 属性 `mybatis-plus.version` | 模块只写 `groupId/artifactId` |
| Hutool | 根 POM 属性 `hutool.version` | 只在根 POM 登记版本，**按需引入**，当前模块未使用 |
| 数据库驱动 | Boot BOM | `h2`（主库与 robin 示例）与 `sqlite-jdbc`（rsl 等 SQLite 命名库）在 [batches/pom.xml](batches/pom.xml) 统一以 `runtime` 引入，模块不各自选驱动 |
| 构建入口 | `./mvnw` | 不要求全局 Maven；enforcer 要求 Maven 3.9+ |

**API 包名是 Boot 4 / Batch 6 的新包名**：`org.springframework.batch.core.job.Job`、
`org.springframework.batch.core.step.Step`、`org.springframework.batch.infrastructure.item.*`、
`org.springframework.boot.jdbc.autoconfigure.DataSourceProperties`。
不要照抄网上 Boot 3 / Batch 5 示例的 import。

## 3. 模块结构与依赖方向

```text
native-batch/
├── pom.xml                 # 聚合 + 父 POM：版本与插件治理、enforcer
├── batch-common/           # 公共能力（普通 jar + test-jar，不可执行）
├── batches/
│   ├── pom.xml             # 批处理应用父项目：公共运行期依赖、可执行产物、native profile
│   ├── batch-sample/       # 最小骨架：一个 Job + 一个 Tasklet 步骤
│   └── batch-multi-datasource/  # 多数据源样例：主库 H2 内存读，分别写 robin（H2）与 rsl（SQLite）
├── docs/design.md
├── DECISIONS.md
└── mvnw / .mvn/
```

硬性依赖规则：

- `batches/*` **只能**依赖 `batch-common` 与自身需要的库；`batch-common` **不得**依赖任何 `batches/*`。
- `batches/*` 之间**不得**互相依赖。需要共享业务逻辑时，先评审是否提升到 `batch-common`，不得隐式跨模块引用。
- 包名：业务 `com.example.batch.<name>`，公共 `com.example.batch.common.*`。
- 目录名、`artifactId`、`name`、`spring.application.name` 保持一致（沿用现有模块约定）。
- `batch-common` 不声明 `spring-boot-maven-plugin`，不参与 AOT/native 打包；可执行产物只出现在 `batches/*`。
- 公共依赖（`batch-common`、`sqlite-jdbc`、测试依赖）由 [batches/pom.xml](batches/pom.xml) 统一提供，
  应用模块 POM 只保留 `parent` 与差异项。

`batch-common` 的公共能力（改动前先看代码，不要重复实现）：

| 能力 | 位置 | 约定 |
| --- | --- | --- |
| 退出码收尾 | `BatchExitCodeListener` | 默认开启，监听 `ApplicationReadyEvent` 后 `System.exit` |
| 运行日志与摘要 | `BatchRunLoggingListener` / `BatchRunSummary` | 作业装配处**必须**显式挂载 |
| 数据源目录准备 | `BatchDataSourceDirectoryPostProcessor` | `EnvironmentPostProcessor`，启动早期建目录并校验可写 |
| 多数据源装配样板 | `BatchDataSourceSupport` | 项目仍显式声明 Bean，只委托样板方法 |
| 配置默认值 | `classpath:batch/batch-defaults.yml` | 项目用 `spring.config.import` 引入 |
| 测试基类 | `AbstractBatchIntegrationTest` | 以 test-jar 发布 |

自动装配注册方式：自动配置走 `META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports`，
`EnvironmentPostProcessor` 走 `META-INF/spring.factories`；新增同类组件时按现有方式登记。

## 4. 版本与依赖治理

- **唯一版本来源是根 [pom.xml](pom.xml)**：Boot parent、`mybatis-plus.version`、`hutool.version` 与
  `<dependencyManagement>`。
- 模块 POM **不写第三方 `<version>`**；项目内部依赖用 `${project.version}`（如 `batch-common` 的 test-jar）。
- 第三方版本号只在根 POM 维护；新增或修改文档时不要再写具体版本号，统一写“以根 POM 为准”，
  避免出现样例项目那种 README / pom 各说一套的漂移。
- Boot BOM 管理的依赖（含 `sqlite-jdbc`、GraalVM `native-maven-plugin`）**不主动锁版本**，升级 Boot 时一并跟随。
- 新增依赖前必须确认：有 native reachability metadata、无运行期动态代理/反射、无运行期 classpath 扫描；
  版本登记到根 POM，模块只写 `groupId/artifactId`。
- 升级流程：一处改 → `./mvnw clean verify` 全绿 → 重建受影响的 native 产物 → 更新文档。
  不做自动升级。
- 当前 enforcer 只校验 JDK 25 与 Maven 3.9+；`docs/design.md` 提到的 `dependencyConvergence`、
  `requireReleaseDeps` 尚未落地（见第 12 节）。

## 5. 新增 batch 模块的固定步骤

先读取 `.agents/skills/batch-module-scaffold/SKILL.md`，按其中的命令与模板执行。最小步骤：

1. **定名**：`batches/batch-<domain>`，目录名 / `artifactId` / `name` / `spring.application.name` 同名。
2. **复制骨架**：以 `batches/batch-sample` 为唯一骨架来源，复制后删除 `target/`。
3. **改 POM**：`parent` 指向 `batches`，只改 `artifactId` / `name` / `description`；不加依赖、不写版本。
4. **登记模块**：在 [batches/pom.xml](batches/pom.xml) 的 `<modules>` 中加入 `batch-<domain>`。
5. **改包名与类名**：`com.example.batch.sample` → `com.example.batch.<domain>`；
   `SampleBatchApplication` → `<Domain>BatchApplication`；同步修改文件路径与 `package` 声明。
6. **改配置**：`application.yml` 保留 `spring.config.import`，改 `spring.application.name` 与
   `spring.batch.job.name`；主库 H2 连接信息已在公共默认值中，无需再写 `spring.datasource`。
7. **写作业装配**：在 `config/` 下定义 Job/Step；Job bean 名必须与 `spring.batch.job.name` 一致；
   **必须挂载 `BatchRunLoggingListener`**（写法见 batch-sample）。
8. **写幂等 DDL**：`schema.sql` 用 H2 方言的 `CREATE TABLE IF NOT EXISTS` + `INSERT ... WHERE NOT EXISTS`；
   **启动时不执行任何 `.sql` 脚本**（D-005），脚本仅作 DDL 参考与测试夹具，表结构由外部/DBA 管理。
   **不引入 Flyway/Liquibase**。
9. **加 Mapper**：单数据源先用 `@Mapper`（由 MyBatis-Plus starter 扫描），扫描不生效时显式
   `@MapperScan`；多数据源必须按库分包并显式 `@MapperScan(sqlSessionTemplateRef = ...)`。
10. **加测试**：继承 `AbstractBatchIntegrationTest`，H2 内存库无需临时文件；文件型数据源用
    `temporaryDatabase(...)` + `@DynamicPropertySource` 指向 `target/` 下的临时文件。
    需要表结构时由测试用 `ResourceDatabasePopulator` 显式执行 `schema*.sql`（启动时不会自动执行）。
    断言作业 COMPLETED、业务结果正确、不存在 `BATCH_%` 表。
11. **验证**：`./mvnw -pl batches/batch-<domain> -am verify`，并至少跑一次全量 `./mvnw clean verify`。

需要其他数据源时，按 `batch-multi-datasource` 的 robin/rsl 写法为每个前缀声明 `@Configuration`；
连接信息（`batch.datasource.<name>.*`）放 `batch-defaults.yml`，项目里只写 `@Configuration` 与 `@MapperScan`，
装配体全部委托 `BatchDataSourceSupport`。

## 6. 作业编写约定

- 作业与步骤用 `JobBuilder` / `StepBuilder` 显式装配，放在 `config/` 包；不做注解 DSL。
- 简单流程用 `tasklet(...)`；需要分批读写时用 `chunk(size)` + `ItemReader/ItemProcessor/ItemWriter`。
  重试/跳过策略属于业务语义，按项目需要显式书写，公共层不统一提供。
- 有状态 Reader（持有迭代器等）必须加 `@StepScope`，保证每次步骤执行拿到新实例。
- 单数据源直接用 Spring 的事务管理器；多数据源步骤的事务管理器绑定**写入侧**数据源
  （见 `MultiDatasourceBatchConfiguration`），跨库同事务**刻意不做**。
- `run.id` 是运行标识：命令行按 `run.id=xxx` 传入（**不带 `--`**）；参数类型可能是 String 或 Long，
  读取时用 `JobParameter.value()`，不要用 `JobParameters.getLong`。
- 作业结束时输出一行 `BATCH_RUN app=... job=... run_id=... status=... read=... write=... duration_ms=... exit=...`；
  保持 `BatchRunLoggingListener` 挂载，否则运行维度日志与摘要失效。
- 作业内部指标（吞吐、跳过数等）由项目自己打日志；公共层只保证运行维度字段统一。

## 7. 已定决策（必须遵守，不得重开）

| 决策 | 结论 | 落地要点 |
| --- | --- | --- |
| **D-005**（修订 D-002） | 启动时不执行任何 `.sql` 脚本 | `spring.sql.init.mode=never`；命名数据源不注册 schema 初始化器；表结构由外部/DBA 管理；`schema*.sql` 仅作参考与测试夹具，测试显式执行 |
| **D-004**（取代 D-001） | 主数据源为 H2 内存库；其他库按 `batch.datasource.<name>.*` 前缀命名 | 主库 `jdbc:h2:mem:${spring.application.name};DB_CLOSE_DELAY=-1`，退出即销毁；命名库连接信息所有项目共用、放 `batch-defaults.yml`（如 robin=H2、rsl=SQLite，支持混合类型）；凭据走环境变量；`h2` 与 `sqlite-jdbc` 在 `batches/pom.xml` 统一引入；DDL 按各自方言 |
| **D-002** | 不启用 `BATCH_*` 元数据表，不引入迁移框架，不做断点续跑/运行历史 | `spring.batch.jdbc.initialize-schema=never`；表结构由各项目幂等 `schema*.sql` 定义但不自动执行（D-005）；重跑 = 完整重跑；写法必须写侧幂等 |
| **D-003** | 不内置实例互斥锁 | 公共层不提供文件锁/单实例锁，不新增锁相关退出码；重叠触发由调度侧配置避免，重复执行由作业侧幂等兜住 |

违反以上三条的实现一律视为缺陷。若要改变，先新增决策并说明理由与影响范围，不能“顺手改一下”。

由 D-002 推导出的硬约束：

- 写侧幂等是**必需项**，可用 `INSERT OR REPLACE`、先删后插、`INSERT ... WHERE NOT EXISTS`，
  或项目自有的水位表（如 `batch_watermark`，由项目自己建、自己维护）。
- 失败后不能续跑，只能整批重跑；不要引入“从上次失败处继续”的逻辑。
- 不要为了“运行历史”新建元数据表；运行维度信息由退出码 + `BATCH_RUN` 摘要 + 日志文件承担。

由 D-003 推导出的硬约束：

- 不要加锁目录、锁文件、锁相关配置或新退出码。
- 作业幂等不能依赖“只有一个实例在跑”的假设。

## 8. 决策记录约定

- 任何新拍板的取舍（包括“决定不做”）、以及对既有决策的修订，**必须**写入 [DECISIONS.md](DECISIONS.md)。
- 每条记录写全五项：**日期 / 决策 / 理由 / 被否掉的替代方案 / 影响范围**，使用文件中的模板。
- 记录顺序**最新在上**，编号递增；不删除历史记录。
- 决策变更：新增一条并注明 `取代 D-xxx`，同时把旧记录状态改为「已被取代」。
- 只记录决策，不记录讨论过程；论证细节放 `docs/design.md`。
- 未拍板的事项留在 `docs/design.md` 第 12 章「待确认项」，每项给出建议方案；拍板后再移入 `DECISIONS.md`。
- 发现新决策与既有记录冲突时，**先指出冲突**，由用户确认后再改代码与文档，不得静默覆盖。

## 9. 作业失败与退出码语义

退出码取 `BatchStatus.ordinal()`，由 `BatchExitCodeListener` 在 `ApplicationReadyEvent` 后统一收尾：

| 退出码 | 含义 |
| --- | --- |
| 0 | 作业 COMPLETED |
| 4 | 作业 STOPPED |
| 5 | 作业 FAILED |
| 6 | 作业 ABANDONED |
| 7 | 作业 UNKNOWN |
| 1 | 启动/上下文失败（配置错误、目录不可写、Bean 装配失败） |

规则：

- 调度器/告警按“**非 0 即失败**”判断；不要新增与作业状态冲突的退出码。
- 作业 FAILED 时进程**必须**返回非 0。不要吞掉异常、不要把失败改成 `RepeatStatus.FINISHED`、
  不要在 catch 后把作业标记为 COMPLETED；异常栈保留，只额外补 `BATCH_RUN` 摘要行。
- `batch.run.exit-code.enabled=false` 只用于测试/嵌入场景（测试基类已关闭）；**生产配置不要关闭**。
- 作业失败后不重试、不续跑（D-002）；需要重跑就完整重跑一次。
- 该语义依赖 `BatchExitCodeListener` 与挂载的 `BatchRunLoggingListener`，不要删除或绕过。

## 10. 配置与运行约定

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `spring.config.import` | `classpath:batch/batch-defaults.yml` | 项目 `application.yml` 必须引入 |
| `ROBIN_DB_URL` / `ROBIN_DB_DRIVER` | `jdbc:h2:mem:robin;DB_CLOSE_DELAY=-1` / `org.h2.Driver` | robin 命名数据源连接地址与驱动 |
| `RSL_DB_URL` / `RSL_DB_PATH` / `RSL_DB_DRIVER` | 未设置 / `./data/rsl.db` / `org.sqlite.JDBC` | rsl 命名数据源连接地址、SQLite 文件路径与驱动 |
| `BATCH_DATASOURCE_<NAME>_USERNAME` / `PASSWORD` | 无 | 命名数据源凭据（服务型数据库按需设置） |
| `BATCH_LOG_DIR` | `./logs` | 日志根目录，按应用名分目录 |

环境变量完整清单见根目录 `.env.example`；环境地址与凭据通过部署侧环境变量或外部 `config/application.yml` 注入。
| `spring.batch.job.name` | 各项目指定 | 必须与 Job bean 名一致 |
| `run.id` | JobExecution id | 命令行 `run.id=xxx`，用于与调度系统对账 |
| `batch.run.exit-code.enabled` | `true` | 是否接管进程退出码 |
| `batch.run.summary.enabled` | `true` | 是否输出 `BATCH_RUN` 摘要 |

- 配置优先级沿用 Spring Boot：命令行 > 环境变量 > 外部 `config/application.yml` >
  jar 内 `application.yml` > 公共默认值。
- **仓库内不允许出现任何机器绝对路径**；路径类配置用“环境变量 + 相对默认值”。
- 日志统一用 `logging.*` 属性配置，不额外提供 logback 片段；控制台与文件 pattern 都带 `app` 与 `run_id`。
- 启动期由 `BatchDataSourceDirectoryPostProcessor` 创建并校验 SQLite 目录；配置错误给一行中文错误并退出 1。
  当 `spring.batch.job.enabled=false`（测试/仅校验上下文）时它不碰文件系统。

## 11. 构建、测试与产物

```bash
./mvnw clean verify                                              # 全量：编译 + 测试 + 打包
./mvnw -pl batches/batch-<domain> -am package -DskipTests        # 只构建某模块
./mvnw -Pnative -pl batches/batch-<domain> -am native:compile -DskipTests   # native（需 GraalVM 25）
```

- `verify` 不跑 native；native 由 `-Pnative` 显式触发。
- native 只能目标平台构建；生产 Linux 二进制应在 Linux 构建机/容器内产出。
- jar 是兜底产物：`batches/<app>/target/<app>-<version>.jar`。
- 测试必须用 `temporaryDatabase(...)` 指向 `target/` 下的临时库，禁止连用户真实库；
  测试基类已关闭“启动即跑作业”与退出码收尾。
- 不要在测试或代码里依赖 `target/` 之外的机器路径。

## 12. 待确认项与文档差异（不得擅自当成规则）

以下事项**尚未拍板**，按 `docs/design.md` 第 12 章的建议方案执行；改判前不要写死：

| 编号 | 事项 |
| --- | --- |
| P-01 | 首批纳入的 batch 项目清单、归属团队与命名 |
| P-04 | 触发方式（systemd / k8s CronJob / 控制面调度） |
| P-05 | 失败告警与日志采集通道 |
| P-08 | 配置中心与密钥管理 |
| P-09 | native 镜像能否读到公共 `batch-defaults.yml`（**未验证**） |
| P-10 | 是否所有项目都需要双数据源（公共层不默认装配） |
| P-11 | 失败退出码是否归一化（当前保留 `BatchStatus.ordinal()`） |
| P-13 | 日志语言、时区、字符集 |
| P-14 | `batch-common` 是否发布到私服（当前仅仓库内 module 复用） |
| P-15 | CI 是否有 Linux + GraalVM 25 构建节点（当前无 `Jenkinsfile`） |

已知文档与代码差异，遇到时以代码为准并指出：

- `docs/design.md` 顶部写“设计稿（未实现）”，但第 12 章已标记骨架落地；以第 12 章与代码为准。
- `README.md` 与代码注释写 `run.id=xxx`（不带 `--`），`docs/design.md` 第 8 章写 `--run.id=`；按 README 与代码执行。
- `docs/design.md` 提到的 `Jenkinsfile`、`ops/`、`docs/ops.md` 尚未出现在仓库中，不要假设它们存在。
- 根 POM 的 enforcer 目前只有 JDK/Maven 校验，设计文档中的依赖收敛与 release 依赖校验尚未落地。

## 13. 提交前自检

- [ ] 依赖方向未破：`batch-common` 不依赖 `batches/*`，`batches/*` 互不依赖。
- [ ] 模块 POM 没有第三方 `<version>`，新依赖已在根 POM 登记。
- [ ] 没有引入 `BATCH_*` 表、Flyway/Liquibase、断点续跑、实例锁。
- [ ] `spring.batch.job.name` 与 Job bean 名一致，`BatchRunLoggingListener` 已挂载。
- [ ] 启动时不执行任何 `.sql` 脚本（D-005）；`schema*.sql` 仅作参考且幂等，测试显式执行；写侧逻辑幂等，重复执行不产生重复数据。
- [ ] 测试使用临时库，并断言无 `BATCH_%` 表。
- [ ] 仓库内没有机器绝对路径。
- [ ] `./mvnw clean verify` 通过（至少 `-pl <模块> -am verify` 通过）。
- [ ] 新决策已写入 `DECISIONS.md`，待确认项仍留在 `docs/design.md` 第 12 章。
