"""初始 seed 数据：系统类目 + 账户 + 项目。

幂等：重复调用不会产生重复数据。
类目体系以随手记历史账单为准，是不可变的数据基础。
"""

from __future__ import annotations

import json
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account, Category, CategoryRule, Project

# ─── 类目树（随手记体系） ─────────────────────────────────────────────────────
# 格式：{ 一级名称: (applies_to, [二级名称, ...]) }

CATEGORY_TREE: dict[str, tuple[str, list[str]]] = {
    "人情":   ("expense", ["孝敬家长", "送礼请客", "青梅家", "发红包", "给老婆", "随份子"]),
    "住":     ("expense", ["房款", "电费", "酒店", "水费", "燃气费", "家居", "房租"]),
    "吃":     ("expense", ["饭店", "酸奶水果", "公司食堂", "买菜做饭", "零食饮料", "外卖", "公司周边"]),
    "学习":   ("expense", ["书报杂志", "培训进修", "网络支出"]),
    "日用":   ("expense", ["一般日用", "洗护妆", "奢侈品", "玩具", "洗澡理发", "电子产品", "茂茂专用", "家具家电"]),
    "杂项":   ("expense", ["其他支出", "烂账损失", "意外丢失"]),
    "玩":     ("expense", ["休闲玩乐", "景点门票", "电影K歌", "旅游度假", "腐败聚会", "游戏氪金"]),
    "理财":   ("expense", ["投资亏损", "利息支出", "银行手续"]),
    "病":     ("expense", ["看病费用", "孩子"]),
    "行":     ("expense", ["高速费", "打车租车", "停车费", "加油费", "公交卡", "火车飞机", "汽车"]),
    "衣":     ("expense", ["衣服裤子", "鞋帽包包"]),
    "通讯":   ("expense", ["上网费", "手机费", "邮寄费"]),
    "其他收入": ("income", ["其它", "长辈给的", "抢红包", "爸妈给的"]),
    "理财收入": ("income", ["银行利息", "活期理财", "基金收益", "可转债打新", "定期理财"]),
    "职业收入": ("income", ["工资收入", "公积金", "医保收入", "加班收入"]),
}

# 系统内置类目（不可删除）
SYSTEM_CATEGORIES: list[tuple[str, str]] = [
    ("未分类",            "both"),
    ("未匹配退款（待复核）", "income"),
    ("余额调整",          "both"),
    # 注：代付不再是类目——亲友代付按真实商户归类，仅用交易备注"亲友代付"作为代付标记。
]

# ─── 账户（随手记历史账户 + 系统虚拟账户） ──────────────────────────────────
# 格式：(名称, account_type, sub_type, sort_order)

ACCOUNTS: list[tuple[str, str, str, int]] = [
    # 储蓄卡
    ("招商银行",    "asset",     "saving_card",    10),
    ("中国工商银行", "asset",    "saving_card",    20),
    ("交通银行",    "asset",     "saving_card",    30),
    ("北京银行",    "asset",     "saving_card",    40),
    ("华夏银行",    "asset",     "saving_card",    50),
    # 信用卡
    ("招行Young卡", "liability", "credit_card",    55),
    ("农行精粹白",  "liability", "credit_card",    60),
    ("广发银行信用卡(5850)", "liability", "credit_card", 70),
    # 花呗/白条/借呗
    ("花呗",        "liability", "huabei",         80),
    ("借呗Pro",     "liability", "other",          85),
    ("京东白条",    "liability", "jd_baitiao",     90),
    # 支付类
    ("支付宝",      "asset",     "alipay_balance", 100),
    ("余额宝",      "asset",     "alipay_balance", 101),
    ("微信",        "asset",     "wechat_change",  110),
    # 其他资产
    ("现金",        "asset",     "other",          200),
    ("日元",        "asset",     "other",          201),
    ("百度钱包",    "asset",     "other",          202),
    ("华泰证券",    "asset",     "other",          210),
    ("平安证券",    "asset",     "other",          211),
    ("华宝证券",    "asset",     "other",          212),
    ("蛋卷基金",    "asset",     "other",          220),
    ("天天基金",    "asset",     "other",          221),
    ("你财富",      "asset",     "other",          222),
    # 系统虚拟账户
    ("外汇账户",    "asset",    "forex",          991),
    ("待确认账户",  "asset",    "pending",        998),
]

