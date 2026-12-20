/*
 * 赛季榜单归档服务。
 * 职责：赛季结束后把榜单前 N 名固化到 sport_board，并关闭该赛季。
 * 所属层：service（含定时任务）。
 * 被谁调用：Spring 调度器（每日 03:40 扫描已到期的赛季）、SeasonService#closeSeason（管理端手动关闭）。
 * 依赖：sport_points_record（聚合排名）、sport_board（写入归档）、sport_season（状态流转）、RedisLock。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.domain.entity.SportBoard;
import com.yuedong.points.domain.vo.UserPointsSumVO;
import com.yuedong.points.mapper.SeasonMapper;
import com.yuedong.points.mapper.SportBoardMapper;
import com.yuedong.points.mapper.UserSeasonPointsMapper;
import com.yuedong.points.support.RedisLock;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Duration;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

/**
 * 赛季榜单归档：只固化前 {@value #ARCHIVE_TOP_N} 名。
 *
 * <p>为什么不全量归档：全量排名可由流水随时重算（{@code SUM(points) GROUP BY user_id}），
 * 归档的价值是「查得快 + 不怕 Redis 丢」，而用户真正会看的只有头部这一段；
 * 全量写库反而会把每个赛季的用户数×行数压到数据库上。
 *
 * <p>为什么要排序规则写死：同分时若依赖 Redis 的 ZSet 顺序（member 字典序），
 * 同一赛季两次归档可能选出不同的人；这里固定「积分倒序、同分按 userId 升序」，结果可复现。
 *
 * <p>为什么不直接从 ZSet 导出：ZSet 可能已丢失或与账本不一致；以流水聚合为准，
 * 归档结果天然与账本对得上。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class BoardArchiveService extends ServiceImpl<SportBoardMapper, SportBoard> {

    /** 归档名次上限：只存前 100 名。 */
    private static final int ARCHIVE_TOP_N = 100;

    private static final String ARCHIVE_LOCK_KEY = RedisKeys.PREFIX + "lock:board:archive";
    private static final Duration ARCHIVE_LOCK_TTL = Duration.ofMinutes(10);

    private final UserSeasonPointsMapper userSeasonPointsMapper;
    private final SeasonMapper seasonMapper;
    private final RedisLock redisLock;
    private final TransactionTemplate transactionTemplate;
    private final StringRedisTemplate redisTemplate;

    /**
     * 每日 03:40 归档已结束的赛季（排在重建 03:00、对账 03:20 之后）。
     *
     * <p>判断条件是「状态仍为进行中、且结束日期已过」，因此月末结束的赛季会在次月 1 号凌晨被归档；
     * 若某天执行失败，第二天仍会重新扫到，等价于自动重试。
     */
    @Scheduled(cron = "0 40 3 * * ?")
    public void archiveEndedSeasons() {
        boolean executed = redisLock.runIfLocked(ARCHIVE_LOCK_KEY, ARCHIVE_LOCK_TTL, this::doArchiveEndedSeasons);
        if (!executed) {
            log.info("赛季归档任务已被其他实例执行，跳过");
        }
    }

    /**
     * 扫描并归档：逐个赛季独立处理，单个失败不影响其它赛季。
     */
    private void doArchiveEndedSeasons() {
        List<Season> ended = seasonMapper.selectList(new LambdaQueryWrapper<Season>()
                .eq(Season::getStatus, 1)
                .lt(Season::getEndDate, LocalDate.now()));
        if (ended.isEmpty()) {
            log.info("赛季归档任务：没有需要归档的赛季");
            return;
        }
        for (Season season : ended) {
            try {
                int archived = archiveAndClose(season);
                log.info("赛季归档完成，seasonId={}, name={}, 归档人数={}", season.getId(), season.getName(), archived);
            } catch (Exception e) {
                log.error("赛季归档失败，seasonId={}", season.getId(), e);
            }
        }
    }

    /**
     * 归档一个赛季并把它置为已结束（同一事务）。
     *
     * <p>用 {@link TransactionTemplate} 而不是 {@code @Transactional}：本方法会被同类内部的定时任务调用，
     * 自调用不会经过 Spring 代理，注解不会生效。
     *
     * @param season 待归档赛季
     * @return 实际归档的人数
     */
    public int archiveAndClose(Season season) {
        Integer result = transactionTemplate.execute(status -> {
            int count = archiveRows(season);
            seasonMapper.update(null, new LambdaUpdateWrapper<Season>()
                    .set(Season::getStatus, 2)
                    .eq(Season::getId, season.getId()));
            return count;
        });
        // 归档事务提交后删除老赛季 Redis ZSet，后续查询统一走 sport_board 归档表
        evictArchivedBoardAfterCommit(season.getId());
        return result == null ? 0 : result;
    }

    /**
     * 事务提交后清理已结束赛季的 Redis 榜单缓存；无外层事务时立即清理。
     */
    private void evictArchivedBoardAfterCommit(Integer seasonId) {
        if (seasonId == null) {
            return;
        }
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    deleteBoardKeysQuietly(seasonId);
                }
            });
            return;
        }
        deleteBoardKeysQuietly(seasonId);
    }

    private void deleteBoardKeysQuietly(Integer seasonId) {
        String key = RedisKeys.BOARD_TOTAL + seasonId;
        try {
            redisTemplate.delete(List.of(key, key + ":rebuild"));
        } catch (Exception e) {
            log.warn("清理已归档赛季 Redis 榜单失败，不影响归档结果，seasonId={}", seasonId, e);
        }
    }

    /**
     * 写入归档行：先删该赛季旧数据再批量插入，重复执行不会叠加。
     *
     * @return 写入行数
     */
    private int archiveRows(Season season) {
        remove(new LambdaQueryWrapper<SportBoard>().eq(SportBoard::getSeasonId, season.getId()));
        List<UserPointsSumVO> top = userSeasonPointsMapper.topUsersBySeason(season.getId(), ARCHIVE_TOP_N);
        if (top.isEmpty()) {
            return 0;
        }
        List<SportBoard> rows = new ArrayList<>(top.size());
        for (int i = 0; i < top.size(); i++) {
            UserPointsSumVO sum = top.get(i);
            SportBoard row = new SportBoard();
            row.setSeasonId(season.getId());
            row.setUserId(sum.getUserId());
            row.setPoints(sum.getTotal());
            // 名次从 1 开始，顺序即 SQL 的「积分倒序、同分按 userId 升序」
            row.setRankNo(i + 1);
            rows.add(row);
        }
        saveBatch(rows);
        return rows.size();
    }
}
