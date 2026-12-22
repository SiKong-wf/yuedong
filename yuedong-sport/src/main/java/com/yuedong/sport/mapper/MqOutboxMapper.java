/*
 * 事务发件箱 Mapper。
 * 职责：提供 mq_outbox 的 CRUD、批量/单条认领、超时回收及健康巡检查询。
 * 所属层：mapper。
 * 被谁调用：OutboxService、OutboxTask、OutboxHealthCheck。
 * 依赖：MyBatis-Plus BaseMapper、MyBatis @Select/@Update。
 */
package com.yuedong.sport.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.sport.domain.entity.MqOutbox;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;
import org.apache.ibatis.annotations.Update;

import java.util.List;

/**
 * 发件箱数据访问接口。
 *
 * <p>并发控制不依赖分布式锁：主路径通过 {@link #selectPendingForUpdateSkipLocked} + {@link #claimBatch}
 * 在短事务内批量认领；保留单行 CAS {@link #claim} 作为兜底与回归测试接口。
 */
public interface MqOutboxMapper extends BaseMapper<MqOutbox> {

    /**
     * 按 id 升序取一批待发消息，保证同业务事件（如创建先于失效）的投递顺序。
     */
    @Select("SELECT * FROM mq_outbox "
            + "WHERE status = 0 AND (next_retry_at IS NULL OR next_retry_at <= NOW()) "
            + "ORDER BY id LIMIT #{limit}")
    List<MqOutbox> selectPending(@Param("limit") int limit);

    /**
     * 锁定并取一批待发消息（MySQL 8+ {@code FOR UPDATE SKIP LOCKED}）。
     *
     * <p>需在 {@code READ COMMITTED} 短事务内紧接 {@link #claimBatch} 后立即提交放锁，
     * 避免间隙锁阻塞业务写入或长事务持锁。
     */
    @Select("SELECT * FROM mq_outbox "
            + "WHERE status = 0 AND (next_retry_at IS NULL OR next_retry_at <= NOW()) "
            + "ORDER BY id LIMIT #{limit} FOR UPDATE SKIP LOCKED")
    List<MqOutbox> selectPendingForUpdateSkipLocked(@Param("limit") int limit);

    /**
     * 将本批已锁定的待发消息置为「发送中」，并绑定 {@code claim_token} 与租约到期时间。
     */
    @Update({
            "<script>",
            "UPDATE mq_outbox SET status = 3, claim_token = #{token}, ",
            "next_retry_at = DATE_ADD(NOW(), INTERVAL #{leaseSeconds} SECOND) ",
            "WHERE status = 0 AND id IN ",
            "<foreach collection='ids' item='id' open='(' separator=',' close=')'>",
            "  #{id}",
            "</foreach>",
            "</script>"
    })
    int claimBatch(@Param("ids") List<Long> ids,
                   @Param("leaseSeconds") int leaseSeconds,
                   @Param("token") String token);

    /**
     * 单行 CAS 认领（0 → 3），返回 1 表示认领成功，0 表示已被其它实例抢占。
     */
    @Update("UPDATE mq_outbox SET status = 3, claim_token = #{token}, "
            + "next_retry_at = DATE_ADD(NOW(), INTERVAL #{leaseSeconds} SECOND) "
            + "WHERE id = #{id} AND status = 0")
    int claim(@Param("id") Long id, @Param("leaseSeconds") int leaseSeconds, @Param("token") String token);

    /**
     * 回收租约到期的「发送中」消息（实例发送途中崩溃后的兜底），重置为待发。
     */
    @Update("UPDATE mq_outbox SET status = 0, claim_token = NULL, next_retry_at = NULL "
            + "WHERE status = 3 AND next_retry_at IS NOT NULL AND next_retry_at < NOW()")
    int recoverStuck();

    @Select("SELECT COUNT(*) FROM mq_outbox WHERE status = 0")
    long countPending();

    /**
     * 最老一条待发消息的等待时长（秒），无待发时返回 0。
     * 用「年龄」而非「数量」判断堆积异常，避免高峰期正常积压误报。
     */
    @Select("SELECT COALESCE(TIMESTAMPDIFF(SECOND, MIN(create_time), NOW()), 0) "
            + "FROM mq_outbox WHERE status = 0")
    long oldestPendingSeconds();

    /**
     * 今日新增的彻底失败条数（status=2），用当日增量避免历史脏数据干扰告警。
     */
    @Select("SELECT COUNT(*) FROM mq_outbox WHERE status = 2 AND create_time >= CURDATE()")
    long countFailedToday();

    /**
     * 失败原因 Top N，便于定位配置错误或代码异常。
     */
    @Select("SELECT CONCAT(COALESCE(last_error, '未知原因'), ' ×', COUNT(*)) AS reason "
            + "FROM mq_outbox WHERE status = 2 "
            + "GROUP BY last_error ORDER BY COUNT(*) DESC LIMIT #{limit}")
    List<String> topFailedReasons(@Param("limit") int limit);
}
