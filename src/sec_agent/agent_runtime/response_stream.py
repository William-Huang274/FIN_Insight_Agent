"""One HTTP submission per dispatch, with bounded pre-send reconnection."""
import asyncio
from contextvars import ContextVar
from contextlib import contextmanager, ExitStack, nullcontext
from dataclasses import dataclass, field
import json
import logging
import re
import socket
import ssl
from time import monotonic
from uuid import uuid4

import httpx

from sec_agent.adapters.model_dispatch_store import DispatchBlocked

progress = ContextVar("fin_response_progress", default=None)
_dispatch = ContextVar("fin_response_transport", default=None)


@contextmanager
def dispatch_connection():
    """One optional keep-alive connection from token count to its generation.

    Create the client lazily in the counting worker. No global pool, cross-run
    cookies, or retries of a generation. Replays need no client.
    """
    with ExitStack() as stack:
        token = _dispatch.set((stack, {}))
        try:
            yield
        finally:
            _dispatch.reset(token)


def _client(url, count):
    scope = _dispatch.get()
    if scope is None:
        return httpx.Client(follow_redirects=False, trust_env=False)
    stack, clients = scope
    endpoint = url.removesuffix("/input_tokens") if count else url
    if count:
        client = stack.enter_context(httpx.Client(follow_redirects=False, trust_env=False,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1, keepalive_expiry=15)))
        clients[endpoint] = client
        return nullcontext(client)
    client = clients.pop(endpoint, None)
    if client is None:
        return httpx.Client(follow_redirects=False, trust_env=False)
    client.cookies.clear()
    return nullcontext(client)


log = logging.getLogger(__name__)
MESSAGES = {
    "connect_timeout": "连接模型服务超时",
    "pool_timeout": "等待本机连接池超时",
    "dns": "模型服务域名解析失败",
    "tls": "与模型服务的加密握手失败",
    "connect": "未能连接模型服务",
    "proxy": "代理连接失败",
    "write_timeout": "发送请求超时",
    "write": "发送请求时连接中断",
    "read_timeout": "等待模型服务下一段数据超时",
    "read": "读取模型响应时连接中断",
    "protocol": "模型服务连接异常中断或响应协议错误",
    "encoding": "响应编码无效",
    "json": "响应内容无法解析为 JSON",
    "schema": "模型响应格式不符合约定",
    "sequence": "响应事件顺序或标识不一致",
    "truncated_stream": "响应流在完成回执前结束",
    "content_type": "未收到约定的事件流",
    "provider_failed": "模型服务报告生成失败",
    "provider_error": "模型服务返回错误事件",
    "incomplete": "模型未完整生成本次结果",
    "http": "模型服务拒绝请求或发生错误",
    "auth": "模型服务鉴权失败",
    "forbidden": "模型服务拒绝访问",
    "rate_limit": "模型服务限流或额度不足",
    "server": "模型服务端出现错误",
    "deadline": "本次模型响应超过总等待时间",
    "cancelled": "本次生成已中止",
    "transport": "模型通信失败",
    "processing": "处理本次模型结果时出错",
}
SAFE_CODES = {"insufficient_quota", "rate_limit_exceeded", "invalid_api_key", "model_not_found",
              "context_length_exceeded", "invalid_request_error", "server_error", "max_output_tokens",
              "content_filter", "billing_hard_limit_reached", "invalid_prompt", "failed_generation"}


def identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value) else None


