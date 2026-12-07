"""深圳版专项测试。

`test_cases.py` 是**对话行为**的回归（104 条）；本文件只锁与「城市」相关的四件事：

1. **文案里不该再出现别的城市**（除了地名识别表 —— 广州是「省内非本市」，
   必须能认，见下面第 5 条）；
2. **省内非本市户籍口径**：本市累计缴满 5 年 + 最后参保地在本市（两条都要）；
3. **户籍分类不写死字符串**：走 `city.local_code()`，换城市只改一处；
4. **保存配置不污染**：落盘后仍是深圳口径。

运行：python -m ldcs.test_city
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["LLM_MODE"] = "mock"

from ldcs import city as citymod
from ldcs import config
from ldcs.config import DEFAULT_CONFIG
from ldcs.state import classify_branch

_results = []


def check(name: str, ok: bool, detail: str = ""):
    _results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" —— {detail}" if detail else ""))


def main():
    sz = citymod.apply(DEFAULT_CONFIG)
    sz_all = str(sz)

    # ---- 1. 文案口径 ------------------------------------------------------
    check("本地城市是深圳", citymod.name() == "深圳", citymod.name())
    check("本市 code 是 shenzhen", citymod.local_code() == "shenzhen", citymod.local_code())
    check("全篇文案不含「广州」", "广州" not in sz_all,
          f"残留 {sz_all.count('广州')} 处")
    check("客服昵称是「深保」且无「穗保」",
          "深保" in sz_all and "穗保" not in sz_all)

    # ---- 2. 分支二口径 ----------------------------------------------------
    b2 = sz["hints"]["conclusion_gd_other"]
    check("分支二要求「在本市累计满 5 年」", "5 年" in b2 and "深圳" in b2, b2[:50])
    check("分支二还要求「最后参保地在本市」", "最后参保地" in b2)
    check("分支二必含事实含「5年」",
          "5年" in sz["required_facts"]["conclusion_gd_other"],
          str(sz["required_facts"]["conclusion_gd_other"]))

    # ---- 3. 户籍分类走 local_code()，不写死 -------------------------------
    b_local = classify_branch("guangdong", "shenzhen")[0]
    b_same_prov_other = classify_branch("guangdong", "guangzhou")[0]
    b_outside = classify_branch("hunan", None)[0]
    check("深圳户籍 → 本市分支", b_local == "gz", str(b_local))
    check("广州户籍 → 省内其他市分支（广州必须仍能识别）",
          b_same_prov_other == "gd_other", str(b_same_prov_other))
    check("省外户籍 → 省外分支", b_outside == "other_prov", str(b_outside))

    # 地名表：剥离的是「广州作为默认城市」，不是「广州这个地名」
    pair = citymod.name_to_code("广州")
    check("地名表仍认得广州", pair == {"province": "guangdong", "city": "guangzhou"}, str(pair))
    check("地名表认得深圳", citymod.name_to_code("深圳")["city"] == "shenzhen")

    # ---- 4. 保存不污染 ----------------------------------------------------
    stripped = citymod.strip(sz, template=DEFAULT_CONFIG)
    check("保存后仍是深圳口径（不被改写）", "深圳" in str(stripped))
    check("保存后分支二仍含「5 年」", "5 年" in stripped["hints"]["conclusion_gd_other"])

    # ---- 5. 端到端两个真实场景 -------------------------------------------
    from ldcs import graph
    from ldcs.prompts import _action_hint
    from ldcs.state import new_state

    def run(turns):
        st = dict(new_state())
        for t in turns:
            st = graph.run_once(st, t)
        return st

    # 首轮判意图、反问户籍；户籍要在**被问到之后那一轮**才抽，所以每个场景两轮
    st = run(["我想算一下退休金在哪领", "我户籍是广东深圳"])
    hint = _action_hint(st.get("_stream_scaffold") or {}, "conclusion", {})
    check("端到端·深圳户籍 → 本市分支并讲「最后参保地」",
          st.get("branch") == "gz" and "最后参保地" in hint,
          f"branch={st.get('branch')}")
    check("端到端·本市分支话术里只提深圳", "深圳" in hint and "广州" not in hint)

    st2 = run(["我想算一下退休金在哪领", "我户籍是广东肇庆"])
    hint2 = _action_hint(st2.get("_stream_scaffold") or {}, "conclusion", {})
    check("端到端·肇庆户籍 → 省内其他市分支",
          st2.get("branch") == "gd_other", f"branch={st2.get('branch')}")
    check("端到端·省内其他市要讲两个条件（5 年 + 最后参保地）",
          ("①" in hint2 or "一是在" in hint2) and "5 年" in hint2
          and "最后参保地" in hint2 and "深圳" in hint2,
          hint2[:60].replace("\n", " "))

    print("=" * 62)
    ok_n = sum(1 for r in _results if r)
    print(f"通过 {ok_n}/{len(_results)}")
    return 0 if ok_n == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
