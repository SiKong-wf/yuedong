/*
 * 赛季积分榜单服务。
 * 职责：读写 Redis ZSet 赛季总榜（分页、我的排名）、提供赛季列表、接收积分增量、每日定时用流水重建榜单。
 * 所属层：service（含定时任务）。
 * 被谁调用：BoardController（榜单与赛季接口）、PointsService（每笔积分变动后累加）、Spring 调度器（重建任务）。
 * 依赖：Redis ZSet、SeasonService、PointsRecordMapper（重建时全量读流水）、yuedong-user 内部接口（补昵称头像）。
 */
package com.yuedong.points.service;

import com.yuedong.api.client.UserClient;
import com.yuedong.api.dto.UserBriefDTO;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.dto.BoardQuery;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.domain.vo.BoardItemVO;
import com.yuedong.points.domain.vo.BoardVO;
import com.yuedong.points.domain.vo.SeasonVO;
import com.yuedong.points.domain.vo.UserPointsSumVO;
import com.yuedong.points.mapper.PointsRecordMapper;
import com.yuedong.points.support.RedisLock;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ZSetOperations;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import java.time.Duration;

/**
 * 赛季总榜服务，榜单实时数据存放在 Redis ZSet（member=userId，score=赛季累计积分）。
 *
 * <p>关键约束：
 * <ul>
 *   <li>ZSet 是排行榜唯一实时数据源，用户昵称/头像需额外调用 yuedong-user 内部接口补齐，
 *       该调用失败时降级为「用户{id}」占位，不影响榜单主体返回；</li>
 *   <li>ZSet 可能因 Redis 重启/淘汰丢数据，故有每日 03:00 的流水重建任务，重建全程加分布式锁避免多实例重复执行；</li>
 *   <li>榜单分值必须能由 {@code sport_points_record} 全量求和复原，因此任何榜单增量都应紧跟在流水落库之后。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class BoardService {

    private final StringRedisTemplate redisTemplate;
    private final SeasonService seasonService;
    private final UserClient userClient;
    private final PointsRecordMapper pointsRecordMapper;
    private final RedisLock redisLock;

    // 重建锁：key 固定，TTL 只承担「进程崩溃后自动解锁」，不代表任务执行上限。
    private static final String REBUILD_LOCK_KEY = RedisKeys.PREFIX + "lock:board:rebuild";
    private static final Duration REBUILD_LOCK_TTL = Duration.ofMinutes(5);

    // 调用用户服务内部接口所需的共享 token，由 yuedong.internal.token 注入，与 user 服务校验值一致。
    @Value("${yuedong.internal.token:}")
    private String internalToken;

    /**
     * 分页查询赛季总榜，并附带当前登录用户的排名与积分。
     *
     * @param query 赛季 id（为空取当前赛季）与分页参数
     * @return 榜单页数据；未登录时 myRank/myPoints 保持 0
     */
    public BoardVO query(BoardQuery query) {
        Season season = seasonService.getSeason(query.getSeasonId());
        String key = RedisKeys.BOARD_TOTAL + season.getId();
        int pageNo = query.pageNo();
        int pageSize = query.pageSize();
        long offset = (long) (pageNo - 1) * pageSize;

        // ZCARD 取总人数，页数在应用层向上取整，避免依赖额外计数 key。
        Long total = redisTemplate.opsForZSet().zCard(key);
        total = total == null ? 0 : total;
        long pages = total == 0 ? 0 : (total + pageSize - 1) / pageSize;

        // 倒序区间查询：score 高者在前，索引闭区间为 [offset, offset+pageSize-1]。
        Set<ZSetOperations.TypedTuple<String>> tuples =
                redisTemplate.opsForZSet().reverseRangeWithScores(key, offset, offset + pageSize - 1);
        List<BoardItemVO> list = new ArrayList<>();
        if (tuples != null && !tuples.isEmpty()) {
            List<Long> userIds = tuples.stream()
                    .map(t -> t.getValue() == null ? null : Long.valueOf(t.getValue()))
                    .filter(id -> id != null)
                    .toList();
            Map<Long, UserBriefDTO> userMap = new HashMap<>();
            try {
                // 批量补用户信息属于展示增强，失败只降级不阻断榜单。
                List<UserBriefDTO> users = userClient.listByIds(userIds, internalToken);
                if (users != null) {
                    userMap = users.stream().collect(Collectors.toMap(UserBriefDTO::getId, u -> u));
                }
            } catch (Exception e) {
                log.warn("查询榜单用户信息失败，忽略昵称", e);
            }
            // 名次由分页偏移推导，不依赖 ZSet 自带排名，避免与并发写入产生不一致。
            int rank = (int) offset + 1;
            for (ZSetOperations.TypedTuple<String> tuple : tuples) {
                if (tuple.getValue() == null) {
                    continue;
                }
                Long userId = Long.valueOf(tuple.getValue());
                BoardItemVO item = new BoardItemVO();
                item.setRank(rank++);
                item.setUserId(userId);
                item.setPoints(tuple.getScore() == null ? 0 : tuple.getScore().intValue());
                UserBriefDTO user = userMap.get(userId);
                item.setNickname(user == null ? "用户" + userId : user.getNickname());
                item.setAvatar(user == null ? null : user.getAvatar());
                list.add(item);
            }
        }

        BoardVO vo = new BoardVO();
        vo.setSeasonId(season.getId());
        vo.setSeasonName(season.getName());
        vo.setTotal(total);
        vo.setPages(pages);
        vo.setList(list);
        Long userId = UserContext.getUserId();
        if (userId != null) {
            // REVRANK 返回从 0 开始的名次，对外 +1；不在榜上时为 null，统一视为 0（未上榜）。
            Long rank = redisTemplate.opsForZSet().reverseRank(key, userId.toString());
            Double score = redisTemplate.opsForZSet().score(key, userId.toString());
            vo.setMyRank(rank == null ? 0 : rank.intValue() + 1);
            vo.setMyPoints(score == null ? 0 : score.intValue());
        }
        return vo;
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
        String key = RedisKeys.BOARD_TOTAL + season.getId();
        Long rank = redisTemplate.opsForZSet().reverseRank(key, userId.toString());
        Double score = redisTemplate.opsForZSet().score(key, userId.toString());
        BoardVO vo = new BoardVO();
        vo.setSeasonId(season.getId());
        vo.setSeasonName(season.getName());
        vo.setMyRank(rank == null ? 0 : rank.intValue() + 1);
        vo.setMyPoints(score == null ? 0 : score.intValue());
        return vo;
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

    /**
     * 累加（或扣减）用户在赛季榜上的积分，必须在积分流水落库后调用。
     *
     * @param points 正数加分、负数扣回；为 0 或赛季为空时跳过
     */
    public void increment(Long userId, int points, Integer seasonId) {
        if (seasonId == null || points == 0) {
            return;
        }
        String key = RedisKeys.BOARD_TOTAL + seasonId;
        redisTemplate.opsForZSet().incrementScore(key, userId.toString(), points);
    }

    /**
     * 每天凌晨从积分流水重建当前赛季榜单，防止 Redis 丢数据。
     */
    @Scheduled(cron = "0 0 3 * * ?")
    public void rebuildCurrentSeason() {
        // 锁只用于跨实例互斥：正常耗时不足 1 秒，5 分钟是进程崩溃后自动解锁的兜底。
        boolean executed = redisLock.runIfLocked(REBUILD_LOCK_KEY, REBUILD_LOCK_TTL, this::doRebuildCurrentSeason);
        if (!executed) {
            log.info("榜单重建任务已被其他实例执行，跳过");
        }
    }

    /**
     * 重建实现：由数据库聚合出每位用户的赛季净积分，批量写入临时 key，再整体替换正式榜单 key。
     *
     * <p>相比「把全部流水读进 JVM 再求和」：
     * <ul>
     *   <li>聚合下推到 SQL（{@code GROUP BY user_id}），内存只承载每人一行的结果，不随流水条数膨胀；</li>
     *   <li>写入用一次批量 {@code ZADD}，不再按用户逐个往返，重建耗时从秒级降到百毫秒级。</li>
     * </ul>
     *
     * <p>已知窗口：删除正式 key 到 rename 之间的增量会丢失，由次日重建修正。
     */
    private void doRebuildCurrentSeason() {
        Season season = seasonService.currentSeason();
        String key = RedisKeys.BOARD_TOTAL + season.getId();
        List<UserPointsSumVO> sums = pointsRecordMapper.sumPointsBySeason(season.getId());
        // 临时 key 与正式 key 分开，避免重建期间读到半成品榜单。
        String tempKey = key + ":rebuild";
        redisTemplate.delete(tempKey);
        Set<ZSetOperations.TypedTuple<String>> tuples = sums.stream()
                .filter(sum -> sum.getUserId() != null && sum.getTotal() != null)
                .map(sum -> ZSetOperations.TypedTuple.of(sum.getUserId().toString(), sum.getTotal().doubleValue()))
                .collect(Collectors.toSet());
        if (!tuples.isEmpty()) {
            // 批量 ZADD：一条命令写完整个赛季，避免逐用户往返
            redisTemplate.opsForZSet().add(tempKey, tuples);
        }
        redisTemplate.delete(key);
        if (!tuples.isEmpty()) {
            redisTemplate.rename(tempKey, key);
        }
        log.info("赛季榜单重建完成，seasonId={}, users={}", season.getId(), tuples.size());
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