class ResponseFailure(DispatchBlocked):
    """Only controlled labels reach public events. A missing receipt never implies zero cost."""
    def __init__(self, code, phase, operation="responses", status=None, *, rejected=False, receipt=None):
        self.code, self.phase, self.operation = code, phase, operation
        self.status_code, self.rejected, self.receipt = status, rejected, receipt
        self.unsent_connection = self.unsent_count_connection = False
        self.attempt = 1
        super().__init__(f"openai_{operation}_{code}" + (f"_{status}" if status and status >= 400 else ""))

    def public(self):
        note = ("核算输入时" if self.operation == "count" else "") + MESSAGES[self.code]
        if self.status_code and self.status_code >= 400:
            note += f"（HTTP {self.status_code}）"
        if self.operation == "count":
            note += "。未发送生成请求。"
        elif self.unsent_connection:
            note += f"。已尝试建立连接 {self.attempt} 次，生成请求未发出。"
        elif self.rejected:
            note += "。本次未进入生成，未自动重发。"
        elif self.phase in {"send_headers", "send_body"}:
            note += "。已开始发送，送达状态未确认，已停止重发。请核对本会话用量。"
        elif self.status_code is not None or self.phase in {"stream", "first_event", "provider"}:
            note += "。已收到服务端响应，未自动重发。请核对回执和本会话用量。"
        else:
            note += "。未自动重发。费用和待核金额请查看本会话额度。"
        return dict(error_code=self.code, error_phase=self.phase, http_status_code=self.status_code,
                    objective=note)


def classify(exc):
    if isinstance(exc, httpx.ConnectError):
        cause = exc
        for _ in range(8):
            if isinstance(cause, socket.gaierror):
                return "dns"
            if isinstance(cause, ssl.SSLError):
                return "tls"
            if cause is None:
                break
            cause = cause.__cause__ or cause.__context__
        return "connect"
    for cls, name in ((httpx.ConnectTimeout, "connect_timeout"), (httpx.PoolTimeout, "pool_timeout"),
                      (httpx.ReadTimeout, "read_timeout"), (httpx.WriteTimeout, "write_timeout"),
                      (httpx.ReadError, "read"), (httpx.WriteError, "write"), (httpx.ProxyError, "proxy"),
                      (httpx.ProtocolError, "protocol"), (httpx.DecodingError, "encoding"),
                      (UnicodeError, "encoding"), (json.JSONDecodeError, "json"),
                      (asyncio.CancelledError, "cancelled"), (httpx.HTTPError, "transport")):
        if isinstance(exc, cls):
            return name
    return "processing"


@dataclass
class Trace:
    operation: str
    start: float = field(default_factory=monotonic)
    phase: str = "await_headers"
    status: int | None = None
    receipt: dict | None = None
    send_started: bool = False
    handshake_open: bool = False
    fields: dict = field(default_factory=lambda: dict(client_request_id=str(uuid4())))

    def mark(self, key):
        self.fields.setdefault(key + "_ms", round((monotonic() - self.start) * 1000, 3))

    def failure(self, code, *, rejected=False):
        return ResponseFailure(code, self.phase, self.operation, self.status, rejected=rejected,
                               receipt=self.receipt)

    def provider_code(self, value):
        if isinstance(value, dict):
            code = value.get("code") or value.get("reason")
            if isinstance(code, str) and code in SAFE_CODES:
                self.fields["provider_code"] = code

    def network(self, name, info):
        # httpcore emits milestones independently of body chunks. Do not persist
        # info: it can contain sockets, request headers or raw exception details.
        phase = {"connect_tcp": "connect", "start_tls": "tls", "send_request_headers": "send_headers",
                 "send_request_body": "send_body", "receive_response_headers": "await_headers"}
        parts = name.split(".")
        # Monotonic latch: no subsequent connection event may make a write safe.
        if len(parts)==3 and parts[1].startswith(("send_", "receive_")):
            self.send_started = True
        if len(parts) == 3 and parts[1] in phase:
            if parts[2] == "started":
                self.phase = phase[parts[1]]
                self.handshake_open = self.phase in {"connect","tls"}
            elif parts[2] == "complete":
                self.handshake_open = False
                self.mark(parts[1])

    def headers(self, response):
        self.mark("headers")
        self.status = response.status_code
        self.fields["request_id"] = identifier(response.headers.get("x-request-id"))
        self.phase = "headers"
        if self.operation == "responses":
            log.info("fin_openai_headers %s", json.dumps(dict(self.fields, http_status_code=self.status)))
        if self.status != 200:
            # Never record an arbitrary provider body or error message.
            try:
                buf = bytearray()
                for chunk in response.iter_bytes():
                    if len(buf) + len(chunk) > 8192:
                        break
                    buf.extend(chunk)
                self.provider_code(json.loads(buf).get("error"))
            except (ValueError, AttributeError, httpx.HTTPError):
                pass
            code = {401: "auth", 403: "forbidden", 429: "rate_limit"}.get(
                self.status, "server" if self.status >= 500 else "http")
            raise self.failure(code, rejected=self.status in (400, 401, 403, 404, 413, 422, 429))

    def observe(self, status, **data):
        if observer := progress.get():
            observer(status, **data)


