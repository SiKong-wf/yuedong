/**
 * 文件说明：运动业务服务（service 层）。
 * 职责：运动记录提交（落库 + 发计分事件）、本人记录分页/详情/删除、管理端记录分页。
 * 被谁调用：SportController、AdminSportController。
 * 依赖：SportRecordMapper（经 ServiceImpl 复用 CRUD）、UserSportMapper、SportEventOutbox；
 * 当前登录人身份从 UserContext 读取。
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
import com.yuedong.sport.domain.dto.SportRecordFormDTO;
import com.yuedong.sport.domain.dto.SportRecordPageQuery;
import com.yuedong.sport.domain.entity.SportRecord;
import com.yuedong.sport.domain.entity.UserSport;
import com.yuedong.sport.domain.vo.SportRecordVO;
import com.yuedong.sport.mapper.SportRecordMapper;
import com.yuedong.sport.mapper.UserSportMapper;
import com.yuedong.sport.mq.SportEventOutbox;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;

/**
 * 运动服务。
 * 记录只保存“谁、什么运动、多久、何时提交”，积分由积分服务消费事件后按时长计算。
 */
@Service
@RequiredArgsConstructor
public class SportService extends ServiceImpl<SportRecordMapper, SportRecord> {

    /** 单次运动时长上限：6 小时。 */
    private static final int MAX_DURATION_SEC = 6 * 3600;

    private final UserSportMapper userSportMapper;
    private final SportEventOutbox eventOutbox;

    /**
     * 提交运动记录：校验时长与运动归属 -> 落库 -> 事务提交后发送计分事件。
     * 事务边界：记录落库与事件注册在同一事务内，事件在 afterCommit 阶段才发送，避免回滚后误发。
     *
     * @return 新记录 id
     */
    @Transactional
    public Long createRecord(SportRecordFormDTO dto) {
        Long userId = requireUser();
        int duration = dto.getDuration() == null ? 0 : dto.getDuration();
        if (duration <= 0) {
            throw new BizException(ErrorCode.SPORT_DATA_INVALID, "时长必须大于0");
        }
        if (duration > MAX_DURATION_SEC) {
            throw new BizException(ErrorCode.SPORT_DATA_INVALID, "单次运动时长不能超过6小时");
        }
        UserSport userSport = userSportMapper.lockById(dto.getUserSportId());
        String requestId = dto.getRequestId();
        if (requestId != null) {
            if (requestId.isBlank()) throw new BizException(ErrorCode.BAD_REQUEST, "请求号不能为空");
            SportRecord previous = baseMapper.findSubmission(userId, requestId);
            if (previous != null) {
                if (!dto.getUserSportId().equals(previous.getUserSportId()) || previous.getDurationSec() != duration) {
                    throw new BizException(ErrorCode.CONFLICT, "请求号已用于不同的运动记录");
                }
                return previous.getId();
            }
        }
        if (userSport == null || !userId.equals(userSport.getUserId())
                || userSport.getStatus() == null || userSport.getStatus() != 1) {
            throw new BizException(ErrorCode.BAD_REQUEST, "运动类型不存在或已停用");
        }

        SportRecord record = new SportRecord();
        record.setUserId(userId);
        record.setUserSportId(userSport.getId());
        record.setDurationSec(duration);
        save(record);
        if (requestId != null) baseMapper.remember(record, requestId);

        // 事件只带时长，积分服务按“每满 10 分钟 1 分”计算并执行单日上限
        eventOutbox.publishCreated(SportRecordCreatedEvent.builder()
                .eventId(UUID.randomUUID().toString())
                .recordId(record.getId())
                .userId(userId)
                .userSportId(userSport.getId())
                .durationSec(duration)
                .bizDate(LocalDate.now())
                .occurredAt(LocalDateTime.now())
                .build());
        return record.getId();
    }

