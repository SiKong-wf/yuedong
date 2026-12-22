/*
 * 职责：消费异步领券消息并经 PurchaseLedger 幂等落库，监听死信队列标记失败并触发库存校准。
 * 所属层：mq（消费者）
 * 被谁调用：Spring AMQP 监听容器
 * 依赖：CouponMapper、UserCouponMapper、PurchaseLedger、TransactionTemplate
 */
package com.yuedong.product.mq;

import com.yuedong.product.service.PurchaseLedger;
import com.yuedong.product.config.RabbitConfig;
import com.yuedong.product.domain.dto.CouponReceiveMessage;
import com.yuedong.product.domain.entity.UserCoupon;
import com.yuedong.product.mapper.CouponMapper;
import com.yuedong.product.mapper.UserCouponMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.AmqpRejectAndDontRequeueException;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

@Slf4j
@Component
@RequiredArgsConstructor
public class CouponReceiveConsumer {

    private final CouponMapper couponMapper;
    private final UserCouponMapper userCouponMapper;
    private final PurchaseLedger ledger;
    private final TransactionTemplate transactionTemplate;

    @RabbitListener(queues = RabbitConfig.COUPON_RECEIVE_QUEUE)
    public void onCouponReceive(CouponReceiveMessage msg) {
        if (msg == null || msg.getUserCouponId() == null || msg.getCouponId() == null || msg.getUserId() == null) {
            log.warn("忽略非法领券消息：{}", msg);
            return;
        }
        handleCouponReceive(msg);
    }

    /**
     * 重试耗尽或被拒收的领券消息入死信后，经 PurchaseLedger 标记失败并触发库存校准。
     */
    @RabbitListener(queues = RabbitConfig.COUPON_RECEIVE_DLQ)
    public void onCouponReceiveDlq(CouponReceiveMessage msg) {
        if (msg == null) {
            return;
        }
        log.error("领券消息进入死信队列，执行 Redis 反向补偿：userCouponId={}, couponId={}, userId={}",
                msg.getUserCouponId(), msg.getCouponId(), msg.getUserId());
        if (msg.getUserCouponId() != null) {
            if (msg.getCouponId() != null && msg.getUserId() != null) {
                ledger.fail(new PurchaseLedger.Request(
                        msg.getUserCouponId(), PurchaseLedger.COUPON, msg.getUserId(),
                        msg.getRequestId(), msg.getCouponId(), 1, false), "领券未成功，正在校准库存");
            } else {
                ledger.fail(msg.getUserCouponId(), "领券未成功，正在校准库存");
            }
        }
    }

    /**
     * 在单事务内经 PurchaseLedger 幂等认领、扣减券模板余量并落库用户券；提交后推进 Redis 回执为 READY。
     */
    public void handleCouponReceive(CouponReceiveMessage msg) {
        boolean[] claimed = {false};
        transactionTemplate.executeWithoutResult(status -> {
            if (!ledger.claim(PurchaseLedger.COUPON, msg.getCouponId(), msg.getUserId(),
                    msg.getUserCouponId(), msg.getRequestId(), 1)) return;
            claimed[0] = true;
            if (userCouponMapper.selectById(msg.getUserCouponId()) != null) return;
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
            userCouponMapper.insert(uc);
        });
        if (claimed[0]) {
            ledger.completeInCache(PurchaseLedger.COUPON, msg.getCouponId(), msg.getUserCouponId());
        }
    }
}
