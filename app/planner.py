"""排计划核心逻辑（纯函数，便于单测）。

规则：
- 必开场全部排入计划；
- 在“已用量 + 必开场预计用量”基础上，精确选出不超各件展品剩余额度的
  最多可选场次（多维背包，场次 <= 18，分支限界求解）；
- 同数量时按场次顺序优先保留排前的场次；
- 所有额度/用量均按 Decimal 十进制值比较，刚好用尽额度（相等）也算可行。
"""
from __future__ import annotations

from decimal import Decimal

from .decimal_math import ZERO, exact_sum, to_decimal

# 保留名称以兼容已有导入；精确比较不再需要误差容差。
EPS = Decimal("0")


def select_optional_sessions(
    optional: list[dict],
    base: dict[str, Decimal | int | float | str],
    quotas: dict[str, Decimal | int | float | str],
) -> list[str]:
    """从 optional（含 code/seq/estimates）中选出可开灯的最多场次编码。

    base: 各展品已被占用的量（已用量 + 必开场预计用量）。
    返回选中场次的 code 列表（按 seq 升序）。
    """
    exhibits = list(quotas)
    decimal_quotas = {e: to_decimal(quotas[e]) for e in exhibits}
    decimal_base = {e: to_decimal(base.get(e, ZERO)) for e in exhibits}
    caps = [decimal_quotas[e] - decimal_base.get(e, ZERO) for e in exhibits]
    if any(c < ZERO for c in caps):
        # 必开场已超额（调用方负责撤计划），可选场一个也排不进
        return []

    items = sorted(optional, key=lambda s: s["seq"])
    vecs = [
        [to_decimal(s["estimates"].get(e, ZERO)) for e in exhibits]
        for s in items
    ]
    n = len(items)

    best: list[int] = []
    chosen: list[int] = []
    used = [ZERO] * len(exhibits)

    def better(candidate: list[int]) -> bool:
        if len(candidate) != len(best):
            return len(candidate) > len(best)
        # 数量相同时，选中索引元组字典序更小 = 首个分歧处优先选顺序靠前的场。
        return tuple(candidate) < tuple(best)

    def dfs(i: int) -> None:
        nonlocal best
        max_possible = len(chosen) + (n - i)
        # 即使把剩余场次全选也无法追平当前最优：无需继续。
        # 若只能追平，则仍展开，以便显式核对顺序优先级。
        if max_possible < len(best):
            return
        if i == n:
            if better(chosen):
                best = chosen.copy()
            return

        # 先走“选入”分支：同数量时自然偏向顺序靠前的场次。
        fits = True
        for k, amount in enumerate(vecs[i]):
            if exact_sum([used[k], amount]) > caps[k]:
                fits = False
                break
        if fits:
            for k, amount in enumerate(vecs[i]):
                used[k] = exact_sum([used[k], amount])
            chosen.append(i)
            dfs(i + 1)
            chosen.pop()
            for k, amount in enumerate(vecs[i]):
                used[k] = exact_sum([used[k], -amount])

        dfs(i + 1)

    dfs(0)
    return [items[i]["code"] for i in best]
