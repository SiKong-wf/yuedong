package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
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
import com.yuedong.points.mapper.PointsRecordMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

@Slf4j
@Service
@RequiredArgsConstructor
public class PointsService extends ServiceImpl<PointsRecordMapper, PointsRecord> {

    private static final RedisScript<Long> ADD_POINTS_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/add_points.lua"), Long.class);

    private final StringRedisTemplate redisTemplate;
    private final SeasonService seasonService;
    private final BoardService boardService;

    @Value("${yuedong.points.daily-total-cap:100}")
    private int dailyTotalCap;

    @Transactional
    public void handleCreated(SportRecordCreatedEvent event) {
        if (event.getUserId() == null || event.getRecordId() == null) {
            return;
        }
        String bizKey = "sport:" + event.getRecordId();
        if (lambdaQuery().eq(PointsRecord::getUserId, event.getUserId())
                .eq(PointsRecord::getBizKey, bizKey).count() > 0) {
            return;
        }
        LocalDate bizDate = event.getBizDate() == null ? LocalDate.now() : event.getBizDate();
        Season season = seasonService.currentSeason();
        int rawPoints = event.getRawPoints() == null ? 0 : event.getRawPoints();
        if (rawPoints <= 0) {
            return;
        }
        String totalKey = RedisKeys.DAILY_TOTAL + bizDate + ":" + event.getUserId();
        String typeKey = RedisKeys.DAILY_TYPE + bizDate + ":" + event.getUserId() + ":" + event.getSportType();
        ensureDailyCounter(totalKey, event.getUserId(), bizDate, null);
        ensureDailyCounter(typeKey, event.getUserId(), bizDate, event.getSportType());

        Long actual = redisTemplate.execute(ADD_POINTS_SCRIPT,
                List.of(totalKey, typeKey),
                String.valueOf(rawPoints),
                String.valueOf(event.getDailyCap() == null ? 0 : event.getDailyCap()),
                String.valueOf(dailyTotalCap));
        int realPoints = actual == null ? 0 : actual.intValue();
        if (realPoints <= 0) {
            log.info("积分日上限已满，userId={}, recordId={}", event.getUserId(), event.getRecordId());
            return;
        }

        PointsRecord record = new PointsRecord();
        record.setUserId(event.getUserId());
        record.setSportRecordId(event.getRecordId());
        record.setSportType(event.getSportType());
        record.setBizKey(bizKey);
        record.setPointsType(1);
        record.setPoints(realPoints);
        record.setSeasonId(season.getId());
        record.setBizDate(bizDate);
        record.setRemark("运动积分");
        try {
            save(record);
        } catch (DuplicateKeyException e) {
            return;
        }
        boardService.increment(event.getUserId(), realPoints, season.getId());
    }

    @Transactional
    public void handleInvalidated(SportRecordInvalidatedEvent event) {
        String bizKey = "sport:" + event.getRecordId();
        PointsRecord original = lambdaQuery()
                .eq(PointsRecord::getUserId, event.getUserId())
                .eq(PointsRecord::getBizKey, bizKey)
                .one();
        if (original == null || original.getPoints() == null || original.getPoints() <= 0) {
            return;
        }
        String adjustKey = "adjust:" + event.getRecordId();
        if (lambdaQuery().eq(PointsRecord::getUserId, event.getUserId())
                .eq(PointsRecord::getBizKey, adjustKey).count() > 0) {
            return;
        }
        PointsRecord adjust = new PointsRecord();
        adjust.setUserId(original.getUserId());
        adjust.setSportRecordId(original.getSportRecordId());
        adjust.setSportType(original.getSportType());
        adjust.setBizKey(adjustKey);
        adjust.setPointsType(4);
        adjust.setPoints(-original.getPoints());
        adjust.setSeasonId(original.getSeasonId());
        adjust.setBizDate(original.getBizDate());
        adjust.setRemark(event.getReason() == null ? "运动记录失效扣回" : event.getReason());
        save(adjust);
        boardService.increment(original.getUserId(), -original.getPoints(), original.getSeasonId());
    }

    @Transactional
    public int addSignPoints(Long userId, int points, String bizKey, LocalDate bizDate) {
        if (lambdaQuery().eq(PointsRecord::getUserId, userId)
                .eq(PointsRecord::getBizKey, bizKey).count() > 0) {
            return 0;
        }
        Season season = seasonService.currentSeason();
        PointsRecord record = new PointsRecord();
        record.setUserId(userId);
        record.setSportType(0);
        record.setBizKey(bizKey);
        record.setPointsType(2);
        record.setPoints(points);
        record.setSeasonId(season.getId());
        record.setBizDate(bizDate);
        record.setRemark("每日签到");
        save(record);
        boardService.increment(userId, points, season.getId());
        return points;
    }

    public PointsTodayVO queryToday(Long userId) {
        LocalDate today = LocalDate.now();
        List<PointsRecord> records = lambdaQuery()
                .eq(PointsRecord::getUserId, userId)
                .eq(PointsRecord::getBizDate, today)
                .list();
        Map<Integer, Integer> sum = records.stream()
                .collect(Collectors.groupingBy(PointsRecord::getPointsType,
                        Collectors.summingInt(p -> p.getPoints() == null ? 0 : p.getPoints())));
        List<PointsTypeStatVO> items = List.of(
                new PointsTypeStatVO(1, "运动积分", sum.getOrDefault(1, 0), dailyTotalCap),
                new PointsTypeStatVO(2, "签到", sum.getOrDefault(2, 0), 0),
                new PointsTypeStatVO(4, "调整", sum.getOrDefault(4, 0), 0));
        int total = sum.values().stream().mapToInt(Integer::intValue).sum();
        return new PointsTodayVO(total, items);
    }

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

    private void ensureDailyCounter(String key, Long userId, LocalDate date, Integer sportType) {
        if (Boolean.TRUE.equals(redisTemplate.hasKey(key))) {
            return;
        }
        int current = lambdaQuery()
                .eq(PointsRecord::getUserId, userId)
                .eq(PointsRecord::getBizDate, date)
                .eq(PointsRecord::getPointsType, 1)
                .eq(sportType != null, PointsRecord::getSportType, sportType)
                .list()
                .stream()
                .mapToInt(p -> p.getPoints() == null ? 0 : p.getPoints())
                .sum();
        redisTemplate.opsForValue().setIfAbsent(key, String.valueOf(current), Duration.ofDays(2));
    }

    private PointsRecordVO toVO(PointsRecord record) {
        PointsRecordVO vo = new PointsRecordVO();
        vo.setId(record.getId());
        vo.setPointsType(record.getPointsType());
        vo.setPointsTypeName(typeName(record.getPointsType()));
        vo.setPoints(record.getPoints());
        vo.setBizDate(record.getBizDate());
        vo.setRemark(record.getRemark());
        vo.setCreateTime(record.getCreateTime());
        return vo;
    }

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
