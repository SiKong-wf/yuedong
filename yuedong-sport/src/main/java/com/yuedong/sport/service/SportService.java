/**
 * 文件说明：运动业务服务（service 层）。
 * 职责：运动类型/积分规则查询与维护、运动记录提交（算分 + 发事件）、本人记录分页与删除、
 * 管理端记录分页与审核（状态流转 + 审核流水 + 失效事件）。
 * 被谁调用：SportController、AdminSportController。
 * 依赖：SportRecordMapper（经 ServiceImpl 复用 CRUD）、SportTypeMapper、SportPointsRuleMapper、
 * SportRecordAuditMapper、SportEventPublisher、PointsCalculator；当前登录人身份从 UserContext 读取。
 */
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

/**
 * 运动服务。
 * 记录状态约定：0 待计算、1 已计分、2 审核中、3 已失效；本类只负责记录侧状态，
 * 积分账本由积分服务消费 RabbitMQ 事件维护，二者通过事件最终一致。
 */
@Service
@RequiredArgsConstructor
public class SportService extends ServiceImpl<SportRecordMapper, SportRecord> {

    private final SportTypeMapper sportTypeMapper;
    private final SportPointsRuleMapper ruleMapper;
    private final SportRecordAuditMapper auditMapper;
    private final SportEventPublisher eventPublisher;

    /**
     * 查询启用的运动类型，按 sort 升序，供下拉选择。
     */
    public List<SportType> listTypes() {
        return sportTypeMapper.selectList(
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<SportType>()
                        .eq(SportType::getStatus, 1)
                        .orderByAsc(SportType::getSort));
    }

