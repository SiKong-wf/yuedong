package com.yuedong.product.service;

import com.baomidou.mybatisplus.core.toolkit.IdWorker;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.exception.BizException;
import com.yuedong.product.domain.dto.CouponReceiveMessage;
import com.yuedong.product.domain.dto.SeckillOrderDTO;
import com.yuedong.product.mq.CouponReceiveConsumer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;

import java.time.LocalDateTime;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;

import static org.junit.jupiter.api.Assertions.*;

@SpringBootTest(properties = {"spring.cloud.nacos.discovery.enabled=false",
        "spring.rabbitmq.listener.simple.auto-startup=true"})
@EnabledIfEnvironmentVariable(named = "YD_INTEGRATION", matches = "true")
class PurchaseLedgerConcurrencyTest {
    @Autowired PurchaseLedger ledger;
    @Autowired CouponService coupons;
    @Autowired CouponReceiveConsumer consumer;
    @Autowired CouponCacheService couponCache;
    @Autowired SeckillService sales;
    @Autowired SeckillCacheService saleCache;
    @Autowired OrderService orders;
    @Autowired StringRedisTemplate redis;
    @Autowired JdbcTemplate db;

    private final long target = IdWorker.getId();
    private final long user = IdWorker.getId();

    @AfterEach
    void cleanup() {
        UserContext.clear();
        db.update("DELETE i FROM sport_order_item i JOIN sport_order o ON o.id=i.order_id WHERE o.user_id=? OR o.seckill_id=?", user, target);
        db.update("DELETE FROM sport_order WHERE user_id=? OR seckill_id=?", user, target);
        db.update("DELETE FROM user_coupon WHERE user_id=? OR coupon_id=?", user, target);
        db.update("DELETE FROM purchase_request WHERE user_id=? OR target_id=?", user, target);
        db.update("DELETE FROM coupon WHERE id=?", target);
        db.update("DELETE FROM seckill_product WHERE id=?", target);
        db.update("DELETE FROM product WHERE id=?", target);
        saleCache.evictActivity(target);
        couponCache.evictEnded(target);
        redis.delete(List.of(
                SeckillCacheService.BOUGHT_KEY_PREFIX + target,
                CouponCacheService.RECEIVED_KEY_PREFIX + target,
                PurchaseLedger.pendingKey(PurchaseLedger.SALE, target),
                PurchaseLedger.pendingKey(PurchaseLedger.COUPON, target),
                PurchaseLedger.idemKey(PurchaseLedger.SALE, user, "key"),
                PurchaseLedger.idemKey(PurchaseLedger.COUPON, user, "same"),
                PurchaseLedger.idemKey(PurchaseLedger.COUPON, user, "key")));
        redis.opsForSet().remove(PurchaseLedger.ACTIVE_PENDING_KEY,
                PurchaseLedger.targetMember(PurchaseLedger.SALE, target),
                PurchaseLedger.targetMember(PurchaseLedger.COUPON, target));
    }

    private void coupon() {
        UserContext.set(user, "runner", "USER");
        db.update("INSERT INTO coupon(id,name,discount_type,discount_value,total_num,status,term_days,"
                + "issue_begin_time,issue_end_time) VALUES(?,'test',1,10,1,2,7,NOW()-INTERVAL 1 DAY,NOW()+INTERVAL 1 DAY)", target);
        coupons.reheat(target);
    }

    @Test
    void lastCouponSurvivesRedeliveryAndLateFailure() throws Exception {
        coupon();
        long id = coupons.receive(target, "same").getUserCouponId();
        assertEquals(id, coupons.receive(target, "same").getUserCouponId());
        await(() -> "ISSUED".equals(coupons.receipt(id)));
        consumer.onCouponReceive(CouponReceiveMessage.builder().userCouponId(id).couponId(target)
                .userId(user).termBeginTime(LocalDateTime.now()).termEndTime(LocalDateTime.now().plusDays(7)).build());
        ledger.fail(id, "late");
        assertEquals("ISSUED", coupons.receipt(id));
        assertEquals(1, db.queryForObject("SELECT issue_num FROM coupon WHERE id=?", Integer.class, target));
        assertEquals(1, db.queryForObject("SELECT COUNT(*) FROM user_coupon WHERE id=?", Integer.class, id));
        assertTrue(redis.getExpire(CouponCacheService.RECEIVED_KEY_PREFIX + target) > 0);
    }

    @Test
    void rebuildPreservesPendingAndRepeatedCompensationRestoresOnlyOne() {
        coupon();
        long id = IdWorker.getId();
        var request = new PurchaseLedger.Request(id, PurchaseLedger.COUPON, user, "key", target, 1);
        var reserved = ledger.reserve(request, couponCache.stockKey(target), couponCache.receivedKey(target), 1);
        assertTrue(reserved.isReserved());
        coupons.reheat(target);
        assertEquals(0, couponCache.readStock(target));
        assertEquals(1, couponCache.readUserReceived(target, user));
        ledger.fail(id, "return");
        ledger.fail(id, "nack");
        coupons.reheat(target);
        coupons.reheat(target);
        assertEquals(1, couponCache.readStock(target));
        assertEquals(0, couponCache.readUserReceived(target, user));
        assertEquals("FAILED", coupons.receipt(id));
    }

