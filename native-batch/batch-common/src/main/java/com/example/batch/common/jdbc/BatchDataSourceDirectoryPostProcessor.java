package com.example.batch.common.jdbc;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.InvalidPathException;
import java.nio.file.Path;
import org.springframework.boot.EnvironmentPostProcessor;
import org.springframework.boot.SpringApplication;
import org.springframework.core.Ordered;
import org.springframework.core.env.ConfigurableEnvironment;
import org.springframework.core.env.EnumerablePropertySource;
import org.springframework.core.env.PropertySource;

/**
 * 在容器启动、数据源初始化之前准备好 SQLite 数据库文件所在目录。
 *
 * <p>SQLite 不会自动创建父目录。这里统一处理 {@code spring.datasource.url} 与
 * {@code batch.datasource.*.url}，配置错误时直接给出可读信息并以退出码 1 结束，
 * 而不是等到驱动连接阶段抛出大段异常。
 *
 * <p>实现为 EnvironmentPostProcessor 并要求排在配置加载之后（LOWEST_PRECEDENCE），
 * 才能读到 application.yml / 环境变量里的最终值。
 */
public class BatchDataSourceDirectoryPostProcessor implements EnvironmentPostProcessor, Ordered {

    private static final String SQLITE_URL_PREFIX = "jdbc:sqlite:";

    private static final String PRIMARY_URL = "spring.datasource.url";

    private static final String NAMED_URL_PREFIX = "batch.datasource.";

    @Override
    public void postProcessEnvironment(ConfigurableEnvironment environment, SpringApplication application) {
        // 关闭"启动即跑作业"时（测试、仅校验上下文）不碰文件系统
        if (!environment.getProperty("spring.batch.job.enabled", Boolean.class, true)) {
            return;
        }
        prepareDirectory(environment, PRIMARY_URL);
        for (PropertySource<?> propertySource : environment.getPropertySources()) {
            if (!(propertySource instanceof EnumerablePropertySource<?> enumerable)) {
                continue;
            }
            for (String name : enumerable.getPropertyNames()) {
                if (name.startsWith(NAMED_URL_PREFIX) && name.endsWith(".url")) {
                    prepareDirectory(environment, name);
                }
            }
        }
    }

    @Override
    public int getOrder() {
        return Ordered.LOWEST_PRECEDENCE;
    }

    private void prepareDirectory(ConfigurableEnvironment environment, String propertyName) {
        String url = environment.getProperty(propertyName);
        if (url == null || !url.startsWith(SQLITE_URL_PREFIX)) {
            return;
        }
        String location = url.substring(SQLITE_URL_PREFIX.length());
        if (location.isEmpty() || location.startsWith(":memory:")) {
            return;
        }
        Path directory;
        try {
            directory = Path.of(location).toAbsolutePath().getParent();
        } catch (InvalidPathException ex) {
            throw new IllegalStateException("数据源路径非法（" + propertyName + "）：" + location, ex);
        }
        if (directory == null) {
            return;
        }
        try {
            Files.createDirectories(directory);
        } catch (IOException ex) {
            throw new IllegalStateException("无法创建数据源目录（" + propertyName + "）：" + directory, ex);
        }
        if (!Files.isWritable(directory)) {
            throw new IllegalStateException("数据源目录不可写（" + propertyName + "）：" + directory);
        }
    }
}
