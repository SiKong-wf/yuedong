package com.yuedong.product.service;

import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.util.StringUtils;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;

/**
 * 秒杀与领券的纯 Redis 热路径受理 + 异步 MySQL 落库 + 绝对值对账台账。
 *
 * <p>架构原则：
 * 1) 同步受理热路径（{@link #reserve}）完全不访问 MySQL、不抢活动行锁，单次 Redis Lua 原子完成幂等校验、
 *    库存/限购扣减、在途登记（pending Hash）与回执写入（receipt Hash）；
 * 2) 消费端落库（{@link #claim}）与库存校准（{@link #rebuild}）在活动行锁内串行，
 *    重建通过 {@link InventorySnapshot} 在 Redis Lua 内原子剔除已终态 pending 并叠加并发在途预扣，保证不丢单；
 * 3) 投递失败、死信或超时兜底写入 MySQL FAILED + dirty=1，由定时恢复按数据库绝对值重建，禁止盲目增库存。</p>
 */
@Slf4j
@Service
public class PurchaseLedger {

    public static final String SALE = "SALE";
    public static final String COUPON = "COUPON";

    public static final String PENDING_KEY_PREFIX = "yuedong:purchase:pending:";
    public static final String ACTIVE_PENDING_KEY = "yuedong:purchase:pending:targets";
    public static final String RECEIPT_KEY_PREFIX = "yuedong:purchase:receipt:";
    public static final String IDEM_KEY_PREFIX = "yuedong:purchase:idem:";

    private static final long RECEIPT_TTL_MS = 86_400_000L;
    private static final long PENDING_TIMEOUT_MS = 120_000L;
    private static final long RECEIPT_DB_FALLBACK_AGE_MS = 3_000L;
    private static final int SQL_IN_BATCH_SIZE = 500;
    private static final int SWEEP_BATCH_SIZE = 200;

    private static final RedisScript<String> RESERVE_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/purchase_reserve.lua"), String.class);
    private static final RedisScript<Long> COMPLETE_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/purchase_complete.lua"), Long.class);
    private static final RedisScript<Long> FAIL_RECEIPT_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/purchase_fail_receipt.lua"), Long.class);
    private static final RedisScript<String> SWEEP_PENDING_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/purchase_sweep_pending.lua"), String.class);

    public record Request(long id, String kind, long userId, String requestId, long targetId, int qty,
                          boolean explicitRequestId) {
        public Request(long id, String kind, long userId, String requestId, long targetId, int qty) {
            this(id, kind, userId, requestId, targetId, qty, StringUtils.hasText(requestId));
        }
    }

    public record Receipt(long id, long targetId, int qty, String state, String reason) {}

    public record ReserveResult(long code, Long existingId) {
        public boolean isReserved() {
            return code == 1L;
        }

        public boolean isDuplicate() {
            return code == 2L && existingId != null;
        }

        public boolean isCacheMissing() {
            return code == -4L;
        }

        public boolean isSoldOut() {
            return code == -1L;
        }
    }

    public record RebuildContext(Set<Long> settledIds, Map<Long, Integer> legacyPending) {
        public static RebuildContext empty() {
            return new RebuildContext(Set.of(), Map.of());
        }
    }

    public record Target(String kind, long id) {}

    private record ExistingRow(long id, String state) {}

    private final JdbcTemplate db;
    private final TransactionTemplate tx;
    private final StringRedisTemplate redis;

    public PurchaseLedger(JdbcTemplate db, PlatformTransactionManager manager, StringRedisTemplate redis) {
        this.db = db;
        this.redis = redis;
        this.tx = new TransactionTemplate(manager);
        this.tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        this.tx.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
    }

    public static String pendingKey(String kind, long targetId) {
        return PENDING_KEY_PREFIX + kind + ":" + targetId;
    }

    public static String targetMember(String kind, long targetId) {
        return kind + ":" + targetId;
    }

    public static String receiptKey(long id) {
        return RECEIPT_KEY_PREFIX + id;
    }

    public static String idemKey(String kind, long userId, String requestId) {
        return IDEM_KEY_PREFIX + kind + ":" + userId + ":" + requestId;
    }

