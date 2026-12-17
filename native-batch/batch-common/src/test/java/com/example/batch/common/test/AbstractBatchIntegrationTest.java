package com.example.batch.common.test;

import java.nio.file.Path;
import org.springframework.boot.test.context.SpringBootTest;

/**
 * 批处理集成测试基类。
 *
 * <p>统一关闭启动即跑作业与退出码收尾，避免测试进程被 System.exit 结束；
 * H2 内存库无需临时文件，文件型数据源（如 SQLite）由子类通过 {@code @DynamicPropertySource}
 * 指向 {@link #temporaryDatabase(String)} 生成的临时文件。
 */
@SpringBootTest(properties = {
        "spring.batch.job.enabled=false",
        "batch.run.exit-code.enabled=false",
        "logging.file.name=target/test-logs/${spring.application.name}.log",
        // 数据源配置按环境放 application-{local,dev,stg,prd}.yml，测试统一按 local 环境加载
        "spring.profiles.active=local"
})
public abstract class AbstractBatchIntegrationTest {

    protected static Path temporaryDatabase(String name) {
        return Path.of("target", name + "-" + System.nanoTime() + ".db").toAbsolutePath();
    }
}
