package com.example.batch.multidatasource.mapper.primary;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.example.batch.multidatasource.domain.PrimaryNote;
import org.apache.ibatis.annotations.Mapper;

/**
 * 主库 Mapper：由 PrimaryDataSourceConfiguration 的 @MapperScan 绑定 primarySqlSessionTemplate。
 */
@Mapper
public interface PrimaryNoteMapper extends BaseMapper<PrimaryNote> {
}
