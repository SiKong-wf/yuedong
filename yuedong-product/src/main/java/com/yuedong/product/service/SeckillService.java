/*
 * 职责：秒杀商品域核心业务服务，涵盖后台创建/发布预热/校准预热/下线、零DB前台列表、防穿透校验、纯Redis预扣抢购、MQ 投递与下单结果轮询。
 * 所属层：service（含过期活动自动下线定时任务）
 * 被谁调用：SeckillController、AdminSeckillController、PurchaseRecovery、Spring 调度线程
 * 依赖：SeckillProductMapper、ProductMapper、SportOrderMapper、SportOrderItemMapper、SeckillCacheService、PurchaseLedger、CacheEvictionSupport、RabbitTemplate
 */
package com.yuedong.product.service;

import lombok.RequiredArgsConstructor;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.toolkit.IdWorker;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.product.config.RabbitConfig;
import com.yuedong.product.domain.dto.SeckillFormDTO;
import com.yuedong.product.domain.dto.SeckillOrderDTO;
import com.yuedong.product.domain.dto.SeckillOrderMessage;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.SeckillProduct;
import com.yuedong.product.domain.entity.SportOrder;
import com.yuedong.product.domain.entity.SportOrderItem;
import com.yuedong.product.domain.vo.OrderItemVO;
import com.yuedong.product.domain.vo.OrderVO;
import com.yuedong.product.domain.vo.SeckillOrderResultVO;
import com.yuedong.product.domain.vo.SeckillOrderSubmitVO;
import com.yuedong.product.domain.vo.SeckillProductVO;
import com.yuedong.product.mapper.ProductMapper;
import com.yuedong.product.mapper.SeckillProductMapper;
import com.yuedong.product.mapper.SportOrderItemMapper;
import com.yuedong.product.mapper.SportOrderMapper;
import com.yuedong.product.mq.SeckillMqCallbackRegistrar;
import com.yuedong.product.service.SeckillCacheService.SeckillInfoCache;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Collectors;

@Slf4j
@Service
@RequiredArgsConstructor
public class SeckillService {

    private final SeckillProductMapper seckillProductMapper;
    private final ProductMapper productMapper;
    private final SportOrderMapper orderMapper;
    private final SportOrderItemMapper orderItemMapper;
    private final SeckillCacheService seckillCacheService;
    private final RabbitTemplate rabbitTemplate;
    private final CacheEvictionSupport cacheEvictionSupport;

    private final PurchaseLedger ledger;
    private final PurchaseRequestTokenService tokenService;
    private final SingleFlight<Boolean> rebuildSingleFlight = new SingleFlight<>();

    /**
     * 管理端查询全部秒杀活动（按创建时间倒序）。
     */
    public List<SeckillProductVO> listAdmin() {
        List<SeckillProduct> list = seckillProductMapper.selectList(
                new LambdaQueryWrapper<SeckillProduct>().orderByDesc(SeckillProduct::getCreateTime));
        return toVOList(list, false);
    }

    /**
     * 前台查询进行中的秒杀活动：优先全量走 Redis（active:ids + info + stock + bought），零 DB 读压力，过滤已过期活动。
     */
    public List<SeckillProductVO> listActive() {
        List<Long> activeIds = seckillCacheService.readActiveIds();
        if (activeIds == null) {
            return listActiveFromDb(false);
        }
        if (activeIds.isEmpty()) {
            if (seckillCacheService.isActiveEmptyCached()) {
                return List.of();
            }
            return listActiveFromDb(true);
        }

        Map<Long, SeckillInfoCache> infoMap = seckillCacheService.readInfosBatch(activeIds);
        List<SeckillInfoCache> validInfos = new ArrayList<>(activeIds.size());
        LocalDateTime now = LocalDateTime.now();
        for (Long id : activeIds) {
            SeckillInfoCache info = infoMap.get(id);
            if (info == null) {
                info = loadInfo(id);
            }
            if (info == null || info.getStatus() == null || info.getStatus() != 1
                    || (info.getEndTime() != null && info.getEndTime().isBefore(now))) {
                seckillCacheService.removeFromActiveIds(id);
                continue;
            }
            validInfos.add(info);
        }
        if (validInfos.isEmpty()) {
            return List.of();
        }
        validInfos.sort(Comparator.comparing(SeckillInfoCache::getStartTime, Comparator.nullsLast(Comparator.naturalOrder())));
        List<Long> validIds = validInfos.stream().map(SeckillInfoCache::getId).toList();
        Map<Long, Integer> stockMap = seckillCacheService.readStocksBatch(validIds);
        Long userId = UserContext.getUserId();
        Map<Long, Integer> boughtMap = userId == null
                ? Map.of()
                : seckillCacheService.readUserBoughtBatch(validIds, userId);

        return validInfos.stream().map(info -> {
            Integer liveStock = stockMap.get(info.getId());
            if (liveStock == null) {
                rebuildSingleFlight.load(info.getId(), () -> {
                    rebuildInventory(info.getId());
                    return Boolean.TRUE;
                });
                liveStock = seckillCacheService.readStock(info.getId());
            }
            int available = liveStock == null ? 0 : Math.max(liveStock, 0);
            int bought = boughtMap.getOrDefault(info.getId(), 0);
            return toVO(info, available, bought);
        }).toList();
    }

