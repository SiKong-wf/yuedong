/*
 * 职责：订单域业务逻辑，负责下单（扣库存 + 核销优惠券）、模拟支付、取消与超时关单、订单查询。
 * 所属层：service（含定时任务）
 * 被谁调用：OrderController（用户操作）、Spring 调度线程（cancelTimeoutOrders 每 5 分钟执行）
 * 依赖：ProductMapper、CouponMapper、UserCouponMapper、SportOrderMapper、SportOrderItemMapper、CouponService、ProductListCacheService、ProductCacheService、CacheEvictionSupport
 */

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
import com.yuedong.product.mapper.SeckillProductMapper;
import com.yuedong.product.mapper.SportOrderItemMapper;
import com.yuedong.product.mapper.SportOrderMapper;
import com.yuedong.product.mapper.UserCouponMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * 订单服务：下单、模拟支付、取消、订单查询，以及超时未支付关单的定时任务。
 *
 * <p>状态机：0 待支付 → 1 已支付（pay），0 待支付 → 2 已取消（cancel 或超时关单）。
 * 所有状态变更都以“当前状态 = 0”为前提，保证库存回补与优惠券退还最多执行一次。</p>
 *
 * <p>关键约束：库存、销量、优惠券核销数一律通过 Mapper 的原子 SQL 变更；
 * 下单与取消在事务内完成，定时任务按游标分批并在独立事务内逐单处理，单笔失败回滚且不阻塞后续订单。</p>
 */
@Slf4j
@Service
public class OrderService {

    public static int checkedTotal(int unitPrice, int quantity) {
        long total = (long) unitPrice * quantity;
        if (unitPrice < 0 || quantity <= 0 || total > Integer.MAX_VALUE) {
            throw new BizException(ErrorCode.BAD_REQUEST, "订单金额超出支持范围，请调整数量");
        }
        return (int) total;
    }

    private static final int TIMEOUT_BATCH_SIZE = 100;
    private static final int MAX_TIMEOUT_BATCHES = 20;

    private final ProductMapper productMapper;
    private final SeckillProductMapper seckillProductMapper;
    private final CouponMapper couponMapper;
    private final UserCouponMapper userCouponMapper;
    private final SportOrderMapper orderMapper;
    private final SportOrderItemMapper orderItemMapper;
    private final CouponService couponService;
    private final ProductListCacheService productListCacheService;
    private final ProductCacheService productCacheService;
    private final SeckillCacheService seckillCacheService;
    private final CacheEvictionSupport cacheEvictionSupport;
    private final TransactionTemplate transactionTemplate;

    public OrderService(ProductMapper productMapper,
                        SeckillProductMapper seckillProductMapper,
                        CouponMapper couponMapper,
                        UserCouponMapper userCouponMapper,
                        SportOrderMapper orderMapper,
                        SportOrderItemMapper orderItemMapper,
                        CouponService couponService,
                        ProductListCacheService productListCacheService,
                        ProductCacheService productCacheService,
                        SeckillCacheService seckillCacheService,
                        CacheEvictionSupport cacheEvictionSupport) {
        this(productMapper, seckillProductMapper, couponMapper, userCouponMapper, orderMapper,
                orderItemMapper, couponService, productListCacheService, productCacheService,
                seckillCacheService, cacheEvictionSupport, null);
    }

    @Autowired
    public OrderService(ProductMapper productMapper,
                        SeckillProductMapper seckillProductMapper,
                        CouponMapper couponMapper,
                        UserCouponMapper userCouponMapper,
                        SportOrderMapper orderMapper,
                        SportOrderItemMapper orderItemMapper,
                        CouponService couponService,
                        ProductListCacheService productListCacheService,
                        ProductCacheService productCacheService,
                        SeckillCacheService seckillCacheService,
                        CacheEvictionSupport cacheEvictionSupport,
                        @Autowired(required = false) TransactionTemplate transactionTemplate) {
        this.productMapper = productMapper;
        this.seckillProductMapper = seckillProductMapper;
        this.couponMapper = couponMapper;
        this.userCouponMapper = userCouponMapper;
        this.orderMapper = orderMapper;
        this.orderItemMapper = orderItemMapper;
        this.couponService = couponService;
        this.productListCacheService = productListCacheService;
        this.productCacheService = productCacheService;
        this.seckillCacheService = seckillCacheService;
        this.cacheEvictionSupport = cacheEvictionSupport;
        this.transactionTemplate = transactionTemplate;
    }

