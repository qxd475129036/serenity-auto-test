package com.example.batch.common.run;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.batch.core.job.JobExecution;
import org.springframework.batch.core.listener.JobExecutionListener;

/**
 * 把 run_id 放进 MDC，并在作业结束时输出一行运行摘要。
 *
 * <p>作业装配处需显式挂载：{@code new JobBuilder(...).listener(batchRunLoggingListener)}。
 */
public class BatchRunLoggingListener implements JobExecutionListener {

    public static final String RUN_ID = "run_id";

    private static final Logger log = LoggerFactory.getLogger(BatchRunLoggingListener.class);

    private final String applicationName;

    public BatchRunLoggingListener(String applicationName) {
        this.applicationName = applicationName;
    }

    @Override
    public void beforeJob(JobExecution jobExecution) {
        MDC.put(RUN_ID, BatchRunSummary.runId(jobExecution));
    }

    @Override
    public void afterJob(JobExecution jobExecution) {
        try {
            log.info(BatchRunSummary.of(applicationName, jobExecution).format());
        } finally {
            MDC.remove(RUN_ID);
        }
    }
}
