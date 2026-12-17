package com.example.batch.multidatasource.batch;

import com.example.batch.multidatasource.domain.PrimaryNote;
import com.example.batch.multidatasource.mapper.primary.PrimaryNoteMapper;
import java.util.Iterator;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.infrastructure.item.ItemReader;
import org.springframework.stereotype.Component;

/**
 * 从**主库**读取待复制数据；@StepScope 保证每次步骤执行拿到新的迭代器。
 */
@StepScope
@Component
public class PrimaryNoteItemReader implements ItemReader<PrimaryNote> {

    private final PrimaryNoteMapper mapper;

    private Iterator<PrimaryNote> notes;

    public PrimaryNoteItemReader(PrimaryNoteMapper mapper) {
        this.mapper = mapper;
    }

    @Override
    public PrimaryNote read() {
        if (notes == null) {
            notes = mapper.selectList(null).iterator();
        }
        return notes.hasNext() ? notes.next() : null;
    }
}