    /**
     * 售罄挡板命中且客户端显式传入 requestId 时，仅查 Redis 幂等键，避免重试已受理请求被误判为售罄，且零 DB 访问。
     */
    public Receipt cachedPrevious(String kind, long user, String key, long target, int qty) {
        if (!StringUtils.hasText(key)) {
            return null;
        }
        if (key.length() > 64) {
            throw new BizException(ErrorCode.BAD_REQUEST, "请求号过长");
        }
        String raw;
        try {
            raw = redis.opsForValue().get(idemKey(kind, user, key));
        } catch (Exception e) {
            log.warn("读取 Redis 幂等键失败，kind={}, userId={}", kind, user, e);
            return null;
        }
        if (!StringUtils.hasText(raw)) {
            return null;
        }
        String[] parts = raw.split(":");
        if (parts.length != 3) {
            return null;
        }
        long prevId = Long.parseLong(parts[0]);
        long prevTarget = Long.parseLong(parts[1]);
        int prevQty = Integer.parseInt(parts[2]);
        if (prevTarget != target || prevQty != qty) {
            throw new BizException(ErrorCode.CONFLICT, "同一请求号不能更换活动或数量");
        }
        return new Receipt(prevId, prevTarget, prevQty, "QUEUING", null);
    }

    /**
     * 纯 Redis 原子受理：单次 Lua RTT 完成幂等校验、限购与库存预扣、在途登记与回执写入，零 MySQL 读写与行锁。
     */
    public ReserveResult reserve(Request r, String stockKey, String countsKey, int limit) {
        if (r.explicitRequestId() && r.requestId().length() > 64) {
            throw new BizException(ErrorCode.BAD_REQUEST, "请求号过长");
        }
        List<String> keys = new ArrayList<>(6);
        keys.add(stockKey);
        keys.add(countsKey);
        keys.add(pendingKey(r.kind(), r.targetId()));
        keys.add(ACTIVE_PENDING_KEY);
        keys.add(receiptKey(r.id()));
        if (r.explicitRequestId()) {
            keys.add(idemKey(r.kind(), r.userId(), r.requestId()));
        }
        String raw = redis.execute(
                RESERVE_SCRIPT,
                keys,
                r.kind(),
                Long.toString(r.targetId()),
                Long.toString(r.userId()),
                Integer.toString(r.qty()),
                Integer.toString(limit),
                Long.toString(r.id()),
                r.requestId(),
                Long.toString(System.currentTimeMillis()));
        return parseReserveResult(raw);
    }

    static ReserveResult parseReserveResult(String raw) {
        if (!StringUtils.hasText(raw)) {
            return new ReserveResult(-4L, null);
        }
        int sep = raw.indexOf(':');
        if (sep < 0) {
            return new ReserveResult(Long.parseLong(raw), null);
        }
        long code = Long.parseLong(raw.substring(0, sep));
        String idPart = raw.substring(sep + 1);
        Long id = StringUtils.hasText(idPart) ? Long.valueOf(idPart) : null;
        return new ReserveResult(code, id);
    }

    public static void requireSuccess(String kind, Long code) {
        if (code == null || code == -4) throw new BizException(ErrorCode.SERVER_BUSY, "库存正在恢复，请稍后再试");
        if (code == -1) throw new BizException(ErrorCode.CONFLICT, SALE.equals(kind) ? "商品已抢光" : "优惠券已领完");
        if (code == -2) throw new BizException(ErrorCode.CONFLICT, "超出每人限购或限领数量");
        if (code == -5) throw new BizException(ErrorCode.CONFLICT, "剩余库存不足，请减少数量");
        if (code == -6) throw new BizException(ErrorCode.CONFLICT, "同一请求号不能更换活动或数量");
        if (code != 1) throw new BizException(ErrorCode.BAD_REQUEST, "申请参数错误");
    }

    /**
     * 查询受理回执：优先读 Redis（QUEUING / READY / FAILED 零 DB 压力），缺失或长耗时 QUEUING 时回退查库自愈。
     */
    public Receipt receipt(String kind, long user, long id) {
        Receipt cached = readReceiptFromRedis(kind, user, id);
        if (cached != null) {
            return cached;
        }
        return find("kind=? AND user_id=? AND id=?", kind, user, id);
    }

