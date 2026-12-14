"""Disambiguate a repeated scenario value without inferring intent from equality."""

from decimal import Decimal, InvalidOperation
from langchain_core.tools import ToolException


def check_project_inputs(request, observed):
    candidates = {}
    for key, item in observed.items():
        pin = item.get("project_input")
        if pin and item.get("value_decimal") is not None:
            candidates.setdefault(Decimal(item["value_decimal"]), []).append(
                f"{pin['title']} · {pin['period']} · {pin['unit']} v{pin['revision']} {key}"
            )
    missing = []
    for name, op in (
        getattr(request, "operands", None) or getattr(request, "inputs", {})
    ).items():
        if op.source_id or op.based_on or op.independent or not op.literal:
            continue
        try:
            matches = candidates.get(Decimal(op.literal.replace(",", "")))
        except InvalidOperation:
            continue
        if matches:
            missing.append(
                name + " 与已读值相同，需区分来源：" + " / ".join(matches[:4])
            )
    if missing:
        raise ToolException(
            "；".join(missing[:8])
            + "。没有自动匹配。沿用时只传 source_id。调整数值或改变用途时用 based_on 指向原编号，并给 literal、assumption_note。独立估计或同值巧合可设 independent=true，并说明自己的依据。请一次修正这些输入。"
        )
