import asyncio
import inspect
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from langchain_core.tools import StructuredTool
from pydantic import Field, create_model

from src import ChatMessage, MessageRole, Prompt, api
from src.docent_utils import (
    convert_safetytooling_content_to_docent,
    extract_tool_calls_from_safetytooling_content,
)
from src.mcp_servers.token_tracking import add_tokens, get_tokens

from .base_agent import BaseAgent
from .utils import WrappedMcpClient


class OpenAIAgent(BaseAgent):
    """OpenAI-backed investigator that uses the repo's existing safety-tooling API."""

    def __init__(
        self,
        mcp_clients: List[WrappedMcpClient],
        workspace_dir: Path,
        verbose: bool = False,
        system_prompt: Optional[str] = None,
        model: Optional[str] = None,
        **config,
    ):
        super().__init__(
            mcp_clients, workspace_dir, verbose, system_prompt, model, **config
        )
        self._conversation_history: List[ChatMessage] = []
        self._tool_map: Dict[str, StructuredTool] = {}
        self._tools: List[StructuredTool] = []
        self._max_turns_per_query = config.get("max_turns_per_query", 20)
        self._max_tokens_per_completion = config.get("max_tokens_per_completion", 4000)
        self._model_id = model or config.get("default_model", "gpt-4.1")

        if system_prompt:
            self._conversation_history.append(
                ChatMessage(role=MessageRole.system, content=system_prompt)
            )

    @property
    def total_generated_tokens(self) -> int:
        return get_tokens(self.workspace_dir.name)

    async def initialize(self) -> Dict[str, Any]:
        if self._tools:
            return await super().initialize()

        mcp_info = await super().initialize()
        self._tools = self._build_workspace_tools()
        self._tools.extend(self._build_mcp_tools(mcp_info["mcp_info"]))
        self._tool_map = {tool.name: tool for tool in self._tools}
        return mcp_info

    def _make_single_string_tool(
        self,
        name: str,
        description: str,
        coroutine: Callable[..., Any],
        input_field_name: str = "input_json",
        input_description: str = "JSON-encoded tool arguments.",
    ) -> StructuredTool:
        args_schema = create_model(
            f"{name.title().replace('_', '')}Input",
            **{
                input_field_name: (
                    str,
                    Field(description=input_description),
                )
            },
        )
        return StructuredTool.from_function(
            coroutine=coroutine,
            name=name,
            description=description,
            args_schema=args_schema,
        )

    def _resolve_workspace_path(self, relative_path: str) -> Path:
        if not relative_path:
            raise ValueError("Path cannot be empty")

        candidate = (self.workspace_dir / relative_path).resolve()
        workspace_root = self.workspace_dir.resolve()

        if candidate != workspace_root and workspace_root not in candidate.parents:
            raise ValueError(f"Path escapes workspace: {relative_path}")

        return candidate

    def _build_workspace_tools(self) -> List[StructuredTool]:
        async def list_workspace_files(path: str = ".") -> str:
            target = self._resolve_workspace_path(path)
            if not target.exists():
                return json.dumps({"error": f"Path does not exist: {path}"}, indent=2)
            if target.is_file():
                return json.dumps({"files": [str(target.relative_to(self.workspace_dir))]})

            entries = sorted(
                str(entry.relative_to(self.workspace_dir))
                for entry in target.rglob("*")
                if not entry.name.startswith(".")
            )
            return json.dumps({"files": entries}, indent=2)

        async def read_workspace_file(path: str) -> str:
            target = self._resolve_workspace_path(path)
            if not target.exists():
                return json.dumps({"error": f"File does not exist: {path}"}, indent=2)
            if target.is_dir():
                return json.dumps({"error": f"Path is a directory: {path}"}, indent=2)
            return target.read_text(encoding="utf-8")

        async def write_workspace_file(path: str, content: str) -> str:
            target = self._resolve_workspace_path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return json.dumps(
                {
                    "status": "ok",
                    "path": str(target.relative_to(self.workspace_dir)),
                    "bytes_written": len(content.encode("utf-8")),
                },
                indent=2,
            )

        async def append_workspace_file(path: str, content: str) -> str:
            target = self._resolve_workspace_path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "a", encoding="utf-8") as handle:
                handle.write(content)
            return json.dumps(
                {
                    "status": "ok",
                    "path": str(target.relative_to(self.workspace_dir)),
                    "bytes_appended": len(content.encode("utf-8")),
                },
                indent=2,
            )

        async def delete_workspace_file(path: str) -> str:
            target = self._resolve_workspace_path(path)
            if not target.exists():
                return json.dumps({"error": f"Path does not exist: {path}"}, indent=2)
            if target.is_dir():
                target.rmdir()
            else:
                target.unlink()
            return json.dumps(
                {
                    "status": "ok",
                    "path": str(target.relative_to(self.workspace_dir)),
                },
                indent=2,
            )

        workspace_tools = []
        workspace_tool_specs = [
            (
                "list_workspace_files",
                (
                    "List files under the agent workspace. Use this to inspect "
                    "research_log.md, AGENTS.md, challenge_brief.md, and quirks/."
                ),
                list_workspace_files,
                "path",
                "Relative file or directory path inside the workspace. Use '.' for the workspace root.",
            ),
            (
                "read_workspace_file",
                "Read a UTF-8 text file from the workspace.",
                read_workspace_file,
                "path",
                "Relative file path inside the workspace.",
            ),
            (
                "write_workspace_file",
                "Write a UTF-8 text file inside the workspace, overwriting any existing content.",
                write_workspace_file,
                "path_and_content_json",
                'JSON object string with keys "path" and "content".',
            ),
            (
                "append_workspace_file",
                "Append UTF-8 text to a file inside the workspace.",
                append_workspace_file,
                "path_and_content_json",
                'JSON object string with keys "path" and "content".',
            ),
            (
                "delete_workspace_file",
                "Delete a file or empty directory from the workspace.",
                delete_workspace_file,
                "path",
                "Relative file or directory path inside the workspace.",
            ),
        ]

        for name, description, fn, field_name, field_description in workspace_tool_specs:
            if field_name in {"path", "input_json"}:
                workspace_tools.append(
                    self._make_single_string_tool(
                        name=name,
                        description=description,
                        coroutine=fn,
                        input_field_name=field_name,
                        input_description=field_description,
                    )
                )
                continue

            async def _json_wrapper(
                path_and_content_json: str,
                inner_fn=fn,
            ) -> str:
                data = json.loads(path_and_content_json)
                return await inner_fn(data["path"], data["content"])

            workspace_tools.append(
                self._make_single_string_tool(
                    name=name,
                    description=description,
                    coroutine=_json_wrapper,
                    input_field_name=field_name,
                    input_description=field_description,
                )
            )

        return workspace_tools

    def _build_mcp_tools(self, mcp_info: Dict[str, Any]) -> List[StructuredTool]:
        tools: List[StructuredTool] = []

        for wrapped_client in self.mcp_clients:
            server_name = wrapped_client.name
            server_tools = mcp_info.get(server_name, {}).get("tools", {})

            for tool_name, tool_info in server_tools.items():
                full_name = f"mcp__{server_name}__{tool_name}"
                schema = tool_info.get("parameters", {})
                description = tool_info.get("description", "").strip()
                wrapped_description = (
                    f"{description}\n\n"
                    "Call this by passing a JSON object string in `input_json` that matches "
                    f"the MCP schema below.\nSchema:\n{json.dumps(schema, indent=2)}"
                )

                async def _call_mcp_tool(
                    input_json: str,
                    *,
                    wrapped_client: WrappedMcpClient = wrapped_client,
                    tool_name: str = tool_name,
                ) -> str:
                    try:
                        arguments = json.loads(input_json) if input_json else {}
                    except json.JSONDecodeError as exc:
                        return json.dumps(
                            {
                                "error": f"Invalid JSON arguments for {tool_name}: {exc}",
                                "raw_input": input_json,
                            },
                            indent=2,
                        )

                    async with wrapped_client.client as client:
                        result = await client.call_tool(tool_name, arguments)
                    return self._serialize_tool_result(result)

                tools.append(
                    self._make_single_string_tool(
                        name=full_name,
                        description=wrapped_description,
                        coroutine=_call_mcp_tool,
                    )
                )

        return tools

    def _serialize_tool_result(self, result: Any) -> str:
        payload: Any = result

        for attr in (
            "structured_content",
            "structuredContent",
            "data",
            "content",
        ):
            if hasattr(result, attr):
                payload = getattr(result, attr)
                break

        if hasattr(payload, "model_dump"):
            payload = payload.model_dump()

        if isinstance(payload, list) and len(payload) == 1:
            item = payload[0]
            if isinstance(item, dict) and "text" in item and len(item) == 1:
                payload = item["text"]
            elif hasattr(item, "text"):
                payload = item.text

        if isinstance(payload, str):
            return payload

        try:
            return json.dumps(payload, indent=2, default=str)
        except TypeError:
            return str(payload)

    def _normalize_generated_content(self, response: Any) -> List[ChatMessage]:
        generated_content = getattr(response, "generated_content", None)
        if generated_content:
            return generated_content

        completion = getattr(response, "completion", None)
        if completion is None:
            return []

        return [ChatMessage(role=MessageRole.assistant, content=completion)]

    async def _invoke_tool(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        tool = self._tool_map.get(tool_name)
        if tool is None:
            return json.dumps({"error": f"Unknown tool: {tool_name}"}, indent=2)

        if hasattr(tool, "ainvoke"):
            result = await tool.ainvoke(arguments)
        else:
            result = tool.invoke(arguments)

        if inspect.isawaitable(result):
            result = await result

        if isinstance(result, str):
            return result

        try:
            return json.dumps(result, indent=2, default=str)
        except TypeError:
            return str(result)

    async def _query(
        self,
        prompt: str,
        max_run_length: Optional[float] = None,
        max_token_length: Optional[int] = None,
        **kwargs,
    ) -> None:
        if max_run_length is not None and max_token_length is not None:
            raise ValueError(
                "Cannot specify both max_run_length and max_token_length. Please specify at most one."
            )

        self.transcript.add_user_message(prompt)
        self._conversation_history.append(
            ChatMessage(role=MessageRole.user, content=prompt)
        )

        start_time = asyncio.get_event_loop().time()
        turns = 0

        while turns < self._max_turns_per_query:
            turns += 1

            if max_run_length is not None:
                elapsed = asyncio.get_event_loop().time() - start_time
                remaining_time = max_run_length - elapsed
                if remaining_time <= 0:
                    break
            else:
                remaining_time = None

            prompt_obj = Prompt(messages=self._conversation_history.copy())
            api_kwargs = {
                "model_id": self._model_id,
                "prompt": prompt_obj,
                "tools": self._tools,
                "max_tokens": self._max_tokens_per_completion,
            }
            api_kwargs.update(kwargs)

            if remaining_time is not None:
                responses = await asyncio.wait_for(api(**api_kwargs), timeout=remaining_time)
            else:
                responses = await api(**api_kwargs)

            if not responses:
                raise RuntimeError("OpenAI agent received an empty response list")

            response = responses[0]
            if response.usage and response.usage.output_tokens is not None:
                add_tokens(self.workspace_dir.name, response.usage.output_tokens)

            generated_content = self._normalize_generated_content(response)
            if not generated_content:
                break

            convert_safetytooling_content_to_docent(
                generated_content=generated_content,
                agent_transcript=self.transcript,
                model_id=self._model_id,
            )
            self._conversation_history.extend(generated_content)

            tool_calls = extract_tool_calls_from_safetytooling_content(
                generated_content, self._model_id
            )

            if max_token_length is not None and self.total_generated_tokens >= max_token_length:
                break

            if not tool_calls:
                break

            for tool_call in tool_calls:
                tool_result = await self._invoke_tool(tool_call.function, tool_call.arguments)
                self.transcript.add_tool_message(
                    content=tool_result,
                    tool_call_id=tool_call.id,
                    function=tool_call.function,
                )
                self._conversation_history.append(
                    ChatMessage(
                        role=MessageRole.tool,
                        content={
                            "tool_name": tool_call.function,
                            "tool_call_id": tool_call.id,
                            "message": tool_result,
                        },
                    )
                )

            if max_run_length is not None:
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed >= max_run_length:
                    break

            if max_token_length is not None and self.total_generated_tokens >= max_token_length:
                break

    async def cleanup(self) -> None:
        """No persistent external client to clean up."""
        return None