    private Receipt readReceiptFromRedis(String kind, long user, long id) {
        Map<Object, Object> entries;
        try {
            entries = redis.opsForHash().entries(receiptKey(id));
        } catch (Exception e) {
            log.warn("读取 Redis 回执失败，回退查库 id={}", id, e);
            return null;
        }
        if (entries == null || entries.isEmpty()) {
            return null;
        }
        String cachedKind = asString(entries.get("kind"));
        String cachedUser = asString(entries.get("userId"));
        if (!kind.equals(cachedKind) || !Long.toString(user).equals(cachedUser)) {
            return null;
        }
        long targetId = Long.parseLong(asString(entries.get("targetId")));
        int qty = Integer.parseInt(asString(entries.get("qty")));
        String state = asString(entries.get("state"));
        String reason = asString(entries.get("reason"));
        if ("READY".equals(state) || "FAILED".equals(state) || "CANCELLED".equals(state)) {
            return new Receipt(id, targetId, qty, state, StringUtils.hasText(reason) ? reason : null);
        }
        long createdAt = parseLongOrDefault(asString(entries.get("createdAt")), 0L);
        if (createdAt > 0 && System.currentTimeMillis() - createdAt >= RECEIPT_DB_FALLBACK_AGE_MS) {
            Receipt dbReceipt = find("kind=? AND user_id=? AND id=?", kind, user, id);
            if (dbReceipt != null) {
                if ("READY".equals(dbReceipt.state())) {
                    completeInCache(kind, targetId, id);
                } else if ("FAILED".equals(dbReceipt.state())) {
                    markReceiptFailedInRedis(id, dbReceipt.reason());
                }
                return dbReceipt;
            }
        }
        return new Receipt(id, targetId, qty, state, StringUtils.hasText(reason) ? reason : null);
    }

    public boolean claim(String kind, long target, long uid, long id, int qty) {
        return claim(kind, target, uid, id, null, qty);
    }

    /**
     * 必须在消费者的本地事务内调用。回滚会同时撤销 READY 写入。
     *
     * <p>与 {@link #rebuild} 共享活动行锁，确保消费落库与库存重建之间视图一致；热路径受理不参与该行锁竞争。</p>
     */
    public boolean claim(String kind, long target, long uid, long id, String requestId, int qty) {
        if (!lock(kind, target)) {
            return false;
        }
        String effectiveReqId = normalizeRequestId(requestId, id);
        List<ExistingRow> existingRows = db.query(
                "SELECT id, state FROM purchase_request WHERE id=? OR (kind=? AND user_id=? AND request_id=?)",
                (rs, i) -> new ExistingRow(rs.getLong(1), rs.getString(2)),
                id, kind, uid, effectiveReqId);
        if (!existingRows.isEmpty()) {
            for (ExistingRow row : existingRows) {
                if (row.id() == id) {
                    if ("QUEUING".equals(row.state()) || "PREPARING".equals(row.state())) {
                        return db.update("UPDATE purchase_request SET state='READY' "
                                + "WHERE id=? AND kind=? AND target_id=? AND user_id=? AND qty=? "
                                + "AND state IN ('PREPARING','QUEUING')",
                                id, kind, target, uid, qty) == 1;
                    }
                    return false;
                }
            }
            // 同 request_id 已被其他 id 处理（例如 Redis 丢失 idemKey 后客户端重试）：登记本次 id 为 FAILED+dirty 释放多余预扣
            insertDuplicateFailure(id, kind, uid, target, qty);
            return false;
        }
        try {
            return db.update("INSERT INTO purchase_request"
                    + "(id,kind,user_id,request_id,target_id,qty,state,dirty) VALUES(?,?,?,?,?,?,'READY',0)",
                    id, kind, uid, effectiveReqId, target, qty) == 1;
        } catch (DuplicateKeyException dup) {
            return false;
        }
    }

    private void insertDuplicateFailure(long id, String kind, long uid, long target, int qty) {
        db.update("INSERT INTO purchase_request"
                + "(id,kind,user_id,request_id,target_id,qty,state,reason,dirty) "
                + "VALUES(?,?,?,?,?,?,'FAILED','请求已受理，跳过重复消费',1) "
                + "ON DUPLICATE KEY UPDATE dirty=1",
                id, kind, uid, "dup-" + id, target, qty);
    }

