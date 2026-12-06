/*
 * 职责：优惠券域业务逻辑，涵盖独立预热、启停开关、零DB领券中心、Lua原子预扣与MQ异步发券、我的优惠券与优惠试算。
 * 所属层：service（含过期券自动结束定时任务）
 * 被谁调用：UserCouponController、AdminCouponController、OrderService、CouponWarmupRunner、Spring 调度线程
 * 依赖：CouponMapper、UserCouponMapper、CouponCacheService、RabbitTemplate、UserContext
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
import com.yuedong.product.config.RabbitConfig;
import com.yuedong.product.domain.dto.CouponFormDTO;
import com.yuedong.product.domain.dto.CouponReceiveMessage;
import com.yuedong.product.domain.dto.UserCouponQuery;
import com.yuedong.product.domain.entity.Coupon;
import com.yuedong.product.domain.entity.UserCoupon;
import com.yuedong.product.domain.vo.CouponReceiveVO;
import com.yuedong.product.domain.vo.CouponVO;
import com.yuedong.product.domain.vo.UserCouponVO;
import com.yuedong.product.mapper.CouponMapper;
import com.yuedong.product.mapper.UserCouponMapper;
import com.yuedong.product.mq.SeckillMqCallbackRegistrar;
import com.yuedong.product.service.CouponCacheService.CouponInfoCache;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.BeanUtils;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * 优惠券服务：独立预热、启停开关、零 DB 领券中心、高并发抢券、我的优惠券与优惠试算。
 *
 * <p>状态语义：1 待发放 / 2 已启用（是否可领完全由 issueBeginTime ~ issueEndTime 时间窗口决定）/ 3 暂停 / 4 已结束；
 * 预热（preheat）只把数据加载进 Redis，不修改数据库 status。</p>
 */
@Slf4j
@Service
public class CouponService {

    private final CouponMapper couponMapper;
    private final UserCouponMapper userCouponMapper;
    private final CouponCacheService couponCacheService;
    private final RabbitTemplate rabbitTemplate;
    private final CacheEvictionSupport cacheEvictionSupport;

    public CouponService(CouponMapper couponMapper,
                         UserCouponMapper userCouponMapper,
                         CouponCacheService couponCacheService,
                         RabbitTemplate rabbitTemplate) {
        this(couponMapper, userCouponMapper, couponCacheService, rabbitTemplate, new CacheEvictionSupport());
    }

    @Autowired
    public CouponService(CouponMapper couponMapper,
                         UserCouponMapper userCouponMapper,
                         CouponCacheService couponCacheService,
                         RabbitTemplate rabbitTemplate,
                         CacheEvictionSupport cacheEvictionSupport) {
        this.couponMapper = couponMapper;
        this.userCouponMapper = userCouponMapper;
        this.couponCacheService = couponCacheService;
        this.rabbitTemplate = rabbitTemplate;
        this.cacheEvictionSupport = cacheEvictionSupport;
    }