# 账户归一：同一实体在随手记 / 微信 / 支付宝 / 银行账单里的不同名字，
# 都登记到 canonical 账户的 match_keys，避免账户碎片化导致余额分散、账对不上。
ACCOUNT_MATCH_KEYS: dict[str, list[str]] = {
    "招商银行": ["招商银行", "招商银行储蓄卡(2293)"],
    "农行精粹白": ["农行精粹白", "农业银行信用卡(0933)"],
    # 招行 Young 卡：随手记叫 Young 卡，账单里按卡号显示（1291 主、1568 同卡）
    "招行Young卡": ["招行Young卡", "招商银行信用卡(1291)", "招商银行信用卡(1568)"],
    # 微信零钱：随手记叫"微信"，微信账单里叫"零钱"
    "微信": ["微信", "零钱"],
    # 支付宝余额：随手记叫"支付宝"，支付宝账单里叫"账户余额"
    "支付宝": ["支付宝", "账户余额"],
    # 京东白条：储蓄卡流水里还款对手方叫"京东白条及金条业务网银平台"
    "京东白条": ["京东白条", "京东白条及金条业务网银平台"],
    # 借呗：支付宝账单里叫"支付宝信贷业务待还款账户"
    "借呗Pro": ["借呗Pro", "支付宝信贷业务待还款账户"],
    # 广发：随手记曾分「广发无限卡」「广发银行信用卡(5850)」两账户，实为同一张，归一。
    # 储蓄卡账单里广发自动还款的对手方写作「广发电话跨行还款」，一并登记以自动配对。
    "广发银行信用卡(5850)": [
        "广发银行信用卡(5850)", "广发无限卡", "广发电话跨行还款",
    ],
}

# 陈年旧账 / 已结清的一次性账户：重建后置为 inactive，
# 从账户列表与总览净值中隐藏（余额仍在库，只是不展示）。
HIDDEN_ACCOUNTS: list[str] = ["bui费", "日元"]

# 重建后补一笔 adjustment 对平至 0 的账户 → {账户名: 原因}。
# - 日元：2018 日本行，随手记人民币入账/日元记支出，余额是币种混算假数。
# - 广发：无账单、随手记权威且已还清；渠道账单多记了小额广发消费但最后还款未捕获，
#   对平至 0（随手记单独算广发本就净为 0）。
ZERO_OUT_ACCOUNTS: dict[str, str] = {
    "日元": "币种混算历史余额无意义，对平至 0",
    "广发银行信用卡(5850)": "广发已还清、无账单，最后还款未捕获，对平至 0",
}

# ─── 项目（随手记历史项目） ───────────────────────────────────────────────────

PROJECTS: list[tuple[str, str]] = [
    ("2025粤港澳",   "finished"),
    ("2025大连旅游", "finished"),
    ("2025元旦三亚", "finished"),
    ("2024阿那亚",   "finished"),
    ("结婚",         "finished"),
    ("2020云南",     "finished"),
    ("北戴河",       "finished"),
    ("18秋日本bui",  "finished"),
]

# ─── 关键词归类规则（高置信度的常用关键词） ─────────────────────────────────
# 格式：(keyword, match_field, target_cat_path, priority, note)
# target_cat_path: 单层名（一级）或 "一级/二级" 形式精确指向子类目
# match_field: 'counter_party' | 'product_desc' | 'any'
# 长关键词 / 高优先级优先匹配

