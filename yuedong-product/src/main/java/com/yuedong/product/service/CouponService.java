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

@Service
@RequiredArgsConstructor
public class CouponService extends ServiceImpl<CouponMapper, Coupon> {

    private final UserCouponMapper userCouponMapper;
    private final StringRedisTemplate redisTemplate;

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

    @Transactional
    public CouponReceiveVO receive(Long couponId) {
        Long userId = requireUser();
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
            int issued = getBaseMapper().incrIssueNum(couponId);
            if (issued == 0) {
                throw new BizException(ErrorCode.CONFLICT, "优惠券已领完");
            }
            LocalDateTime now = LocalDateTime.now();
            LocalDateTime termBegin = coupon.getTermBeginTime() == null ? now : coupon.getTermBeginTime();
            LocalDateTime termEnd = coupon.getTermEndTime() == null
                    ? termBegin.plusDays(coupon.getTermDays() == null || coupon.getTermDays() <= 0 ? 30 : coupon.getTermDays())
                    : coupon.getTermEndTime();
            UserCoupon uc = new UserCoupon();
            uc.setUserId(userId);
            uc.setCouponId(couponId);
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

    public List<CouponVO> listAll() {
        return lambdaQuery().orderByDesc(Coupon::getCreateTime).list().stream().map(this::toVO).toList();
    }

    @Transactional
    public void createCoupon(CouponFormDTO dto) {
        Coupon coupon = new Coupon();
        BeanUtils.copyProperties(dto, coupon);
        coupon.setIssueNum(0);
        coupon.setUsedNum(0);
        save(coupon);
    }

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

    @Transactional
    public void pause(Long id) {
        Coupon coupon = getById(id);
        if (coupon == null) {
            throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在");
        }
        lambdaUpdate().set(Coupon::getStatus, 5).eq(Coupon::getId, id).update();
    }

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
            case 1 -> (total / Math.max(threshold, 1)) * value;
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

    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }

    private CouponVO toVO(Coupon c) {
        CouponVO vo = new CouponVO();
        BeanUtils.copyProperties(c, vo);
        return vo;
    }
}