    /**
     * 查询领券中心优惠券：优先全量走 Redis（active:ids + info + stock + received），零 DB 读压力。
     */
    public List<CouponVO> available() {
        List<Long> activeIds = couponCacheService.readActiveIds();
        if (activeIds == null) {
            return listActiveFromDb(false);
        }
        if (activeIds.isEmpty()) {
            if (couponCacheService.isActiveEmptyCached()) {
                return List.of();
            }
            return listActiveFromDb(true);
        }

        Map<Long, CouponInfoCache> infoMap = couponCacheService.readInfosBatch(activeIds);
        List<CouponInfoCache> validInfos = new ArrayList<>(activeIds.size());
        LocalDateTime now = LocalDateTime.now();
        for (Long id : activeIds) {
            CouponInfoCache info = infoMap.get(id);
            if (info == null) {
                info = loadInfo(id);
            }
            if (info == null || !Integer.valueOf(2).equals(info.getStatus())
                    || (info.getIssueEndTime() != null && info.getIssueEndTime().isBefore(now))) {
                couponCacheService.removeFromActiveIds(id);
                continue;
            }
            validInfos.add(info);
        }
        if (validInfos.isEmpty()) {
            return List.of();
        }
        validInfos.sort(Comparator.comparing(
                c -> c.getIssueBeginTime() != null ? c.getIssueBeginTime() : c.getCreateTime(),
                Comparator.nullsLast(Comparator.naturalOrder())));

        List<Long> validIds = validInfos.stream().map(CouponInfoCache::getId).toList();
        Map<Long, Integer> stockMap = couponCacheService.readStocksBatch(validIds);
        Long userId = UserContext.getUserId();
        Map<Long, Integer> receivedMap = userId == null
                ? Map.of()
                : couponCacheService.readUserReceivedBatch(validIds, userId);

        return validInfos.stream().map(info -> {
            Integer liveStock = stockMap.get(info.getId());
            if (liveStock == null) {
                reheatIfMissing(info.getId());
                liveStock = couponCacheService.readStock(info.getId());
            }
            int availableStock = liveStock == null ? 0 : Math.max(liveStock, 0);
            int receivedCount = receivedMap.getOrDefault(info.getId(), 0);
            boolean inWindow = (info.getIssueBeginTime() == null || !now.isBefore(info.getIssueBeginTime()))
                    && (info.getIssueEndTime() == null || !now.isAfter(info.getIssueEndTime()));
            return toAvailableVO(info, availableStock, receivedCount > 0, inWindow && availableStock > 0);
        }).toList();
    }

    /**
     * 高并发领取优惠券：校验开关与时间窗 → 本地挡板 → Lua 原子扣减 → 预生成雪花主键与固化有效期 → 发送 RabbitMQ。
     */
    public CouponReceiveVO receive(Long couponId) {
        Long userId = requireUser();
        if (couponCacheService.isLocalSoldOut(couponId)) {
            throw new BizException(ErrorCode.CONFLICT, "优惠券已领完");
        }
        CouponInfoCache info = loadInfo(couponId);
        if (info == null || !Integer.valueOf(2).equals(info.getStatus())) {
            throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在或未启用");
        }
        LocalDateTime now = LocalDateTime.now();
        if (info.getIssueBeginTime() != null && now.isBefore(info.getIssueBeginTime())) {
            throw new BizException(ErrorCode.CONFLICT, "优惠券尚未开始发放");
        }
        if (info.getIssueEndTime() != null && now.isAfter(info.getIssueEndTime())) {
            throw new BizException(ErrorCode.CONFLICT, "优惠券发放已结束");
        }
        if (couponCacheService.readStock(couponId) == null) {
            reheatIfMissing(couponId);
        }

        int limit = info.getUserLimit() == null ? 1 : info.getUserLimit();
        long code;
        try {
            code = couponCacheService.deduct(couponId, userId, limit);
        } catch (Exception e) {
            log.warn("领券扣减 Redis 异常，couponId={}, userId={}", couponId, userId, e);
            throw new BizException(ErrorCode.SERVER_BUSY, "领取过于频繁，请稍后再试");
        }

        if (code == -1L) {
            throw new BizException(ErrorCode.CONFLICT, "优惠券已领完");
        }
        if (code == -2L) {
            throw new BizException(ErrorCode.CONFLICT, "超出每人限领数量");
        }

        // 发消息前预生成雪花主键 id 并固化本张券的实际有效期，不因 MQ 排队而延后生效
        long userCouponId = IdWorker.getId();
        LocalDateTime termBegin = info.getTermBeginTime() == null ? now : info.getTermBeginTime();
        LocalDateTime termEnd = info.getTermEndTime() == null
                ? termBegin.plusDays(info.getTermDays() == null || info.getTermDays() <= 0 ? 30 : info.getTermDays())
                : info.getTermEndTime();

        CouponReceiveMessage message = CouponReceiveMessage.builder()
                .userCouponId(userCouponId)
                .couponId(couponId)
                .userId(userId)
                .termBeginTime(termBegin)
                .termEndTime(termEnd)
                .build();

        couponCacheService.recordMqPending(userCouponId, couponId, userId);
        CorrelationData correlationData =
                new CorrelationData(SeckillMqCallbackRegistrar.COUPON_CORRELATION_PREFIX + userCouponId);
        try {
            rabbitTemplate.convertAndSend(
                    RabbitConfig.COUPON_EXCHANGE, RabbitConfig.COUPON_RECEIVE_KEY, message, correlationData);
        } catch (Exception e) {
            couponCacheService.consumeMqPending(userCouponId);
            couponCacheService.rollback(couponId, userId);
            log.error("领券发送 MQ 失败，已回滚 Redis 名额，couponId={}, userId={}", couponId, userId, e);
            throw new BizException(ErrorCode.SERVER_BUSY, "系统繁忙，请稍后再试");
        }
        return new CouponReceiveVO(userCouponId, couponId);
    }

