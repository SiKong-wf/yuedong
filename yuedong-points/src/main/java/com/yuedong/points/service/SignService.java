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

@Service
@RequiredArgsConstructor
public class SignService extends ServiceImpl<SignRecordMapper, SignRecord> {

    private static final DateTimeFormatter MONTH_FORMATTER = DateTimeFormatter.ofPattern("yyyyMM");

    private final StringRedisTemplate redisTemplate;
    private final PointsService pointsService;

    @Transactional
    public SignResultVO sign() {
        Long userId = requireUser();
        LocalDate now = LocalDate.now();
        String key = RedisKeys.SIGN + userId + ":" + now.format(MONTH_FORMATTER);
        int offset = now.getDayOfMonth() - 1;
        Boolean old = redisTemplate.opsForValue().setBit(key, offset, true);
        if (Boolean.TRUE.equals(old)) {
            throw new BizException(ErrorCode.SIGN_DUPLICATE, "今日已签到，请勿重复签到");
        }

        int signDays = countSignDays(key, now.getDayOfMonth());
        int reward = reward(signDays);
        int signPoints = 1;
        int total = signPoints + reward;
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

    public SignRecordVO query(String month) {
        Long userId = requireUser();
        YearMonth yearMonth = StringUtils.hasText(month) ? YearMonth.parse(month) : YearMonth.now();
        String key = RedisKeys.SIGN + userId + ":" + yearMonth.format(MONTH_FORMATTER);
        int days = yearMonth.lengthOfMonth();
        List<Long> result = redisTemplate.opsForValue().bitField(
                key,
                BitFieldSubCommands.create()
                        .get(BitFieldSubCommands.BitFieldType.unsigned(days))
                        .valueAt(0));
        List<Integer> signedDays = new ArrayList<>();
        if (result != null && !result.isEmpty() && result.get(0) != null) {
            int num = result.get(0).intValue();
            // BITFIELD unsigned(days) 的第 0 个 bit 是字段最高位，day=1 对应最高位
            for (int day = 1; day <= days; day++) {
                int bitPos = days - day;
                if (((num >>> bitPos) & 1) == 1) {
                    signedDays.add(day);
                }
            }
        }
        int continuous = latestContinuous(userId, yearMonth);
        return new SignRecordVO(yearMonth.toString(), signedDays, continuous);
    }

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
        int count = 0;
        while ((num & 1) == 1) {
            count++;
            num >>>= 1;
        }
        return count;
    }

    private int reward(int signDays) {
        return switch (signDays) {
            case 7 -> 10;
            case 14 -> 20;
            case 28 -> 40;
            default -> 0;
        };
    }

    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }
}
