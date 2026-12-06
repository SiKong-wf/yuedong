/*
 * 职责：优惠券全链路单元测试，覆盖优惠试算、参数校验、独立预热、启停开关、零DB列表、时间窗校验、Lua预扣、MQ回调补偿与异步落库幂等。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 */

package com.yuedong.product.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.exception.BizException;
import com.yuedong.product.config.RabbitConfig;
import com.yuedong.product.domain.dto.CouponFormDTO;
import com.yuedong.product.domain.dto.CouponReceiveMessage;
import com.yuedong.product.domain.entity.Coupon;
import com.yuedong.product.domain.entity.UserCoupon;
import com.yuedong.product.domain.vo.CouponReceiveVO;
import com.yuedong.product.domain.vo.CouponVO;
import com.yuedong.product.mapper.CouponMapper;
import com.yuedong.product.mapper.UserCouponMapper;
import com.yuedong.product.mq.CouponReceiveConsumer;
import com.yuedong.product.mq.SeckillMqCallbackRegistrar;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.amqp.AmqpRejectAndDontRequeueException;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageProperties;
import org.springframework.amqp.core.ReturnedMessage;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.HashOperations;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.data.redis.core.ZSetOperations;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyDouble;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 优惠券服务与异步领券全链路单元测试。
 */
@ExtendWith(MockitoExtension.class)
class CouponServiceTest {

    @Mock
    private CouponMapper couponMapper;
    @Mock
    private UserCouponMapper userCouponMapper;
    @Mock
    private StringRedisTemplate redisTemplate;
    @Mock
    private ValueOperations<String, String> valueOperations;
    @Mock
    private HashOperations<String, Object, Object> hashOperations;
    @Mock
    private ZSetOperations<String, String> zSetOperations;
    @Mock
    private RabbitTemplate rabbitTemplate;
    @Mock
    private SeckillCacheService seckillCacheService;

    private ObjectMapper objectMapper;
    private CouponCacheService cacheService;
    private CouponService couponService;
    private CouponReceiveConsumer consumer;
    private SeckillMqCallbackRegistrar callbackRegistrar;
    private TransactionStatus txStatus;

