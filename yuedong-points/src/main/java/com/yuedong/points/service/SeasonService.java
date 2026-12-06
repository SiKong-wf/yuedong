/*
 * 赛季管理服务。
 * 职责：维护 sport_season 赛季定义，提供「当前赛季」解析与懒创建、赛季查询、后台新建与关闭。
 * 所属层：service。
 * 被谁调用：PointsService / BoardService（取当前赛季）、BoardController（赛季列表）、AdminSeasonController（管理端）。
 * 依赖：sport_season 表（uk_name 唯一索引）。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.points.domain.dto.SeasonFormDTO;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.mapper.SeasonMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.List;

/**
 * 赛季配置服务，赛季状态取值为 0 未开始、1 进行中、2 已结束。
 *
 * <p>关键约束：系统允许「无进行中赛季」时自动按自然月补建，赛季名称固定为 {@code yyyy年MM月赛季}，
 * 由 {@code uk_name} 唯一索引兜底并发重复创建；调用方（积分、榜单）默认总是能拿到一个赛季。
 */
@Service
@RequiredArgsConstructor
public class SeasonService extends ServiceImpl<SeasonMapper, Season> {

    private static final String CURRENT_SEASON_KEY = "CURRENT";

    private final BoardArchiveService boardArchiveService;

    /** 当前进行中赛季本地缓存（TTL 30 秒），避免每次查榜和发积分都查 sport_season 表。 */
    private final Cache<String, Season> currentSeasonCache = Caffeine.newBuilder()
            .maximumSize(1)
            .expireAfterWrite(Duration.ofSeconds(30))
            .build();

    /** 按赛季 ID 缓存赛季元信息（TTL 1 分钟）。 */
    private final Cache<Integer, Season> seasonByIdCache = Caffeine.newBuilder()
            .maximumSize(100)
            .expireAfterWrite(Duration.ofMinutes(1))
            .build();

    /**
     * 取当前进行中的赛季（status=1，id 最大者）；不存在则按当前自然月自动创建。
     *
     * <p>注意：自动创建失败（并发唯一键冲突）时会按名称回查，若另一事务尚未提交则可能返回 null。
     */
    public Season currentSeason() {
        Season cached = currentSeasonCache.getIfPresent(CURRENT_SEASON_KEY);
        if (cached != null) {
            return cached;
        }
        Season season = lambdaQuery()
                .eq(Season::getStatus, 1)
                .orderByDesc(Season::getId)
                .last("limit 1")
                .one();
        if (season == null) {
            season = createCurrentMonthSeason();
        }
        if (season != null) {
            currentSeasonCache.put(CURRENT_SEASON_KEY, season);
            if (season.getId() != null) {
                seasonByIdCache.put(season.getId(), season);
            }
        }
        return season;
    }

    /**
     * 按 id 取赛季，id 为空或 0 时回退到当前赛季。
     *
     * @throws BizException 赛季不存在（SEASON_NOT_FOUND）
     */
    public Season getSeason(Integer seasonId) {
        if (seasonId == null || seasonId == 0) {
            return currentSeason();
        }
        Season cached = seasonByIdCache.getIfPresent(seasonId);
        if (cached != null) {
            return cached;
        }
        Season season = getById(seasonId);
        if (season == null) {
            throw new BizException(ErrorCode.SEASON_NOT_FOUND, "赛季不存在");
        }
        seasonByIdCache.put(seasonId, season);
        return season;
    }

    /**
     * 查询全部赛季，按 id 倒序（新赛季在前），供前端赛季下拉。
     */
    public List<Season> listSeasons() {
        return lambdaQuery().orderByDesc(Season::getId).list();
    }

    /**
     * 按自然月创建进行中的赛季；并发冲突时回查已存在记录。
     */
    private Season createCurrentMonthSeason() {
        LocalDate first = LocalDate.now().withDayOfMonth(1);
        LocalDate last = first.withDayOfMonth(first.lengthOfMonth());
        String name = first.format(DateTimeFormatter.ofPattern("yyyy年MM月")) + "赛季";
        Season season = new Season();
        season.setName(name);
        season.setBeginDate(first);
        season.setEndDate(last);
        season.setStatus(1);
        try {
            save(season);
            return season;
        } catch (DuplicateKeyException e) {
            // 多实例同时触发懒创建时，唯一索引保证只有一个成功，其余按名称取已有记录。
            return lambdaQuery().eq(Season::getName, name).one();
        }
    }

    /**
     * 按赛季名称精确查询，未找到返回 null。
     */
    public Season getByName(String name) {
        return lambdaQuery().eq(Season::getName, name).one();
    }

    /**
     * 无条件查询全部赛季（管理端使用，含已结束赛季）。
     */
    public List<Season> listAll() {
        return getBaseMapper().selectList(new LambdaQueryWrapper<>());
    }

    /**
     * 新建赛季，初始状态为进行中。
     *
     * @throws BizException 起止日期非法（BAD_REQUEST）或名称重复（CONFLICT）
     */
    @Transactional
    public void createSeason(SeasonFormDTO dto) {
        if (dto.getEndDate().isBefore(dto.getBeginDate())) {
            throw new BizException(ErrorCode.BAD_REQUEST, "赛季结束日期不能早于开始日期");
        }
        Season season = new Season();
        season.setName(dto.getName());
        season.setBeginDate(dto.getBeginDate());
        season.setEndDate(dto.getEndDate());
        season.setStatus(1);
        try {
            save(season);
            evictLocalCaches();
        } catch (DuplicateKeyException e) {
            throw new BizException(ErrorCode.CONFLICT, "赛季名称已存在");
        }
    }

    /**
     * 关闭赛季（status 置为 2），不影响历史流水与榜单数据。
     *
     * @throws BizException 赛季不存在（SEASON_NOT_FOUND）
     */
    @Transactional
    public void closeSeason(Integer id) {
        Season season = getById(id);
        if (season == null) {
            throw new BizException(ErrorCode.SEASON_NOT_FOUND, "赛季不存在");
        }
        // 已结束的赛季重复关闭直接返回：避免把归档结果重写一遍
        if (season.getStatus() != null && season.getStatus() == 2) {
            return;
        }
        // 先归档前 N 名再改状态，保证「已结束」与「已归档」同时成立
        boardArchiveService.archiveAndClose(season);
        evictLocalCaches();
    }

    private void evictLocalCaches() {
        currentSeasonCache.invalidateAll();
        seasonByIdCache.invalidateAll();
    }
}
