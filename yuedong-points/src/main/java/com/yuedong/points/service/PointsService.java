/*
 * 积分流水核心服务。
 * 职责：消费运动记录事件生成积分流水（加分/扣回）、维护 Redis 运动日积分上限、为签到发放积分、提供今日汇总与流水分页查询。
 * 所属层：service。
 * 被谁调用：PointsMqListener（运动事件）、SignService#sign（签到积分）、PointsController（查询接口）。
 * 依赖：sport_points_record 表、Redis（日计数 + Lua 原子扣减）、SeasonService（当前赛季）、BoardService（赛季榜增量）。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.yuedong.api.dto.SportRecordCreatedEvent;
import com.yuedong.api.dto.SportRecordInvalidatedEvent;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.dto.PointsPageQuery;
import com.yuedong.points.domain.entity.PointsRecord;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.domain.vo.PointsRecordVO;
import com.yuedong.points.domain.vo.PointsTodayVO;
import com.yuedong.points.domain.vo.PointsTypeStatVO;
import com.yuedong.points.domain.vo.PointsTypeSumVO;
import com.yuedong.points.domain.vo.SportRecordPointsVO;
import com.yuedong.points.mapper.PointsRecordMapper;
import com.yuedong.points.mapper.UserSeasonPointsMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.time.Duration;
import java.time.LocalDate;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * 积分账本服务：所有积分变动都以「流水」形式落库，Redis 只作为运动日上限计数与榜单的加速结构。
 *
 * <p>积分来源：签到（SignService 直接调用）与运动（消费 MQ 事件）；购物不返积分。
 *
 * <p>关键约束：
 * <ul>
 *   <li>幂等：{@code biz_key} 形如 {@code sport:{recordId}} / {@code sign:{date}} / {@code adjust:{recordId}}，
 *       由唯一索引 {@code uk_user_biz(user_id, biz_key)} 保证同一业务事件只记一次；</li>
 *   <li>日上限：判定与累加在 {@code add_points.lua} 中原子完成，避免并发下超额发放；</li>
 *   <li>事务边界：Redis 与 MySQL 不在同一事务内，Redis 写入不会随 {@code @Transactional} 回滚，
 *       故仅在流水成功落库后才更新榜单，Redis 计数则以「宁可少发、不可多发」为准。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class PointsService extends ServiceImpl<PointsRecordMapper, PointsRecord> {

    /** 积分计算单位：每满 10 分钟计一次分。 */
    private static final int SECONDS_PER_UNIT = 600;

    /** Lua 约定：当日计数 key 不存在时返回该哨兵值，表示需要先用数据库回填再重试。 */
    private static final long DAILY_KEY_MISSING = -1L;

    // Lua 脚本负责「读当前值 -> 按上限裁剪 -> 累加并续期」，在 Redis 单线程内原子执行，防止并发超额。
    private static final RedisScript<Long> ADD_POINTS_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/add_points.lua"), Long.class);

    private final StringRedisTemplate redisTemplate;
    private final SeasonService seasonService;
    private final BoardService boardService;
    private final UserSeasonPointsMapper userSeasonPointsMapper;

    // 每满 10 分钟获得的运动积分，来自 yuedong.points.sport.points-per-10min，默认 1。
    @Value("${yuedong.points.sport.points-per-10min:1}")
    private int pointsPer10Min;

    // 单用户每日运动积分上限，来自 yuedong.points.sport.daily-cap，默认 100。
    @Value("${yuedong.points.sport.daily-cap:100}")
    private int sportDailyCap;

    /**
     * 处理运动记录创建事件：按时长计算积分，按日上限裁剪后写流水、更新赛季汇总表并增量刷新榜单。
     *
     * <p>流程：计算积分 -> Lua 原子扣减日上限 -> 直接 INSERT 流水（由唯一索引 {@code uk_user_biz} 兜底幂等，
     * 省去常规路径的前置 SELECT） -> 同事务增量维护 {@code user_season_points} -> 提交后增量刷榜。
     * 时长不足 10 分钟时积分为 0，直接忽略。
     */
    @Transactional
    public void handleCreated(SportRecordCreatedEvent event) {
        if (event.getUserId() == null || event.getRecordId() == null) {
            return;
        }
        int duration = event.getDurationSec() == null ? 0 : event.getDurationSec();
        // 每满 10 分钟计 1 次，不足部分舍去
        int rawPoints = (duration / SECONDS_PER_UNIT) * pointsPer10Min;
        if (rawPoints <= 0) {
            return;
        }
        String bizKey = "sport:" + event.getRecordId();
        // bizDate 取提交日而非消费日，保证补投/延迟消息仍计入正确日期。
        LocalDate bizDate = event.getBizDate() == null ? LocalDate.now() : event.getBizDate();
        Season season = seasonService.forDate(bizDate);
        String totalKey = RedisKeys.DAILY_TOTAL + bizDate + ":" + event.getUserId();
        // 单次 Lua 完成「存在性检查 + recordId 幂等占位 + 上限裁剪」，key 缺失时由 evalDailyCap 内部回填并重试。
        int realPoints = evalDailyCap(totalKey, rawPoints, event.getUserId(), event.getRecordId(), bizDate);
        if (realPoints <= 0) {
            log.info("运动积分日上限已满，userId={}, recordId={}", event.getUserId(), event.getRecordId());
            return;
        }

        PointsRecord record = new PointsRecord();
        record.setUserId(event.getUserId());
        record.setSportRecordId(event.getRecordId());
        record.setUserSportId(event.getUserSportId());
        record.setBizKey(bizKey);
        record.setPointsType(1);
        record.setPoints(realPoints);
        record.setSeasonId(season.getId());
        record.setBizDate(bizDate);
        try {
            save(record);
        } catch (DuplicateKeyException e) {
            // 仅在重复投递或先行失效墓碑撞上 uk_user_biz 时才回查：常规路径零前置 SELECT。
            PointsRecord winner = lambdaQuery()
                    .eq(PointsRecord::getUserId, event.getUserId())
                    .eq(PointsRecord::getBizKey, bizKey)
                    .one();
            if (winner != null && Integer.valueOf(4).equals(winner.getPointsType())) {
                releaseDailyCapQuietly(event.getUserId(), event.getRecordId(), bizDate);
                log.info("运动记录已先行失效，忽略迟到的计分事件：userId={}, recordId={}",
                        event.getUserId(), event.getRecordId());
            } else if (lambdaQuery().eq(PointsRecord::getUserId, event.getUserId())
                    .eq(PointsRecord::getBizKey, "adjust:" + event.getRecordId()).count() > 0) {
                // 已入账且已冲正：冲正时额度占位已释放，本次重投在 Lua 中重新占用了额度，需归还
                releaseDailyCapQuietly(event.getUserId(), event.getRecordId(), bizDate);
            } else if (winner != null && !Integer.valueOf(rawPoints).equals(winner.getPoints())) {
                log.warn("幂等命中但分数不一致：userId={}, bizKey={}, 已入账={} 分, 当前规则算出={} 分"
                                + "（前者小于后者可能是当初被日上限裁剪，属正常）",
                        event.getUserId(), bizKey, winner.getPoints(), rawPoints);
            }
            return;
        }
        // 同事务增量维护赛季积分汇总表，保证汇总表与账本强一致。
        userSeasonPointsMapper.addPoints(season.getId(), event.getUserId(), realPoints);
        // 事务提交后无锁 ZINCRBY 增量更新实时榜单，失败时自动落 board_refresh 兜底。
        boardService.increment(event.getUserId(), realPoints, season.getId());
    }

    /**
     * 处理运动记录失效事件：按原流水反向生成一条负数调整流水、回退赛季榜分值，并在事务提交后释放 Redis 当日积分额度。
     *
     * <p>乱序与并发防护：创建与失效分属两个队列，若失效事件先于创建事件到达，先以 {@code sport:{recordId}}
     * 写入 0 分墓碑占位，使迟到的创建事件直接幂等跳过；若与创建事件同时撞上 {@code uk_user_biz}，抛出异常触发 MQ
     * 在新事务中重试，即可读到已提交的原流水并完成冲正。</p>
     */
    @Transactional
    public void handleInvalidated(SportRecordInvalidatedEvent event) {
        if (event.getUserId() == null || event.getRecordId() == null) {
            return;
        }
        String adjustKey = "adjust:" + event.getRecordId();
        if (lambdaQuery().eq(PointsRecord::getUserId, event.getUserId())
                .eq(PointsRecord::getBizKey, adjustKey).count() > 0) {
            return;
        }
        String bizKey = "sport:" + event.getRecordId();
        PointsRecord original = lambdaQuery()
                .eq(PointsRecord::getUserId, event.getUserId())
                .eq(PointsRecord::getBizKey, bizKey)
                .one();
        if (original == null) {
            LocalDate bizDate = event.getBizDate() == null ? LocalDate.now() : event.getBizDate();
            Season season = seasonService.forDate(bizDate);
            PointsRecord tombstone = new PointsRecord();
            tombstone.setUserId(event.getUserId());
            tombstone.setSportRecordId(event.getRecordId());
            tombstone.setBizKey(bizKey);
            tombstone.setPointsType(4);
            tombstone.setPoints(0);
            tombstone.setSeasonId(season == null ? null : season.getId());
            tombstone.setBizDate(bizDate);
            try {
                save(tombstone);
                log.info("运动失效事件早于创建事件到达，已写入墓碑拦截后续加分：userId={}, recordId={}",
                        event.getUserId(), event.getRecordId());
                return;
            } catch (DuplicateKeyException e) {
                throw new IllegalStateException("运动计分流水并发入账中，稍后重试冲正：recordId=" + event.getRecordId(), e);
            }
        }
        if (original.getPoints() == null || original.getPoints() <= 0) {
            return;
        }
        PointsRecord adjust = new PointsRecord();
        adjust.setUserId(original.getUserId());
        adjust.setSportRecordId(original.getSportRecordId());
        adjust.setUserSportId(original.getUserSportId());
        adjust.setBizKey(adjustKey);
        adjust.setPointsType(4);
        adjust.setPoints(-original.getPoints());
        adjust.setSeasonId(original.getSeasonId());
        // 沿用原流水的业务日期，使「今日积分」按发生日汇总时正负相抵。
        adjust.setBizDate(original.getBizDate());
        try {
            save(adjust);
        } catch (DuplicateKeyException e) {
            return;
        }
        if (original.getSeasonId() != null) {
            userSeasonPointsMapper.addPoints(original.getSeasonId(), original.getUserId(), -original.getPoints());
        }
        boardService.increment(original.getUserId(), -original.getPoints(), original.getSeasonId());
        releaseDailyCapAfterCommit(original.getUserId(), original.getSportRecordId(), original.getBizDate());
    }

    /**
     * 发放签到积分（每日签到 + 连续签到奖励合并为一笔流水）。
     *
     * <p>由 SignService 在签到事务内调用；业务键 {@code sign:{date}} 保证同一天只发一次。
     * 返回实际发放积分（已发放过则返回 0）。
     */
    @Transactional
    public int addSignPoints(Long userId, int points, String bizKey, LocalDate bizDate) {
        Season season = seasonService.forDate(bizDate);
        PointsRecord record = new PointsRecord();
        record.setUserId(userId);
        record.setBizKey(bizKey);
        record.setPointsType(2);
        record.setPoints(points);
        record.setSeasonId(season.getId());
        record.setBizDate(bizDate);
        try {
            save(record);
        } catch (DuplicateKeyException e) {
            return 0;
        }
        userSeasonPointsMapper.addPoints(season.getId(), userId, points);
        boardService.increment(userId, points, season.getId());
        return points;
    }

    /**
     * 查询用户当日积分汇总：按类型（运动/签到/调整）分组，并给出运动日上限用作前端进度展示。
     *
     * <p>直接按 {@code biz_date} 汇总流水（含负数调整），不读 Redis 计数，保证展示值与账本一致。
     */
    public PointsTodayVO queryToday(Long userId) {
        LocalDate today = LocalDate.now();
        // 聚合下推到 SQL：每种类型只返回一行（最多 3 行），不再把当天流水整行读进 JVM。
        Map<Integer, Integer> sum = baseMapper.sumPointsByType(userId, today).stream()
                .filter(item -> item.getPointsType() != null && item.getTotal() != null)
                .collect(Collectors.toMap(PointsTypeSumVO::getPointsType, PointsTypeSumVO::getTotal));
        List<PointsTypeStatVO> items = List.of(
                new PointsTypeStatVO(1, "运动积分", sum.getOrDefault(1, 0), sportDailyCap),
                new PointsTypeStatVO(2, "签到", sum.getOrDefault(2, 0), 0),
                new PointsTypeStatVO(4, "调整", sum.getOrDefault(4, 0), 0));
        int total = sum.values().stream().mapToInt(Integer::intValue).sum();
        return new PointsTodayVO(total, items);
    }

    /**
     * 按运动记录 id 批量查询实际入账积分，供前端精确展示“哪一次运动得了多少分”。
     *
     * <p>只取 {@code points_type = 1} 的运动加分流水；查不到代表该记录尚未入账（MQ 未消费）
     * 或结算为 0 分（时长不足 / 触达每日上限），由前端结合时长与当日额度推断。
     *
     * @param recordIds 当前页运动记录 id，最多处理 200 条
     */
    public List<SportRecordPointsVO> querySportPoints(Long userId, List<Long> recordIds) {
        if (recordIds == null || recordIds.isEmpty()) {
            return List.of();
        }
        List<Long> ids = recordIds.stream().limit(200).toList();
        List<PointsRecord> records = lambdaQuery()
                .eq(PointsRecord::getUserId, userId)
                .eq(PointsRecord::getPointsType, 1)
                .in(PointsRecord::getSportRecordId, ids)
                .list();
        return records.stream()
                .map(r -> new SportRecordPointsVO(r.getSportRecordId(), r.getPoints()))
                .toList();
    }

    /**
     * 分页查询当前用户的积分流水，按创建时间倒序。
     *
     * @param query 分页与类型过滤条件，{@code type} 为空表示不限类型
     */
    public PageDTO<PointsRecordVO> queryPage(Long userId, PointsPageQuery query) {
        Page<PointsRecord> page = new Page<>(query.pageNo(), query.pageSize());
        lambdaQuery()
                .eq(PointsRecord::getUserId, userId)
                .eq(query.getType() != null, PointsRecord::getPointsType, query.getType())
                .orderByDesc(PointsRecord::getCreateTime)
                .page(page);
        List<PointsRecordVO> list = page.getRecords().stream().map(this::toVO).toList();
        return PageDTO.of(page.getTotal(), page.getPages(), list);
    }

    /**
     * 申请当日运动积分额度：一次 Lua 调用完成「存在性检查 + recordId 幂等占位 + 上限裁剪」。
     *
     * <p>key 缺失时脚本返回 {@link #DAILY_KEY_MISSING} 且不扣额度，此时用数据库流水回填后重试一次：
     * 常规路径只有一次 Redis 往返，仅每天首条消息（或实例切换后）才多一次。
     *
     * @return 实际发放积分；0 表示额度已满或无需计分，调用方应放弃本条消息
     */
    private int evalDailyCap(String key, int rawPoints, Long userId, Long recordId, LocalDate bizDate) {
        Long actual = executeAddPoints(key, rawPoints, recordId);
        if (actual != null && actual == DAILY_KEY_MISSING) {
            ensureDailyCounter(key, userId, bizDate);
            actual = executeAddPoints(key, rawPoints, recordId);
            if (actual != null && actual == DAILY_KEY_MISSING) {
                // 回填后仍缺失说明 key 被外部删除，按 0 分处理（宁可少发，不可多发）
                throw new IllegalStateException("日积分计数回填失败，等待重试");
            }
        }
        if (actual == null) throw new IllegalStateException("日积分计数无结果，等待重试");
        return actual.intValue();
    }

    /**
     * 执行加积分脚本，原样返回脚本结果（含 -1 哨兵值）。
     */
    private Long executeAddPoints(String key, int rawPoints, Long recordId) {
        return redisTemplate.execute(ADD_POINTS_SCRIPT,
                List.of(key),
                String.valueOf(rawPoints),
                String.valueOf(sportDailyCap),
                String.valueOf(recordId));
    }

    /**
     * 用当日已落库的运动积分及冲正调整流水回填计数 Hash（已删除冲正的记录正负相抵不占用日上限额度）。
     */
    private void ensureDailyCounter(String key, Long userId, LocalDate date) {
        List<PointsRecord> records = lambdaQuery()
                .eq(PointsRecord::getUserId, userId)
                .eq(PointsRecord::getBizDate, date)
                .in(PointsRecord::getPointsType, List.of(1, 4))
                .list();
        Map<String, Integer> netByField = new HashMap<>();
        for (PointsRecord record : records) {
            if (record.getPoints() == null || record.getPoints() == 0) {
                continue;
            }
            String field = record.getSportRecordId() != null
                    ? String.valueOf(record.getSportRecordId())
                    : "legacy:" + record.getId();
            netByField.merge(field, record.getPoints(), Integer::sum);
        }
        Map<String, String> entries = new HashMap<>();
        netByField.forEach((field, net) -> {
            if (net != null && net > 0) {
                entries.put(field, String.valueOf(net));
            }
        });
        if (entries.isEmpty()) {
            entries.put("_init", "0");
        }
        redisTemplate.opsForHash().putAll(key, entries);
        redisTemplate.expire(key, Duration.ofDays(2));
    }

    /**
     * 冲正事务提交后从 Redis 当日上限 Hash 移除对应运动记录占位，使误删重提可正常重新计分。
     */
    private void releaseDailyCapAfterCommit(Long userId, Long recordId, LocalDate bizDate) {
        if (userId == null || recordId == null || bizDate == null) {
            return;
        }
        Runnable action = () -> releaseDailyCapQuietly(userId, recordId, bizDate);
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

    private void releaseDailyCapQuietly(Long userId, Long recordId, LocalDate bizDate) {
        String totalKey = RedisKeys.DAILY_TOTAL + bizDate + ":" + userId;
        try {
            if (Boolean.TRUE.equals(redisTemplate.hasKey(totalKey))) {
                // 先写入 _init=0 哨兵再删 field，避免删空最后一个字段导致整键消失触发下次无谓回填
                redisTemplate.opsForHash().putIfAbsent(totalKey, "_init", "0");
                redisTemplate.opsForHash().delete(totalKey, String.valueOf(recordId));
            }
        } catch (Exception e) {
            log.warn("释放当日运动积分上限缓存额度失败，userId={}, recordId={}", userId, recordId, e);
        }
    }

    /**
     * 流水实体转展示 VO，补全类型中文名，屏蔽内部字段（业务键、赛季、运动记录 id）。
     */
    private PointsRecordVO toVO(PointsRecord record) {
        PointsRecordVO vo = new PointsRecordVO();
        vo.setId(record.getId());
        vo.setPointsType(record.getPointsType());
        vo.setPointsTypeName(typeName(record.getPointsType()));
        vo.setSportRecordId(record.getSportRecordId());
        vo.setUserSportId(record.getUserSportId());
        vo.setPoints(record.getPoints());
        vo.setBizDate(record.getBizDate());
        vo.setCreateTime(record.getCreateTime());
        return vo;
    }

    /**
     * 积分类型码转中文名，未知类型统一显示「其他」。
     */
    private String typeName(Integer type) {
        if (type == null) {
            return "";
        }
        return switch (type) {
            case 1 -> "运动积分";
            case 2 -> "签到";
            case 3 -> "连续签到奖励";
            case 4 -> "调整";
            default -> "其他";
        };
    }
}