    /**
     * 消费端事务提交后调用：异步清理在途 pending 并推进 Redis 回执为 READY（幂等、容错）。
     */
    public void completeInCache(String kind, long targetId, long id) {
        try {
            redis.execute(
                    COMPLETE_SCRIPT,
                    List.of(pendingKey(kind, targetId), ACTIVE_PENDING_KEY, receiptKey(id)),
                    Long.toString(id),
                    targetMember(kind, targetId),
                    Long.toString(RECEIPT_TTL_MS));
        } catch (Exception e) {
            log.warn("消费提交后清理在途缓存失败（将由对账自动收敛），kind={}, targetId={}, id={}", kind, targetId, id, e);
        }
    }

    public void fail(long id, String reason) {
        Request meta = readRequestFromReceipt(id);
        if (meta != null) {
            fail(meta, reason);
            return;
        }
        db.update("UPDATE purchase_request SET state='FAILED',reason=?,dirty=1 "
                + "WHERE id=? AND state IN ('PREPARING','QUEUING')", reason, id);
        markReceiptFailedInRedis(id, reason);
    }

    /**
     * 标记请求失败并触发库存绝对值校准：绝不覆盖已 READY/CANCELLED 的终态。
     */
    public void fail(Request r, String reason) {
        String effectiveReqId = normalizeRequestId(r.requestId(), r.id());
        try {
            db.update("INSERT INTO purchase_request"
                    + "(id,kind,user_id,request_id,target_id,qty,state,reason,dirty) "
                    + "VALUES(?,?,?,?,?,?,'FAILED',?,1) "
                    + "ON DUPLICATE KEY UPDATE "
                    + "reason=IF(state IN ('PREPARING','QUEUING'), VALUES(reason), reason), "
                    + "dirty=IF(state IN ('PREPARING','QUEUING'), 1, dirty), "
                    + "state=IF(state IN ('PREPARING','QUEUING'), 'FAILED', state)",
                    r.id(), r.kind(), r.userId(), effectiveReqId, r.targetId(), r.qty(), reason);
        } catch (DuplicateKeyException dup) {
            // 唯一键 (kind, user_id, request_id) 冲突时用独立占位 request_id 记录失败，确保触发库存校准
            db.update("INSERT INTO purchase_request"
                    + "(id,kind,user_id,request_id,target_id,qty,state,reason,dirty) "
                    + "VALUES(?,?,?,?,?,?,'FAILED',?,1) "
                    + "ON DUPLICATE KEY UPDATE "
                    + "reason=IF(state IN ('PREPARING','QUEUING'), VALUES(reason), reason), "
                    + "dirty=IF(state IN ('PREPARING','QUEUING'), 1, dirty), "
                    + "state=IF(state IN ('PREPARING','QUEUING'), 'FAILED', state)",
                    r.id(), r.kind(), r.userId(), "fail-" + r.id(), r.targetId(), r.qty(), reason);
        }
        markReceiptFailedInRedis(r.id(), reason);
    }

    private void markReceiptFailedInRedis(long id, String reason) {
        try {
            redis.execute(
                    FAIL_RECEIPT_SCRIPT,
                    List.of(receiptKey(id)),
                    reason == null ? "" : reason,
                    Long.toString(RECEIPT_TTL_MS));
        } catch (Exception e) {
            log.warn("更新 Redis 失败回执异常，id={}", id, e);
        }
    }

    private Request readRequestFromReceipt(long id) {
        Map<Object, Object> entries;
        try {
            entries = redis.opsForHash().entries(receiptKey(id));
        } catch (Exception e) {
            log.warn("读取 Redis 回执元数据失败，id={}", id, e);
            return null;
        }
        if (entries == null || entries.isEmpty()) {
            return null;
        }
        String kind = asString(entries.get("kind"));
        String userStr = asString(entries.get("userId"));
        String targetStr = asString(entries.get("targetId"));
        String qtyStr = asString(entries.get("qty"));
        String reqId = asString(entries.get("requestId"));
        if (!StringUtils.hasText(kind) || !StringUtils.hasText(userStr)
                || !StringUtils.hasText(targetStr) || !StringUtils.hasText(qtyStr)) {
            return null;
        }
        return new Request(id, kind, Long.parseLong(userStr),
                normalizeRequestId(reqId, id), Long.parseLong(targetStr), Integer.parseInt(qtyStr), false);
    }

