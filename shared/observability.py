"""
可观测性埋点（OpenTelemetry）

- Trace：run（根 span）/ llm（单次思考）/ plan / step / tool，通过 OTLP/HTTP 发往 vision
- Log：OTel LoggingHandler 捕获 logging，自动携带当前 trace/span（仅 run 上下文内）
- 开关：VISION_ENABLED=true；VISION_OTLP_ENDPOINT 默认 http://localhost:8100
- run_id 即 trace_id；跨进程经 A2A metadata 的 W3C traceparent 传播
"""

from __future__ import annotations

import json
import logging
import os
import socket
import time
import warnings
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

_ENABLED = (
    os.getenv("VISION_ENABLED", "true").lower() != "false"
    and os.getenv("OTEL_SDK_DISABLED", "false").lower() != "true"
)
_ENDPOINT = os.getenv("VISION_OTLP_ENDPOINT", "http://localhost:8100").rstrip("/")
_PROPAGATOR = TraceContextTextMapPropagator()
_INITIALIZED = False

_PHASE: ContextVar[str | None] = ContextVar("vision_phase", default=None)
_STEP_ID: ContextVar[str | None] = ContextVar("vision_step_id", default=None)
_LAST_LLM_SPAN_ID: ContextVar[str | None] = ContextVar("vision_last_llm_span_id", default=None)

_SERVICE_BY_CN_NAME = {
    "主智能体": "orchestrator",
    "网络搜索智能体": "network-search",
    "数据库查询智能体": "database-query",
    "向量检索智能体": "vector-search",
    "长期记忆智能体": "memory-agent",
    "文档撰写智能体": "document-writer",
    "异步摘要智能体": "summary-agent",
}
_SERVICE_BY_MODULE = {
    "orchestrator": "orchestrator",
    "network_search": "network-search",
    "database_query": "database-query",
    "vector_search": "vector-search",
    "memory_agent": "memory-agent",
    "document_writer": "document-writer",
    "backend": "summary-agent",
}


def _service_name() -> str:
    if name := os.getenv("VISION_SERVICE_NAME"):
        return name
    if name := _SERVICE_BY_CN_NAME.get(os.getenv("DEEPSEARCH_SERVICE_NAME", "")):
        return name
    app = os.getenv("AGENT_APP", "")
    parts = app.split(".")
    if len(parts) >= 2 and parts[0] == "agents":
        return _SERVICE_BY_MODULE.get(parts[1], parts[1])
    return "deepsearch"


def _tracer():
    return trace.get_tracer("deepsearch")


