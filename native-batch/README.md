# native-batch

多个 Spring Boot 一次性批处理项目的集合。每个 batch 项目是**独立可执行的一次性进程**（非 Web），
共享一套构建与公共能力；运行期不建 Spring Batch 的 `BATCH_*` 元数据表。

设计依据与取舍见 [docs/design.md](docs/design.md)，已拍板的决策见 [DECISIONS.md](DECISIONS.md)。

## 技术栈

- JDK 25、Spring Boot 4.2.0、Spring Batch 6.1.0（无资源 `JobRepository`）
- MyBatis-Plus 3.5.19、Hutool 5.8.48（版本在根 POM 管理，按需引入）
- 主数据源 H2 内存库、命名数据源按前缀共享配置（如 robin/rsl，D-004）、GraalVM Native Image（可选产物）
- Maven Wrapper（`./mvnw`，无需全局 Maven）

## 目录结构

```text
native-batch/
├── .env.example            # 环境变量模板（复制为 .env 使用）
├── pom.xml                 # 聚合 + 父 POM：版本与插件治理
├── DECISIONS.md            # 决策记录（日期/决策/理由/被否方案/影响范围）
├── batch-common/           # 公共能力、公共默认配置与 profile 配置（普通 jar + test-jar）
├── batches/                # 所有批处理应用的父项目（统一可执行产物与 native 构建）
│   ├── batch-sample/       # 最小可运行示例：一个 job + 一个 Tasklet 步骤
│   └── batch-multi-datasource/  # 多数据源示例：主库 H2 内存读，分别写 robin（H2）与 rsl（SQLite）
├── docs/design.md          # 设计文档
└── mvnw / .mvn/            # Maven Wrapper
```

依赖方向只有一条：`batches/*` → `batch-common`；`batch-common` 不依赖任何具体项目，`batches/*` 之间不互相依赖。

## 快速开始

```bash
./mvnw clean verify                                  # 编译 + 单元/集成测试 + 打包
SPRING_PROFILES_ACTIVE=local \
  java -jar batches/batch-sample/target/batch-sample-0.0.1-SNAPSHOT.jar
```

数据源默认值定义在 `batch-common` 的公共 profile 文件（`application-local.yml`、`application-dev.yml`、`application-stg.yml`、`application-prd.yml`）中，运行时需指定 profile（本地用 `local`）。未指定 profile 时，`batch-sample` 会回退到 Spring Boot 自动配置的 H2 内存库（随机库名，不准备 `data/` 目录）。

指定 profile 后，主数据源为 H2 内存库（按应用名隔离，进程退出即销毁）；首次运行会在**进程工作目录**下自动创建 `logs/`（日志），以及为共享的 SQLite 命名库（rsl）准备 `data/` 目录，无需手工建目录。

指定日志目录与 rsl 库文件：

```bash
RSL_DB_PATH=/tmp/rsl.db BATCH_LOG_DIR=/tmp/demo-logs \
  SPRING_PROFILES_ACTIVE=local \
  java -jar batches/batch-sample/target/batch-sample-0.0.1-SNAPSHOT.jar
```

传入运行标识（Spring Boot 批处理参数约定为 `key=value`，注意**不带** `--`）：

```bash
SPRING_PROFILES_ACTIVE=local \
  java -jar batches/batch-sample/target/batch-sample-0.0.1-SNAPSHOT.jar run.id=20261217001
```

只构建某个项目：

```bash
./mvnw -pl batches/batch-sample -am package -DskipTests
```

多数据源示例（主库 H2 内存的 `alpha`/`beta` → robin（H2 内存）与 rsl（SQLite 文件）两个命名库）：表结构与种子数据见各模块的 `schema*.sql`，启动时不自动执行（D-005）。由于主库与 robin 都是 H2 内存库、每次启动为空库，直接 `java -jar` 会因表不存在以退出码 5 失败；完整链路（显式执行 DDL、写 robin/rsl、重复执行幂等）由集成测试验证：

```bash
./mvnw -pl batches/batch-multi-datasource -am test
```

重复执行不会在 robin / rsl 产生重复行（写侧幂等，D-002）。

启动时不执行任何 `.sql` 脚本（D-005），表结构由外部/DBA 预先创建；仓库里的 `schema*.sql` 仅作 DDL 参考与测试夹具，集成测试中由测试代码显式执行。

## 配置与环境变量

