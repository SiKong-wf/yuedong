package com.yuedong.product.service;

import com.yuedong.common.exception.BizException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.HashOperations;
import org.springframework.data.redis.core.SetOperations;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.SimpleTransactionStatus;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.contains;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

/**
 * PurchaseLedger 纯 Redis 热路径受理、异步落库 claim、失败兜底与并发安全重建单元测试。
 */
@ExtendWith(MockitoExtension.class)
class PurchaseLedgerTest {

    @Mock
    private JdbcTemplate db;
    @Mock
    private PlatformTransactionManager txManager;
    @Mock
    private StringRedisTemplate redis;
    @Mock
    private ValueOperations<String, String> valueOps;
    @Mock
    private HashOperations<String, Object, Object> hashOps;
    @Mock
    private SetOperations<String, String> setOps;

    private PurchaseLedger ledger;

    @BeforeEach
    void setUp() {
        lenient().when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());
        lenient().when(redis.opsForValue()).thenReturn(valueOps);
        lenient().when(redis.opsForHash()).thenReturn(hashOps);
        lenient().when(redis.opsForSet()).thenReturn(setOps);
        ledger = new PurchaseLedger(db, txManager, redis);
    }

    @Test
    @SuppressWarnings("unchecked")
    void reserveShouldExecuteSingleRedisLuaWithoutTouchingDatabase() {
        when(redis.execute(any(RedisScript.class), anyList(), any(Object[].class))).thenReturn("1:5001");

        var req = new PurchaseLedger.Request(5001L, PurchaseLedger.SALE, 1001L, "req-1", 10L, 1, true);
        var res = ledger.reserve(req, "yuedong:seckill:stock:10", "yuedong:seckill:bought:10", 2);

        assertTrue(res.isReserved());
        assertEquals(5001L, res.existingId());

        ArgumentCaptor<List<String>> keysCaptor = ArgumentCaptor.forClass(List.class);
        verify(redis).execute(any(RedisScript.class), keysCaptor.capture(), any(Object[].class));
        assertEquals(6, keysCaptor.getValue().size());
        assertEquals(PurchaseLedger.idemKey(PurchaseLedger.SALE, 1001L, "req-1"), keysCaptor.getValue().get(5));
        verifyNoInteractions(db);
    }

    @Test
    @SuppressWarnings("unchecked")
    void reserveWithoutClientRequestIdShouldOmitIdemKeyAndAvoidDatabase() {
        when(redis.execute(any(RedisScript.class), anyList(), any(Object[].class))).thenReturn("1:5002");

        var req = new PurchaseLedger.Request(5002L, PurchaseLedger.SALE, 1001L, "generated-uuid", 10L, 1, false);
        var res = ledger.reserve(req, "yuedong:seckill:stock:10", "yuedong:seckill:bought:10", 2);

        assertTrue(res.isReserved());
        ArgumentCaptor<List<String>> keysCaptor = ArgumentCaptor.forClass(List.class);
        verify(redis).execute(any(RedisScript.class), keysCaptor.capture(), any(Object[].class));
        assertEquals(5, keysCaptor.getValue().size());
        verifyNoInteractions(db);
    }

    @Test
    @SuppressWarnings("unchecked")
    void reserveShouldReturnDuplicateOrderIdOnIdempotentHit() {
        when(redis.execute(any(RedisScript.class), anyList(), any(Object[].class))).thenReturn("2:4001");

        var req = new PurchaseLedger.Request(5003L, PurchaseLedger.COUPON, 1001L, "same", 20L, 1, true);
        var res = ledger.reserve(req, "yuedong:coupon:stock:20", "yuedong:coupon:received:20", 1);

        assertTrue(res.isDuplicate());
        assertEquals(4001L, res.existingId());
        verifyNoInteractions(db);
    }

    @Test
    void requireSuccessShouldMapAllErrorCodes() {
        assertThrows(BizException.class, () -> PurchaseLedger.requireSuccess(PurchaseLedger.SALE, -1L));
        assertThrows(BizException.class, () -> PurchaseLedger.requireSuccess(PurchaseLedger.SALE, -2L));
        assertThrows(BizException.class, () -> PurchaseLedger.requireSuccess(PurchaseLedger.SALE, -4L));
        assertThrows(BizException.class, () -> PurchaseLedger.requireSuccess(PurchaseLedger.SALE, -5L));
        BizException conflict = assertThrows(BizException.class,
                () -> PurchaseLedger.requireSuccess(PurchaseLedger.SALE, -6L));
        assertTrue(conflict.getMessage().contains("不能更换"));
    }

    @Test
    void cachedPreviousShouldReadOnlyRedisAndRejectTargetOrQtyMismatch() {
        when(valueOps.get(PurchaseLedger.idemKey(PurchaseLedger.SALE, 1001L, "k1"))).thenReturn("8001:10:1");

        var hit = ledger.cachedPrevious(PurchaseLedger.SALE, 1001L, "k1", 10L, 1);
        assertNotNull(hit);
        assertEquals(8001L, hit.id());
        assertThrows(BizException.class, () -> ledger.cachedPrevious(PurchaseLedger.SALE, 1001L, "k1", 10L, 2));
        assertThrows(BizException.class, () -> ledger.cachedPrevious(PurchaseLedger.SALE, 1001L, "k1", 11L, 1));
        verifyNoInteractions(db);
    }

    @Test
    void receiptShouldServeFreshQueuingAndTerminalStatesPurelyFromRedis() {
        when(hashOps.entries(PurchaseLedger.receiptKey(9001L))).thenReturn(Map.of(
                "kind", PurchaseLedger.COUPON,
                "userId", "1001",
                "targetId", "20",
                "qty", "1",
                "state", "QUEUING",
                "reason", "",
                "createdAt", Long.toString(System.currentTimeMillis())));

        var queuing = ledger.receipt(PurchaseLedger.COUPON, 1001L, 9001L);
        assertNotNull(queuing);
        assertEquals("QUEUING", queuing.state());
        verifyNoInteractions(db);

        // Wrong user must not see another user's receipt
        when(db.query(anyString(), any(RowMapper.class), any(), any(), any())).thenReturn(List.of());
        assertNull(ledger.receipt(PurchaseLedger.COUPON, 2002L, 9001L));
    }

    @Test
    @SuppressWarnings("unchecked")
    void receiptShouldFallbackToDbAndHealCacheWhenQueuingIsStale() {
        when(hashOps.entries(PurchaseLedger.receiptKey(9002L))).thenReturn(Map.of(
                "kind", PurchaseLedger.COUPON,
                "userId", "1001",
                "targetId", "20",
                "qty", "1",
                "state", "QUEUING",
                "reason", "",
                "createdAt", Long.toString(System.currentTimeMillis() - 10_000L)));
        when(db.query(contains("FROM purchase_request WHERE"), any(RowMapper.class),
                eq(PurchaseLedger.COUPON), eq(1001L), eq(9002L)))
                .thenReturn(List.of(new PurchaseLedger.Receipt(9002L, 20L, 1, "READY", null)));

        var healed = ledger.receipt(PurchaseLedger.COUPON, 1001L, 9002L);
        assertNotNull(healed);
        assertEquals("READY", healed.state());
        verify(redis).execute(any(RedisScript.class),
                eq(List.of(PurchaseLedger.pendingKey(PurchaseLedger.COUPON, 20L),
                        PurchaseLedger.ACTIVE_PENDING_KEY, PurchaseLedger.receiptKey(9002L))),
                eq("9002"), eq("COUPON:20"), anyString());
    }

    @Test
    @SuppressWarnings("unchecked")
    void claimShouldInsertReadyDirectlyWhenNoExistingRow() {
        when(db.query(contains("FOR UPDATE"), any(RowMapper.class), eq(10L))).thenReturn(List.of(10L));
        when(db.query(contains("SELECT id, state FROM purchase_request"), any(RowMapper.class),
                eq(6001L), eq(PurchaseLedger.SALE), eq(1001L), eq("req-6001"))).thenReturn(List.of());
        when(db.update(contains("INSERT INTO purchase_request"),
                eq(6001L), eq(PurchaseLedger.SALE), eq(1001L), eq("req-6001"), eq(10L), eq(1))).thenReturn(1);

        assertTrue(ledger.claim(PurchaseLedger.SALE, 10L, 1001L, 6001L, "req-6001", 1));
    }

    @Test
    @SuppressWarnings("unchecked")
    void failByIdShouldResolveMetadataFromRedisReceiptAndUpsertFailedDirtyRow() {
        when(hashOps.entries(PurchaseLedger.receiptKey(7001L))).thenReturn(Map.of(
                "kind", PurchaseLedger.SALE,
                "userId", "1001",
                "targetId", "10",
                "qty", "1",
                "requestId", "req-7001"));

        ledger.fail(7001L, "消息投递失败");

        verify(db).update(contains("ON DUPLICATE KEY UPDATE"),
                eq(7001L), eq(PurchaseLedger.SALE), eq(1001L), eq("req-7001"), eq(10L), eq(1), eq("消息投递失败"));
        verify(redis).execute(any(RedisScript.class),
                eq(List.of(PurchaseLedger.receiptKey(7001L))), eq("消息投递失败"), anyString());
    }

    @Test
    @SuppressWarnings("unchecked")
    void rebuildShouldCollectSettledPendingIdsAndClearOnlyObservedDirtyIds() {
        when(db.query(contains("FOR UPDATE"), any(RowMapper.class), eq(10L))).thenReturn(List.of(10L));
        when(db.queryForList(contains("dirty=1"), eq(Long.class), eq(PurchaseLedger.SALE), eq(10L)))
                .thenReturn(List.of(8001L, 8002L));
        when(hashOps.keys(PurchaseLedger.pendingKey(PurchaseLedger.SALE, 10L)))
                .thenReturn(Set.of("8001", "8003"));
        when(db.query(contains("state IN ('READY','FAILED','CANCELLED')"), any(RowMapper.class), any(Object[].class)))
                .thenReturn(List.of(8001L));

        AtomicReference<PurchaseLedger.RebuildContext> captured = new AtomicReference<>();
        ledger.rebuild(PurchaseLedger.SALE, 10L, captured::set);

        assertNotNull(captured.get());
        assertEquals(Set.of(8001L), captured.get().settledIds());
        verify(db).update(contains("UPDATE purchase_request SET dirty=0 WHERE id IN"), eq(8001L), eq(8002L));
    }

    @Test
    @SuppressWarnings("unchecked")
    void sweepExpiredPendingShouldCompleteAlreadyReadyAndFailOrphanedRequests() {
        when(setOps.members(PurchaseLedger.ACTIVE_PENDING_KEY)).thenReturn(Set.of("SALE:10"));
        when(redis.execute(any(RedisScript.class),
                eq(List.of(PurchaseLedger.pendingKey(PurchaseLedger.SALE, 10L), PurchaseLedger.ACTIVE_PENDING_KEY)),
                eq("SALE:10"), anyString(), eq("200")))
                .thenReturn("9101:1001:1:1000\n9102:1002:2:1000");

        when(db.query(contains("SELECT state FROM purchase_request WHERE id=?"), any(RowMapper.class), eq(9101L)))
                .thenReturn(List.of("READY"));
        when(db.query(contains("SELECT state FROM purchase_request WHERE id=?"), any(RowMapper.class), eq(9102L)))
                .thenReturn(List.of());
        when(hashOps.entries(PurchaseLedger.receiptKey(9102L))).thenReturn(Map.of(
                "kind", PurchaseLedger.SALE,
                "userId", "1002",
                "targetId", "10",
                "qty", "2",
                "requestId", "req-9102"));

        ledger.sweepExpiredPending();

        // 9101 already READY in DB -> just clean pending in Redis, do not fail
        verify(redis).execute(any(RedisScript.class),
                eq(List.of(PurchaseLedger.pendingKey(PurchaseLedger.SALE, 10L),
                        PurchaseLedger.ACTIVE_PENDING_KEY, PurchaseLedger.receiptKey(9101L))),
                eq("9101"), eq("SALE:10"), anyString());
        verify(db, never()).update(contains("ON DUPLICATE KEY UPDATE"),
                eq(9101L), any(), any(), any(), any(), any(), any());

        // 9102 orphaned -> insert FAILED + dirty=1
        verify(db).update(contains("ON DUPLICATE KEY UPDATE"),
                eq(9102L), eq(PurchaseLedger.SALE), eq(1002L), eq("req-9102"), eq(10L), eq(2), eq("排队超时，请重新提交"));
    }
}
