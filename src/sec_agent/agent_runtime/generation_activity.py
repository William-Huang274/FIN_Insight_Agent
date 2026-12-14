"""Ephemeral assistant previews. Only progress metadata enters replayable event logs."""
import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from time import monotonic
from uuid import UUID, uuid4

from .response_stream import MESSAGES, ResponseFailure, classify, progress

LABEL = {
    "connecting": "正在请求模型，等待服务商响应。",
    "accepted": "已收到服务商的生成事件。",
    "generating": "模型正在处理请求。",
    "writing": "正在生成内容，正式结果以保存后的消息或报告为准。",
    "tool": "模型正在准备工具调用，尚未执行。",
    "completed": "已收到本次模型结果，工作台将继续处理。",
    "failed": "本次生成未完成。",
    "withdrawn": "已撤下本次预览。",
}
TERMINAL = {"completed", "failed", "withdrawn"}
MAX_PREVIEW = 16384
log = logging.getLogger(__name__)


def path_for(root, call_id):
    return Path(root) / ("generation-" + str(UUID(str(call_id))) + ".json")


def replace_preview(root, event, text):
    """One bounded file per active call. Never put its text in the graph or audit history."""
    path = path_for(root, event["call_id"])
    if not text:
        path.unlink(missing_ok=True)
        return
    temp = path.with_suffix("." + uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as out:
            json.dump(dict(event, preview_text=text), out, ensure_ascii=False)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class OutputLimitError(ValueError):
    def __init__(self, limit):
        super().__init__('case_review_truncated_no_partial_acceptance')
        self.limit = limit

    def public(self):
        amount = f'（本次上限 {self.limit:,} token）' if self.limit else ''
        return dict(error_code='max_output_tokens', error_phase='result',
                    objective=f'本次模型输出达到长度限制{amount}。思考、工具参数和回答共用长度。'
                              '已完成的查阅仍保留，截断内容没有执行或作为完整回答，未自动重发。')


def failure_fields(exc):
    if isinstance(exc, OutputLimitError):
        return exc.public()
    if isinstance(exc, ResponseFailure):
        return exc.public()
    code = classify(exc)
    if str(exc) in {"case_review_truncated_no_partial_acceptance", "case_review_incomplete_provider_response"}:
        code = "incomplete"
    return dict(error_code=code, error_phase="result", objective=MESSAGES[code] + "。未自动重发。")


class Generation:
    """Marshal worker callbacks onto the originating graph loop, including cancellation."""
    def __init__(self, audit, call_id, summary):
        self.audit, self.call_id = audit, call_id
        self.root = getattr(audit.activity_sink, "generation_root", None)
        self.public = audit.stream_public and not summary
        self.loop = asyncio.get_running_loop()
        self.started = monotonic()
        self.seq = 0
        self.last = None
        self.last_write = 0
        self.closed = self.hidden = False
        self.item = self.text = ""
        self.writer = None
        if audit.stream_public:
            from langgraph.config import get_stream_writer
            self.writer = get_stream_writer()

    def diagnostic(self, fields):
        self.audit.private_sink(dict(event="transport", actor=self.audit.actor, **fields))

    def __call__(self, status, **kw):
        if not self.closed:
            self.loop.call_soon_threadsafe(self.update, status, kw)

    def update(self, status, kw):
        if self.closed:
            return
        if status == "connecting" and kw.get("reconnect") in (1,2):
            self.emit(status, objective=f"生成请求尚未发送，正在第 {kw['reconnect']} 次重连。")
            return
        if status == "tool":
            self.hidden = True
        if status == "writing":
            phase = kw.get("phase")
            show = self.public and (
                (self.audit.actor == "conversation" and phase in (None, "final_answer")) or
                (self.audit.actor in {"lead", "writer", "quick_writer"} and phase == "final_answer"))
            if not show:
                status = "generating"
            elif not self.hidden:
                if self.item != kw["item_id"]:
                    self.item, self.text = kw["item_id"], ""
                self.text = (self.text + kw["delta"])[:MAX_PREVIEW]
                # Fail closed on text-encoded provider control syntax and incomplete tags.
                if re.search(r"<(?:[|｜]|/?(?:think|analysis|tool_call|function_call)\b)", self.text, re.I):
                    self.hidden = True
                    status = "withdrawn"
        if status != "writing" or self.hidden:
            self.text = ""
        if status == self.last and (not self.text or monotonic() - self.last_write < .30):
            return
        self.emit(status, self.display_text())

    def display_text(self):
        end = self.text.rfind("<")
        return self.text[:end] if end > self.text.rfind(">") else self.text

    def emit(self, status, text="", **fields):
        self.seq += 1
        self.last, self.last_write = status, monotonic()
        event = dict(kind="stage", event="generation", actor=self.audit.actor, call_id=self.call_id,
                     sequence=self.seq, status=status, objective=LABEL[status],
                     elapsed_ms=round((monotonic() - self.started) * 1000, 3),
                     recorded_at=datetime.now(timezone.utc).isoformat())
        event.update(fields)
        if self.root:
            event["run_id"] = self.root.name
            try:
                replace_preview(self.root, event, text)
            except (OSError, ValueError) as exc:
                log.warning("preview unavailable call=%s type=%s", self.call_id, type(exc).__name__)
        # Keep transient stages out of checkpoints and cost aggregation.
        self.audit.activity_sink(event)
        if self.writer:
            self.writer(event)

    async def heartbeat(self):
        # A clock tick says nothing about provider progress. Retain the last
        # observed phase, including silence before headers or during reasoning.
        while True:
            await asyncio.sleep(10)
            if not self.closed and self.last and self.last not in TERMINAL:
                self.emit(self.last, self.display_text())

    async def execute(self, action, *args):
        token = progress.set(self)
        clock = self.loop.create_task(self.heartbeat())
        try:
            result = await action(*args)
        except BaseException as exc:
            self.closed = True
            self.emit("withdrawn" if isinstance(exc, asyncio.CancelledError) else "failed", **failure_fields(exc))
            raise
        else:
            self.closed = True
            self.emit("completed")
            return result
        finally:
            self.closed = True
            self.text = ""
            clock.cancel()
            progress.reset(token)
