"""专家客户端测试：路径、请求体、JWT 透传与超时。"""

from app import expert_client


async def test_data_client_posts_query_with_user_headers(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)

        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"available": True, "summary": "ok"}

        return Response()

    client = expert_client.DataExpertClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.query(
        user_id=7,
        query="我的积分",
        conversation_brief="背景",
        token="jwt",
    )

    assert result["summary"] == "ok"
    assert captured["method"] == "POST"
    assert captured["path"] == "/internal/query"
    assert captured["json"] == {"query": "我的积分", "conversationBrief": "背景"}
    assert captured["headers"]["Authorization"] == "Bearer jwt"
    assert captured["headers"]["X-User-Id"] == "7"
    assert captured["timeout"] == client.timeout


async def test_general_client_posts_answer_without_jwt(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)

        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"answer": "ok", "needsData": False}

        return Response()

    client = expert_client.GeneralExpertClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.answer(
        query="跑步有什么好处",
        conversation_brief="背景",
        data_result={"summary": "25"},
    )

    assert result["answer"] == "ok"
    assert captured["path"] == "/internal/answer"
    assert captured["json"] == {
        "query": "跑步有什么好处",
        "conversationBrief": "背景",
        "dataResult": {"summary": "25"},
        "safetyResult": None,
    }
    assert "headers" not in captured or "Authorization" not in captured["headers"]
