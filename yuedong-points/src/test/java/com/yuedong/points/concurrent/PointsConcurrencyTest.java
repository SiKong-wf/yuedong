/*
 * 积分链路的并发测试。
 * 职责：用真实 MySQL + Redis 验证「日上限、消息幂等、签到防重」三处并发保护是否真的成立。
 * 所属层：test。
 * 被谁调用：mvn test。
 * 依赖：本地 MySQL（yuedong_points）、Redis（0 号库）、RabbitMQ、Nacos。
 */
package com.yuedong.points.concurrent;

import com.yuedong.api.dto.SportRecordCreatedEvent;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.exception.BizException;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.service.BoardService;
import com.yuedong.points.service.PointsService;
import com.yuedong.points.service.SeasonService;
import com.yuedong.points.service.SignService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;

import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.IntConsumer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 并发场景回归测试。
 *
 * <p>为什么必须用真实中间件：这些保护分别依赖 MySQL 唯一索引 / 行锁、Redis 单线程执行 Lua 与 SETBIT，
 * H2 或内存版 Redis 的行为不同，测出来的结论不可信。
 *
 * <p>为什么不能给测试方法加 {@code @Transactional}：并发线程各自独立事务，测试事务回滚不到别的连接，
 * 数据会残留。这里改为每个用例前后按固定 userId 精确清理。
 *
 * <p>为什么用独立 userId 与 2099 年的日期：避免污染真实用户与真实日期的统计。
 */
@SpringBootTest(properties = {
        // 让「日上限」断言可预测：20 条记录抢 10 分
        "yuedong.points.sport.daily-cap=10",
        // 测试期间不消费真实队列，避免把线上消息吃掉
        "spring.rabbitmq.listener.simple.auto-startup=false"
})
class PointsConcurrencyTest {

    /** 日上限用例的专用用户。 */
    private static final long CAP_USER = 9_000_001L;
    /** 重复消息用例的专用用户。 */
    private static final long DUP_USER = 9_000_002L;
    /** 签到用例的专用用户。 */
    private static final long SIGN_USER = 9_000_003L;
    /** 宕机重投幂等用例的专用用户。 */
    private static final long CRASH_USER = 9_000_004L;
    /** 远离真实业务的业务日期。 */
    private static final LocalDate CAP_DATE = LocalDate.of(2099, 1, 1);
    private static final LocalDate DUP_DATE = LocalDate.of(2099, 1, 2);
    private static final LocalDate CRASH_DATE = LocalDate.of(2099, 1, 3);
    /** 日上限配置值，与 @SpringBootTest 的属性保持一致。 */
    private static final int DAILY_CAP = 10;
    /** 并发线程数。 */
    private static final int THREADS = 20;

    @Autowired
    private PointsService pointsService;
    @Autowired
    private BoardService boardService;
    @Autowired
    private SignService signService;
    @Autowired
    private SeasonService seasonService;
    @Autowired
    private StringRedisTemplate redisTemplate;
    @Autowired
    private JdbcTemplate jdbcTemplate;
    @Autowired
    private org.springframework.transaction.support.TransactionTemplate transactions;

    @Test
    void rolledBackSignDoesNotPublishBitmapOrScoreAndCanBeRetried() {
        UserContext.set(SIGN_USER, "concurrency-test", "USER");
        try {
            LocalDate today = LocalDate.now();
            String board = RedisKeys.BOARD_TOTAL + seasonService.forDate(today).getId();
            String bitmap = RedisKeys.SIGN + SIGN_USER + ":" + today.format(DateTimeFormatter.ofPattern("yyyyMM"));
            transactions.executeWithoutResult(tx -> {
                signService.sign();
                tx.setRollbackOnly();
            });
            assertEquals(Boolean.FALSE, redisTemplate.opsForValue().getBit(bitmap, today.getDayOfMonth() - 1L));
            org.junit.jupiter.api.Assertions.assertNull(redisTemplate.opsForZSet().score(board, member(SIGN_USER)));
            assertEquals(0, jdbcTemplate.queryForObject(
                    "SELECT COUNT(*) FROM sport_sign_record WHERE user_id=?", Integer.class, SIGN_USER));
            signService.sign();
            assertEquals(Boolean.TRUE, redisTemplate.opsForValue().getBit(bitmap, today.getDayOfMonth() - 1L));
        } finally {
            UserContext.clear();
        }
    }

    @Test
    void postingDateSelectsSeasonAndEqualScoresUseAscendingUserId() throws Exception {
        var season = seasonService.forDate(DUP_DATE);
        org.junit.jupiter.api.Assertions.assertNotEquals(seasonService.currentSeason().getId(), season.getId());
        pointsService.handleCreated(createdEvent(DUP_USER, DUP_DATE, 600, 951000001L));
        pointsService.handleCreated(createdEvent(CAP_USER, CAP_DATE, 600, 951000002L));
        flushBoardForSeason(season.getId());
        String key = RedisKeys.BOARD_TOTAL + season.getId();
        var board = redisTemplate.opsForZSet();
        assertTrue(board.reverseRank(key, member(CAP_USER)) < board.reverseRank(key, member(DUP_USER)));
    }

