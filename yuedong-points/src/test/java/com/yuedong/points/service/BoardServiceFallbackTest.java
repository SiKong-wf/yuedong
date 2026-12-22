/*
 * 赛季榜单容灾、增量写入与归档测试。
 * 职责：验证无锁 ZINCRBY 增量、补偿队列批量刷新、汇总表游标重建、Redis 宕机降级（短时缓存 + 点查）与恢复后强制重建、归档读库。
 * 所属层：test。
 * 被谁调用：JUnit 5（mvn test）。
 * 依赖：Mockito 模拟 Redis、Mapper、UserClient、RedisLock。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.yuedong.api.client.UserClient;
import com.yuedong.api.dto.UserBriefDTO;
import com.yuedong.common.context.UserContext;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.dto.BoardQuery;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.domain.entity.SportBoard;
import com.yuedong.points.domain.vo.BoardVO;
import com.yuedong.points.domain.vo.UserPointsSumVO;
import com.yuedong.points.mapper.PointsRecordMapper;
import com.yuedong.points.mapper.SeasonMapper;
import com.yuedong.points.mapper.SportBoardMapper;
import com.yuedong.points.mapper.UserSeasonPointsMapper;
import com.yuedong.points.support.RedisLock;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.data.redis.core.DefaultTypedTuple;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.data.redis.core.ZSetOperations;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionCallback;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Duration;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anySet;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class BoardServiceFallbackTest {

    private static final String REBUILD_LOCK = RedisKeys.PREFIX + "lock:board:rebuild";
    private static final String FLUSH_LOCK = RedisKeys.PREFIX + "lock:board:flush";
    private static final String REBUILDING_FLAG = RedisKeys.PREFIX + "board:rebuilding:";

    @Mock
    private StringRedisTemplate redisTemplate;
    @Mock
    private ZSetOperations<String, String> zSetOperations;
    @Mock
    private ValueOperations<String, String> valueOperations;
    @Mock
    private SeasonService seasonService;
    @Mock
    private UserClient userClient;
    @Mock
    private PointsRecordMapper pointsRecordMapper;
    @Mock
    private UserSeasonPointsMapper userSeasonPointsMapper;
    @Mock
    private SportBoardMapper sportBoardMapper;
    @Mock
    private SeasonMapper seasonMapper;
    @Mock
    private RedisLock redisLock;

    private BoardService boardService;

    @BeforeAll
    static void initMyBatisMeta() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, SportBoard.class);
        TableInfoHelper.initTableInfo(assistant, Season.class);
    }

    @BeforeEach
    void setUp() {
        boardService = new BoardService(redisTemplate, seasonService, userClient,
                pointsRecordMapper, userSeasonPointsMapper, sportBoardMapper, redisLock);
    }

    @AfterEach
    void clearContext() {
        UserContext.clear();
    }

    @Test
    void archivedSeasonQueryShouldReadSportBoardWithoutRedis() {
        Season archived = season(3, "2026年11月赛季", 2);
        when(seasonService.getSeason(3)).thenReturn(archived);
        UserContext.set(2002L, "u2", "USER");

        SportBoard top1 = archivedRow(3, 1001L, 300, 1);
        SportBoard top2 = archivedRow(3, 2002L, 180, 2);
        when(sportBoardMapper.selectPage(any(), any())).thenAnswer(inv -> {
            Page<SportBoard> p = inv.getArgument(0);
            p.setTotal(2);
            p.setRecords(List.of(top1, top2));
            return p;
        });
        when(sportBoardMapper.selectOne(any())).thenReturn(top2);
        when(userClient.listByIds(eq(List.of(1001L, 2002L)), any()))
                .thenReturn(List.of(brief(1001L, "冠军"), brief(2002L, "亚军")));

        BoardVO vo = boardService.query(query(3));

        verifyNoInteractions(redisTemplate);
        assertEquals(2L, vo.getTotal());
        assertEquals("冠军", vo.getList().get(0).getNickname());
        assertEquals(2, vo.getMyRank());
        assertEquals(180, vo.getMyPoints());
    }

    @Test
    void archivedSeasonMyRankOutsideTop100ShouldReturnUnrankedWithoutSummaryTable() {
        when(seasonService.getSeason(3)).thenReturn(season(3, "2026年11月赛季", 2));
        when(sportBoardMapper.selectOne(any())).thenReturn(null);
        UserContext.set(9999L, "u9999", "USER");

        BoardVO vo = boardService.myRank(3);

        verifyNoInteractions(redisTemplate, pointsRecordMapper, userSeasonPointsMapper);
        assertEquals(0, vo.getMyRank());
        assertEquals(0, vo.getMyPoints());
    }

    @Test
    void incrementShouldZincrbyWithoutLockOrDatabase() {
        when(seasonService.getByIdCached(5)).thenReturn(season(5, "2026年12月赛季", 1));
        when(redisTemplate.execute(any(RedisScript.class),
                eq(List.of(RedisKeys.BOARD_TOTAL + 5, REBUILDING_FLAG + 5)),
                eq(BoardService.member(1001L)), eq("5"))).thenReturn(1L);

        boardService.increment(1001L, 5, 5);

        verifyNoInteractions(redisLock, userSeasonPointsMapper, pointsRecordMapper);
    }

    @Test
    void incrementShouldQueueRefreshWhenBoardMissingOrRebuilding() {
        when(seasonService.getByIdCached(5)).thenReturn(season(5, "2026年12月赛季", 1));
        when(redisTemplate.execute(any(RedisScript.class), anyList(), any(), any())).thenReturn(0L);

        boardService.increment(1001L, 5, 5);

        verify(pointsRecordMapper).queueRefresh(5, 1001L);
        verifyNoInteractions(redisLock);
    }

    @Test
    void incrementShouldQueueRefreshWhenRedisDown() {
        when(seasonService.getByIdCached(5)).thenReturn(season(5, "2026年12月赛季", 1));
        when(redisTemplate.execute(any(RedisScript.class), anyList(), any(), any()))
                .thenThrow(new RedisConnectionFailureException("down"));

        assertDoesNotThrow(() -> boardService.increment(1001L, 5, 5));

        verify(pointsRecordMapper).queueRefresh(5, 1001L);
    }

    @Test
    void incrementShouldIgnoreArchivedSeasonWithoutRedisOrRefreshQueue() {
        when(seasonService.getByIdCached(3)).thenReturn(season(3, "2026年11月赛季", 2));

        boardService.increment(1001L, -10, 3);

        verifyNoInteractions(redisTemplate, pointsRecordMapper);
    }

    @Test
    void flushShouldAcknowledgeWithoutRefreshingArchiveForArchivedSeason() {
        PointsRecordMapper.Refresh r1 = new PointsRecordMapper.Refresh(3, 1001L, "v1");
        when(pointsRecordMapper.pendingRefreshes()).thenReturn(List.of(r1));
        when(redisLock.tryLock(eq(FLUSH_LOCK), any(Duration.class))).thenReturn("tok");
        when(seasonService.getByIdCached(3)).thenReturn(season(3, "2026年11月赛季", 2));

        boardService.flushBoardChanges();

        verify(pointsRecordMapper).acknowledge(r1);
        verify(redisLock).unlock(FLUSH_LOCK, "tok");
        verifyNoInteractions(userSeasonPointsMapper, redisTemplate);
    }

    @Test
    @SuppressWarnings("unchecked")
    void flushShouldBatchQuerySummaryAndWriteAbsoluteScores() {
        String key = RedisKeys.BOARD_TOTAL + 5;
        PointsRecordMapper.Refresh r1 = new PointsRecordMapper.Refresh(5, 1L, "v1");
        PointsRecordMapper.Refresh r2 = new PointsRecordMapper.Refresh(5, 2L, "v2");
        when(pointsRecordMapper.pendingRefreshes()).thenReturn(List.of(r1, r2));
        when(redisLock.tryLock(eq(FLUSH_LOCK), any(Duration.class))).thenReturn("tok");
        when(seasonService.getByIdCached(5)).thenReturn(season(5, "2026年12月赛季", 1));
        when(redisTemplate.hasKey(REBUILDING_FLAG + 5)).thenReturn(false);
        when(redisTemplate.hasKey(key)).thenReturn(true);
        when(redisTemplate.opsForZSet()).thenReturn(zSetOperations);
        when(userSeasonPointsMapper.listByUsers(5, List.of(1L, 2L))).thenReturn(List.of(sum(1L, 30)));

        boardService.flushBoardChanges();

        ArgumentCaptor<Set<ZSetOperations.TypedTuple<String>>> captor = ArgumentCaptor.forClass(Set.class);
        verify(zSetOperations).add(eq(key), captor.capture());
        assertEquals(1, captor.getValue().size());
        assertEquals(30.0, captor.getValue().iterator().next().getScore());
        verify(zSetOperations).remove(key, BoardService.member(2L));
        verify(userSeasonPointsMapper, times(1)).listByUsers(anyInt(), anyList());
        verify(pointsRecordMapper).acknowledge(r1);
        verify(pointsRecordMapper).acknowledge(r2);
        verify(redisLock).unlock(FLUSH_LOCK, "tok");
    }

    @Test
    void flushShouldWaitWhileSeasonIsRebuilding() {
        PointsRecordMapper.Refresh r1 = new PointsRecordMapper.Refresh(5, 1L, "v1");
        when(pointsRecordMapper.pendingRefreshes()).thenReturn(List.of(r1));
        when(redisLock.tryLock(eq(FLUSH_LOCK), any(Duration.class))).thenReturn("tok");
        when(seasonService.getByIdCached(5)).thenReturn(season(5, "2026年12月赛季", 1));
        when(redisTemplate.hasKey(REBUILDING_FLAG + 5)).thenReturn(true);

        boardService.flushBoardChanges();

        verify(pointsRecordMapper, never()).acknowledge(any());
        verifyNoInteractions(userSeasonPointsMapper);
    }

    @Test
    void archiveAndCloseShouldUseSummaryTableAndDeleteOldRedisBoardKeys() {
        TransactionTemplate txTemplate = new TransactionTemplate() {
            @Override
            public <T> T execute(TransactionCallback<T> action) {
                return action.doInTransaction(mock(TransactionStatus.class));
            }
        };
        BoardArchiveService archiveService = new BoardArchiveService(
                userSeasonPointsMapper, seasonMapper, redisLock, txTemplate, redisTemplate);
        ReflectionTestUtils.setField(archiveService, "baseMapper", sportBoardMapper);
        when(userSeasonPointsMapper.topUsersBySeason(3, 100)).thenReturn(List.of());

        archiveService.archiveAndClose(season(3, "2026年11月赛季", 1));

        verify(redisTemplate).delete(List.of(
                RedisKeys.BOARD_TOTAL + 3,
                RedisKeys.BOARD_TOTAL + 3 + ":rebuild"));
        verifyNoInteractions(pointsRecordMapper);
    }

    @Test
    void emptyRedisBoardShouldTriggerOnDemandRebuildOnceAndRespectCooldown() {
        String key = RedisKeys.BOARD_TOTAL + 5;
        when(seasonService.getSeason(5)).thenReturn(season(5, "2026年12月赛季", 1));
        when(redisTemplate.opsForZSet()).thenReturn(zSetOperations);
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(zSetOperations.zCard(key)).thenReturn(0L);
        when(redisLock.tryLock(eq(REBUILD_LOCK), any(Duration.class))).thenReturn("tok-1");
        when(userSeasonPointsMapper.listBatchForRebuild(5, 0L, 2000)).thenReturn(List.of());

        BoardVO first = boardService.query(query(5));
        BoardVO second = boardService.query(query(5));

        assertEquals(0L, first.getTotal());
        assertEquals(0L, second.getTotal());
        verify(userSeasonPointsMapper, times(1)).listBatchForRebuild(5, 0L, 2000);
        verify(valueOperations).set(eq(REBUILDING_FLAG + 5), eq("1"), any(Duration.class));
        verify(redisTemplate).delete(REBUILDING_FLAG + 5);
        verify(redisLock, times(1)).unlock(REBUILD_LOCK, "tok-1");
        verifyNoInteractions(pointsRecordMapper);
    }

    @Test
    void redisFailureShouldFallbackToSummaryTableAndForceRebuildAfterRecovery() {
        Season active = season(6, "2026年12月赛季", 1);
        String key = RedisKeys.BOARD_TOTAL + 6;
        String tempKey = key + ":rebuild";
        when(seasonService.getSeason(6)).thenReturn(active);
        when(seasonService.getByIdCached(6)).thenReturn(active);
        UserContext.set(1002L, "u2", "USER");

        // 1. Redis 宕机：increment 不抛异常，转入补偿队列并标记 dirty
        when(redisTemplate.execute(any(RedisScript.class), anyList(), any(), any()))
                .thenThrow(new RedisConnectionFailureException("down"));
        assertDoesNotThrow(() -> boardService.increment(1002L, 5, 6));
        verify(pointsRecordMapper).queueRefresh(6, 1002L);

        // 2. 宕机期间 query：抢锁失败异常 -> 降级分页读汇总表，不做全表 GROUP BY
        when(redisLock.tryLock(eq(REBUILD_LOCK), any(Duration.class)))
                .thenThrow(new RedisConnectionFailureException("down"));
        when(userSeasonPointsMapper.countRankedUsers(6)).thenReturn(2L);
        when(userSeasonPointsMapper.listPageBySeason(eq(6), anyLong(), anyInt()))
                .thenReturn(List.of(sum(1001L, 200), sum(1002L, 100)));
        when(userSeasonPointsMapper.findPoints(6, 1002L)).thenReturn(100);
        when(userSeasonPointsMapper.countAhead(6, 100, 1002L)).thenReturn(1L);
        when(userClient.listByIds(anyList(), any()))
                .thenReturn(List.of(brief(1001L, "一"), brief(1002L, "二")));

        BoardVO fallbackVo = boardService.query(query(6));
        // 10 秒内同页再次请求命中本地缓存，不再回源
        boardService.query(query(6));

        assertEquals(2L, fallbackVo.getTotal());
        assertEquals(1001L, fallbackVo.getList().get(0).getUserId());
        assertEquals(2, fallbackVo.getMyRank());
        assertEquals(100, fallbackVo.getMyPoints());
        verify(userSeasonPointsMapper, times(1)).listPageBySeason(eq(6), anyLong(), anyInt());
        verify(userSeasonPointsMapper, times(1)).countAhead(6, 100, 1002L);

        // 3. Redis 恢复：dirty 赛季强制从汇总表游标重建
        org.mockito.Mockito.doReturn("tok-recover").when(redisLock).tryLock(eq(REBUILD_LOCK), any(Duration.class));
        when(redisTemplate.opsForZSet()).thenReturn(zSetOperations);
        when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        when(userSeasonPointsMapper.listBatchForRebuild(6, 0L, 2000))
                .thenReturn(List.of(sum(1001L, 200), sum(1002L, 100)));
        when(zSetOperations.zCard(key)).thenReturn(2L);
        when(zSetOperations.reverseRangeWithScores(eq(key), anyLong(), anyLong())).thenReturn(Set.of(
                new DefaultTypedTuple<>(BoardService.member(1001), 200.0),
                new DefaultTypedTuple<>(BoardService.member(1002), 100.0)));
        when(zSetOperations.reverseRank(key, BoardService.member(1002))).thenReturn(1L);
        when(zSetOperations.score(key, BoardService.member(1002))).thenReturn(100.0);

        BoardVO recoveredVo = boardService.query(query(6));

        verify(zSetOperations, times(1)).add(eq(tempKey), anySet());
        verify(redisTemplate, times(1)).rename(tempKey, key);
        verify(redisLock, times(1)).unlock(REBUILD_LOCK, "tok-recover");
        assertEquals(2L, recoveredVo.getTotal());
        assertEquals(2, recoveredVo.getMyRank());
        assertEquals(100, recoveredVo.getMyPoints());

        // 4. 标记清除后再次查询，不再重复重建
        boardService.query(query(6));
        verify(zSetOperations, times(1)).add(eq(tempKey), anySet());
        verify(pointsRecordMapper, never()).pendingRefreshes();
    }

    private BoardQuery query(int seasonId) {
        BoardQuery query = new BoardQuery();
        query.setSeasonId(seasonId);
        return query;
    }

    private Season season(int id, String name, int status) {
        Season s = new Season();
        s.setId(id);
        s.setName(name);
        s.setStatus(status);
        return s;
    }

    private SportBoard archivedRow(int seasonId, long userId, int points, int rankNo) {
        SportBoard row = new SportBoard();
        row.setSeasonId(seasonId);
        row.setUserId(userId);
        row.setPoints(points);
        row.setRankNo(rankNo);
        return row;
    }

    private UserPointsSumVO sum(long userId, int total) {
        UserPointsSumVO vo = new UserPointsSumVO();
        vo.setUserId(userId);
        vo.setTotal(total);
        return vo;
    }

    private UserBriefDTO brief(long id, String nickname) {
        UserBriefDTO dto = new UserBriefDTO();
        dto.setId(id);
        dto.setNickname(nickname);
        return dto;
    }
}
