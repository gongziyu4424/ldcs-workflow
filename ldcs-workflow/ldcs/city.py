"""城市配置层 —— 深圳版（单城市）。

## 为什么只服务一个城市，还留这一层

1. `name()` / `local_code()` 是**唯一出口**：意图正则、户籍判定、提示词拼装
   都从这儿取「本市」两个字和「本市 code」。散回业务代码里，将来换城市要
   改十几个文件，漏一处就是「正则认深圳、判定认另一个」的幽灵 bug。
2. `PLACE_CODES` / `PROVINCE_CODES` 是**地名识别表**（广州 / 东莞 / 佛山……），
   和「本市长什么样」是两件不同的事，不能混。

## 两条铁律

1. **面向用户的本地城市名一律写「深圳」**，不做模板替换，写死就是写死。
2. **地名识别表里必须保留广州等地市**：深圳用户常说「我广州户籍」，
   这是「省内非本市户籍」分支，删了这句就识别不出来。
   剥离的是「广州作为默认城市 / 模板基准」，不是「广州这个地名」。

## 判定口径（2026-12-04 定，别凭印象改）

- 分支一「户籍就在本市」：只看最后参保地，**不卡 5 年**。
- 分支二「省内非本市户籍」：**本市累计缴满 5 年 + 最后参保地在本市**（两条都要）。

## 本地政策参数

- 最低工资标准 2700 元/月（深圳市自 2026-09-01 起，来源：深圳市人社局公告），
  失业保险金 = 2700 × 90% = **2430 元/月**。
  实际值在 `config.business.unemp_min_wage`，改口径改配置、别改代码。
"""

from copy import deepcopy

# 本地城市 code（唯一一座）
LOCAL = "shenzhen"

# 兼容旧调用点：TEMPLATE / DEFAULT_CITY 都指向本地城市
TEMPLATE = LOCAL
DEFAULT_CITY = LOCAL

# 城市档案。三条 gd_other_* 是「省内非本市户籍」结论的覆盖位，
# 置 None = 用 config.py 里的基线话术（深圳口径与基线一致，无需覆盖）。
CITY_PROFILES = {
    LOCAL: {
        "name": "深圳",
        "province": "广东",
        # 话务员昵称：深圳版自称「深保」
        "agent_alias": "深保",
        "gd_other_requires_years": True,
        "gd_other_min_years": 5,
        "gd_other_hint": None,
        "gd_other_fallback": None,
        "gd_other_required_facts": None,
        # 提示词里那张「地名→拼音」对照串的本地项
        "self_pair": "深圳→shenzhen",
    },
}

_current = LOCAL

# ============================================================
# 中文地名 → code（唯一真源）
# ============================================================
# 抽取层只让模型标**语义角色**（这个地名是户籍还是领取地），
# code 映射是确定性查表，交给程序做。
#
# ⚠️ 加城市只改这一处（以前散在提示词 / flow 白名单 / llm mock 三份，
#    改两处漏一处就是「模型认得、程序丢弃」的幽灵 bug）。
PLACE_CODES = {
    # 广东 21 地市（广州必须保留：省内非本市户籍要用）
    "广州": "guangzhou", "深圳": "shenzhen", "肇庆": "zhaoqing", "佛山": "foshan",
    "东莞": "dongguan", "韶关": "shaoguan", "珠海": "zhuhai", "惠州": "huizhou",
    "中山": "zhongshan", "江门": "jiangmen", "汕头": "shantou", "湛江": "zhanjiang",
    "清远": "qingyuan", "梅州": "meizhou", "汕尾": "shanwei", "河源": "heyuan",
    "阳江": "yangjiang", "茂名": "maoming", "潮州": "chaozhou", "揭阳": "jieyang",
    "云浮": "yunfu",
    # 广东地域俗称（判定时按「省内非本市」处理）
    "潮汕": "chaoshan", "粤东": "yuedong", "粤西": "yuexi",
    "粤北": "yuebei", "客家": "kejia",
}

# 省名 → code（省外只认到省，判定分支不看市）
PROVINCE_CODES = {
    "广东": "guangdong", "湖南": "hunan", "江西": "jiangxi", "广西": "guangxi",
    "湖北": "hubei", "四川": "sichuan", "福建": "fujian", "浙江": "zhejiang",
    "江苏": "jiangsu", "安徽": "anhui", "海南": "hainan", "贵州": "guizhou",
    "云南": "yunnan", "陕西": "shaanxi", "甘肃": "gansu", "青海": "qinghai",
    "宁夏": "ningxia", "新疆": "xinjiang", "西藏": "xizang",
    "内蒙古": "innermongolia", "黑龙江": "heilongjiang", "吉林": "jilin",
    "辽宁": "liaoning", "山西": "shanxi", "河北": "hebei", "河南": "henan",
    "山东": "shandong", "北京": "beijing", "上海": "shanghai",
    "天津": "tianjin", "重庆": "chongqing",
}


def name_to_code(place_name: str) -> dict:
    """把中文地名换成 {"province", "city"}。

    规则：
      · 广东的地市 / 俗称 → province=guangdong + 对应 city
      · 省名（含广东） → 只给 province；「广东」不给 city（未指明地市）
      · 认不出 / 是省外地市（如「九江」） → 两个都 None，**不猜**
    """
    n = (place_name or "").strip()
    if not n:
        return {"province": None, "city": None}
    code = PLACE_CODES.get(n)
    if code:
        return {"province": "guangdong", "city": code}
    prov = PROVINCE_CODES.get(n)
    if prov:
        return {"province": prov, "city": None}
    return {"province": None, "city": None}


def normalize(code) -> str:
    """把随便传进来的 city 值收敛成本地城市 code（认不出就回本地城市）。"""
    return LOCAL


def set_current(code) -> None:
    """兼容旧调用点：单城市版没有「当前城市」概念，直接忽略。"""
    return None


def current() -> str:
    return LOCAL


def profile(code=None) -> dict:
    return CITY_PROFILES[LOCAL]


def name(code=None) -> str:
    """本地城市中文名 —— 拼正则、拼提示词都用它。"""
    return CITY_PROFILES[LOCAL]["name"]


def local_code(code=None) -> str:
    """本市 code。`classify_branch` 用它判「是不是本市户籍」，不要写死字符串。"""
    return LOCAL


def apply(cfg: dict, code=None) -> dict:
    """兼容旧调用点（get_config 输出层）—— 单城市版无需替换，直接深拷贝。"""
    return deepcopy(cfg)


def strip(cfg: dict, code=None, template: dict | None = None) -> dict:
    """兼容旧调用点（save_config 落盘前）—— 单城市版落盘即模板，直接深拷贝。"""
    return deepcopy(cfg)