CATEGORY_RULES: list[tuple[str, str, str, int, str]] = [
    # ─ 行 ─
    ("ETC",         "product_desc", "行/高速费",   100, "ETC 高速通行费"),
    ("高速通行费",  "product_desc", "行/高速费",   100, ""),
    ("高速公路",    "any",          "行/高速费",   90,  ""),
    ("停车",        "any",          "行/停车费",   80,  ""),
    ("加油",        "any",          "行/加油费",   80,  ""),
    ("中国石化",    "any",          "行/加油费",   80,  ""),
    ("中国石油",    "any",          "行/加油费",   80,  ""),
    ("滴滴",        "any",          "行/打车租车", 80,  ""),
    ("高德打车",    "any",          "行/打车租车", 80,  ""),
    ("出租车",      "any",          "行/打车租车", 70,  ""),
    ("神州专车",    "any",          "行/打车租车", 70,  ""),
    ("12306",       "any",          "行/火车飞机", 90,  ""),
    ("铁路",        "any",          "行/火车飞机", 80,  ""),
    ("航空",        "any",          "行/火车飞机", 70,  "机票"),
    ("机票",        "any",          "行/火车飞机", 80,  ""),
    ("飞机",        "any",          "行/火车飞机", 60,  ""),
    ("地铁",        "any",          "行/公交卡",   80,  ""),
    ("公交",        "any",          "行/公交卡",   70,  ""),
    ("北京轨道交通", "any",         "行/公交卡",   90,  ""),
    ("静态交通",    "any",          "行/停车费",   90,  ""),
    ("停简单",      "any",          "行/停车费",   90,  ""),
    ("华车",        "any",          "行/停车费",   70,  ""),

    # ─ 吃 ─
    ("美团外卖",    "any",          "吃/外卖",     100, ""),
    ("饿了么",      "any",          "吃/外卖",     90,  ""),
    ("瑞幸",        "any",          "吃/零食饮料", 80,  ""),
    ("星巴克",      "any",          "吃/零食饮料", 80,  ""),
    ("肯德基",      "any",          "吃/饭店",     80,  ""),
    ("麦当劳",      "any",          "吃/饭店",     80,  ""),
    ("必胜客",      "any",          "吃/饭店",     80,  ""),
    ("锅盔",        "any",          "吃/公司周边", 90,  ""),
    ("犟骨头",      "any",          "吃/公司周边", 90,  ""),
    ("SUBWAY",      "any",          "吃/公司周边", 90,  ""),
    ("7-ELEVEN",    "any",          "吃/零食饮料", 90,  ""),
    ("7-11",        "any",          "吃/零食饮料", 90,  ""),
    ("便利蜂",      "any",          "吃/零食饮料", 90,  ""),
    ("CITYBOX",     "any",          "吃/零食饮料", 80,  ""),
    ("轻巧拿",      "any",          "吃/零食饮料", 80,  ""),
    ("三元梅园",    "any",          "吃/零食饮料", 80,  ""),
    ("盒马",        "any",          "吃/买菜做饭", 90,  ""),
    ("七鲜",        "any",          "吃/买菜做饭", 90,  ""),
    ("沃尔玛",      "any",          "吃/买菜做饭", 80,  ""),
    ("物美",        "any",          "吃/买菜做饭", 80,  ""),
    ("永辉",        "any",          "吃/买菜做饭", 80,  ""),
    ("山姆会员",    "any",          "吃/买菜做饭", 80,  ""),

    # ─ 住 ─
    ("电费",        "any",          "住/电费",     80,  ""),
    ("水费",        "any",          "住/水费",     80,  ""),
    ("燃气",        "any",          "住/燃气费",   80,  ""),
    ("国家电网",    "any",          "住/电费",     90,  ""),
    ("物业",        "any",          "住/家居",     70,  ""),

    # ─ 通讯 ─
    ("话费",        "any",          "通讯/手机费", 90, ""),
    ("中国移动",    "any",          "通讯/手机费", 80, ""),
    ("中国联通",    "any",          "通讯/手机费", 80, ""),
    ("中国电信",    "any",          "通讯/手机费", 80, ""),
    ("宽带",        "any",          "通讯/上网费", 80, ""),
    ("顺丰",        "any",          "通讯/邮寄费", 70, ""),
    ("快递",        "any",          "通讯/邮寄费", 60, ""),

    # ─ 病 ─
    ("医院",        "any",          "病/看病费用", 70, ""),
    ("药房",        "any",          "病/看病费用", 80, ""),
    ("药店",        "any",          "病/看病费用", 80, ""),

    # ─ 学习 ─
    ("学费",        "any",          "学习/培训进修", 90, ""),
    ("学而思",      "any",          "学习/培训进修", 90, ""),

    # ─ 玩 ─
    ("电影",        "any",          "玩/电影K歌", 70, ""),
    ("猫眼",        "any",          "玩/电影K歌", 70, ""),
    ("淘票票",      "any",          "玩/电影K歌", 70, ""),
    ("KTV",         "any",          "玩/电影K歌", 70, ""),
    ("游戏",        "any",          "玩/游戏氪金", 60, ""),
    ("小红书",      "any",          "玩/休闲玩乐", 70, ""),
    ("宽娱",        "any",          "玩/休闲玩乐", 80, "B 站相关"),
    ("动物园",      "any",          "玩/景点门票", 80, ""),

    # ─ 日用/衣物 ─
    ("京东",        "any",          "日用/一般日用", 60, ""),
    ("淘宝",        "any",          "日用/一般日用", 60, ""),
    ("天猫",        "any",          "日用/一般日用", 60, ""),
    ("无印良品",    "any",          "日用/一般日用", 80, ""),
    ("小米",        "any",          "日用/电子产品", 70, ""),
    ("迪卡侬",      "any",          "衣/衣服裤子", 80, ""),
    ("优衣库",      "any",          "衣/衣服裤子", 80, ""),
    ("迅销",        "any",          "衣/衣服裤子", 80, "优衣库"),
    ("耐克",        "any",          "衣/鞋帽包包", 80, ""),
    ("森马",        "any",          "衣/衣服裤子", 80, ""),
    ("蕉内",        "any",          "衣/衣服裤子", 80, ""),

    # ─ 收入 ─
    ("工资",        "any",          "职业收入/工资收入", 90, ""),
    ("公积金",      "any",          "职业收入/公积金",  90, ""),
    ("退税",        "any",          "其他收入/其它",    70, ""),
    ("应付利息",    "product_desc", "理财收入/银行利息", 90, "银行结息"),
    ("结息",        "product_desc", "理财收入/银行利息", 90, ""),

    # ─ 补充商户（依据未分类高频商户） ─
    ("luckin",      "any",          "吃/零食饮料", 80, "瑞幸英文名"),
    ("蜜雪冰城",    "any",          "吃/零食饮料", 80, ""),
    ("蜜雪",        "any",          "吃/零食饮料", 70, ""),
    ("老乡鸡",      "any",          "吃/饭店",     80, ""),
    ("留一面",      "any",          "吃/饭店",     80, ""),
    ("达美乐",      "any",          "吃/饭店",     80, ""),
    ("螺蛳粉",      "any",          "吃/饭店",     70, ""),
    ("卤汁拌饭",    "any",          "吃/饭店",     80, ""),
    ("卤讯",        "any",          "吃/饭店",     70, ""),
    ("农小锅",      "any",          "吃/饭店",     70, ""),
    ("塔斯汀",      "any",          "吃/饭店",     80, ""),
    ("中石化",      "any",          "行/加油费",   80, ""),
    ("哔哩哔哩",    "any",          "玩/休闲玩乐", 70, "B 站"),

    # ─ 补充商户（第二批） ─
    ("美团",        "any",          "吃/外卖",      50, "美团默认外卖，低优先"),
    ("医学中心",    "any",          "病/看病费用",  80, ""),
    ("医院",        "any",          "病/看病费用",  80, ""),
    ("爱特思",      "any",          "衣/衣服裤子",  80, "ZARA"),
    ("黄油与面包",  "any",          "吃/零食饮料",  70, ""),

    # ─ 收入 ─
    ("罗克维尔斯",  "counter_party", "职业收入/工资收入", 85, "雇主发薪"),
    ("苏心怡",      "counter_party", "其他收入/其它", 75, "同事 AA 还款"),
    ("周颖红",      "counter_party", "其他收入/其它", 75, "同事 AA 还款"),

    # ─ 人情（给个人的转账/红包，依据 人情 子类目） ─
    ("单青梅",      "counter_party", "人情/青梅家",  70, "青梅家转账"),
    ("群红包",      "any",           "人情/发红包",  70, ""),
    ("发出群红包",  "any",           "人情/发红包",  80, ""),
    ("邢林",        "counter_party", "人情",         60, "给个人转账"),
    ("黄勤",        "counter_party", "人情",         60, "给个人转账"),
]


