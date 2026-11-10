"""工具白名单测试：Data Expert 只能看到业务只读工具，看不到 search_knowledge。"""

from app import mcp_client


class FakeTool:
    def __init__(self, name: str) -> None:
        self.name = name
        self.description = name
        self.input_schema = {"type": "object", "properties": {}}


class FakeListed:
    def __init__(self, names: list[str]) -> None:
        self.tools = [FakeTool(name) for name in names]


class FakeSession:
    async def list_tools(self):
        return FakeListed(["get_today_points", "get_my_rank", "search_knowledge"])


async def test_list_openai_tools_filters_by_whitelist():
    tools = await mcp_client.list_openai_tools(
        FakeSession(),
        allowed_tools={"get_today_points"},
    )

    assert [tool["function"]["name"] for tool in tools] == ["get_today_points"]


async def test_list_openai_tools_keeps_all_when_whitelist_is_none():
    tools = await mcp_client.list_openai_tools(FakeSession())

    assert len(tools) == 3
