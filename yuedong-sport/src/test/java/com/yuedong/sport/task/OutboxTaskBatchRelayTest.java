package com.yuedong.sport.task;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.yuedong.sport.domain.entity.MqOutbox;
import com.yuedong.sport.mapper.MqOutboxMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionCallback;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.List;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class OutboxTaskBatchRelayTest {

    @Mock
    private MqOutboxMapper outboxMapper;
    @Mock
    private RabbitTemplate rabbitTemplate;

    private OutboxTask task;

    @BeforeAll
    static void initMeta() {
        TableInfoHelper.initTableInfo(new MapperBuilderAssistant(new MybatisConfiguration(), ""), MqOutbox.class);
    }

    @BeforeEach
    void setUp() {
        task = new OutboxTask(outboxMapper, rabbitTemplate, passthroughTx());
    }

    @Test
    @DisplayName("批量认领并流水线发送后，单次批量更新确认成功的消息")
    void relayShouldBatchClaimWithSkipLockedAndPipelineSendInSingleBatchUpdates() {
        MqOutbox m1 = row(1L);
        MqOutbox m2 = row(2L);
        when(outboxMapper.recoverStuck()).thenReturn(0);
        when(outboxMapper.selectPendingForUpdateSkipLocked(100)).thenReturn(List.of(m1, m2));
        when(outboxMapper.claimBatch(eq(List.of(1L, 2L)), eq(60), anyString())).thenReturn(2);

        doAnswer(inv -> {
            CorrelationData cd = inv.getArgument(3);
            cd.getFuture().complete(new CorrelationData.Confirm(true, null));
            return null;
        }).when(rabbitTemplate).send(anyString(), anyString(), any(Message.class), any(CorrelationData.class));

        task.relay();

        verify(outboxMapper, times(1)).claimBatch(eq(List.of(1L, 2L)), eq(60), anyString());
        verify(outboxMapper, never()).claim(any(), anyInt(), anyString());
        verify(rabbitTemplate, times(2)).send(anyString(), anyString(), any(Message.class), any(CorrelationData.class));
        verify(outboxMapper, times(1)).update(isNull(), any());
    }

    @Test
    @DisplayName("无待发消息时跳过批量认领、发送与状态回写")
    void relayShouldSkipBatchUpdateAndSendWhenNoPendingRows() {
        when(outboxMapper.recoverStuck()).thenReturn(0);
        when(outboxMapper.selectPendingForUpdateSkipLocked(100)).thenReturn(List.of());

        task.relay();

        verify(outboxMapper, never()).claimBatch(anyList(), anyInt(), anyString());
        verify(rabbitTemplate, never()).send(anyString(), anyString(), any(Message.class), any(CorrelationData.class));
        verify(outboxMapper, never()).update(isNull(), any());
    }

    private static TransactionTemplate passthroughTx() {
        return new TransactionTemplate() {
            @Override
            public <T> T execute(TransactionCallback<T> action) {
                return action.doInTransaction(new SimpleTransactionStatus());
            }
        };
    }

    private MqOutbox row(Long id) {
        MqOutbox row = new MqOutbox();
        row.setId(id);
        row.setEventId("evt-" + id);
        row.setExchange("yuedong.sport.topic");
        row.setRoutingKey("sport.record.created");
        row.setPayload("{\"recordId\":" + id + "}");
        row.setStatus(MqOutbox.STATUS_PENDING);
        row.setRetryCount(0);
        return row;
    }
}
