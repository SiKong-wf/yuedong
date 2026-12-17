/*
 * 每日签到服务。
 * 职责：基于 Redis BitMap 实现「一天一位」的签到标记与防重、计算连续签到天数与阶梯奖励、发放签到积分、按月回显签到日历。
 * 所属层：service。
 * 被谁调用：SignController（POST/GET /sign-records）。
 * 依赖：Redis BitMap（yuedong:sign:{userId}:{yyyyMM}）、sport_sign_record 表（审计 + 位图回填）、PointsService（发积分）。
 */
package com.yuedong.points.service;

import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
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

/** MySQL 签到与积分同事务提交，位图仅加速读。 */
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

    @Transactional
    public SignResultVO sign() {
        Long userId = requireUser();
        LocalDate now = LocalDate.now();
        SignRecord record = new SignRecord();
        record.setUserId(userId);
        record.setSignDate(now);
        try {
            save(record);
        } catch (DuplicateKeyException duplicate) {
            throw new BizException(ErrorCode.SIGN_DUPLICATE, "今日已签到，请勿重复签到");
        }
        YearMonth month = YearMonth.from(now);
        List<Integer> days = persistedDays(userId, month);
        int streak = 0;
        for (int day = now.getDayOfMonth(); day > 0 && days.contains(day); day--) streak++;
        int bonus = reward(streak);
        int added = pointsService.addSignPoints(userId, 1 + bonus, "sign:" + now, now);
        if (added == 0) throw new BizException(ErrorCode.SIGN_DUPLICATE, "今日积分已入账");
        String key = RedisKeys.SIGN + userId + ":" + month.format(MONTH_FORMATTER);
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override public void afterCommit() {
                cacheDays(key, days);
            }
        });
        return new SignResultVO(streak, 1, bonus, added);
    }

    private List<Integer> persistedDays(Long uid, YearMonth month) {
        return lambdaQuery().eq(SignRecord::getUserId, uid)
                .between(SignRecord::getSignDate, month.atDay(1), month.atEndOfMonth())
                .orderByAsc(SignRecord::getSignDate).list().stream()
                .map(row -> row.getSignDate().getDayOfMonth()).toList();
    }

    private void cacheDays(String key, List<Integer> days) {
        if (days.isEmpty()) return;
        try {
            for (int day : days) redisTemplate.opsForValue().setBit(key, day - 1L, true);
            redisTemplate.expire(key, KEY_TTL);
        } catch (RuntimeException e) {
            log.warn("签到位图更新失败，将由对账修复，key={}", key, e);
        }
    }

    public SignRecordVO query(String month) {
        Long userId = requireUser();
        YearMonth ym = StringUtils.hasText(month) ? YearMonth.parse(month) : YearMonth.now();
        String key = RedisKeys.SIGN + userId + ":" + ym.format(MONTH_FORMATTER);
        int len = ym.lengthOfMonth();
        int bits = 0;
        try {
            bits = readMonthBits(key, len);
        } catch (RuntimeException e) {
            log.warn("签到位图不可读，回源查询", e);
        }
        LocalDate today = LocalDate.now();
        // 位图可能只写了一部分。今天尚未置位时，核对持久记录。
        if (bits == 0 || (ym.equals(YearMonth.from(today)) && (bits & (1 << (len - today.getDayOfMonth()))) == 0)) {
            List<Integer> days = persistedDays(userId, ym);
            cacheDays(key, days);
            bits = 0;
            for (int day : days) bits |= 1 << (len - day);
        }
        return new SignRecordVO(ym.toString(), SignBitUtils.signedDays(bits, len),
                SignBitUtils.continuousDaysEndingAtLastSign(bits));
    }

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
