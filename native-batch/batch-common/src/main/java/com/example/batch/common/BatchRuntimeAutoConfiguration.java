package com.example.batch.common;

import com.example.batch.common.run.BatchExitCodeListener;
import com.example.batch.common.run.BatchRunLoggingListener;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.ImportRuntimeHints;
import org.springframework.core.env.Environment;

/**
 * 批处理运行期公共能力的自动装配入口。
 *
 * <p>被 {@code META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports} 引入，
 * 各批处理应用无需显式 @Import。
 */
@AutoConfiguration
@ImportRuntimeHints(BatchRuntimeHints.class)
public class BatchRuntimeAutoConfiguration {

    @Bean
    @ConditionalOnMissingBean
    @ConditionalOnProperty(prefix = "batch.run.summary", name = "enabled", matchIfMissing = true)
    BatchRunLoggingListener batchRunLoggingListener(Environment environment) {
        return new BatchRunLoggingListener(environment.getProperty("spring.application.name", "application"));
    }

    @Bean
    @ConditionalOnMissingBean
    @ConditionalOnProperty(prefix = "batch.run.exit-code", name = "enabled", matchIfMissing = true)
    BatchExitCodeListener batchExitCodeListener(ConfigurableApplicationContext applicationContext) {
        return new BatchExitCodeListener(applicationContext);
    }
}
