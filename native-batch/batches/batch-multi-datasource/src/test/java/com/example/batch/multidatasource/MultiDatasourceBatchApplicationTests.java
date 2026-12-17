package com.example.batch.multidatasource;

import static org.assertj.core.api.Assertions.assertThat;

import com.example.batch.common.test.AbstractBatchIntegrationTest;
import java.nio.file.Path;
import java.util.List;
import javax.sql.DataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.job.Job;
import org.springframework.batch.core.job.JobExecution;
import org.springframework.batch.core.job.parameters.JobParametersBuilder;
import org.springframework.batch.core.launch.JobOperator;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.init.ResourceDatabasePopulator;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

class MultiDatasourceBatchApplicationTests extends AbstractBatchIntegrationTest {

    private static final Path RSL_DATABASE = temporaryDatabase("multi-datasource-rsl");

    @DynamicPropertySource
    static void databaseProperties(DynamicPropertyRegistry registry) {
        // 主库与 robin 是 H2 内存库，无需临时文件；rsl 是 SQLite 文件库，指向 target 下的临时文件
        registry.add("batch.datasource.rsl.url", () -> "jdbc:sqlite:" + RSL_DATABASE);
    }

    @Autowired
    private JobOperator jobOperator;

    @Autowired
    private Job multiDatasourceJob;

    @Autowired
    private JdbcTemplate primaryJdbcTemplate;

    @Autowired
    @Qualifier("primaryDataSource")
    private DataSource primaryDataSource;

    @Autowired
    @Qualifier("robinDataSource")
    private DataSource robinDataSource;

    @Autowired
    @Qualifier("rslDataSource")
    private DataSource rslDataSource;

    @BeforeEach
    void initializeSchemas() {
        // 启动时不执行 .sql（D-005），测试显式执行 DDL 脚本准备表结构
        execute("schema.sql", primaryDataSource);
        execute("schema-robin.sql", robinDataSource);
        execute("schema-rsl.sql", rslDataSource);
    }

    private void execute(String script, DataSource dataSource) {
        new ResourceDatabasePopulator(new ClassPathResource(script)).execute(dataSource);
    }

    @Test
    void readsFromPrimaryAndWritesToRobinAndRsl() throws Exception {
        assertThat(runJob()).isEqualTo(BatchStatus.COMPLETED);

        JdbcTemplate robinJdbcTemplate = new JdbcTemplate(robinDataSource);
        JdbcTemplate rslJdbcTemplate = new JdbcTemplate(rslDataSource);
        assertThat(names(primaryJdbcTemplate, "primary_note")).containsExactly("alpha", "beta");
        assertThat(names(robinJdbcTemplate, "robin_note")).containsExactly("alpha", "beta");
        assertThat(names(rslJdbcTemplate, "rsl_note")).containsExactly("alpha", "beta");

        // 各库只有自己的表
        assertThat(countH2Tables(primaryJdbcTemplate, "robin_note")).isZero();
        assertThat(countH2Tables(robinJdbcTemplate, "primary_note")).isZero();
        assertThat(countSqliteTables(rslJdbcTemplate, "primary_note")).isZero();
        assertThat(countSqliteTables(rslJdbcTemplate, "robin_note")).isZero();
        // 三个库都不建 Spring Batch 元数据表
        assertThat(countH2Tables(primaryJdbcTemplate, "BATCH_%")).isZero();
        assertThat(countH2Tables(robinJdbcTemplate, "BATCH_%")).isZero();
        assertThat(countSqliteTables(rslJdbcTemplate, "BATCH_%")).isZero();
    }

    @Test
    void rerunIsIdempotentForNamedDatasourceWrites() throws Exception {
        assertThat(runJob()).isEqualTo(BatchStatus.COMPLETED);
        assertThat(runJob()).isEqualTo(BatchStatus.COMPLETED);

        assertThat(names(new JdbcTemplate(robinDataSource), "robin_note"))
                .containsExactly("alpha", "beta");
        assertThat(names(new JdbcTemplate(rslDataSource), "rsl_note"))
                .containsExactly("alpha", "beta");
    }

    private BatchStatus runJob() throws Exception {
        JobExecution execution = jobOperator.start(
                multiDatasourceJob,
                new JobParametersBuilder().addLong("run.id", System.nanoTime()).toJobParameters());
        return execution.getStatus();
    }

    private List<String> names(JdbcTemplate jdbcTemplate, String table) {
        return jdbcTemplate.queryForList("SELECT name FROM " + table + " ORDER BY id", String.class);
    }

    private Integer countH2Tables(JdbcTemplate jdbcTemplate, String namePattern) {
        return jdbcTemplate.queryForObject("""
                SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
                WHERE TABLE_SCHEMA = 'PUBLIC' AND UPPER(TABLE_NAME) LIKE UPPER(?)
                """, Integer.class, namePattern);
    }

    private Integer countSqliteTables(JdbcTemplate jdbcTemplate, String namePattern) {
        return jdbcTemplate.queryForObject("""
                SELECT COUNT(*) FROM sqlite_master
                WHERE type = 'table' AND name LIKE ?
                """, Integer.class, namePattern);
    }
}
