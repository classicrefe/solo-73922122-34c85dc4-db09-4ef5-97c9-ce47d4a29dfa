"""与 Web 框架无关的十进制核算工具。"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

ZERO = Decimal("0")


def to_decimal(value: Any) -> Decimal:
    """把 API/数据库中的值转换为 Decimal。

    - 原始 JSON 数字可由路由以 ``parse_float=Decimal`` 解析，保留词面十进制值；
    - 旧 SQLite REAL 数据经过 Python float 读出，``repr(float)`` 正是升级前
      JSON API 可查到的最短十进制表示；
    - 不允许 NaN/Infinity。
    """
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, bool):
        raise ValueError("布尔值不是合法的用量数字")
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, float):
        result = Decimal(repr(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("用量不能为空")
        try:
            result = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"无法解析为十进制数字: {value!r}") from exc
    else:
        raise ValueError(f"无法解析为十进制数字: {value!r}")

    if not result.is_finite():
        raise ValueError("用量必须是有限数字")
    return result


def decimal_text(value: Any) -> str:
    """输出可存入 TEXT 列或 JSON 数字字面量的普通十进制文本。"""
    value = to_decimal(value)
    return format(value, "f")


def exact_sum(values: list[Any] | tuple[Any, ...]) -> Decimal:
    """任意精度十进制求和，避免默认 Decimal 上下文精度截断。"""
    decimals = [to_decimal(v) for v in values]
    if not decimals:
        return ZERO

    min_exponent = min(d.as_tuple().exponent for d in decimals)
    total = 0
    for d in decimals:
        sign, digits, exponent = d.as_tuple()
        coefficient = 0
        for digit in digits:
            coefficient = coefficient * 10 + digit
        if sign:
            coefficient = -coefficient
        total += coefficient * (10 ** (exponent - min_exponent))

    digits = tuple(int(ch) for ch in str(abs(total)))
    sign = 1 if total < 0 else 0
    return Decimal((sign, digits, min_exponent))
