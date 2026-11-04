package com.yuedong.product.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.toolkit.IdWorker;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.product.domain.dto.OrderCreateDTO;
import com.yuedong.product.domain.dto.OrderQuery;
import com.yuedong.product.domain.entity.Coupon;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.SportOrder;
import com.yuedong.product.domain.entity.SportOrderItem;
import com.yuedong.product.domain.entity.UserCoupon;
import com.yuedong.product.domain.vo.OrderItemVO;
import com.yuedong.product.domain.vo.OrderVO;
import com.yuedong.product.mapper.CouponMapper;
import com.yuedong.product.mapper.ProductMapper;
import com.yuedong.product.mapper.SportOrderItemMapper;
import com.yuedong.product.mapper.SportOrderMapper;
import com.yuedong.product.mapper.UserCouponMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ThreadLocalRandom;
import java.util.stream.Collectors;

@Slf4j
@Service
@RequiredArgsConstructor
public class OrderService {

    private final ProductMapper productMapper;
    private final CouponMapper couponMapper;
    private final UserCouponMapper userCouponMapper;
    private final SportOrderMapper orderMapper;
    private final SportOrderItemMapper orderItemMapper;
    private final CouponService couponService;

    @Transactional
    public OrderVO create(OrderCreateDTO dto) {
        Long userId = requireUser();
        SportOrder existed = orderMapper.selectOne(new LambdaQueryWrapper<SportOrder>()
                .eq(SportOrder::getUserId, userId)
                .eq(SportOrder::getRequestId, dto.getRequestId()));
        if (existed != null) {
            return toVO(existed, itemsOf(existed.getId()));
        }

        Product product = productMapper.selectById(dto.getProductId());
        if (product == null || product.getStatus() == null || product.getStatus() != 1) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在或已下架");
        }
        int quantity = dto.getQuantity() == null || dto.getQuantity() < 1 ? 1 : dto.getQuantity();
        int total = product.getPrice() * quantity;

        int discount = 0;
        Long userCouponId = dto.getUserCouponId();
        Long usedCouponId = null;
        if (userCouponId != null) {
            UserCoupon userCoupon = userCouponMapper.selectById(userCouponId);
            if (userCoupon == null || !userId.equals(userCoupon.getUserId())
                    || userCoupon.getStatus() == null || userCoupon.getStatus() != 1) {
                throw new BizException(ErrorCode.CONFLICT, "优惠券不可用");
            }
            LocalDateTime now = LocalDateTime.now();
            if (userCoupon.getTermBeginTime() != null && now.isBefore(userCoupon.getTermBeginTime())
                    || userCoupon.getTermEndTime() != null && now.isAfter(userCoupon.getTermEndTime())) {
                throw new BizException(ErrorCode.CONFLICT, "优惠券已过期");
            }
            Coupon coupon = couponMapper.selectById(userCoupon.getCouponId());
            if (coupon == null) {
                throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在");
            }
            usedCouponId = coupon.getId();
            discount = couponService.calculateDiscount(coupon, total);
        }

        // 先扣库存，失败则直接结束；事务会回滚后续操作
        int stockChanged = productMapper.decrStock(product.getId(), quantity);
        if (stockChanged == 0) {
            throw new BizException(ErrorCode.CONFLICT, "商品库存不足");
        }

        int payAmount = Math.max(total - discount, 0);
        SportOrder order = new SportOrder();
        order.setId(IdWorker.getId());
        order.setOrderNo(orderNo());
        order.setRequestId(dto.getRequestId());
        order.setUserId(userId);
        order.setTotalAmount(total);
        order.setDiscountAmount(discount);
        order.setPayAmount(payAmount);
        order.setCouponIds(userCouponId == null ? null : String.valueOf(userCouponId));
        order.setStatus(0);
        orderMapper.insert(order);

        SportOrderItem item = new SportOrderItem();
        item.setOrderId(order.getId());
        item.setProductId(product.getId());
        item.setProductName(product.getName());
        item.setProductCover(product.getCoverUrl());
        item.setPrice(product.getPrice());
        item.setQuantity(quantity);
        item.setDiscountAmount(discount);
        item.setRealAmount(payAmount);
        orderItemMapper.insert(item);