    /**
     * 分页查询当前用户的优惠券，按领取时间倒序（强一致直查 MySQL，并实时校准过期状态）。
     */
    public PageDTO<UserCouponVO> myCoupons(UserCouponQuery query) {
        Long userId = requireUser();
        LocalDateTime now = LocalDateTime.now();
        Integer filterStatus = query.getStatus();
        LambdaQueryWrapper<UserCoupon> wrapper = new LambdaQueryWrapper<UserCoupon>()
                .eq(UserCoupon::getUserId, userId);
        if (Integer.valueOf(1).equals(filterStatus)) {
            wrapper.eq(UserCoupon::getStatus, 1)
                    .and(w -> w.isNull(UserCoupon::getTermEndTime).or().ge(UserCoupon::getTermEndTime, now));
        } else if (Integer.valueOf(3).equals(filterStatus)) {
            wrapper.and(w -> w.eq(UserCoupon::getStatus, 3)
                    .or(sub -> sub.eq(UserCoupon::getStatus, 1)
                            .isNotNull(UserCoupon::getTermEndTime)
                            .lt(UserCoupon::getTermEndTime, now)));
        } else if (filterStatus != null) {
            wrapper.eq(UserCoupon::getStatus, filterStatus);
        }
        wrapper.orderByDesc(UserCoupon::getCreateTime);

        Page<UserCoupon> page = new Page<>(query.pageNo(), query.pageSize());
        userCouponMapper.selectPage(page, wrapper);
        if (page.getRecords().isEmpty()) {
            return PageDTO.of(page.getTotal(), page.getPages(), List.of());
        }
        List<Long> couponIds = page.getRecords().stream().map(UserCoupon::getCouponId).distinct().toList();
        Map<Long, Coupon> couponMap = couponMapper.selectBatchIds(couponIds).stream()
                .collect(Collectors.toMap(Coupon::getId, c -> c, (a, b) -> a));
        List<UserCouponVO> list = page.getRecords().stream().map(uc -> {
            UserCouponVO vo = new UserCouponVO();
            vo.setId(uc.getId());
            vo.setCouponId(uc.getCouponId());
            vo.setTermBeginTime(uc.getTermBeginTime());
            vo.setTermEndTime(uc.getTermEndTime());
            boolean expired = Integer.valueOf(1).equals(uc.getStatus())
                    && uc.getTermEndTime() != null
                    && uc.getTermEndTime().isBefore(now);
            vo.setStatus(expired ? 3 : uc.getStatus());
            Coupon coupon = couponMap.get(uc.getCouponId());
            if (coupon != null) {
                vo.setName(coupon.getName());
                vo.setDiscountType(coupon.getDiscountType());
                vo.setDiscountValue(coupon.getDiscountValue());
            }
            return vo;
        }).toList();
        return PageDTO.of(page.getTotal(), page.getPages(), list);
    }

    /**
     * 管理端查询全部优惠券，按创建时间倒序，不做状态过滤。
     */
    public List<CouponVO> listAll() {
        return couponMapper.selectList(new LambdaQueryWrapper<Coupon>().orderByDesc(Coupon::getCreateTime))
                .stream().map(this::toVO).toList();
    }

