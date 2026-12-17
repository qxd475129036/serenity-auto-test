package com.example.batch.multidatasource.mapper.rsl;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.example.batch.multidatasource.domain.RslNote;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

/**
 * rsl 库 Mapper：由 RslDataSourceConfiguration 的 @MapperScan 绑定 rslSqlSessionTemplate。
 */
@Mapper
public interface RslNoteMapper extends BaseMapper<RslNote> {

    /**
     * 写侧幂等：同名数据只保留一条（D-002 要求重跑不产生重复数据）。
     */
    @Insert("""
            INSERT INTO rsl_note (name)
            SELECT #{name}
            WHERE NOT EXISTS (SELECT 1 FROM rsl_note WHERE name = #{name})
            """)
    int insertIfAbsent(@Param("name") String name);
}
