/*
 * 事务发件箱 Mapper。
 * 职责：提供 mq_outbox 的 CRUD，以及投递任务需要的「取待发」「认领」「回收超时」三条语句。
 * 所属层：mapper。
 * 被谁调用：OutboxService、OutboxTask。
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
 * 发件箱数据访问接口，由 {@code @MapperScan} 注册为代理 Bean。
 *
 * <p>并发控制不使用分布式锁，而是「条件更新认领」：{@link #claim} 只有把行从 0 改成 3 的那个实例
 * 返回 1，其它实例返回 0 直接跳过。这样多副本部署时无需额外的 Redis 锁。
 */
public interface MqOutboxMapper extends BaseMapper<MqOutbox> {

    /**
     * 取一批待发消息，按 id 升序保证投递顺序（创建事件先于失效事件）。
     *
     * @param limit 单批上限
     */
    @Select("SELECT * FROM mq_outbox "
            + "WHERE status = 0 AND (next_retry_at IS NULL OR next_retry_at <= NOW()) "
            + "ORDER BY id LIMIT #{limit}")
    List<MqOutbox> selectPending(@Param("limit") int limit);

    /**
     * 认领一条消息：仅当仍为「待发」时改成「发送中」，并设置租约到期时间。
     *
     * @return 1 表示认领成功（本次由我发送）；0 表示已被其它实例抢先
     */
    @Update("UPDATE mq_outbox SET status = 3, claim_token = #{token}, "
            + "next_retry_at = DATE_ADD(NOW(), INTERVAL #{leaseSeconds} SECOND) "
            + "WHERE id = #{id} AND status = 0")
    int claim(@Param("id") Long id, @Param("leaseSeconds") int leaseSeconds, @Param("token") String token);

    /**
     * 回收超时的「发送中」：实例在发送途中崩溃时，行会停在 3，租约到期后回到待发。
     *
     * @return 回收条数
     */
    @Update("UPDATE mq_outbox SET status = 0, claim_token = NULL, next_retry_at = NULL "
            + "WHERE status = 3 AND next_retry_at IS NOT NULL AND next_retry_at < NOW()")
    int recoverStuck();

    /**
     * 待发消息条数。
     */
    @Select("SELECT COUNT(*) FROM mq_outbox WHERE status = 0")
    long countPending();

    /**
     * 最老一条待发消息已经等了多久（秒）。没有待发消息时返回 0。
     *
     * <p>用「年龄」而不是「数量」判断投递是否卡住：高峰期进来 500 条是正常的，
     * 但正常情况 2 秒内就该发出去，等待超过阈值才是异常。
     */
    @Select("SELECT COALESCE(TIMESTAMPDIFF(SECOND, MIN(create_time), NOW()), 0) "
            + "FROM mq_outbox WHERE status = 0")
    long oldestPendingSeconds();

    /**
     * 今天新增的彻底失败条数（status=2）。用增量而不是总数，避免历史脏数据干扰判断。
     */
    @Select("SELECT COUNT(*) FROM mq_outbox WHERE status = 2 AND create_time >= CURDATE()")
    long countFailedToday();

    /**
     * 失败原因 Top N，用于判断该改配置还是改代码。
     */
    @Select("SELECT CONCAT(COALESCE(last_error, '未知原因'), ' ×', COUNT(*)) AS reason "
            + "FROM mq_outbox WHERE status = 2 "
            + "GROUP BY last_error ORDER BY COUNT(*) DESC LIMIT #{limit}")
    List<String> topFailedReasons(@Param("limit") int limit);
}
