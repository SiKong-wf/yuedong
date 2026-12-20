/*
 * 赛季积分榜单服务。
 * 职责：读写 Redis ZSet 赛季总榜（分页、我的排名）、已归档赛季读库、Redis 异常降级与恢复重建、待刷新项批量补偿与每日定时重建。
 * 所属层：service（含定时任务）。
 * 被谁调用：BoardController（榜单与赛季接口）、PointsService（每笔积分变动提交后增量刷新）、Spring 调度器（补偿与重建任务）。
 * 依赖：Redis ZSet、SeasonService、UserSeasonPointsMapper（赛季汇总表）、PointsRecordMapper（board_refresh 补偿队列）、
 *       SportBoardMapper、UserClient、RedisLock。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import com.yuedong.api.client.UserClient;
import com.yuedong.api.dto.UserBriefDTO;
import com.yuedong.common.context.UserContext;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.dto.BoardQuery;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.domain.entity.SportBoard;
import com.yuedong.points.domain.vo.BoardItemVO;
import com.yuedong.points.domain.vo.BoardVO;
import com.yuedong.points.domain.vo.SeasonVO;
import com.yuedong.points.domain.vo.UserPointsSumVO;
import com.yuedong.points.mapper.PointsRecordMapper;
import com.yuedong.points.mapper.SportBoardMapper;
import com.yuedong.points.mapper.UserSeasonPointsMapper;
import com.yuedong.points.support.RedisLock;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DataAccessException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ZSetOperations;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Semaphore;

/**
 * 赛季总榜服务。
 *
 * <p>数据分层：{@code sport_points_record}（不可变账本）→ {@code user_season_points}（同事务维护的每人每赛季汇总）
 * → Redis ZSet（实时排序）。
 *
 * <p>核心策略：
 * <ul>
 *   <li>写路径：积分事务提交后用 {@code incr_board.lua} 无锁 {@code ZINCRBY}，不查 MySQL、不抢全局锁；
 *       榜单 key 不存在 / 正在重建 / Redis 异常时才写 {@code board_refresh} 补偿队列；</li>
 *   <li>补偿：{@link #flushBoardChanges()} 每秒按赛季批量 {@code IN} 查汇总表 + 一次 ZADD 写回绝对值；</li>
 *   <li>重建：从汇总表按 userId 游标分批读取（无 GROUP BY），写入临时 key 后 RENAME 原子切换；
 *       重建期间设置 rebuilding 标记，使并发增量转入补偿队列，避免被旧快照覆盖；</li>
 *   <li>降级：Redis 异常时分页读汇总表索引 {@code idx_season_rank}，并用 10 秒本地缓存合并同页请求、
 *       信号量限制个人排名 COUNT 并发，避免故障期间压垮数据库；</li>
 *   <li>已结束赛季（status=2）直接查询 {@code sport_board} 归档快照，不依赖 Redis。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class BoardService {

    private static final String REBUILD_LOCK_KEY = RedisKeys.PREFIX + "lock:board:rebuild";
    private static final String FLUSH_LOCK_KEY = RedisKeys.PREFIX + "lock:board:flush";
    private static final String REBUILDING_FLAG = RedisKeys.PREFIX + "board:rebuilding:";
    private static final Duration REBUILD_LOCK_TTL = Duration.ofMinutes(5);
    private static final Duration FLUSH_LOCK_TTL = Duration.ofSeconds(30);
    private static final long EMPTY_COOLDOWN_MILLIS = 30_000L;
    /** 重建时单批从汇总表读取的行数。 */
    private static final int REBUILD_BATCH = 2_000;
    /** 降级时允许同时执行个人排名 COUNT 的最大并发数。 */
    private static final int FALLBACK_RANK_PERMITS = 8;

    private static final RedisScript<Long> INCR_BOARD_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/incr_board.lua"), Long.class);

    private final StringRedisTemplate redisTemplate;
    private final SeasonService seasonService;
    private final UserClient userClient;
    private final PointsRecordMapper pointsRecordMapper;
    private final UserSeasonPointsMapper userSeasonPointsMapper;
    private final SportBoardMapper sportBoardMapper;
    private final RedisLock redisLock;

    /** 记录在 Redis 故障/写入失败期间可能出现偏差的赛季，恢复后查询时强制触发全量重建。 */
    private final Set<Integer> dirtySeasons = ConcurrentHashMap.newKeySet();
    /** 记录确认数据库也为空的赛季冷却截止时间戳，防止空榜反复击穿数据库。 */
    private final ConcurrentHashMap<Integer, Long> emptyCooldown = new ConcurrentHashMap<>();
    /** 用户简要资料本地缓存（TTL 2 分钟），避免翻榜时每次同步 Feign 查 user 服务。 */
    private final Cache<Long, UserBriefDTO> userBriefCache = Caffeine.newBuilder()
            .maximumSize(5_000)
            .expireAfterWrite(Duration.ofMinutes(2))
            .build();
    /** 降级分页结果短时缓存：同一页的并发请求只回源一次（Caffeine get 对同 key 加载天然合并）。 */
    private final Cache<String, FallbackPage> fallbackPageCache = Caffeine.newBuilder()
            .maximumSize(1_000)
            .expireAfterWrite(Duration.ofSeconds(10))
            .build();
    /** 降级个人排名短时缓存。 */
    private final Cache<String, int[]> fallbackRankCache = Caffeine.newBuilder()
            .maximumSize(20_000)
            .expireAfterWrite(Duration.ofSeconds(10))
            .build();
    /** 降级时个人排名 COUNT 的并发闸门，拿不到许可只返回积分不返回名次。 */
    private final Semaphore fallbackRankPermits = new Semaphore(FALLBACK_RANK_PERMITS);

    // 调用用户服务内部接口所需的共享 token，由 yuedong.internal.token 注入，与 user 服务校验值一致。
    @Value("${yuedong.internal.token:}")
    private String internalToken;

    private record FallbackPage(long total, List<UserPointsSumVO> rows) {
    }

    /**
     * 分页查询赛季总榜，并附带当前登录用户的排名与积分。
     *
     * @param query 赛季 id（为空取当前赛季）与分页参数
     * @return 榜单页数据；未登录或未上榜时 myRank/myPoints 为 0
     */
    public BoardVO query(BoardQuery query) {
        Season season = seasonService.getSeason(query.getSeasonId());
        if (isArchivedSeason(season)) {
            return queryArchivedBoard(season, query);
        }
        String key = RedisKeys.BOARD_TOTAL + season.getId();
        try {
            if (dirtySeasons.contains(season.getId()) && !rebuildSeasonWithLock(season.getId(), true)) {
                return queryFromDatabase(season, query);
            }
            Long total = redisTemplate.opsForZSet().zCard(key);
            if ((total == null || total == 0) && !isInEmptyCooldown(season.getId())) {
                if (!rebuildSeasonWithLock(season.getId(), false)) {
                    return queryFromDatabase(season, query);
                }
                total = redisTemplate.opsForZSet().zCard(key);
            }
            return readRedisBoardPage(season, key, total == null ? 0L : total, query);
        } catch (DataAccessException e) {
            dirtySeasons.add(season.getId());
            log.warn("读取 Redis 赛季榜单失败，降级查询 MySQL 汇总表，seasonId={}", season.getId(), e);
            return queryFromDatabase(season, query);
        }
    }

    /**
     * 查询当前用户在指定赛季的排名与积分，不分页、不查用户资料。
     *
     * @param seasonId 赛季 id，为空或 0 表示当前赛季
     */
    public BoardVO myRank(Integer seasonId) {
        Season season = seasonService.getSeason(seasonId);
        Long userId = UserContext.getUserId();
        if (userId == null) {
            return emptyBoard(season);
        }
        if (isArchivedSeason(season)) {
            return myRankArchived(season, userId);
        }
        String key = RedisKeys.BOARD_TOTAL + season.getId();
        try {
            if (dirtySeasons.contains(season.getId()) && !rebuildSeasonWithLock(season.getId(), true)) {
                return myRankFromDatabase(season, userId);
            }
            Long rank = redisTemplate.opsForZSet().reverseRank(key, member(userId));
            Double score = redisTemplate.opsForZSet().score(key, member(userId));
            if (rank == null && !isInEmptyCooldown(season.getId())) {
                Long total = redisTemplate.opsForZSet().zCard(key);
                if (total == null || total == 0) {
                    if (!rebuildSeasonWithLock(season.getId(), false)) {
                        return myRankFromDatabase(season, userId);
                    }
                    rank = redisTemplate.opsForZSet().reverseRank(key, member(userId));
                    score = redisTemplate.opsForZSet().score(key, member(userId));
                }
            }
            return buildMyRankVO(season, rank == null ? 0 : rank.intValue() + 1,
                    score == null ? 0 : score.intValue());
        } catch (DataAccessException e) {
            dirtySeasons.add(season.getId());
            log.warn("查询 Redis 我的排名失败，降级查询 MySQL 汇总表，seasonId={}, userId={}",
                    season.getId(), userId, e);
            return myRankFromDatabase(season, userId);
        }
    }

    /**
     * 列出全部赛季（按 id 倒序），供前端赛季切换下拉使用。
     */
    public List<SeasonVO> seasons() {
        return seasonService.listSeasons().stream().map(season -> {
            SeasonVO vo = new SeasonVO();
            vo.setId(season.getId());
            vo.setName(season.getName());
            vo.setBeginDate(season.getBeginDate());
            vo.setEndDate(season.getEndDate());
            vo.setStatus(season.getStatus());
            return vo;
        }).toList();
    }

    // ZREVRANGE 同分时按字典序倒排，用定宽反码使较小的正整数 ID 在前。
    static String member(long uid) {
        return String.format(java.util.Locale.ROOT, "%019d", Long.MAX_VALUE - uid);
    }

    private static long userOf(String member) {
        return Long.MAX_VALUE - Long.parseLong(member);
    }

    /**
     * 积分变动后增量刷新榜单：事务提交后执行，无锁、不查 MySQL。
     *
     * <p>仅当榜单 key 不存在、正在重建、赛季已归档或 Redis 异常时，才写入 {@code board_refresh} 由后台补偿；
     * 补偿写入失败时依赖每日 03:00 全量重建兜底。
     */
    public void increment(Long userId, int points, Integer seasonId) {
        if (userId == null || seasonId == null || points == 0) return;
        Runnable action = () -> applyIncrement(userId, points, seasonId);
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    action.run();
                }
            });
        } else {
            action.run();
        }
    }

    private void applyIncrement(Long userId, int points, Integer seasonId) {
        try {
            Season season = seasonService.getByIdCached(seasonId);
            if (season == null) {
                return;
            }
            if (isArchivedSeason(season)) {
                // 已归档赛季不能复活 Redis key，交给后台补偿重新归档
                queueRefreshQuietly(seasonId, userId);
                return;
            }
            Long applied = redisTemplate.execute(INCR_BOARD_SCRIPT,
                    List.of(RedisKeys.BOARD_TOTAL + seasonId, REBUILDING_FLAG + seasonId),
                    member(userId), String.valueOf(points));
            if (applied != null && applied == 1L) {
                emptyCooldown.remove(seasonId);
                return;
            }
            if (points > 0) {
                emptyCooldown.remove(seasonId);
            }
            queueRefreshQuietly(seasonId, userId);
        } catch (RuntimeException e) {
            dirtySeasons.add(seasonId);
            log.warn("榜单增量刷新失败，转入补偿队列 seasonId={}, userId={}", seasonId, userId, e);
            queueRefreshQuietly(seasonId, userId);
        }
    }

    private void queueRefreshQuietly(Integer seasonId, Long userId) {
        try {
            pointsRecordMapper.queueRefresh(seasonId, userId);
        } catch (RuntimeException e) {
            log.error("写入榜单补偿队列失败，等待每日全量重建修正 seasonId={}, userId={}", seasonId, userId, e);
        }
    }

    /**
     * 每秒批量处理补偿队列：按赛季分组，一次 IN 查询汇总表 + 一次 ZADD/ZREM 写回绝对值。
     */
    @Scheduled(fixedDelay = 1000)
    public void flushBoardChanges() {
        List<PointsRecordMapper.Refresh> pending = pointsRecordMapper.pendingRefreshes();
        if (pending == null || pending.isEmpty()) {
            return;
        }
        String token = redisLock.tryLock(FLUSH_LOCK_KEY, FLUSH_LOCK_TTL);
        if (token == null) {
            return;
        }
        try {
            Map<Integer, List<PointsRecordMapper.Refresh>> bySeason = new LinkedHashMap<>();
            for (PointsRecordMapper.Refresh change : pending) {
                bySeason.computeIfAbsent(change.seasonId(), k -> new ArrayList<>()).add(change);
            }
            bySeason.forEach(this::flushSeason);
        } finally {
            redisLock.unlock(FLUSH_LOCK_KEY, token);
        }
    }

    private void flushSeason(Integer seasonId, List<PointsRecordMapper.Refresh> changes) {
        try {
            Season season = seasonService.getByIdCached(seasonId);
            if (season == null) {
                changes.forEach(pointsRecordMapper::acknowledge);
                return;
            }
            if (isArchivedSeason(season)) {
                seasonService.refreshArchive(season);
                changes.forEach(pointsRecordMapper::acknowledge);
                return;
            }
            if (Boolean.TRUE.equals(redisTemplate.hasKey(REBUILDING_FLAG + seasonId))) {
                return; // 重建中，等切换完成后再写绝对值
            }
            String key = RedisKeys.BOARD_TOTAL + seasonId;
            if (!Boolean.TRUE.equals(redisTemplate.hasKey(key))) {
                if (rebuildSeasonWithLock(seasonId, true)) {
                    changes.forEach(pointsRecordMapper::acknowledge);
                }
                return;
            }
            List<Long> userIds = changes.stream().map(PointsRecordMapper.Refresh::userId).distinct().toList();
            Map<Long, Integer> scores = new HashMap<>();
            for (UserPointsSumVO row : userSeasonPointsMapper.listByUsers(seasonId, userIds)) {
                if (row.getUserId() != null && row.getTotal() != null) {
                    scores.put(row.getUserId(), row.getTotal());
                }
            }
            Set<ZSetOperations.TypedTuple<String>> upserts = new HashSet<>();
            List<String> removals = new ArrayList<>();
            for (Long uid : userIds) {
                Integer score = scores.get(uid);
                if (score == null || score == 0) {
                    removals.add(member(uid));
                } else {
                    upserts.add(ZSetOperations.TypedTuple.of(member(uid), score.doubleValue()));
                }
            }
            if (!upserts.isEmpty()) {
                redisTemplate.opsForZSet().add(key, upserts);
            }
            if (!removals.isEmpty()) {
                redisTemplate.opsForZSet().remove(key, removals.toArray());
            }
            emptyCooldown.remove(seasonId);
            // 只按版本确认：处理期间同一用户又有新变动时，新版本行不会被误删
            changes.forEach(pointsRecordMapper::acknowledge);
        } catch (RuntimeException e) {
            dirtySeasons.add(seasonId);
            log.warn("榜单补偿批量刷新失败，保留待刷新项 seasonId={}, size={}", seasonId, changes.size(), e);
        }
    }

    /**
     * 每天凌晨从赛季汇总表重建当前赛季榜单，修正 Redis 丢数据或增量偏差。
     */
    @Scheduled(cron = "0 0 3 * * ?")
    public void rebuildCurrentSeason() {
        boolean executed = redisLock.runIfLocked(REBUILD_LOCK_KEY, REBUILD_LOCK_TTL, () -> {
            Season season = seasonService.currentSeason();
            doRebuildSeason(season.getId());
        });
        if (!executed) {
            log.info("榜单重建任务已被其他实例执行，跳过");
        }
    }

    /**
     * 从 Redis 读取榜单分页数据，并补齐用户信息与当前用户排名。
     */
    private BoardVO readRedisBoardPage(Season season, String key, long total, BoardQuery query) {
        int pageNo = query.pageNo();
        int pageSize = query.pageSize();
        long offset = (long) (pageNo - 1) * pageSize;
        long pages = total == 0 ? 0 : (total + pageSize - 1) / pageSize;

        Set<ZSetOperations.TypedTuple<String>> tuples =
                redisTemplate.opsForZSet().reverseRangeWithScores(key, offset, offset + pageSize - 1);
        List<BoardItemVO> list = new ArrayList<>();
        if (tuples != null && !tuples.isEmpty()) {
            List<Long> userIds = tuples.stream()
                    .map(t -> t.getValue() == null ? null : userOf(t.getValue()))
                    .filter(id -> id != null)
                    .toList();
            Map<Long, UserBriefDTO> userMap = fetchUserMap(userIds);
            // 名次由分页偏移推导，不依赖 ZSet 自带排名，避免与并发写入产生不一致。
            int rank = (int) offset + 1;
            for (ZSetOperations.TypedTuple<String> tuple : tuples) {
                if (tuple.getValue() == null) {
                    continue;
                }
                Long userId = userOf(tuple.getValue());
                int score = tuple.getScore() == null ? 0 : tuple.getScore().intValue();
                list.add(toBoardItem(rank++, userId, score, userMap.get(userId)));
            }
        }

        BoardVO vo = buildPageVO(season, total, pages, list);
        Long userId = UserContext.getUserId();
        if (userId != null) {
            Long rank = redisTemplate.opsForZSet().reverseRank(key, member(userId));
            Double score = redisTemplate.opsForZSet().score(key, member(userId));
            vo.setMyRank(rank == null ? 0 : rank.intValue() + 1);
            vo.setMyPoints(score == null ? 0 : score.intValue());
        }
        return vo;
    }

    /**
     * 查询已归档赛季（status=2）的榜单快照，直接读取 MySQL sport_board（前 100 名）。
     */
    private BoardVO queryArchivedBoard(Season season, BoardQuery query) {
        Page<SportBoard> page = new Page<>(query.pageNo(), query.pageSize());
        sportBoardMapper.selectPage(page, new LambdaQueryWrapper<SportBoard>()
                .eq(SportBoard::getSeasonId, season.getId())
                .orderByAsc(SportBoard::getRankNo));

        List<SportBoard> records = page.getRecords();
        List<Long> userIds = records.stream().map(SportBoard::getUserId).toList();
        Map<Long, UserBriefDTO> userMap = fetchUserMap(userIds);
        List<BoardItemVO> list = records.stream()
                .map(row -> toBoardItem(row.getRankNo(), row.getUserId(), row.getPoints(), userMap.get(row.getUserId())))
                .toList();

        BoardVO vo = buildPageVO(season, page.getTotal(), page.getPages(), list);
        Long userId = UserContext.getUserId();
        if (userId != null) {
            BoardVO myRank = myRankArchived(season, userId);
            vo.setMyRank(myRank.getMyRank());
            vo.setMyPoints(myRank.getMyPoints());
        }
        return vo;
    }

    /**
     * 查询当前用户在已归档赛季的名次与积分：前 100 名取 sport_board，百名外点查汇总表积分。
     */
    private BoardVO myRankArchived(Season season, Long userId) {
        SportBoard archived = sportBoardMapper.selectOne(new LambdaQueryWrapper<SportBoard>()
                .eq(SportBoard::getSeasonId, season.getId())
                .eq(SportBoard::getUserId, userId));
        if (archived != null) {
            return buildMyRankVO(season, archived.getRankNo(), archived.getPoints());
        }
        Integer points = userSeasonPointsMapper.findPoints(season.getId(), userId);
        return buildMyRankVO(season, 0, points == null ? 0 : points);
    }

    /**
     * Redis 异常或并发重建中，降级从汇总表索引分页读取（10 秒本地缓存合并同页请求）。
     */
    private BoardVO queryFromDatabase(Season season, BoardQuery query) {
        int pageNo = query.pageNo();
        int pageSize = query.pageSize();
        long offset = (long) (pageNo - 1) * pageSize;
        String cacheKey = season.getId() + ":" + pageNo + ":" + pageSize;
        FallbackPage page = fallbackPageCache.get(cacheKey, k -> new FallbackPage(
                userSeasonPointsMapper.countRankedUsers(season.getId()),
                userSeasonPointsMapper.listPageBySeason(season.getId(), offset, pageSize)));
        long total = page.total();
        long pages = total == 0 ? 0 : (total + pageSize - 1) / pageSize;

        List<UserPointsSumVO> rows = page.rows() == null ? List.of() : page.rows();
        Map<Long, UserBriefDTO> userMap = fetchUserMap(rows.stream().map(UserPointsSumVO::getUserId).toList());
        List<BoardItemVO> list = new ArrayList<>(rows.size());
        int rank = (int) offset + 1;
        for (UserPointsSumVO sum : rows) {
            list.add(toBoardItem(rank++, sum.getUserId(), sum.getTotal(), userMap.get(sum.getUserId())));
        }

        BoardVO vo = buildPageVO(season, total, pages, list);
        Long userId = UserContext.getUserId();
        if (userId != null) {
            BoardVO myRank = myRankFromDatabase(season, userId);
            vo.setMyRank(myRank.getMyRank());
            vo.setMyPoints(myRank.getMyPoints());
        }
        return vo;
    }

    /**
     * Redis 异常时计算个人排名：积分走主键点查；名次 COUNT 受信号量限流，拿不到许可时名次返回 0（只展示积分）。
     */
    private BoardVO myRankFromDatabase(Season season, Long userId) {
        String cacheKey = season.getId() + ":" + userId;
        int[] cached = fallbackRankCache.getIfPresent(cacheKey);
        if (cached != null) {
            return buildMyRankVO(season, cached[0], cached[1]);
        }
        Integer pointsValue = userSeasonPointsMapper.findPoints(season.getId(), userId);
        int points = pointsValue == null ? 0 : pointsValue;
        if (points == 0) {
            fallbackRankCache.put(cacheKey, new int[]{0, 0});
            return buildMyRankVO(season, 0, 0);
        }
        if (!fallbackRankPermits.tryAcquire()) {
            return buildMyRankVO(season, 0, points);
        }
        try {
            int rank = (int) userSeasonPointsMapper.countAhead(season.getId(), points, userId) + 1;
            fallbackRankCache.put(cacheKey, new int[]{rank, points});
            return buildMyRankVO(season, rank, points);
        } finally {
            fallbackRankPermits.release();
        }
    }

    /**
     * 加锁按需重建指定赛季的 Redis ZSet 榜单。
     *
     * @param force 为 {@code true} 时忽略 zCard &gt; 0 检查（用于恢复 dirtySeasons）
     * @return {@code true} 表示本线程确认重建完成（含锁内二次检查已由他人完成）；{@code false} 表示未抢到锁需降级查库
     */
    private boolean rebuildSeasonWithLock(Integer seasonId, boolean force) {
        String token = redisLock.tryLock(REBUILD_LOCK_KEY, REBUILD_LOCK_TTL);
        if (token == null) {
            return false;
        }
        try {
            String key = RedisKeys.BOARD_TOTAL + seasonId;
            if (!force && !dirtySeasons.contains(seasonId)) {
                Long existing = redisTemplate.opsForZSet().zCard(key);
                if (existing != null && existing > 0) {
                    return true;
                }
                if (isInEmptyCooldown(seasonId)) {
                    return true;
                }
            }
            doRebuildSeason(seasonId);
            return true;
        } finally {
            redisLock.unlock(REBUILD_LOCK_KEY, token);
        }
    }

    /**
     * 重建实现：先打 rebuilding 标记（使并发增量转入补偿队列），再按 userId 游标分批读汇总表写入临时 key，
     * 最后 RENAME 原子覆盖正式 key 并清除标记。
     */
    private void doRebuildSeason(Integer seasonId) {
        String key = RedisKeys.BOARD_TOTAL + seasonId;
        String tempKey = key + ":rebuild";
        String flagKey = REBUILDING_FLAG + seasonId;
        // 标记必须早于读取快照：快照之后提交的增量会看到标记并进入补偿队列，切换后再按绝对值补齐
        redisTemplate.opsForValue().set(flagKey, "1", REBUILD_LOCK_TTL);
        try {
            redisTemplate.delete(tempKey);
            long afterUserId = 0L;
            int users = 0;
            while (true) {
                List<UserPointsSumVO> batch =
                        userSeasonPointsMapper.listBatchForRebuild(seasonId, afterUserId, REBUILD_BATCH);
                if (batch == null || batch.isEmpty()) {
                    break;
                }
                Set<ZSetOperations.TypedTuple<String>> tuples = new HashSet<>(batch.size());
                for (UserPointsSumVO sum : batch) {
                    if (sum.getUserId() == null || sum.getTotal() == null) {
                        continue;
                    }
                    tuples.add(ZSetOperations.TypedTuple.of(member(sum.getUserId()), sum.getTotal().doubleValue()));
                    afterUserId = Math.max(afterUserId, sum.getUserId());
                }
                if (!tuples.isEmpty()) {
                    redisTemplate.opsForZSet().add(tempKey, tuples);
                    users += tuples.size();
                }
                if (batch.size() < REBUILD_BATCH) {
                    break;
                }
            }
            if (users > 0) {
                // 原子 RENAME 覆盖，不出现目标 key 消失的空档
                redisTemplate.rename(tempKey, key);
                emptyCooldown.remove(seasonId);
            } else {
                redisTemplate.delete(key);
                emptyCooldown.put(seasonId, System.currentTimeMillis() + EMPTY_COOLDOWN_MILLIS);
            }
            dirtySeasons.remove(seasonId);
            log.info("赛季榜单重建完成，seasonId={}, users={}", seasonId, users);
        } finally {
            redisTemplate.delete(flagKey);
        }
    }

    private Map<Long, UserBriefDTO> fetchUserMap(List<Long> userIds) {
        if (userIds == null || userIds.isEmpty()) {
            return Map.of();
        }
        Map<Long, UserBriefDTO> result = new HashMap<>(userIds.size());
        List<Long> missingIds = new ArrayList<>();
        for (Long uid : userIds) {
            if (uid == null || result.containsKey(uid)) {
                continue;
            }
            UserBriefDTO cached = userBriefCache.getIfPresent(uid);
            if (cached != null) {
                result.put(uid, cached);
            } else if (!missingIds.contains(uid)) {
                missingIds.add(uid);
            }
        }
        if (!missingIds.isEmpty()) {
            try {
                List<UserBriefDTO> users = userClient.listByIds(missingIds, internalToken);
                if (users != null) {
                    for (UserBriefDTO user : users) {
                        if (user != null && user.getId() != null) {
                            userBriefCache.put(user.getId(), user);
                            result.put(user.getId(), user);
                        }
                    }
                }
            } catch (Exception e) {
                log.warn("查询榜单用户信息失败，忽略未命中昵称", e);
            }
        }
        return result;
    }

    private BoardItemVO toBoardItem(int rank, Long userId, Integer points, UserBriefDTO user) {
        BoardItemVO item = new BoardItemVO();
        item.setRank(rank);
        item.setUserId(userId);
        item.setPoints(points == null ? 0 : points);
        item.setNickname(user == null ? "用户" + userId : user.getNickname());
        item.setAvatar(user == null ? null : user.getAvatar());
        return item;
    }

    private BoardVO buildPageVO(Season season, long total, long pages, List<BoardItemVO> list) {
        BoardVO vo = new BoardVO();
        vo.setSeasonId(season.getId());
        vo.setSeasonName(season.getName());
        vo.setTotal(total);
        vo.setPages(pages);
        vo.setList(list);
        return vo;
    }

    private BoardVO buildMyRankVO(Season season, int myRank, int myPoints) {
        BoardVO vo = new BoardVO();
        vo.setSeasonId(season.getId());
        vo.setSeasonName(season.getName());
        vo.setMyRank(myRank);
        vo.setMyPoints(myPoints);
        return vo;
    }

    private boolean isArchivedSeason(Season season) {
        return season != null && season.getStatus() != null && season.getStatus() == 2;
    }

    private boolean isInEmptyCooldown(Integer seasonId) {
        Long until = emptyCooldown.get(seasonId);
        return until != null && until > System.currentTimeMillis();
    }

    /**
     * 构造未登录/无数据时的空榜单返回体。
     */
    private BoardVO emptyBoard(Season season) {
        BoardVO vo = new BoardVO();
        vo.setSeasonId(season.getId());
        vo.setSeasonName(season.getName());
        vo.setMyRank(0);
        vo.setMyPoints(0);
        vo.setTotal(0L);
        vo.setPages(0L);
        vo.setList(List.of());
        return vo;
    }
}
