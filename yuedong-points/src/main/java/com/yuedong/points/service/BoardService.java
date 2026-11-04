package com.yuedong.points.service;

import com.yuedong.api.client.UserClient;
import com.yuedong.api.dto.UserBriefDTO;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.dto.BoardQuery;
import com.yuedong.points.domain.entity.PointsRecord;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.domain.vo.BoardItemVO;
import com.yuedong.points.domain.vo.BoardVO;
import com.yuedong.points.domain.vo.SeasonVO;
import com.yuedong.points.mapper.PointsRecordMapper;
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

@Slf4j
@Service
@RequiredArgsConstructor
public class BoardService {

    private final StringRedisTemplate redisTemplate;
    private final SeasonService seasonService;
    private final UserClient userClient;
    private final PointsRecordMapper pointsRecordMapper;

    @Value("${yuedong.internal.token:}")
    private String internalToken;

    public BoardVO query(BoardQuery query) {
        Season season = seasonService.getSeason(query.getSeasonId());
        String key = RedisKeys.BOARD_TOTAL + season.getId();
        int pageNo = query.pageNo();
        int pageSize = query.pageSize();
        long offset = (long) (pageNo - 1) * pageSize;

        Long total = redisTemplate.opsForZSet().zCard(key);
        total = total == null ? 0 : total;
        long pages = total == 0 ? 0 : (total + pageSize - 1) / pageSize;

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
                List<UserBriefDTO> users = userClient.listByIds(userIds, internalToken);
                if (users != null) {
                    userMap = users.stream().collect(Collectors.toMap(UserBriefDTO::getId, u -> u));
                }
            } catch (Exception e) {
                log.warn("查询榜单用户信息失败，忽略昵称", e);
            }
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
            Long rank = redisTemplate.opsForZSet().reverseRank(key, userId.toString());
            Double score = redisTemplate.opsForZSet().score(key, userId.toString());
            vo.setMyRank(rank == null ? 0 : rank.intValue() + 1);
            vo.setMyPoints(score == null ? 0 : score.intValue());
        }
        return vo;
    }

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
        String lockKey = RedisKeys.PREFIX + "lock:board:rebuild";
        Boolean locked = redisTemplate.opsForValue()
                .setIfAbsent(lockKey, "1", Duration.ofMinutes(5));
        if (!Boolean.TRUE.equals(locked)) {
            log.info("榜单重建任务已被其他实例执行，跳过");
            return;
        }
        try {
            doRebuildCurrentSeason();
        } finally {
            redisTemplate.delete(lockKey);
        }
    }

    private void doRebuildCurrentSeason() {
        Season season = seasonService.currentSeason();
        String key = RedisKeys.BOARD_TOTAL + season.getId();
        List<PointsRecord> records = pointsRecordMapper.selectList(
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<PointsRecord>()
                        .eq(PointsRecord::getSeasonId, season.getId()));
        Map<Long, Integer> sumMap = records.stream()
                .collect(Collectors.groupingBy(PointsRecord::getUserId,
                        Collectors.summingInt(p -> p.getPoints() == null ? 0 : p.getPoints())));
        String tempKey = key + ":rebuild";
        redisTemplate.delete(tempKey);
        sumMap.forEach((userId, points) -> {
            if (points != 0) {
                redisTemplate.opsForZSet().add(tempKey, userId.toString(), points);
            }
        });
        redisTemplate.delete(key);
        if (!sumMap.isEmpty()) {
            redisTemplate.rename(tempKey, key);
        }
        log.info("赛季榜单重建完成，seasonId={}, users={}", season.getId(), sumMap.size());
    }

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
