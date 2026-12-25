/*
 * 职责：验证秒杀零DB列表、穿透防护、预热与校准预热、Lua预扣与限购、MQ确认/退回补偿、消费延迟关单与死信失败状态透出。
 * 所属层：test
 * 被谁调用：JUnit 5（mvn test）
 */
package com.yuedong.product.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.exception.BizException;
import com.yuedong.product.config.RabbitConfig;
import com.yuedong.product.domain.dto.SeckillOrderDTO;
import com.yuedong.product.domain.dto.SeckillOrderMessage;
import com.yuedong.product.domain.entity.Product;
import com.yuedong.product.domain.entity.SeckillProduct;
import com.yuedong.product.domain.entity.SportOrder;
import com.yuedong.product.domain.entity.SportOrderItem;
import com.yuedong.product.domain.vo.OrderVO;
import com.yuedong.product.domain.vo.SeckillOrderResultVO;
import com.yuedong.product.domain.vo.SeckillOrderSubmitVO;
import com.yuedong.product.domain.vo.SeckillProductVO;
import com.yuedong.product.mapper.ProductMapper;
import com.yuedong.product.mapper.SeckillProductMapper;
import com.yuedong.product.mapper.SportOrderItemMapper;
import com.yuedong.product.mapper.SportOrderMapper;
import com.yuedong.product.mq.SeckillMqCallbackRegistrar;
import com.yuedong.product.mq.SeckillOrderConsumer;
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
import java.util.Map;
import java.util.Set;

