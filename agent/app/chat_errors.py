"""聊天链路的共享异常定义。

在架构中的角色：Coordinator 的 chat_service 与 main 共用的异常类型。把这些异常从
memory.repository 抽出来，避免 Coordinator 为了捕获异常而直接依赖 Memory 的数据库层，
也让后续对外接口代理可以继续复用同一套 HTTP 状态码映射。

被谁调用：app/chat_service.py（抛出）、app/main.py（映射为 HTTP 状态码）。
"""


class ConversationNotFound(Exception):
    """会话不存在、已软删除或不属于当前用户。"""


class ConversationBusy(Exception):
    """会话正在生成回答，拒绝并发请求。"""


class LeaseLost(Exception):
    """当前请求已不是会话生成租约的持有者。"""


class DuplicateRequest(Exception):
    """同一会话内 client_message_id 重复，通常来自前端重试。"""

    def __init__(self, message_id: int = 0) -> None:
        """记录已存在的消息 id，便于调用方定位重复请求；缺省 0 表示未知。"""
        super().__init__("重复的消息请求")
        self.message_id = message_id
