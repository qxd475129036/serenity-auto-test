# native-batch 设计文档

> 状态：设计稿（未实现）。本文只做设计与决策，不含实现代码。
> 依据：对样例项目 `/Users/quxd/git/native-spring-batch` 的**实测**（读源码 + 跑测试 + 跑 jar + 查依赖树 + 查字节码），
> 以及本仓库既有约定（`auto-test/AGENTS.md`、`rust-batch/DECISIONS.md`、`auto-test/Jenkinsfile`）。
> 事实与推断严格区分：**实测事实**统一放在第 2 章，第 3 章之后的设计均由这些事实推导；
> 样例未覆盖、必须由人拍板的事项集中在第 12 章「待确认项」，每项都给出建议方案；
> 已拍板的决策记录在 [DECISIONS.md](../DECISIONS.md)，本文与代码都以已定决策为准。

---

## 1. 结论摘要

1. **形态**：一个 Maven 聚合工程，内含 N 个**互不依赖、各自可独立发布**的 Spring Boot 一次性进程（非 Web），
   加 1 个公共库模块 `batch-common`。各 batch 项目共享构建与版本治理，但运行期完全隔离。
2. **技术底座与样例保持一致**：Java 25 / Spring Boot 4.2.0 / Spring Batch 6.1.0 / MyBatis-Plus 3.5.19 /
   Hutool 5.8.48；主数据源为 H2 内存库，其他库按 `batch.datasource.<name>.*` 前缀共享配置（D-004），
   保留 Spring Batch 6 的**无资源 `JobRepository`**（不建 `BATCH_*` 表）。
3. **公共能力只抽横切与样板，不抽业务**：启动与退出码、运行日志与运行摘要、多数据源装配样板、
   库表初始化、配置默认值、测试支撑（并发防护按 D-003 不内置）。作业定义、Reader/Processor/Writer、实体与 Mapper 留在各项目内。
4. **必须修掉样例的一个运维硬伤**：样例中作业 `FAILED` 但**进程退出码仍是 0**（实测），
   调度器无法感知失败。公共层统一加"退出码收尾器"，实测可使失败退出码变为 `5`。
5. **产物双形态同源**：JVM fat jar（兜底、开发、排障）+ GraalVM native 二进制（生产主产物）。
   native 只能目标平台构建，生产 Linux 版必须在 Linux 容器/构建机产出。
6. **公共模块保持"薄"**：不做自研批处理框架、不做 DSL、不做运行元数据库。样例 13 个文件的骨架是刻意的最小化，
   抽厚会掩盖 Spring Batch 语义并带来 AOT/native 风险。

---

## 2. 样例项目实测事实

### 2.1 版本与依赖（`./mvnw dependency:tree` + jar Manifest 实测）

