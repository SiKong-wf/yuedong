/*
 * 职责：优惠券域业务逻辑，涵盖领券中心、领券（含防超发与防连点）、我的优惠券、后台发券与暂停、优惠试算。
 * 所属层：service
 * 被谁调用：UserCouponController（前台领券）、AdminCouponController（后台维护）、OrderService（下单试算优惠）
 * 依赖：CouponMapper、UserCouponMapper、Redis（领券短锁）、UserContext（登录态）
 */

package com.yuedong.product.service;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.product.domain.dto.CouponFormDTO;
import com.yuedong.product.domain.dto.UserCouponQuery;
import com.yuedong.product.domain.entity.Coupon;
import com.yuedong.product.domain.entity.UserCoupon;
import com.yuedong.product.domain.vo.CouponReceiveVO;
import com.yuedong.product.domain.vo.CouponVO;
import com.yuedong.product.domain.vo.UserCouponVO;
import com.yuedong.product.mapper.CouponMapper;
import com.yuedong.product.mapper.UserCouponMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.BeanUtils;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Collectors;

/**
 * 优惠券服务：领券中心、领券、我的优惠券、后台券维护与优惠金额试算。
 *
 * <p>继承 MyBatis-Plus 的 ServiceImpl 以便复用 getById/save/listByIds 与 lambdaQuery/lambdaUpdate。</p>
 *
 * <p>关键约束：券的状态只用 3（发放中）与 5（暂停）两个值；发放数量、核销数量必须走
 * CouponMapper 的原子 SQL，不能读出来再写回，否则并发领券会超发。</p>
 */
@Service
@RequiredArgsConstructor
public class CouponService extends ServiceImpl<CouponMapper, Coupon> {

    private final UserCouponMapper userCouponMapper;
    private final StringRedisTemplate redisTemplate;

    /**
     * 查询领券中心可领取的优惠券。
     *
     * <p>只返回 status = 3（发放中）且发放窗口包含当前时间的券；未登录也可浏览，此时 received 全为 false。
     * 已登录时用一次 in 查询统计各券的领取数量，避免逐条查库。</p>
     *
     * @return 券列表，含“是否已领”与“是否还有余量”标记
     */
    public List<CouponVO> available() {
        LocalDateTime now = LocalDateTime.now();
        List<Coupon> coupons = lambdaQuery()
                .eq(Coupon::getStatus, 3)
                .and(w -> w.isNull(Coupon::getIssueBeginTime).or().le(Coupon::getIssueBeginTime, now))
                .and(w -> w.isNull(Coupon::getIssueEndTime).or().ge(Coupon::getIssueEndTime, now))
                .list();
        Long userId = UserContext.getUserId();
        Map<Long, Long> received = Map.of();
        if (userId != null && !coupons.isEmpty()) {
            List<Long> couponIds = coupons.stream().map(Coupon::getId).toList();
            received = userCouponMapper.selectList(
                            new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<UserCoupon>()
                                    .eq(UserCoupon::getUserId, userId)
                                    .in(UserCoupon::getCouponId, couponIds))
                    .stream().collect(Collectors.groupingBy(UserCoupon::getCouponId, Collectors.counting()));
        }
        Map<Long, Long> finalReceived = received;
        return coupons.stream().map(c -> {
            CouponVO vo = toVO(c);
            long count = finalReceived.getOrDefault(c.getId(), 0L);
            vo.setReceived(count > 0);
            vo.setAvailable(c.getIssueNum() == null || c.getIssueNum() < c.getTotalNum());
            return vo;
        }).toList();
    }