    /**
     * 提交运动记录：校验时间 -> 取启用规则 -> 计算原始积分 -> 落库 -> 事务提交后发送计分事件。
     * 事务边界：记录落库与事件注册在同一事务内，事件在 afterCommit 阶段才发送，避免回滚后误发。
     * 幂等：依赖 uk_user_client(user_id, client_record_no) 唯一索引，重复提交抛 40001。
     *
     * @return 新记录 id
     */
    @Transactional
    public Long createRecord(SportRecordFormDTO dto) {
        Long userId = requireUser();
        validateTime(dto);
        // 每种运动类型只取一条启用规则，规则停用则该类型不可记录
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
        // 距离、卡路里未填时落库为 0，保证统计口径一致
        record.setDistanceM(dto.getDistance() == null ? 0 : dto.getDistance());
        record.setDurationSec(dto.getDuration());
        record.setCalories(dto.getCalories() == null ? 0 : dto.getCalories());
        record.setRawPoints(rawPoints);
        record.setStartTime(dto.getStartTime());
        record.setEndTime(dto.getEndTime());
        // 来源默认手动录入
        record.setSource(dto.getSource() == null ? 1 : dto.getSource());
        record.setClientRecordNo(dto.getClientRecordNo());
        record.setDeviceId(dto.getDeviceId());
        // 规则计算完成即视为已计分；每日上限由积分服务按事件快照执行
        record.setStatus(1);
        try {
            save(record);
        } catch (DuplicateKeyException e) {
            // 同一用户重复上报同一条客户端记录，直接按幂等冲突返回
            throw new BizException(ErrorCode.SPORT_RECORD_DUPLICATE, "该运动记录已提交");
        }

        // 事件携带积分与日上限快照，积分服务不再回查规则，避免规则变更影响历史记录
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

    /**
     * 分页查询当前用户的运动记录，按开始时间倒序；查询条件为空时不参与过滤。
     */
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

    /**
     * 查询本人记录详情。
     * 查询条件同时带 id 与当前用户 id，非本人记录按“不存在”处理，避免越权读取。
     */
    public SportRecordVO detail(Long id) {
        Long userId = requireUser();
        SportRecord record = lambdaQuery()
                .eq(SportRecord::getId, id)
                .eq(SportRecord::getUserId, userId)
                .one();
        if (record == null) {
            throw new BizException(ErrorCode.NOT_FOUND, "运动记录不存在");
        }
        // 记录表只存 sport_type 数字，这里批量补一次类型名
        return toVO(record, typeNameMap());
    }

    /**
     * 删除（申诉）本人运动记录：仅把状态置为 2 审核中，不做物理删除。
     * 约束：已失效（3）的记录不允许再次提交；此处不发送积分事件，
     * 是否扣回积分由管理员审核判定无效时触发。
     */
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

    /**
     * 管理端分页查询全部用户的运动记录，按创建时间倒序。
     * 注意：不加用户隔离，调用方必须是管理员（由网关 /api/admin/** 角色校验保证）。
     */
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

    /**
     * 审核运动记录：更新状态、写入审核流水，判定无效时通知积分服务扣回。
     * 状态流转：action=1 通过 -> 状态 1（已计分）；action=2 判定无效 -> 状态 3（已失效）。
     * 事务边界：状态更新与审核流水同事务，失效事件在提交后发送。
     * 约束：只有置为失效时才发布 invalidated 事件，通过操作不补发积分事件。
     *
     * @param dto action 为 1 或 2，其他值直接拒绝
     */
    @Transactional
    public void audit(Long id, AuditFormDTO dto) {
        Long adminId = requireUser();
        SportRecord record = getById(id);
        if (record == null) {
            throw new BizException(ErrorCode.NOT_FOUND, "运动记录不存在");
        }
        // 记录审核前状态快照，便于追溯，缺失时按 0（待计算）处理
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

        // 审核流水只追加不修改，保留完整的状态变更轨迹
        SportRecordAudit audit = new SportRecordAudit();
        audit.setRecordId(id);
        audit.setAdminId(adminId);
        audit.setAction(dto.getAction());
        audit.setBeforeStatus(before);
        audit.setAfterStatus(after);
        audit.setReason(dto.getReason());
        auditMapper.insert(audit);

        if (after == 3) {
            // 失效事件以运动开始日期作为业务日期，积分服务据此冲减当日积分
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

    /**
     * 查询全部积分规则（不区分启用状态），按运动类型升序。
     */
    public List<SportPointsRule> listRules() {
        return ruleMapper.selectList(
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<SportPointsRule>()
                        .orderByAsc(SportPointsRule::getSportType));
    }

    /**
     * 新增积分规则，先校验运动类型存在。
     * 约束：sport_points_rule.uk_sport_type 保证一种运动类型只有一条规则，重复时返回 409。
     */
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

    /**
     * 修改积分规则。
     * 先按 id 确认规则存在，再整体覆盖可编辑字段；若改到已被占用的运动类型，
     * 由唯一索引拦截并转换为 409。
     */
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

    /**
     * 按规则计算原始积分，具体公式见 PointsCalculator。
     */
    private int calculateRawPoints(SportRecordFormDTO dto, SportPointsRule rule) {
        return PointsCalculator.calculate(dto.getDistance(), dto.getDuration(), rule);
    }

    /**
     * 校验运动起止时间：均不能为空，且结束时间必须严格晚于开始时间。
     */
    private void validateTime(SportRecordFormDTO dto) {
        if (dto.getStartTime() == null || dto.getEndTime() == null
                || !dto.getEndTime().isAfter(dto.getStartTime())) {
            throw new BizException(ErrorCode.SPORT_DATA_INVALID, "结束时间必须晚于开始时间");
        }
    }

    /**
     * 取当前登录用户 id，未登录直接抛 401。
     * 身份来源于网关解析 JWT 后写入的 X-User-Id 请求头。
     */
    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }

    /**
     * 分页结果转 PageDTO：一次性取类型名映射，避免逐条查询。
     */
    private PageDTO<SportRecordVO> toPageDTO(Page<SportRecord> page) {
        Map<Integer, String> typeNames = typeNameMap();
        List<SportRecordVO> list = page.getRecords().stream()
                .map(record -> toVO(record, typeNames))
                .toList();
        return PageDTO.of(page.getTotal(), page.getPages(), list);
    }

    /**
     * 构建运动类型 id -> 名称的映射。
     * 类型数据量很小，按全表查询后在内存中去重（重复键取先出现的值）。
     */
    private Map<Integer, String> typeNameMap() {
        return sportTypeMapper.selectList(null).stream()
                .collect(Collectors.toMap(SportType::getId, SportType::getName, (a, b) -> a));
    }

    /**
     * 记录实体转视图对象：字段名与单位从“米/秒”改为前端使用的 distance/duration。
     */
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
