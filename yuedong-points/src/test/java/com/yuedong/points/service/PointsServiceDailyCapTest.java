/*
 * 积分日上限与 Hash 回填单元测试。
 * 职责：验证 PointsService 调用 Lua 时透传 recordId、key 缺失时按 sportRecordId->points 回填 Hash 以及空日哨兵占位。
 * 所属层：test。
 * 被谁调用：JUnit 5（mvn test）。
 * 依赖：Mockito 模拟 Redis 与 Mapper。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.yuedong.api.dto.SportRecordCreatedEvent;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.entity.PointsRecord;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.mapper.PointsRecordMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.HashOperations;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * {@link PointsService} 日上限 Hash 改造单元测试（无需外部 Redis/MySQL）。
 */
@ExtendWith(MockitoExtension.class)
class PointsServiceDailyCapTest {

    @Mock
    private StringRedisTemplate redisTemplate;

    @Mock
    private HashOperations<String, Object, Object> hashOperations;

    @Mock
    private SeasonService seasonService;

    @Mock
    private BoardService boardService;

    @Mock
    private PointsRecordMapper pointsRecordMapper;

    private PointsService pointsService;

    @BeforeAll
    static void initMyBatisMeta() {
        // 为 lambdaQuery() 注册 PointsRecord 的实体元数据缓存
        TableInfoHelper.initTableInfo(
                new MapperBuilderAssistant(new MybatisConfiguration(), ""),
                PointsRecord.class);
    }

    @BeforeEach
    void setUp() {
        pointsService = new PointsService(redisTemplate, seasonService, boardService);
        ReflectionTestUtils.setField(pointsService, "baseMapper", pointsRecordMapper);
        ReflectionTestUtils.setField(pointsService, "pointsPer10Min", 1);
        ReflectionTestUtils.setField(pointsService, "sportDailyCap", 100);
    }

    @Test
    @SuppressWarnings("unchecked")
    void handleCreatedShouldPassRecordIdToLuaAndWriteLedger() {
        LocalDate bizDate = LocalDate.of(2026, 12, 2);
        String key = RedisKeys.DAILY_TOTAL + bizDate + ":101";
        Season season = season(7);
        when(seasonService.currentSeason()).thenReturn(season);
        when(pointsRecordMapper.selectOne(any())).thenReturn(null);
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of(key)),
                eq("3"), eq("100"), eq("5001"))).thenReturn(3L);

        pointsService.handleCreated(event(101L, 5001L, 1800, bizDate));

        ArgumentCaptor<PointsRecord> recordCaptor = ArgumentCaptor.forClass(PointsRecord.class);
        verify(pointsRecordMapper).insert(recordCaptor.capture());
        assertEquals(5001L, recordCaptor.getValue().getSportRecordId());
        assertEquals(3, recordCaptor.getValue().getPoints());
        verify(boardService).increment(101L, 3, 7);
    }

    @Test
    @SuppressWarnings("unchecked")
    void handleCreatedShouldBackfillHashByRecordIdWhenKeyMissing() {
        LocalDate bizDate = LocalDate.of(2026, 12, 2);
        String key = RedisKeys.DAILY_TOTAL + bizDate + ":102";
        Season season = season(7);
        when(seasonService.currentSeason()).thenReturn(season);
        when(pointsRecordMapper.selectOne(any())).thenReturn(null);

        PointsRecord oldRecord = new PointsRecord();
        oldRecord.setId(1L);
        oldRecord.setSportRecordId(4001L);
        oldRecord.setPoints(80);
        when(pointsRecordMapper.selectList(any())).thenReturn(List.of(oldRecord));
        when(redisTemplate.opsForHash()).thenReturn(hashOperations);
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of(key)),
                eq("3"), eq("100"), eq("5002")))
                .thenReturn(-1L)
                .thenReturn(3L);

        pointsService.handleCreated(event(102L, 5002L, 1800, bizDate));

        ArgumentCaptor<Map<String, String>> mapCaptor = ArgumentCaptor.forClass(Map.class);
        verify(hashOperations).putAll(eq(key), mapCaptor.capture());
        assertEquals(Map.of("4001", "80"), mapCaptor.getValue());
        verify(redisTemplate).expire(key, Duration.ofDays(2));
        verify(boardService).increment(102L, 3, 7);
    }

    @Test
    @SuppressWarnings("unchecked")
    void handleCreatedShouldBackfillInitSentinelWhenDayHasNoRecords() {
        LocalDate bizDate = LocalDate.of(2026, 12, 2);
        String key = RedisKeys.DAILY_TOTAL + bizDate + ":103";
        Season season = season(7);
        when(seasonService.currentSeason()).thenReturn(season);
        when(pointsRecordMapper.selectOne(any())).thenReturn(null);
        when(pointsRecordMapper.selectList(any())).thenReturn(List.of());
        when(redisTemplate.opsForHash()).thenReturn(hashOperations);
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of(key)),
                eq("2"), eq("100"), eq("5003")))
                .thenReturn(-1L)
                .thenReturn(2L);

        pointsService.handleCreated(event(103L, 5003L, 1200, bizDate));

        ArgumentCaptor<Map<String, String>> mapCaptor = ArgumentCaptor.forClass(Map.class);
        verify(hashOperations).putAll(eq(key), mapCaptor.capture());
        assertEquals(Map.of("_init", "0"), mapCaptor.getValue());
        verify(redisTemplate).expire(key, Duration.ofDays(2));
        verify(boardService).increment(103L, 2, 7);
    }

    private Season season(int id) {
        Season s = new Season();
        s.setId(id);
        return s;
    }

    private SportRecordCreatedEvent event(long userId, long recordId, int durationSec, LocalDate bizDate) {
        return SportRecordCreatedEvent.builder()
                .eventId("evt-" + recordId)
                .userId(userId)
                .recordId(recordId)
                .userSportId(1L)
                .durationSec(durationSec)
                .bizDate(bizDate)
                .occurredAt(LocalDateTime.now())
                .build();
    }
}