        if (userCouponId != null) {
            UserCoupon update = new UserCoupon();
            update.setId(userCouponId);
            update.setStatus(2);
            update.setUsedTime(LocalDateTime.now());
            userCouponMapper.updateById(update);
            if (usedCouponId != null) {
                couponMapper.incrUsedNum(usedCouponId, 1);
            }
        }
        return toVO(order, List.of(item));
    }

    @Transactional
    public void cancel(Long orderId) {
        Long userId = requireUser();
        SportOrder order = orderMapper.selectById(orderId);
        if (order == null || !userId.equals(order.getUserId())) {
            throw new BizException(ErrorCode.NOT_FOUND, "订单不存在");
        }
        if (order.getStatus() != null && order.getStatus() == 2) {
            return;
        }
        if (order.getStatus() == null || order.getStatus() != 0) {
            throw new BizException(ErrorCode.CONFLICT, "当前订单状态不允许取消");
        }
        cancelInternal(order);
    }

    /**
     * 每 5 分钟清理超过 30 分钟未支付的订单。
     */
    @Scheduled(fixedDelay = 300_000)
    public void cancelTimeoutOrders() {
        LocalDateTime deadline = LocalDateTime.now().minusMinutes(30);
        List<SportOrder> orders = orderMapper.selectList(new LambdaQueryWrapper<SportOrder>()
                .eq(SportOrder::getStatus, 0)
                .lt(SportOrder::getCreateTime, deadline)
                .last("limit 100"));
        for (SportOrder order : orders) {
            try {
                cancelInternal(order);
            } catch (Exception e) {
                log.error("超时订单取消失败，orderId={}", order.getId(), e);
            }
        }
    }

    private void cancelInternal(SportOrder order) {
        if (order == null || order.getStatus() == null || order.getStatus() != 0) {
            return;
        }
        LocalDateTime now = LocalDateTime.now();
        orderMapper.update(null, new LambdaUpdateWrapper<SportOrder>()
                .set(SportOrder::getStatus, 2)
                .set(SportOrder::getCloseTime, now)
                .eq(SportOrder::getId, order.getId())
                .eq(SportOrder::getStatus, 0));
        for (SportOrderItem item : itemsOf(order.getId())) {
            productMapper.incrStock(item.getProductId(), item.getQuantity() == null ? 1 : item.getQuantity());
        }
        if (org.springframework.util.StringUtils.hasText(order.getCouponIds())) {
            try {
                Long userCouponId = Long.valueOf(order.getCouponIds());
                UserCoupon uc = userCouponMapper.selectById(userCouponId);
                if (uc != null && uc.getStatus() != null && uc.getStatus() == 2) {
                    userCouponMapper.update(null, new LambdaUpdateWrapper<UserCoupon>()
                            .set(UserCoupon::getStatus, 1)
                            .set(UserCoupon::getUsedTime, null)
                            .eq(UserCoupon::getId, userCouponId));
                    couponMapper.decrUsedNum(uc.getCouponId(), 1);
                }
            } catch (Exception e) {
                log.warn("取消订单退还优惠券失败，orderId={}, couponIds={}", order.getId(), order.getCouponIds(), e);
            }
        }
    }

    public OrderVO pay(Long orderId) {
        Long userId = requireUser();
        SportOrder order = orderMapper.selectById(orderId);
        if (order == null || !userId.equals(order.getUserId())) {
            throw new BizException(ErrorCode.NOT_FOUND, "订单不存在");
        }
        if (order.getStatus() != null && order.getStatus() == 1) {
            return toVO(order, itemsOf(order.getId()));
        }
        if (order.getStatus() == null || order.getStatus() != 0) {
            throw new BizException(ErrorCode.CONFLICT, "订单状态不允许支付");
        }
        SportOrder update = new SportOrder();
        update.setId(orderId);
        update.setStatus(1);
        update.setPayTime(LocalDateTime.now());
        update.setUpdateTime(LocalDateTime.now());
        orderMapper.updateById(update);
        order.setStatus(1);
        order.setPayTime(update.getPayTime());
        return toVO(order, itemsOf(order.getId()));
    }

    public PageDTO<OrderVO> page(OrderQuery query) {
        Long userId = requireUser();
        Page<SportOrder> page = new Page<>(query.pageNo(), query.pageSize());
        orderMapper.selectPage(page, new LambdaQueryWrapper<SportOrder>()
                .eq(SportOrder::getUserId, userId)
                .eq(query.getStatus() != null, SportOrder::getStatus, query.getStatus())
                .orderByDesc(SportOrder::getCreateTime));
        Map<Long, List<SportOrderItem>> itemMap = page.getRecords().isEmpty()
                ? Map.of()
                : orderItemMapper.selectList(new LambdaQueryWrapper<SportOrderItem>()
                        .in(SportOrderItem::getOrderId, page.getRecords().stream().map(SportOrder::getId).toList()))
                .stream().collect(Collectors.groupingBy(SportOrderItem::getOrderId));
        List<OrderVO> list = page.getRecords().stream()
                .map(o -> toVO(o, itemMap.getOrDefault(o.getId(), List.of())))
                .toList();
        return PageDTO.of(page.getTotal(), page.getPages(), list);
    }

    public OrderVO detail(Long orderId) {
        Long userId = requireUser();
        SportOrder order = orderMapper.selectById(orderId);
        if (order == null || !userId.equals(order.getUserId())) {
            throw new BizException(ErrorCode.NOT_FOUND, "订单不存在");
        }
        return toVO(order, itemsOf(orderId));
    }

    private List<SportOrderItem> itemsOf(Long orderId) {
        return orderItemMapper.selectList(new LambdaQueryWrapper<SportOrderItem>()
                .eq(SportOrderItem::getOrderId, orderId));
    }

    private OrderVO toVO(SportOrder order, List<SportOrderItem> items) {
        OrderVO vo = new OrderVO();
        vo.setId(order.getId());
        vo.setOrderNo(order.getOrderNo());
        vo.setTotalAmount(order.getTotalAmount());
        vo.setDiscountAmount(order.getDiscountAmount());
        vo.setPayAmount(order.getPayAmount());
        vo.setStatus(order.getStatus());
        vo.setCreateTime(order.getCreateTime());
        vo.setPayTime(order.getPayTime());
        vo.setItems(items.stream().map(this::toItemVO).toList());
        return vo;
    }

    private OrderItemVO toItemVO(SportOrderItem item) {
        OrderItemVO vo = new OrderItemVO();
        vo.setProductId(item.getProductId());
        vo.setProductName(item.getProductName());
        vo.setProductCover(item.getProductCover());
        vo.setPrice(item.getPrice());
        vo.setQuantity(item.getQuantity());
        vo.setDiscountAmount(item.getDiscountAmount());
        vo.setRealAmount(item.getRealAmount());
        return vo;
    }

    private String orderNo() {
        return "YD" + System.currentTimeMillis()
                + String.format("%04d", ThreadLocalRandom.current().nextInt(10000));
    }

    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }
}
