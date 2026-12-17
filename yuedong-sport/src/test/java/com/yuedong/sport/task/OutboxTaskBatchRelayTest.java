package com.yuedong.sport.task;

import static org.mockito.ArgumentMatchers.eq;
import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.yuedong.sport.domain.entity.MqOutbox;
import com.yuedong.sport.mapper.MqOutboxMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;

import java.util.List;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class OutboxTaskBatchRelayTest {

    @Mock
    private MqOutboxMapper outboxMapper;
    @Mock
    private RabbitTemplate rabbitTemplate;

    @BeforeAll
    static void initMeta() {
        TableInfoHelper.initTableInfo(new MapperBuilderAssistant(new MybatisConfiguration(), ""), MqOutbox.class);
    }

    @Test
    void relayShouldPipelineSendAndBatchMarkSentInSingleUpdate() {
        MqOutbox m1 = row(1L);
        MqOutbox m2 = row(2L);
        MqOutbox m3 = row(3L);
        when(outboxMapper.recoverStuck()).thenReturn(0);
        when(outboxMapper.selectPending(100)).thenReturn(List.of(m1, m2, m3));
        when(outboxMapper.claim(eq(1L), eq(60), anyString())).thenReturn(1);
        when(outboxMapper.claim(eq(2L), eq(60), anyString())).thenReturn(1);
        when(outboxMapper.claim(eq(3L), eq(60), anyString())).thenReturn(0); // 被其他实例抢先

        doAnswer(inv -> {
            CorrelationData cd = inv.getArgument(3);
            cd.getFuture().complete(new CorrelationData.Confirm(true, null));
            return null;
        }).when(rabbitTemplate).send(anyString(), anyString(), any(Message.class), any(CorrelationData.class));

        OutboxTask task = new OutboxTask(outboxMapper, rabbitTemplate);
        task.relay();

        verify(rabbitTemplate, times(2)).send(anyString(), anyString(), any(Message.class), any(CorrelationData.class));
        // 两条确认成功的消息合并为 1 次批量 UPDATE，而非逐条写库
        verify(outboxMapper, times(1)).update(isNull(), any());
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
