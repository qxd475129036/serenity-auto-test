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
import org.springframework.transaction.PlatformTransactionManager;

/**
 * robin 数据源：配置键为 batch.datasource.robin.*，连接信息由各环境的 application-{local,dev,stg,prd}.yml 提供。
 */
@Configuration(proxyBeanMethods = false)
@MapperScan(
        basePackages = "com.example.batch.multidatasource.mapper.robin",
        sqlSessionTemplateRef = "robinSqlSessionTemplate")
public class RobinDataSourceConfiguration {

    @Bean
    @ConfigurationProperties("batch.datasource.robin")
    DataSourceProperties robinDataSourceProperties() {
        return new DataSourceProperties();
    }

    @Bean
    @ConfigurationProperties("batch.datasource.robin.hikari")
    DataSource robinDataSource(
            @Qualifier("robinDataSourceProperties") DataSourceProperties properties) {
        return BatchDataSourceSupport.dataSource(properties);
    }

    @Bean
    SqlSessionFactory robinSqlSessionFactory(
            @Qualifier("robinDataSource") DataSource dataSource,
            MybatisPlusProperties mybatisPlusProperties,
            ApplicationContext applicationContext) {
        return BatchDataSourceSupport.sqlSessionFactory(dataSource, mybatisPlusProperties, applicationContext);
    }

    @Bean
    SqlSessionTemplate robinSqlSessionTemplate(
            @Qualifier("robinSqlSessionFactory") SqlSessionFactory sqlSessionFactory) {
        return BatchDataSourceSupport.sqlSessionTemplate(sqlSessionFactory);
    }

    @Bean
    PlatformTransactionManager robinTransactionManager(
            @Qualifier("robinDataSource") DataSource dataSource) {
        return BatchDataSourceSupport.transactionManager(dataSource);
    }
}