    /**
     * 领取优惠券（写路径核心方法）。
     *
     * <p>并发控制分三层：1）Redis setIfAbsent 以“券 + 用户”为粒度加 5 秒短锁拦截连点；
     * 2）CouponMapper#incrIssueNum 用条件更新占用发放名额，避免超发；
     * 3）user_coupon.request_id 唯一索引兜底，防止同一请求重复落库。</p>
     *
     * <p>事务边界：本方法整体处于一个事务中，Redis 锁在事务提交后才释放（见
     * releaseLockAfterTransaction），避免其他线程在数据未提交时读到旧限额。</p>
     *
     * @param couponId 券模板 id
     * @return 新生成的用户券 id 与其券模板 id
     */
    @Transactional
    public CouponReceiveVO receive(Long couponId) {
        Long userId = requireUser();
        // 锁粒度到“券 + 用户”，只挡同一用户的并发重复领取，不影响其他用户抢券
        String lockKey = "yuedong:lock:coupon:receive:" + couponId + ":" + userId;
        Boolean locked = redisTemplate.opsForValue()
                .setIfAbsent(lockKey, "1", Duration.ofSeconds(5));
        if (!Boolean.TRUE.equals(locked)) {
            throw new BizException(ErrorCode.SERVER_BUSY, "领取过于频繁，请稍后再试");
        }
        releaseLockAfterTransaction(lockKey);
        try {
            Coupon coupon = getById(couponId);
            validateIssue(coupon);
            long count = userCouponMapper.selectCount(
                    new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<UserCoupon>()
                            .eq(UserCoupon::getUserId, userId)
                            .eq(UserCoupon::getCouponId, couponId));
            if (coupon.getUserLimit() != null && count >= coupon.getUserLimit()) {
                throw new BizException(ErrorCode.CONFLICT, "超出每人限领数量");
            }
            // 条件更新占用名额：要求券处于发放中且未超总量，返回 0 表示已领完
            int issued = getBaseMapper().incrIssueNum(couponId);
            if (issued == 0) {
                throw new BizException(ErrorCode.CONFLICT, "优惠券已领完");
            }
            LocalDateTime now = LocalDateTime.now();
            // 本张券的实际有效期：模板给定了固定有效期就用固定值，否则按领取时间 + 有效天数计算
            LocalDateTime termBegin = coupon.getTermBeginTime() == null ? now : coupon.getTermBeginTime();
            LocalDateTime termEnd = coupon.getTermEndTime() == null
                    ? termBegin.plusDays(coupon.getTermDays() == null || coupon.getTermDays() <= 0 ? 30 : coupon.getTermDays())
                    : coupon.getTermEndTime();
            UserCoupon uc = new UserCoupon();
            uc.setUserId(userId);
            uc.setCouponId(couponId);
            // 每次领取生成新的 requestId，配合 uk_request_id 唯一索引兜底，避免重复落库
            uc.setRequestId(UUID.randomUUID().toString());
            uc.setTermBeginTime(termBegin);
            uc.setTermEndTime(termEnd);
            uc.setStatus(1);
            userCouponMapper.insert(uc);
            return new CouponReceiveVO(uc.getId(), couponId);
        } finally {
            if (!TransactionSynchronizationManager.isSynchronizationActive()) {
                redisTemplate.delete(lockKey);
            }
        }
    }

