"""架构约束回归测试：Coordinator 不得直接访问数据库。

被测对象：app/main.py 与 app/chat_service.py 的源码文本。
测试边界：只做静态文本检查，不导入应用、不连数据库、不发网络请求。数据库访问在这两个
文件里出现即视为破坏了 Phase 0 的拆分边界（会话/记忆只允许 Memory Service 读写），
同时 main.py 也不得再注册 startup/shutdown 或托管记忆任务 worker。
"""

from pathlib import Path


def test_coordinator_has_no_direct_db_access():
    """两个 Coordinator 源文件都不得出现数据库会话、仓储或上下文的引用。"""
    files = [Path("app/main.py"), Path("app/chat_service.py")]
    text = "\n".join(path.read_text(encoding="utf-8") for path in files)
    for forbidden in (
        "SessionLocal",
        "app.memory.repository",
        "app.memory.context",
        "app.memory.job_repository",
        "MemoryRepository",
        "ConversationRepository",
        "MessageRepository",
    ):
        assert forbidden not in text, forbidden


def test_main_has_no_startup_worker():
    """main.py 不注册生命周期钩子、也不引用 worker_loop：worker 只在 Memory Service 内运行。"""
    text = Path("app/main.py").read_text(encoding="utf-8")
    assert "@app.on_event" not in text
    assert "worker_loop" not in text


def test_phase1_coordinator_files_have_no_db_access():
    """路由/专家客户端/编排层都不得引入数据库访问或 worker。"""
    files = [
        Path("app/main.py"),
        Path("app/chat_service.py"),
        Path("app/routing.py"),
        Path("app/expert_client.py"),
    ]
    text = "\n".join(path.read_text(encoding="utf-8") for path in files)
    for forbidden in (
        "SessionLocal",
        "app.memory.repository",
        "app.memory.context",
        "app.memory.job_repository",
        "MemoryRepository",
        "ConversationRepository",
        "MessageRepository",
        "worker_loop",
    ):
        assert forbidden not in text, forbidden
