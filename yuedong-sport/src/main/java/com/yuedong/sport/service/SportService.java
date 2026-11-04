package com.yuedong.sport.service;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.yuedong.api.dto.SportRecordCreatedEvent;
import com.yuedong.api.dto.SportRecordInvalidatedEvent;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.sport.domain.dto.AdminRecordPageQuery;
import com.yuedong.sport.domain.dto.AuditFormDTO;
import com.yuedong.sport.domain.dto.RuleFormDTO;
import com.yuedong.sport.domain.dto.SportRecordFormDTO;
import com.yuedong.sport.domain.dto.SportRecordPageQuery;
import com.yuedong.sport.domain.entity.SportPointsRule;
import com.yuedong.sport.domain.entity.SportRecord;
import com.yuedong.sport.domain.entity.SportRecordAudit;
import com.yuedong.sport.domain.entity.SportType;
import com.yuedong.sport.domain.vo.SportRecordVO;
import com.yuedong.sport.mapper.SportPointsRuleMapper;
import com.yuedong.sport.mapper.SportRecordAuditMapper;
import com.yuedong.sport.mapper.SportRecordMapper;
import com.yuedong.sport.mapper.SportTypeMapper;
import com.yuedong.sport.mq.SportEventPublisher;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.BeanUtils;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.Function;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class SportService extends ServiceImpl<SportRecordMapper, SportRecord> {

    private final SportTypeMapper sportTypeMapper;
    private final SportPointsRuleMapper ruleMapper;
    private final SportRecordAuditMapper auditMapper;
    private final SportEventPublisher eventPublisher;

    public List<SportType> listTypes() {
        return sportTypeMapper.selectList(
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<SportType>()
                        .eq(SportType::getStatus, 1)
                        .orderByAsc(SportType::getSort));
    }

    @Transactional
    public Long createRecord(SportRecordFormDTO dto) {
        Long userId = requireUser();
        validateTime(dto);
        SportPointsRule rule = ruleMapper.selectOne(
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<SportPointsRule>()
                        .eq(SportPointsRule::getSportType, dto.getSportType())
                        .eq(SportPointsRule::getStatus, 1)
                        .last("limit 1"));
        if (rule == null) {
            throw new BizException(ErrorCode.BAD_REQUEST, "该运动类型暂无积分规则");
        }

        int rawPoints = calculateRawPoints(dto, rule);
        SportRecord record = new SportRecord();
        record.setUserId(userId);
        record.setSportType(dto.getSportType());
        record.setDistanceM(dto.getDistance() == null ? 0 : dto.getDistance());
        record.setDurationSec(dto.getDuration());
        record.setCalories(dto.getCalories() == null ? 0 : dto.getCalories());
        record.setRawPoints(rawPoints);
        record.setStartTime(dto.getStartTime());
        record.setEndTime(dto.getEndTime());
        record.setSource(dto.getSource() == null ? 1 : dto.getSource());
        record.setClientRecordNo(dto.getClientRecordNo());
        record.setDeviceId(dto.getDeviceId());
        // 规则计算完成即视为已计分；每日上限由积分服务按事件快照执行
        record.setStatus(1);
        try {
            save(record);
        } catch (DuplicateKeyException e) {
            throw new BizException(ErrorCode.SPORT_RECORD_DUPLICATE, "该运动记录已提交");
        }

        eventPublisher.publishCreated(SportRecordCreatedEvent.builder()
                .eventId(UUID.randomUUID().toString())
                .recordId(record.getId())
                .userId(userId)
                .sportType(record.getSportType())
                .rawPoints(rawPoints)
                .dailyCap(rule.getDailyCap())
                .bizDate(record.getStartTime().toLocalDate())
                .occurredAt(LocalDateTime.now())
                .build());
        return record.getId();
    }

    public PageDTO<SportRecordVO> pageMyRecords(SportRecordPageQuery query) {
        Long userId = requireUser();
        Page<SportRecord> page = new Page<>(query.pageNo(), query.pageSize());
        lambdaQuery()
                .eq(SportRecord::getUserId, userId)
                .eq(query.getSportType() != null, SportRecord::getSportType, query.getSportType())
                .ge(query.getBeginTime() != null, SportRecord::getStartTime, query.getBeginTime())
                .le(query.getEndTime() != null, SportRecord::getStartTime, query.getEndTime())
                .orderByDesc(SportRecord::getStartTime)
                .page(page);
        return toPageDTO(page);
    }

    public SportRecordVO detail(Long id) {
        Long userId = requireUser();
        SportRecord record = lambdaQuery()
                .eq(SportRecord::getId, id)
                .eq(SportRecord::getUserId, userId)
                .one();
        if (record == null) {
            throw new BizException(ErrorCode.NOT_FOUND, "运动记录不存在");
        }
        return toVO(record, typeNameMap());
    }

    @Transactional
    public void deleteMyRecord(Long id) {
        Long userId = requireUser();
        SportRecord record = lambdaQuery()
                .eq(SportRecord::getId, id)
                .eq(SportRecord::getUserId, userId)
                .one();
        if (record == null) {
            throw new BizException(ErrorCode.NOT_FOUND, "运动记录不存在");
        }
        if (record.getStatus() != null && record.getStatus() == 3) {
            throw new BizException(ErrorCode.RECORD_STATUS_INVALID, "记录已失效");
        }
        lambdaUpdate()
                .set(SportRecord::getStatus, 2)
                .eq(SportRecord::getId, id)
                .update();
    }

    public PageDTO<SportRecordVO> pageAdminRecords(AdminRecordPageQuery query) {
        Page<SportRecord> page = new Page<>(query.pageNo(), query.pageSize());
        lambdaQuery()
                .eq(query.getUserId() != null, SportRecord::getUserId, query.getUserId())
                .eq(query.getStatus() != null, SportRecord::getStatus, query.getStatus())
                .eq(query.getSportType() != null, SportRecord::getSportType, query.getSportType())
                .ge(query.getBeginTime() != null, SportRecord::getStartTime, query.getBeginTime())
                .le(query.getEndTime() != null, SportRecord::getStartTime, query.getEndTime())
                .orderByDesc(SportRecord::getCreateTime)
                .page(page);
        return toPageDTO(page);
    }

    @Transactional
    public void audit(Long id, AuditFormDTO dto) {
        Long adminId = requireUser();
        SportRecord record = getById(id);
        if (record == null) {
            throw new BizException(ErrorCode.NOT_FOUND, "运动记录不存在");
        }
        int before = record.getStatus() == null ? 0 : record.getStatus();
        int after;
        if (dto.getAction() == 1) {
            after = 1;
        } else if (dto.getAction() == 2) {
            after = 3;
        } else {
            throw new BizException(ErrorCode.BAD_REQUEST, "暂不支持该审核动作");
        }
        lambdaUpdate()
                .set(SportRecord::getStatus, after)
                .set(StringUtils.hasText(dto.getReason()), SportRecord::getRemark, dto.getReason())
                .eq(SportRecord::getId, id)
                .update();

        SportRecordAudit audit = new SportRecordAudit();
        audit.setRecordId(id);
        audit.setAdminId(adminId);
        audit.setAction(dto.getAction());
        audit.setBeforeStatus(before);
        audit.setAfterStatus(after);
        audit.setReason(dto.getReason());
        auditMapper.insert(audit);

        if (after == 3) {
            eventPublisher.publishInvalidated(SportRecordInvalidatedEvent.builder()
                    .eventId(UUID.randomUUID().toString())
                    .recordId(record.getId())
                    .userId(record.getUserId())
                    .bizDate(record.getStartTime() == null ? null : record.getStartTime().toLocalDate())
                    .reason(dto.getReason())
                    .occurredAt(LocalDateTime.now())
                    .build());
        }
    }

    public List<SportPointsRule> listRules() {
        return ruleMapper.selectList(
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<SportPointsRule>()
                        .orderByAsc(SportPointsRule::getSportType));
    }

    @Transactional
    public void saveRule(RuleFormDTO dto) {
        SportType type = sportTypeMapper.selectById(dto.getSportType());
        if (type == null) {
            throw new BizException(ErrorCode.BAD_REQUEST, "运动类型不存在");
        }
        SportPointsRule rule = new SportPointsRule();
        BeanUtils.copyProperties(dto, rule);
        try {
            ruleMapper.insert(rule);
        } catch (DuplicateKeyException e) {
            throw new BizException(ErrorCode.CONFLICT, "该运动类型已配置规则");
        }
    }

    @Transactional
    public void updateRule(Long id, RuleFormDTO dto) {
        SportPointsRule old = ruleMapper.selectById(id);
        if (old == null) {
            throw new BizException(ErrorCode.NOT_FOUND, "积分规则不存在");
        }
        SportPointsRule rule = new SportPointsRule();
        BeanUtils.copyProperties(dto, rule);
        rule.setId(id);
        try {
            ruleMapper.updateById(rule);
        } catch (DuplicateKeyException e) {
            throw new BizException(ErrorCode.CONFLICT, "该运动类型已配置规则");
        }
    }

    private int calculateRawPoints(SportRecordFormDTO dto, SportPointsRule rule) {
        double units;
        if ("KM".equalsIgnoreCase(rule.getUnit())) {
            if (dto.getDistance() == null || dto.getDistance() <= 0) {
                throw new BizException(ErrorCode.SPORT_DATA_INVALID, "距离必须大于0");
            }
            units = dto.getDistance() / 1000.0 / Math.max(rule.getUnitValue(), 1);
        } else if ("MIN".equalsIgnoreCase(rule.getUnit())) {
            if (dto.getDuration() == null || dto.getDuration() <= 0) {
                throw new BizException(ErrorCode.SPORT_DATA_INVALID, "时长必须大于0");
            }
            units = dto.getDuration() / 60.0 / Math.max(rule.getUnitValue(), 1);
        } else {
            throw new BizException(ErrorCode.SPORT_DATA_INVALID, "积分规则单位错误");
        }
        int points = (int) Math.floor(units) * Math.max(rule.getPointsPerUnit(), 0);
        if (rule.getSingleCap() != null && rule.getSingleCap() > 0) {
            points = Math.min(points, rule.getSingleCap());
        }
        return Math.max(points, 0);
    }

    private void validateTime(SportRecordFormDTO dto) {
        if (dto.getStartTime() == null || dto.getEndTime() == null
                || !dto.getEndTime().isAfter(dto.getStartTime())) {
            throw new BizException(ErrorCode.SPORT_DATA_INVALID, "结束时间必须晚于开始时间");
        }
    }

    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }

    private PageDTO<SportRecordVO> toPageDTO(Page<SportRecord> page) {
        Map<Integer, String> typeNames = typeNameMap();
        List<SportRecordVO> list = page.getRecords().stream()
                .map(record -> toVO(record, typeNames))
                .toList();
        return PageDTO.of(page.getTotal(), page.getPages(), list);
    }

    private Map<Integer, String> typeNameMap() {
        return sportTypeMapper.selectList(null).stream()
                .collect(Collectors.toMap(SportType::getId, SportType::getName, (a, b) -> a));
    }

    private SportRecordVO toVO(SportRecord record, Map<Integer, String> typeNames) {
        SportRecordVO vo = new SportRecordVO();
        vo.setId(record.getId());
        vo.setUserId(record.getUserId());
        vo.setSportType(record.getSportType());
        vo.setSportTypeName(typeNames.get(record.getSportType()));
        vo.setDistance(record.getDistanceM());
        vo.setDuration(record.getDurationSec());
        vo.setCalories(record.getCalories());
        vo.setPoints(record.getRawPoints());
        vo.setClientRecordNo(record.getClientRecordNo());
        vo.setStartTime(record.getStartTime());
        vo.setEndTime(record.getEndTime());
        vo.setStatus(record.getStatus());
        vo.setRemark(record.getRemark());
        vo.setCreateTime(record.getCreateTime());
        return vo;
    }
}
