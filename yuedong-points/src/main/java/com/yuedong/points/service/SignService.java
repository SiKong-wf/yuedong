/*
 * 每日签到服务。
 * 职责：基于 Redis BitMap 实现「一天一位」的签到标记与防重、计算连续签到天数与阶梯奖励、发放签到积分、按月回显签到日历。
 * 所属层：service。
 * 被谁调用：SignController（POST/GET /sign-records）。
 * 依赖：Redis BitMap（yuedong:sign:{userId}:{yyyyMM}）、sport_sign_record 表（审计 + 位图回填）、PointsService（发积分）。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.entity.SignRecord;
import com.yuedong.points.domain.vo.SignRecordVO;
import com.yuedong.points.domain.vo.SignResultVO;
import com.yuedong.points.mapper.SignRecordMapper;
import com.yuedong.points.util.SignBitUtils;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.connection.BitFieldSubCommands;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.Duration;
import java.time.LocalDate;
import java.time.YearMonth;
import java.time.format.DateTimeFormatter;
import java.util.List;

/**
 * 签到服务：Redis BitMap 为签到事实来源，MySQL 签到表用于审计与位图丢失后的回填。
 *
 * <p>关键约束：
 * <ul>
 *   <li>Bitmap 位序：当月第 n 天占第 n-1 位（从低位开始），因此「连续签到天数」即从低位起的连续 1 个数；</li>
 *   <li>防重：用 {@code SETBIT} 的返回值判断该位原先是否为 1，天然原子，无需额外锁；</li>
 *   <li>连续性按自然月计算：位图按月分 key，跨月后从 1 重新开始，奖励阶梯同口径；</li>
 *   <li>Redis 写入不受数据库事务控制：若后续积分/落库失败，当天位已被置位，用户当天无法再次签到（宁可少发，不可重复发）。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class SignService extends ServiceImpl<SignRecordMapper, SignRecord> {

    // 月份后缀格式，与 RedisKeys.SIGN 拼成 yuedong:sign:{userId}:{yyyyMM}，按月分 key 便于控制生命周期。
    private static final DateTimeFormatter MONTH_FORMATTER = DateTimeFormatter.ofPattern("yyyyMM");

    // 签到位图只服务当月签到与对账：保留 40 天（当月 + 跨月缓冲），不做长期归档。
    private static final Duration KEY_TTL = Duration.ofDays(RedisKeys.SIGN_TTL_DAYS);

    private final StringRedisTemplate redisTemplate;
    private final PointsService pointsService;

    /**
     * 执行当日签到：原子占位防重 -> 计算连续天数与奖励 -> 发积分 -> 落签到记录。
     *
     * @return 本次签到结果（连续天数、基础分、奖励分、合计）
     * @throws BizException 未登录或当天已签到（SIGN_DUPLICATE）
     */
    @Transactional
    public SignResultVO sign() {
        Long userId = requireUser();
        LocalDate now = LocalDate.now();
        String key = RedisKeys.SIGN + userId + ":" + now.format(MONTH_FORMATTER);
        int offset = now.getDayOfMonth() - 1;
        // SETBIT 返回该位旧值：true 表示今天已签过，用返回值做原子去重，避免先查后写的竞态。
        Boolean old = redisTemplate.opsForValue().setBit(key, offset, true);
        if (Boolean.TRUE.equals(old)) {
            throw new BizException(ErrorCode.SIGN_DUPLICATE, "今日已签到，请勿重复签到");
        }
        // 续期 40 天：位图只覆盖当月，按月分 key 且不设过期会随时间无限增长。
        redisTemplate.expire(key, KEY_TTL);

        int signDays = countSignDays(key, now.getDayOfMonth());
        int reward = reward(signDays);
        int signPoints = 1;
        int total = signPoints + reward;
        // 签到积分走统一账本，业务键 sign:{date} 保证当天只入账一次；此调用加入当前事务。
        pointsService.addSignPoints(userId, total, "sign:" + now, now);

        SignRecord record = new SignRecord();
        record.setUserId(userId);
        record.setSignDate(now);
        try {
            save(record);
        } catch (DuplicateKeyException ignored) {
            // Redis 已经拦住重复签到，这里只是数据库兜底
        }
        return new SignResultVO(signDays, signPoints, reward, total);
    }

    /**
     * 查询指定月份的签到日历。
     *
     * <p>已签到日期与连续天数都直接来自位图，不读签到表，避免两处数据源不一致；
     * 仅在位图缺失时用签到表回填一次。签到表只保留当月，因此历史月份不做回填（前端也只查当月）。
     *
     * @param month 月份字符串（如 2026-11），为空取当前月
     * @return 已签到日期列表与截至该月的连续签到天数
     */
    public SignRecordVO query(String month) {
        Long userId = requireUser();
        YearMonth yearMonth = StringUtils.hasText(month) ? YearMonth.parse(month) : YearMonth.now();
        String key = RedisKeys.SIGN + userId + ":" + yearMonth.format(MONTH_FORMATTER);
        int days = yearMonth.lengthOfMonth();
        // 位图可能因 Redis 重启或清空丢失，先按签到记录重建，保证日历不凭空消失。
        backfillIfMissing(key, userId, yearMonth);
        // BITFIELD GET unsigned(days)：一次性读出整月位图（最多 31 位），比逐日 GETBIT 少 30 次往返。
        int bits = readMonthBits(key, days);
        List<Integer> signedDays = SignBitUtils.signedDays(bits, days);
        // 连续天数同样从位图推导：今天未签时取截至最后一次签到的天数，与「本月签到 N 天」自洽。
        int continuous = SignBitUtils.continuousDaysEndingAtLastSign(bits);
        return new SignRecordVO(yearMonth.toString(), signedDays, continuous);
    }

    /**
     * 读取整月位图整数（第 0 位对应 1 号），无签到时返回 0。
     */
    private int readMonthBits(String key, int days) {
        List<Long> result = redisTemplate.opsForValue().bitField(
                key,
                BitFieldSubCommands.create()
                        .get(BitFieldSubCommands.BitFieldType.unsigned(days))
                        .valueAt(0));
        if (result == null || result.isEmpty() || result.get(0) == null) {
            return 0;
        }
        return result.get(0).intValue();
    }

    /**
     * 位图缺失时用签到记录重建，作为 Redis 丢数据后的兜底。
     *
     * <p>只在 key 不存在时触发，正常查询不查库；重建后同样设置过期时间，避免回填产生永久键。
     * 以「表」为准，因为表是落库成功后才写入的审计数据。
     */
    private void backfillIfMissing(String key, Long userId, YearMonth yearMonth) {
        if (Boolean.TRUE.equals(redisTemplate.hasKey(key))) {
            return;
        }
        List<SignRecord> records = lambdaQuery()
                .eq(SignRecord::getUserId, userId)
                .between(SignRecord::getSignDate, yearMonth.atDay(1), yearMonth.atEndOfMonth())
                .list();
        if (records.isEmpty()) {
            return;
        }
        for (SignRecord record : records) {
            redisTemplate.opsForValue().setBit(key, record.getSignDate().getDayOfMonth() - 1, true);
        }
        redisTemplate.expire(key, KEY_TTL);
        log.info("签到位图缺失，已按签到记录回填，userId={}, month={}, days={}",
                userId, yearMonth, records.size());
    }

    /**
     * 从 BitMap 统计连续签到天数（截至今天，从低位向前数连续 1）。
     *
     * @param len 需要读取的位数，传当天日号即可只读本月已过去的天数
     */
    private int countSignDays(String key, int len) {
        int num = readMonthBits(key, len);
        // 低位对应最近一天，因此直接数低位的连续 1。
        return SignBitUtils.continuousDays(num);
    }

    /**
     * 连续签到阶梯奖励：只命中「到达档位的那一天」，档位互斥、不叠加、不重复。
     *
     * <p>例：连续第 14 天当天发 20 分（不是 10 + 20），第 15 天起恢复每日 1 分；
     * 中途漏签则连续天数归 1，同一档位可在新的连续段重新获得。
     *
     * <p>用精确匹配而不是「满足即发」，正是为了避免 14 天时把 7 天档的 10 分一起发出去，
     * 也避免 8~13 天重复领取 7 天档奖励。
     */
    static int reward(int signDays) {
        return switch (signDays) {
            case 7 -> 10;
            case 14 -> 20;
            case 28 -> 40;
            default -> 0;
        };
    }

    /**
     * 从网关透传的用户上下文取当前用户。
     *
     * @throws BizException 未登录（UNAUTHORIZED）
     */
    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }
}
