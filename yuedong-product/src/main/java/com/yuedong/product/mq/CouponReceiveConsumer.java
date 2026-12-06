/*
 * 职责：消费异步领券消息落库（以预生成雪花主键 id 判重实现幂等），以及监听死信队列补偿回滚 Redis 名额。
 * 所属层：mq（消费者）
 * 被谁调用：Spring AMQP 监听容器
 * 依赖：CouponMapper、UserCouponMapper、CouponCacheService、TransactionTemplate
 */
package com.yuedong.product.mq;

import com.yuedong.product.config.RabbitConfig;
import com.yuedong.product.domain.dto.CouponReceiveMessage;
import com.yuedong.product.domain.entity.UserCoupon;
import com.yuedong.product.mapper.CouponMapper;
import com.yuedong.product.mapper.UserCouponMapper;
import com.yuedong.product.service.CouponCacheService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.AmqpRejectAndDontRequeueException;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * 优惠券异步领取消费者与死信补偿器。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class CouponReceiveConsumer {

    private final CouponMapper couponMapper;
    private final UserCouponMapper userCouponMapper;
    private final CouponCacheService couponCacheService;
    private final TransactionTemplate transactionTemplate;

    /**
     * 消费异步领券消息：占 DB 名额 → 指定雪花主键落库 user_coupon。
     */
    @RabbitListener(queues = RabbitConfig.COUPON_RECEIVE_QUEUE)
    public void onCouponReceive(CouponReceiveMessage msg) {
        if (msg == null || msg.getUserCouponId() == null || msg.getCouponId() == null || msg.getUserId() == null) {
            log.warn("忽略非法领券消息：{}", msg);
            return;
        }
        handleCouponReceive(msg);
    }

    /**
     * 消费死信队列消息：重试耗尽或被拒收的领券消息，负责回补 Redis 名额与个人已领计数。
     */
    @RabbitListener(queues = RabbitConfig.COUPON_RECEIVE_DLQ)
    public void onCouponReceiveDlq(CouponReceiveMessage msg) {
        if (msg == null) {
            return;
        }
        log.error("领券消息进入死信队列，执行 Redis 反向补偿：userCouponId={}, couponId={}, userId={}",
                msg.getUserCouponId(), msg.getCouponId(), msg.getUserId());
        couponCacheService.rollback(msg.getCouponId(), msg.getUserId());
    }

    /**
     * 在单事务内扣减券模板余量并落库用户券；主键冲突说明消息已消费过，回滚计数并返回完成幂等。
     */
    public void handleCouponReceive(CouponReceiveMessage msg) {
        transactionTemplate.executeWithoutResult(status -> {
            int issued = couponMapper.incrIssueNum(msg.getCouponId());
            if (issued == 0) {
                throw new AmqpRejectAndDontRequeueException("优惠券已领完或未启用");
            }
            UserCoupon uc = new UserCoupon();
            uc.setId(msg.getUserCouponId());
            uc.setUserId(msg.getUserId());
            uc.setCouponId(msg.getCouponId());
            uc.setTermBeginTime(msg.getTermBeginTime());
            uc.setTermEndTime(msg.getTermEndTime());
            uc.setStatus(1);
            try {
                userCouponMapper.insert(uc);
            } catch (DuplicateKeyException e) {
                // 预生成雪花主键已存在，说明消息重复消费；回滚上面刚累加的 issue_num 后幂等结束
                status.setRollbackOnly();
            }
        });
    }
}
