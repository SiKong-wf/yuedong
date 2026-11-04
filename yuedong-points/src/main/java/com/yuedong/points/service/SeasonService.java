package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.points.domain.entity.Season;
import com.yuedong.points.mapper.SeasonMapper;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.List;

@Service
public class SeasonService extends ServiceImpl<SeasonMapper, Season> {

    public Season currentSeason() {
        Season season = lambdaQuery()
                .eq(Season::getStatus, 1)
                .orderByDesc(Season::getId)
                .last("limit 1")
                .one();
        if (season != null) {
            return season;
        }
        return createCurrentMonthSeason();
    }

    public Season getSeason(Integer seasonId) {
        if (seasonId == null || seasonId == 0) {
            return currentSeason();
        }
        Season season = getById(seasonId);
        if (season == null) {
            throw new BizException(ErrorCode.SEASON_NOT_FOUND, "赛季不存在");
        }
        return season;
    }

    public List<Season> listSeasons() {
        return lambdaQuery().orderByDesc(Season::getId).list();
    }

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
            return lambdaQuery().eq(Season::getName, name).one();
        }
    }

    public Season getByName(String name) {
        return lambdaQuery().eq(Season::getName, name).one();
    }

    public List<Season> listAll() {
        return getBaseMapper().selectList(new LambdaQueryWrapper<>());
    }
}