    /**
     * 分页查询当前用户的运动记录，按提交时间倒序；查询条件为空时不参与过滤。
     */
    public PageDTO<SportRecordVO> pageMyRecords(SportRecordPageQuery query) {
        Long userId = requireUser();
        Page<SportRecord> page = new Page<>(query.pageNo(), query.pageSize());
        lambdaQuery()
                .eq(SportRecord::getUserId, userId)
                .eq(query.getUserSportId() != null, SportRecord::getUserSportId, query.getUserSportId())
                .ge(query.getBeginTime() != null, SportRecord::getCreateTime, query.getBeginTime())
                .le(query.getEndTime() != null, SportRecord::getCreateTime, query.getEndTime())
                .orderByDesc(SportRecord::getCreateTime)
                .orderByDesc(SportRecord::getId)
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
        return toVO(record, userSportNameMap(List.of(record)));
    }

    /**
     * 删除本人运动记录：物理删除，并在事务提交后通知积分服务扣回该记录产生的积分。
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
        removeById(id);
        // 业务日期取提交日，积分服务按原流水日期冲减当日积分
        eventOutbox.publishInvalidated(SportRecordInvalidatedEvent.builder()
                .eventId(UUID.randomUUID().toString())
                .recordId(record.getId())
                .userId(userId)
                .bizDate(record.getCreateTime() == null ? LocalDate.now() : record.getCreateTime().toLocalDate())
                .reason("用户删除运动记录")
                .occurredAt(LocalDateTime.now())
                .build());
    }

    /**
     * 管理端分页查询全部用户的运动记录，按提交时间倒序。
     * 注意：不加用户隔离，调用方必须是管理员（由网关 /api/admin/** 角色校验保证）。
     */
    public PageDTO<SportRecordVO> pageAdminRecords(AdminRecordPageQuery query) {
        Page<SportRecord> page = new Page<>(query.pageNo(), query.pageSize());
        lambdaQuery()
                .eq(query.getUserId() != null, SportRecord::getUserId, query.getUserId())
                .eq(query.getUserSportId() != null, SportRecord::getUserSportId, query.getUserSportId())
                .ge(query.getBeginTime() != null, SportRecord::getCreateTime, query.getBeginTime())
                .le(query.getEndTime() != null, SportRecord::getCreateTime, query.getEndTime())
                .orderByDesc(SportRecord::getCreateTime)
                .orderByDesc(SportRecord::getId)
                .page(page);
        return toPageDTO(page);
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
     * 分页结果转 PageDTO：一次性取自定义运动名映射，避免逐条查询。
     */
    private PageDTO<SportRecordVO> toPageDTO(Page<SportRecord> page) {
        Map<Long, String> names = userSportNameMap(page.getRecords());
        List<SportRecordVO> list = page.getRecords().stream()
                .map(record -> toVO(record, names))
                .toList();
        return PageDTO.of(page.getTotal(), page.getPages(), list);
    }

    /**
     * 构建自定义运动 id -> 名称的映射；已停用的也一并查出，保证历史记录仍显示原名。
     */
    private Map<Long, String> userSportNameMap(List<SportRecord> records) {
        Set<Long> ids = records.stream()
                .map(SportRecord::getUserSportId)
                .filter(Objects::nonNull)
                .collect(Collectors.toSet());
        if (ids.isEmpty()) {
            return Map.of();
        }
        return userSportMapper.selectBatchIds(ids).stream()
                .collect(Collectors.toMap(UserSport::getId, UserSport::getName, (a, b) -> a));
    }

    /**
     * 记录实体转视图对象：补齐运动名称，时长单位保持秒，提交时间直接取 createTime。
     */
    private SportRecordVO toVO(SportRecord record, Map<Long, String> names) {
        SportRecordVO vo = new SportRecordVO();
        vo.setId(record.getId());
        vo.setUserId(record.getUserId());
        vo.setUserSportId(record.getUserSportId());
        vo.setSportName(names.getOrDefault(record.getUserSportId(), "已删除的运动"));
        vo.setDuration(record.getDurationSec());
        vo.setSubmitTime(record.getCreateTime());
        return vo;
    }
}
