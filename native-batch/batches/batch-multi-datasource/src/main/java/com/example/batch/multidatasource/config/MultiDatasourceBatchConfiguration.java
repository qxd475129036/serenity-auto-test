package com.example.batch.multidatasource.config;

import com.example.batch.common.run.BatchRunLoggingListener;
import com.example.batch.multidatasource.batch.PrimaryNoteItemReader;
import com.example.batch.multidatasource.batch.RobinNoteItemWriter;
import com.example.batch.multidatasource.batch.RslNoteItemWriter;
import com.example.batch.multidatasource.domain.PrimaryNote;
import org.springframework.batch.core.job.Job;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.job.builder.SimpleJobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.Step;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.PlatformTransactionManager;

/**
 * 多数据源作业：从主库读，分别写入 robin 与 rsl 两个命名库。
 *
 * <p>每个步骤的事务绑定**写入侧**的数据源，读取侧走自己的连接；
 * 跨库同事务刻意不做（不引入分布式事务/两阶段补偿）。
 */
@Configuration(proxyBeanMethods = false)
public class MultiDatasourceBatchConfiguration {

    @Bean
    Job multiDatasourceJob(
            JobRepository jobRepository,
            Step copyToRobinStep,
            Step copyToRslStep,
            ObjectProvider<BatchRunLoggingListener> runLoggingListener) {
        SimpleJobBuilder job = new JobBuilder("multiDatasourceJob", jobRepository)
                .start(copyToRobinStep)
                .next(copyToRslStep);
        BatchRunLoggingListener listener = runLoggingListener.getIfAvailable();
        if (listener != null) {
            job.listener(listener);
        }
        return job.build();
    }

    @Bean
    Step copyToRobinStep(
            JobRepository jobRepository,
            @Qualifier("robinTransactionManager") PlatformTransactionManager transactionManager,
            PrimaryNoteItemReader reader,
            RobinNoteItemWriter writer) {
        return new StepBuilder("copyToRobinStep", jobRepository)
                .<PrimaryNote, PrimaryNote>chunk(2)
                .transactionManager(transactionManager)
                .reader(reader)
                .writer(writer)
                .build();
    }

    @Bean
    Step copyToRslStep(
            JobRepository jobRepository,
            @Qualifier("rslTransactionManager") PlatformTransactionManager transactionManager,
            PrimaryNoteItemReader reader,
            RslNoteItemWriter writer) {
        return new StepBuilder("copyToRslStep", jobRepository)
                .<PrimaryNote, PrimaryNote>chunk(2)
                .transactionManager(transactionManager)
                .reader(reader)
                .writer(writer)
                .build();
    }
}
