package com.example.batch.common;

import org.springframework.aot.hint.RuntimeHints;
import org.springframework.aot.hint.RuntimeHintsRegistrar;

/**
 * 声明 native 镜像需要保留的公共配置资源。
 *
 * <p>{@code batch/batch-defaults.yml} 由各项目通过 {@code spring.config.import} 引入，
 * 以及 {@code application-*.yml} 环境 profile 配置，均来自 batch-common 依赖 jar，
 * 不在应用模块自身资源目录内，需要显式注册才会被打进 native 镜像。
 */
public class BatchRuntimeHints implements RuntimeHintsRegistrar {

    @Override
    public void registerHints(RuntimeHints hints, ClassLoader classLoader) {
        hints.resources().registerPattern("batch/batch-defaults.yml");
        hints.resources().registerPattern("application-*.yml");
    }
}