    /**
     * 后台创建秒杀活动（初始为 0 未上线，需点击发布预热）。
     */
    @Transactional
    public Long create(SeckillFormDTO dto) {
        if (!dto.getEndTime().isAfter(dto.getStartTime())) {
            throw new BizException(ErrorCode.BAD_REQUEST, "活动结束时间必须晚于开始时间");
        }
        Product product = productMapper.selectById(dto.getProductId());
        if (product == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "关联商品不存在");
        }
        SeckillProduct entity = new SeckillProduct();
        entity.setProductId(dto.getProductId());
        entity.setSeckillPrice(dto.getSeckillPrice());
        entity.setTotalStock(dto.getTotalStock());
        entity.setAvailableStock(dto.getTotalStock());
        entity.setPerUserLimit(dto.getPerUserLimit());
        entity.setStartTime(dto.getStartTime());
        entity.setEndTime(dto.getEndTime());
        entity.setStatus(0);
        seckillProductMapper.insert(entity);
        return entity.getId();
    }

    /**
     * 发布秒杀活动并预热库存到 Redis。
     */
    @Transactional
    public void publish(Long seckillId) {
        SeckillProduct activity = seckillProductMapper.selectById(seckillId);
        if (activity == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "秒杀活动不存在");
        }
        requireOnSaleProduct(activity.getProductId());
        if (activity.getEndTime().isBefore(LocalDateTime.now())) {
            throw new BizException(ErrorCode.CONFLICT, "活动结束时间已过，无法发布");
        }
        seckillProductMapper.update(null, new LambdaUpdateWrapper<SeckillProduct>()
                .set(SeckillProduct::getStatus, 1)
                .eq(SeckillProduct::getId, seckillId));

        cacheEvictionSupport.afterCommit(() -> rebuildInventory(seckillId));
    }

    /**
     * 校准预热：以数据库真实余量与有效订单限购统计为基准，保留并发在途预扣重建 Redis 活动元信息、库存与已购记录。
     */
    public void reheat(Long seckillId) {
        SeckillProduct activity = seckillProductMapper.selectById(seckillId);
        if (activity == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "秒杀活动不存在");
        }
        if (activity.getStatus() == null || activity.getStatus() != 1) {
            throw new BizException(ErrorCode.CONFLICT, "仅进行中的活动支持校准预热");
        }
        if (activity.getEndTime().isBefore(LocalDateTime.now())) {
            throw new BizException(ErrorCode.CONFLICT, "活动已过期，无法校准预热");
        }
        requireOnSaleProduct(activity.getProductId());
        rebuildInventory(seckillId);
    }

    public void rebuildInventory(Long id) {
        ledger.rebuild(PurchaseLedger.SALE, id, ctx -> {
            SeckillProduct activity = seckillProductMapper.selectById(id);
            if (activity == null || !Integer.valueOf(1).equals(activity.getStatus())
                    || !activity.getEndTime().isAfter(LocalDateTime.now())) {
                seckillCacheService.evictActivity(id);
                return;
            }
            Product product = productMapper.selectById(activity.getProductId());
            int legacyReserved = ctx.legacyPending().values().stream().mapToInt(Integer::intValue).sum();
            Map<Long, Integer> bought = new HashMap<>(ctx.legacyPending());
            for (var row : orderMapper.listUserBoughtInSeckill(id)) {
                bought.merge(row.getUserId(), row.getQuantity(), Integer::sum);
            }
            seckillCacheService.reheat(toInfoCache(activity, product, 1),
                    activity.getAvailableStock() - legacyReserved, bought, ctx.settledIds(),
                    ttlToBuffer(activity.getEndTime()));
        });
    }

    /**
     * 下线秒杀活动并清理 Redis 缓存。
     */
    @Transactional
    public void offline(Long seckillId) {
        SeckillProduct activity = seckillProductMapper.selectById(seckillId);
        if (activity == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "秒杀活动不存在");
        }
        seckillProductMapper.update(null, new LambdaUpdateWrapper<SeckillProduct>()
                .set(SeckillProduct::getStatus, 2)
                .eq(SeckillProduct::getId, seckillId));
        cacheEvictionSupport.afterCommit(() -> seckillCacheService.evictActivity(seckillId));
    }

    /**
     * 定时自动下线已过结束时间的秒杀活动并清理 Redis 缓存，避免长期占用前台版面。
     */
    @Scheduled(fixedDelay = 60_000)
    public void closeExpiredActivities() {
        List<SeckillProduct> expired = seckillProductMapper.selectList(
                new LambdaQueryWrapper<SeckillProduct>()
                        .eq(SeckillProduct::getStatus, 1)
                        .lt(SeckillProduct::getEndTime, LocalDateTime.now()));
        if (expired == null || expired.isEmpty()) {
            return;
        }
        for (SeckillProduct activity : expired) {
            try {
                int updated = seckillProductMapper.update(null, new LambdaUpdateWrapper<SeckillProduct>()
                        .set(SeckillProduct::getStatus, 2)
                        .eq(SeckillProduct::getId, activity.getId())
                        .eq(SeckillProduct::getStatus, 1));
                if (updated > 0) {
                    seckillCacheService.evictActivity(activity.getId());
                }
            } catch (Exception e) {
                log.error("自动下线过期秒杀活动失败，seckillId={}", activity.getId(), e);
            }
        }
    }

    /**
     * 签发带服务器时间戳的秒杀防伪请求令牌（纯 CPU + 本地缓存校验，售罄时零 Redis 直接拦截）。
     */
    public String issueOrderToken(Long seckillId) {
        Long userId = requireUser();
        if (seckillCacheService.isLocalSoldOut(seckillId)) {
            throw new BizException(ErrorCode.CONFLICT, "商品已抢光");
        }
        SeckillInfoCache info = loadInfo(seckillId);
        if (info == null || info.getStatus() == null || info.getStatus() != 1) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "秒杀活动不存在或未开启");
        }
        LocalDateTime now = LocalDateTime.now();
        if (now.isBefore(info.getStartTime())) {
            throw new BizException(ErrorCode.CONFLICT, "秒杀活动尚未开始");
        }
        if (now.isAfter(info.getEndTime())) {
            throw new BizException(ErrorCode.CONFLICT, "秒杀活动已结束");
        }
        return tokenService.issue(PurchaseLedger.SALE, seckillId, userId);
    }

    /**
     * 秒杀抢购入口：本地售罄挡板（仅放行验签且签发时间早于售罄窗口的令牌复查幂等）→ 活动校验 → 纯 Redis Lua 原子预扣 → 带确认投递 RabbitMQ（热路径零 MySQL）。
     */
    public SeckillOrderSubmitVO submitOrder(Long seckillId, SeckillOrderDTO dto) {
        Long userId = requireUser();
        int quantity = dto == null || dto.getQuantity() == null ? 1 : dto.getQuantity();
        if (quantity < 1) {
            throw new BizException(ErrorCode.BAD_REQUEST, "购买数量至少为1");
        }
        boolean hasClientRequestId = dto != null && StringUtils.hasText(dto.getRequestId());
        String requestId = hasClientRequestId ? dto.getRequestId() : UUID.randomUUID().toString();
        if (hasClientRequestId && requestId.length() > 64) {
            throw new BizException(ErrorCode.BAD_REQUEST, "请求号过长");
        }
        Long soldOutAt = seckillCacheService.getLocalSoldOutAt(seckillId);
        if (soldOutAt != null) {
            if (hasClientRequestId && tokenService.allowSoldOutIdempotencyLookup(
                    PurchaseLedger.SALE, seckillId, userId, requestId, soldOutAt)) {
                var previous = ledger.cachedPrevious(PurchaseLedger.SALE, userId, requestId, seckillId, quantity);
                if (previous != null) return new SeckillOrderSubmitVO(previous.id(), "QUEUING");
            }
            throw new BizException(ErrorCode.CONFLICT, "商品已抢光");
        }
        SeckillInfoCache info = loadInfo(seckillId);
        if (info == null || info.getStatus() == null || info.getStatus() != 1) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "秒杀活动不存在或未开启");
        }
        LocalDateTime now = LocalDateTime.now();
        if (now.isBefore(info.getStartTime())) {
            throw new BizException(ErrorCode.CONFLICT, "秒杀活动尚未开始");
        }
        if (now.isAfter(info.getEndTime())) {
            throw new BizException(ErrorCode.CONFLICT, "秒杀活动已结束");
        }

        int limit = info.getPerUserLimit() == null ? 1 : info.getPerUserLimit();
        OrderService.checkedTotal(info.getSeckillPrice(), quantity);
        long orderId = IdWorker.getId();
        var request = new PurchaseLedger.Request(
                orderId, PurchaseLedger.SALE, userId, requestId, seckillId, quantity, hasClientRequestId);
        String stockKey = seckillCacheService.stockKey(seckillId);
        String boughtKey = seckillCacheService.boughtKey(seckillId);
        var reserved = ledger.reserve(request, stockKey, boughtKey, limit);
        if (reserved.isCacheMissing()) {
            rebuildSingleFlight.load(seckillId, () -> {
                rebuildInventory(seckillId);
                return Boolean.TRUE;
            });
            reserved = ledger.reserve(request, stockKey, boughtKey, limit);
        }
        if (reserved.isSoldOut()) {
            seckillCacheService.markLocalSoldOut(seckillId);
        }
        if (reserved.isDuplicate()) {
            return new SeckillOrderSubmitVO(reserved.existingId(), "QUEUING");
        }
        PurchaseLedger.requireSuccess(PurchaseLedger.SALE, reserved.code());
        SeckillOrderMessage message = SeckillOrderMessage.builder()
                .orderId(orderId)
                .seckillId(seckillId)
                .productId(info.getProductId())
                .productName(info.getProductName())
                .productCover(info.getCoverUrl())
                .userId(userId)
                .quantity(quantity)
                .seckillPrice(info.getSeckillPrice())
                .perUserLimit(limit)
                .requestId(requestId)
                .build();

        CorrelationData correlationData = new CorrelationData(SeckillMqCallbackRegistrar.ORDER_CORRELATION_PREFIX + orderId);
        try {
            rabbitTemplate.convertAndSend(
                    RabbitConfig.SECKILL_EXCHANGE, RabbitConfig.SECKILL_ORDER_KEY, message, correlationData);
        } catch (Exception e) {
            ledger.fail(request, "下单未完成，请重新提交");
            log.warn("秒杀消息投递失败 orderId={}", orderId, e);
            throw new BizException(ErrorCode.SERVER_BUSY, "系统繁忙，请重新抢购");
        }
        return new SeckillOrderSubmitVO(orderId, "QUEUING");
    }

    /**
     * 轮询查询秒杀排队结果：订单已落库返回 CREATED，死信或投递失败返回 FAILED + 原因，其余返回 QUEUING。
     */
    public SeckillOrderResultVO queryOrderResult(Long orderId) {
        Long userId = requireUser();
        SportOrder order = orderMapper.selectById(orderId);
        if (order != null && userId.equals(order.getUserId())) {
            List<SportOrderItem> items = orderItemMapper.selectList(
                    new LambdaQueryWrapper<SportOrderItem>().eq(SportOrderItem::getOrderId, orderId));
            return new SeckillOrderResultVO("CREATED", toOrderVO(order, items));
        }
        var receipt = ledger.receipt(PurchaseLedger.SALE, userId, orderId);
        if (receipt == null) return SeckillOrderResultVO.failed("未找到该申请");
        if ("FAILED".equals(receipt.state())) return SeckillOrderResultVO.failed(receipt.reason());
        return new SeckillOrderResultVO("QUEUING", null);
    }

    private SeckillInfoCache loadInfo(Long seckillId) {
        SeckillInfoCache cached = seckillCacheService.readInfo(seckillId);
        if (cached != null) {
            return cached;
        }
        if (seckillCacheService.isNullInfoCached(seckillId)) {
            return null;
        }
        SeckillProduct activity = seckillProductMapper.selectById(seckillId);
        if (activity == null) {
            seckillCacheService.cacheNullInfo(seckillId);
            return null;
        }
        Product product = productMapper.selectById(activity.getProductId());
        SeckillInfoCache info = toInfoCache(activity, product, activity.getStatus());
        if (activity.getStatus() != null && activity.getStatus() == 1
                && activity.getEndTime() != null && activity.getEndTime().isAfter(LocalDateTime.now())) {
            seckillCacheService.cacheInfo(info, ttlToBuffer(activity.getEndTime()));
        }
        return info;
    }

    private List<SeckillProductVO> listActiveFromDb(boolean syncCache) {
        List<SeckillProduct> list = seckillProductMapper.selectList(
                new LambdaQueryWrapper<SeckillProduct>()
                        .eq(SeckillProduct::getStatus, 1)
                        .gt(SeckillProduct::getEndTime, LocalDateTime.now())
                        .orderByAsc(SeckillProduct::getStartTime));
        List<SeckillProductVO> vos = toVOList(list, true);
        if (syncCache) {
            List<SeckillInfoCache> infos = vos.stream().map(v -> new SeckillInfoCache(
                    v.getId(),
                    v.getProductId(),
                    v.getProductName(),
                    v.getCoverUrl(),
                    v.getOriginalPrice(),
                    v.getSeckillPrice(),
                    v.getTotalStock(),
                    v.getPerUserLimit(),
                    v.getStartTime(),
                    v.getEndTime(),
                    v.getStatus())).toList();
            seckillCacheService.replaceActiveCache(infos);
            for (var entry : infos) {
                if (seckillCacheService.readStock(entry.getId()) == null) rebuildInventory(entry.getId());
            }
        }
        return vos;
    }

    private Product requireOnSaleProduct(Long productId) {
        Product product = productMapper.selectById(productId);
        if (product == null || product.getStatus() == null || product.getStatus() != 1) {
            throw new BizException(ErrorCode.CONFLICT, "关联商品不存在或未上架，无法开启秒杀");
        }
        return product;
    }

    private SeckillInfoCache toInfoCache(SeckillProduct activity, Product product, Integer status) {
        return new SeckillInfoCache(
                activity.getId(),
                activity.getProductId(),
                product == null ? "商品#" + activity.getProductId() : product.getName(),
                product == null ? null : product.getCoverUrl(),
                product == null ? activity.getSeckillPrice() : product.getPrice(),
                activity.getSeckillPrice(),
                activity.getTotalStock(),
                activity.getPerUserLimit(),
                activity.getStartTime(),
                activity.getEndTime(),
                status);
    }

    private Duration ttlToBuffer(LocalDateTime endTime) {
        return Duration.between(LocalDateTime.now(), endTime).plusDays(1);
    }

    private List<SeckillProductVO> toVOList(List<SeckillProduct> activities, boolean readLiveCache) {
        if (activities.isEmpty()) {
            return List.of();
        }
        List<Long> productIds = activities.stream().map(SeckillProduct::getProductId).distinct().toList();
        Map<Long, Product> productMap = productMapper.selectBatchIds(productIds).stream()
                .collect(Collectors.toMap(Product::getId, p -> p, (a, b) -> a));
        List<Long> seckillIds = activities.stream().map(SeckillProduct::getId).toList();
        Map<Long, Integer> stockMap = readLiveCache ? seckillCacheService.readStocksBatch(seckillIds) : Map.of();
        Long userId = readLiveCache ? UserContext.getUserId() : null;
        Map<Long, Integer> boughtMap = userId == null
                ? Map.of()
                : seckillCacheService.readUserBoughtBatch(seckillIds, userId);
        return activities.stream().map(act -> {
            Product product = productMap.get(act.getProductId());
            Integer liveStock = readLiveCache ? stockMap.get(act.getId()) : null;
            int available = liveStock != null ? Math.max(liveStock, 0) : act.getAvailableStock();
            int bought = boughtMap.getOrDefault(act.getId(), 0);
            return toVO(toInfoCache(act, product, act.getStatus()), available, bought);
        }).toList();
    }

    private SeckillProductVO toVO(SeckillInfoCache info, int availableStock, int myBought) {
        SeckillProductVO vo = new SeckillProductVO();
        vo.setId(info.getId());
        vo.setProductId(info.getProductId());
        vo.setProductName(info.getProductName());
        vo.setCoverUrl(info.getCoverUrl());
        vo.setOriginalPrice(info.getOriginalPrice());
        vo.setSeckillPrice(info.getSeckillPrice());
        vo.setTotalStock(info.getTotalStock());
        vo.setAvailableStock(availableStock);
        vo.setPerUserLimit(info.getPerUserLimit());
        vo.setStartTime(info.getStartTime());
        vo.setEndTime(info.getEndTime());
        vo.setStatus(info.getStatus());
        vo.setMyBought(myBought);
        return vo;
    }

    private OrderVO toOrderVO(SportOrder order, List<SportOrderItem> items) {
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
        vo.setItems(items.stream().map(item -> {
            OrderItemVO itemVO = new OrderItemVO();
            itemVO.setProductId(item.getProductId());
            itemVO.setProductName(item.getProductName());
            itemVO.setProductCover(item.getProductCover());
            itemVO.setPrice(item.getPrice());
            itemVO.setQuantity(item.getQuantity());
            itemVO.setDiscountAmount(item.getDiscountAmount());
            itemVO.setRealAmount(item.getRealAmount());
            return itemVO;
        }).toList());
        return vo;
    }

    private Long requireUser() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }
}
