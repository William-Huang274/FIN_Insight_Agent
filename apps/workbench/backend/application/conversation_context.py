"""Public navigation over canonical checkpoints; no copied memory store."""
from collections import Counter
from langchain_core.messages import convert_to_messages, messages_from_dict
from sec_agent.agent_runtime.context_navigation import checkpoint_index
from sec_agent.agent_runtime.model_context import RequestSummaryMiddleware


def context_messages(state):
    # SDK checkpoints contain serialized LangChain messages. Converting them as
    # new chat input moves fields such as usage_metadata into additional_kwargs
    # and invalidates the original prefix digest. Preserve legacy role inputs.
    messages = []
    for value in state.get('values', {}).get('messages', []):
        if (isinstance(value, dict) and 'role' not in value and 'content' in value
                and value.get('type') in {'ai', 'human', 'system', 'tool', 'function', 'chat'}):
            messages.extend(messages_from_dict([dict(type=value['type'], data=value)]))
        else:
            messages.extend(convert_to_messages([value]))
    return messages


def context_status(state, harness='native'):
    values = state.get('values', {})
    messages = context_messages(state)
    record = values.get('request_summary') or {}
    failure = values.get('request_summary_failure')
    mismatch = None
    try:
        projected = RequestSummaryMiddleware.projected_messages({**values,'messages':messages}) if messages else []
    except ValueError as error:
        if error.args != ("request_summary_history_changed",):
            raise
        # Only a display fallback. Never change a checkpoint or grant dispatch.
        projected = messages
        failure = True
        mismatch = ("本次查看无法核对摘要，仍可查看原始消息与运行进度。"
                    "摘要暂不显示，条数按本次读取的原消息统计。发送前仍会重新校验。")
    return {
        'regions': dict(Counter(r['region'] for r in checkpoint_index(messages))),
        'original_message_count':len(messages), 'projected_message_count':len(projected),
        'summary_count':record.get('count', 0),
        'summary_status':'unavailable' if harness=='hermes' else 'failed' if failure else 'active',
        'summary_text':'' if mismatch else (record.get('message') or {}).get('content',''),
        'original_history_retained':True,
        'notice':mismatch or ('Hermes 原生会话保存并支持原文回读；自动压缩尚未启用。下方目录展示工作台已保存的公开消息；工具可读取 Hermes 会话原文。接近输入上限时请使用交接入口。'
            if harness=='hermes' else '摘要只用于定位与接续，原始消息、数字凭证和来源独立保留。新用户轮次按需摘要，每轮最多一次；失败不自动重试。'),
        'failure_notice':mismatch or ('本次摘要未成功，未采用残缺内容。上一有效视图和原文保留，可核对后继续或交接到新窗口。' if failure else None),
    }
