package com.example.batch.multidatasource.batch;

import com.example.batch.multidatasource.domain.PrimaryNote;
import com.example.batch.multidatasource.mapper.robin.RobinNoteMapper;
import org.springframework.batch.infrastructure.item.Chunk;
import org.springframework.batch.infrastructure.item.ItemWriter;
import org.springframework.stereotype.Component;

/**
 * 写入 **robin** 库；写入为幂等操作，重复执行不会产生重复行。
 */
@Component
public class RobinNoteItemWriter implements ItemWriter<PrimaryNote> {

    private final RobinNoteMapper mapper;

    public RobinNoteItemWriter(RobinNoteMapper mapper) {
        this.mapper = mapper;
    }

    @Override
    public void write(Chunk<? extends PrimaryNote> chunk) {
        chunk.getItems().forEach(note -> mapper.insertIfAbsent(note.getName()));
    }
}