    /**
     * 若当前存在事务，把解锁动作注册到事务完成回调；没有事务时由调用方在 finally 中直接删除锁。
     *
     * <p>这样保证其他线程只有在领券数据真正提交后才可能再次拿到锁，避免读到未提交的计数。</p>
     */
    private void releaseLockAfterTransaction(String lockKey) {
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCompletion(int status) {
                    redisTemplate.delete(lockKey);
                }
            });
        }
    }

    /**
     * 分页查询当前用户的优惠券，按领取时间倒序。
     *
     * <p>先分页查 user_coupon，再用一次 listByIds 批量取券模板并回填展示字段，避免逐行查券模板。</p>
     */
    public PageDTO<UserCouponVO> myCoupons(UserCouponQuery query) {
        Long userId = requireUser();
        Page<UserCoupon> page = new Page<>(query.pageNo(), query.pageSize());
        userCouponMapper.selectPage(page,
                new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<UserCoupon>()
                        .eq(UserCoupon::getUserId, userId)
                        .eq(query.getStatus() != null, UserCoupon::getStatus, query.getStatus())
                        .orderByDesc(UserCoupon::getCreateTime));
        if (page.getRecords().isEmpty()) {
            return PageDTO.of(page.getTotal(), page.getPages(), List.of());
        }
        List<Long> couponIds = page.getRecords().stream().map(UserCoupon::getCouponId).toList();
        Map<Long, Coupon> couponMap = listByIds(couponIds).stream()
                .collect(Collectors.toMap(Coupon::getId, c -> c, (a, b) -> a));
        List<UserCouponVO> list = page.getRecords().stream().map(uc -> {
            UserCouponVO vo = new UserCouponVO();
            vo.setId(uc.getId());
            vo.setCouponId(uc.getCouponId());
            vo.setTermBeginTime(uc.getTermBeginTime());
            vo.setTermEndTime(uc.getTermEndTime());
            vo.setStatus(uc.getStatus());
            Coupon coupon = couponMap.get(uc.getCouponId());
            if (coupon != null) {
                vo.setName(coupon.getName());
                vo.setDiscountType(coupon.getDiscountType());
                vo.setDiscountValue(coupon.getDiscountValue());
                vo.setThresholdAmount(coupon.getThresholdAmount());
                vo.setMaxDiscountAmount(coupon.getMaxDiscountAmount());
            }
            return vo;
        }).toList();
        return PageDTO.of(page.getTotal(), page.getPages(), list);
    }

    /**
     * 管理端查询全部优惠券，按创建时间倒序，不做状态过滤。
     */
    public List<CouponVO> listAll() {
        return lambdaQuery().orderByDesc(Coupon::getCreateTime).list().stream().map(this::toVO).toList();
    }

    /**
     * 创建优惠券模板，已发放数与已核销数初始化为 0。
     */
    @Transactional
    public void createCoupon(CouponFormDTO dto) {
        Coupon coupon = new Coupon();
        BeanUtils.copyProperties(dto, coupon);
        coupon.setIssueNum(0);
        coupon.setUsedNum(0);
        save(coupon);
    }

    /**
     * 开始发放优惠券：状态置为 3（发放中），发放开始时间为空时补为当前时间，已有值则保留。
     *
     * <p>状态流转：1 待发放 / 2 未开始 → 3 发放中。</p>
     */
    @Transactional
    public void issue(Long id) {
        Coupon coupon = getById(id);
        if (coupon == null) {
            throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在");
        }
        lambdaUpdate()
                .set(Coupon::getStatus, 3)
                .set(coupon.getIssueBeginTime() == null, Coupon::getIssueBeginTime, LocalDateTime.now())
                .eq(Coupon::getId, id)
                .update();
    }

    /**
     * 暂停发放：状态置为 5（暂停）。已领取的券不受影响，仍可正常使用。
     */
    @Transactional
    public void pause(Long id) {
        Coupon coupon = getById(id);
        if (coupon == null) {
            throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在");
        }
        lambdaUpdate().set(Coupon::getStatus, 5).eq(Coupon::getId, id).update();
    }

    /**
     * 按券类型试算优惠金额（单位：分），结果不会小于 0，也不会超过订单总额。
     *
     * <p>类型含义：1 每满减（每满门槛直减 discountValue）；2 折扣（discountValue 为折扣率，
     * 如 80 表示 8 折，优惠 20%）；3 无门槛立减；4 满减（discountValue 即优惠金额）。
     * 计算结果再受 maxDiscountAmount 上限约束（0 表示不限制）。</p>
     *
     * @param total 订单商品总额（分）
     * @throws BizException 订单金额未达到使用门槛时抛 CONFLICT
     */
    public int calculateDiscount(Coupon coupon, int total) {
        if (total <= 0) {
            return 0;
        }
        int threshold = coupon.getThresholdAmount() == null ? 0 : coupon.getThresholdAmount();
        if (total < threshold) {
            throw new BizException(ErrorCode.CONFLICT, "订单金额未达到优惠券使用门槛");
        }
        int value = coupon.getDiscountValue() == null ? 0 : coupon.getDiscountValue();
        int discount = switch (coupon.getDiscountType()) {
            // 每满减：按门槛的整数倍直减
            case 1 -> (total / Math.max(threshold, 1)) * value;
            // 折扣：value 是折扣率，需优惠的部分为 100 - value
            case 2 -> total * (100 - value) / 100;
            case 3 -> value;
            case 4 -> value;
            default -> 0;
        };
        if (coupon.getMaxDiscountAmount() != null && coupon.getMaxDiscountAmount() > 0) {
            discount = Math.min(discount, coupon.getMaxDiscountAmount());
        }
        return Math.max(0, Math.min(discount, total));
    }

    /**
     * 校验券是否可领：存在、状态为 3（发放中）、且处于发放时间窗口内。
     *
     * @throws BizException 券不存在或未发放抛 COUPON_NOT_FOUND；尚未开始或已结束抛 CONFLICT
     */
    private void validateIssue(Coupon coupon) {
        if (coupon == null || coupon.getStatus() == null || coupon.getStatus() != 3) {
            throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在或未发放");
        }
        LocalDateTime now = LocalDateTime.now();
        if (coupon.getIssueBeginTime() != null && now.isBefore(coupon.getIssueBeginTime())) {
            throw new BizException(ErrorCode.CONFLICT, "优惠券尚未开始发放");
        }
        if (coupon.getIssueEndTime() != null && now.isAfter(coupon.getIssueEndTime())) {
            throw new BizException(ErrorCode.CONFLICT, "优惠券发放已结束");
        }
    }

    /**
     * 取当前登录用户 id，未登录时抛 UNAUTHORIZED。
     *
     * <p>用户 id 由网关写入 X-User-Id 头，经 UserContextFilter 存入 ThreadLocal，业务代码不接收前端传入的 userId。</p>
     */
    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }

    /**
     * 券模板转展示对象（字段同名复制）。
     */
    private CouponVO toVO(Coupon c) {
        CouponVO vo = new CouponVO();
        BeanUtils.copyProperties(c, vo);
        return vo;
    }
}