    /**
     * 并发安全的库存重建入口：仅锁活动行以与消费者/取消单隔离，不阻塞热路径 Redis 预扣。
     *
     * <p>步骤：锁活动行 → 记录当前 dirty 行 → 读 Redis 在途 pending IDs → 查库筛出已终态 settledIds
     * → 执行写入回调（Redis Lua 原子移除 settledIds 并叠加剩余/新增在途预扣）→ 仅清除本次快照前观测到的 dirty 标记。</p>
     */
    public void rebuild(String kind, long id, Consumer<RebuildContext> writer) {
        tx.executeWithoutResult(s -> {
            lock(kind, id);
            List<Long> dirtyIds = db.queryForList(
                    "SELECT id FROM purchase_request WHERE kind=? AND target_id=? AND dirty=1",
                    Long.class, kind, id);

            Set<Long> pendingIds = readPendingIds(kind, id);
            Set<Long> settledIds = querySettledIds(pendingIds);
            Map<Long, Integer> legacyPending = queryLegacyQueuingExcluding(kind, id, pendingIds);

            writer.accept(new RebuildContext(settledIds, legacyPending));

            clearDirtyIds(dirtyIds);
        });
    }

    /**
     * 扫描超时未落库的在途预扣（覆盖“Redis 已扣但进程崩溃未发 MQ”窗口）以及 MySQL 中所有 dirty 校准任务。
     */
    public List<Target> repairs() {
        sweepExpiredPending();
        db.update("UPDATE purchase_request SET state='FAILED',dirty=1,reason='排队超时，请重新提交' "
                + "WHERE state IN ('PREPARING','QUEUING') AND created_at < NOW() - INTERVAL 2 MINUTE LIMIT 200");
        return db.query("SELECT DISTINCT kind,target_id FROM purchase_request WHERE dirty=1 LIMIT 100",
                (rs, i) -> new Target(rs.getString(1), rs.getLong(2)));
    }

    void sweepExpiredPending() {
        Set<String> members;
        try {
            members = redis.opsForSet().members(ACTIVE_PENDING_KEY);
        } catch (Exception e) {
            log.warn("读取活跃在途集合失败", e);
            return;
        }
        if (members == null || members.isEmpty()) {
            return;
        }
        long cutoffMs = System.currentTimeMillis() - PENDING_TIMEOUT_MS;
        for (String member : members) {
            int sep = member.indexOf(':');
            if (sep <= 0 || sep >= member.length() - 1) {
                continue;
            }
            String kind = member.substring(0, sep);
            long targetId;
            try {
                targetId = Long.parseLong(member.substring(sep + 1));
            } catch (NumberFormatException e) {
                continue;
            }
            String raw;
            try {
                raw = redis.execute(
                        SWEEP_PENDING_SCRIPT,
                        List.of(pendingKey(kind, targetId), ACTIVE_PENDING_KEY),
                        member,
                        Long.toString(cutoffMs),
                        Integer.toString(SWEEP_BATCH_SIZE));
            } catch (Exception e) {
                log.warn("扫描超时在途预扣失败，target={}", member, e);
                continue;
            }
            if (!StringUtils.hasText(raw)) {
                continue;
            }
            for (String line : raw.split("\n")) {
                if (!StringUtils.hasText(line)) {
                    continue;
                }
                String[] parts = line.split(":");
                if (parts.length < 3) {
                    continue;
                }
                long orderId = Long.parseLong(parts[0]);
                long userId = Long.parseLong(parts[1]);
                int qty = Integer.parseInt(parts[2]);
                String dbState = db.query("SELECT state FROM purchase_request WHERE id=?",
                        (rs, i) -> rs.getString(1), orderId).stream().findFirst().orElse(null);
                if ("READY".equals(dbState) || "CANCELLED".equals(dbState)) {
                    completeInCache(kind, targetId, orderId);
                    continue;
                }
                Request meta = readRequestFromReceipt(orderId);
                String reqId = meta != null ? meta.requestId() : "timeout-" + orderId;
                fail(new Request(orderId, kind, userId, reqId, targetId, qty, false), "排队超时，请重新提交");
            }
        }
    }

