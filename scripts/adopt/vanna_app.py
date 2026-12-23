"""Vanna 2 trial: real Agent loop + real VannaFastAPIServer + real <vanna-chat> page (component built from source, served locally)."""
import itertools, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uvicorn
from pydantic import BaseModel
import common
from vanna.core import (Agent, DataFrameComponent, LlmResponse, LlmService, LlmStreamChunk, SimpleTextComponent,
                        Tool, ToolCall, ToolRegistry, ToolResult, UiComponent)
from vanna.core.user import User
from vanna.core.user.resolver import UserResolver
from vanna.integrations.local import FileSystemConversationStore
from vanna.integrations.local.agent_memory import DemoAgentMemory
from vanna.servers.fastapi import VannaFastAPIServer

class NoArgs(BaseModel):
    pass

class SqlTool(Tool[NoArgs]):
    def __init__(self, name, text):
        self._n, self._d = name, text
    name = property(lambda s: s._n)
    description = property(lambda s: s._d)
    def get_args_schema(self):
        return NoArgs
    async def execute(self, context, args):
        text, cols, rows = common.TOOLS[self._n]()
        card = UiComponent(rich_component=DataFrameComponent(rows=rows, columns=cols, title=text, row_count=len(rows), column_count=len(cols)),
                           simple_component=SimpleTextComponent(text=text))
        return ToolResult(success=True, result_for_llm=text, ui_component=card)

class ScriptedLlm(LlmService):
    ids = itertools.count(1)
    def _answer(self, req):
        last = req.messages[-1]
        if last.role == "tool" or last.tool_call_id:
            return LlmResponse(content=last.content, finish_reason="stop")
        q = next(m.content for m in reversed(req.messages) if m.role == "user")
        return LlmResponse(tool_calls=[ToolCall(id=f"call{next(self.ids)}", name=common.scripted_model(q), arguments={})], finish_reason="tool_calls")
    async def send_request(self, request):
        return self._answer(request)
    async def stream_request(self, request):
        r = self._answer(request)
        yield LlmStreamChunk(content=r.content, tool_calls=r.tool_calls, finish_reason=r.finish_reason)
    async def validate_tools(self, tools):
        return []

class CookieUsers(UserResolver):
    async def resolve_user(self, request_context):
        email = request_context.cookies.get("vanna_email", "guest@example.com")
        return User(id=email, email=email, username=email, group_memberships=[])

if __name__ == "__main__":
    common.init_db()
    tools = ToolRegistry()
    tools.register_local_tool(SqlTool("handled_by_team", "Contacts handled per team (invented figures)."), [])
    tools.register_local_tool(SqlTool("average_wait", "Average wait in seconds (invented figures)."), [])
    agent = Agent(llm_service=ScriptedLlm(), tool_registry=tools, user_resolver=CookieUsers(), agent_memory=DemoAgentMemory(),
                  conversation_store=FileSystemConversationStore(str(common.HERE / "work" / "conversations")))
    cfg = {"dev_mode": True, "static_folder": str(common.HERE / "static"), "cors": {"enabled": False}}
    uvicorn.run(VannaFastAPIServer(agent, cfg).create_app(), host="127.0.0.1", port=8765, log_level="info")