    @Test
    void concurrentSaleReusesOneOrderAndCancelsOnlyOnce() throws Exception {
        UserContext.set(user, "runner", "USER");
        db.update("INSERT INTO product(id,category_id,name,price,stock) VALUES(?,1,'test',100,5)", target);
        db.update("INSERT INTO seckill_product(id,product_id,seckill_price,total_stock,available_stock,"
                + "per_user_limit,start_time,end_time,status) VALUES(?,?,50,1,1,2,NOW()-INTERVAL 1 DAY,NOW()+INTERVAL 1 DAY,1)",
                target, target);
        sales.rebuildInventory(target);
        var dto = new SeckillOrderDTO();
        dto.setRequestId("key");
        dto.setQuantity(2);
        assertThrows(BizException.class, () -> sales.submitOrder(target, dto));
        assertFalse(saleCache.isLocalSoldOut(target));
        dto.setQuantity(1);
        var pool = Executors.newFixedThreadPool(6);
        long id;
        try {
            var calls = java.util.stream.IntStream.range(0, 6).mapToObj(i -> pool.submit(() -> {
                UserContext.set(user, "runner", "USER");
                try {
                    return sales.submitOrder(target, dto).getOrderId();
                } finally {
                    UserContext.clear();
                }
            })).toList();
            id = calls.get(0).get(10, TimeUnit.SECONDS);
            for (var call : calls) assertEquals(id, call.get(10, TimeUnit.SECONDS));
        } finally {
            pool.shutdownNow();
        }
        await(() -> "CREATED".equals(sales.queryOrderResult(id).getStatus()));
        assertEquals(0, saleCache.readStock(target));
        assertTrue(redis.getExpire(SeckillCacheService.BOUGHT_KEY_PREFIX + target) > 0);
        db.update("UPDATE sport_order SET expire_at=NOW()-INTERVAL 1 SECOND WHERE id=?", id);
        assertThrows(BizException.class, () -> orders.pay(id));
        orders.cancel(id);
        orders.cancel(id);
        await(() -> Integer.valueOf(1).equals(saleCache.readStock(target)));
        assertEquals(0, saleCache.readUserBought(target, user));
        assertEquals(1, db.queryForObject("SELECT available_stock FROM seckill_product WHERE id=?", Integer.class, target));
    }

    @Test
    void highConcurrencyBurstWithConcurrentRebuildPreservesExactInventory() throws Exception {
        int totalStock = 20;
        int totalUsers = 60;
        db.update("INSERT INTO product(id,category_id,name,price,stock) VALUES(?,1,'burst-shoe',100,100)", target);
        db.update("INSERT INTO seckill_product(id,product_id,seckill_price,total_stock,available_stock,"
                + "per_user_limit,start_time,end_time,status) VALUES(?,?,50,?,?,1,NOW()-INTERVAL 1 DAY,NOW()+INTERVAL 1 DAY,1)",
                target, target, totalStock, totalStock);
        sales.rebuildInventory(target);

        var pool = Executors.newFixedThreadPool(24);
        var startGate = new java.util.concurrent.CountDownLatch(1);
        var acceptedIds = new java.util.concurrent.CopyOnWriteArrayList<Long>();
        try {
            var futures = new java.util.ArrayList<java.util.concurrent.Future<?>>();
            for (int i = 0; i < totalUsers; i++) {
                long uid = user + 1000L + i;
                String reqId = "burst-" + target + "-" + i;
                futures.add(pool.submit(() -> {
                    startGate.await();
                    UserContext.set(uid, "u" + uid, "USER");
                    try {
                        var dto = new SeckillOrderDTO();
                        dto.setQuantity(1);
                        dto.setRequestId(reqId);
                        acceptedIds.add(sales.submitOrder(target, dto).getOrderId());
                    } catch (BizException ignored) {
                        // 售罄拒绝
                    } finally {
                        UserContext.clear();
                    }
                    return null;
                }));
            }
            // 与热路径抢购并发执行多次库存重建，验证零行锁竞争、不丢预扣、不超卖
            for (int r = 0; r < 3; r++) {
                futures.add(pool.submit(() -> {
                    startGate.await();
                    sales.rebuildInventory(target);
                    return null;
                }));
            }
            startGate.countDown();
            for (var f : futures) {
                f.get(15, TimeUnit.SECONDS);
            }
        } finally {
            pool.shutdownNow();
        }

        assertEquals(totalStock, acceptedIds.size(), "并发重建下最终受理数量必须精确等于库存，不得超发或丢单");
        await(() -> Integer.valueOf(totalStock).equals(
                db.queryForObject("SELECT COUNT(*) FROM sport_order WHERE seckill_id=?", Integer.class, target)));
        assertEquals(0, db.queryForObject("SELECT available_stock FROM seckill_product WHERE id=?", Integer.class, target));
        sales.rebuildInventory(target);
        assertEquals(0, saleCache.readStock(target));
    }

    private static void await(BooleanSupplier done) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(15);
        while (!done.getAsBoolean()) {
            assertTrue(System.nanoTime() < deadline, "未等到预期终态");
            Thread.sleep(100);
        }
    }
}
