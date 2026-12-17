/*
 * 赛季积分榜单服务。
 * 职责：读写 Redis ZSet 赛季总榜（分页、我的排名）、已归档赛季读库、Redis 异常降级与恢复重建、赛季列表与每日定时重建。
 * 所属层：service（含定时任务）。
 * 被谁调用：BoardController（榜单与赛季接口）、PointsService（每笔积分变动后累加）、Spring 调度器（重建任务）。
 * 依赖：Redis ZSet、SeasonService、PointsRecordMapper、SportBoardMapper、UserClient、RedisLock。
 */
package com.yuedong.points.service;

import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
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
import com.yuedong.points.support.RedisLock;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataAccessException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ZSetOperations;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.stream.Collectors;

/**
 * 赛季总榜服务。
 *
 * <p>核心策略：
 * <ul>
 *   <li>进行中赛季实时榜单存放在 Redis ZSet（member=userId，score=赛季累计净积分）；</li>
 *   <li>已结束赛季（status=2）直接查询 {@code sport_board} 归档快照（百名外补查个人流水净积分），不依赖 Redis；</li>
 *   <li>进行中赛季若遇 ZSet 缺失（重启丢失）则加分布式锁按需重建（带 30 秒空榜防穿透冷却）；</li>
 *   <li>若遇 Redis 宕机抛异常，读路径自动降级查 MySQL 聚合返回并标记 {@link #dirtySeasons}，
 *       写路径 {@link #increment} 捕获异常标记待重建而不回滚发积分主事务；Redis 恢复后查询路径会优先触发全量重建。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class BoardService {

    private static final String REBUILD_LOCK_KEY = RedisKeys.PREFIX + "lock:board:rebuild";
    private static final Duration REBUILD_LOCK_TTL = Duration.ofMinutes(5);
    private static final long EMPTY_COOLDOWN_MILLIS = 30_000L;

    private static final Comparator<UserPointsSumVO> RANK_COMPARATOR = Comparator
            .comparing(UserPointsSumVO::getTotal, Comparator.reverseOrder())
            .thenComparing(UserPointsSumVO::getUserId);

    private final StringRedisTemplate redisTemplate;
    private final SeasonService seasonService;
    private final UserClient userClient;
    private final PointsRecordMapper pointsRecordMapper;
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

    // 调用用户服务内部接口所需的共享 token，由 yuedong.internal.token 注入，与 user 服务校验值一致。
    @Value("${yuedong.internal.token:}")
    private String internalToken;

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
            log.warn("读取 Redis 赛季榜单失败，降级查询 MySQL，seasonId={}", season.getId(), e);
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
            log.warn("查询 Redis 我的排名失败，降级查询 MySQL，seasonId={}, userId={}",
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

    /** 与账本一起写入待刷新项。提交后的即时刷新失败也可从数据库恢复。 */
    public void increment(Long userId, int points, Integer seasonId) {
        if (seasonId == null || points == 0) return;
        pointsRecordMapper.queueRefresh(seasonId, userId);
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override public void afterCommit() {
                    refreshUser(seasonId, userId, false);
                }
            });
        } else {
            refreshUser(seasonId, userId, false);
        }
    }

    @Scheduled(fixedDelay = 1000)
    public void flushBoardChanges() {
        for (var change : pointsRecordMapper.pendingRefreshes()) {
            if (refreshUser(change.seasonId(), change.userId(), true)) {
                // 同一用户可能已有更新的流水，旧任务不能删除新版本。
                pointsRecordMapper.acknowledge(change);
            }
        }
    }

    private boolean refreshUser(Integer sid, Long uid, boolean background) {
        try {
            Season season = seasonService.getById(sid);
            if (isArchivedSeason(season)) {
                if (!background) return false;
                seasonService.refreshArchive(season);
                return true;
            }
            String token = redisLock.tryLock(REBUILD_LOCK_KEY, REBUILD_LOCK_TTL);
            if (token == null) return false;
            try {
                String key = RedisKeys.BOARD_TOTAL + sid;
                if (!Boolean.TRUE.equals(redisTemplate.hasKey(key))) {
                    doRebuildSeason(sid);
                } else {
                    Integer score = pointsRecordMapper.sumUserPointsBySeason(sid, uid);
                    if (score == null || score == 0) {
                        redisTemplate.opsForZSet().remove(key, member(uid));
                    } else {
                        redisTemplate.opsForZSet().add(key, member(uid), score);
                    }
                    emptyCooldown.remove(sid);
                }
                return true;
            } finally {
                redisLock.unlock(REBUILD_LOCK_KEY, token);
            }
        } catch (RuntimeException e) {
            dirtySeasons.add(sid);
            log.warn("榜单刷新失败，保留待刷新项 seasonId={}, userId={}", sid, uid, e);
            return false;
        }
    }

    /**
     * 每天凌晨从积分流水重建当前赛季榜单，防止 Redis 丢数据。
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
     * 查询当前用户在已归档赛季的名次与积分：前 100 名取 sport_board，百名外补查个人流水净积分。
     */
    private BoardVO myRankArchived(Season season, Long userId) {
        SportBoard archived = sportBoardMapper.selectOne(new LambdaQueryWrapper<SportBoard>()
                .eq(SportBoard::getSeasonId, season.getId())
                .eq(SportBoard::getUserId, userId));
        if (archived != null) {
            return buildMyRankVO(season, archived.getRankNo(), archived.getPoints());
        }
        Integer points = pointsRecordMapper.sumUserPointsBySeason(season.getId(), userId);
        return buildMyRankVO(season, 0, points == null ? 0 : points);
    }

    /**
     * Redis 异常或并发重建中，直接降级查询 MySQL 覆盖索引聚合返回赛季总榜。
     */
    private BoardVO queryFromDatabase(Season season, BoardQuery query) {
        List<UserPointsSumVO> sorted = loadSortedSeasonSums(season.getId());
        int pageNo = query.pageNo();
        int pageSize = query.pageSize();
        long total = sorted.size();
        long pages = total == 0 ? 0 : (total + pageSize - 1) / pageSize;

        int from = (int) Math.min((long) (pageNo - 1) * pageSize, total);
        int to = (int) Math.min(from + pageSize, total);
        List<UserPointsSumVO> slice = from >= to ? List.of() : sorted.subList(from, to);

        Map<Long, UserBriefDTO> userMap = fetchUserMap(
                slice.stream().map(UserPointsSumVO::getUserId).toList());
        List<BoardItemVO> list = new ArrayList<>(slice.size());
        int rank = from + 1;
        for (UserPointsSumVO sum : slice) {
            list.add(toBoardItem(rank++, sum.getUserId(), sum.getTotal(), userMap.get(sum.getUserId())));
        }

        BoardVO vo = buildPageVO(season, total, pages, list);
        Long userId = UserContext.getUserId();
        if (userId != null) {
            BoardVO myRank = extractMyRank(season, sorted, userId);
            vo.setMyRank(myRank.getMyRank());
            vo.setMyPoints(myRank.getMyPoints());
        }
        return vo;
    }

    /**
     * Redis 异常或并发重建中，直接从 MySQL 聚合计算当前用户的排名与积分。
     */
    private BoardVO myRankFromDatabase(Season season, Long userId) {
        List<UserPointsSumVO> sorted = loadSortedSeasonSums(season.getId());
        return extractMyRank(season, sorted, userId);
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
     * 重建实现：由数据库聚合出每位用户的赛季净积分，批量写入临时 key，再用 RENAME 原子覆盖正式榜单 key。
     *
     * <p>非空榜单直接 RENAME 覆盖而不预先 DELETE 正式 key，消除重建切换瞬间的空榜闪烁窗口。</p>
     */
    private void doRebuildSeason(Integer seasonId) {
        String key = RedisKeys.BOARD_TOTAL + seasonId;
        List<UserPointsSumVO> sums = pointsRecordMapper.sumPointsBySeason(seasonId);
        // 临时 key 与正式 key 分开，避免重建期间读到半成品榜单。
        String tempKey = key + ":rebuild";
        redisTemplate.delete(tempKey);
        Set<ZSetOperations.TypedTuple<String>> tuples = sums.stream()
                .filter(sum -> sum.getUserId() != null && sum.getTotal() != null)
                .map(sum -> ZSetOperations.TypedTuple.of(member(sum.getUserId()), sum.getTotal().doubleValue()))
                .collect(Collectors.toSet());
        if (!tuples.isEmpty()) {
            // 批量 ZADD + 原子 RENAME 覆盖，不出现目标 key 消失的空档
            redisTemplate.opsForZSet().add(tempKey, tuples);
            redisTemplate.rename(tempKey, key);
            emptyCooldown.remove(seasonId);
        } else {
            redisTemplate.delete(key);
            emptyCooldown.put(seasonId, System.currentTimeMillis() + EMPTY_COOLDOWN_MILLIS);
        }
        dirtySeasons.remove(seasonId);
        log.info("赛季榜单重建完成，seasonId={}, users={}", seasonId, tuples.size());
    }

    private List<UserPointsSumVO> loadSortedSeasonSums(Integer seasonId) {
        return pointsRecordMapper.sumPointsBySeason(seasonId).stream()
                .filter(s -> s.getUserId() != null && s.getTotal() != null)
                .sorted(RANK_COMPARATOR)
                .toList();
    }

    private BoardVO extractMyRank(Season season, List<UserPointsSumVO> sorted, Long userId) {
        for (int i = 0; i < sorted.size(); i++) {
            UserPointsSumVO item = sorted.get(i);
            if (userId.equals(item.getUserId())) {
                return buildMyRankVO(season, i + 1, item.getTotal());
            }
        }
        return buildMyRankVO(season, 0, 0);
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