    /**
     * 创建优惠券模板，已发放数与已核销数初始化为 0；若直接创建为 2（已启用）则自动预热进 Redis。
     */
    @Transactional
    public void createCoupon(CouponFormDTO dto) {
        if (dto.getDiscountType() == null || (dto.getDiscountType() != 1 && dto.getDiscountType() != 2)) {
            throw new BizException(ErrorCode.BAD_REQUEST, "仅支持无门槛(1)和折扣(2)优惠券");
        }
        if (dto.getDiscountValue() == null || dto.getDiscountValue() <= 0) {
            throw new BizException(ErrorCode.BAD_REQUEST, "优惠值必须大于 0");
        }
        if (dto.getDiscountType() == 2 && dto.getDiscountValue() >= 100) {
            throw new BizException(ErrorCode.BAD_REQUEST, "折扣率须在 1~99 之间");
        }
        Coupon coupon = new Coupon();
        BeanUtils.copyProperties(dto, coupon);
        coupon.setIssueNum(0);
        coupon.setUsedNum(0);
        couponMapper.insert(coupon);
        if (Integer.valueOf(2).equals(coupon.getStatus())) {
            cacheEvictionSupport.afterCommit(() -> reheatFromEntity(coupon));
        }
    }

    /**
     * 独立预热：将券数据、剩余名额与已领计数加载到 Redis，不改变数据库 status。
     */
    public void preheat(Long id) {
        Coupon coupon = couponMapper.selectById(id);
        if (coupon == null) {
            throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在");
        }
        reheatFromEntity(coupon);
    }

    /**
     * 启用优惠券开关：状态置为 2（已启用）；是否可领仍按 issueBeginTime ~ issueEndTime 判断。
     * 事务提交后再把启用态同步进 Redis，避免消费端落库时看到未提交的旧状态而误拒发券。
     */
    @Transactional
    public void issue(Long id) {
        Coupon coupon = couponMapper.selectById(id);
        if (coupon == null) {
            throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在");
        }
        LocalDateTime now = LocalDateTime.now();
        LocalDateTime effectiveBegin = coupon.getIssueBeginTime() == null ? now : coupon.getIssueBeginTime();
        couponMapper.update(null, new LambdaUpdateWrapper<Coupon>()
                .set(Coupon::getStatus, 2)
                .set(coupon.getIssueBeginTime() == null, Coupon::getIssueBeginTime, effectiveBegin)
                .eq(Coupon::getId, id));
        coupon.setStatus(2);
        coupon.setIssueBeginTime(effectiveBegin);

        cacheEvictionSupport.afterCommit(() -> {
            if (couponCacheService.readStock(id) == null) {
                reheatFromEntity(coupon);
            } else {
                couponCacheService.enableInCache(toInfoCache(coupon), couponCacheService.ttlFor(coupon.getIssueEndTime()));
            }
        });
    }

    /**
     * 暂停发放：状态置为 3（暂停），事务提交后从领券中心下线并清理库存缓存（保留用户已领计数 Hash）。
     */
    @Transactional
    public void pause(Long id) {
        Coupon coupon = couponMapper.selectById(id);
        if (coupon == null) {
            throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在");
        }
        couponMapper.update(null, new LambdaUpdateWrapper<Coupon>()
                .set(Coupon::getStatus, 3)
                .eq(Coupon::getId, id));
        cacheEvictionSupport.afterCommit(() -> couponCacheService.pauseInCache(id));
    }

    /**
     * 校准预热：以数据库真实余量与用户领取聚合结果覆盖重建 Redis 缓存。
     */
    public void reheat(Long id) {
        Coupon coupon = couponMapper.selectById(id);
        if (coupon == null) {
            throw new BizException(ErrorCode.COUPON_NOT_FOUND, "优惠券不存在");
        }
        reheatFromEntity(coupon);
    }

