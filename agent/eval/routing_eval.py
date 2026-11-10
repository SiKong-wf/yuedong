"""路由准确率评测：30 条标注问题，规则优先、未命中才调 LLM。

输出：
- eval/routing_result.json 明细
- 控制台汇总：总体准确率、规则/LLM 分流、按类别准确率
不读写数据库；LLM 仅用于规则未命中的兜底路由。
"""

import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.routing import route_query

CASES = [
    ("我今天多少积分", "data"),
    ("我的当前排名", "data"),
    ("我的运动记录", "data"),
    ("查询排行榜", "data"),
    ("推荐一些运动商品", "data"),
    ("我的优惠券", "data"),
    ("我的订单", "data"),
    ("今天签到得了多少积分", "data"),
    ("膝盖疼还能跑步吗", "safety"),
    ("我受伤了怎么运动", "safety"),
    ("腰疼做深蹲可以吗", "safety"),
    ("脚踝扭伤有风险吗", "safety"),
    ("心脏病能高强度训练吗", "safety"),
    ("跑步膝有什么禁忌", "safety"),
    ("这个动作安全吗", "safety"),
    ("给我安排一周训练", "training"),
    ("这周怎么练", "training"),
    ("我想提高10公里成绩，怎么安排强度", "training"),
    ("每周三次训练计划", "training"),
    ("帮我制定训练动作和组数", "training"),
    ("训练强度怎么安排", "training"),
    ("我想练马拉松，怎么计划", "training"),
    ("跑步有什么好处", "general"),
    ("运动后怎么补水", "general"),
    ("睡眠对恢复重要吗", "general"),
    ("你好", "general"),
    ("悦动怎么签到", "general"),
    ("什么是最大心率", "general"),
    ("拉伸有必要吗", "general"),
    ("今天心情不好", "general"),
]


async def main() -> None:
    rows = []
    for question, expected in CASES:
        decision = await route_query(question)
        rows.append({
            "question": question,
            "expected": expected,
            "actual": decision.route,
            "source": decision.source,
            "reason": decision.reason,
            "passed": decision.route == expected,
        })
        print(
            "PASS" if rows[-1]["passed"] else "FAIL",
            f"[{decision.source}]", question,
            "expected=", expected, "actual=", decision.route,
        )

    path = Path(__file__).with_name("routing_result.json")
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    total = len(rows)
    passed = sum(item["passed"] for item in rows)
    by_category = {}
    for expected in {"data", "safety", "training", "general"}:
        subset = [item for item in rows if item["expected"] == expected]
        by_category[expected] = {
            "passed": sum(item["passed"] for item in subset),
            "total": len(subset),
        }
    sources = Counter(item["source"] for item in rows)
    print("\nSUMMARY")
    print(f"overall {passed}/{total} = {passed / total:.1%}")
    for category, stat in by_category.items():
        print(f"{category}: {stat['passed']}/{stat['total']}")
    print("sources:", dict(sources))
    print("detail:", path)


if __name__ == "__main__":
    asyncio.run(main())
