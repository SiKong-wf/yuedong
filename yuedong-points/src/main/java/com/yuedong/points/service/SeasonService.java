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
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.time.Duration;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.List;

/** 以业务日期匹配赛季。仅新建、关闭及补建时串行修改日历；热点读走进程内 Caffeine 缓存。 */
@Service
@RequiredArgsConstructor
public class SeasonService extends ServiceImpl<SeasonMapper, Season> {

    private final BoardArchiveService boardArchiveService;

    /** 按赛季 id 缓存赛季定义（TTL 3 分钟，管理端变更或归档时立即失效）。 */
    private final Cache<Integer, Season> seasonByIdCache = Caffeine.newBuilder()
            .maximumSize(500)
            .expireAfterWrite(Duration.ofMinutes(3))
            .build();

    /** 按业务日期缓存匹配到的赛季（TTL 3 分钟，避免每条积分流水都查 sport_season）。 */
    private final Cache<LocalDate, Season> seasonByDateCache = Caffeine.newBuilder()
            .maximumSize(500)
            .expireAfterWrite(Duration.ofMinutes(3))
            .build();

    @Transactional
    public Season currentSeason() {
        return forDate(LocalDate.now());
    }

    @Transactional
    public Season forDate(LocalDate date) {
        Season cached = seasonByDateCache.getIfPresent(date);
        if (cached != null) {
            return effectiveStatus(cached);
        }
        var match = new LambdaQueryWrapper<Season>()
                .le(Season::getBeginDate, date).ge(Season::getEndDate, date)
                .ne(!date.isBefore(LocalDate.now()), Season::getStatus, 2)
                .orderByDesc(Season::getId).last("limit 1");
        Season found = baseMapper.selectOne(match);
        if (found != null) {
            cacheSeason(date, found);
            return effectiveStatus(found);
        }

        baseMapper.lockCalendar();
        List<Season> seasons = baseMapper.selectList(new LambdaQueryWrapper<Season>()
                .orderByDesc(Season::getId).last("FOR UPDATE"));
        LocalDate begin = date.withDayOfMonth(1);
        LocalDate end = date.withDayOfMonth(date.lengthOfMonth());
        for (Season s : seasons) {
            if (s.getEndDate().isBefore(date)) {
                if (!s.getEndDate().isBefore(begin)) begin = s.getEndDate().plusDays(1);
            } else if (s.getBeginDate().isAfter(date)) {
                if (!s.getBeginDate().isAfter(end)) end = s.getBeginDate().minusDays(1);
            } else if (s.getStatus() != 2 || date.isBefore(LocalDate.now())) {
                cacheSeason(date, s);
                return effectiveStatus(s);
            } else {
                begin = date; // 手工提前关赛，本日之后另开一段
            }
        }
        String name = date.format(DateTimeFormatter.ofPattern("yyyy年MM月")) + "赛季";
        var names = seasons.stream().map(Season::getName).collect(java.util.stream.Collectors.toSet());
        String candidate = name;
        for (int i = 2; names.contains(candidate); i++) candidate = name + "-" + i;
        Season season = new Season();
        season.setName(candidate);
        season.setBeginDate(begin);
        season.setEndDate(end);
        season.setStatus(1);
        save(season);
        evictCacheAfterCommit();
        return effectiveStatus(season);
    }

    /**
     * 按赛季 id 走本地缓存读取，供高频刷榜等读路径使用。
     */
    public Season getByIdCached(Integer seasonId) {
        if (seasonId == null) {
            return null;
        }
        Season cached = seasonByIdCache.getIfPresent(seasonId);
        if (cached != null) {
            return effectiveStatus(cached);
        }
        Season season = getById(seasonId);
        if (season != null) {
            seasonByIdCache.put(seasonId, copyOf(season));
            return effectiveStatus(season);
        }
        return null;
    }