import static org.mockito.ArgumentMatchers.anyLong;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyDouble;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class SeckillServiceTest {

    @Mock
    private SeckillProductMapper seckillProductMapper;
    @Mock
    private ProductMapper productMapper;
    @Mock
    private SportOrderMapper orderMapper;
    @Mock
    private SportOrderItemMapper orderItemMapper;
    @Mock
    private OrderService orderService;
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

    private ObjectMapper objectMapper;
    private PurchaseRequestTokenServiceTest.MutableClock testClock;
    private PurchaseRequestTokenService tokenService;
    private SeckillCacheService cacheService;
    private SeckillService seckillService;
    private SeckillOrderConsumer consumer;
    private SeckillMqCallbackRegistrar mqCallbackRegistrar;

    @BeforeAll
    static void initMeta() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, SeckillProduct.class);
        TableInfoHelper.initTableInfo(assistant, SportOrder.class);
        TableInfoHelper.initTableInfo(assistant, SportOrderItem.class);
    }

    @Mock private PurchaseLedger ledger;

    @BeforeEach
    @SuppressWarnings("unchecked")
    void setUp() {
        lenient().doAnswer(inv -> {
            java.util.function.Consumer<PurchaseLedger.RebuildContext> writer = inv.getArgument(2);
            writer.accept(PurchaseLedger.RebuildContext.empty());
            return null;
        }).when(ledger).rebuild(anyString(), anyLong(), any());
        lenient().when(ledger.claim(anyString(), anyLong(), anyLong(), anyLong(), any(), anyInt())).thenReturn(true);
        lenient().when(ledger.reserve(any(), anyString(), anyString(), anyInt())).thenAnswer(inv -> {
            PurchaseLedger.Request request = inv.getArgument(0);
            return new PurchaseLedger.ReserveResult(1L, request.id());
        });
        objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());
        lenient().when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        lenient().when(redisTemplate.opsForHash()).thenReturn(hashOperations);
        lenient().when(redisTemplate.opsForZSet()).thenReturn(zSetOperations);

        lenient().when(valueOperations.get(org.mockito.ArgumentMatchers.startsWith("yuedong:seckill:stock:")))
                .thenReturn("1");
        testClock = new PurchaseRequestTokenServiceTest.MutableClock(1_760_000_000_000L);
        tokenService = new PurchaseRequestTokenService(
                "unit-test-purchase-token-secret-2026-abcdef", 500L, 86_400_000L, testClock);
        cacheService = new SeckillCacheService(redisTemplate, objectMapper, testClock);
        seckillService = new SeckillService(
                seckillProductMapper, productMapper, orderMapper, orderItemMapper, cacheService, rabbitTemplate,
                new CacheEvictionSupport(), ledger, tokenService);
        TransactionTemplate txTemplate = new TransactionTemplate() {
            @Override
            public <T> T execute(org.springframework.transaction.support.TransactionCallback<T> action) {
                return action.doInTransaction(mock(TransactionStatus.class));
            }
        };
        consumer = new SeckillOrderConsumer(
                seckillProductMapper, orderMapper, orderItemMapper, ledger, orderService, rabbitTemplate, txTemplate);
        mqCallbackRegistrar = new SeckillMqCallbackRegistrar(rabbitTemplate, ledger);
        UserContext.set(1001L, "runner", "USER");
    }

    @AfterEach
    void tearDown() {
        UserContext.clear();
    }

    @Test
    void publishShouldPreheatInfoStockAndActiveZSetInRedis() {
        SeckillProduct activity = activeEntity(10L, 1001L, 50, 2);
        activity.setStatus(0);
        when(seckillProductMapper.selectById(10L)).thenReturn(activity);
        when(productMapper.selectById(1001L)).thenReturn(onSaleProduct(1001L));

        when(seckillProductMapper.update(eq(null), any())).thenAnswer(inv -> {
            activity.setStatus(1);
            return 1;
        });
        seckillService.publish(10L);

        verify(seckillProductMapper).update(eq(null), any());
        verify(valueOperations).set(eq("yuedong:seckill:info:10"), anyString(), any(Duration.class));
        verify(redisTemplate).execute(any(RedisScript.class),
                eq(List.of("yuedong:seckill:stock:10", "yuedong:seckill:bought:10",
                        PurchaseLedger.pendingKey(PurchaseLedger.SALE, 10L), PurchaseLedger.ACTIVE_PENDING_KEY)),
                anyString(), eq("50"), eq("SALE:10"), eq("0"));
        verify(zSetOperations).add(eq(SeckillCacheService.ACTIVE_IDS_KEY), eq("10"), anyDouble());
    }

    @Test
    void listActiveShouldReadPurelyFromRedisWithoutTouchingDb() throws Exception {
        when(zSetOperations.range(SeckillCacheService.ACTIVE_IDS_KEY, 0, -1)).thenReturn(Set.of("10"));
        when(valueOperations.multiGet(List.of("yuedong:seckill:info:10")))
                .thenReturn(List.of(activeInfoJson(10L, 2)));
        when(valueOperations.multiGet(List.of("yuedong:seckill:stock:10")))
                .thenReturn(List.of("18"));
        when(hashOperations.get("yuedong:seckill:bought:10", "1001")).thenReturn("1");

        List<SeckillProductVO> list = seckillService.listActive();

        assertEquals(1, list.size());
        assertEquals(10L, list.get(0).getId());
        assertEquals(18, list.get(0).getAvailableStock());
        assertEquals(1, list.get(0).getMyBought());
        verify(seckillProductMapper, never()).selectList(any());
        verify(productMapper, never()).selectBatchIds(any());
    }

    @Test
    void loadInfoShouldCacheNullPlaceholderToPreventDbPenetration() {
        when(valueOperations.get("yuedong:seckill:info:999")).thenReturn(null);
        when(redisTemplate.hasKey("yuedong:seckill:info:null:999")).thenReturn(false);
        when(seckillProductMapper.selectById(999L)).thenReturn(null);

        assertThrows(BizException.class, () -> seckillService.submitOrder(999L, new SeckillOrderDTO()));
        verify(valueOperations).set(eq("yuedong:seckill:info:null:999"), eq("1"), eq(Duration.ofSeconds(60)));

        when(redisTemplate.hasKey("yuedong:seckill:info:null:999")).thenReturn(true);
        assertThrows(BizException.class, () -> seckillService.submitOrder(999L, new SeckillOrderDTO()));
        verify(seckillProductMapper, times(1)).selectById(999L);
    }

    @Test
    void submitOrderShouldReserveViaRedisOnlyWithoutRedundantStockGetOrDb() throws Exception {
        when(valueOperations.get("yuedong:seckill:info:10")).thenReturn(activeInfoJson(10L, 2));

        SeckillOrderDTO dto = new SeckillOrderDTO();
        dto.setQuantity(1);
        SeckillOrderSubmitVO result = seckillService.submitOrder(10L, dto);

        assertNotNull(result.getOrderId());
        assertEquals("QUEUING", result.getStatus());
        ArgumentCaptor<SeckillOrderMessage> msgCaptor = ArgumentCaptor.forClass(SeckillOrderMessage.class);
        ArgumentCaptor<CorrelationData> corrCaptor = ArgumentCaptor.forClass(CorrelationData.class);
        verify(rabbitTemplate).convertAndSend(
                eq(RabbitConfig.SECKILL_EXCHANGE),
                eq(RabbitConfig.SECKILL_ORDER_KEY),
                msgCaptor.capture(),
                corrCaptor.capture());
        assertEquals("order:" + result.getOrderId(), corrCaptor.getValue().getId());
        verify(ledger).reserve(org.mockito.ArgumentMatchers.argThat(r ->
                r.id() == result.getOrderId() && r.targetId() == 10L && r.userId() == 1001L && r.qty() == 1
                        && !r.explicitRequestId()),
                eq("yuedong:seckill:stock:10"), eq("yuedong:seckill:bought:10"), eq(2));
        verify(valueOperations, never()).get("yuedong:seckill:stock:10");
        verify(seckillProductMapper, never()).selectById(any());
        assertEquals(10L, msgCaptor.getValue().getSeckillId());
        assertEquals(1001L, msgCaptor.getValue().getUserId());
    }

    @Test
    void submitOrderShouldRebuildOnceAndRetryWhenRedisStockMissing() throws Exception {
        when(valueOperations.get("yuedong:seckill:info:13")).thenReturn(activeInfoJson(13L, 2));
        SeckillProduct activity = activeEntity(13L, 1001L, 10, 2);
        when(seckillProductMapper.selectById(13L)).thenReturn(activity);
        when(productMapper.selectById(1001L)).thenReturn(onSaleProduct(1001L));
        when(orderMapper.listUserBoughtInSeckill(13L)).thenReturn(List.of());
        when(ledger.reserve(any(), eq("yuedong:seckill:stock:13"), eq("yuedong:seckill:bought:13"), eq(2)))
                .thenReturn(new PurchaseLedger.ReserveResult(-4L, null))
                .thenAnswer(inv -> {
                    PurchaseLedger.Request req = inv.getArgument(0);
                    return new PurchaseLedger.ReserveResult(1L, req.id());
                });

        SeckillOrderSubmitVO result = seckillService.submitOrder(13L, new SeckillOrderDTO());

        assertEquals("QUEUING", result.getStatus());
        verify(ledger, times(1)).rebuild(eq(PurchaseLedger.SALE), eq(13L), any());
        verify(ledger, times(2)).reserve(any(), eq("yuedong:seckill:stock:13"), eq("yuedong:seckill:bought:13"), eq(2));
        verify(rabbitTemplate, times(1)).convertAndSend(
                eq(RabbitConfig.SECKILL_EXCHANGE), eq(RabbitConfig.SECKILL_ORDER_KEY), any(Object.class), any(CorrelationData.class));
    }

    @Test
    void submitOrderShouldMarkLocalSoldOutAndOnlyAllowSignedPreSoldOutTokenOnRetry() throws Exception {
        when(valueOperations.get("yuedong:seckill:info:11")).thenReturn(activeInfoJson(11L, 1));
        when(ledger.reserve(any(), eq("yuedong:seckill:stock:11"), eq("yuedong:seckill:bought:11"), eq(1)))
                .thenReturn(new PurchaseLedger.ReserveResult(-1L, null));

        // 售罄前签发的防伪令牌（t = 0）
        String preSoldOutToken = seckillService.issueOrderToken(11L);

        // t = +100ms 触发售罄并落本机售罄时间戳
        testClock.advance(100L);
        assertThrows(BizException.class, () -> seckillService.submitOrder(11L, new SeckillOrderDTO()));
        assertTrue(cacheService.isLocalSoldOut(11L));
        Long soldOutAt = cacheService.getLocalSoldOutAt(11L);
        assertNotNull(soldOutAt);

        // 售罄后新点击申请令牌直接在 JVM 内存拦截（零 Redis）
        assertThrows(BizException.class, () -> seckillService.issueOrderToken(11L));

        // 重复 markLocalSoldOut 不应把最早售罄时间戳向后推
        testClock.advance(300L);
        cacheService.markLocalSoldOut(11L);
        assertEquals(soldOutAt, cacheService.getLocalSoldOutAt(11L));

        // 无 requestId 或未签名随机 UUID 均在 JVM 内存拦截，绝不穿透查询 Redis 幂等键
        assertThrows(BizException.class, () -> seckillService.submitOrder(11L, new SeckillOrderDTO()));
        SeckillOrderDTO unsignedDto = new SeckillOrderDTO();
        unsignedDto.setRequestId("unsigned-random-uuid");
        unsignedDto.setQuantity(1);
        assertThrows(BizException.class, () -> seckillService.submitOrder(11L, unsignedDto));

        // 售罄后超出时钟容差（soldOutAt + 501ms）在其它节点签发的令牌也直接在 JVM 内存拦截
        testClock.set(soldOutAt + 501L);
        String postSoldOutToken = tokenService.issue(PurchaseLedger.SALE, 11L, 1001L);
        SeckillOrderDTO postDto = new SeckillOrderDTO();
        postDto.setRequestId(postSoldOutToken);
        postDto.setQuantity(1);
        assertThrows(BizException.class, () -> seckillService.submitOrder(11L, postDto));

        verify(ledger, times(1)).reserve(any(), eq("yuedong:seckill:stock:11"), eq("yuedong:seckill:bought:11"), eq(1));
        verify(ledger, never()).cachedPrevious(anyString(), anyLong(), anyString(), anyLong(), anyInt());
        verify(rabbitTemplate, never()).convertAndSend(
                anyString(), anyString(), any(Object.class), any(CorrelationData.class));

        // 售罄前签发的有效防伪令牌允许穿透查询一次 Redis 幂等键并复用原订单号
        when(ledger.cachedPrevious(PurchaseLedger.SALE, 1001L, preSoldOutToken, 11L, 1))
                .thenReturn(new PurchaseLedger.Receipt(7777L, 11L, 1, "QUEUING", null));
        SeckillOrderDTO retryDto = new SeckillOrderDTO();
        retryDto.setRequestId(preSoldOutToken);
        retryDto.setQuantity(1);
        SeckillOrderSubmitVO reused = seckillService.submitOrder(11L, retryDto);
        assertEquals(7777L, reused.getOrderId());
        assertEquals("QUEUING", reused.getStatus());

        // 在多机时钟容差内（soldOutAt + 500ms）签发的令牌同样允许复查幂等键，防止时钟微偏误杀
        testClock.set(soldOutAt + 500L);
        String skewToken = tokenService.issue(PurchaseLedger.SALE, 11L, 1001L);
        when(ledger.cachedPrevious(PurchaseLedger.SALE, 1001L, skewToken, 11L, 1))
                .thenReturn(new PurchaseLedger.Receipt(7778L, 11L, 1, "QUEUING", null));
        SeckillOrderDTO skewDto = new SeckillOrderDTO();
        skewDto.setRequestId(skewToken);
        skewDto.setQuantity(1);
        assertEquals(7778L, seckillService.submitOrder(11L, skewDto).getOrderId());
    }

    @Test
    void submitOrderWhenMqFailsShouldRequestRepairAndMarkFailed() throws Exception {
        when(valueOperations.get("yuedong:seckill:info:12")).thenReturn(activeInfoJson(12L, 1));
        doThrow(new RuntimeException("MQ down")).when(rabbitTemplate)
                .convertAndSend(anyString(), anyString(), any(Object.class), any(CorrelationData.class));

        assertThrows(BizException.class, () -> seckillService.submitOrder(12L, new SeckillOrderDTO()));

        verify(ledger).fail(any(PurchaseLedger.Request.class), anyString());
    }

    @Test
    @SuppressWarnings("unchecked")
    void mqConfirmNackShouldRequestRepairAndMarkOrderFailed() throws Exception {

        mqCallbackRegistrar.onConfirm(new CorrelationData("order:8001"), false, "broker reject");

        verify(ledger).fail(eq(8001L), anyString());
    }

    @Test
    @SuppressWarnings("unchecked")
    void mqReturnedMessageShouldRollbackOnceAndIgnoreFollowingAckTrue() throws Exception {

        MessageProperties props = new MessageProperties();
        props.setHeader("spring_returned_message_correlation", "order:8002");
        ReturnedMessage returned = new ReturnedMessage(new Message(new byte[0], props), 312, "NO_ROUTE", "ex", "rk");

        mqCallbackRegistrar.onReturned(returned);
        mqCallbackRegistrar.onConfirm(new CorrelationData("order:8002"), true, null);

        verify(ledger).fail(eq(8002L), anyString());
    }

    @Test
    void consumerShouldCreateOrderAndSendDelayCloseMessage() {
        SeckillOrderMessage msg = sampleMessage(9001L, 10L, 1001L, 1, 2);
        when(orderMapper.selectOne(any())).thenReturn(null);
        when(orderMapper.sumUserBoughtInSeckill(10L, 1001L)).thenReturn(0);
        when(seckillProductMapper.decrStock(10L, 1)).thenReturn(1);

        consumer.onSeckillOrder(msg);

        ArgumentCaptor<SportOrder> orderCaptor = ArgumentCaptor.forClass(SportOrder.class);
        verify(orderMapper).insert(orderCaptor.capture());
        assertEquals(9001L, orderCaptor.getValue().getId());
        assertEquals(10L, orderCaptor.getValue().getSeckillId());
        assertEquals(9900, orderCaptor.getValue().getPayAmount());
        verify(orderItemMapper).insert(any(SportOrderItem.class));
        verify(ledger).completeInCache(PurchaseLedger.SALE, 10L, 9001L);
        verify(rabbitTemplate).convertAndSend(
                RabbitConfig.SECKILL_EXCHANGE, RabbitConfig.SECKILL_ORDER_DELAY_KEY, 9001L);
    }

    @Test
    @SuppressWarnings("unchecked")
    void consumerExceedingLimitShouldRejectAndDlqShouldRollbackAndSurfaceFailed() {
        SeckillOrderMessage msg = sampleMessage(9002L, 10L, 1001L, 1, 1);
        when(orderMapper.selectOne(any())).thenReturn(null);
        when(orderMapper.sumUserBoughtInSeckill(10L, 1001L)).thenReturn(1);

        assertThrows(AmqpRejectAndDontRequeueException.class, () -> consumer.onSeckillOrder(msg));
        verify(seckillProductMapper, never()).decrStock(any(), anyInt());
        verify(ledger, never()).completeInCache(anyString(), anyLong(), anyLong());
        consumer.onSeckillOrderDlq(msg);
        verify(ledger).fail(org.mockito.ArgumentMatchers.argThat(r -> r.id() == 9002L && r.targetId() == 10L), anyString());
        when(ledger.receipt("SALE", 1001L, 9002L)).thenReturn(
                new PurchaseLedger.Receipt(9002L, 10L, 1, "FAILED", "超出秒杀每人限购数量"));
        when(orderMapper.selectById(9002L)).thenReturn(null);
        SeckillOrderResultVO failed = seckillService.queryOrderResult(9002L);
        assertEquals("FAILED", failed.getStatus());
        assertEquals("超出秒杀每人限购数量", failed.getFailReason());
    }

    @Test
    void queryOrderResultShouldReturnQueuingUntilPersisted() {
        when(orderMapper.selectById(7001L)).thenReturn(null);
        when(ledger.receipt("SALE", 1001L, 7001L)).thenReturn(
                new PurchaseLedger.Receipt(7001L, 10L, 1, "QUEUING", null));
        SeckillOrderResultVO queuing = seckillService.queryOrderResult(7001L);
        assertEquals("QUEUING", queuing.getStatus());

        SportOrder persisted = new SportOrder();
        persisted.setId(7001L);
        persisted.setOrderNo("YD123");
        persisted.setUserId(1001L);
        persisted.setSeckillId(10L);
        persisted.setPayAmount(9900);
        persisted.setStatus(0);
        when(orderMapper.selectById(7001L)).thenReturn(persisted);
        when(orderItemMapper.selectList(any())).thenReturn(List.of());

        SeckillOrderResultVO created = seckillService.queryOrderResult(7001L);
        assertEquals("CREATED", created.getStatus());
        assertEquals("YD123", created.getOrder().getOrderNo());
    }

    @Test
    void reheatShouldRebuildStockInfoAndBoughtHashFromDb() {
        SeckillProduct activity = activeEntity(10L, 1001L, 17, 2);
        when(seckillProductMapper.selectById(10L)).thenReturn(activity);
        when(productMapper.selectById(1001L)).thenReturn(onSaleProduct(1001L));

        SportOrderMapper.UserBought u1 = new SportOrderMapper.UserBought();
        u1.setUserId(1001L);
        u1.setQuantity(2);
        SportOrderMapper.UserBought u2 = new SportOrderMapper.UserBought();
        u2.setUserId(1002L);
        u2.setQuantity(1);
        when(orderMapper.listUserBoughtInSeckill(10L)).thenReturn(List.of(u1, u2));

        seckillService.reheat(10L);

        verify(redisTemplate).execute(any(RedisScript.class),
                eq(List.of("yuedong:seckill:stock:10", "yuedong:seckill:bought:10",
                        PurchaseLedger.pendingKey(PurchaseLedger.SALE, 10L), PurchaseLedger.ACTIVE_PENDING_KEY)),
                anyString(), eq("17"), eq("SALE:10"), eq("0"), anyString(), anyString(), anyString(), anyString());
    }

    @Test
    void voSnowflakeIdsSerializeAsStrings() throws Exception {
        SeckillProductVO seckillVO = new SeckillProductVO();
        seckillVO.setId(2128084473306804226L);
        seckillVO.setProductId(2128084473306804999L);
        String seckillJson = objectMapper.writeValueAsString(seckillVO);
        assertTrue(seckillJson.contains("\"id\":\"2128084473306804226\""));
        assertTrue(seckillJson.contains("\"productId\":\"2128084473306804999\""));

        SeckillOrderSubmitVO submitVO = new SeckillOrderSubmitVO(2128084473306804888L, "QUEUING");
        assertTrue(objectMapper.writeValueAsString(submitVO).contains("\"orderId\":\"2128084473306804888\""));

        OrderVO orderVO = new OrderVO();
        orderVO.setId(2128084473306804777L);
        orderVO.setSeckillId(2128084473306804226L);
        String orderJson = objectMapper.writeValueAsString(orderVO);
        assertTrue(orderJson.contains("\"id\":\"2128084473306804777\""));
        assertTrue(orderJson.contains("\"seckillId\":\"2128084473306804226\""));
    }

    private String activeInfoJson(Long seckillId, int limit) throws Exception {
        SeckillCacheService.SeckillInfoCache info = new SeckillCacheService.SeckillInfoCache(
                seckillId, 1001L, "限时碳板跑鞋", null, 29900, 9900, 50, limit,
                LocalDateTime.now().minusMinutes(5), LocalDateTime.now().plusHours(2), 1);
        return objectMapper.writeValueAsString(info);
    }

    private SeckillProduct activeEntity(Long id, Long productId, int stock, int limit) {
        SeckillProduct entity = new SeckillProduct();
        entity.setId(id);
        entity.setProductId(productId);
        entity.setSeckillPrice(9900);
        entity.setTotalStock(50);
        entity.setAvailableStock(stock);
        entity.setPerUserLimit(limit);
        entity.setStartTime(LocalDateTime.now().minusMinutes(5));
        entity.setEndTime(LocalDateTime.now().plusHours(2));
        entity.setStatus(1);
        return entity;
    }

    private Product onSaleProduct(Long id) {
        Product p = new Product();
        p.setId(id);
        p.setName("限时碳板跑鞋");
        p.setPrice(29900);
        p.setStatus(1);
        return p;
    }

    private SeckillOrderMessage sampleMessage(long orderId, long seckillId, long userId, int qty, int limit) {
        return SeckillOrderMessage.builder()
                .orderId(orderId)
                .seckillId(seckillId)
                .productId(1001L)
                .productName("限时碳板跑鞋")
                .userId(userId)
                .quantity(qty)
                .seckillPrice(9900)
                .perUserLimit(limit)
                .requestId("req-" + orderId)
                .build();
    }
}