def consume(source, trace):
    """Read events incrementally. Only assistant output_text is eligible for display."""
    trace.headers(source.response)
    if source.response.headers.get("content-type", "").split(";")[0].strip().lower() != "text/event-stream":
        raise trace.failure("content_type")
    trace.phase = "first_event"
    last, accepted, tool = -1, False, False
    visible = {}
    for event in source.iter_sse():
        if monotonic() - trace.start > 1800:
            raise trace.failure("deadline")
        if not event.data:
            continue
        if event.data == "[DONE]":
            break
        trace.mark("first_event")
        trace.phase = "stream"
        data = json.loads(event.data)
        if not isinstance(data, dict) or not isinstance(data.get("type"), str):
            raise trace.failure("schema")
        kind = data["type"]
        if event.event not in ("", "message", kind):
            raise trace.failure("sequence")
        seq = data.get("sequence_number")
        if seq is not None:
            if type(seq) is not int or seq <= last:
                raise trace.failure("sequence")
            last = seq
        response = data.get("response")
        if isinstance(response, dict) and "id" in response:
            rid = identifier(response["id"])
            first_id = "response_id" not in trace.fields
            if not rid or trace.fields.setdefault("response_id", rid) != rid:
                raise trace.failure("sequence")
            if first_id:
                log.info("fin_openai_response %s", json.dumps(trace.fields))
        if kind in ("error", "response.error", "response.failed"):
            trace.phase = "provider"
            trace.provider_code((response or {}).get("error") if isinstance(response, dict)
                                else data.get("error") or data)
            if isinstance(response, dict) and response.get("id") and response.get("status") == "failed":
                trace.receipt = response
            raise trace.failure("provider_failed" if kind == "response.failed" else "provider_error")
        if not accepted and kind.startswith("response."):
            trace.observe("accepted")
            accepted = True
        if kind in ("response.completed", "response.incomplete"):
            trace.phase = "terminal"
            trace.mark("terminal")
            if (not isinstance(response, dict) or response.get("status") != kind.split(".")[1]
                    or not response.get("id")):
                raise trace.failure("schema")
            trace.receipt = response
            if not isinstance(response.get("output"), list):
                raise trace.failure("schema")
            trace.provider_code(response.get("incomplete_details"))
            return response
        if kind == "response.output_item.added":
            item = data.get("item")
            if not isinstance(item, dict):
                raise trace.failure("schema")
            index = data.get("output_index")
            if item.get("type") == "function_call":
                tool = True
                trace.observe("tool")
            elif item.get("type") == "message" and item.get("role") == "assistant":
                if type(index) is int and identifier(item.get("id")):
                    visible[index] = (item["id"], item.get("phase"))
            elif item.get("type") == "reasoning" and not tool:
                trace.observe("generating")
        elif kind == "response.output_text.delta" and not tool:
            pair = visible.get(data.get("output_index"))
            if not pair or pair[0] != data.get("item_id"):
                continue
            delta = data.get("delta")
            if not isinstance(delta, str):
                raise trace.failure("schema")
            trace.mark("first_text")
            trace.observe("writing", delta=delta, phase=pair[1], item_id=pair[0])
    raise trace.failure("truncated_stream")