    /**
     * 清空本地赛季缓存（新建/关闭/归档赛季后调用）。
     */
    public void evictCache() {
        seasonByIdCache.invalidateAll();
        seasonByDateCache.invalidateAll();
    }

    private void cacheSeason(LocalDate date, Season season) {
        Season snapshot = copyOf(season);
        if (date != null) {
            seasonByDateCache.put(date, snapshot);
        }
        if (snapshot.getId() != null) {
            seasonByIdCache.put(snapshot.getId(), snapshot);
        }
    }

    private void evictCacheAfterCommit() {
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    evictCache();
                }
            });
        } else {
            evictCache();
        }
    }

    private Season effectiveStatus(Season season) {
        Season copy = copyOf(season);
        if (copy.getStatus() != null && copy.getStatus() != 2 && copy.getBeginDate() != null) {
            copy.setStatus(copy.getBeginDate().isAfter(LocalDate.now()) ? 0 : 1);
        }
        return copy;
    }

    private Season copyOf(Season src) {
        Season copy = new Season();
        copy.setId(src.getId());
        copy.setName(src.getName());
        copy.setBeginDate(src.getBeginDate());
        copy.setEndDate(src.getEndDate());
        copy.setStatus(src.getStatus());
        return copy;
    }

    @Transactional
    public Season getSeason(Integer seasonId) {
        if (seasonId == null || seasonId == 0) return currentSeason();
        Season season = getByIdCached(seasonId);
        if (season == null) throw new BizException(ErrorCode.SEASON_NOT_FOUND, "赛季不存在");
        return season;
    }

    public List<Season> listSeasons() {
        return lambdaQuery().orderByDesc(Season::getBeginDate).orderByDesc(Season::getId)
                .list().stream().map(this::effectiveStatus).toList();
    }

    public void refreshArchive(Season season) {
        boardArchiveService.archiveAndClose(season);
        evictCache();
    }

    public Season getByName(String name) {
        return lambdaQuery().eq(Season::getName, name).one();
    }

    /**
     * 无条件查询全部赛季（管理端使用，含已结束赛季）。
     */
    public List<Season> listAll() {
        return listSeasons();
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
        baseMapper.lockCalendar();
        if (!baseMapper.selectList(new LambdaQueryWrapper<Season>()
                .le(Season::getBeginDate, dto.getEndDate()).ge(Season::getEndDate, dto.getBeginDate())
                .last("LIMIT 1 FOR UPDATE")).isEmpty()) {
            throw new BizException(ErrorCode.CONFLICT, "日期与已有赛季重叠");
        }
        Season season = new Season();
        season.setName(dto.getName());
        season.setBeginDate(dto.getBeginDate());
        season.setEndDate(dto.getEndDate());
        season.setStatus(1);
        try {
            save(season);
        } catch (DuplicateKeyException e) {
            throw new BizException(ErrorCode.CONFLICT, "赛季名称已存在");
        }
        evictCacheAfterCommit();
    }

    /**
     * 关闭赛季（status 置为 2），不影响历史流水与榜单数据。
     *
     * @throws BizException 赛季不存在（SEASON_NOT_FOUND）
     */
    @Transactional
    public void closeSeason(Integer id) {
        baseMapper.lockCalendar();
        Season season = getById(id);
        if (season == null) {
            throw new BizException(ErrorCode.SEASON_NOT_FOUND, "赛季不存在");
        }
        // 已结束的赛季重复关闭直接返回：避免把归档结果重写一遍
        if (season.getStatus() != null && season.getStatus() == 2) {
            return;
        }
        // 先归档前 N 名再改状态，保证「已结束」与「已归档」同时成立
        LocalDate today = LocalDate.now();
        if (season.getBeginDate().isAfter(today)) throw new BizException(ErrorCode.CONFLICT, "赛季尚未开始");
        if (season.getEndDate().isAfter(today)) {
            season.setEndDate(today);
            updateById(season);
        }
        boardArchiveService.archiveAndClose(season);
        evictCacheAfterCommit();
    }
}
