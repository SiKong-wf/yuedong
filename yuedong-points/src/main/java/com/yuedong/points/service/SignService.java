/*
 * 每日签到服务。
 * 职责：基于 Redis BitMap 实现「一天一位」的签到标记与防重、计算连续签到天数与阶梯奖励、发放签到积分、按月回显签到日历。
 * 所属层：service。
 * 被谁调用：SignController（POST/GET /sign-records）。
 * 依赖：Redis BitMap（yuedong:sign:{userId}:{yyyyMM}）、sport_sign_record 表（落库审计）、PointsService（发积分）。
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
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.connection.BitFieldSubCommands;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.LocalDate;
import java.time.YearMonth;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.List;

/**
 * 签到服务：Redis BitMap 为签到事实来源，MySQL 签到表仅作落库审计。
 *
 * <p>关键约束：
 * <ul>
 *   <li>Bitmap 位序：当月第 n 天占第 n-1 位（从低位开始），因此「连续签到天数」即从低位起的连续 1 个数；</li>
 *   <li>防重：用 {@code SETBIT} 的返回值判断该位原先是否为 1，天然原子，无需额外锁；</li>
 *   <li>Redis 写入不受数据库事务控制：若后续积分/落库失败，当天位已被置位，用户当天无法再次签到（宁可少发，不可重复发）。</li>
 * </ul>
 */
@Service
@RequiredArgsConstructor
public class SignService extends ServiceImpl<SignRecordMapper, SignRecord> {

    // 月份后缀格式，与 RedisKeys.SIGN 拼成 yuedong:sign:{userId}:{yyyyMM}，按月分 key 便于自然过期。
    private static final DateTimeFormatter MONTH_FORMATTER = DateTimeFormatter.ofPattern("yyyyMM");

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

        int signDays = countSignDays(key, now.getDayOfMonth());
        int reward = reward(signDays);
        int signPoints = 1;
        int total = signPoints + reward;
        // 签到积分走统一账本，业务键 sign:{date} 保证当天只入账一次；此调用加入当前事务。
        pointsService.addSignPoints(userId, total, "sign:" + now, now);

        SignRecord record = new SignRecord();
        record.setUserId(userId);
        record.setSignDate(now);
        record.setContinuousDays(signDays);
        record.setPoints(total);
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
     * @param month 月份字符串（如 2026-11），为空取当前月
     * @return 已签到日期列表与截至该月的连续签到天数
     */
    public SignRecordVO query(String month) {
        Long userId = requireUser();
        YearMonth yearMonth = StringUtils.hasText(month) ? YearMonth.parse(month) : YearMonth.now();
        String key = RedisKeys.SIGN + userId + ":" + yearMonth.format(MONTH_FORMATTER);
        int days = yearMonth.lengthOfMonth();
        // BITFIELD GET unsigned(days)：一次性读出整月位图（最多 31 位），比逐日 GETBIT 少 30 次往返。
        List<Long> result = redisTemplate.opsForValue().bitField(
                key,
                BitFieldSubCommands.create()
                        .get(BitFieldSubCommands.BitFieldType.unsigned(days))
                        .valueAt(0));
        List<Integer> signedDays = new ArrayList<>();
        if (result != null && !result.isEmpty() && result.get(0) != null) {
            int num = result.get(0).intValue();
            // 注意：BITFIELD 取出的整数第 0 位对应 1 号，需要按「高位在前」解析。
            signedDays.addAll(SignBitUtils.signedDays(num, days));
        }
        int continuous = latestContinuous(userId, yearMonth);
        return new SignRecordVO(yearMonth.toString(), signedDays, continuous);
    }

    /**
     * 取最近一条签到记录作为连续天数来源；若最近签到不在查询月份内则视为 0。
     */
    private int latestContinuous(Long userId, YearMonth yearMonth) {
        SignRecord latest = lambdaQuery()
                .eq(SignRecord::getUserId, userId)
                .orderByDesc(SignRecord::getSignDate)
                .last("limit 1")
                .one();
        if (latest == null || latest.getSignDate() == null) {
            return 0;
        }
        return YearMonth.from(latest.getSignDate()).equals(yearMonth)
                ? (latest.getContinuousDays() == null ? 0 : latest.getContinuousDays())
                : 0;
    }

    /**
     * 从 BitMap 统计连续签到天数（截至今天，从低位向前数连续 1）。
     *
     * @param len 需要读取的位数，传当天日号即可只读本月已过去的天数
     */
    private int countSignDays(String key, int len) {
        List<Long> result = redisTemplate.opsForValue().bitField(
                key,
                BitFieldSubCommands.create()
                        .get(BitFieldSubCommands.BitFieldType.unsigned(len))
                        .valueAt(0));
        if (result == null || result.isEmpty() || result.get(0) == null) {
            return 0;
        }
        int num = result.get(0).intValue();
        // 低位对应最近一天，因此直接数低位的连续 1。
        return SignBitUtils.continuousDays(num);
    }

    /**
     * 连续签到阶梯奖励：7 天 10 分、14 天 20 分、28 天 40 分，其余天数无额外奖励。
     */
    private int reward(int signDays) {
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
