package com.example.batch.common.jdbc;

import com.baomidou.mybatisplus.autoconfigure.MybatisPlusProperties;
import com.baomidou.mybatisplus.autoconfigure.SpringBootVFS;
import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.spring.MybatisSqlSessionFactoryBean;
import com.zaxxer.hikari.HikariDataSource;
import javax.sql.DataSource;
import org.apache.ibatis.session.SqlSessionFactory;
import org.mybatis.spring.SqlSessionTemplate;
import org.springframework.boot.jdbc.autoconfigure.DataSourceProperties;
import org.springframework.context.ApplicationContext;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;

/**
 * 多数据源装配样板。
 *
 * <p>数据源仍然由各项目在自己的 {@code @Configuration} 里显式声明（Bean 定义必须构建期确定，
 * 才能被 AOT/native 正确处理），这里只消除 MyBatis-Plus 装配的重复代码。
 */
public final class BatchDataSourceSupport {

    private BatchDataSourceSupport() {
    }

    public static HikariDataSource dataSource(DataSourceProperties properties) {
        return properties.initializeDataSourceBuilder()
                .type(HikariDataSource.class)
                .build();
    }

    public static SqlSessionFactory sqlSessionFactory(
            DataSource dataSource, MybatisPlusProperties mybatisPlusProperties, ApplicationContext applicationContext) {
        MybatisSqlSessionFactoryBean factory = new MybatisSqlSessionFactoryBean();
        factory.setDataSource(dataSource);
        factory.setVfs(SpringBootVFS.class);
        factory.setApplicationContext(applicationContext);
        MybatisConfiguration configuration = new MybatisConfiguration();
        if (mybatisPlusProperties.getConfiguration() != null) {
            mybatisPlusProperties.getConfiguration().applyTo(configuration);
        }
        factory.setConfiguration(configuration);
        try {
            return factory.getObject();
        } catch (Exception ex) {
            throw new IllegalStateException("创建 SqlSessionFactory 失败", ex);
        }
    }

    public static SqlSessionTemplate sqlSessionTemplate(SqlSessionFactory sqlSessionFactory) {
        return new SqlSessionTemplate(sqlSessionFactory);
    }

    public static DataSourceTransactionManager transactionManager(DataSource dataSource) {
        return new DataSourceTransactionManager(dataSource);
    }
}