    /**
     * 触发冷赛季的 board_refresh 补偿重建：incr_board.lua 在榜单 key 不存在时会转入补偿队列，
     * 避免构造残缺单人榜；若后台 @Scheduled 恰好持有刷新锁，短轮询重试直至该赛季补偿队列排空。
     */
    private void flushBoardForSeason(int seasonId) throws InterruptedException {
        for (int attempt = 0; attempt < 20; attempt++) {
            boardService.flushBoardChanges();
            Integer pending = jdbcTemplate.queryForObject(
                    "SELECT COUNT(*) FROM board_refresh WHERE season_id = ? AND user_id IN (?, ?, ?, ?)",
                    Integer.class, seasonId, CAP_USER, DUP_USER, SIGN_USER, CRASH_USER);
            if (pending != null && pending == 0) {
                return;
            }
            Thread.sleep(50L);
        }
    }

    private static String member(long id) {
        return String.format(java.util.Locale.ROOT, "%019d", Long.MAX_VALUE - id);
    }

    @BeforeEach
    @AfterEach
    void cleanTestData() {
        jdbcTemplate.update("DELETE FROM board_refresh WHERE user_id IN (?, ?, ?, ?)",
                CAP_USER, DUP_USER, SIGN_USER, CRASH_USER);
        jdbcTemplate.update("DELETE FROM user_season_points WHERE user_id IN (?, ?, ?, ?)",
                CAP_USER, DUP_USER, SIGN_USER, CRASH_USER);
        jdbcTemplate.update("DELETE FROM sport_points_record WHERE user_id IN (?, ?, ?, ?)",
                CAP_USER, DUP_USER, SIGN_USER, CRASH_USER);
        jdbcTemplate.update("DELETE FROM sport_sign_record WHERE user_id = ?", SIGN_USER);

        redisTemplate.delete(List.of(
                RedisKeys.DAILY_TOTAL + CAP_DATE + ":" + CAP_USER,
                RedisKeys.DAILY_TOTAL + DUP_DATE + ":" + DUP_USER,
                RedisKeys.DAILY_TOTAL + CRASH_DATE + ":" + CRASH_USER,
                RedisKeys.SIGN + SIGN_USER + ":"
                        + LocalDate.now().format(DateTimeFormatter.ofPattern("yyyyMM"))));

        for (Season season : seasonService.list()) {
            redisTemplate.opsForZSet().remove(RedisKeys.BOARD_TOTAL + season.getId(),
                    member(CAP_USER), member(DUP_USER),
                    member(SIGN_USER), member(CRASH_USER));
        }
    }

    @Test
    @DisplayName("20 条运动同时结算时，日上限 10 分不会被突破")
    void dailyCapHoldsUnderConcurrency() throws Exception {
        runConcurrently(THREADS, i -> pointsService.handleCreated(
                createdEvent(CAP_USER, CAP_DATE, 600, 9_200_000_000_000_000L + i)));

        Integer sum = jdbcTemplate.queryForObject(
                "SELECT COALESCE(SUM(points), 0) FROM sport_points_record "
                        + "WHERE user_id = ? AND biz_date = ? AND points_type = 1",
                Integer.class, CAP_USER, CAP_DATE);
        Integer rows = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM sport_points_record WHERE user_id = ? AND biz_date = ?",
                Integer.class, CAP_USER, CAP_DATE);
        int redisSum = redisTemplate.opsForHash()
                .values(RedisKeys.DAILY_TOTAL + CAP_DATE + ":" + CAP_USER)
                .stream()
                .mapToInt(v -> Integer.parseInt(String.valueOf(v)))
                .sum();