def init_observability() -> None:
    """初始化 OTel TracerProvider / LoggerProvider（进程内幂等）。"""
    global _INITIALIZED
    if _INITIALIZED or not _ENABLED:
        return
    _INITIALIZED = True

    instance = os.getenv("HOSTNAME") or socket.gethostname()
    resource = Resource.create(
        {"service.name": _service_name(), "service.instance.id": instance}
    )

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{_ENDPOINT}/v1/traces"))
    )
    trace.set_tracer_provider(tracer_provider)

    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(
        BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{_ENDPOINT}/v1/logs"))
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        handler = LoggingHandler(level=logging.INFO, logger_provider=logger_provider)
    handler.addFilter(_InTraceFilter())
    logging.getLogger().addHandler(handler)


class _InTraceFilter(logging.Filter):
    """只导出 run 上下文（处于有效 trace 中）的日志。"""

    def filter(self, record: logging.LogRecord) -> bool:
        return trace.get_current_span().get_span_context().is_valid


@contextmanager
def phase(name: str):
    token = _PHASE.set(name)
    try:
        yield
    finally:
        _PHASE.reset(token)


def last_llm_span_id() -> str | None:
    return _LAST_LLM_SPAN_ID.get()


class RunHandle:
    def __init__(self, span: trace.Span, token: object) -> None:
        self._span = span
        self._token = token

    def finish(self, status: str = "done", input_tokens: int = 0, output_tokens: int = 0,
               result_preview: str = "", error: str = "") -> None:
        span = self._span
        span.set_attribute("vision.status", status)
        span.set_attribute("vision.input_tokens", int(input_tokens or 0))
        span.set_attribute("vision.output_tokens", int(output_tokens or 0))
        if result_preview:
            span.set_attribute("vision.result_preview", result_preview[:500])
        if error:
            span.set_attribute("vision.error", str(error)[:1000])
        if status == "error":
            span.set_status(Status(StatusCode.ERROR, str(error)[:200]))
        span.end()
        otel_context.detach(self._token)


def start_run(query: str, thread_id: str, user_id: Any = None, model: str | None = None) -> RunHandle:
    span = _tracer().start_span(
        "run",
        attributes={
            "vision.kind": "run",
            "vision.thread_id": str(thread_id),
            "vision.user_id": "" if user_id is None else str(user_id),
            "vision.query": query[:8000],
            "vision.model": model or "",
        },
    )
    token = otel_context.attach(trace.set_span_in_context(span))
    return RunHandle(span, token)


def report_plan(plan: Any, source_span_id: str | None = None) -> None:
    steps = [s.model_dump() for s in getattr(plan, "steps", [])]
    span = _tracer().start_span(
        "plan",
        context=otel_context.get_current(),
        attributes={
            "vision.kind": "plan",
            "vision.version": 1,
            "vision.goal": getattr(plan, "goal", "") or "",
            "vision.steps": json.dumps(steps, ensure_ascii=False, default=str),
            "vision.source_span_id": source_span_id or "",
        },
    )
    span.end()


def report_skipped_step(step: Any, batch_index: int | None = None) -> None:
    step_id = getattr(step, "id", str(step))
    span = _tracer().start_span(
        f"step:{step_id}",
        context=otel_context.get_current(),
        attributes={
            "vision.kind": "step",
            "vision.step_id": step_id,
            "vision.tool": getattr(step, "tool", "") or "",
            "vision.description": getattr(step, "description", "") or "",
            "vision.batch_index": batch_index if batch_index is not None else -1,
            "vision.status": "skipped",
            "vision.result_code": "HIT",
        },
    )
    span.end()


@contextmanager
def step_span(step: Any, batch_index: int | None = None):
    """单个计划步骤的执行 span（当前 span，供其内部 LLM/工具 span 作为父节点）。"""
    step_id = getattr(step, "id", str(step))
    span = _tracer().start_span(
        f"step:{step_id}",
        context=otel_context.get_current(),
        attributes={
            "vision.kind": "step",
            "vision.step_id": step_id,
            "vision.tool": getattr(step, "tool", "") or "",
            "vision.description": getattr(step, "description", "") or "",
            "vision.batch_index": batch_index if batch_index is not None else -1,
            "vision.status": "ok",
        },
    )
    phase_token = _PHASE.set("executor_step")
    step_token = _STEP_ID.set(step_id)
    ctx_token = otel_context.attach(trace.set_span_in_context(span))
    try:
        yield span
    except Exception as exc:  # noqa: BLE001
        span.set_attribute("vision.status", "error")
        span.set_attribute("vision.error", str(exc)[:1000])
        span.record_exception(exc)
        span.set_status(Status(StatusCode.ERROR, str(exc)[:200]))
        raise
    finally:
        span.end()
        otel_context.detach(ctx_token)
        _STEP_ID.reset(step_token)
        _PHASE.reset(phase_token)


@contextmanager
def tool_span(name: str, args: dict | str | None = None):
    args_text = args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False, default=str)
    span = _tracer().start_span(
        f"tool:{name}",
        context=otel_context.get_current(),
        attributes={
            "vision.kind": "tool",
            "vision.tool_name": name,
            "vision.phase": _PHASE.get() or "",
            "vision.step_id": _STEP_ID.get() or "",
            "vision.args": args_text,
            "vision.status": "ok",
        },
    )
    token = otel_context.attach(trace.set_span_in_context(span))
    try:
        yield span
    except Exception as exc:  # noqa: BLE001
        span.set_attribute("vision.status", "error")
        span.set_attribute("vision.error", str(exc)[:1000])
        span.set_status(Status(StatusCode.ERROR, str(exc)[:200]))
        raise
    finally:
        span.end()
        otel_context.detach(token)


