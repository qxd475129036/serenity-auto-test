package com.example.batch.multidatasource.config;

import com.baomidou.mybatisplus.autoconfigure.MybatisPlusProperties;
import com.example.batch.common.jdbc.BatchDataSourceSupport;
import javax.sql.DataSource;
import org.apache.ibatis.session.SqlSessionFactory;
import org.mybatis.spring.SqlSessionTemplate;
import org.mybatis.spring.annotation.MapperScan;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.jdbc.autoconfigure.DataSourceProperties;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;
import org.springframework.transaction.PlatformTransactionManager;

/**
 * 主数据源：配置键沿用 spring.datasource.*。
 *
 * <p>存在多个 DataSource 时 Boot 的自动配置会退让，因此这里显式声明整条链路；
 * 装配细节交给公共的 {@link BatchDataSourceSupport}，本项目只保留声明。
 */
@Configuration(proxyBeanMethods = false)
@MapperScan(
        basePackages = "com.example.batch.multidatasource.mapper.primary",
        sqlSessionTemplateRef = "primarySqlSessionTemplate")
public class PrimaryDataSourceConfiguration {

    @Bean
    @Primary
    @ConfigurationProperties("spring.datasource")
    DataSourceProperties primaryDataSourceProperties() {
        return new DataSourceProperties();
    }

    @Bean
    @Primary
    @ConfigurationProperties("spring.datasource.hikari")
    DataSource primaryDataSource(
            @Qualifier("primaryDataSourceProperties") DataSourceProperties properties) {
        return BatchDataSourceSupport.dataSource(properties);
    }

    @Bean
    @Primary
    SqlSessionFactory primarySqlSessionFactory(
            @Qualifier("primaryDataSource") DataSource dataSource,
            MybatisPlusProperties mybatisPlusProperties,
            ApplicationContext applicationContext) {
        return BatchDataSourceSupport.sqlSessionFactory(dataSource, mybatisPlusProperties, applicationContext);
    }

    @Bean
    @Primary
    SqlSessionTemplate primarySqlSessionTemplate(
            @Qualifier("primarySqlSessionFactory") SqlSessionFactory sqlSessionFactory) {
        return BatchDataSourceSupport.sqlSessionTemplate(sqlSessionFactory);
    }

    @Bean
    @Primary
    PlatformTransactionManager primaryTransactionManager(
            @Qualifier("primaryDataSource") DataSource dataSource) {
        return BatchDataSourceSupport.transactionManager(dataSource);
    }
}