    /**
     * 创建订单（下单主流程）。
     *
     * <p>步骤：幂等检查 → 校验商品与优惠券 → 扣减库存 → 写订单与明细 → 核销优惠券。
     * 整个方法在一个事务内，任一步抛异常都会整体回滚，包括已执行的库存扣减。</p>
     *
     * <p>幂等：先按 (userId, requestId) 查已有订单，命中则直接返回；并发下由 sport_order 的
     * uk_request_id 唯一索引兜底。</p>
     *
     * @return 订单视图，status = 0（待支付）
     * @throws BizException 商品不存在或已下架抛 PRODUCT_NOT_FOUND；优惠券不可用/过期、库存不足抛 CONFLICT
     */
    @Transactional
    public OrderVO create(OrderCreateDTO dto) {
        Long userId = requireUser();
        SportOrder existed = orderMapper.selectOne(new LambdaQueryWrapper<SportOrder>()
                .eq(SportOrder::getUserId, userId)
                .eq(SportOrder::getRequestId, dto.getRequestId()));
        // 幂等命中：同一 requestId 直接返回首次创建的订单，不再重复扣库存
        if (existed != null) {
            List<SportOrderItem> items = itemsOf(existed.getId());
            if (existed.getSeckillId() != null || items.size() != 1
                    || !dto.getProductId().equals(items.get(0).getProductId())
                    || !java.util.Objects.equals(dto.getQuantity(), items.get(0).getQuantity())
                    || !java.util.Objects.equals(java.util.Objects.toString(dto.getUserCouponId(), null), existed.getCouponIds())) {
                throw new BizException(ErrorCode.CONFLICT, "请求号已用于不同订单");
            }
            return toVO(existed, items);
        }

        Product product = productMapper.selectById(dto.getProductId());
        if (product == null || product.getStatus() == null || product.getStatus() != 1) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在或已下架");
        }
        int quantity = dto.getQuantity() == null || dto.getQuantity() < 1 ? 1 : dto.getQuantity();
        int total = checkedTotal(product.getPrice(), quantity);

