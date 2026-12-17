package com.example.batch.sample;

import static org.assertj.core.api.Assertions.assertThat;

import com.example.batch.common.test.AbstractBatchIntegrationTest;
import org.junit.jupiter.api.Test;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.job.Job;
import org.springframework.batch.core.job.JobExecution;
import org.springframework.batch.core.job.parameters.JobParametersBuilder;
import org.springframework.batch.core.launch.JobOperator;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

class SampleBatchApplicationTests extends AbstractBatchIntegrationTest {

    @Autowired
    private JobOperator jobOperator;

    @Autowired
    private Job sampleJob;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Test
    void runsSampleJobWithoutExecutingSqlScripts() throws Exception {
        JobExecution execution = jobOperator.start(
                sampleJob,
                new JobParametersBuilder().addLong("run.id", System.nanoTime()).toJobParameters());

        assertThat(execution.getStatus()).isEqualTo(BatchStatus.COMPLETED);
        // 启动时不执行任何 .sql 脚本（D-005），主库不会自动建表
        assertThat(countTables("%")).isZero();
    }

    private Integer countTables(String namePattern) {
        return jdbcTemplate.queryForObject("""
                SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
                WHERE TABLE_SCHEMA = 'PUBLIC' AND UPPER(TABLE_NAME) LIKE UPPER(?)
                """, Integer.class, namePattern);
    }
}
