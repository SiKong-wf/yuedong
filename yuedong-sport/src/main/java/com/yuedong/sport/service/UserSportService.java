/**
 * 文件说明：用户自定义运动服务（service 层）。
 * 职责：我的运动的查询、新增、改名、停用/启用与删除。
 * 被谁调用：UserSportController、SportService（名称回填）。
 * 依赖：UserSportMapper（经 ServiceImpl 复用 CRUD）、SportRecordMapper、UserContext。
 */
package com.yuedong.sport.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.sport.domain.dto.UserSportFormDTO;
import com.yuedong.sport.domain.entity.SportRecord;
import com.yuedong.sport.domain.entity.UserSport;
import com.yuedong.sport.domain.vo.UserSportVO;
import com.yuedong.sport.mapper.SportRecordMapper;
import com.yuedong.sport.mapper.UserSportMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;

/**
 * 用户自定义运动服务。
 * 名称约束：同一用户下唯一；已有运动记录时不允许改名或物理删除，只能停用。
 */
@Service
@RequiredArgsConstructor
public class UserSportService extends ServiceImpl<UserSportMapper, UserSport> {

    /** 每个用户最多可创建的自定义运动数量。 */
    private static final int MAX_COUNT = 50;

    private final SportRecordMapper sportRecordMapper;

    /**
     * 查询当前用户的“我的运动”，默认只返回启用的，供下拉选择使用。
     *
     * @param includeDisabled 管理列表需要同时看到已停用的项
     */
    public List<UserSportVO> listMy(boolean includeDisabled) {
        Long userId = requireUser();
        List<UserSport> list = lambdaQuery()
                .eq(UserSport::getUserId, userId)
                .eq(!includeDisabled, UserSport::getStatus, 1)
                .orderByDesc(UserSport::getCreateTime)
                .list();
        return list.stream().map(this::toVO).toList();
    }

    /**
     * 新增自定义运动：校验数量上限与重名后落库。
     */
    @Transactional
    public Long create(UserSportFormDTO dto) {
        Long userId = requireUser();
        String name = normalizeName(dto.getName());
        if (lambdaQuery().eq(UserSport::getUserId, userId).count() >= MAX_COUNT) {
            throw new BizException(ErrorCode.BAD_REQUEST, "自定义运动数量已达上限");
        }
        UserSport sameName = lambdaQuery()
                .eq(UserSport::getUserId, userId)
                .eq(UserSport::getName, name)
                .one();
        if (sameName != null) {
            throw new BizException(ErrorCode.CONFLICT, sameName.getStatus() != null && sameName.getStatus() == 0
                    ? "该名称已存在（已停用），可在“管理”中启用"
                    : "该名称已存在");
        }
        UserSport sport = new UserSport();
        sport.setUserId(userId);
        sport.setName(name);
        sport.setIcon(dto.getIcon());
        sport.setStatus(1);
        try {
            save(sport);
        } catch (DuplicateKeyException e) {
            throw new BizException(ErrorCode.CONFLICT, "该名称已存在");
        }
        return sport.getId();
    }

    /**
     * 修改名称与图标：已有运动记录时只允许改图标，避免历史记录名称漂移。
     */
    @Transactional
    public void update(Long id, UserSportFormDTO dto) {
        Long userId = requireUser();
        UserSport sport = requireMine(id, userId);
        String name = normalizeName(dto.getName());
        if (!name.equals(sport.getName())) {
            if (recordCount(userId, id) > 0) {
                throw new BizException(ErrorCode.CONFLICT, "已有运动记录，名称不可修改");
            }
            if (lambdaQuery().eq(UserSport::getUserId, userId)
                    .eq(UserSport::getName, name)
                    .ne(UserSport::getId, id).count() > 0) {
                throw new BizException(ErrorCode.CONFLICT, "该名称已存在");
            }
        }
        sport.setName(name);
        sport.setIcon(dto.getIcon());
        try {
            updateById(sport);
        } catch (DuplicateKeyException e) {
            throw new BizException(ErrorCode.CONFLICT, "该名称已存在");
        }
    }

    /**
     * 删除自定义运动：无记录时物理删除，有记录时置为停用，保证历史记录仍能回显名称。
     *
     * @return 操作结果提示
     */
    @Transactional
    public String delete(Long id) {
        Long userId = requireUser();
        requireMine(id, userId);
        if (recordCount(userId, id) > 0) {
            lambdaUpdate().set(UserSport::getStatus, 0).eq(UserSport::getId, id).update();
            return "已停用，历史记录保留";
        }
        removeById(id);
        return "已删除";
    }

    /**
     * 重新启用已停用的自定义运动。
     */
    @Transactional
    public void enable(Long id) {
        Long userId = requireUser();
        requireMine(id, userId);
        lambdaUpdate().set(UserSport::getStatus, 1).eq(UserSport::getId, id).update();
    }

    /**
     * 取当前用户拥有的自定义运动，不存在或不属于本人一律按不存在处理。
     */
    private UserSport requireMine(Long id, Long userId) {
        UserSport sport = baseMapper.lockById(id);
        if (sport == null || !userId.equals(sport.getUserId())) {
            throw new BizException(ErrorCode.NOT_FOUND, "运动类型不存在");
        }
        return sport;
    }

    /**
     * 统计某个自定义运动已产生的运动记录数，用于判断能否改名或物理删除。
     */
    private long recordCount(Long userId, Long userSportId) {
        return sportRecordMapper.selectCount(new LambdaQueryWrapper<SportRecord>()
                .eq(SportRecord::getUserId, userId)
                .eq(SportRecord::getUserSportId, userSportId));
    }

    /**
     * 名称去空格并校验长度；DTO 注解之外再兜一层，避免纯空格绕过。
     */
    private String normalizeName(String raw) {
        String name = raw == null ? "" : raw.trim();
        if (name.length() < 2 || name.length() > 20) {
            throw new BizException(ErrorCode.SPORT_DATA_INVALID, "运动名称长度需在2~20字之间");
        }
        return name;
    }

    /**
     * 实体转视图对象。
     */
    private UserSportVO toVO(UserSport sport) {
        UserSportVO vo = new UserSportVO();
        vo.setId(sport.getId());
        vo.setName(sport.getName());
        vo.setIcon(sport.getIcon());
        vo.setStatus(sport.getStatus());
        vo.setCreateTime(sport.getCreateTime());
        return vo;
    }

    /**
     * 取当前登录用户 id，未登录直接抛 401。
     */
    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }
}