        int discount = 0;
        Long userCouponId = dto.getUserCouponId();
        Long usedCouponId = null;
        // 校验用户券：必须属于本人、状态为 1（未使用），且在有效期内，再按券规则试算优惠
        if (userCouponId != null) {
            UserCoupon userCoupon = userCouponMapper.selectById(userCouponId);
            if (userCoupon == null || !userId.equals(userCoupon.getUserId())
                    || userCoupon.getStatus() == null || userCoupon.getStatus() != 1) {
                throw new BizException(ErrorCode.CONFLICT, "优惠券不可用");
            }
            LocalDateTime now = LocalDateTime.now();
            if (userCoupon.getTermBeginTime() != null && now.isBefore(userCoupon.getTermBeginTime())) {
                throw new BizException(ErrorCode.CONFLICT, "优惠券尚未生效");
            }
            if (userCoupon.getTermEndTime() != null && now.isAfter(userCoupon.getTermEndTime())) {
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
        long generatedOrderId = IdWorker.getId();
        order.setId(generatedOrderId);
        // 订单号基于唯一雪花主键派生（YD + orderId），天然无碰撞
        order.setOrderNo(orderNo(generatedOrderId));
        order.setRequestId(dto.getRequestId());
        order.setUserId(userId);
        order.setTotalAmount(total);
        order.setDiscountAmount(discount);
        order.setPayAmount(payAmount);
        order.setCouponIds(userCouponId == null ? null : String.valueOf(userCouponId));
        // 初始状态 0 待支付；couponIds 记录本次使用的用户券 id（当前一次下单最多使用一张）
        order.setStatus(0);
        order.setCreateTime(LocalDateTime.now());
        order.setExpireAt(order.getCreateTime().plusMinutes(30));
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

        // 条件核销用户券：status 1 → 2 并记录使用时间，防同一张券并发下多单；核销成功再累加模板已使用数
        if (userCouponId != null) {
            int couponUpdated = userCouponMapper.update(null, new LambdaUpdateWrapper<UserCoupon>()
                    .set(UserCoupon::getStatus, 2)
                    .set(UserCoupon::getUsedTime, LocalDateTime.now())
                    .eq(UserCoupon::getId, userCouponId)
                    .eq(UserCoupon::getUserId, userId)
                    .eq(UserCoupon::getStatus, 1));
            if (couponUpdated == 0) {
                throw new BizException(ErrorCode.CONFLICT, "优惠券不可用");
            }
            if (usedCouponId != null) {
                requireChanged(couponMapper.incrUsedNum(usedCouponId, 1));
            }
        }
        cacheEvictionSupport.afterCommit(() -> {
            productCacheService.evictStock(product.getId());
            productListCacheService.evictCategory(product.getCategoryId());
        });
        return toVO(order, List.of(item));
    }

    /**
     * 用户主动取消订单。
     *
     * <p>只允许本人取消；状态为 0（待支付）才可取消，已取消（2）的订单重复调用直接返回成功（幂等），
     * 其他状态抛 CONFLICT。</p>
     */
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
     * 定时关单：每 5 分钟扫描一次，按主键游标分批取消已过付款截止时间仍未支付的订单。
     *
     * <p>每笔订单在独立事务内执行状态扭转、回补库存与退还优惠券，避免半途异常导致状态已取消但漏退库存；
     * 游标推进保证单笔异常订单不会阻塞后续批次。</p>
     */
    @Scheduled(fixedDelay = 300_000)
    public void cancelTimeoutOrders() {
        LocalDateTime deadline = LocalDateTime.now();
        long cursor = 0L;
        for (int batch = 0; batch < MAX_TIMEOUT_BATCHES; batch++) {
            List<SportOrder> orders = orderMapper.selectList(new LambdaQueryWrapper<SportOrder>()
                    .eq(SportOrder::getStatus, 0)
                    .le(SportOrder::getExpireAt, deadline)
                    .gt(SportOrder::getId, cursor)
                    .orderByAsc(SportOrder::getId)
                    .last("limit " + TIMEOUT_BATCH_SIZE));
            if (orders == null || orders.isEmpty()) {
                break;
            }
            for (SportOrder order : orders) {
                cursor = order.getId();
                try {
                    if (transactionTemplate != null) {
                        transactionTemplate.executeWithoutResult(status -> cancelInternal(order));
                    } else {
                        cancelInternal(order);
                    }
                } catch (Exception e) {
                    log.error("超时订单取消失败，orderId={}", order.getId(), e);
                }
            }
            if (orders.size() < TIMEOUT_BATCH_SIZE) {
                break;
            }
        }
    }

    /**
     * 秒杀订单 15 分钟延迟关单入口：仅在订单仍为待支付（0）时关单并立即回补 MySQL 与 Redis 秒杀池。
     */
    @Transactional
    public void closeTimeoutSeckillOrder(Long orderId) {
        if (orderId == null) {
            return;
        }
        SportOrder order = orderMapper.selectById(orderId);
        if (order == null || order.getStatus() == null || order.getStatus() != 0) {
            return;
        }
        if (order.getSeckillId() != null && (order.getExpireAt() == null
                || !order.getExpireAt().isAfter(LocalDateTime.now()))) cancelInternal(order);
    }

    private static void requireChanged(int count) {
        if (count != 1) throw new BizException(ErrorCode.CONFLICT, "库存或优惠券状态异常，事务已回滚");
    }

    /**
     * 取消订单的内部实现，供用户取消与超时关单共用。
     *
     * <p>只有 status = 0 的订单才会继续执行；状态更新带 eq(status, 0) 条件，避免与并发支付互相覆盖。
     * 状态改为 2 之后按明细回补库存与销量，最后把已核销的用户券退回（2 → 1）并回退券模板核销数。</p>
     *
     * 未命中时当前读区分已取消与已付款。退券失败必须回滚。
     */
    private void cancelInternal(SportOrder order) {
        if (order == null || order.getStatus() == null || order.getStatus() != 0) {
            return;
        }
        LocalDateTime now = LocalDateTime.now();
        // 状态 0 → 2，严格校验影响行数为 1，防止手动取消与定时关单并发重复回补库存
        int updated = orderMapper.update(null, new LambdaUpdateWrapper<SportOrder>()
                .set(SportOrder::getStatus, 2)
                .set(SportOrder::getCloseTime, now)
                .eq(SportOrder::getId, order.getId())
                .eq(SportOrder::getStatus, 0));
        if (updated == 0) {
            SportOrder latest = orderMapper.lockById(order.getId());
            if (latest != null && Integer.valueOf(2).equals(latest.getStatus())) return;
            throw new BizException(ErrorCode.CONFLICT, "订单已付款或状态已变更，无法取消");
        }
        // 按订单明细回补库存：秒杀单回补 seckill_product 与 Redis 秒杀池，普通单回补 product 并删缓存
        List<SportOrderItem> items = itemsOf(order.getId());
        if (items.isEmpty()) throw new BizException(ErrorCode.CONFLICT, "订单缺少明细，不能回补库存");
        for (SportOrderItem item : items) {
            int qty = item.getQuantity() == null ? 1 : item.getQuantity();
            if (order.getSeckillId() != null) {
                requireChanged(seckillProductMapper.incrStock(order.getSeckillId(), qty));
                orderMapper.markCancelled(order);
                cacheEvictionSupport.afterCommit(() -> seckillCacheService.clearLocalSoldOut(order.getSeckillId()));
                continue;
            }
            requireChanged(productMapper.incrStock(item.getProductId(), qty));
            cacheEvictionSupport.afterCommit(() -> productCacheService.evictStock(item.getProductId()));
            Product product = productMapper.selectById(item.getProductId());
            if (product != null) {
                cacheEvictionSupport.afterCommit(() -> productListCacheService.evictCategory(product.getCategoryId()));
            }
        }
        // 退还订单使用的用户券：CAS 校验状态 2 → 1 后清空使用时间，成功时才回退券模板核销数量
        if (org.springframework.util.StringUtils.hasText(order.getCouponIds())) {
            Long userCouponId = Long.valueOf(order.getCouponIds());
            UserCoupon uc = userCouponMapper.selectById(userCouponId);
            if (uc == null || !order.getUserId().equals(uc.getUserId())) {
                throw new BizException(ErrorCode.CONFLICT, "原订单优惠券不存在");
            }
            requireChanged(userCouponMapper.update(null, new LambdaUpdateWrapper<UserCoupon>()
                    .set(UserCoupon::getStatus, 1)
                    .set(UserCoupon::getUsedTime, null)
                    .eq(UserCoupon::getId, userCouponId)
                    .eq(UserCoupon::getStatus, 2)));
            requireChanged(couponMapper.decrUsedNum(uc.getCouponId(), 1));
        }
    }

    /**
     * 模拟支付：把待支付订单直接置为已支付，不接入第三方支付渠道。
     *
     * <p>幂等：已支付（1）的订单重复调用直接返回当前订单；非待支付状态抛 CONFLICT。
     * 本方法不加事务注解，只有一条 updateById，单语句本身原子。</p>
     *
     * @return 支付后的订单视图
     */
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
        LocalDateTime now = LocalDateTime.now();
        // CAS 条件更新（仅 status=0 可转为 1），防止与延迟超时关单并发覆盖导致“已退库存却变成已支付”
        int updated = orderMapper.update(null, new LambdaUpdateWrapper<SportOrder>()
                .set(SportOrder::getStatus, 1)
                .set(SportOrder::getPayTime, now)
                .set(SportOrder::getUpdateTime, now)
                .eq(SportOrder::getId, orderId)
                .apply("expire_at > CURRENT_TIMESTAMP(3)")
                .eq(SportOrder::getStatus, 0));
        if (updated == 0) {
            SportOrder latest = orderMapper.lockById(orderId);
            if (latest != null && latest.getStatus() != null && latest.getStatus() == 1) {
                return toVO(latest, itemsOf(latest.getId()));
            }
            throw new BizException(ErrorCode.CONFLICT, "订单已关闭或状态不允许支付");
        }
        order.setStatus(1);
        order.setPayTime(now);
        return toVO(order, itemsOf(order.getId()));
    }