def post(url, payload, key, timeout, *, decode=None):
    # Reservations and request payloads stay bound to the original dispatch.
    # A handshake can fail twice before the one permitted HTTP submission.
    from time import sleep
    for attempt in range(1, 4):
        try:
            return _post_once(url, payload, key, timeout, decode=decode, attempt=attempt)
        except ResponseFailure as exc:
            exc.attempt = attempt
            observer = progress.get()
            if attempt == 3 or not exc.unsent_connection or getattr(observer,"closed",False):
                raise
            log.warning("fin_unsent_reconnect operation=%s phase=%s code=%s next_attempt=%s",
                        exc.operation, exc.phase, exc.code, attempt+1)
            if observer and exc.operation == "responses":
                observer("connecting", reconnect=attempt)
            sleep((1,3)[attempt-1])
            if getattr(observer,"closed",False):
                raise


def _post_once(url, payload, key, timeout, *, decode=None, attempt=1):
    from httpx_sse import connect_sse
    count = url.endswith("/input_tokens")
    trace = Trace("count" if count else "responses")
    trace.fields["connection_attempt"] = attempt
    headers = {"Authorization": "Bearer " + key, "X-Client-Request-Id": trace.fields["client_request_id"]}
    if observer := progress.get():
        trace.fields["call_id"] = observer.call_id
    # Per-read inactivity, independent of total elapsed time and connection setup.
    idle = timeout if count else max(timeout, 240)
    trace.fields["read_timeout_s"] = idle
    error = None
    try:
        timeout_config = httpx.Timeout(connect=15, pool=10, write=60, read=idle)
        with _client(url, count) as client:
            if count:
                with client.stream("POST", url, json=payload, headers=headers, timeout=timeout_config,
                                   extensions={"trace": trace.network}) as response:
                    trace.headers(response)
                    trace.phase = "count_body"
                    value = json.loads(response.read())
                    if (not isinstance(value, dict) or type(value.get("input_tokens")) is not int
                            or value["input_tokens"] < 1):
                        raise trace.failure("schema")
                    return value
            trace.observe("connecting")
            with connect_sse(client, "POST", url, json={**payload, "stream": True}, headers=headers, timeout=timeout_config,
                             extensions={"trace": trace.network}) as source:
                result = consume(source, trace)
            trace.phase = "decode"
            try:
                return decode(result) if decode else result
            except (ValueError, KeyError, AttributeError, TypeError, DispatchBlocked, IndexError):
                raise trace.failure("schema") from None
    except ResponseFailure as exc:
        error = exc
    except Exception as exc:
        trace.fields["exception_type"] = type(exc).__name__
        code = classify(exc)
        error = trace.failure(code, rejected=not trace.send_started and trace.status is None
            and (code!="tls" or trace.handshake_open) and code in {
            "pool_timeout", "connect_timeout", "dns", "tls", "connect"})
        if error.rejected and trace.handshake_open and trace.phase in {"connect","tls"}:
            cause = exc
            permanent = False
            for _ in range(12):
                if cause is None:
                    break
                if isinstance(cause,ssl.SSLError):
                    trace.fields["tls_reason"] = identifier(getattr(cause,"reason",None))
                    permanent |= isinstance(cause, (ssl.SSLCertVerificationError, ssl.CertificateError))
                    permanent |= getattr(cause,"reason",None) not in {
                        None, "UNEXPECTED_EOF_WHILE_READING", "SSL_ERROR_SYSCALL", "TLSV1_ALERT_INTERNAL_ERROR"}
                cause = cause.__cause__ or cause.__context__
            error.unsent_connection = not permanent
            error.unsent_count_connection = count and error.unsent_connection
    finally:
        trace.mark("elapsed")
        fields = dict(trace.fields, operation=trace.operation, phase=trace.phase, http_status_code=trace.status,
                      send_started=trace.send_started, reconnect_eligible=bool(error and error.unsent_connection),
                      error_code=error.code if error else None,
                      terminal_status=(trace.receipt or {}).get("status"))
        log.log(logging.WARNING if error else logging.INFO, "fin_openai_transport %s", json.dumps(fields))
        if observer := progress.get():
            observer.diagnostic(fields)
    raise error from None