    /**
     * 定时将已过发放结束时间的已启用券模板标记为 4（已结束）并清理缓存，同时将已过期的用户券推进为 3（已过期）。
     */
    @Scheduled(fixedDelay = 60_000)
    public void closeExpiredCoupons() {
        LocalDateTime now = LocalDateTime.now();
        List<Coupon> expired = couponMapper.selectList(new LambdaQueryWrapper<Coupon>()
                .eq(Coupon::getStatus, 2)
                .isNotNull(Coupon::getIssueEndTime)
                .lt(Coupon::getIssueEndTime, now));
        if (expired != null && !expired.isEmpty()) {
            for (Coupon coupon : expired) {
                try {
                    int updated = couponMapper.update(null, new LambdaUpdateWrapper<Coupon>()
                            .set(Coupon::getStatus, 4)
                            .eq(Coupon::getId, coupon.getId())
                            .eq(Coupon::getStatus, 2));
                    if (updated > 0) {
                        couponCacheService.evictEnded(coupon.getId());
                    }
                } catch (Exception e) {
                    log.error("自动结束过期优惠券失败，couponId={}", coupon.getId(), e);
                }
            }
        }
        try {
            userCouponMapper.update(null, new LambdaUpdateWrapper<UserCoupon>()
                    .set(UserCoupon::getStatus, 3)
                    .eq(UserCoupon::getStatus, 1)
                    .isNotNull(UserCoupon::getTermEndTime)
                    .lt(UserCoupon::getTermEndTime, now)
                    .last("limit 1000"));
        } catch (Exception e) {
            log.warn("批量推进已过期用户优惠券状态失败", e);
        }
    }

    /**
     * 服务启动后把存量已启用（status=2）且未过期的券补齐到 Redis（不覆盖已有库存）。
     */
    public void warmupEnabledCoupons() {
        LocalDateTime now = LocalDateTime.now();
        List<Coupon> enabled = couponMapper.selectList(new LambdaQueryWrapper<Coupon>()
                .eq(Coupon::getStatus, 2)
                .and(w -> w.isNull(Coupon::getIssueEndTime).or().ge(Coupon::getIssueEndTime, now)));
        if (enabled == null || enabled.isEmpty()) {
            return;
        }
        for (Coupon coupon : enabled) {
            try {
                if (couponCacheService.readStock(coupon.getId()) == null) {
                    reheatFromEntity(coupon);
                } else {
                    couponCacheService.enableInCache(
                            toInfoCache(coupon), couponCacheService.ttlFor(coupon.getIssueEndTime()));
                }
            } catch (Exception e) {
                log.warn("启动预热优惠券失败，couponId={}", coupon.getId(), e);
            }
        }
    }

    /**
     * 按券类型试算优惠金额（单位：分），结果不会小于 0，也不会超过订单总额。
     *
     * <p>类型含义：1 无门槛立减（直接减 discountValue 分）；2 折扣（discountValue 为折扣率，
     * 如 80 表示 8 折，优惠 20%）。</p>
     *
     * @param total 订单商品总额（分）
     */
    public int calculateDiscount(Coupon coupon, int total) {
        if (total <= 0 || coupon == null || coupon.getDiscountType() == null) {
            return 0;
        }
        int value = coupon.getDiscountValue() == null ? 0 : coupon.getDiscountValue();
        int discount = switch (coupon.getDiscountType()) {
            case 1 -> value;
            case 2 -> total * (100 - value) / 100;
            default -> 0;
        };
        return Math.max(0, Math.min(discount, total));
    }

    private CouponInfoCache loadInfo(Long couponId) {
        CouponInfoCache cached = couponCacheService.readInfo(couponId);
        if (cached != null) {
            return cached;
        }
        if (couponCacheService.isNullInfoCached(couponId)) {
            return null;
        }
        Coupon coupon = couponMapper.selectById(couponId);
        if (coupon == null) {
            couponCacheService.cacheNullInfo(couponId);
            return null;
        }
        CouponInfoCache info = toInfoCache(coupon);
        if (Integer.valueOf(2).equals(coupon.getStatus())
                && (coupon.getIssueEndTime() == null || coupon.getIssueEndTime().isAfter(LocalDateTime.now()))) {
            couponCacheService.cacheInfo(info, couponCacheService.ttlFor(coupon.getIssueEndTime()));
        }
        return info;
    }