数据源默认值定义在 `batch-common` 的公共 profile 文件中，下表环境变量用于覆盖这些默认值：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `ROBIN_DB_URL` | `jdbc:h2:mem:robin;DB_CLOSE_DELAY=-1` | robin 命名数据源完整 JDBC URL |
| `ROBIN_DB_DRIVER` | `org.h2.Driver` | robin 驱动类名（换库类型时一并修改） |
| `RSL_DB_URL` | 未设置（回退到 `RSL_DB_PATH` 拼 SQLite URL） | rsl 命名数据源完整 JDBC URL |
| `RSL_DB_PATH` | `./data/rsl.db` | rsl SQLite 文件路径（仅在 `RSL_DB_URL` 未设置时生效） |
| `RSL_DB_DRIVER` | `org.sqlite.JDBC` | rsl 驱动类名（换库类型时一并修改） |
| `BATCH_DATASOURCE_ROBIN_USERNAME` / `PASSWORD` | 无 | robin 凭据（服务型数据库按需设置） |
| `BATCH_DATASOURCE_RSL_USERNAME` / `PASSWORD` | 无 | rsl 凭据（服务型数据库按需设置） |
| `BATCH_LOG_DIR` | `./logs` | 日志根目录（按应用名分目录） |
| `spring.batch.job.name` | 各项目指定 | 同一应用有多个 Job 时必须指定，否则启动失败 |
| `run.id` | JobExecution id | 命令行参数 `run.id=xxx`，用于与调度系统对账 |
| `batch.run.exit-code.enabled` | `true` | 关闭后不接管进程退出码（测试基类会关闭） |
| `batch.run.summary.enabled` | `true` | 关闭后不输出 `BATCH_RUN` 摘要 |

完整环境变量模板见 [.env.example](.env.example)，复制为 `.env` 后按环境填写（应用不会自动读取 `.env`，需由启动脚本或部署平台注入）。

配置优先级沿用 Spring Boot：命令行 > 环境变量 > 外部 `config/application-{profile}.yml` > 外部 `config/application.yml` > 公共 profile 文件 > 项目 `application.yml` > `batch-defaults.yml`。仓库内**不允许**出现机器绝对路径。

### 指定运行环境（profile）

环境用 Spring profile 表达，公共配置文件位于 `batch-common` 的 resources 根目录：`application-local.yml`、`application-dev.yml`、`application-stg.yml`、`application-prd.yml`。jar 与 native 二进制指定方式一致，两种写法同时存在时命令行参数优先：

```bash
# 方式一：命令行参数
java -jar batches/batch-sample/target/batch-sample-0.0.1-SNAPSHOT.jar --spring.profiles.active=local
./batches/batch-sample/target/batch-sample --spring.profiles.active=dev

# 方式二：环境变量（部署推荐）
SPRING_PROFILES_ACTIVE=dev ./batches/batch-sample/target/batch-sample
```

profile 文件只放默认值与环境变量占位符，不写具体机器/IP 和凭据；实际连接地址、路径与凭据通过环境变量注入（模板见 [.env.example](.env.example)）。应用**不会**自动读取 `.env` 文件，需由启动脚本 `source` 或部署平台（systemd `EnvironmentFile`、k8s 等）注入：

```bash
set -a
source .env
set +a
SPRING_PROFILES_ACTIVE=dev ./batches/batch-sample/target/batch-sample run.id=20261217001
```

也可以只覆盖单个环境变量：

```bash
SPRING_PROFILES_ACTIVE=stg \
ROBIN_DB_URL='jdbc:mysql://robin-host:3306/robin' \
ROBIN_DB_DRIVER=com.mysql.cj.jdbc.Driver \
RSL_DB_PATH=/var/lib/native-batch/batch-multi-datasource/data/rsl.db \
./batches/batch-multi-datasource/target/batch-multi-datasource
```

native 镜像已通过 `BatchRuntimeHints` 打包 `application-*.yml`，`--spring.profiles.active=dev` 与 `SPRING_PROFILES_ACTIVE=stg` 均已实测生效。

## 公共能力（batch-common）

| 能力 | 说明 |
| --- | --- |
| 退出码收尾 | 作业结束后用 `SpringApplication.exit` 输出真实退出码；否则作业 FAILED 时进程仍返回 0 |
| 运行日志 | `run_id` 注入 MDC（日志中 `[run_id]` 槽位），作业结束时输出一行 `BATCH_RUN ...` 摘要 |
| 数据源目录准备 | 启动早期为 SQLite 数据源（含 `batch.datasource.<name>.url`）创建并检查目录，配置错误给出可读中文错误并以退出码 1 结束 |
| 多数据源样板 | `BatchDataSourceSupport`：Hikari / MyBatis-Plus `SqlSessionFactory` / `SqlSessionTemplate` / 事务管理器 |
| 配置默认值 | `classpath:batch/batch-defaults.yml`：非 Web、启动即跑、不建 `BATCH_*`、启动时不执行任何 `.sql` 脚本（D-005）、日志落盘 |
| 环境 profile | `classpath:application-{local,dev,stg,prd}.yml`：主库 H2 内存、robin/rsl 默认连接信息（环境变量占位符）、环境日志级别 |
| native 资源提示 | `BatchRuntimeHints` 注册 `batch/batch-defaults.yml` 与 `application-*.yml`，确保打入 native 镜像 |
| 测试支撑 | `AbstractBatchIntegrationTest`（关闭启动即跑与退出码收尾，固定使用 local profile）+ `temporaryDatabase(...)`；以 test-jar 发布 |

