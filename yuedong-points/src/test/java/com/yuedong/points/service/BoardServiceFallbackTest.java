/*
 * 赛季榜单容灾与归档测试。
 * 职责：验证已归档赛季读 sport_board 与删 Redis、ZSet 缺失按需重建、Redis 宕机降级查库与恢复后强制重建。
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
import com.yuedong.points.support.RedisLock;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.data.redis.core.DefaultTypedTuple;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ZSetOperations;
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

/**
 * {@link BoardService} 与 {@link BoardArchiveService} 容灾/归档单元测试。
 */
@ExtendWith(MockitoExtension.class)
class BoardServiceFallbackTest {

    @Mock
    private StringRedisTemplate redisTemplate;

    @Mock
    private ZSetOperations<String, String> zSetOperations;

    @Mock
    private SeasonService seasonService;

    @Mock
    private UserClient userClient;

    @Mock
    private PointsRecordMapper pointsRecordMapper;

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
        boardService = new BoardService(
                redisTemplate, seasonService, userClient, pointsRecordMapper, sportBoardMapper, redisLock);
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

        BoardQuery query = new BoardQuery();
        query.setSeasonId(3);
        BoardVO vo = boardService.query(query);

        verifyNoInteractions(redisTemplate);
        assertEquals(2L, vo.getTotal());
        assertEquals(2, vo.getList().size());
        assertEquals("冠军", vo.getList().get(0).getNickname());
        assertEquals(2, vo.getMyRank());
        assertEquals(180, vo.getMyPoints());
    }

    @Test
    void archivedSeasonMyRankOutsideTop100ShouldQueryLedgerPoints() {
        Season archived = season(3, "2026年11月赛季", 2);
        when(seasonService.getSeason(3)).thenReturn(archived);
        when(sportBoardMapper.selectOne(any())).thenReturn(null);
        when(pointsRecordMapper.sumUserPointsBySeason(3, 9999L)).thenReturn(45);
        UserContext.set(9999L, "u9999", "USER");

        BoardVO vo = boardService.myRank(3);

        verifyNoInteractions(redisTemplate);
        assertEquals(0, vo.getMyRank());
        assertEquals(45, vo.getMyPoints());
    }

    @Test
    void incrementShouldSkipArchivedSeasonToAvoidResurrectingDeletedKey() {
        when(seasonService.getById(3)).thenReturn(season(3, "2026年11月赛季", 2));

        boardService.increment(1001L, -10, 3);

        verifyNoInteractions(redisTemplate);
    }

    @Test
    @SuppressWarnings("unchecked")
    void archiveAndCloseShouldDeleteOldRedisBoardKeys() {
        TransactionTemplate txTemplate = new TransactionTemplate() {
            @Override
            public <T> T execute(TransactionCallback<T> action) {
                return action.doInTransaction(mock(TransactionStatus.class));
            }
        };
        BoardArchiveService archiveService = new BoardArchiveService(
                pointsRecordMapper, seasonMapper, redisLock, txTemplate, redisTemplate);
        ReflectionTestUtils.setField(archiveService, "baseMapper", sportBoardMapper);
        when(pointsRecordMapper.topUsersBySeason(3, 100)).thenReturn(List.of());

        archiveService.archiveAndClose(season(3, "2026年11月赛季", 1));

        verify(redisTemplate).delete(List.of(
                RedisKeys.BOARD_TOTAL + 3,
                RedisKeys.BOARD_TOTAL + 3 + ":rebuild"));
    }

    @Test
    void emptyRedisBoardShouldTriggerOnDemandRebuildOnceAndRespectCooldown() {
        Season active = season(5, "2026年12月赛季", 1);
        String key = RedisKeys.BOARD_TOTAL + 5;
        String lockKey = RedisKeys.PREFIX + "lock:board:rebuild";
        when(seasonService.getSeason(5)).thenReturn(active);
        when(redisTemplate.opsForZSet()).thenReturn(zSetOperations);
        when(zSetOperations.zCard(key)).thenReturn(0L);
        when(redisLock.tryLock(eq(lockKey), any(Duration.class))).thenReturn("tok-1");
        when(pointsRecordMapper.sumPointsBySeason(5)).thenReturn(List.of());

        BoardQuery query = new BoardQuery();
        query.setSeasonId(5);

        // 第一次：触发建锁重建，库里也为空，进入 30s 冷却
        BoardVO first = boardService.query(query);
        // 第二次：冷却期内不再抢锁或扫库
        BoardVO second = boardService.query(query);

        assertEquals(0L, first.getTotal());
        assertEquals(0L, second.getTotal());
        verify(pointsRecordMapper, times(1)).sumPointsBySeason(5);
        verify(redisLock, times(1)).unlock(lockKey, "tok-1");
    }

    @Test
    void redisFailureShouldFallbackToDbAndForceRebuildAfterRecovery() {
        Season active = season(6, "2026年12月赛季", 1);
        String key = RedisKeys.BOARD_TOTAL + 6;
        String tempKey = key + ":rebuild";
        String lockKey = RedisKeys.PREFIX + "lock:board:rebuild";
        when(seasonService.getSeason(6)).thenReturn(active);
        when(seasonService.getById(6)).thenReturn(active);
        when(redisTemplate.opsForZSet()).thenReturn(zSetOperations);
        UserContext.set(1002L, "u2", "USER");

        // 1. Redis 宕机：increment 不抛异常，记录 dirtySeasons
        when(zSetOperations.incrementScore(key, "1002", 5))
                .thenThrow(new RedisConnectionFailureException("down"));
        assertDoesNotThrow(() -> boardService.increment(1002L, 5, 6));

        // 2. Redis 宕机期间 query：捕获异常并降级查 MySQL（确定性排序：1001=200分第1，1002=100分第2）
        when(redisLock.tryLock(eq(lockKey), any(Duration.class)))
                .thenThrow(new RedisConnectionFailureException("down"));
        when(pointsRecordMapper.sumPointsBySeason(6)).thenReturn(List.of(
                sum(1002L, 100), sum(1001L, 200)));
        when(userClient.listByIds(anyList(), any()))
                .thenReturn(List.of(brief(1001L, "一"), brief(1002L, "二")));

        BoardQuery query = new BoardQuery();
        query.setSeasonId(6);
        BoardVO fallbackVo = boardService.query(query);

        assertEquals(2L, fallbackVo.getTotal());
        assertEquals(1001L, fallbackVo.getList().get(0).getUserId());
        assertEquals(2, fallbackVo.getMyRank());
        assertEquals(100, fallbackVo.getMyPoints());

        // 3. Redis 恢复，哪怕此时 ZSet 已被别的加分写入 1 条（zCard=1），因 dirtySeasons 仍存在，必须强制全量重建
        when(redisLock.tryLock(eq(lockKey), any(Duration.class))).thenReturn("tok-recover");
        when(zSetOperations.zCard(key)).thenReturn(2L);
        when(zSetOperations.reverseRangeWithScores(eq(key), anyLong(), anyLong())).thenReturn(Set.of(
                new DefaultTypedTuple<>("1001", 200.0),
                new DefaultTypedTuple<>("1002", 100.0)));
        when(zSetOperations.reverseRank(key, "1002")).thenReturn(1L);
        when(zSetOperations.score(key, "1002")).thenReturn(100.0);

        BoardVO recoveredVo = boardService.query(query);

        verify(zSetOperations, times(1)).add(eq(tempKey), anySet());
        verify(redisTemplate, times(1)).rename(tempKey, key);
        verify(redisLock, times(1)).unlock(lockKey, "tok-recover");
        assertEquals(2L, recoveredVo.getTotal());
        assertEquals(2, recoveredVo.getMyRank());
        assertEquals(100, recoveredVo.getMyPoints());

        // 4. 标记清除后再次查询，不再重复触发强制重建
        boardService.query(query);
        verify(zSetOperations, times(1)).add(eq(tempKey), anySet());
        verify(redisTemplate, never()).delete(eq("unexpected"));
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
