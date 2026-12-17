package com.example.batch.multidatasource.mapper.robin;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.example.batch.multidatasource.domain.RobinNote;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

/**
 * robin 库 Mapper：由 RobinDataSourceConfiguration 的 @MapperScan 绑定 robinSqlSessionTemplate。
 */
@Mapper
public interface RobinNoteMapper extends BaseMapper<RobinNote> {

    /**
     * 写侧幂等：同名数据只保留一条（D-002 要求重跑不产生重复数据）。
     */
    @Insert("""
            INSERT INTO robin_note (name)
            SELECT #{name}
            WHERE NOT EXISTS (SELECT 1 FROM robin_note WHERE name = #{name})
            """)
    int insertIfAbsent(@Param("name") String name);
}
