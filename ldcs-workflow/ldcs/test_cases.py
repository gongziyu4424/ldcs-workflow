"""v4 验收用例（mock 模式离线跑通）。

校验方式：
- 每轮 state.reply 是 server 调模型生成的最终回复；
- mock 模式下模型返回 scaffold.fallback_text（程序骨架），因此下面 must_contain
  改成"按业务必含事实"做断言；事实缺失即 FAIL。

⚠️ 这一套是**深圳模板口径**的回归用例：输入语句里写死了「深圳户籍 / 广东省非深圳」，
锁定城市跑才稳定。城市可切换后（见 ldcs/city.py），这里强制锁深圳；
深圳口径的差异用 `ldcs/test_city.py` 单独测，不要把这套改成参数化 ——
那会让 90 条用例同时依赖两个变量，出问题分不清是规则错还是城市没切对。

运行：python -m ldcs.test_cases
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["LLM_MODE"] = "mock"  # 验收用例必须锁 mock
# 锁深圳：线上配置切到深圳后，这套用例仍要能作为「深圳口径」的回归基线
os.environ.setdefault("LDCS_CITY", "shenzhen")

from ldcs import graph
from ldcs import flow
from ldcs import llm as llm_mod
from ldcs.llm import reset_llm
from ldcs.state import new_state
from ldcs.unemp_calc import calc_unemp_benefit, paid_months_from_text

# 「从16年到现在」的期望值 —— 用**生产同一个函数**算，避免测试随系统年份漂移。
# 规则本身锁在 test_unemp.RANGE_TEXT_CASES（基准年固定 2026 → 108 个月 / 9 年）。
_PM_FROM16 = paid_months_from_text("从16年到现在没断过")
_B_FROM16 = calc_unemp_benefit(_PM_FROM16)


CASES = [
    # (用例号, 描述, 输入序列, 必含事实, 必不含, 期望最终 stage)
    (1,  "深圳户籍",                ["我想领深圳退休金", "深圳"],
     ["深圳户籍", "最后参保地"], [], "done"),
    (2,  "广东省非深圳户籍",         ["我想领深圳退休金", "广东肇庆"],
     ["广东省内", "5年", "最后参保地"], [], "done"),
    (3,  "非广东·男符合(23岁,参保12年)", ["我想领深圳退休金", "江西九江", "男，23岁参保，参保12年"],
     ["首次参保年龄", "10年", "深圳", "最后参保地"], [], "done"),
    (4,  "非广东·女符合边界(39岁)",   ["我想领深圳退休金", "江西", "女，39岁参保，参保12年"],
     ["首次参保年龄", "10年", "深圳", "最后参保地"], [], "done"),
    (5,  "非广东·男不符合(53岁)",     ["我想领深圳退休金", "湖南", "男，53岁参保，参保20年"],
     ["53", "年龄门槛", "深圳"], [], "done"),
    (6,  "非广东·女超龄边界(40岁)",   ["我想领深圳退休金", "广西", "女，40岁参保，参保15年"],
     ["40", "年龄门槛", "深圳"], [], "done"),
    (7,  "反1答非所问后补答",         ["我想领深圳退休金", "随便", "深圳"],
     ["深圳户籍", "最后参保地"], [], "done"),
    (8,  "连续闲聊（真答非所问）→兜底",
     ["我想领深圳退休金", "今天天气怎么样", "你吃饭了吗", "给我讲个笑话"],
     ["社保经办窗口"], [], "done"),
    (9,  "把当前年龄当参保年龄",       ["我想领深圳退休金", "江西", "男，今年45", "男，20岁参保，参保10年"],
     ["首次参保年龄", "10年", "深圳", "最后参保地"], [], "done"),
    (12, "省内年限不足→不符合",       ["我想领深圳退休金", "江西九江", "男，23岁参保，只参保了3年"],
     ["10年", "不符合"], [], "done"),
    (13, "不记得参保→引导粤省事",     ["我想领深圳退休金", "江西九江", "男，不记得什么时候参保了"],
     ["粤省事"], [], "await_gender_age"),
    (14, "粤省事查到后直接出结论",     ["我想领深圳退休金", "江西九江", "男，不记得什么时候参保了",
                                        "查到了，2020年第一次参保，我是1995年出生的"],
     ["首次参保年龄", "10年", "深圳", "最后参保地"], ["社保经办窗口"], "done"),
    (15, "一次给齐不问参保年数",       ["我想领深圳退休金", "湖南", "男，1995年出生，2015年第一次参保"],
     ["首次参保年龄", "10年", "深圳", "最后参保地"], ["参保了多少年", "社保经办窗口"], "done"),
    (16, "两位数年份跨轮补齐",         ["我想领深圳退休金", "江西九江", "男，不记得什么时候参保了",
                                        "查到了，是15年的时候", "我是95年的"],
     ["首次参保年龄", "10年", "深圳", "最后参保地"], ["社保经办窗口"], "done"),
    (10, "与业务无关",                ["医保怎么报"],
     ["养老待遇领取地"], [], "done"),
    (11, "done后追问不重发结论",       ["我想领深圳退休金", "广东肇庆", "需要什么材料"],
     [], ["满5年", "广东省内非深圳"], "done"),
    # ---- 退休时间测算支线 ----
    # ⚠️ 2026-12-07 公子宇改口径：结论只说法定退休年龄，**不报哪年哪月退休**。
    # 所以「2025年4月」这类断言搬到 check_retire_conclusion() 里直接验
    # state.retire_result —— 计算正确性不能跟着话术一起丢掉。
    (17, "退休时间·男职工(1965-03→2025-04)", ["我什么时候能退休", "男，1965年3月出生"],
     ["法定退休年龄", "最低缴费年限", "核定"], ["社保经办窗口"], "done"),
    (18, "退休时间·女工人封顶55(1985-01)", ["我什么时候退休", "女工人，1985年1月出生"],
     ["法定退休年龄", "最低缴费年限", "核定"], ["社保经办窗口"], "done"),
    (19, "退休时间·女性未分干部工人→追问", ["我什么时候退休", "女，1980年5月出生"],
     [], [], "await_retire"),
    (20, "退休时间·只给年份→补问月份", ["我什么时候退休", "男，1965年"],
     [], [], "await_retire"),
    (21, "退休时间·女干部封顶58(1981-09)", ["我什么时候退休", "女干部，1981年9月出生"],
     ["法定退休年龄", "最低缴费年限", "核定"], ["社保经办窗口"], "done"),
    (22, "退休时间·2025前到龄不延迟", ["我什么时候退休", "男，1963年6月出生"],
     ["法定退休年龄", "最低缴费年限", "核定"], ["社保经办窗口"], "done"),
    (23, "领取地结论后追问退休时间", ["我想领深圳退休金", "江西九江", "男，1995年出生，2015年第一次参保",
                                        "好的，我想问下大概什么时间能退休"],
     # 出生年份已在领取地支线给过 → 这里只该问「出生月份」，不该再让用户重复说
     # 同时禁止把已知信息罗列成「字段名：值」的清单（那是最僵硬的对账口气）
     ["出生月份"], ["出生年份：", "首次参保年份：", "性别："], "await_retire"),
    # ---- 查询指引（引导粤省事自查）----
    # 只许说「可登录粤省事查询或办理、具体路径短信发您」，**不许报具体菜单**
    # （报了「社保费查询 / 个人参保证明」用户就会去搜错入口 —— 电话里不该念菜单）
    (24, "结论后问怎么查缴费记录→引导粤省事",
     ["我想领深圳退休金", "江西九江", "男，1995年出生，2015年第一次参保",
      "我要怎么才能知道自己缴费满没满呢"],
     ["粤省事"], ["社保经办窗口", "参保证明", "社保费查询"], "done"),
    (25, "首轮问怎么查参保记录→引导粤省事",
     ["我怎么查自己的参保缴费记录"],
     ["粤省事"], ["社保经办窗口", "参保证明", "社保费查询"], "done"),
    (26, "「不记得/不清楚」不算答非所问（不兜底）",
     ["我想领深圳退休金", "江西九江", "男，不记得什么时候参保了", "不清楚", "想不起来了"],
     ["粤省事"], ["社保经办窗口"], "await_gender_age"),
    (27, "「不记得了」不计入反问2重试配额（须为 0，可返回原状态）",
     ["我想领深圳退休金", "湖北", "不记得了，能在哪里查吗", "不清楚", "想不起来了"],
     ["粤省事"], ["社保经办窗口"], "await_gender_age",
     {"attempt_gender_age": 0}),
    (28, "真答非所问才消耗配额（问天气→1/2）",
     ["我想领深圳退休金", "湖北", "今天天气怎么样"],
     [], [], "await_gender_age",
     {"attempt_gender_age": 1}),
    (29, "已出结论后用户改口纠正户籍→重判为深圳",
     ["我想领深圳退休金", "湖北", "男，23岁首次参保",
      "不好意思我说错了，我户口其实在深圳"],
     ["深圳"], [], "done"),
    (30, "用户改口纠正人员类别→按新类别重算退休时间",
     ["我什么时候退休", "女，1985年1月出生", "我说错了，其实我是女干部"],
     ["法定退休年龄"], [], "done"),
    (31, "「16年参保·那时25岁」→ 反推出生年份，退休支线不再问年份",
     ["我想领深圳退休金", "湖北", "男，16年参保的，那时候25岁",
      "我要算退休时间", "3月"],
     ["1991"], [], "done",
     {"birth_year": 1991}),
    (32, "首轮只说「女生」→ 属于本业务信息，不能回「不在测算范围」",
     ["女生"], [], ["不在", "测算范围"], "await_huji",
     {"gender": "female"}),
    (33, "已知参保年份+年龄时，回复不得罗列成字段名清单",
     ["我想领深圳退休金", "湖北", "16年参保的，那时候25岁"],
     [], ["出生年份：", "首次参保年份：", "首次参保年龄：", "年龄："],
     "await_gender_age"),
    (34, "答不上参保时间：不许声称「记下了」没收到过的信息，且性别仍要继续问",
     ["我想领深圳退休金", "湖北的", "我不记得了"],
     ["粤省事", "男性还是女性"],
     ["我记下了", "已记下", "已记录", "性别："],
     "await_gender_age",
     {"gender": None}),
    (35, "改口户籍后答不上参保时间：同上，不得瞎记",
     ["我想领深圳退休金", "湖北的", "说错了，是河北", "我不记得了"],
     ["粤省事", "男性还是女性"],
     ["我记下了", "已记下", "已记录"],
     "await_gender_age",
     {"gender": None, "province": "hebei"}),
    (36, "报出参保信息后只问缺项：不得复述用户刚说的原话",
     ["我想领深圳退休金", "湖北", "不记得什么时候参保了",
      "查到了，是16年参保的，那时候应该25岁"],
     ["男性还是女性"],
     ["2016 年首次参保、当时 25 岁。还需要", "还需要您告诉我", "16年首次参保、当时"],
     "await_gender_age",
     {"gender": None, "first_ins_age": 25, "birth_year": 1991}),
    # ---- 失业保险金测算支线 ----
    # 规则：12-48 个月每满 12 个月 = 1 个月；≥48 个月每满 6 个月 = 1 个月；封顶 24
    (37, "失业金·首轮带缴费时长直接出结论(3年→3个月)",
     ["我缴了3年失业保险，单位裁员，失业登记也办了，失业金能领多少"],
     ["失业保险金", "3个月", "7290"], ["社保经办窗口"], "done"),
    (38, "失业金·先追问时长再出结论(2年→2个月)",
     ["失业金能领多少", "缴了2年", "单位裁员"],
     ["失业保险金", "2个月", "4860"], ["社保经办窗口"], "done"),
    (39, "失业金·缴费不足12个月→不具领取资格",
     ["我缴了8个月失业保险，单位裁员，失业登记也办了，能领失业金吗"],
     ["失业保险金"], [], "done",
     {"unemp_paid_months": 8, "unemp_reason": "laid_off", "unemp_registered": True}),
    (40, "失业金·4年整（48个月→4个月）",
     ["失业金怎么算，我缴了4年，单位裁员，失业登记也办了"],
     ["失业保险金", "4个月", "9720"], ["社保经办窗口"], "done"),
    (41, "失业金·4年1个月：超出不足6个月不计（→4个月）",
     ["我缴了4年1个月失业保险，失业金能领多少，单位裁员，失业登记也办了"],
     ["失业保险金", "4个月", "9720"], ["社保经办窗口"], "done"),
    (42, "失业金·5年1个月：4年部分4 + 超出13个月→2（6个月）",
     ["失业金怎么算，我缴了5年1个月，单位裁员，失业登记也办了"],
     ["失业保险金", "6个月", "14580"], ["社保经办窗口"], "done"),
    (43, "失业金·缴了25年→封顶24个月",
     ["失业了，我缴了25年保险，单位裁员，失业登记也办了，失业金能领多少"],
     ["失业保险金", "24个月", "58320"], ["社保经办窗口"], "done"),
    # ---- 「答不上来 / 反问怎么办」→ 统一引导「粤省事」查询或办理 + 稍候短信（各支线）----
    (44, "失业金·答不上缴费时长→引导粤省事查询或办理+短信（点名「失业保险金」）",
     ["失业金能领多少", "不记得了"],
     ["失业保险金", "粤省事", "短信"], ["参保证明", "这项业务"], "await_unemp"),
    (45, "失业金·结论后问「怎么申请」→引导粤省事办理+短信（不报具体菜单）",
     ["我缴了5年失业保险，单位裁员，失业登记也办了，失业金能领多少", "那我要怎么申请呢"],
     ["粤省事", "短信"], ["社保经办窗口", "参保证明", "社保费查询"], "done"),
    (46, "退休·答不上出生月份→引导粤省事+短信，不机械重问同一句",
     ["我什么时候能退休", "男，1965年出生", "不记得几月了"],
     ["粤省事", "短信"], [], "await_retire"),
    (47, "首轮问「怎么办退休」→引导粤省事查询或办理",
     ["我要怎么办理退休"],
     ["粤省事", "短信"], ["12333", "参保证明"], "done"),
    (48, "户籍·答不上户籍地→引导粤省事查询或办理",
     ["我想领深圳退休金", "不知道"],
     ["粤省事", "短信"], ["参保证明"], "await_huji"),
    (49, "失业金·追问时反问「上哪查」→引导粤省事+短信",
     ["失业金能领多少", "这个上哪查啊"],
     ["粤省事", "短信"], ["参保证明"], "await_unemp"),
    # ---- 业务诉求优先于办理指引：带「怎么操作」但有新诉求，必须进流程算，不能甩粤省事 ----
    (50, "首轮「想领深圳退休金怎么操作」→进领取地流程(不可误判 query)",
     ["想领深圳退休金怎么操作"],
     ["户籍"], ["粤省事"], "await_huji"),
    (51, "首轮「失业金怎么申请」→进失业金流程先算(不可误判 query)",
     ["失业金怎么申请"],
     [], ["粤省事"], "await_unemp"),
    # ---- 改口纠正：说错了要能返回上一步、参数跟着改、结论跟着重算 ----
    # （用户实测：报了「29 岁」后改口「是 2016 年参保的，那时 25 岁」，
    #   面板与结论里不该再挂着 29 岁）
    (52, "领取地·改口参保年份+年龄→重算并用新值出结论",
     ["想领深圳退休金", "江西九江", "男，29岁", "我说错了，是2016年参保的，那时候25岁"],
     ["25岁"], ["29岁"], "done",
     {"first_ins_age": 25, "birth_year": 1991, "first_insured_year": 2016}),
    # 「我第一次参保是 2010 年」说的是**参保年份**：不许把出生年份改成 2010，
    # 也不许把用户甩进他根本没提过的退休支线
    (53, "领取地·改口参保年份→出生年份不变、参保年龄重算",
     ["想领深圳退休金", "江西九江", "男，1991年出生", "说错了，我第一次参保是2010年"],
     ["19岁"], ["1 5 岁"], "done",
     {"birth_year": 1991, "first_insured_year": 2010, "first_ins_age": 19}),
    (54, "领取地·改口参保年份→推算来的出生年份跟着重算",
     ["想领深圳退休金", "江西九江", "男，2016年参保，那时候25岁", "不对，我记错了，是2012年参保的"],
     [], ["29岁"], "done",
     {"birth_year": 1987, "first_insured_year": 2012, "first_ins_age": 25}),
    (55, "失业金·改口缴费时长→重算出可领月数",
     ["失业金能领多少", "缴了3年，单位裁员，失业登记也办了", "不对，是缴了5年"],
     ["6个月"], [], "done",
     {"unemp_paid_months": 60}),
    (56, "退休·改口出生年份→按新年份重算退休时间",
     ["我什么时候能退休", "男，1965年3月", "我说错了，我是1966年出生的"],
     ["法定退休年龄"], [], "done",
     {"retire_birth_year": 1966}),
    # ---- 失业金「能不能领」资格判定 ----
    # 三项可判条件里 ①②由程序判（缴费满 1 年 / 非本人意愿失业），③ 已办失业登记。
    # ⚠️ ①② 不符合 = 真不符合；③ 没办 = **可补救手续**（说「符合，办完登记就能申请」，
    #    并把能领多少算给他）—— 见 case 57 / 58。
    # ④「材料齐全真实」由经办环节核验 —— **不追问**，会话里没提过的项才问。
    (57, "失业金·离职原因是主动辞职→不符合条件②（真不符合）",
     ["失业金能领多少", "缴了3年", "我自己主动辞职的"],
     ["失业保险金", "不符合"], ["只差办理失业登记", "办理失业登记"], "done",
     {"unemp_reason": "voluntary"}),
    # 2026-12-03：登记不再追问 —— 「没办登记」不再是用户要说的一句话，
    # 而是结论里统一提示「符合条件，办了失业登记就能申领」。
    (58, "失业金·不论是否问过登记→结论都提示「办失业登记就能申领」（不许说「不符合」）",
     ["失业金能领多少", "缴了3年", "单位裁员"],
     ["失业保险金", "失业登记", "3个月", "7290", "粤省事", "短信"],
     ["不符合", "社保经办窗口", "参保证明"], "done",
     {"unemp_reason": "laid_off", "unemp_registered": None}),
    (59, "失业金·单位欠薪被迫辞职→属非本人意愿，符合（3年→3个月）",
     ["失业金能领多少", "缴了3年", "公司拖欠工资我被迫辞职的"],
     ["失业保险金", "3个月", "7290"], [], "done",
     {"unemp_reason": "employer_fault"}),
    (60, "失业金·一次说齐三项→直接出结论（不逐项反问）",
     ["我缴了5年失业保险，单位裁员，失业登记也办了，失业金能领多少"],
     ["失业保险金", "6个月", "14580"], [], "done",
     {"unemp_registered": True, "unemp_reason": "laid_off"}),
    (61, "失业金·追问途中问「怎么申请」→引导粤省事、不耗重试配额",
     ["失业金能领多少", "那我要怎么申请呢"],
     ["粤省事", "短信"], [], "await_unemp"),
    (62, "失业金·会话里没提过离职原因→只补问这一项（不重问缴费时长）",
     ["失业金能领多少", "缴了3年", "单位裁员"],
     [], ["缴了多久", "缴纳失业保险多久"], "done",
     {"unemp_paid_months": 36, "unemp_reason": "laid_off"}),
    # 真机 bug（公子宇 2026-09-14 截图）：用户已经说过「被工厂裁了」，
    # 旧实现「只抄原话 + 正则硬匹配」认不出夹字的「被工厂裁」，于是又问一遍离职原因。
    # 这里锁死：说过就不再问，且必须认成 laid_off。
    # 2026-12-03 起不再追问失业登记 → 两个槽位齐了就直接出结论。
    (63, "失业金·说过「被工厂裁了」→认成单位裁员，不再重复问离职原因",
     ["失业金能领多少", "被工厂裁了", "从16年到现在没断过"],
     [], ["怎么离职", "离职的", "合同到期", "缴费16年"], "done",
     {"unemp_reason": "laid_off", "unemp_paid_months": _PM_FROM16}),
    # 真机 bug（公子宇 2026-09-14 截图）：「从16年到现在」里的「16年」是**年份**，
    # 旧兜底正则把它当成了 16 年时长（192 个月）→ 结论说「缴费 16年」。
    # 锁死：必须按起止式折算，结论里出现的是折算后的年数。
    # 2026-12-03 起不再追问失业登记 → 第三人称就出结论，不再有「还没办失业登记」那一轮。
    (64, "失业金·「从16年到现在」按起止式折算（不是 16 年）",
     ["我想问下失业金怎么算", "被工厂裁了", "从16年到现在"],
     [f"{_PM_FROM16 // 12}年", _B_FROM16["months_cn"], _B_FROM16["total_cn"],
      "失业登记", "粤省事"],
     ["缴费16年", "16年，"], "done",
     {"unemp_paid_months": _PM_FROM16, "unemp_reason": "laid_off"}),
    # 真机 bug（公子宇 2026-12-03 截图）：先答「交了三年多」=36 个月，
    # 下一轮回答**离职原因**时说「公司欠了我三个月工资」，
    # ① 这 3 个月被当成缴费时长覆盖上去 → 结论变成「缴费 3 个月、未满一年」；
    # ② 「是我提的离职」旧词表一条都不命中 → reason=None，离职原因被重复问。
    # 锁死：月数保持 36 年（3年）、reason 认成 voluntary、结论说「本人主动辞职」。
    # 另：资格本身不符合时，结论里**不许**再劝他去办失业登记（办了也领不到）。
    # 口径（公子宇 2026-12-03 拍板）：只要单位欠薪、本人因此离职，
    # **一律算单位原因（可领）**，按《劳动合同法》第 38 条。
    # 所以这句「是我提的离职，但公司欠了我三个月工资」判 employer_fault、符合条件；
    # 同时这句里的「三个月」是**欠薪月数**，绝不许覆盖已经答过的缴费时长 36 个月。
    (65, "失业金·欠薪被迫离职算单位原因；且「欠三个月工资」不覆盖缴费时长",
     ["失业金能领多少", "交了三年多，一直没断过",
      "算起来是我提的离职，但公司欠了我三个月工资，一直不给"],
     ["符合领取失业保险金条件", "3年"],
     ["缴费 3个月", "缴费3个月", "未满1年", "累计缴费不足"], "done",
     {"unemp_paid_months": 36, "unemp_reason": "employer_fault"}),
    # 同一口径的对照面：**没有欠薪**的本人主动辞职，仍然不符合 —— 别把口径放宽成「凡是提过离职都给」
    (67, "失业金·没欠薪的本人主动辞职仍不符合（口径边界）",
     ["失业金能领多少", "交了三年多，一直没断过",
      "我提的离职，公司没欠我工资，是自己不想干了"],
     ["本人主动辞职", "不符合"],
     ["符合领取失业保险金条件"], "done",
     {"unemp_paid_months": 36, "unemp_reason": "voluntary"}),
    # 2026-12-03：失业登记不再当槽位追问（只是一道可补救的手续），
    # 改成结论里一次性告知「需要办失业登记，办了就能申领」。
    (66, "失业金·不再追问失业登记→两轮出结论，结论里提示要办登记",
     ["失业金能领多少", "缴了5年", "单位裁员"],
     ["失业保险金", "失业登记", "粤省事"],
     ["办理失业登记了吗", "登记了没"], "done",
     {"unemp_paid_months": 60, "unemp_reason": "laid_off", "unemp_registered": None}),

    # ---- 灵活就业人员（2026-12-07）：按女干部规则、**不区分男女** ----
    # 1988-06 的三条对照：灵活就业 58 / 单位管理技术 58 / 一线操作 55；
    # 和男职工 63 必须分开（差 5 年，用户看不出来是错的）
    (68, "退休·灵活就业（未说性别）→ 按女干部规则 58周岁",
     ["我想查询一下退休的时间", "1988年6月出生的，我自己在交社保"],
     ["法定退休年龄", "58周岁", "核定"], ["男职工", "63周岁"], "done",
     {"retire_category": "flexible"}),
    (69, "退休·女性答「自己在交社保」→ 灵活就业 58周岁",
     ["我想查询一下退休的时间", "1988年6月出生的，女性", "我自己在交社保"],
     ["法定退休年龄", "58周岁", "核定"], ["女干部", "女工人"], "done",
     {"retire_category": "flexible"}),
    (70, "退休·女性答「单位做管理技术」→ 原55岁女职工 58周岁",
     ["我想查询一下退休的时间", "1988年6月出生的，女性", "在单位做管理、技术这类工作"],
     ["法定退休年龄", "58周岁", "核定"], [], "done",
     {"retire_category": "female_cadre"}),
    (71, "退休·女性答「一线操作的活儿」→ 原50岁女职工 55周岁",
     ["我想查询一下退休的时间", "1988年6月出生的，女性", "一线操作的活儿"],
     ["法定退休年龄", "55周岁", "核定"], [], "done",
     {"retire_category": "female_worker"}),
    # 回归：先说「男」→ 类别自动男职工，之后补「灵活就业」必须改判成 58
    # （不改判就是按男职工算 63，差 5 年）
    (72, "退休·先说男→后补灵活就业，必须改判（不能按男职工 63）",
     ["我想查询一下退休的时间", "我是男的", "我是灵活就业", "1988年2月出生"],
     ["法定退休年龄", "58周岁", "核定"], ["男职工", "63周岁"], "done",
     {"retire_category": "flexible"}),
    # 反向：有单位、有劳动关系的不算灵活就业（不能只看干什么活）
    (73, "退休·在快递公司上班=单位职工，不是灵活就业",
     ["我想查询一下退休的时间", "我在快递公司上班，1988年2月出生，男的"],
     ["法定退休年龄", "63周岁"], ["灵活就业"], "done",
     {"retire_category": "male"}),
]

# 必含事实容差用例：(required_facts, 候选回复, 期望是否通过)
FACT_TOLERANCE_CASES = [
    (["首次参保年龄"], "您25岁首次参保，是女性", True),
    (["首次参保年龄"], "首次参保时25岁，符合门槛", True),
    (["首次参保年龄"], "25岁那年第一次参保", True),
    (["首次参保年龄"], "您首次参保年龄是25岁", True),
    (["首次参保年龄"], "您2016年首次参保", False),      # 只有年份、没年龄 → 不该通过
    (["性别"], "请问您是男性还是女性？", True),           # 自然问法不能判失败
    (["性别"], "请问您的性别是？", True),
    # 金额千分位：模型写「14,580 元」不能判成「事实缺失」（否则兜底段被追加 = 话说两遍）
    (["14580"], "按您累计缴费5年，合计一共14,580元。", True),
    (["失业保险金", "14580"], "失业保险金可以领6个月，合计一共14,580元。", True),
]

# 禁语用例：(forbidden_facts, 候选回复, 期望命中的禁语或 None)
VIOLATION_CASES = [
    (["参保证明"], "在社保费查询或个人参保证明就能看到", "参保证明"),
    (["服务→社保"], "微信搜「粤省事」小程序 → 登录 → 服务 → 社保 → 个人参保证明", "服务→社保"),
    (["参保证明"], "这项业务可以登录「粤省事」查询或办理，具体路径稍候短信发给您。", None),
    # 「这项业务」这种笼统说法（公子宇 2026-09-14）：指引必须点名他正在办的具体业务
    (["这项业务", "这个业务"], "这项业务可以登录「粤省事」查询或办理。", "这项业务"),
    (["这项业务", "这个业务"], "失业登记可以登录「粤省事」办理。", None),
    ([], "随便说什么", None),
]


def check_forbidden_gate():
    """禁语闸门：模型若吐出「参保证明」这类具体菜单，整段回复必须被换成兜底稿。

    这是**程序兜底**（不靠提示词自觉）：提示词已经把菜单层级删干净了，
    但模型仍可能自由发挥，所以再加一道闸门，命中就把整段换掉。
    """
    real = llm_mod.get_llm()

    class _Stub:
        def chat(self, messages):
            return ("微信搜「粤省事」小程序，登录后进服务里的社保，"
                    "在社保费查询或个人参保证明就能看到省内各市的参保月数。")

        def stream_chat(self, messages):
            yield self.chat(messages)

    llm_mod._llm = _Stub()
    try:
        sc = {
            "action": "guide_ss",
            "required_facts": ["粤省事"],
            "forbidden_facts": ["参保证明", "社保费查询"],
            "fallback_text": ("失业登记可以登录「粤省事」查询或办理，"
                              "具体查询或办理路径稍候会通过短信发给您。"),
            "facts": None,
        }
        out = llm_mod.generate_reply(sc)
        # 流式同口径：带 forbidden_facts 不走逐字流，整段给（免得先念错再被换掉）
        streamed = "".join(llm_mod.stream_generate_reply(sc))
        ok = (("参保证明" not in out) and ("社保费查询" not in out)
              and ("粤省事" in out) and streamed == out)
    finally:
        llm_mod._llm = real
    print(f"[{'PASS' if ok else 'FAIL'}] 禁语闸门：命中「参保证明/社保费查询」整段换兜底稿")
    return ok


def check_unemp_conclusion_hint():
    """失业金结论是「同一个 action、三套提示词」，必须按资格结果选对那份。

    真机实测踩到过：不合格时若还给模型「三项条件都符合、可以领取」的提示词，
    模型会把不合格也说成「您符合领取失业保险金的条件」，与后文自相矛盾。
    2026-09-14 又拆出第三种：「只差办失业登记」——**不符合**的话一句都不许有。
    """
    from ldcs import prompts

    def _scaffold_of(turns):
        state = dict(new_state())
        for t in turns:
            state = graph.run_once(state, t)
        return state.get("_stream_scaffold") or {}

    # ① 需提示办失业登记：钉 conclusion_unemp_pending；语气必须是「如果没办就去办」，
    #    不许说成「不符合 / 还差一步」（公子宇 2026-12-03：那是提示，不是欠缺）；
    #    引导要带粤省事 + 点名「失业登记」+ 把能领多少说出来
    #    2026-12-03 起登记不再追问 → 两个槽位齐了就自动落这一档
    pend = _scaffold_of(["失业金能领多少", "缴了3年失业保险", "单位裁员"])
    hint_pend = prompts._action_hint(pend, "conclusion_unemp", pend.get("facts"))
    rf_pend = pend.get("required_facts") or []
    ok_pend = (pend.get("action") == "conclusion_unemp"
               and pend.get("hint_key") == "conclusion_unemp_pending"
               and "粤省事" in rf_pend and "失业登记" in rf_pend
               and "不符合" not in hint_pend and "还差" not in hint_pend
               and "如果还没有办理失业登记" in hint_pend
               and (pend.get("facts") or {}).get("months"))
    print(f"[{'PASS' if ok_pend else 'FAIL'}] 失业金·提示办失业登记 → "
          f"hint_key={pend.get('hint_key')!r} required={rf_pend}")

    # ② 真不合格（本人主动辞职）：钉 conclusion_unemp_ineligible，
    #    hint 要说「不满足」，不能出现「只差」「都符合」
    bad = _scaffold_of(["失业金能领多少", "缴了3年失业保险", "我自己主动辞职的"])
    hint_bad = prompts._action_hint(bad, "conclusion_unemp", bad.get("facts"))
    ok_bad = (bad.get("action") == "conclusion_unemp"
              and bad.get("hint_key") == "conclusion_unemp_ineligible"
              and "不满足" in hint_bad and "都符合" not in hint_bad
              and "只差" not in hint_bad)
    print(f"[{'PASS' if ok_bad else 'FAIL'}] 失业金·不合格结论 → "
          f"hint_key={bad.get('hint_key')!r} required={bad.get('required_facts')}")

    # ③ 全符合：不钉 hint_key（走默认 conclusion_unemp，且不带粤省事硬要求）
    good = _scaffold_of(["我缴了5年失业保险，单位裁员，失业登记也办了，失业金能领多少"])
    hint_good = prompts._action_hint(good, "conclusion_unemp", good.get("facts"))
    ok_good = (good.get("action") == "conclusion_unemp" and not good.get("hint_key")
               and "粤省事" not in (good.get("required_facts") or [])
               and "都符合" in hint_good and "不满足" not in hint_good)
    print(f"[{'PASS' if ok_good else 'FAIL'}] 失业金·符合结论 → "
          f"hint_key={good.get('hint_key')!r}（应为空）required={good.get('required_facts')}")
    return ok_pend and ok_bad and ok_good


def check_huji_not_misread_in_insured_context():
    """参保语境里说的「广东省」不能被当成户籍改口（公子宇 2026-09-14 截图 bug）。

    真机实测：用户答「哦，是广东省啊，看错了，是16年」时，抽取器把「广东省」
    当成**户籍纠正**（corrections.province=guangdong，改提示词前最高 6/6），
    户籍被从「湖北」改成「广东」→ 回户籍链分类 → 缺城市 → 又问「您是深圳户籍吗？」。
    用户说的是**参保地**（本工具的参保地本来就是广东），不是户籍。
    """
    from ldcs.flow import _drop_misread_huji

    # ① 参保语境（户籍已收集、正问参保）里的「广东省」→ 丢掉 province/city，其余保留
    st = {"province": "hubei", "stage": "await_gender_age"}
    a = _drop_misread_huji({"province": "guangdong", "first_insured_year": 2016},
                           "哦，是广东省啊，看错了，是16年", st)
    ok_a = a == {"first_insured_year": 2016}
    # ② 明说「户口/户籍/籍贯」要改 → 必须保留（铁律 18：改口必须能返回去）
    b = _drop_misread_huji({"province": "hunan"}, "我说错了，我户口在湖南", st)
    c = _drop_misread_huji({"province": "hunan"}, "不好意思，不是湖北，是湖南", st)
    ok_b = (b == {"province": "hunan"}) and (c == {"province": "hunan"})
    # ③ 正在问户籍（await_huji）时不拦
    d = _drop_misread_huji({"province": "guangdong"}, "广东的",
                           {"province": None, "stage": "await_huji"})
    ok_c = d == {"province": "guangdong"}
    # ④ 桩模型强制制造这个误判 → 走完整轮次，确认户籍没被改、也没再问户籍
    real = llm_mod.get_llm()

    class _Stub:
        def chat(self, messages):
            txt = str((messages or [{}])[-1].get("content", ""))
            if "广东省" in txt:
                return ('{"gender": null, "first_insured_year": 2016, "gd_years": null,'
                        ' "in_context": true, "corrections": {"province": "guangdong"},'
                        ' "reason": null}')
            return "{}"

        def stream_chat(self, messages):
            yield self.chat(messages)

    llm_mod._llm = _Stub()
    try:
        s = dict(new_state())
        s["province"] = "hubei"
        s["stage"] = "await_gender_age"
        s["first_insured_year"] = 2020
        s["first_ins_age"] = 29
        s = graph.run_once(s, "哦，是广东省啊，看错了，是16年")
        sc = s.get("_stream_scaffold") or {}
        ok_d = (s.get("province") == "hubei"
                and s.get("first_insured_year") == 2016
                and str(sc.get("action", "")).startswith("ask_gender_age"))
    finally:
        llm_mod._llm = real
    ok = ok_a and ok_b and ok_c and ok_d
    print(f"[{'PASS' if ok else 'FAIL'}] 参保语境「是广东省」不写成户籍改口 → "
          f"护栏 a={ok_a} b={ok_b} c={ok_c} 整轮 d={ok_d} "
          f"(province={s.get('province')!r} action={sc.get('action')!r})")
    return ok


def check_ask_topic_injected():
    """「当前话题」必须随原话交给抽取器（公子宇 2026-09-14 建议的机制）。

    抽取器是单轮、不带对话历史的。不告诉它本轮在问什么，同一句话就会被按错误
    语境读 —— 上面的 `check_huji_not_misread_in_insured_context` 只是**事后**把
    误写的字段摘掉；这里测的是**事前**就让它别读错：每条抽取消息都带
    「【当前在问】<话题>\n【用户本轮原话】<原话>」。
    """
    from ldcs import prompts
    from ldcs.flow import (ASK_TOPIC, ASK_TOPIC_SHORT, _ask_topic,
                           _ask_topic_short, _run_extract, _stage_topic)

    # ① 四个抽取器都支持话题注入，且用户原话被完整包进去
    text = "哦，是广东省啊，看错了，是16年"
    builds = [
        ("huji", prompts.extract_huji_messages),
        ("gender_age", prompts.extract_gender_age_messages),
        ("retire", prompts.extract_retire_messages),
        ("unemp", prompts.extract_unemp_messages),
    ]
    ok_a = True
    for kind, fn in builds:
        topic = _ask_topic(kind)
        user = fn(text, topic=topic)[-1]["content"]
        ok_a = ok_a and topic and "【当前在问】" in user and "【用户本轮原话】" in user
    # ② 剥离必须还原成原话（mock 规则只该看原话，别把话题文案当用户说的话）
    wrapped = prompts.wrap_user_text(text, _ask_topic("gender_age"))
    ok_b = prompts.strip_topic_prefix(wrapped) == text
    ok_b = ok_b and prompts.strip_topic_prefix(text) == text     # 幂等：没前缀就原样
    # ③ 参保话题必须点明「广东省 = 参保地，不是户籍」，并点明「广东省内 N 年 = 年限」
    ga_topic = ASK_TOPIC.get("gender_age", "")
    ok_c = ("参保地" in ga_topic) and ("不是户籍" in ga_topic) \
        and ("年限" in ga_topic)
    # ④ 抽取节点把**短话题**写回 state（可观测，前端状态面板要显示）
    #    ⚠️ 长版 ASK_TOPIC 是写给模型的内部提示（含「不是户籍」这类判断规则 + markdown
    #    粗体），**绝不能透到界面**（公子宇 2026-09-14 截图反馈）。
    st = dict(new_state())
    st["user_input"] = text
    _run_extract({"kind": "gender_age"}, st)
    st_topic = st.get("ask_topic") or ""
    ok_d = (bool(st_topic) and "**" not in st_topic
            and "不是户籍" not in st_topic and len(st_topic) <= 24)
    # ⑤ 面板只信**最终 stage**：不在 await_* 上（结论已出 done）就没有「当前在问」→ 清空，
    #    否则上一轮的旧话题会一直挂在面板上。
    ok_d = ok_d and _stage_topic({"stage": "done"}) == "" \
        and _stage_topic({"stage": None}) == "" \
        and _stage_topic({"stage": "await_gender_age"}) == _ask_topic_short("gender_age")
    # ⑥ mock 不被话题污染：带话题 / 不带话题，规则抽取结果必须一致
    mock = llm_mod.MockLLM()
    base = [{"role": "system", "content": prompts._extract_ga_system()},
            {"role": "user", "content": text}]
    raw = [{"role": "system", "content": prompts._extract_ga_system()},
           {"role": "user", "content": wrapped}]
    ok_e = mock.chat(base) == mock.chat(raw)
    # ⑦ 话题必须降级成「优先关注点」而不是围栏（公子宇 2026-09-14：
    #    「加个话题表示似乎有控制的太死了」）：
    #    · 每轮都附【字段归属】一行，明说不是抽取范围的限制；
    #    · **没有话题时也要注入**（结论已出 / 用户自己起话题时恰恰最需要抽更正），
    #      写占位说明而不是干脆不给语境。
    no_topic = prompts.wrap_user_text(text)
    ok_f = ("【字段归属】" in raw[-1]["content"]
            and "不是抽取范围的限制" in raw[-1]["content"]
            and "【当前在问】" in no_topic and "没有固定话题" in no_topic
            and prompts.strip_topic_prefix(no_topic) == text)

    ok = ok_a and ok_b and ok_c and ok_d and ok_e and ok_f
    print(f"[{'PASS' if ok else 'FAIL'}] 抽取器带「当前话题」→ "
          f"注入 a={ok_a} 剥离 b={ok_b} 话题文案 c={ok_c} 写回 state d={ok_d} "
          f"mock不污染 e={ok_e} 只是优先项/无话题也注入 f={ok_f}")
    return ok


def check_gd_years_not_read_as_year():
    """「广东省内应该是 16 年」= **年限 16 年**，不是参保年份 2016。

    公子宇 2026-09-14 截图：话题是「首次在广东省参保的年龄」，结论已出后用户更正
    「说错了，广东省内应该是 16 年的时间」——①抽取器顺着话题把它读成
    first_insured_year=2016（真机实测），连带把出生年份重算成 1987；
    ②结论已出时这句话会落到 followup → 回一句「登录粤省事就能查参保缴费记录」
    的客套引导，用户的更正等于没说（他还补了一句「这种客套话没兜呢」）。
    这里三层一起测：程序量/标分辨、结论后路由、整轮行为。
    """
    from ldcs.flow import _correction_route_target, _gd_years_from_text

    # ① 程序能自己分辨「年数」与「年份」（不指望模型）
    pos = ["说错了，广东省内应该是16年的时间", "我广东省内参保16年", "省内交了16年",
           "在广东省内累计满10年", "广东缴了8年"]
    neg = ["我是2016年参保的", "广东省内2016年参保的", "我16年参保的，那时25岁",
           "广东省内16岁参保", "我2016年退休",
           "哦，是广东省啊，看错了，是16年",     # 这里「16 年」真是参保**年份**（旧截图场景）
           "我广东省内参保，2016年的时候"]
    bad_pos = [t for t in pos if _gd_years_from_text(t) is None]
    bad_neg = [t for t in neg if _gd_years_from_text(t) is not None]
    ok_a = not bad_pos and not bad_neg
    # ② 结论已出后的更正必须**优先于**查询指引，回领取地支线重算
    ok_b = (_correction_route_target("说错了，广东省内应该是16年的时间") == "extract_ga"
            and _correction_route_target("谢谢你啊") is None)
    # ③ 整轮：按截图里的路径走一遍，最后一轮必须重新出结论、年数落库、户籍不被误改
    turns = ["我想领深圳退休金", "湖北", "女，2016年的时候25岁参保",
             "说错了，广东省内应该是16年的时间"]
    state = dict(new_state())
    for t in turns:
        state = graph.run_once(state, t)
        sc = state.get("_stream_scaffold")
        if sc:
            state["reply"] = llm_mod.generate_reply(sc).strip()
    last_scaffold = state.get("_stream_scaffold") or {}
    reply = state.get("reply") or ""
    ok_c = (state.get("stage") == "done"
            and state.get("gd_years") == 16
            and state.get("first_insured_year") == 2016      # 轮3 真正说过的参保年份，保留
            and state.get("province") == "hubei"             # 没被「广东省内」误改成广东
            and last_scaffold.get("action") == "conclusion"  # 重新出结论，不是 followup 客套
            and "还有别的想了解" not in reply)

    ok = ok_a and ok_b and ok_c
    print(f"[{'PASS' if ok else 'FAIL'}] 「广东省内 16 年」是年限不是年份 2016 → "
          f"量/标 a={ok_a}(误判正例{bad_pos or '无'}/误判反例{bad_neg or '无'}) "
          f"结论后路由 b={ok_b} 整轮重出结论 c={ok_c} "
          f"(gd_years={state.get('gd_years')} action={last_scaffold.get('action')!r})")
    return ok


def check_unemp_apply_points_to_benefit():
    """失业金结论后问「怎么申请」→ 主题是**失业保险金申领**，不是再讲一遍失业登记。

    公子宇 2026-09-14 截图反馈：已经说过失业登记怎么办了，用户接着问「那我要怎么申请呢」，
    助手又回「失业登记可以登录粤省事办理」—— 重复且跑偏。此刻他问的是**待遇怎么申领**。
    """
    from ldcs.flow import _guide_action, _service_name

    # ① 结论已出（只差登记没办）+ 用户问「怎么申请」→ 点名「失业保险金」、动词「申领」
    after = {"user_input": "那我要怎么申请呢", "stage": "done",
             "unemp_result": {"qualified": True, "eligible": False},
             "unemp_registered": False,
             "unemp_missing": ["是否已办理失业登记"]}
    ok_a = (_service_name(after) == "失业保险金"
            and _guide_action(_service_name(after)) == "申领")
    # ② 还在追问阶段（未出结论）→ 问的就是那一项，说「失业登记」
    ask = {"user_input": "还没办", "stage": "await_unemp",
           "unemp_registered": False,
           "unemp_missing": ["是否已办理失业登记"]}
    ok_b = (_service_name(ask) == "失业登记"
            and _guide_action(_service_name(ask)) == "办理")
    # ③ 用户原话里**自己点名**「失业登记」→ 就说失业登记（问什么答什么）
    named = dict(after)
    named["user_input"] = "失业登记在哪办"
    ok_c = _service_name(named) == "失业登记"
    # ④ 端到端整轮：走完失业金 → 问「怎么申请」→ 回复点名失业保险金申领，不再提失业登记
    state = dict(new_state())
    for t in ["我想问下失业金怎么算", "被工厂裁了，缴了5年失业保险",
              "还没办失业登记", "那我要怎么申请呢"]:
        state = graph.run_once(state, t)
        sc = state.get("_stream_scaffold")
        if sc:
            state["reply"] = llm_mod.generate_reply(sc).strip()
    last = state.get("reply") or ""
    sc = state.get("_stream_scaffold") or {}
    ok_d = ("失业保险金" in last and "申领" in last and "失业登记" not in last)
    ok = ok_a and ok_b and ok_c and ok_d
    print(f"[{'PASS' if ok else 'FAIL'}] 失业金结论后问「怎么申请」→ 指向失业金申领 "
          f"a={ok_a} b={ok_b} c={ok_c} 整轮 d={ok_d}")
    if not ok_d:
        print(f"     末轮 action={sc.get('action')!r} 回复: {last[:120]}")
    return ok


def run_case(cid, desc, turns, required_facts, must_not_contain, final_stage,
             expect=None):
    state = dict(new_state())
    replies = []
    for t in turns:
        state = graph.run_once(state, t)
        scaffold = state.get("_stream_scaffold")
        if scaffold:
            state["reply"] = llm_mod.generate_reply(scaffold).strip()
        replies.append(state.get("reply") or "")

    last = replies[-1]
    # 最后一轮 scaffold 的 facts 用于渲染 required_facts 里的 {retire_cn}/{min_years_cn} 等占位符
    last_scaffold = state.get("_stream_scaffold") or {}
    last_facts = last_scaffold.get("facts") or {}
    if not last_facts and state.get("retire_result"):
        # mock 模式可能在 done 后清掉 _stream_scaffold，回填 retire_result 里的关键事实
        r = state["retire_result"]
        last_facts = {
            "retire_cn": r.get("retire_cn", ""),
            "min_years_cn": r.get("min_contribution_cn", ""),
            "min_years": r.get("min_contribution_cn", ""),
        }
    pass_regression = llm_mod.fact_regression(required_facts, last, facts=last_facts)
    leaks = [w for w in must_not_contain if w in last]
    bad_expect = {k: (state.get(k), v) for k, v in (expect or {}).items()
                  if state.get(k) != v}
    ok = (pass_regression and not leaks and state.get("stage") == final_stage
          and not bad_expect)
    print(f"[{'PASS' if ok else 'FAIL'}] 用例{cid} {desc}")
    if not ok:
        print(f"     期望包含事实: {required_facts}  fact_regression={pass_regression}")
        print(f"     期望不含: {must_not_contain}  泄露={leaks or '无'}")
        print(f"     期望stage={final_stage}  实际={state.get('stage')}")
        if bad_expect:
            print(f"     期望状态值不符（实际 vs 期望）: {bad_expect}")
        for i, (t, r) in enumerate(zip(turns, replies)):
            print(f"     轮{i+1} 用户: {t}\n          AI: {r[:120]}")
    return ok


def check_huji_sidecar_from_other_tracks():
    """任何支线里报过的户籍都要落位，之后不再反问（公子宇 2026-12-04）。

    截图实例：退休支线里说「91年的深圳人，男性」，出生年份/性别/类别都抽到了，
    面板上的**户籍地却是「—」**；之后走领取地支线又问了遍「户籍在哪个省市」。
    用户的口径：「说过户籍地就要提参，别的工具用到该参数时不再反问」。

    三件事一起锁：
      ① 退休支线里「深圳人」→ province/city 必须落位；
      ② 反例：「我想在深圳退休」「我在深圳交了 8 年」是**领取地/参保地**，
         不许被抽成户籍（抽错会把整条分支判歪，比多问一句严重得多）；
      ③ 户籍记下后再问领取地 → 直接出结论，不再反问户籍。
    """
    def run(turns):
        state = dict(new_state())
        for t in turns:
            state = graph.run_once(state, t)
        return state

    s1 = run(["我什么时候能退休", "91年的深圳人，男性"])
    ok_a = (s1.get("province") == "guangdong" and s1.get("city") == "shenzhen")

    ok_b = True
    for q in ("我想在深圳退休", "我在深圳交了8年社保"):
        s = run(["我什么时候能退休", q])
        if s.get("province") or s.get("city"):
            ok_b = False

    s3 = run(["我什么时候能退休", "91年的深圳人，男性", "7月", "我在哪领退休金"])
    sc3 = s3.get("_stream_scaffold") or {}
    # ⚠️ 不断言具体分支：本文件锁深圳口径运行时，「深圳」= 省内其他市（gd_other）；
    #    切成深圳版时同一个人是 gz。这里只锁「没再问户籍、直接出结论」。
    ok_c = (sc3.get("action") == "conclusion"
            and s3.get("branch") in ("gz", "gd_other"))

    ok = ok_a and ok_b and ok_c
    print(f"[{'PASS' if ok else 'FAIL'}] 顺带识别户籍 → "
          f"①退休支线落位={ok_a} ②领取地不误抽={ok_b} ③不再反问={ok_c}")
    return ok


def check_huji_role_gate():
    """户籍 sidecar 的**采信闸门**（2026-12-04，公子宇追问「模型判断不了语义吗」）。

    背景：旧版只让模型答「这个词算不算户籍」这道二元题，依据只有 code 合法性校验。
    实测（注入式，不花钱）：已报「湖南」的人后面说「我想在深圳退休」，只要模型
    把深圳标成户籍，程序就**静默覆盖**成深圳、还把 branch 清空重算 —— 分支歪了，
    用户完全看不出来。程序挡住的不该只是错字，还得是错话。

    新协议：模型标**角色**（huji/insured/benefit/work）+ 给**原话依据** quote，
    程序四道闸门采信。这组用例锁的就是这四道，谁放宽了谁亮红灯。
    """
    def probe(state0, out, text):
        st = dict(state0)
        flow._merge_huji_sidecar(st, out, text)
        return f"{st.get('province')}/{st.get('city')}"

    P = lambda name, role, q: {"places": [{"text": name, "role": role, "quote": q}]}
    cases = [
        # (说明, 原户籍, 模型输出, 本句原话, 期望结果)
        ("领取地被标成户籍(依据不是归属)", {"province": "hunan"}, P("深圳", "huji", "我想在深圳退休"),
         "我想在深圳退休", "hunan/None"),
        ("模型编造依据", {"province": "hunan"}, P("深圳", "huji", "我户籍在深圳"),
         "我想在深圳退休", "hunan/None"),
        ("户籍已有值只补空不覆盖", {"province": "guangdong", "city": "zhaoqing"},
         P("深圳", "huji", "我是深圳人"), "我是深圳人", "guangdong/zhaoqing"),
        ("明确户籍正常采信", {}, P("深圳", "huji", "我是深圳人"), "我是深圳人", "guangdong/shenzhen"),
        ("省略句「我是深圳的」", {}, P("深圳", "huji", "我是深圳的"), "我是深圳的", "guangdong/shenzhen"),
        ("role=benefit 不写户籍", {}, P("深圳", "benefit", "我想在深圳退休"), "我想在深圳退休", "None/None"),
        ("role=insured 不写户籍", {}, P("深圳", "insured", "我在深圳交了8年"), "我在深圳交了8年", "None/None"),
        ("带改口词才允许覆盖", {"province": "guangdong", "city": "shenzhen"},
         P("湖南", "huji", "我户籍其实是湖南"), "说错了，我户籍其实是湖南", "hunan/None"),
        ("旧协议裸 province/city 不再采信", {},
         {"province": "guangdong", "city": "shenzhen"}, "我是深圳人", "None/None"),
        ("省外市名回退找省", {}, P("九江", "huji", "我户籍是江西九江"), "我户籍是江西九江", "jiangxi/None"),
    ]
    bad = []
    for title, st0, out, text, expect in cases:
        got = probe(st0, out, text)
        if got != expect:
            bad.append(f"{title}: 得 {got} 期望 {expect}")
    ok = not bad
    print(f"[{'PASS' if ok else 'FAIL'}] 户籍角色采信闸门 {len(cases) - len(bad)}/{len(cases)}"
          + ("" if ok else "  失败：" + "；".join(bad)))
    return ok


def check_ga_age_spoken_forms():
    """口语报年龄（「女，25」「女的，25」）必须抽得到，且兜底不能被死门槛挡住。

    公子宇 2026-09-17 实测必现路径：问户籍时答「江西人」→ 再答「女，25」→
    系统把 25 判成「当前年龄」，first_ins_age 一直为空 → **反复追问同一句话**。
    三层一起测：
    ① mock 规则认得没带「岁」字的口语写法（且不把「20 年」「58 年」误当年龄）；
    ② 模型硬判 ambiguous=true 时，程序兜底在 await_gender_age 下必须采纳 current_age
       —— 原门槛 `attempt_gender_age >= 1` 与「语境内回应配额归零」互斥，兜底永远够不着；
    ③ 护栏：原话明说「今年」时仍按当前年龄处理，继续追问首次参保那年的周岁。
    """
    import json
    from ldcs import config
    from ldcs.llm import MockLLM, _extract_gender_age_rule

    # ① mock 规则：口语写法（不带「岁」）
    pos = ["女，25", "女，25岁", "女的，25", "女25", "女 25"]
    neg = ["我今年25岁", "女的，我交了20年", "男的58年生的"]
    bad_pos = [t for t in pos if _extract_gender_age_rule(t)["first_ins_age"] != 25]
    bad_neg = [t for t in neg if _extract_gender_age_rule(t)["first_ins_age"] is not None]
    ok_a = not bad_pos and not bad_neg

    # ② 兜底：桩把抽取结果硬写成 ambiguous=true + current_age=25
    #    （patch MockLLM.chat —— 用例锁 mock 模式，get_llm 返回的就是它）
    orig_chat = MockLLM.chat
    ga_system = config.get_config()["system"]["extract_gender_age_system"]

    def stub(self, messages):
        sysm = next((m["content"] for m in messages if m["role"] == "system"), "")
        if sysm == ga_system:
            return json.dumps({
                "gender": "female", "birth_year": None, "first_insured_year": None,
                "first_ins_age": None, "current_age": 25,
                "is_current_age_ambiguous": True, "first_ins_age_unknown": False,
                "gd_years": None, "gd_years_unknown": False,
                "in_context": True, "corrections": {}, "reason": "桩：硬判当前年龄",
            }, ensure_ascii=False)
        return orig_chat(self, messages)

    base = {"stage": "await_gender_age", "branch": "other_prov", "province": "jiangxi"}
    MockLLM.chat = stub
    try:
        st1 = dict(graph.run_once(dict(new_state(), **base), "女，25"))
        st2 = dict(graph.run_once(dict(new_state(), **base), "我今年25岁"))
    finally:
        MockLLM.chat = orig_chat
    ok_b = (st1.get("first_ins_age") == 25
            and (st1.get("_stream_scaffold") or {}).get("action") == "conclusion")
    ok_c = (st2.get("first_ins_age") is None
            and (st2.get("_stream_scaffold") or {}).get("action") == "ask_gender_age")

    # ③ 整轮：真实路径「江西人 → 女，25」第一遍就该出结论，不能重复追问
    state = dict(new_state())
    for t in ["我想问一下养老金在哪领", "江西人", "女，25"]:
        state = dict(graph.run_once(state, t))
    sc = state.get("_stream_scaffold") or {}
    ok_d = state.get("first_ins_age") == 25 and sc.get("action") == "conclusion"

    ok = ok_a and ok_b and ok_c and ok_d
    print(f"[{'PASS' if ok else 'FAIL'}] 口语报年龄「女，25」→ "
          f"mock规则 a={ok_a}(漏{bad_pos or '无'}/误{bad_neg or '无'}) "
          f"兜底采纳 b={ok_b} 今年护栏 c={ok_c} 整轮不重复问 d={ok_d}")
    return ok


def check_paid_months_correction_gate():
    """改口路径（corrections 覆盖写回）也必须受「只许改大」约束。

    真实故障（2026-12-03 公子宇线上截图，偶发）：先答「交了三年多」=36 个月，
    第三轮说「算起来是我提的离职，但公司欠了我三个月工资」，
    模型偶尔把这句读成「缴费时长更正为 3 个月」并塞进 corrections ——
    corrections 是**覆盖**写回，绕过 `_run_extract` 里那道闸门，
    面板就变成「缴费 3 个月」，一个交了三年的人被判「未满 1 年」。
    """
    from ldcs.state import new_state
    from ldcs.flow import _collect_corrections

    def run(text, corr, old=36):
        st = new_state()
        st["unemp_paid_months"] = old
        _collect_corrections(st, corr, text)
        return st.get("unemp_paid_months")

    a = run("算起来是我提的离职，但公司欠了我三个月工资，一直不给",
            {"unemp_paid_months": 3}) == 36          # 无改口词 → 必须挡
    b = run("说错了，其实只有两年", {"unemp_paid_months": 24}) == 24  # 真改口 → 放行
    c = run("又补缴了半年", {"unemp_paid_months": 42}) == 42          # 改大 → 放行
    ok = a and b and c
    print(f"[{'PASS' if ok else 'FAIL'}] 缴费时长改口闸门："
          f"误判陈述被挡 a={a} 真改口放行 b={b} 改大放行 c={c}")
    return ok


def check_start_year_not_paid_years():
    """「25年入职的」必须当成 2025 年入职，不是缴了 25 年。

    真实故障（2026-12-04 公子宇截图）：用户答「我是25年入职的」，
    程序折成 300 个月 → 结论「缴费25年，可领24个月，合计57888元」，
    一个 2025 年才入职的人被算成缴了二十五年。

    口径（公子宇当日要求）：识别交模型做语义判断，**不新增正则规则**；
    程序只做两件事 —— ① 模型给的 start_year 照收；
    ② 既然知道是哪一年开始，就**不许**再拿原话按字面解析月数。
    """
    from ldcs.llm import _extract_unemp_rule

    # ① mock 模拟模型语义：年份 → start_year，且不给 paid_months
    a = _extract_unemp_rule("我是25年入职的")
    ok_a = a.get("paid_months") is None and a.get("start_year") == 2025
    b = _extract_unemp_rule("2025年入职")
    ok_b = b.get("paid_months") is None and b.get("start_year") == 2025
    # 时长说法照旧按年数算（别把「入职3年了」也当成年份）
    c = _extract_unemp_rule("入职3年了")
    ok_c = c.get("paid_months") == 36 and c.get("start_year") is None

    # ② 整轮：被裁 → 问缴费 → 答「25年入职的」→ 追问月数，且不写 paid_months
    state = dict(new_state())
    for t in ["我刚被公司裁了，能领多少失业金", "我是25年入职的"]:
        state = dict(graph.run_once(state, t))
    sc = state.get("_stream_scaffold") or {}
    reply = sc.get("fallback_text") or ""
    ok_d = (state.get("unemp_paid_months") is None
            and state.get("unemp_start_year") == 2025
            and sc.get("action") in ("ask_unemp", "ask_unemp_retry"))
    ok_e = "2025" in reply and "1727" not in reply and "58320" not in reply

    ok = ok_a and ok_b and ok_c and ok_d and ok_e
    print(f"[{'PASS' if ok else 'FAIL'}] 「25年入职」是年份不是年限："
          f"25年 a={ok_a} 2025年 b={ok_b} 入职3年仍按月 c={ok_c} "
          f"整轮不写月数 d={ok_d} 追问到月数 e={ok_e}")
    if not ok:
        print(f"      实际：start_year={state.get('unemp_start_year')} "
              f"paid={state.get('unemp_paid_months')} reply={reply!r}")
    return ok


def check_retire_conclusion():
    """退休结论：**话术简化了，计算不能跟着简化**。

    2026-12-07 公子宇改口径：结论只「出生年月 + 法定退休年龄 + 最低缴费年限
    + 以经办机构核定为准」，不报哪年哪月退休、不讲原来几岁退。
    原来用例里「2025年4月」「55周岁」这类回复断言因此全部失效——直接删掉
    就等于把测试改瞎（退休时间算错也测不出来）。所以挪到这里：
    直接验 state.retire_result 的计算值（原封不动的旧期望值），
    同时验回复里**没有**冒出具体年月（禁语表挡住了没有）。
    """
    cases = [
        (["我什么时候能退休", "男，1965年3月出生"], "2025年4月", "60周岁1个月"),
        (["我什么时候退休", "女工人，1985年1月出生"], "2040年1月", "55周岁"),
        (["我什么时候退休", "女干部，1981年9月出生"], "2039年9月", "58周岁"),
        (["我什么时候退休", "男，1963年6月出生"], "2023年6月", "60周岁"),
        # 改口人员类别 → 必须按新类别重算（55周岁 → 58周岁）
        (["我什么时候退休", "女，1985年1月出生", "我说错了，其实我是女干部"],
         "2043年1月", "58周岁"),
        # 改口出生年份 → 必须按新年份重算
        (["我什么时候能退休", "男，1965年3月", "我说错了，我是1966年出生的"],
         "2026年7月", "60周岁4个月"),
    ]
    ok_all = True
    details = []
    for turns, want_cn, want_age in cases:
        st = dict(new_state())
        sc = None
        for t in turns:
            st = dict(graph.run_once(st, t))
            sc = st.get("_stream_scaffold")
            if sc:
                st["reply"] = llm_mod.generate_reply(sc).strip()
        r = st.get("retire_result") or {}
        got_cn = r.get("retire_cn")
        got_age = r.get("retire_age_cn")
        reply = st.get("reply") or ""
        # ① 计算值对 ② 回复不报具体年月 ③ 回复必含「核定」免责声明
        ok = (got_cn == want_cn and got_age == want_age
              and (got_cn or "~~~~") not in reply
              and (r.get("original_retire_cn") or "~~~~") not in reply
              and "核定" in reply and "法定退休年龄" in reply)
        ok_all = ok_all and ok
        if not ok:
            details.append(f"{turns[-1]}：算得 {got_cn}/{got_age}（期望 {want_cn}/{want_age}）"
                           f" 回复={reply!r}")
    print(f"[{'PASS' if ok_all else 'FAIL'}] 退休结论：计算值不失守 + 不报年月 + 带「核定」"
          f"（{len(cases)} 例）")
    for d in details:
        print(f"      {d}")
    return ok_all


def check_retire_category_authority():
    """人员类别**以模型为准**，程序只在模型完全没给时补「类别名」（2026-12-07）。

    改之前有一层 `category_from_text` 兜底：命中「社保自己交」就**无条件覆盖**
    `state.retire_category` —— 模型明明判了「女干部」，用户顺带一句
    「社保自己交的」，程序就把类别改成灵活就业（55→58），静默错了 3 年，
    用户看着还挺正常。

    公子宇当时的话：「一定是正则吗，模型没法自己识别？不是给判断规则给模型吗」。
    改法：规则进提示词（`extract_retire_system` 已写三类定义 + 岗位映射 + 反例），
    程序退出判断，只留两个动作：
      · 模型给了 → 照收（允许覆盖旧值，改口靠这条）
      · 模型没给 → 只从原话里找**类别名**（「我是女工人」），行为描述不猜
    """
    import json as _json

    class _FakeLLM:
        def __init__(self, payload):
            self.payload = payload

        def chat(self, msgs, stream=False):
            return _json.dumps(self.payload, ensure_ascii=False)

    cases = [
        # ① 模型判干部，原话里带「社保自己交」→ 程序**不许推翻**（改之前会变 flexible）
        ("单位做管理，社保自己交的", {"category": "female_cadre"}, None,
         "female_cadre", "模型说了算"),
        # ② 模型漏抽 + 行为描述 → 程序不猜（宁可下一轮重问一句）
        ("我自己在交社保", {"category": None}, None, None, "行为描述不猜"),
        # ③ 模型漏抽 + 类别名 → 兜底认（避免把「我是女工人」再问一遍）
        ("我是女工人", {"category": None}, None, "female_worker", "类别名兜底"),
        # ④ 改判：模型给 flexible 必须覆盖旧 male（男性灵活就业 58 岁，不是 63）
        ("我是灵活就业", {"category": "flexible"}, "male", "flexible", "改判放行"),
        # ⑤ 已有类别 + 模型没给 → 不补、不覆盖
        ("随便说说", {"category": None}, "female_cadre", "female_cadre", "不覆盖旧值"),
    ]
    ok_all = True
    details = []
    _orig = flow.get_llm
    try:
        for text, payload, preset, expect, label in cases:
            st = dict(new_state())
            st["stage"] = "await_retire"
            st["user_input"] = text
            if preset:
                st["retire_category"] = preset
            flow.get_llm = lambda p=payload: _FakeLLM(p)
            flow._run_extract({"kind": "retire"}, st)
            got = st.get("retire_category")
            ok = got == expect
            ok_all = ok_all and ok
            if not ok:
                details.append(f"{label}：{text!r} 模型={payload.get('category')} "
                               f"→ {got!r}（期望 {expect!r}）")
    finally:
        flow.get_llm = _orig
    print(f"[{'PASS' if ok_all else 'FAIL'}] 人员类别以模型为准"
          f"（程序不推翻 / 只补类别名，{len(cases)} 例）")
    for d in details:
        print(f"      {d}")
    return ok_all


def check_retire_category_ask():
    """身份类别的追问必须是**人话**，不许出现「女干部 / 女工人」（2026-12-07 公子宇）。

    真实场景（截图）：AI 问「请问您是女干部还是女工人？」——
    用户根本听不懂，他只知道自己是「自己在交社保」还是「单位上班」。
    新问法三个选项正好兜住四类人员：
      自己交社保 → 灵活就业；单位管理 / 技术 → 原55；一线操作 → 原50。
    答完由抽取模型映射成类别，程序不猜。
    """
    state = dict(new_state())
    for t in ["我想查询一下退休的时间", "1988年6月出生的，女性"]:
        state = dict(graph.run_once(state, t))
    sc = state.get("_stream_scaffold") or {}
    reply = llm_mod.generate_reply(sc).strip()
    from ldcs.llm import must_be_question, looks_like_question
    hit_new = ("自己在交社保" in reply) and ("一线操作" in reply)
    no_jargon = ("女干部" not in reply) and ("女工人" not in reply)
    is_q = looks_like_question(reply)
    gate = must_be_question(sc)
    ok = hit_new and no_jargon and is_q and gate is not False
    print(f"[{'PASS' if ok else 'FAIL'}] 身份类别追问用人话（不说女干部/女工人）："
          f"三选项 a={hit_new} 无政策术语 b={no_jargon} 真问句 c={is_q} 过闸门 d={gate}")
    if not ok:
        print(f"      实际：action={sc.get('action')} reply={reply!r}")
    return ok


def check_ask_must_be_question():
    """反问节点必须「真的在问」——模型把反问写成陈述时要被兜底换掉。

    真实故障（2026-12-04 公子宇截图）：会话状态丢了之后程序正确进了 ask_huji，
    模型却回「您是深圳户籍，待遇领取地以最后参保地为准……」——
    ask_huji 的必含事实只有「户籍」，这句**恰好命中**，禁语也没拦住，
    于是系统既「宣布」了户籍、两轮后又反问户籍，自相矛盾。

    用注入式验证：不花模型调用，直接把「模型的坏输出」喂进闸门。
    """
    from ldcs.llm import must_be_question, looks_like_question

    bad = "您是深圳户籍，待遇领取地以最后参保地为准，只要最后参保地在深圳就可以在深圳办理退休。"
    good = "请问您的户籍地在哪个省、哪个市？"
    # 模型经常省问号，这类也算问句，不能被误杀
    good_no_q = "麻烦您告诉我户籍在哪个省市。"
    guide = "这个信息可以登录「粤省事」查询或办理，具体路径稍候短信发给您。"

    ask_huji = {"action": "ask_huji", "fallback_text": good}
    ask_unknown = {"action": "ask_huji", "hint_key": "ask_unknown_guide",
                   "fallback_text": guide}
    conclusion = {"action": "conclusion", "branch": "gz", "fallback_text": "…"}

    a = must_be_question(ask_huji) is True
    b = looks_like_question(bad) is False          # 坏输出：不是问句
    c = looks_like_question(good) is True
    d = looks_like_question(good_no_q) is True     # 无问号但有疑问词 → 放行
    e = must_be_question(ask_unknown) is False      # 粤省事指引本来不是问句
    f = must_be_question(conclusion) is False       # 结论不受这道闸门管

    # 端到端：把模型换成「只会说那句坏话」的假模型，generate_reply 必须换兜底问句
    orig = llm_mod.get_llm
    try:
        class _BadLLM:
            def chat(self, msgs):
                return bad
        llm_mod.get_llm = lambda: _BadLLM()
        got = llm_mod.generate_reply(ask_huji)
        g = got.strip() == good
    finally:
        llm_mod.get_llm = orig

    ok = a and b and c and d and e and f and g
    print(f"[{'PASS' if ok else 'FAIL'}] 反问必须是问句："
          f"识别反问 a={a} 坏输出拦下 b={b} 正常放行 c={c} 无问号放行 d={d} "
          f"指引豁免 e={e} 结论豁免 f={f} 整段换兜底 g={g}")
    return ok


def check_session_persist():
    """会话必须能跨进程存活（写盘 → 读回 → 重置清掉）。

    真实故障（2026-12-04 公子宇截图）：同一通会话里，前面报过的户籍 / 性别 /
    出生年月全没了（右侧面板全「—」，而两轮前 AI 才用它们算出 2054 年退休），
    再问退休又被反问「您的户籍在哪个省市」。根因是 sessions 只存内存，
    平台休眠/重启进程就整段丢失。这里验落盘往返。
    """
    import server as srv

    sid = "_selftest_persist"
    srv.drop_session(sid)
    st = dict(new_state())
    st.update({"province": "guangdong", "city": "shenzhen", "gender": "male",
               "branch": "gz", "retire_birth_year": 1991, "retire_birth_month": 7,
               "unemp_paid_months": 84, "_stream_scaffold": {"action": "x"}})
    srv.save_session(sid, st)
    back = srv.load_session(sid) or {}
    a = back.get("province") == "guangdong" and back.get("city") == "shenzhen"
    b = back.get("gender") == "male" and back.get("retire_birth_month") == 7
    c = back.get("unemp_paid_months") == 84
    d = back.get("_stream_scaffold") is None      # 运行态不落盘（否则会重播上一轮）
    srv.drop_session(sid)
    e = srv.load_session(sid) is None             # 重置会话 = 文件也不留
    ok = a and b and c and d and e
    print(f"[{'PASS' if ok else 'FAIL'}] 会话落盘：户籍 {a} 事实 {b} 失业金 {c} "
          f"运行态不落盘 {d} 重置即清 {e}")
    return ok


def main():
    reset_llm()
    print("=" * 60)
    print("待遇领取地测算工作流 · 验收用例（mock 模式 / v4）")
    print("=" * 60)
    results = [run_case(*c) for c in CASES]
    passed = sum(results)
    print("-" * 60)
    # 必含事实容差：模型把「首次参保年龄」说成「您 25 岁首次参保」这类自然说法时
    # **不能**判失败（判失败就会追加兜底段 = 用户看到「同一段话说两遍」）。
    print("必含事实容差（同义/语义表达）")
    tol = [llm_mod.fact_regression(r, c) == want for r, c, want in FACT_TOLERANCE_CASES]
    for (r, c, want), ok in zip(FACT_TOLERANCE_CASES, tol):
        print(f"[{'PASS' if ok else 'FAIL'}] {r} vs {c!r} 期望 {want}")
    passed += sum(tol)
    # 禁语容差：命中禁语要能认出来（认不出来 = 闸门失效）
    print("禁语识别（不许出现的表述）")
    vio = [llm_mod.fact_violation(r, c) == want for r, c, want in VIOLATION_CASES]
    for (r, c, want), ok in zip(VIOLATION_CASES, vio):
        print(f"[{'PASS' if ok else 'FAIL'}] 禁语{r} vs {c!r} 期望命中 {want}")
    passed += sum(vio)
    gate_ok = check_forbidden_gate()
    passed += 1 if gate_ok else 0
    hint_ok = check_unemp_conclusion_hint()
    passed += 1 if hint_ok else 0
    huji_ok = check_huji_not_misread_in_insured_context()
    passed += 1 if huji_ok else 0
    topic_ok = check_ask_topic_injected()
    passed += 1 if topic_ok else 0
    gd_ok = check_gd_years_not_read_as_year()
    passed += 1 if gd_ok else 0
    apply_ok = check_unemp_apply_points_to_benefit()
    passed += 1 if apply_ok else 0
    ga_form_ok = check_ga_age_spoken_forms()
    passed += 1 if ga_form_ok else 0
    pm_gate_ok = check_paid_months_correction_gate()
    passed += 1 if pm_gate_ok else 0
    sidecar_ok = check_huji_sidecar_from_other_tracks()
    passed += 1 if sidecar_ok else 0
    role_gate_ok = check_huji_role_gate()
    passed += 1 if role_gate_ok else 0
    ask_gate_ok = check_ask_must_be_question()
    passed += 1 if ask_gate_ok else 0
    sy_ok = check_start_year_not_paid_years()
    passed += 1 if sy_ok else 0
    persist_ok = check_session_persist()
    passed += 1 if persist_ok else 0
    retire_speech_ok = check_retire_conclusion()
    passed += 1 if retire_speech_ok else 0
    cat_ask_ok = check_retire_category_ask()
    passed += 1 if cat_ask_ok else 0
    cat_auth_ok = check_retire_category_authority()
    passed += 1 if cat_auth_ok else 0
    total = (len(CASES) + len(FACT_TOLERANCE_CASES) + len(VIOLATION_CASES) + 16)
    print("-" * 60)
    print(f"通过 {passed}/{total}")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
