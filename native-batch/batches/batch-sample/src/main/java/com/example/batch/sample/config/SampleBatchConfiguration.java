package com.example.batch.sample.config;

import com.example.batch.common.run.BatchRunLoggingListener;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.batch.core.job.Job;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.job.builder.SimpleJobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.Step;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.infrastructure.repeat.RepeatStatus;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.PlatformTransactionManager;

/**
 * 最小可运行的作业装配：一个作业、一个 Tasklet 步骤，不含业务逻辑。
 *
 * <p>新增真实作业时，把 Tasklet 步骤换成 chunk(reader/processor/writer)；
 * 保持 {@code runLoggingListener} 挂载，运行摘要与运行维度日志才会生效。
 */
@Configuration(proxyBeanMethods = false)
public class SampleBatchConfiguration {

    private static final Logger log = LoggerFactory.getLogger(SampleBatchConfiguration.class);

    @Bean
    Job sampleJob(
            JobRepository jobRepository,
            Step sampleStep,
            ObjectProvider<BatchRunLoggingListener> runLoggingListener) {
        SimpleJobBuilder job = new JobBuilder("sampleJob", jobRepository).start(sampleStep);
        BatchRunLoggingListener listener = runLoggingListener.getIfAvailable();
        if (listener != null) {
            job.listener(listener);
        }
        return job.build();
    }

    @Bean
    Step sampleStep(
            JobRepository jobRepository,
            PlatformTransactionManager transactionManager,
            Tasklet sampleTasklet) {
        return new StepBuilder("sampleStep", jobRepository)
                .tasklet(sampleTasklet, transactionManager)
                .build();
    }

    @Bean
    Tasklet sampleTasklet() {
        return (contribution, chunkContext) -> {
            log.info("示例步骤执行完成（此处替换为项目的业务处理）");
            return RepeatStatus.FINISHED;
        };
    }
}