        assertEquals(DAILY_CAP, sum, "实发总分必须恰好等于日上限，不能被并发突破");
        assertEquals(DAILY_CAP, rows, "只有被额度接受的记录才会写流水");
        assertEquals(DAILY_CAP, redisSum, "Redis Hash 汇总计数必须与流水一致");
    }

    @Test
    @DisplayName("Redis 占完额度后宕机未落库，MQ 重投同一 recordId 仍可足额补发")
    void recordIdIdempotentWhenCrashBeforeDbCommit() {
        long firstRecordId = 9_400_000_000_000_000L;
        long crashRecordId = 9_400_000_000_000_001L;

        // 1. 先正常入账 8 分
        pointsService.handleCreated(createdEvent(CRASH_USER, CRASH_DATE, 4800, firstRecordId));

        // 2. 模拟第 2 条记录已在 Redis Hash 占位 2 分（总额达到上限 10），但未及写 MySQL 即宕机
        String key = RedisKeys.DAILY_TOTAL + CRASH_DATE + ":" + CRASH_USER;
        redisTemplate.opsForHash().put(key, String.valueOf(crashRecordId), "2");
        redisTemplate.expire(key, Duration.ofDays(2));

        // 3. MQ 重投第 2 条记录：应直接复用原占位 2 分并落库，不因上限已满被吞掉
        pointsService.handleCreated(createdEvent(CRASH_USER, CRASH_DATE, 1200, crashRecordId));

        Integer sum = jdbcTemplate.queryForObject(
                "SELECT COALESCE(SUM(points), 0) FROM sport_points_record "
                        + "WHERE user_id = ? AND biz_date = ? AND points_type = 1",
                Integer.class, CRASH_USER, CRASH_DATE);
        assertEquals(DAILY_CAP, sum, "同一 recordId 重投不得重复占用额度或少发积分");

        Map<Object, Object> entries = redisTemplate.opsForHash().entries(key);
        int redisSum = entries.values().stream()
                .mapToInt(v -> Integer.parseInt(String.valueOf(v)))
                .sum();
        assertEquals(DAILY_CAP, redisSum, "Redis Hash 总额应保持 10 分");
    }

    @Test
    @DisplayName("同一条消息被两个线程消费，只入账一次且榜单只加一次")
    void duplicateMessageCreditedOnce() throws Exception {
        long recordId = 9_300_000_000_000_001L;
        SportRecordCreatedEvent event = createdEvent(DUP_USER, DUP_DATE, 1800, recordId);

        // 两个线程同时处理同一条事件；唯一键会挡住后到的那个
        runConcurrently(2, i -> pointsService.handleCreated(event));

        Integer rows = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM sport_points_record WHERE user_id = ? AND biz_key = ?",
                Integer.class, DUP_USER, "sport:" + recordId);
        assertEquals(1, rows, "同一业务键只能有一条流水");

        Integer seasonId = seasonService.forDate(DUP_DATE).getId();
        Integer summaryPoints = jdbcTemplate.queryForObject(
                "SELECT points FROM user_season_points WHERE season_id = ? AND user_id = ?",
                Integer.class, seasonId, DUP_USER);
        assertEquals(3, summaryPoints, "赛季汇总表只能加一次分，重复消费不得翻倍");
        flushBoardForSeason(seasonId);
        Double score = redisTemplate.opsForZSet()
                .score(RedisKeys.BOARD_TOTAL + seasonId, member(DUP_USER));
        assertNotNull(score, "榜单里应有该用户");
        assertEquals(3.0, score, "榜单只能加一次分，重复消费不得翻倍");
    }

    @Test
    @DisplayName("同一用户 10 次并发签到，只有 1 次成功")
    void concurrentSignOnlyOnceSucceeds() throws Exception {
        AtomicInteger success = new AtomicInteger();
        AtomicInteger duplicated = new AtomicInteger();

        runConcurrently(10, i -> {
            UserContext.set(SIGN_USER, "concurrency-test", "USER");
            try {
                signService.sign();
                success.incrementAndGet();
            } catch (BizException e) {
                duplicated.incrementAndGet();
            } catch (Exception ignored) {
                // 其他异常（如唯一键冲突）不改变「只成功一次」的结论
            } finally {
                UserContext.clear();
            }
        });

        assertEquals(1, success.get(), "同一天只允许签到成功一次");
        assertEquals(9, duplicated.get(), "其余 9 次应被判定为重复签到");

        Integer rows = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM sport_points_record WHERE user_id = ? AND biz_key = ?",
                Integer.class, SIGN_USER, "sign:" + LocalDate.now());
        assertEquals(1, rows, "签到积分只能入账一次");
    }

    /**
     * 组装一条运动创建事件。
     */
    private SportRecordCreatedEvent createdEvent(long userId, LocalDate bizDate, int durationSec, long recordId) {
        return SportRecordCreatedEvent.builder()
                .eventId(UUID.randomUUID().toString())
                .recordId(recordId)
                .userId(userId)
                .userSportId(1L)
                .durationSec(durationSec)
                .bizDate(bizDate)
                .occurredAt(LocalDateTime.now())
                .build();
    }

    /**
     * 让 N 个线程在同一时刻起跑，全部结束后返回。
     *
     * <p>必须同时起跑：顺序调用两次测不出并发问题——唯一索引和 SETBIT 当然都能挡住。
     */
    private void runConcurrently(int threads, IntConsumer action) throws InterruptedException {
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        var failure = new java.util.concurrent.atomic.AtomicReference<Throwable>();
        CountDownLatch start = new CountDownLatch(1);
        CountDownLatch finished = new CountDownLatch(threads);
        for (int i = 0; i < threads; i++) {
            int index = i;
            pool.execute(() -> {
                try {
                    start.await();
                    action.accept(index);
                } catch (Throwable e) {
                    failure.compareAndSet(null, e);
                    if (e instanceof InterruptedException) Thread.currentThread().interrupt();
                } finally {
                    finished.countDown();
                }
            });
        }
        start.countDown();
        assertTrue(finished.await(60, TimeUnit.SECONDS), "并发任务未在 60 秒内完成");
        pool.shutdownNow();
        if (failure.get() != null) throw new AssertionError("并发任务异常", failure.get());
    }
}