def inject_trace_metadata(metadata: dict | None = None) -> dict:
    """把当前 trace 上下文（W3C traceparent）和 step_id 合并进 A2A metadata。"""
    carrier: dict[str, Any] = dict(metadata or {})
    _PROPAGATOR.inject(carrier=carrier)
    if step_id := _STEP_ID.get():
        carrier["vision_step_id"] = step_id
    return carrier


class RemoteContextHandle:
    def __init__(self, ctx_token: object, phase_token: object, step_token: object) -> None:
        self._ctx_token = ctx_token
        self._phase_token = phase_token
        self._step_token = step_token

    def detach(self) -> None:
        _STEP_ID.reset(self._step_token)
        _PHASE.reset(self._phase_token)
        otel_context.detach(self._ctx_token)


def attach_remote_context(metadata: Any) -> RemoteContextHandle:
    """子智能体侧：从 A2A metadata 恢复 trace 上下文并设为当前上下文。"""
    try:
        carrier = dict(metadata) if metadata else {}
    except Exception:  # noqa: BLE001
        carrier = {}
    ctx = _PROPAGATOR.extract(carrier=carrier)
    ctx_token = otel_context.attach(ctx)
    phase_token = _PHASE.set("subagent")
    step_token = _STEP_ID.set(carrier.get("vision_step_id") or None)
    return RemoteContextHandle(ctx_token, phase_token, step_token)


# ---------------------------------------------------------------------------
# LangChain 回调：LLM 调用 → thought span；工具调用 → tool span
# ---------------------------------------------------------------------------


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _serialize_messages(messages: Any) -> str:
    out: list[dict] = []
    for batch in messages or []:
        for msg in batch or []:
            try:
                out.append(msg.model_dump())
            except Exception:  # noqa: BLE001
                out.append({"type": getattr(msg, "type", ""), "content": str(getattr(msg, "content", ""))})
    return _json(out)