# ─── Seed 函数 ────────────────────────────────────────────────────────────────

def _get_category(session: Session, name: str, parent_id: int | None) -> Category | None:
    return session.scalars(
        select(Category).where(
            Category.name == name,
            Category.parent_id.is_(parent_id),
        )
    ).first()


def seed_categories(session: Session) -> int:
    """幂等地插入类目树。返回新建数量。"""
    created = 0

    for sort_order, (top_name, (applies_to, children)) in enumerate(CATEGORY_TREE.items(), start=1):
        top = _get_category(session, top_name, None)
        if top is None:
            top = Category(
                name=top_name,
                parent_id=None,
                applies_to=applies_to,
                is_system=False,
                sort_order=sort_order * 10,
            )
            session.add(top)
            session.flush()
            created += 1

        for child_sort, child_name in enumerate(children, start=1):
            if _get_category(session, child_name, top.id) is None:
                session.add(
                    Category(
                        name=child_name,
                        parent_id=top.id,
                        applies_to=applies_to,
                        is_system=False,
                        sort_order=child_sort * 10,
                    )
                )
                created += 1

    # 系统类目
    sys_sort = len(CATEGORY_TREE) + 1
    for sys_name, applies_to in SYSTEM_CATEGORIES:
        if _get_category(session, sys_name, None) is None:
            session.add(
                Category(
                    name=sys_name,
                    parent_id=None,
                    applies_to=applies_to,
                    is_system=True,
                    sort_order=sys_sort * 10,
                )
            )
            created += 1
        sys_sort += 1

    return created


