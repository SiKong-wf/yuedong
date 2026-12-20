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
import com.yuedong.api.dto.SportRecordInvalidatedEvent;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.entity.PointsRecord;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.mapper.PointsRecordMapper;
import com.yuedong.points.mapper.UserSeasonPointsMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DuplicateKeyException;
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

    @Mock
    private UserSeasonPointsMapper userSeasonPointsMapper;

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
        pointsService = new PointsService(redisTemplate, seasonService, boardService, userSeasonPointsMapper);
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
        when(seasonService.forDate(any())).thenReturn(season);
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of(key)),
                eq("3"), eq("100"), eq("5001"))).thenReturn(3L);

        pointsService.handleCreated(event(101L, 5001L, 1800, bizDate));

        ArgumentCaptor<PointsRecord> recordCaptor = ArgumentCaptor.forClass(PointsRecord.class);
        verify(pointsRecordMapper).insert(recordCaptor.capture());
        assertEquals(5001L, recordCaptor.getValue().getSportRecordId());
        assertEquals(3, recordCaptor.getValue().getPoints());
        verify(userSeasonPointsMapper).addPoints(7, 101L, 3);
        verify(boardService).increment(101L, 3, 7);
        // 常规路径不再前置 SELECT 幂等预检
        verify(pointsRecordMapper, org.mockito.Mockito.never()).selectOne(any());
    }

    @Test
    @SuppressWarnings("unchecked")
    void handleCreatedShouldBackfillHashByRecordIdWhenKeyMissing() {
        LocalDate bizDate = LocalDate.of(2026, 12, 2);
        String key = RedisKeys.DAILY_TOTAL + bizDate + ":102";
        Season season = season(7);
        when(seasonService.forDate(any())).thenReturn(season);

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
        when(seasonService.forDate(any())).thenReturn(season);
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

    @Test
    void handleInvalidatedShouldReleaseDailyCapFieldAndSupportOutOfOrderTombstone() {
        LocalDate bizDate = LocalDate.of(2026, 12, 2);
        String key = RedisKeys.DAILY_TOTAL + bizDate + ":105";

        // 1) 正常先入账后删除：写入负数调整流水，并释放 Redis 当日额度占位
        PointsRecord original = new PointsRecord();
        original.setId(9L);
        original.setUserId(105L);
        original.setSportRecordId(6001L);
        original.setUserSportId(1L);
        original.setPointsType(1);
        original.setPoints(50);
        original.setSeasonId(7);
        original.setBizDate(bizDate);

        when(pointsRecordMapper.selectCount(any())).thenReturn(0L);
        when(pointsRecordMapper.selectOne(any())).thenReturn(original);
        when(redisTemplate.hasKey(key)).thenReturn(true);
        when(redisTemplate.opsForHash()).thenReturn(hashOperations);

        pointsService.handleInvalidated(SportRecordInvalidatedEvent.builder()
                .eventId("inv-6001")
                .userId(105L)
                .recordId(6001L)
                .bizDate(bizDate)
                .build());

        verify(boardService).increment(105L, -50, 7);
        verify(userSeasonPointsMapper).addPoints(7, 105L, -50);
        verify(hashOperations).putIfAbsent(key, "_init", "0");
        verify(hashOperations).delete(key, "6001");

        // 2) 失效先于创建到达：写入 0 分墓碑，随后创建事件到达时直接跳过计分
        when(pointsRecordMapper.selectOne(any())).thenReturn(null);
        when(seasonService.forDate(any())).thenReturn(season(7));

        pointsService.handleInvalidated(SportRecordInvalidatedEvent.builder()
                .eventId("inv-6002")
                .userId(105L)
                .recordId(6002L)
                .bizDate(bizDate)
                .build());

        ArgumentCaptor<PointsRecord> tombstoneCaptor = ArgumentCaptor.forClass(PointsRecord.class);
        verify(pointsRecordMapper, org.mockito.Mockito.times(2)).insert(tombstoneCaptor.capture());
        PointsRecord tombstone = tombstoneCaptor.getAllValues().get(1);
        assertEquals("sport:6002", tombstone.getBizKey());
        assertEquals(4, tombstone.getPointsType());
        assertEquals(0, tombstone.getPoints());

        when(pointsRecordMapper.selectOne(any())).thenReturn(tombstone);
        when(pointsRecordMapper.insert(any(PointsRecord.class))).thenThrow(new DuplicateKeyException("dup"));
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of(key)),
                eq("6"), eq("100"), eq("6002"))).thenReturn(6L);
        pointsService.handleCreated(event(105L, 6002L, 3600, bizDate));
        // 迟到的创建事件不应增加榜单分值，且要归还 Lua 刚占用的额度
        verify(boardService, org.mockito.Mockito.never()).increment(eq(105L), eq(6), any());
        verify(userSeasonPointsMapper, org.mockito.Mockito.never()).addPoints(any(), eq(105L), eq(6));
        verify(hashOperations).delete(key, "6002");
    }

    @Test
    @SuppressWarnings("unchecked")
    void redeliveryAfterInvalidationShouldReleaseReallocatedDailyCap() {
        LocalDate bizDate = LocalDate.of(2026, 12, 2);
        String key = RedisKeys.DAILY_TOTAL + bizDate + ":106";
        when(seasonService.forDate(any())).thenReturn(season(7));
        when(redisTemplate.execute(any(RedisScript.class), eq(List.of(key)),
                eq("3"), eq("100"), eq("7001"))).thenReturn(3L);
        when(pointsRecordMapper.insert(any(PointsRecord.class))).thenThrow(new DuplicateKeyException("dup"));
        PointsRecord original = new PointsRecord();
        original.setPointsType(1);
        original.setPoints(3);
        when(pointsRecordMapper.selectOne(any())).thenReturn(original);
        when(pointsRecordMapper.selectCount(any())).thenReturn(1L);
        when(redisTemplate.hasKey(key)).thenReturn(true);
        when(redisTemplate.opsForHash()).thenReturn(hashOperations);

        pointsService.handleCreated(event(106L, 7001L, 1800, bizDate));

        verify(hashOperations).delete(key, "7001");
        verify(boardService, org.mockito.Mockito.never()).increment(any(), org.mockito.ArgumentMatchers.anyInt(), any());
    }

    @Test
    void duplicateSignShouldReturnZeroWithoutPreCheck() {
        when(seasonService.forDate(any())).thenReturn(season(7));
        when(pointsRecordMapper.insert(any(PointsRecord.class))).thenThrow(new DuplicateKeyException("dup"));

        int added = pointsService.addSignPoints(107L, 2, "sign:2026-12-02", LocalDate.of(2026, 12, 2));

        assertEquals(0, added);
        org.mockito.Mockito.verifyNoInteractions(userSeasonPointsMapper, boardService);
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