作业装配处需显式挂载运行日志监听器（示例见
[SampleBatchConfiguration](batches/batch-sample/src/main/java/com/example/batch/sample/config/SampleBatchConfiguration.java)）：

```java
new JobBuilder("sampleJob", jobRepository)
        .listener(batchRunLoggingListener)   // 来自 batch-common 的 Bean
        .start(step)
        .build();
```

## 退出码

| 退出码 | 含义 |
| --- | --- |
| 0 | 作业 COMPLETED |
| 4 | 作业 STOPPED |
| 5 | 作业 FAILED |
| 6 | 作业 ABANDONED |
| 7 | 作业 UNKNOWN |
| 1 | 启动/上下文失败（配置错误、目录不可写、Bean 装配失败） |

退出码取 `BatchStatus.ordinal()`（与 Spring Boot 的 `JobExecutionExitCodeGenerator` 一致），
调度器/告警按"非 0 即失败"判断。

## 产物与运行形态（JVM / native）

每个 batch 模块按自身依赖情况选择产物形态：

| 形态 | 适用模块 | 构建前提 | 运行前提 |
| --- | --- | --- | --- |
| JVM（fat jar） | **全部模块** | JDK（版本见根 POM 的 `java.version`） | 目标机装有同一大版本的 JDK |
| native 二进制 | **仅限[模块清单](#模块清单)中标记为“可用”的模块** | GraalVM（JDK 版本与根 POM 的 `java.version` 一致）；只能在目标平台构建 | 目标机无需 JDK |

两种形态来自同一份代码，使用同一套配置、命令行参数与退出码，调度侧不需要区分。

### 用 JVM（fat jar）

```bash
./mvnw -pl batches/batch-sample -am package -DskipTests        # 替换为实际模块名
java -jar batches/batch-sample/target/batch-sample-0.0.1-SNAPSHOT.jar run.id=20261217001
```

- 产物是 `batches/<app>/target/<app>-<version>.jar`。
- jar 形态下 `sqlite-jdbc` 会输出 restricted method 警告，可加 `--enable-native-access=ALL-UNNAMED` 消除。

### 用 native

```bash
export JAVA_HOME=/path/to/graalvm-home                          # 替换为实际 GraalVM home，需含 lib/svm/schemas
./mvnw -pl batch-common -am install -DskipTests                 # 先安装 batch-common 到本地仓库
./mvnw -Pnative -pl batches/batch-sample native:compile -DskipTests
SPRING_PROFILES_ACTIVE=dev batches/batch-sample/target/batch-sample run.id=20261217001
```

- 先安装 `batch-common` 不需要 `-Pnative`，`-Pnative` 只用于最后的 `native:compile`；父 POM 通过 `relativePath` 解析，无需额外安装。
- `native:compile` 不能和 `-am` 一起用：它会对所有被选中的模块执行，父 POM 无 classpath 会失败；需先 `install` 依赖，再只对应用模块执行。
- 示例命令中的模块名 `batch-sample` 按实际模块替换；不要直接保留 `<...>` 占位符执行，shell 会把它当成重定向。
- native 产物是 `batches/<app>/target/<app>`（无版本号后缀）；macOS 上运行时需保留同目录的 `lib*.dylib`。
- `native` profile 只在 `batches/` 下的应用模块生效，`batch-common` 不参与 AOT/native 打包。
- 公共配置资源由 `batch-common` 的 `BatchRuntimeHints` 注册（`batch/batch-defaults.yml`、`application-*.yml`），新增公共资源文件时要同步登记。
- native 不能交叉编译：生产用的 Linux 二进制必须在 Linux 构建机/容器内产出，开发机构建的二进制只用于本机验证。
- 首次构建需要能访问 GraalVM reachability metadata 仓库。
- native 二进制必须与 jar 同一 commit 构建，避免两边依赖版本不一致。

### 判断一个模块能否用 native

native 是否可用**只能通过实际构建并运行来确认**，编译通过不代表可用。验证标准：

1. `native:compile` 构建成功。
2. 运行后作业 COMPLETED、退出码为 0。
3. 能读到公共配置（`batch-defaults.yml`、`application-*.yml`，日志目录、`run_id` 等生效）。

导致模块不能用 native 的典型原因：

- 依赖的库在运行期使用反射、动态代理或 classpath 扫描。
- 依赖的库没有 native reachability metadata（如闭源 JDBC 驱动）。

验证后的处理：

- **通过**：在下方清单登记为“可用”，native 构建只针对这些模块执行。
- **不通过且相关依赖无法替换**：登记为“仅 JVM”，生产直接发 jar。

保持模块可用 native 的写法要求：Bean 定义在构建期确定（不按运行期配置动态注册数据源）、`@MapperScan` 的包固定、
反射与资源提示写在引入对应库的模块里。

### 模块清单

| 模块 | JVM | native | 说明 |
| --- | --- | --- | --- |
| `batch-sample` | 可用 | 可用 | 已实测：构建成功，运行 COMPLETED、退出码 0，公共配置生效 |
| `batch-multi-datasource` | 可用 | 未验证 | |

新模块先按“未验证”登记，完成 native 构建与运行验证后再更新。

## 新增一个批处理项目

1. 在 `batches/` 下新建目录 `batch-<domain>`，复制 `batch-sample` 的 `pom.xml`（改 `artifactId`）与 `src` 骨架。
2. 把 `pom.xml` 里的模块登记到 [batches/pom.xml](batches/pom.xml) 的 `<modules>`。
3. 改 `application.yml` 的 `spring.application.name`、`spring.batch.job.name`（主库 H2 连接信息已在公共 profile 配置中），
   在 `config/` 下写作业装配，把 `schema.sql` 换成 H2 方言的幂等 DDL（启动时不执行，仅作参考），并按需添加 Mapper（`@MapperScan`）。

需要其他数据库时，按命名前缀 `batch.datasource.<name>.*` 声明：默认连接信息放 `batch-common` 的公共 profile 文件
（`application-{local,dev,stg,prd}.yml`，用环境变量占位符，实际地址与凭据走环境变量），
项目里只写 `@Configuration`/`@MapperScan`（照
[batch-multi-datasource](batches/batch-multi-datasource) 的 robin/rsl 写法），装配体全部委托给 `BatchDataSourceSupport`。

## 已定决策与待确认项

已在 [DECISIONS.md](DECISIONS.md) 拍板、代码按此执行的结论：

| 决策 | 事项 | 结论 |
| --- | --- | --- |
| **D-005**（修订 D-002） | 启动期是否执行 `.sql` | **不执行**：`spring.sql.init.mode=never`，命名数据源不注册 schema 初始化器；表结构由外部/DBA 管理，`schema*.sql` 仅作参考与测试夹具，测试显式执行 |
| **D-004**（取代 D-001） | 数据库选型与命名数据源 | 主数据源为 **H2 内存库**（profile 配置按应用名隔离，退出即销毁）；其他库按 `batch.datasource.<name>.*` 前缀命名（如 robin/rsl），默认连接信息所有项目共用、放公共 profile 文件 `application-{local,dev,stg,prd}.yml`，支持不同类型（混合），实际地址与凭据走环境变量 |
| **D-002**（原 P-06） | 断点续跑 / 运行历史 / 表结构演进 | **都不做**：不启用 `BATCH_*` 元数据表、不引入 Flyway/Liquibase；重跑 = 完整重跑，写侧幂等由各项目自己保证 |
| **D-003**（原 P-07） | 实例互斥 / 并发防护 | **不内置**：公共层不提供文件锁，也不新增退出码；重叠触发由调度侧配置避免，重复执行由作业侧幂等兜住 |

仍未拍板、按建议方案执行的事项：

| 编号 | 事项 | 当前落地方式（建议方案） | 若改判需要动什么 |
| --- | --- | --- | --- |
| P-09 | native 镜像中的资源提示（公共 yml 等）是否可用 | **已验证并解决**：`batch-common` 的 `BatchRuntimeHints` 注册 `batch/batch-defaults.yml` 与 `application-*.yml`，`batch-sample` native 实测可读到公共配置并正常完成作业 | 后续新增公共资源文件时同步在 `BatchRuntimeHints` 登记 |
| P-15 | CI 是否有 Linux + GraalVM 25 构建节点 | 未提供 `Jenkinsfile` | 需要确定性 native 产物时补流水线 |

其余待确认项（项目清单、触发方式、告警通道、密钥、退出码归一化等）见 [docs/design.md](docs/design.md) 第 12 章。
