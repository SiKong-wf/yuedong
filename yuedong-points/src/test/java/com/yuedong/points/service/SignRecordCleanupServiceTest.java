/*
 * 签到历史记录清理任务单元测试。
 * 职责：校验每日 04:20 清理任务的两段式主键分批删除、空批即时退出、批数上限保护及分布式锁互斥。
 * 所属层：test。
 * 被谁调用：Maven Surefire 执行。
 * 依赖：JUnit 5、Mockito、SignRecordCleanupService。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.yuedong.points.domain.entity.SignRecord;
import com.yuedong.points.mapper.SignRecordMapper;
import com.yuedong.points.support.RedisLock;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.time.Duration;
import java.time.LocalDate;
import java.util.Collection;
import java.util.List;
import java.util.stream.LongStream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class SignRecordCleanupServiceTest {

    @Mock
    private SignRecordMapper signRecordMapper;

    @Mock
    private RedisLock redisLock;

    @InjectMocks
    private SignRecordCleanupService cleanupService;

    @BeforeAll
    static void initMybatisPlusLambdaCache() {
        TableInfoHelper.initTableInfo(new MapperBuilderAssistant(new MybatisConfiguration(), ""), SignRecord.class);
    }

    @Test
    void cleanupBeforeShouldExitImmediatelyWhenNoExpiredRecords() {
        when(signRecordMapper.selectList(any())).thenReturn(List.of());

        int deleted = cleanupService.cleanupBefore(LocalDate.of(2026, 12, 1));

        assertEquals(0, deleted);
        verify(signRecordMapper, times(1)).selectList(any());
        verify(signRecordMapper, never()).deleteBatchIds(any());
    }

    @Test
    void cleanupBeforeShouldDeleteInPrimaryKeyBatchesAndStopOnPartialBatch() {
        List<SignRecord> firstBatch = buildRows(1L, SignRecordCleanupService.BATCH_SIZE);
        List<SignRecord> secondBatch = buildRows(1001L, 350);
        when(signRecordMapper.selectList(any())).thenReturn(firstBatch, secondBatch);
        when(signRecordMapper.deleteBatchIds(any())).thenReturn(SignRecordCleanupService.BATCH_SIZE, 350);

        int deleted = cleanupService.cleanupBefore(LocalDate.of(2026, 12, 1));

        assertEquals(1350, deleted);
        verify(signRecordMapper, times(2)).selectList(any());
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Collection<Long>> idsCaptor = ArgumentCaptor.forClass(Collection.class);
        verify(signRecordMapper, times(2)).deleteBatchIds(idsCaptor.capture());
        assertEquals(SignRecordCleanupService.BATCH_SIZE, idsCaptor.getAllValues().get(0).size());
        assertEquals(350, idsCaptor.getAllValues().get(1).size());
    }

    @Test
    void cleanupBeforeShouldRespectMaxBatchesCap() {
        List<SignRecord> fullBatch = buildRows(1L, SignRecordCleanupService.BATCH_SIZE);
        when(signRecordMapper.selectList(any())).thenReturn(fullBatch);
        when(signRecordMapper.deleteBatchIds(any())).thenReturn(SignRecordCleanupService.BATCH_SIZE);

        int deleted = cleanupService.cleanupBefore(LocalDate.of(2026, 12, 1));

        assertEquals(SignRecordCleanupService.MAX_BATCHES_PER_RUN * SignRecordCleanupService.BATCH_SIZE, deleted);
        verify(signRecordMapper, times(SignRecordCleanupService.MAX_BATCHES_PER_RUN)).selectList(any());
        verify(signRecordMapper, times(SignRecordCleanupService.MAX_BATCHES_PER_RUN)).deleteBatchIds(any());
    }

    @Test
    void cleanupDailyShouldGuardExecutionWithDistributedLock() {
        when(redisLock.runIfLocked(eq(SignRecordCleanupService.CLEANUP_LOCK_KEY), any(Duration.class), any(Runnable.class)))
                .thenAnswer(invocation -> {
                    Runnable task = invocation.getArgument(2);
                    task.run();
                    return true;
                });
        when(signRecordMapper.selectList(any())).thenReturn(List.of());

        cleanupService.cleanupDaily();

        verify(redisLock, times(1))
                .runIfLocked(eq(SignRecordCleanupService.CLEANUP_LOCK_KEY), eq(Duration.ofMinutes(10)), any(Runnable.class));
        verify(signRecordMapper, times(1)).selectList(any());
    }

    private static List<SignRecord> buildRows(long startId, int count) {
        return LongStream.range(startId, startId + count)
                .mapToObj(id -> {
                    SignRecord row = new SignRecord();
                    row.setId(id);
                    return row;
                })
                .toList();
    }
}