| 项 | 实测值 | 来源 |
| --- | --- | --- |
| Java | 25（本机 25.0.4.1，Homebrew） | `java -version` |
| Spring Boot parent | **4.2.0** | [pom.xml](file:///Users/quxd/git/native-spring-batch/pom.xml) |
| Spring Boot 运行时 | 4.2.0（`Spring-Boot-Version: 4.2.0`） | fat jar Manifest |
| Spring Batch | **6.1.0** | 依赖树 |
| Spring Framework | 7.1.0 | 依赖树 |
| MyBatis-Plus | 3.5.19（`mybatis-plus-spring-boot4-starter`，属性固定） | pom + 依赖树 |
| MyBatis / mybatis-spring | 3.5.19 / 4.1.0 | 依赖树 |
| Hutool | 5.8.48（`hutool-all`，属性固定） | pom |
| sqlite-jdbc | **3.53.4.0**（未在 pom 写版本，由 Boot BOM 管理，`runtime`） | 依赖树 |
| HikariCP | 7.1.0 | 依赖树 |
| Logback / Micrometer | 1.6.6 / 1.18.0 | 依赖树 |
| Maven Wrapper | 3.3.4（`only-script`），Maven 3.10.0 | `.mvn/wrapper/maven-wrapper.properties` |
| 构建产物 | fat jar 30.9 MB；native 二进制 53.9 MB | `target/` |

注意三处**版本漂移**（治理要解决的现实问题）：README 写 Boot 4.1.1 / Batch 6.0.5 / MyBatis 3.5.17，
AGENTS.md 写 Boot 4.1.1，pom 实际是 4.2.0 / 3.5.19；README 写 sqlite-jdbc 3.53.2.1，实际解析为 3.53.4.0。

### 2.2 工程结构与代码组织

单模块、13 个源文件，包结构按职责分层：

```text
com.example.nativespringbatch
├── NativeSpringBatchApplication        # @SpringBootApplication，无额外注解
├── config/
│   ├── BatchConfiguration              # Job + Step 装配（chunk=2），无重试/跳过
│   ├── PrimaryDataSourceConfiguration  # spring.datasource → Hikari + MyBatis-Plus + @MapperScan
│   └── SecondaryDataSourceConfiguration# app.datasource.secondary → 同上，另加 DataSourceScriptDatabaseInitializer
├── batch/  SampleItemReader(@StepScope, 持有 Iterator) / Processor / Writer
├── domain/ SampleItem / SecondaryItem（MyBatis-Plus 注解实体）
└── mapper/{primary,secondary}/*Mapper
```

事实要点：

- **双数据源靠"代码显式声明"**，不是 Boot 自动配置：每个数据源各自一组
  `DataSourceProperties`（`@ConfigurationProperties`）→ `HikariDataSource` → `MybatisSqlSessionFactoryBean`
  → `SqlSessionTemplate` → `DataSourceTransactionManager`，再按 `mapper.primary` / `mapper.secondary`
  两个包分别 `@MapperScan(sqlSessionTemplateRef=...)`；primary 加 `@Primary`。
- **包路径是 Boot 4 / Spring Batch 6 的新 API**：`org.springframework.batch.core.job.Job`、
  `org.springframework.batch.core.step.Step`、`org.springframework.batch.infrastructure.item.*`（Chunk/ItemReader/ItemWriter/ItemProcessor）、
  `org.springframework.boot.jdbc.autoconfigure.DataSourceProperties`。
  迁移时不能照抄网上 Boot 3 / Batch 5 的 import。
- **测试**：`@SpringBootTest(properties="spring.batch.job.enabled=false")` + `@DynamicPropertySource`
  把两个数据源指向 `target/*.db` 临时文件；断言 ①作业 COMPLETED 且处理结果正确 ②`sqlite_master` 中**不存在** `BATCH_%` 表。
  实测 2 个用例通过、1.8 s。
- **无** Web 依赖、无 actuator、无日志配置文件、无 GraalVM 反射/资源 hint 文件、无 CI 配置。

### 2.3 启动与运行行为（实测：`java -jar` + native 二进制）

```text
spring.main.web-application-type: none
spring.batch.job.enabled: true
spring.batch.job.name: sampleJob
spring.batch.jdbc.initialize-schema: never
spring.sql.init.mode: always                    # primary 跑 schema.sql（幂等）
app.datasource.secondary.schema: classpath:schema-secondary.sql  # 由 DataSourceScriptDatabaseInitializer 以 ALWAYS 执行
```

- 启动即跑批：`JobLauncherApplicationRunner` 在 `ApplicationRunner` 阶段执行作业，完成后因无 Web 容器，
  进程随关闭钩子（关闭两个 Hikari 池）自然退出。
- 实测时间线：`Started ... in 0.78 seconds`，从进程启动到退出约 1.0 s；native 二进制约 0.9 s 内完成启动引导。
- **退出码实测（关键）**：

| 场景 | 实测退出码 | 说明 |
| --- | --- | --- |
| 作业 COMPLETED | `0` | 正常 |
| **作业 FAILED（processor 抛异常）** | **`0`** | 日志有 `status: [FAILED]`，进程仍返回 0 —— 缺陷 |
| 启动失败（schema 初始化连不上库） | `1` | SpringApplication 异常默认退出码 |
| 作业 FAILED + 显式 `System.exit(SpringApplication.exit(ctx))` | **`5`** | `JobExecutionExitCodeGenerator` 返回 `BatchStatus.ordinal()`，FAILED=5 |

  说明：Boot 只在**异常**或**显式调用** `SpringApplication.exit(...)` 时才使用 `ExitCodeGenerator`。
  非 Web 应用正常返回不会自动用退出码，所以样例的失败对 cron/调度器不可见。
- 通过字节码确认：`BatchProperties.Job.name` 是**单个 String**；`JobLauncherApplicationRunner` 在同应用存在多个 Job
  且未指定名时直接 `Assert.state` 失败（`Job name must be specified in case of multiple jobs`），
  且运行时只会执行名字匹配的那一个 Job（其余打印 `Skipped job`）。
- Java 25 运行期告警：`sqlite-jdbc` 通过 `System.load` 加载本地库，触发
  "restricted method" 警告，提示需要 `--enable-native-access=ALL-UNNAMED`（将来 JDK 会更严格）。
- native 与 jar **依赖版本会脱钩**：实测 native 运行时加载的是 `sqlite-3.53.2.1`，而当前 jar 已是 `3.53.4.0`，
  说明二进制是旧构建残留 —— 改了依赖必须重建二进制。
- native 构建会在 `target/graalvm-reachability-metadata/` 拉取 3800+ 条元数据条目：
  **首次 native 构建需要能访问元数据仓库**（离线/内网 CI 需要预置）。

### 2.4 已暴露的问题（本设计必须处理）

| # | 问题 | 影响 |
| --- | --- | --- |
| A | 作业失败退出码为 0 | 调度器/告警完全感知不到失败 |
| B | 默认库路径硬编码为个人机器绝对路径（`/Users/quxd/Documents/...`），README 与 yml 还写成两个不同路径 | 换机器即错；多项目会互相踩库 |
| C | 无日志落地策略（仅控制台默认 pattern） | cron 场景无日志可查；无运行维度关联 |
| D | 文档与实际依赖版本漂移 | 升级/排障依据不可信 |
| E | SQLite + Hikari 默认连接池（10 连接）无 `busy_timeout`/WAL | 并发/多进程写时容易出现 `SQLITE_BUSY` |
| F | 无实例互斥：同一 job 被重复触发会并发跑 | 数据重复处理（resourceless repository 不做重复执行防护；按 D-003 由调用方与作业自身防护） |
| G | 无 native 资源/反射约束说明 | 新增库后 native 构建可能静默失败或运行期缺资源 |

---

## 3. 设计目标与约束

**目标**

- G1 多个 batch 项目统一在**一个仓库、一套构建**里演进，但**独立发布、独立部署、独立回滚**。
- G2 公共能力只解决"每个项目都要重复写、且写错会出事故"的部分（退出码、日志、多数据源样板、库初始化、测试）。
- G3 保持样例已验证的语义：一次性进程、启动即跑、无 `BATCH_*` 元数据表、失败即终止。
- G4 生产优先 native：启动快、内存低、无需目标机装 JRE；同时保留 jar 作为同源兜底产物。
- G5 可运维：退出码可判定、日志可落地可关联、部署可回滚、配置不落机器路径。

**约束（来自样例事实与仓库约定）**

- C1 Java 25 + Boot 4.2 是既定基线，公共能力的 API 必须按 Boot 4 / Batch 6 的新包名书写。
- C2 不使用 Web/HTTP 端点（样例 `web-application-type: none`），因此**没有 actuator HTTP 监控**。
- C3 AOT/native 决定了 Bean 定义必须**构建期确定**，不能用运行期配置动态注册数据源。
- C4 文档用中文（仓库既有约定），构建入口统一 `./mvnw`。

---

## 4. 整体结构

### 4.1 仓库与模块

```text
native-batch/
├── pom.xml                     # 聚合 + 父 POM：唯一版本来源、插件治理、native profile
├── mvnw / mvnw.cmd / .mvn/     # 与样例一致，only-script wrapper
├── Jenkinsfile                 # 对齐 auto-test 的 Jenkins 约定，增加 native 阶段
├── docs/
│   ├── design.md               # 本文
│   └── ops.md                  # （M2 产出）部署手册
├── ops/                        # 部署模板：systemd unit/timer、cron 片段、Dockerfile.native
├── batch-common/               # 公共库（普通 jar，不可执行）
│   └── src/{main,test}/...
└── batches/
    ├── pom.xml                 # 批处理应用父项目：可执行产物、运行期依赖、native profile
    ├── batch-sample/           # 样例迁移后的参考实现（同时是公共能力的活样板）
    ├── batch-<domain-a>/
    └── batch-<domain-b>/
```

- **为什么用聚合多模块而不是多仓库**：样例的版本漂移（问题 D）说明"每个项目各写一份 pom + 各自记录版本"必然失配；
  聚合后 Boot/MyBatis/native 插件版本只有一处，`./mvnw verify` 一次覆盖全量。
  代价是**发布耦合**（改父 POM 会影响所有模块），用第 7 章的"按模块选择性构建"和 CI 分阶段缓解。
- **不引入嵌套 git 仓库**：`native-batch` 是 `serenity-auto-test` 仓库的子目录，沿用外层版本管理。

### 4.2 模块职责与依赖规则

| 模块 | 打包 | 职责 | 允许依赖 |
| --- | --- | --- | --- |
| 根 `pom.xml` | pom | 版本治理、插件治理、`native` profile、enforcer | `spring-boot-starter-parent` |
| `batch-common` | jar | 启动/退出码、运行日志与摘要、多数据源样板、库初始化、配置默认值、测试基类 | Boot/Batch/MyBatis-Plus（Hutool 等第三方库只在根 POM 登记版本，按需引入） |
| `batches/batch-<x>` | jar（fat jar + native） | 该项目的作业定义、Reader/Processor/Writer、实体、Mapper、`schema*.sql`、`application.yml` | `batch-common` + 自身需要 |

依赖规则（用 enforcer/archunit 类检查守住，M1 落地）：

- R1 `batch-common` **不得**依赖任何 `batches/*`。
- R2 `batches/*` 之间**不得**互相依赖（需要共享业务逻辑 → 显式提升到 `batch-common` 评审，避免隐性耦合）。
- R3 业务包名 `com.example.batch.<name>`，公共包名 `com.example.batch.common.*`。
- R4 版本号只在根 POM 出现；模块 POM 里禁止写 `<version>`（第三方依赖一律继承管理）。

### 4.3 单个 batch 模块的标准目录

```text
batches/batch-<name>/
├── pom.xml
└── src/
    ├── main/java/com/example/batch/<name>/
    │   ├── <Name>BatchApplication.java     # main；标注作业应用身份
    │   ├── config/                         # Job/Step 装配 + 本项目数据源声明
    │   ├── batch/                          # reader/processor/writer（业务）
    │   ├── domain/  mapper/{primary,<name>}/ # 实体与 Mapper（按数据源分包，如 primary/robin/rsl）
    │   └── ...
    ├── main/resources/
    │   ├── application.yml                 # 只写本项目差异项
    │   ├── schema.sql / schema-*.sql       # 幂等 DDL 参考（启动时不执行，D-005）
    │   └── logback-spring.xml              # 3 行：include 公共片段
    └── test/java/...                       # 继承 batch-common 的测试基类
```

---

## 5. 公共能力抽取

### 5.1 抽取边界

**抽（横切且有事故成本）**

| 能力 | 不抽的后果（样例已证明或可推断） |
| --- | --- |
| 启动与退出码收尾 | 失败退出 0，调度器看不见（问题 A，实测） |
| 运行日志 + 运行摘要 | cron 场景无日志、无运行维度关联（问题 C） |
| 多数据源装配样板 | 每项目复制 ~45 行 × N 个数据源，易漏 `@MapperScan` 绑定导致写错库 |
| 库表初始化封装 | 每个非主数据源都要手写 `DatabaseInitializationSettings` |
| 配置默认值 | 每项目重复写 `web-application-type:none`、`initialize-schema:never` 等 |
| 测试基类 + 断言 | 测试误写用户真实库（样例靠约定 `target/*.db`，缺强制） |

**不抽（保持项目内显式）**

- 作业/步骤定义与 chunk 大小、跳过/重试策略：属于业务语义，各项目差异大，统一会制造"看不见的行为"。
- Reader/Processor/Writer 基类：样例三个类各十几行且语义清晰，抽象成基类只会增加间接层。
- 领域实体与 Mapper：无法跨项目复用。
- 实例互斥与并发防护：按 D-003 不内置，交给调度侧的"不重叠触发"配置与作业侧幂等。
- **不做**统一"运行元数据库/作业状态机"：与样例刻意采用的无资源 `JobRepository` 冲突（见 11.4 与 D-002）。
- **不做** YAML/注解式作业 DSL：会把 Spring Batch 的显式装配变成隐式约定，AOT 下也更难排查。

### 5.2 启动与退出码（公共能力 P1）

**问题**：Boot 只在异常或显式 `SpringApplication.exit(...)` 时输出 `ExitCodeGenerator` 的结果（2.3 实测）。

**方案**：`batch-common` 提供一个自动装配的"退出码收尾器"——一个排序在最后（`Ordered.LOWEST_PRECEDENCE`）的
`ApplicationRunner`，在 `JobLauncherApplicationRunner` 执行完之后调用 `System.exit(SpringApplication.exit(context))`。
Boot 自带的 `JobExecutionExitCodeGenerator`（监听 `JobExecutionEvent`）已经把作业状态收集好，无需自己维护状态。
实测效果：作业 FAILED 时退出码 `5`，COMPLETED 时 `0`。

**退出码契约（写入运维文档，调度器按此判断）**

| 退出码 | 含义 | 来源 |
| --- | --- | --- |
| 0 | 作业 COMPLETED | `BatchStatus.COMPLETED.ordinal()` |
| 4 | 作业 STOPPED | `STOPPED.ordinal()`（本设计不主动停止，保留语义） |
| 5 | 作业 FAILED | `FAILED.ordinal()` |
| 6 | 作业 ABANDONED | `ABANDONED.ordinal()` |
| 7 | 作业 UNKNOWN | `UNKNOWN.ordinal()` |
| 1 | 启动/上下文失败（配置错、库不可写、Bean 装配失败） | SpringApplication 异常默认 |

是否需要把失败统一归一到 `1` 见待确认项 P-11；默认保留 Boot 语义（不隐藏 `BatchStatus` 信息）。

**同时必须做的事**：启动期 fail-fast。数据库文件目录不存在/不可写时，样例会抛出几十行 SQLite 栈并退出 1；
公共层在**配置加载之后、任何 Bean 创建之前**（`EnvironmentPostProcessor`）创建并校验目录，
覆盖 `spring.datasource.url` 与 `batch.datasource.*.url`，配置错误时输出一行可读错误后再退出 1。

### 5.3 运行上下文与日志（公共能力 P2）

- **运行标识**：沿用 `run.id` 作为一次运行的唯一标识，缺省退回 `JobExecution` id；
  外部调度器用 `run.id=<外部ID>` 传入（Spring Boot 批处理参数约定，**不带** `--`，且会被解析为 String），
  便于与调度系统对账。写入 `JobParameters` 后由日志 MDC 携带。
- **作业监听器**：`JobExecutionListener.beforeJob/afterJob` 把 `run_id / job_name / app` 放入 MDC 的 scope，
  退出时清理；`afterJob` 输出**一行结构化运行摘要**（便于 grep 与采集）：

```text
BATCH_RUN app=batch-sample job=sampleJob run_id=1766000000000 status=COMPLETED read=2 write=2 duration_ms=32 exit=0
```

- 可选输出 JSON 行（`batch.run.summary.format=json`），供日志采集侧直接解析；默认纯文本 key=value。
- 步骤级耗时由 Spring Batch 自带 `AbstractStep` 日志覆盖，不重复实现。
- 失败时**保留 Spring Batch 原有异常栈**（不吞异常、不降级为 warning），只额外补一条摘要行。

### 5.4 多数据源装配（公共能力 P3）

**保持样例的"代码显式声明"模式**，只把可复制的样板收敛为工厂方法：

- 公共提供静态支持类（如 `BatchDataSourceSupport`）：
  `hikari(props)` → `sqlSessionFactory(dataSource, mybatisPlusProperties, ctx)` → `sqlSessionTemplate(sf)` →
  `transactionManager(ds)` 四个工厂方法，封装样例里 `MybatisSqlSessionFactoryBean` + `SpringBootVFS` +
  `MybatisConfiguration` + `applyTo` 的重复逻辑。
- 每个项目仍**显式**写自己的 `@Configuration` + `@MapperScan(basePackages=..., sqlSessionTemplateRef=...)`，
  只是方法体变成一行委托。
- 配置键统一为 `batch.datasource.<name>.*`（`url/username/password/hikari.*/schema`），
  primary 继续复用 `spring.datasource.*` 以保住 Boot 自动配置与 `JdbcTemplate` 的习惯写法。
- 主数据源为 H2 内存库（`jdbc:h2:mem:${spring.application.name};DB_CLOSE_DELAY=-1`，D-004）；
  其他库按前缀命名（如 `robin`、`rsl`），连接信息所有项目共用、收口在 `batch-defaults.yml`，
  支持不同类型（混合，示例中 robin 为 H2、rsl 为 SQLite）；凭据通过环境变量注入。

**为什么不改成"按配置动态注册数据源"**：Bean 定义必须构建期确定（C3）。属性驱动的动态注册会让
native 镜像里的 Bean 定义与运行期配置不一致，属于 AOT 反模式；同时 `@MapperScan` 的包与
`SqlSessionTemplate` 的绑定关系会从"编译期可见"退化为"配置期碰运气"。
代价是每新增一个数据源要写一个 20 行左右的 `@Configuration`，这是**可接受且显式**的成本。

**连接参数**：H2 主库与 robin 只需 `maximum-pool-size: 1`；SQLite 命名库（rsl）另配
`connection-init-sql: 'PRAGMA busy_timeout=5000'`（SQLite 单写者，问题 E），
是否开 `journal_mode=WAL` 作为可选项。SQLite 专属参数只放在 SQLite 数据源下，不能配到 H2 上。

### 5.5 库表初始化（公共能力 P4，D-005）

- 批处理启动时**不执行任何 `.sql` 脚本**：`spring.sql.init.mode=never`，主库不自动跑 `schema.sql`；
  命名数据源也不再注册 `DataSourceScriptDatabaseInitializer`，`BatchDataSourceSupport.schemaInitializer(...)`
  与 `batch.datasource.<name>.schema` 配置均已移除（D-005）。
- 表结构由外部/DBA 预先创建与管理；仓库内的 `schema*.sql` 仅作为 DDL 参考与测试夹具，不参与应用启动。
  DDL 脚本必须**幂等**且按库方言书写（主库/`robin` 用 H2 的 `GENERATED BY DEFAULT AS IDENTITY`，
  `rsl` 用 SQLite 的 `AUTOINCREMENT`）。
- 集成测试需要表结构时，由测试代码用 `ResourceDatabasePopulator` 显式执行 `schema*.sql`。
- 约定：**不引入 Flyway/Liquibase**（表结构演进不在当前范围内，D-002），确需时另行决策。

### 5.6 配置默认值（公共能力 P5）

`batch-common` 提供 `classpath:batch/batch-defaults.yml`，各项目 `application.yml` 用
`spring.config.import: classpath:batch/batch-defaults.yml` 引入，统一收口这些重复项：

```yaml
spring:
  main:
    web-application-type: none
  batch:
    job:
      enabled: true
    jdbc:
      initialize-schema: never
  sql:
    init:
      mode: never   # 启动时不执行任何 .sql 脚本（D-005）
  datasource:
    url: jdbc:h2:mem:${spring.application.name};DB_CLOSE_DELAY=-1
    driver-class-name: org.h2.Driver
    hikari:
      maximum-pool-size: 1
batch:
  datasource:
    robin:
      url: ${ROBIN_DB_URL:jdbc:h2:mem:robin;DB_CLOSE_DELAY=-1}
      driver-class-name: ${ROBIN_DB_DRIVER:org.h2.Driver}
      hikari:
        maximum-pool-size: 1
    rsl:
      url: ${RSL_DB_URL:jdbc:sqlite:${RSL_DB_PATH:./data/rsl.db}}
      driver-class-name: ${RSL_DB_DRIVER:org.sqlite.JDBC}
      hikari:
        maximum-pool-size: 1
        connection-init-sql: 'PRAGMA busy_timeout=5000'
logging:
  pattern:
    console: '... [${spring.application.name:-}] [%X{run_id:-}] ...'
  file:
    name: ${BATCH_LOG_DIR:./logs}/${spring.application.name}/${spring.application.name}.log
  logback:
    rollingpolicy:
      max-file-size: 50MB
      max-history: 30
```

注意：`spring.config.import` 读取的是 classpath 资源，**native 镜像需要资源提示**；
`batch-common` 通过 `BatchRuntimeHints` 注册 `batch/batch-defaults.yml` 与 `application-*.yml`，
`batch-sample` 的 native 二进制已实测可读到公共配置并正常完成作业（P-09 已解决）。

日志统一用 Boot 的 `logging.*` 属性配置（pattern、文件路径、滚动策略），**不额外提供 logback 片段**：
少一个 classpath 资源就少一处 native 资源提示依赖，且 MDC 槽位在 pattern 里已足够表达。

### 5.7 测试支撑（公共能力 P6）

- 公共测试基类 `AbstractBatchIntegrationTest`：
  - 统一关闭"启动即跑作业"（`spring.batch.job.enabled=false`）与"退出码收尾"
    （`batch.run.exit-code.enabled=false`），避免测试进程被 `System.exit` 结束；
  - 提供 `temporaryDatabase(name)` 生成 `target/<app>-<nanos>.db` 路径，文件型数据源（如 SQLite 的 rsl）
    由子类用 `@DynamicPropertySource` 指向它，**强制隔离**；H2 内存库无需临时文件；
  - 启动时不执行 `.sql`（D-005），需要表结构的测试自行用 `ResourceDatabasePopulator` 显式执行 `schema*.sql`；
  - "无 `BATCH_%` 表"的断言在测试内用 `JdbcTemplate` 直接查 `sqlite_master`（SQLite）或
    `INFORMATION_SCHEMA.TABLES`（H2）表达，不额外封装。
- 公共能力自身用**纯单元测试**（无 Spring 上下文）覆盖退出码映射、摘要格式、`run.id` 解析，避免测试套件变慢。
- `batch-common` 以 `test-jar` 形式发布测试支撑（`maven-jar-plugin`），避免为测试支撑单开模块。

### 5.8 实例互斥（不提供，D-003）

重复触发导致的并发执行**不由公共层兜底**：`batch-common` 不提供文件锁/单实例锁，也不新增退出码。
防护职责明确拆成两半：

- **调度侧不重叠触发**：systemd `oneshot` 串行、k8s CronJob `concurrencyPolicy: Forbid`、控制面调度互斥，或外层锁脚本；
- **作业侧写幂等**：重复执行不产生重复数据（`INSERT OR REPLACE`、先删后插、自有水位表）。

理由见 D-003：锁的形态与部署方式强绑定，且锁失败需要独立退出码，会把"调度配置错误"引入退出码契约。

---

## 6. 依赖与版本治理

**单一事实来源**

- 根 POM 以 `spring-boot-starter-parent:4.2.0` 为父：Spring、Batch、Jackson、Hikari、Logback、Micrometer、
  **sqlite-jdbc**、GraalVM `native-maven-plugin` 版本全部由它决定（样例未写版本即可构建，已实测）。
- 仅两组属性需要自己固定（与样例一致，便于按需升级）：
  `mybatis-plus.version=3.5.19`、`hutool.version=5.8.48`；在根 `<dependencyManagement>` 中声明版本，
  模块只写 `groupId/artifactId`。

**规则**

| 规则 | 理由 |
| --- | --- |
| 模块 POM 不出现第三方版本号 | 杜绝样例那种"README/pom 各说一套"的漂移 |
| 依赖引入必须经过 `batch-common` 的 BOM 评审后再进项目 | 防止各项目各自引入 native 不友好的库 |
| `maven-enforcer-plugin`：`requireJavaVersion 25`、`requireMavenVersion 3.9+`、`dependencyConvergence`、`requireReleaseDeps`（CI 用） | 版本冲突与 JDK 漂移在构建期暴露 |
| SQLite 驱动不主动锁版本（跟随 Boot BOM） | 与 Boot 的 native 元数据保持一致；升级 Boot 时同步重建二进制 |
| 升级流程：一处改 → `./mvnw clean verify` 全绿 → 重建受影响模块的 native 二进制 → 更新 `docs/` 版本表 | 修正问题 D |
| 定期 `./mvnw versions:display-dependency-updates` 只作为信息，不自动升级 | 避免不可控变更 |

**native 相关治理**

- 新增依赖前必须确认：有 reachability metadata（样例构建会从元数据仓库拉取）、无运行期动态代理/反射、
  无运行期扫描 classpath 的行为。
- 引入需要反射的库时，把 `@ImportRuntimeHints` 等 hint 写在**引入该库的模块**里，公共层只放通用 hint。
- CI 中 native 构建**必须**与 JVM 构建同源（同一 commit），避免出现 2.3 观察到的"二进制内 sqlite 3.53.2.1 / jar 3.53.4.0"错配。

---

## 7. 构建与打包

**常用命令（全部走 `./mvnw`）**

```bash
./mvnw clean verify                                  # 全量：编译 + 测试 + 打包 fat jar
./mvnw -pl batches/batch-sample -am package -DskipTests   # 只构建某项目及其依赖
./mvnw -Pnative -pl batches/batch-sample -am install -DskipTests        # 先安装 batch-common 等依赖
./mvnw -Pnative -pl batches/batch-sample native:compile -DskipTests     # 产出 native 二进制（不能加 -am）
JAVA_HOME=<graalvm-25> ./mvnw -Pnative ...           # 本机 native 构建前提（JAVA_HOME 需指向含 lib/svm/schemas 的真实 JDK home）
```

**profile 设计**

- 根 POM 定义 `native` profile（与样例同构）：`spring-boot-maven-plugin:process-aot` +
  `native-maven-plugin`。**只对声明了插件的应用模块生效**——`batch-common` 不声明，避免被 AOT/repackage。
- 应用模块仅声明 `spring-boot-maven-plugin`（不使用 `spring-boot-starter-parent` 之外的额外打包插件）。
- 测试与 native 分离：`verify` 不跑 native（太慢）；native 由 CI 独立阶段或在 `-Pnative` 下显式目标触发。

**产物命名与落位**

| 形态 | 命名 | 用途 |
| --- | --- | --- |
| fat jar | `batch-<name>-<version>.jar` | 开发、排障、native 不可用时的兜底 |
| native | `batch-<name>-<version>-<os>-<arch>` | 生产主产物（Linux amd64/arm64） |

- 文件名带 os/arch，避免误把 mac 二进制拷到 Linux（native 不能跨平台）。
- 可复现构建：根 POM 设 `project.build.outputTimestamp`，让同 commit 的 jar 字节稳定，便于比对。

**native 的生产构建位置**

native 必须在目标平台构建。生产 Linux 版由 `ops/Dockerfile.native`（基于 GraalVM 25 社区镜像，具体 tag 见 P-03）
在构建机/CI 内产出，产物作为流水线工件发布；开发机只构建本机可用二进制用于验证。

---

## 8. 配置与环境管理

**配置优先级（从高到低，全部沿用 Spring Boot 原生机制，不自研）**

1. 命令行参数（`--run.id=`、`--spring.batch.job.name=`）
2. 环境变量（`ROBIN_DB_URL`、`RSL_DB_URL`、`RSL_DB_PATH`、`SPRING_PROFILES_ACTIVE` 等）
3. 外部配置文件：`file:./config/application.yml`（部署目录内，随环境下发）
4. jar 内 `application.yml`（项目差异项）
5. `classpath:batch/batch-defaults.yml`（公共默认值）

**硬性约定**

- **仓库内不出现任何机器绝对路径**（修问题 B）。路径类配置一律 `环境变量 + 相对默认值`：
  主数据源是 H2 内存库，无需路径；命名数据源连接地址用环境变量占位符，如
  `${ROBIN_DB_URL:jdbc:h2:mem:robin;DB_CLOSE_DELAY=-1}`、`${RSL_DB_URL:jdbc:sqlite:${RSL_DB_PATH:./data/rsl.db}}`，
  dev/stg/prod 的具体地址由部署侧注入（环境变量清单见根目录 `.env.example`）。
- 配置键统一前缀：业务无关的放 `batch.*`；数据源放 `batch.datasource.<name>.*`；
  保留 Spring 原生键（`spring.datasource.*`、`spring.batch.*`、`logging.*`）不改名。
- 环境用 profile 表达（`local` / `test` / `prod`），**但 profile 文件里不放机器/IP**；
  环境相关的值全部通过环境变量或外部 `config/application.yml` 注入。
- 启动期校验：数据库目录可写、`spring.application.name` 与作业名存在、必要配置非空；
  失败给**一行**可读错误 + 退出码 1，不吐整段栈（栈只进日志文件）。

**密钥**：H2 内存库与 SQLite 场景无凭据。命名数据源若接入服务型数据库，凭据通过环境变量注入，
不写进 `batch-defaults.yml`；密钥管理沿用仓库既有方案（`jasypt` 目录的 starter 或
`springboot-backend` 的 Vault 用法），见 P-08。

---

## 9. 日志与运行监控

**日志落地**

- 控制台 + 文件双输出；文件路径 `${BATCH_LOG_DIR:./logs}/${spring.application.name}/`，
  按天+大小滚动，保留 30 天（可配）。
- pattern 在默认基础上补 `app` 与 `run_id`（MDC），保证一条日志能定位到"哪个项目、哪次运行"。
- 生产由 systemd/journald 或日志采集器接管（stdout 也保留完整输出），文件日志作为**兜底证据**。
- 日志编码 UTF-8；时区显式设为容器/主机的 `Asia/Shanghai`（样例本机即该时区），时间格式带偏移量。

**运行监控（无 Web 的现实约束）**

不用 actuator HTTP（C2），JMX 在 native 下不可用，因此监控信号收敛为三种低成本载体：

| 信号 | 内容 | 消费方 |
| --- | --- | --- |
| 进程退出码 | 第 5.2 章退出码表 | cron/systemd/k8s/调度平台 |
| `BATCH_RUN` 摘要行 | app/job/run_id/status/read/write/duration/exit | 日志采集与检索 |
| 可选心跳文件 | 长作业定期更新 `run/<run_id>.heartbeat`（含时间戳与当前 step） | 外部看门狗判断卡死（P-05） |

- 不做常驻 metrics 端点：Micrometer 虽在 classpath（Batch 传递依赖），但没有后端也没有暴露通道，引入即为噪音。
- 观测边界写清楚：**作业内部指标（吞吐、跳过数）属于项目自身日志责任**；公共层只保证"运行维度"统一字段。

---

## 10. 部署与运维

**目录布局（Linux 单机，多项目共存）**

```text
/opt/native-batch/<app>/
├── current -> releases/<version>/      # 软链，回滚即改指向
├── releases/<version>/{batch-<app>, batch-<app>.jar}
└── conf/application.yml                # 环境差异（外部配置）
/var/lib/native-batch/<app>/data/       # SQLite 命名库文件（如 rsl.db）
/var/log/native-batch/<app>/            # 日志
```

**运行方式**

| 方式 | 适用 | 要点 |
| --- | --- | --- |
| cron | 简单、无守护需求 | 必须按退出码判定；`MAILTO` 或包装脚本告警；**重叠防护由 cron 配置/外层脚本负责**（D-003） |
| systemd `Type=oneshot` + `.timer` | 推荐 | 天然拿到退出码与 journald 日志；`OnFailure=` 直接接告警 |
| k8s CronJob | 有集群时 | 以 `exitCode` 判定；`concurrencyPolicy: Forbid`；`activeDeadlineSeconds` 防挂死 |

**运维契约**

- 退出码表（5.2）是调度与告警的唯一判据；`0` 之外一律视为异常。
- **重跑与幂等**：无 `JobRepository` 就没有"断点续跑/失败重试"。重跑 = 再跑一次，因此
  每个项目必须做到写侧幂等（`INSERT OR REPLACE`/先删后插/自有水位表 `batch_watermark`）。
  这条是强约束，必须写进各项目 README；公共层不提供水位表/运行历史（D-002）。
- **回滚**：保留最近 N 个 release 目录，切 `current` 软链；jar 兜底形态可用于快速对比排障。
- **资源**：native 默认堆按物理内存比例，建议在 unit 里显式 `-Xmx`（如 `512m`）；
  jar 形态给 `-Xms64m -Xmx512m`（数值待压测确认）。
- **JVM 参数**：JDK 25 下需补 `--enable-native-access=ALL-UNNAMED` 以消除 sqlite-jdbc 的受限方法警告
  （jar 形态；native 二进制无需）。
- **并发**：H2 内存主库按进程隔离；SQLite 命名库是单写者 —— 跨项目**禁止**共写同一文件（问题 E 的根因）。

---

## 11. 技术取舍

### 11.1 聚合多模块 vs 各自独立仓库

选**聚合**。收益：版本单点治理（修问题 D）、公共能力可编译期复用、一次 CI 覆盖全量。
代价：父 POM 变更影响面大。缓解：按模块构建（`-pl -am`）、CI 分阶段、公共层改动需评审。

### 11.2 一项目一可执行 vs 单应用多 Job

选**一项目一可执行**，允许一个项目内含多个 Job 但只配一个主 Job。
依据：实测 `spring.batch.job.name` 是单值，多 Job 同应用时**必须**每次显式指定名字，否则启动直接断言失败；
且 native 按应用编译，混装会让依赖与镜像互相牵制。代价：相同依赖在多个二进制里重复（native 单件 54 MB），
对几十个批任务的规模可接受。

### 11.3 native 优先 + jar 兜底

收益：启动 ~1 s 级、无常驻 JVM、目标机不装 JDK、内存占用低，契合"短命批任务"。
代价：必须目标平台构建（不能交叉编译）、元数据仓库依赖网络、对反射/资源敏感、构建更慢。
结论：**双产物同源**，生产用 native，jar 保证任何时候都能在任意有 JVM 的机器上复现问题。

### 11.4 保留无资源 `JobRepository`（不建 `BATCH_*` 表）

收益：零元数据维护、库文件干净、语义简单（每次启动都是新跑）、与样例 AGENTS.md 的既定规则一致。
代价：**没有重启/断点续跑、没有运行历史、没有重复执行防护**。
缓解：退出码 + 摘要日志 + 项目自有水位表 + 调度侧不重叠触发（D-003）。若将来确需断点续跑，必须新增决策（见 D-002），
不能"顺手加个 JDBC job repository"——那会同时引入 `BATCH_*` 表与 schema 演进问题。

### 11.5 显式多数据源 vs 动态注册

选**显式**。AOT/native 要求 Bean 定义构建期确定；动态注册会让镜像与运行期配置脱钩。
公共层只消除样板，不消除声明。

### 11.6 主库 H2 内存 + 命名数据源（D-004，取代 D-001）

**已定（D-004）**：主数据源是 H2 内存库，只承载作业过程数据，进程退出即销毁、每次启动即空库；
其他数据库按 `batch.datasource.<name>.*` 前缀命名（如 `robin`、`rsl`），连接信息所有项目共用、
收口在 `batch-defaults.yml`，支持混合类型（示例中 robin=H2、rsl=SQLite）。
最终结果必须写入命名数据源，不能只留在内存主库。
SQLite 命名库沿用"单写者、连接池小值、`busy_timeout`"约束（见 10 章"并发"）；
H2 在 GraalVM native 下的可达性元数据已在 `batch-sample` 首次 native 构建中验证通过（P-09）。

### 11.7 公共模块"薄" vs 自研批处理框架

选**薄**。样例 13 个文件已验证"Spring Batch 原生装配足够表达简单批处理"；
自研框架会让业务方学一套新约定、让 AOT 行为更难预测，且收益只体现在首次复制粘贴。

---

## 12. 待确认项

> 样例未覆盖但必须决策。每项给出建议方案；未拍板前按"建议方案"执行，并记录到后续的 `DECISIONS.md`。

| 编号 | 问题 | 建议方案 | 影响面 |
| --- | --- | --- | --- |
| P-01 | 首批要纳入的 batch 项目清单、归属团队与命名 | 先把样例迁移为 `batch-sample` 作参考实现，再按域逐个迁入；命名 `batch-<domain>` | 直接影响模块划分与迁移顺序 |
| P-03 | 生产产物形态与目标平台 | native 为生产主产物（Linux amd64 优先，arm64 按需），jar 兜底；GraalVM 25 容器镜像 tag 在 M2 固化 | 影响构建流水线与部署包 |
| P-04 | 触发方式 | 单机用 systemd `oneshot` + `timer`；有集群用 k8s CronJob；与 `rust-batch` 控制面集成则用其调度并通过退出码回传 | 决定部署模板与告警接入 |
| P-05 | 失败告警与日志采集通道 | 退出码非 0 触发告警（systemd `OnFailure=` / k8s Job 失败事件）；日志走 stdout 采集，文件日志兜底 | 监控设计（第 9 章） |
| P-08 | 配置中心与密钥管理 | 现阶段环境变量 + 外部 `config/application.yml` 足够；若将来接服务型 DB，复用仓库既有 `jasypt` starter 或 Vault 方案 | 第 8 章配置设计 |
| P-09 | native 资源提示验证（公共 `batch-defaults.yml`） | 在 `batch-sample` 首次 native 构建时实测：native 二进制能否读到公共 yml；不通过则改为模块内联配置 | 公共配置来源（5.6） |
| P-10 | 是否所有项目都需要双数据源 | 公共层只提供样板工厂，不默认装配；按需在项目内声明 | 避免为不用的能力付复杂度 |
| P-11 | 失败退出码是否归一化 | 建议保留 `BatchStatus.ordinal()`（0/4/5/6/7）以保留状态信息，运维文档给映射表；若调度系统只认 0/1，则加一层包装脚本映射 | 退出码契约 |
| P-12 | groupId/包名规范 | 沿用仓库现状 `com.example`；包 `com.example.batch.<name>`，公共 `com.example.batch.common` | 所有模块骨架 |
| P-13 | 日志语言、时区、字符集 | 日志文案用中文业务描述 + 英文 key；时区固定 `Asia/Shanghai`；全链路 UTF-8 | 第 9 章 |
| P-14 | `batch-common` 是否发布到私服 | 建议先只在本仓库内以 module 方式复用；出现仓库外消费者再发布 | 构建与依赖方式 |
| P-15 | CI 环境能力（Linux + GraalVM 25 + 内网 Maven/元数据仓库） | 需要一台 `maven-builder` 之外的 Linux native 构建节点；元数据仓库不可达时预置到本地仓库 | 第 7 章 native 构建 |

> **已定决策**：P-02（主库 = H2 内存库，命名数据源按前缀共享配置，D-004 取代 D-001）、
> P-06（不启用 `BATCH_*` 表、不引入迁移框架、不做断点续跑/运行历史；启动期不执行 `.sql` 由 D-005 修订）、
> P-07（不内置实例互斥锁）已拍板，不再列为待确认，详见 [DECISIONS.md](../DECISIONS.md) 的
> D-005 / D-004 / D-002 / D-003。
>
> **实现状态（2026-12-17）**：骨架已按本文落地（见 README 的「已定决策」）。
> P-09（native 资源提示）尚未验证，P-15（CI）尚未提供流水线。

---

## 13. 落地顺序与验收（只列判据，不做工期承诺）

| 阶段 | 内容 | 验收判据 |
| --- | --- | --- |
| M0 | 聚合 POM + `batch-common` 骨架 + `batch-sample`（迁移样例，含退出码收尾器、日志、配置默认值、测试基类）；`Jenkinsfile`、`AGENTS.md`/`DECISIONS.md` 随 M2 补齐 | `./mvnw clean verify` 全绿；`batch-sample` 作业失败时进程退出码为 5、成功为 0；`target/*.db` 中无 `BATCH_%` 表；库路径默认落在 `./data/` |
| M1 | 公共能力补全：多数据源工厂、库初始化封装、fail-fast 校验、多数据源示例工程；依赖规则检查 | 新增一个第二数据源只需 ~20 行 `@Configuration`；双库各读/写自己的库；模块间违规依赖无法编译 |
| M2 | native 双产物：Linux 容器构建、产物命名、`ops/` 模板（systemd/cron/Dockerfile）、`docs/ops.md` | Linux native 二进制可跑通同一作业；jar 与 native 同 commit；`--enable-native-access` 告警仅在 jar 形态存在且已按文档处理 |
| M3 | 批量迁入真实项目 + 运维联调（告警、日志采集、回滚演练） | 每个迁入项目都有：幂等说明、退出码可判定、日志可检索、软链回滚演练通过 |

---

## 14. 迁移清单：样例 → 本仓库

每个项目从样例复制骨架时，必须做以下改造（否则会带着问题 A~G 进入生产）：

1. 加退出码收尾器（否则失败退出码 0）。
2. 去掉所有机器绝对路径，SQLite 命名库改 `RSL_DB_PATH` / 相对默认值，并加启动期可写校验。
3. 依赖公共 `logging.*` 默认值把日志落到文件（`BATCH_LOG_DIR`），不需要每个项目自写 logback 配置。
4. 启动时不执行 `.sql`（D-005）：表结构由外部/DBA 管理，`schema*.sql` 仅作参考与测试夹具；测试显式执行。
5. 测试改用公共测试基类（临时库固定在 `target/`，并断言无 `BATCH_%` 表）。
6. 依赖版本全部上收根 POM，删除模块内 `<version>`。
7. SQLite 命名数据源补 `maximum-pool-size` 与 `busy_timeout`（必要时 WAL）；主库与 H2 命名库不配 SQLite 专属参数。
8. 统一 `spring.application.name` = artifactId，`run.id` 参数化。
9. 在 README 写明重跑幂等策略，并确认调度侧不会重叠触发（公共层不提供锁，D-003）。
10. 修正 README/AGENTS 中的版本描述，改为引用根 POM 的真实版本（消除问题 D）。