class VisionCallbackHandler(BaseCallbackHandler):
    """挂在 shared.llm.model 上，捕获每次 LLM 调用为一条 thought span。"""

    def __init__(self) -> None:
        self._llm_spans: dict[str, dict[str, Any]] = {}

    def _start(self, key: str, serialized: Any, input_json: str, metadata: Any) -> None:
        if not trace.get_current_span().get_span_context().is_valid:
            return
        model_name = (
            (metadata or {}).get("ls_model_name")
            or (serialized or {}).get("kwargs", {}).get("model_name")
            or (serialized or {}).get("name", "")
        )
        span = _tracer().start_span(
            "llm",
            context=otel_context.get_current(),
            attributes={
                "vision.kind": "llm",
                "vision.phase": _PHASE.get() or "",
                "vision.step_id": _STEP_ID.get() or "",
                "vision.model": str(model_name or ""),
                "vision.input_messages": input_json,
                "vision.status": "ok",
            },
        )
        self._llm_spans[key] = {"span": span, "start": time.time(), "ttft": None, "chunks": []}

    def on_chat_model_start(self, serialized, messages, *, run_id, parent_run_id=None, **kwargs) -> None:
        self._start(str(run_id), serialized, _serialize_messages(messages), kwargs.get("metadata"))

    def on_llm_start(self, serialized, prompts, *, run_id, parent_run_id=None, **kwargs) -> None:
        self._start(str(run_id), serialized, _json(list(prompts or [])), kwargs.get("metadata"))

    def on_llm_new_token(self, token, *, run_id, **kwargs) -> None:
        state = self._llm_spans.get(str(run_id))
        if not state:
            return
        if state["ttft"] is None:
            state["ttft"] = int((time.time() - state["start"]) * 1000)
        state["chunks"].append(token if isinstance(token, str) else str(token))

    def on_llm_end(self, response, *, run_id, **kwargs) -> None:
        state = self._llm_spans.pop(str(run_id), None)
        if not state:
            return
        span = state["span"]
        output_text = ""
        reasoning_text = ""
        tool_calls = None
        input_tokens = output_tokens = None
        try:
            generation = response.generations[0][0]
            message = getattr(generation, "message", None)
            if message is not None:
                content = getattr(message, "content", "") or ""
                if isinstance(content, list):
                    content = "\n".join(
                        str(p.get("text", p)) if isinstance(p, dict) else str(p) for p in content
                    )
                output_text = str(content)
                additional = getattr(message, "additional_kwargs", None) or {}
                reasoning_text = additional.get("reasoning_content") or additional.get("reasoning") or ""
                calls = getattr(message, "tool_calls", None) or []
                if calls:
                    tool_calls = _json(calls)
                usage = getattr(message, "usage_metadata", None) or {}
                input_tokens = usage.get("input_tokens")
                output_tokens = usage.get("output_tokens")
            else:
                output_text = str(getattr(generation, "text", "") or "")
        except Exception:  # noqa: BLE001
            pass
        if not output_text and state["chunks"]:
            output_text = "".join(state["chunks"])
        if input_tokens is None:
            llm_output = getattr(response, "llm_output", None) or {}
            token_usage = llm_output.get("token_usage") or llm_output.get("usage") or {}
            input_tokens = token_usage.get("prompt_tokens")
            output_tokens = token_usage.get("completion_tokens")

        duration_ms = int((time.time() - state["start"]) * 1000)
        span.set_attribute("vision.output_text", output_text)
        if reasoning_text:
            span.set_attribute("vision.reasoning_text", str(reasoning_text))
        if tool_calls:
            span.set_attribute("vision.tool_calls", tool_calls)
        if input_tokens is not None:
            span.set_attribute("vision.input_tokens", int(input_tokens))
        if output_tokens is not None:
            span.set_attribute("vision.output_tokens", int(output_tokens))
        span.set_attribute("vision.ttft_ms", state["ttft"] if state["ttft"] is not None else duration_ms)
        span.set_attribute("vision.duration_ms", duration_ms)
        span.end()
        if _PHASE.get() == "planner":
            _LAST_LLM_SPAN_ID.set(format(span.get_span_context().span_id, "016x"))

    def on_llm_error(self, error, *, run_id, **kwargs) -> None:
        state = self._llm_spans.pop(str(run_id), None)
        if not state:
            return
        span = state["span"]
        span.set_attribute("vision.status", "error")
        span.set_attribute("vision.error", str(error)[:1000])
        span.set_status(Status(StatusCode.ERROR, str(error)[:200]))
        span.record_exception(error)
        span.end()


class VisionToolHandler(BaseCallbackHandler):
    """通过 agent.invoke(config={"callbacks": ...}) 注入，捕获子智能体内部工具调用。"""

    def __init__(self) -> None:
        self._tool_spans: dict[str, dict[str, Any]] = {}

    def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, **kwargs) -> None:
        if not trace.get_current_span().get_span_context().is_valid:
            return
        name = (serialized or {}).get("name") or kwargs.get("name") or "tool"
        args = input_str
        inputs = kwargs.get("inputs")
        if isinstance(inputs, dict) and inputs:
            args = _json(inputs)
        span = _tracer().start_span(
            f"tool:{name}",
            context=otel_context.get_current(),
            attributes={
                "vision.kind": "tool",
                "vision.tool_name": str(name),
                "vision.phase": _PHASE.get() or "",
                "vision.step_id": _STEP_ID.get() or "",
                "vision.args": args if isinstance(args, str) else _json(args),
                "vision.status": "ok",
            },
        )
        self._tool_spans[str(run_id)] = {"span": span, "start": time.time()}

    def on_tool_end(self, output, *, run_id, **kwargs) -> None:
        state = self._tool_spans.pop(str(run_id), None)
        if not state:
            return
        span = state["span"]
        span.set_attribute("vision.result_preview", str(output)[:1000])
        span.set_attribute("vision.duration_ms", int((time.time() - state["start"]) * 1000))
        span.end()

    def on_tool_error(self, error, *, run_id, **kwargs) -> None:
        state = self._tool_spans.pop(str(run_id), None)
        if not state:
            return
        span = state["span"]
        span.set_attribute("vision.status", "error")
        span.set_attribute("vision.error", str(error)[:1000])
        span.set_status(Status(StatusCode.ERROR, str(error)[:200]))
        span.end()
