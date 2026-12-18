package com.example.batch.common.run;

import java.time.Duration;
import java.time.LocalDateTime;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.job.JobExecution;
import org.springframework.batch.core.job.parameters.JobParameter;
import org.springframework.batch.core.step.StepExecution;

/**
 * 一次作业运行的结构化摘要，落成一行日志（{@code BATCH_RUN ...}）供检索与采集。
 *
 * @param application 应用名（spring.application.name）
 * @param jobName 作业名
 * @param runId 运行标识：取自作业参数 run.id，缺省为 JobExecution id
 * @param status 作业状态
 * @param readCount 所有步骤读取条数之和
 * @param writeCount 所有步骤写入条数之和
 * @param durationMillis 运行耗时；起止时间缺失时为 -1
 */
public record BatchRunSummary(
        String application,
        String jobName,
        String runId,
        BatchStatus status,
        long readCount,
        long writeCount,
        long durationMillis) {

    public static BatchRunSummary of(String application, JobExecution jobExecution) {
        long readCount = 0;
        long writeCount = 0;
        for (StepExecution stepExecution : jobExecution.getStepExecutions()) {
            readCount += stepExecution.getReadCount();
            writeCount += stepExecution.getWriteCount();
        }
        String jobName = jobExecution.getJobInstance() == null
                ? "unknown"
                : jobExecution.getJobInstance().getJobName();
        return new BatchRunSummary(
                application,
                jobName,
                runId(jobExecution),
                jobExecution.getStatus(),
                readCount,
                writeCount,
                durationMillis(jobExecution));
    }

    /**
     * 运行标识：优先取作业参数 run.id（命令行以 {@code run.id=xxx} 传入，类型可能是 String 或 Long），
     * 缺省时退回 JobExecution id。不能用 {@code JobParameters.getLong}，类型不符会直接抛异常。
     */
    public static String runId(JobExecution jobExecution) {
        JobParameter<?> parameter = jobExecution.getJobParameters().getParameter("run.id");
        if (parameter == null || parameter.value() == null) {
            return String.valueOf(jobExecution.getId());
        }
        return String.valueOf(parameter.value());
    }

    /**
     * 与 {@link com.example.batch.common.run.BatchExitCodeListener} 的进程退出码保持一致。
     */
    public int exitCode() {
        return status.ordinal();
    }

    public String format() {
        return "BATCH_RUN app=%s job=%s run_id=%s status=%s read=%d write=%d duration_ms=%d exit=%d"
                .formatted(application, jobName, runId, status, readCount, writeCount, durationMillis, exitCode());
    }

    private static long durationMillis(JobExecution jobExecution) {
        LocalDateTime startTime = jobExecution.getStartTime();
        LocalDateTime endTime = jobExecution.getEndTime();
        if (startTime == null || endTime == null) {
            return -1L;
        }
        return Duration.between(startTime, endTime).toMillis();
    }
}
