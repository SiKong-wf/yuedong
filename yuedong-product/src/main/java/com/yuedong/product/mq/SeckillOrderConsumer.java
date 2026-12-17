/*
 * 职责：消费秒杀异步下单消息并落库、投递 15 分钟延迟关单消息、监听死信队列补偿并记录失败状态、执行延迟关单。
 * 所属层：mq（消费者）
 * 被谁调用：Spring AMQP 监听容器
 * 依赖：SeckillProductMapper、SportOrderMapper、SportOrderItemMapper、SeckillCacheService、OrderService、RabbitTemplate、TransactionTemplate
 */
package com.yuedong.product.mq;

import com.yuedong.product.service.PurchaseLedger;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.yuedong.product.config.RabbitConfig;
import com.yuedong.product.domain.dto.SeckillOrderMessage;
import com.yuedong.product.domain.entity.SportOrder;
import com.yuedong.product.domain.entity.SportOrderItem;
import com.yuedong.product.mapper.SeckillProductMapper;
import com.yuedong.product.mapper.SportOrderItemMapper;
import com.yuedong.product.mapper.SportOrderMapper;
import com.yuedong.product.service.OrderService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.AmqpRejectAndDontRequeueException;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.concurrent.ThreadLocalRandom;

/**
 * 秒杀订单异步消费者、延迟关单消费与死信补偿器。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class SeckillOrderConsumer {

    private final SeckillProductMapper seckillProductMapper;
    private final SportOrderMapper orderMapper;
    private final SportOrderItemMapper orderItemMapper;
    private final PurchaseLedger ledger;
    private final OrderService orderService;
    private final RabbitTemplate rabbitTemplate;
    private final TransactionTemplate transactionTemplate;
    @org.springframework.beans.factory.annotation.Value("${yuedong.seckill.pay-timeout-ms:900000}")
    private long payTimeoutMs = 900_000L;

    /**
     * 消费秒杀下单消息：幂等检查 → DB 限购校验 → 原子扣减秒杀库存 → 创建订单与明细 → 投递延迟关单。
     */
    @RabbitListener(queues = RabbitConfig.SECKILL_ORDER_QUEUE)
    public void onSeckillOrder(SeckillOrderMessage msg) {
        if (msg == null || msg.getOrderId() == null || msg.getSeckillId() == null
                || msg.getUserId() == null || msg.getQuantity() == null || msg.getQuantity() <= 0) {
            log.warn("忽略非法秒杀消息：{}", msg);
            return;
        }
        handleOrderCreate(msg);
    }

    /**
     * 消费死信队列消息：重试耗尽或被拒收的下单消息，负责回补 Redis 库存和限购名额并记录失败状态供前端快速感知。
     */
    @RabbitListener(queues = RabbitConfig.SECKILL_ORDER_DLQ)
    public void onSeckillOrderDlq(SeckillOrderMessage msg) {
        if (msg == null) {
            return;
        }
        log.error("秒杀订单消息进入死信队列，执行 Redis 反向补偿：orderId={}, seckillId={}, userId={}, qty={}",
                msg.getOrderId(), msg.getSeckillId(), msg.getUserId(), msg.getQuantity());
        if (msg.getOrderId() != null) {
            if (msg.getSeckillId() != null && msg.getUserId() != null) {
                int qty = msg.getQuantity() == null || msg.getQuantity() <= 0 ? 1 : msg.getQuantity();
                ledger.fail(new PurchaseLedger.Request(
                        msg.getOrderId(), PurchaseLedger.SALE, msg.getUserId(),
                        msg.getRequestId(), msg.getSeckillId(), qty, false), "下单未成功，正在校准库存");
            } else {
                ledger.fail(msg.getOrderId(), "下单未成功，正在校准库存");
            }
        }
    }

    /**
     * 消费 15 分钟延迟关单队列：仅关停仍为待支付（status=0）的秒杀订单并回补库存。
     */
    @RabbitListener(queues = RabbitConfig.SECKILL_ORDER_CLOSE_QUEUE)
    public void onSeckillOrderClose(Long orderId) {
        if (orderId == null) {
            return;
        }
        try {
            orderService.closeTimeoutSeckillOrder(orderId);
        } catch (Exception e) {
            log.error("延迟关闭秒杀超时订单失败，orderId={}", orderId, e);
            throw e;
        }
    }

    /**
     * 执行事务落库；业务校验失败写入失败标记并直接拒收进死信触发补偿，瞬时异常交由 Spring AMQP 重试。
     */
    public void handleOrderCreate(SeckillOrderMessage msg) {
        boolean[] shouldSendDelayClose = {false};
        boolean[] claimed = {false};
        transactionTemplate.executeWithoutResult(status -> {
            if (!ledger.claim(PurchaseLedger.SALE, msg.getSeckillId(), msg.getUserId(),
                    msg.getOrderId(), msg.getRequestId(), msg.getQuantity())) return;
            claimed[0] = true;
            SportOrder existed = orderMapper.selectOne(new LambdaQueryWrapper<SportOrder>()
                    .eq(SportOrder::getUserId, msg.getUserId())
                    .eq(SportOrder::getRequestId, msg.getRequestId()));
            if (existed != null) {
                if (!msg.getOrderId().equals(existed.getId())) {
                    throw new AmqpRejectAndDontRequeueException("请求号已用于其他订单");
                }
                if (Integer.valueOf(0).equals(existed.getStatus())) {
                    shouldSendDelayClose[0] = true;
                }
                return;
            }

            int bought = orderMapper.sumUserBoughtInSeckill(msg.getSeckillId(), msg.getUserId());
            if (msg.getPerUserLimit() != null && msg.getPerUserLimit() > 0
                    && bought + msg.getQuantity() > msg.getPerUserLimit()) {
                String reason = "超出秒杀每人限购数量";
                throw new AmqpRejectAndDontRequeueException(reason);
            }

            int updated = seckillProductMapper.decrStock(msg.getSeckillId(), msg.getQuantity());
            if (updated == 0) {
                String reason = "秒杀库存不足或活动已结束";
                throw new AmqpRejectAndDontRequeueException(reason);
            }

            int total = OrderService.checkedTotal(msg.getSeckillPrice(), msg.getQuantity());
            SportOrder order = new SportOrder();
            order.setId(msg.getOrderId());
            order.setOrderNo(orderNo(msg.getOrderId()));
            order.setRequestId(msg.getRequestId());
            order.setUserId(msg.getUserId());
            order.setSeckillId(msg.getSeckillId());
            order.setTotalAmount(total);
            order.setDiscountAmount(0);
            order.setPayAmount(total);
            order.setStatus(0);
            order.setCreateTime(java.time.LocalDateTime.now());
            order.setExpireAt(order.getCreateTime().plus(java.time.Duration.ofMillis(payTimeoutMs)));
            orderMapper.insert(order);

            SportOrderItem item = new SportOrderItem();
            item.setOrderId(order.getId());
            item.setProductId(msg.getProductId());
            item.setProductName(msg.getProductName());
            item.setProductCover(msg.getProductCover());
            item.setPrice(msg.getSeckillPrice());
            item.setQuantity(msg.getQuantity());
            item.setDiscountAmount(0);
            item.setRealAmount(total);
            orderItemMapper.insert(item);
            shouldSendDelayClose[0] = true;
        });

        if (claimed[0]) {
            ledger.completeInCache(PurchaseLedger.SALE, msg.getSeckillId(), msg.getOrderId());
        }
        if (shouldSendDelayClose[0]) {
            sendDelayCloseMessage(msg.getOrderId());
        }
    }

    private void sendDelayCloseMessage(Long orderId) {
        try {
            rabbitTemplate.convertAndSend(
                    RabbitConfig.SECKILL_EXCHANGE, RabbitConfig.SECKILL_ORDER_DELAY_KEY, orderId);
        } catch (Exception e) {
            log.warn("发送秒杀订单延迟关单消息失败（将由定时扫表兜底），orderId={}", orderId, e);
        }
    }

    private String orderNo(Long orderId) {
        return "YD" + orderId;
    }
}
