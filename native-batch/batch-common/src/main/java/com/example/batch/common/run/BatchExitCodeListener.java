package com.example.batch.common.run;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.ApplicationListener;
import org.springframework.context.ConfigurableApplicationContext;

/**
 * 把作业结果映射为进程退出码。
 *
 * <p>Spring Boot 只在启动异常或显式调用 {@link SpringApplication#exit} 时使用 ExitCodeGenerator，
 * 非 Web 应用正常返回时不会设置退出码，导致"作业 FAILED 但进程退出 0"。本监听器在
 * ApplicationReadyEvent（所有 ApplicationRunner 执行完之后）触发，由 Boot 收集的
 * JobExecutionExitCodeGenerator 决定退出码：COMPLETED=0、FAILED=5（BatchStatus 序号）。
 */
public class BatchExitCodeListener implements ApplicationListener<ApplicationReadyEvent> {

    private final ConfigurableApplicationContext applicationContext;

    public BatchExitCodeListener(ConfigurableApplicationContext applicationContext) {
        this.applicationContext = applicationContext;
    }

    @Override
    public void onApplicationEvent(ApplicationReadyEvent event) {
        System.exit(SpringApplication.exit(applicationContext));
    }
}
