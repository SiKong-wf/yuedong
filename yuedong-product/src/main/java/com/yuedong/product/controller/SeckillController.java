/*
 * 职责：前台秒杀商品接口，提供活动列表、秒杀下单入口及排队结果轮询。
 * 所属层：controller
 * 被谁调用：yuedong-web 经网关 /api/seckill/** 转发
 * 依赖：SeckillService
 */
package com.yuedong.product.controller;

import com.yuedong.common.domain.R;
import com.yuedong.product.domain.dto.SeckillOrderDTO;
import com.yuedong.product.domain.vo.SeckillOrderResultVO;
import com.yuedong.product.domain.vo.SeckillOrderSubmitVO;
import com.yuedong.product.domain.vo.SeckillProductVO;
import com.yuedong.product.service.SeckillService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/seckill")
@RequiredArgsConstructor
public class SeckillController {

    private final SeckillService seckillService;

    /**
     * 查询进行中的秒杀活动列表（公开读，已登录时附带个人已购件数）。
     */
    @GetMapping("/list")
    public R<List<SeckillProductVO>> list() {
        return R.ok(seckillService.listActive());
    }

    /**
     * 签发带服务端时间戳与签名的抢购请求令牌（用于售罄挡板时间窗防穿透与幂等重试）。
     */
    @PostMapping("/{seckillId}/token")
    public R<Map<String, String>> issueToken(@PathVariable("seckillId") Long seckillId) {
        return R.ok(Map.of("requestId", seckillService.issueOrderToken(seckillId)));
    }

    /**
     * 提交秒杀抢购请求（Redis Lua 预扣 + MQ 异步落库）。
     */
    @PostMapping("/{seckillId}/order")
    public R<SeckillOrderSubmitVO> submitOrder(@PathVariable("seckillId") Long seckillId,
                                               @Valid @RequestBody(required = false) SeckillOrderDTO dto) {
        return R.ok(seckillService.submitOrder(seckillId, dto));
    }

    /**
     * 轮询查询秒杀下单结果（QUEUING / CREATED / FAILED）。
     */
    @GetMapping("/orders/{orderId}/result")
    public R<SeckillOrderResultVO> queryResult(@PathVariable("orderId") Long orderId) {
        return R.ok(seckillService.queryOrderResult(orderId));
    }
}