    private Set<Long> readPendingIds(String kind, long targetId) {
        Set<Object> rawKeys;
        try {
            rawKeys = redis.opsForHash().keys(pendingKey(kind, targetId));
        } catch (Exception e) {
            log.warn("读取 Redis 在途订单集合失败，kind={}, targetId={}", kind, targetId, e);
            return Set.of();
        }
        if (rawKeys == null || rawKeys.isEmpty()) {
            return Set.of();
        }
        Set<Long> ids = new HashSet<>(rawKeys.size());
        for (Object key : rawKeys) {
            if (key != null) {
                try {
                    ids.add(Long.valueOf(key.toString()));
                } catch (NumberFormatException ignored) {
                }
            }
        }
        return ids;
    }

    private Set<Long> querySettledIds(Collection<Long> pendingIds) {
        if (pendingIds == null || pendingIds.isEmpty()) {
            return Set.of();
        }
        List<Long> idList = new ArrayList<>(pendingIds);
        Set<Long> settled = new HashSet<>();
        for (int start = 0; start < idList.size(); start += SQL_IN_BATCH_SIZE) {
            List<Long> batch = idList.subList(start, Math.min(start + SQL_IN_BATCH_SIZE, idList.size()));
            String placeholders = String.join(",", Collections.nCopies(batch.size(), "?"));
            List<Long> found = db.query(
                    "SELECT id FROM purchase_request WHERE id IN (" + placeholders
                            + ") AND state IN ('READY','FAILED','CANCELLED')",
                    (rs, i) -> rs.getLong(1),
                    batch.toArray());
            settled.addAll(found);
        }
        return settled;
    }

    private Map<Long, Integer> queryLegacyQueuingExcluding(String kind, long targetId, Set<Long> redisPendingIds) {
        Map<Long, Integer> legacy = new HashMap<>();
        db.query("SELECT id, user_id, qty FROM purchase_request WHERE kind=? AND target_id=? AND state='QUEUING'",
                rs -> {
                    long rowId = rs.getLong(1);
                    if (!redisPendingIds.contains(rowId)) {
                        legacy.merge(rs.getLong(2), rs.getInt(3), Integer::sum);
                    }
                }, kind, targetId);
        return legacy;
    }

    private void clearDirtyIds(List<Long> dirtyIds) {
        if (dirtyIds == null || dirtyIds.isEmpty()) {
            return;
        }
        for (int start = 0; start < dirtyIds.size(); start += SQL_IN_BATCH_SIZE) {
            List<Long> batch = dirtyIds.subList(start, Math.min(start + SQL_IN_BATCH_SIZE, dirtyIds.size()));
            String placeholders = String.join(",", Collections.nCopies(batch.size(), "?"));
            db.update("UPDATE purchase_request SET dirty=0 WHERE id IN (" + placeholders + ")", batch.toArray());
        }
    }

    private Receipt find(String filter, Object... args) {
        return db.query("SELECT id,target_id,qty,state,reason FROM purchase_request WHERE " + filter,
                (rs, i) -> new Receipt(rs.getLong(1), rs.getLong(2), rs.getInt(3), rs.getString(4),
                        rs.getString(5)), args).stream().findFirst().orElse(null);
    }

    private boolean lock(String kind, long id) {
        String sql = SALE.equals(kind) ? "SELECT id FROM seckill_product WHERE id=? FOR UPDATE"
                : "SELECT id FROM coupon WHERE id=? FOR UPDATE";
        return !db.query(sql, (rs, i) -> rs.getLong(1), id).isEmpty();
    }

    private static String normalizeRequestId(String requestId, long id) {
        if (!StringUtils.hasText(requestId)) {
            return "auto-" + id;
        }
        return requestId.length() > 64 ? requestId.substring(0, 64) : requestId;
    }

    private static String asString(Object val) {
        return val == null ? null : val.toString();
    }

    private static long parseLongOrDefault(String s, long fallback) {
        if (!StringUtils.hasText(s)) {
            return fallback;
        }
        try {
            return Long.parseLong(s);
        } catch (NumberFormatException e) {
            return fallback;
        }
    }
}