    private List<CouponVO> listActiveFromDb(boolean syncCache) {
        LocalDateTime now = LocalDateTime.now();
        List<Coupon> coupons = couponMapper.selectList(new LambdaQueryWrapper<Coupon>()
                .eq(Coupon::getStatus, 2)
                .and(w -> w.isNull(Coupon::getIssueEndTime).or().ge(Coupon::getIssueEndTime, now)));
        if (coupons == null) {
            coupons = List.of();
        }
        if (syncCache) {
            couponCacheService.replaceActiveCache(coupons.stream().map(this::toInfoCache).toList());
        }
        Long userId = UserContext.getUserId();
        Map<Long, Long> received = Map.of();
        if (userId != null && !coupons.isEmpty()) {
            List<Long> couponIds = coupons.stream().map(Coupon::getId).toList();
            received = userCouponMapper.selectList(new LambdaQueryWrapper<UserCoupon>()
                            .eq(UserCoupon::getUserId, userId)
                            .in(UserCoupon::getCouponId, couponIds))
                    .stream().collect(Collectors.groupingBy(UserCoupon::getCouponId, Collectors.counting()));
        }
        Map<Long, Long> finalReceived = received;
        return coupons.stream().map(c -> {
            CouponVO vo = toVO(c);
            long count = finalReceived.getOrDefault(c.getId(), 0L);
            boolean inWindow = (c.getIssueBeginTime() == null || !now.isBefore(c.getIssueBeginTime()))
                    && (c.getIssueEndTime() == null || !now.isAfter(c.getIssueEndTime()));
            int remain = (c.getTotalNum() == null ? 0 : c.getTotalNum())
                    - (c.getIssueNum() == null ? 0 : c.getIssueNum());
            vo.setReceived(count > 0);
            vo.setAvailable(inWindow && remain > 0);
            return vo;
        }).toList();
    }

    private void reheatIfMissing(Long couponId) {
        if (!couponCacheService.tryLockReheat(couponId)) {
            return;
        }
        try {
            if (couponCacheService.readStock(couponId) != null) {
                return;
            }
            Coupon coupon = couponMapper.selectById(couponId);
            if (coupon != null && Integer.valueOf(2).equals(coupon.getStatus())) {
                reheatFromEntity(coupon);
            }
        } finally {
            couponCacheService.unlockReheat(couponId);
        }
    }

    private void reheatFromEntity(Coupon coupon) {
        int total = coupon.getTotalNum() == null ? 0 : coupon.getTotalNum();
        int issued = coupon.getIssueNum() == null ? 0 : coupon.getIssueNum();
        int availableStock = Math.max(total - issued, 0);
        List<UserCouponMapper.UserReceived> rows = userCouponMapper.listUserReceivedCounts(coupon.getId());
        Map<Long, Integer> receivedMap = new HashMap<>();
        if (rows != null) {
            for (UserCouponMapper.UserReceived row : rows) {
                if (row.getUserId() != null && row.getCount() != null && row.getCount() > 0) {
                    receivedMap.put(row.getUserId(), row.getCount());
                }
            }
        }
        couponCacheService.preheat(
                toInfoCache(coupon),
                availableStock,
                receivedMap,
                couponCacheService.ttlFor(coupon.getIssueEndTime()));
    }

    private CouponInfoCache toInfoCache(Coupon c) {
        return new CouponInfoCache(
                c.getId(),
                c.getName(),
                c.getDiscountType(),
                c.getDiscountValue(),
                c.getTotalNum(),
                c.getUserLimit(),
                c.getIssueBeginTime(),
                c.getIssueEndTime(),
                c.getTermDays(),
                c.getTermBeginTime(),
                c.getTermEndTime(),
                c.getStatus(),
                c.getCreateTime());
    }

    private CouponVO toAvailableVO(CouponInfoCache info, int availableStock, boolean received, boolean available) {
        CouponVO vo = new CouponVO();
        vo.setId(info.getId());
        vo.setName(info.getName());
        vo.setDiscountType(info.getDiscountType());
        vo.setDiscountValue(info.getDiscountValue());
        vo.setTermDays(info.getTermDays());
        vo.setIssueBeginTime(info.getIssueBeginTime());
        vo.setIssueEndTime(info.getIssueEndTime());
        vo.setTotalNum(info.getTotalNum());
        vo.setIssueNum(info.getTotalNum() == null ? 0 : Math.max(0, info.getTotalNum() - availableStock));
        vo.setUserLimit(info.getUserLimit());
        vo.setStatus(info.getStatus());
        vo.setReceived(received);
        vo.setAvailable(available);
        return vo;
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