    /**
     * 分页查询当前用户的订单，按创建时间倒序。
     *
     * <p>先按订单 id 集合批量查询全部明细再分组回填，避免逐条订单查明细（N+1）。</p>
     */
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

    /**
     * 查询订单详情。
     *
     * <p>非本人订单与不存在统一返回 NOT_FOUND，避免通过错误码探测他人订单是否存在。</p>
     */
    public OrderVO detail(Long orderId) {
        Long userId = requireUser();
        SportOrder order = orderMapper.selectById(orderId);
        if (order == null || !userId.equals(order.getUserId())) {
            throw new BizException(ErrorCode.NOT_FOUND, "订单不存在");
        }
        return toVO(order, itemsOf(orderId));
    }

    /**
     * 按订单 id 查询全部明细，取消时用于逐行回补库存。
     */
    private List<SportOrderItem> itemsOf(Long orderId) {
        return orderItemMapper.selectList(new LambdaQueryWrapper<SportOrderItem>()
                .eq(SportOrderItem::getOrderId, orderId));
    }

    /**
     * 订单实体 + 明细转订单视图。
     */
    private OrderVO toVO(SportOrder order, List<SportOrderItem> items) {
        OrderVO vo = new OrderVO();
        vo.setId(order.getId());
        vo.setOrderNo(order.getOrderNo());
        vo.setTotalAmount(order.getTotalAmount());
        vo.setDiscountAmount(order.getDiscountAmount());
        vo.setPayAmount(order.getPayAmount());
        vo.setSeckillId(order.getSeckillId());
        vo.setStatus(order.getStatus());
        vo.setCreateTime(order.getCreateTime());
        vo.setPayTime(order.getPayTime());
        vo.setExpireAt(order.getExpireAt());
        vo.setItems(items.stream().map(this::toItemVO).toList());
        return vo;
    }

    /**
     * 订单明细实体转明细视图。
     */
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

    /**
     * 生成订单号：YD + 雪花订单主键 id，确保全局唯一且零碰撞。
     */
    private String orderNo(Long orderId) {
        return "YD" + orderId;
    }

    /**
     * 取当前登录用户 id，未登录时抛 UNAUTHORIZED。
     *
     * <p>用户 id 来自网关透传的 X-User-Id 头，经 UserContextFilter 写入 ThreadLocal。</p>
     */
    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }
}