def seed_accounts(session: Session) -> int:
    """幂等地插入账户，并补齐内置账户的匹配别名。返回新建数量。"""
    existing_by_name = {
        a.name: a for a in session.scalars(select(Account))
    }
    created = 0
    for name, account_type, sub_type, sort_order in ACCOUNTS:
        match_keys = ACCOUNT_MATCH_KEYS.get(name, [])
        if name in existing_by_name:
            acc = existing_by_name[name]
            if match_keys:
                try:
                    existing_keys = json.loads(acc.match_keys or "[]")
                except (TypeError, json.JSONDecodeError):
                    existing_keys = []
                merged_keys = [*existing_keys]
                for key in match_keys:
                    if key not in merged_keys:
                        merged_keys.append(key)
                if merged_keys != existing_keys:
                    acc.match_keys = json.dumps(merged_keys, ensure_ascii=False)
            continue
        session.add(
            Account(
                name=name,
                account_type=account_type,
                sub_type=sub_type,
                currency="CNY",
                opening_balance=Decimal("0"),
                status="active",
                match_keys=json.dumps(match_keys, ensure_ascii=False),
                sort_order=sort_order,
            )
        )
        created += 1
    return created


def seed_projects(session: Session) -> int:
    """幂等地插入项目。返回新建数量。"""
    existing_names = {
        p.name for p in session.scalars(select(Project))
    }
    created = 0
    for name, status in PROJECTS:
        if name in existing_names:
            continue
        session.add(Project(name=name, status=status))
        created += 1
    return created


def _resolve_category_path(session: Session, path: str) -> Category | None:
    """解析 '一级' 或 '一级/二级' 形式的类目路径。"""
    parts = [p.strip() for p in path.split("/") if p.strip()]
    if not parts:
        return None
    top = _get_category(session, parts[0], None)
    if top is None or len(parts) == 1:
        return top
    return _get_category(session, parts[1], top.id)


def seed_category_rules(session: Session) -> int:
    """幂等地插入关键词规则。返回新建数量。"""
    existing_keys = {
        (r.keyword, r.match_field)
        for r in session.scalars(select(CategoryRule))
    }
    created = 0
    for keyword, match_field, target_path, priority, note in CATEGORY_RULES:
        if (keyword, match_field) in existing_keys:
            continue
        target = _resolve_category_path(session, target_path)
        if target is None:
            continue
        session.add(
            CategoryRule(
                keyword=keyword,
                match_field=match_field,
                target_category_id=target.id,
                priority=priority,
                note=note or None,
            )
        )
        created += 1
    return created


def seed_all(session: Session) -> dict[str, int]:
    """执行全部 seed。调用方负责 commit。"""
    cat_count = seed_categories(session)
    session.flush()
    acc_count = seed_accounts(session)
    proj_count = seed_projects(session)
    session.flush()
    rule_count = seed_category_rules(session)
    return {
        "categories": cat_count,
        "accounts": acc_count,
        "projects": proj_count,
        "rules": rule_count,
    }