    @BeforeAll
    static void initMeta() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, Coupon.class);
        TableInfoHelper.initTableInfo(assistant, UserCoupon.class);
    }

    @BeforeEach
    void setUp() {
        objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());
        lenient().when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        lenient().when(redisTemplate.opsForHash()).thenReturn(hashOperations);
        lenient().when(redisTemplate.opsForZSet()).thenReturn(zSetOperations);

        cacheService = new CouponCacheService(redisTemplate, objectMapper);
        couponService = new CouponService(couponMapper, userCouponMapper, cacheService, rabbitTemplate);

        txStatus = mock(TransactionStatus.class);
        TransactionTemplate txTemplate = new TransactionTemplate() {
            @Override
            public <T> T execute(org.springframework.transaction.support.TransactionCallback<T> action) {
                return action.doInTransaction(txStatus);
            }
        };
        consumer = new CouponReceiveConsumer(couponMapper, userCouponMapper, cacheService, txTemplate);
        callbackRegistrar = new SeckillMqCallbackRegistrar(rabbitTemplate, seckillCacheService, cacheService);
        UserContext.set(1001L, "runner", "USER");
    }

    @AfterEach
    void tearDown() {
        UserContext.clear();
    }

    @Test
    void noThresholdShouldCapAtOrderAmount() {
        Coupon coupon = coupon(1, 1000);
        assertEquals(1000, couponService.calculateDiscount(coupon, 5000));
        assertEquals(500, couponService.calculateDiscount(coupon, 500));
    }

    @Test
    void rateDiscountShouldComputePercentageOff() {
        Coupon coupon = coupon(2, 80);
        assertEquals(2000, couponService.calculateDiscount(coupon, 10000));
    }

    @Test
    void unsupportedTypeOrZeroTotalShouldReturnZero() {
        assertEquals(0, couponService.calculateDiscount(coupon(3, 1000), 10000));
        assertEquals(0, couponService.calculateDiscount(coupon(1, 1000), 0));
    }

    @Test
    void createCouponShouldRejectUnsupportedTypeOrInvalidRate() {
        CouponFormDTO badType = new CouponFormDTO();
        badType.setName("旧满减");
        badType.setDiscountType(4);
        badType.setDiscountValue(3000);
        assertThrows(BizException.class, () -> couponService.createCoupon(badType));

        CouponFormDTO badRate = new CouponFormDTO();
        badRate.setName("非法折扣");
        badRate.setDiscountType(2);
        badRate.setDiscountValue(100);
        assertThrows(BizException.class, () -> couponService.createCoupon(badRate));
    }

    @Test
    void preheatShouldLoadRedisWithoutChangingDbStatus() {
        Coupon c = couponEntity(2001L, 1, 100, 10, 1,
                LocalDateTime.now().plusHours(1), LocalDateTime.now().plusDays(5));
        UserCouponMapper.UserReceived ur = new UserCouponMapper.UserReceived();
        ur.setUserId(88L);
        ur.setCount(1);
        when(couponMapper.selectById(2001L)).thenReturn(c);
        when(userCouponMapper.listUserReceivedCounts(2001L)).thenReturn(List.of(ur));

        couponService.preheat(2001L);

        verify(couponMapper, never()).update(any(), any());
        verify(valueOperations).set(eq("yuedong:coupon:info:2001"), anyString(), any(Duration.class));
        verify(valueOperations).set(eq("yuedong:coupon:stock:2001"), eq("90"), any(Duration.class));
        verify(hashOperations).putAll(eq("yuedong:coupon:received:2001"), anyMap());
        verify(zSetOperations).remove(CouponCacheService.ACTIVE_IDS_KEY, "2001");
    }

    @Test
    void issueWhenAlreadyPreheatedShouldEnableWithoutOverwritingStock() {
        Coupon c = couponEntity(2002L, 1, 50, 0, 1,
                LocalDateTime.now().minusMinutes(5), LocalDateTime.now().plusDays(3));
        when(couponMapper.selectById(2002L)).thenReturn(c);
        when(valueOperations.get("yuedong:coupon:stock:2002")).thenReturn("42");

        couponService.issue(2002L);

        verify(couponMapper).update(eq(null), any());
        verify(valueOperations).set(eq("yuedong:coupon:info:2002"), anyString(), any(Duration.class));
        verify(valueOperations, never()).set(eq("yuedong:coupon:stock:2002"), anyString(), any(Duration.class));
        verify(zSetOperations).add(eq(CouponCacheService.ACTIVE_IDS_KEY), eq("2002"), anyDouble());
    }

    @Test
    void availableShouldReadPurelyFromRedisWithoutTouchingDb() throws Exception {
        when(zSetOperations.range(CouponCacheService.ACTIVE_IDS_KEY, 0, -1)).thenReturn(Set.of("2001"));
        when(valueOperations.multiGet(List.of("yuedong:coupon:info:2001")))
                .thenReturn(List.of(activeInfoJson(2001L, 2, -10, 60)));
        when(valueOperations.multiGet(List.of("yuedong:coupon:stock:2001")))
                .thenReturn(List.of("15"));
        when(hashOperations.get("yuedong:coupon:received:2001", "1001")).thenReturn("1");

        List<CouponVO> list = couponService.available();

        assertEquals(1, list.size());
        assertEquals(2001L, list.get(0).getId());
        assertEquals(85, list.get(0).getIssueNum());
        assertTrue(list.get(0).getReceived());
        assertTrue(list.get(0).getAvailable());
        verify(couponMapper, never()).selectList(any());
        verify(userCouponMapper, never()).selectList(any());
    }

    @Test
    void receiveBeforeIssueBeginTimeShouldBeRejectedByTimeWindow() throws Exception {
        when(valueOperations.get("yuedong:coupon:info:2003"))
                .thenReturn(activeInfoJson(2003L, 2, 30, 120));

        BizException ex = assertThrows(BizException.class, () -> couponService.receive(2003L));
        assertTrue(ex.getMessage().contains("尚未开始"));
        verify(rabbitTemplate, never()).convertAndSend(anyString(), anyString(), any(Object.class), any(CorrelationData.class));
    }

    @Test
    @SuppressWarnings("unchecked")
    void receiveShouldDeductRedisPreGenerateIdRecordPendingAndSendMq() throws Exception {
        when(valueOperations.get("yuedong:coupon:info:2004"))
                .thenReturn(activeInfoJson(2004L, 2, -10, 120));
        when(valueOperations.get("yuedong:coupon:stock:2004")).thenReturn("50");
        when(redisTemplate.execute(any(RedisScript.class),
                eq(List.of("yuedong:coupon:stock:2004", "yuedong:coupon:received:2004")),
                eq("1001"), eq("1"))).thenReturn(1L);

        CouponReceiveVO res = couponService.receive(2004L);

        assertNotNull(res.getUserCouponId());
        assertEquals(2004L, res.getCouponId());
        ArgumentCaptor<CouponReceiveMessage> msgCaptor = ArgumentCaptor.forClass(CouponReceiveMessage.class);
        ArgumentCaptor<CorrelationData> corrCaptor = ArgumentCaptor.forClass(CorrelationData.class);
        verify(rabbitTemplate).convertAndSend(
                eq(RabbitConfig.COUPON_EXCHANGE),
                eq(RabbitConfig.COUPON_RECEIVE_KEY),
                msgCaptor.capture(),
                corrCaptor.capture());
        assertEquals("coupon:" + res.getUserCouponId(), corrCaptor.getValue().getId());
        assertEquals(res.getUserCouponId(), msgCaptor.getValue().getUserCouponId());
        assertNotNull(msgCaptor.getValue().getTermBeginTime());
        assertNotNull(msgCaptor.getValue().getTermEndTime());
        CouponCacheService.MqPendingContext pending = cacheService.consumeMqPending(res.getUserCouponId());
        assertNotNull(pending);
        assertEquals(2004L, pending.getCouponId());
        assertEquals(1001L, pending.getUserId());
        verify(valueOperations, never()).set(
                eq("yuedong:coupon:mq:pending:" + res.getUserCouponId()), anyString(), any(Duration.class));
    }

    @Test
    @SuppressWarnings("unchecked")
    void receiveWhenOutOfStockShouldMarkLocalSoldOutAndSkipRedisNextTime() throws Exception {
        when(valueOperations.get("yuedong:coupon:info:2005"))
                .thenReturn(activeInfoJson(2005L, 2, -10, 120));
        when(valueOperations.get("yuedong:coupon:stock:2005")).thenReturn("0");
        when(redisTemplate.execute(any(RedisScript.class),
                eq(List.of("yuedong:coupon:stock:2005", "yuedong:coupon:received:2005")),
                eq("1001"), eq("1"))).thenReturn(-1L);

        assertThrows(BizException.class, () -> couponService.receive(2005L));
        assertTrue(cacheService.isLocalSoldOut(2005L));

        assertThrows(BizException.class, () -> couponService.receive(2005L));
        verify(redisTemplate, times(1)).execute(
                any(RedisScript.class),
                eq(List.of("yuedong:coupon:stock:2005", "yuedong:coupon:received:2005")),
                eq("1001"), eq("1"));
        assertFalse(false);
    }

    @Test
    @SuppressWarnings("unchecked")
    void receiveWhenMqSendFailsShouldRollbackRedis() throws Exception {
        when(valueOperations.get("yuedong:coupon:info:2006"))
                .thenReturn(activeInfoJson(2006L, 2, -10, 120));
        when(valueOperations.get("yuedong:coupon:stock:2006")).thenReturn("10");
        when(redisTemplate.execute(any(RedisScript.class),
                eq(List.of("yuedong:coupon:stock:2006", "yuedong:coupon:received:2006")),
                eq("1001"), eq("1"))).thenReturn(1L);
        doThrow(new RuntimeException("MQ down")).when(rabbitTemplate)
                .convertAndSend(anyString(), anyString(), any(Object.class), any(CorrelationData.class));

        assertThrows(BizException.class, () -> couponService.receive(2006L));

        verify(redisTemplate).execute(any(RedisScript.class),
                eq(List.of("yuedong:coupon:stock:2006", "yuedong:coupon:received:2006")),
                eq("1001"));
    }

    @Test
    void consumerShouldBeIdempotentOnDuplicatePrimaryKeyAndRejectWhenQuotaExhausted() {
        CouponReceiveMessage msg = CouponReceiveMessage.builder()
                .userCouponId(90001L)
                .couponId(2001L)
                .userId(1001L)
                .termBeginTime(LocalDateTime.now())
                .termEndTime(LocalDateTime.now().plusDays(15))
                .build();

        when(couponMapper.incrIssueNum(2001L)).thenReturn(1);
        when(userCouponMapper.insert(any(UserCoupon.class))).thenThrow(new DuplicateKeyException("dup pk"));

        consumer.onCouponReceive(msg);
        verify(txStatus).setRollbackOnly();

        when(couponMapper.incrIssueNum(2001L)).thenReturn(0);
        assertThrows(AmqpRejectAndDontRequeueException.class, () -> consumer.onCouponReceive(msg));
    }

    @Test
    @SuppressWarnings("unchecked")
    void dlqAndMqCallbackShouldRollbackRedisOnce() throws Exception {
        CouponReceiveMessage msg = CouponReceiveMessage.builder()
                .userCouponId(90002L)
                .couponId(2007L)
                .userId(1001L)
                .build();
        consumer.onCouponReceiveDlq(msg);

        cacheService.recordMqPending(90003L, 2008L, 1001L);

        MessageProperties props = new MessageProperties();
        props.setHeader("spring_returned_message_correlation", "coupon:90003");
        callbackRegistrar.onReturned(new ReturnedMessage(
                new Message(new byte[0], props), 312, "NO_ROUTE", RabbitConfig.COUPON_EXCHANGE, "bad"));
        callbackRegistrar.onConfirm(new CorrelationData("coupon:90003"), false, "no route");

        verify(redisTemplate, times(1)).execute(any(RedisScript.class),
                eq(List.of("yuedong:coupon:stock:2007", "yuedong:coupon:received:2007")),
                eq("1001"));
        verify(redisTemplate, times(1)).execute(any(RedisScript.class),
                eq(List.of("yuedong:coupon:stock:2008", "yuedong:coupon:received:2008")),
                eq("1001"));
    }

    @Test
    void myCouponsShouldRenderOverdueUnusedCouponAsExpired() {
        UserCoupon overdue = new UserCoupon();
        overdue.setId(7001L);
        overdue.setUserId(1001L);
        overdue.setCouponId(2001L);
        overdue.setStatus(1);
        overdue.setTermBeginTime(LocalDateTime.now().minusDays(10));
        overdue.setTermEndTime(LocalDateTime.now().minusMinutes(1));

        when(userCouponMapper.selectPage(any(), any())).thenAnswer(inv -> {
            com.baomidou.mybatisplus.extension.plugins.pagination.Page<UserCoupon> p = inv.getArgument(0);
            p.setTotal(1);
            p.setPages(1);
            p.setRecords(List.of(overdue));
            return p;
        });
        when(couponMapper.selectBatchIds(List.of(2001L))).thenReturn(List.of(
                couponEntity(2001L, 2, 100, 10, 1, LocalDateTime.now().minusDays(10), LocalDateTime.now().plusDays(1))));

        var page = couponService.myCoupons(new com.yuedong.product.domain.dto.UserCouponQuery());
        assertEquals(1, page.getList().size());
        assertEquals(3, page.getList().get(0).getStatus());
    }

    private Coupon coupon(int type, int value) {
        Coupon coupon = new Coupon();
        coupon.setDiscountType(type);
        coupon.setDiscountValue(value);
        return coupon;
    }

    private Coupon couponEntity(Long id, Integer status, int totalNum, int issueNum, int userLimit,
                                LocalDateTime begin, LocalDateTime end) {
        Coupon c = new Coupon();
        c.setId(id);
        c.setName("测试券");
        c.setDiscountType(1);
        c.setDiscountValue(1000);
        c.setTotalNum(totalNum);
        c.setIssueNum(issueNum);
        c.setUsedNum(0);
        c.setUserLimit(userLimit);
        c.setIssueBeginTime(begin);
        c.setIssueEndTime(end);
        c.setTermDays(15);
        c.setStatus(status);
        c.setCreateTime(LocalDateTime.now().minusDays(1));
        return c;
    }

    private String activeInfoJson(Long id, int status, long beginOffsetMin, long endOffsetMin) throws Exception {
        LocalDateTime now = LocalDateTime.now();
        CouponCacheService.CouponInfoCache info = new CouponCacheService.CouponInfoCache(
                id, "测试券", 1, 1000, 100, 1,
                now.plusMinutes(beginOffsetMin), now.plusMinutes(endOffsetMin),
                15, null, null, status, now.minusDays(1));
        return objectMapper.writeValueAsString(info);
    }
}
