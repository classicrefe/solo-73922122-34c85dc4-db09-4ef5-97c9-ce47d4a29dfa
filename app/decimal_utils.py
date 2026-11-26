"""Decimal 的 JSON/路由集成。

HTTP JSON 线上仍然是 number 而不是字符串：请求侧保留 JSON 数字词面，响应侧
把 Decimal 渲染成裸数字。核算函数位于无 Web 依赖的 :mod:`app.decimal_math`。
"""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.requests import Request

from .decimal_math import ZERO, decimal_text, exact_sum, to_decimal

__all__ = [
    "ZERO",
    "DecimalJSONResponse",
    "DecimalJSONRoute",
    "decimal_text",
    "exact_sum",
    "to_decimal",
]


class DecimalJSONEncoder(json.JSONEncoder):
    """把 Decimal 暂存为带标记字符串，渲染前替换成裸 JSON 数字。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.decimal_tokens: dict[str, str] = {}

    def default(self, obj: Any) -> Any:
        if isinstance(obj, Decimal):
            token = f"__decimal_number_{uuid.uuid4().hex}__"
            self.decimal_tokens[token] = decimal_text(obj)
            return token
        # 允许直接把 Pydantic 模型/嵌套模型传给响应类。
        if hasattr(obj, "model_dump"):
            return obj.model_dump(mode="python")
        return super().default(obj)


class DecimalJSONResponse(JSONResponse):
    """JSON 响应：Decimal 以 JSON number 形式输出，而不是字符串。"""

    def render(self, content: Any) -> bytes:
        encoder = DecimalJSONEncoder(
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
        )
        body = encoder.encode(content)
        for token, literal in encoder.decimal_tokens.items():
            body = body.replace(json.dumps(token), literal)
        return body.encode("utf-8")


class DecimalJSONRoute(APIRoute):
    """在 FastAPI/Pydantic 之前按十进制词面解析 JSON 浮点数字。

    标准 ``json.loads`` 会先把 ``0.2500000005`` 变成二进制 float，再交给
    Pydantic 时已经无法恢复“录入的十进制值”。这里利用 Starlette 缓存的
    ``_json``，预先用 ``parse_float=Decimal`` 解析请求体。
    """

    def get_route_handler(self):  # type: ignore[override]
        original_handler = super().get_route_handler()

        async def handler(request: Request):
            content_type = request.headers.get("content-type", "").lower()
            if (
                request.method in {"POST", "PUT", "PATCH"}
                and "application/json" in content_type
            ):
                raw = await request.body()
                if raw:
                    try:
                        request._json = json.loads(raw, parse_float=Decimal)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        # 留给 FastAPI 的标准请求校验错误处理。
                        pass
            return await original_handler(request)

        return handler
