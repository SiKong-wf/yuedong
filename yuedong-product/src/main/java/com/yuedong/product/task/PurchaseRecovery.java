package com.yuedong.product.task;

import com.yuedong.product.service.CouponService;
import com.yuedong.product.service.PurchaseLedger;
import com.yuedong.product.service.SeckillService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Slf4j
@Component
@RequiredArgsConstructor
public class PurchaseRecovery {
    private final PurchaseLedger ledger;
    private final CouponService coupons;
    private final SeckillService sales;

    @Scheduled(fixedDelay = 1000)
    public void recover() {
        for (var target : ledger.repairs()) {
            try {
                if (PurchaseLedger.SALE.equals(target.kind())) sales.rebuildInventory(target.id());
                else coupons.reheat(target.id());
            } catch (RuntimeException e) {
                log.warn("库存校准失败，保留恢复任务 {}", target, e);
            }
        }
    }
}
