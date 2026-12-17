"""Classic D&D 5e built-in module: 《迪利安古墓：暗月骑士团》 (*The Delian Tomb*).

Unabridged, canonical-numbers adaptation of Matt Colville's classic 5e
introductory dungeon *The Delian Tomb* set in the Village of Villane:
- All 7 distinct locations with zero room merging:
  1. ``green_dragon_inn`` (维兰村绿龙酒馆与铁匠铺 — Blacksmith Lars, Martha's 5-item shop)
  2. ``villane_woods_patrol`` (维兰村密林古道与哥布林巡逻队 — 3 SRD Goblins)
  3. ``tomb_exterior`` (迪利安古墓外坡与入口哨兵 — 2 SRD Goblins)
  4. ``offering_room`` (献祭前厅 — 4 SRD Goblins, central bronze brazier, murals, oil barrel)
  5. ``trapped_corridor`` (镰刀陷阱长廊 — DC 12 Perception, DC 10 Thieves' Tools, DC 15 DEX / 1d6 slashing)
  6. ``statue_hall`` (誓言雕像大厅 / 主仪式室 — 1 SRD Bugbear + 1 Goblin Shaman + Bess in iron cage + Riddle & Delian Oath)
  7. ``burial_chamber`` (隐藏石棺墓室 — 6 dormant SRD Skeletons with bludgeoning vulnerability, +1 Goblin-Slayer Longsword, 2 Potions of Healing, ancient scrolls)
- Independent stateful level-3 Ranger AI companion Gregor (格雷戈) with private HO
  and private ``broken_oath_crest`` (never leaked on turn 1).
- 23 rich clues (4 independent core truth clues), 8-tick ``blood_moon_ritual`` clock,
  contextual & fail-forward storylets, and 3 reachable endings.
"""
from __future__ import annotations

from typing import Any

from .schema import ModuleBlueprint

__all__ = ["build_dnd_delian_tomb", "build_delian_tomb_module"]


def _exit(
    to_room_id: str,
    name: str,
    *,
    locked: bool = False,
    key: str | None = None,
    dc: int | None = None,
    description: str = "",
) -> dict[str, Any]:
    return {
        "to_room_id": to_room_id,
        "name": name,
        "locked": locked,
        "lock_key_item_id": key,
        "lock_dc": dc,
        "description": description,
    }


def _obj(
    object_id: str,
    name: str,
    description: str = "",
    *,
    locked: bool = False,
    key: str | None = None,
    dc: int | None = None,
    reveals: str | None = None,
    required: str | None = None,
    yields_item: dict[str, Any] | None = None,
    tags: list[str] | None = None,
    interaction: str | None = None,
) -> dict[str, Any]:
    return {
        "object_id": object_id,
        "name": name,
        "description": description,
        "locked": locked,
        "key_item_id": key,
        "lock_dc": dc,
        "reveals_clue_id": reveals,
        "required_item_id": required,
        "yields_item": dict(yields_item) if yields_item else None,
        "one_shot": True,
        "tags": list(tags or []),
        "interaction_text": interaction,
    }


def _scene(
    room_id: str,
    name: str,
    description: str,
    gm_notes: str,
    exits: list[dict[str, Any]],
    objects: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "room_id": room_id,
        "name": name,
        "description": description,
        "gm_notes": gm_notes,
        "exits": exits,
        "objects": objects,
    }


def _clue(
    clue_id: str,
    title: str,
    summary: str,
    detail: str,
    tier: str,
    room_id: str,
    *,
    is_core: bool = False,
    prereqs: list[str] | None = None,
    required: list[str] | None = None,
    keywords: list[str] | None = None,
    gm_only: bool = True,
) -> dict[str, Any]:
    return {
        "clue_id": clue_id,
        "title": title,
        "summary": summary,
        "detail": detail,
        "tier": tier,
        "is_core": is_core,
        "room_id": room_id,
        "prerequisite_clue_ids": list(prereqs or []),
        "required_items": list(required or []),
        "secret_keywords": list(keywords or []),
        "gm_only": gm_only,
    }


def _shop_item(
    item_id: str,
    name: str,
    description: str,
    price_gold: int,
    *,
    quantity: int = 1,
    item_type: str = "misc",
    effects: dict[str, Any] | None = None,
    consumable: bool = False,
) -> dict[str, Any]:
    return {
        "item_id": item_id,
        "name": name,
        "description": description,
        "price_gold": price_gold,
        "quantity": quantity,
        "item_type": item_type,
        "effects": dict(effects or {}),
        "consumable": consumable,
    }


def _npc(
    npc_id: str,
    name: str,
    role: str,
    description: str,
    room_id: str,
    *,
    attitude: str = "neutral",
    trust: int = 50,
    hp: int = 10,
    max_hp: int | None = None,
    ac: int = 12,
    zone: str = "mid",
    skills: dict[str, Any] | None = None,
    weapons: list[dict[str, Any]] | None = None,
    attack_bonus: int | None = None,
    damage_dice: str | None = None,
    damage_type: str | None = None,
    resistances: list[str] | None = None,
    vulnerabilities: list[str] | None = None,
    immunities: list[str] | None = None,
    secret: str = "",
    secret_keywords: list[str] | None = None,
    dialogue_hooks: list[str] | None = None,
    shop_items: list[dict[str, Any]] | None = None,
    is_shopkeeper: bool = False,
) -> dict[str, Any]:
    return {
        "npc_id": npc_id,
        "name": name,
        "role": role,
        "description": description,
        "room_id": room_id,
        "attitude": attitude,
        "trust": trust,
        "hp": hp,
        "max_hp": max_hp if max_hp is not None else hp,
        "ac": ac,
        "zone": zone,
        "skills": dict(skills or {}),
        "weapons": list(weapons or []),
        "attack_bonus": attack_bonus,
        "damage_dice": damage_dice,
        "damage_type": damage_type,
        "resistances": list(resistances or []),
        "vulnerabilities": list(vulnerabilities or []),
        "immunities": list(immunities or []),
        "secret": secret,
        "secret_keywords": list(secret_keywords or []),
        "dialogue_hooks": list(dialogue_hooks or []),
        "shop_items": list(shop_items or []),
        "is_shopkeeper": is_shopkeeper,
    }


def _goblin_npc(
    npc_id: str,
    name: str,
    role: str,
    description: str,
    room_id: str,
    *,
    zone: str = "mid",
    primary_ranged: bool = False,
    secret: str = "",
    secret_keywords: list[str] | None = None,
    dialogue_hooks: list[str] | None = None,
) -> dict[str, Any]:
    """Build an exact 5e SRD Goblin (AC 15, HP 7, Speed 30, +4 1d6+2, Nimble Escape)."""
    scimitar = {
        "name": "短弯刀（Scimitar）",
        "attack_bonus": 4,
        "damage_dice": "1d6+2",
        "damage_type": "slashing",
    }
    shortbow = {
        "name": "短弓（Shortbow，80/320尺）",
        "attack_bonus": 4,
        "damage_dice": "1d6+2",
        "damage_type": "piercing",
    }
    weapons = [shortbow, scimitar] if primary_ranged else [scimitar, shortbow]
    return _npc(
        npc_id,
        name,
        f"{role}（5e SRD 哥布林：AC 15, HP 7, Speed 30, 灵巧逃脱 Nimble Escape）",
        description,
        room_id,
        attitude="hostile",
        trust=0,
        hp=7,
        max_hp=7,
        ac=15,
        zone=zone,
        skills={"隐匿": 6, "察觉": -1},
        weapons=weapons,
        attack_bonus=4,
        damage_dice="1d6+2",
        damage_type="piercing" if primary_ranged else "slashing",
        secret=secret,
        secret_keywords=secret_keywords,
        dialogue_hooks=dialogue_hooks,
    )


def _skeleton_npc(
    npc_id: str,
    name: str,
    description: str,
    *,
    zone: str = "melee",
    secret: str = "",
    dialogue_hooks: list[str] | None = None,
) -> dict[str, Any]:
    """Build an exact 5e SRD Skeleton (AC 13, HP 13, Shortsword +4 1d6+2, bludgeoning vuln)."""
    return _npc(
        npc_id,
        name,
        "沉眠的迪利安骑士骸骨（5e SRD 骷髅：AC 13, HP 13, Speed 30, 钝击易伤，仅亵渎石棺时苏醒）",
        description,
        "burial_chamber",
        attitude="suspicious",
        trust=35,
        hp=13,
        max_hp=13,
        ac=13,
        zone=zone,
        skills={"察觉": -1},
        weapons=[
            {
                "name": "短剑（Shortsword）",
                "attack_bonus": 4,
                "damage_dice": "1d6+2",
                "damage_type": "piercing",
            },
            {
                "name": "短弓（Shortbow，80/320尺）",
                "attack_bonus": 4,
                "damage_dice": "1d6+2",
                "damage_type": "piercing",
            },
        ],
        attack_bonus=4,
        damage_dice="1d6+2",
        damage_type="piercing",
        vulnerabilities=["bludgeoning"],
        immunities=["poison"],
        secret=secret
        or "迪利安骑士骸骨仅在来客未经起誓而擅自撬棺或亵渎墓室时才会苏醒迎战；若诚挚立下迪利安誓言并出示骑士信物，它们会保持安眠并允许取走团长馈赠。",
        secret_keywords=["钝击易伤骷髅", "起誓不惊动骑士骸骨"],
        dialogue_hooks=dialogue_hooks
        or ["朗诵迪利安骑士誓言向先祖致敬", "若触发战斗优先使用钝击武器利用易伤"],
    )


def _inv(
    item_id: str,
    name: str,
    description: str = "",
    *,
    quantity: int = 1,
    item_type: str = "misc",
    effects: dict[str, Any] | None = None,
    consumable: bool = False,
) -> dict[str, Any]:
    return {
        "item_id": item_id,
        "name": name,
        "description": description,
        "quantity": quantity,
        "item_type": item_type,
        "effects": dict(effects or {}),
        "consumable": consumable,
    }


def _build_rooms() -> list[dict[str, Any]]:
    return [
        _scene(
            "green_dragon_inn",
            "维兰村绿龙酒馆与铁匠铺",
            "壁炉里的松木噼啪作响，麦酒与烤面包香气却驱不散维兰村黄昏的紧张。"
            "木门轰然撞开，满身炉灰、前额带血的铁匠拉尔斯踉跄冲进绿龙酒馆，嘶声恳求冒险者救回被哥布林掳走的女儿贝丝。"
            "酒馆常客们惊愕起身，老板娘玛莎已迅速把补给药水、银刃与弩矢码上橡木吧台。",
            "起点（维兰村绿龙酒馆与铁匠铺）。铁匠拉尔斯(blacksmith_lars)说明女儿贝丝不到一小时前在铁匠铺被哥布林掠走并拖向北面密林的古老丘墓；"
            "老猎户沃尔特(patron_walter)熟悉维兰村风土与北林古道；老板娘玛莎(innkeeper_martha)为真实补给商，"
            "可用 purchase_item 购买治疗药水(5GP)、弩矢20支(1GP)、镀银匕首(8GP)、炼金术士之火(4GP)、火把束(1GP)。",
            [
                _exit(
                    "villane_woods_patrol",
                    "沿北面林间古道追入维兰村密林",
                    description="铁匠铺外泥地上的杂乱爪印与拖拽痕一路向北扎进昏暗橡树林。",
                ),
            ],
            [
                _obj(
                    "goblin_tracks_sign",
                    "铁匠铺外的哥布林足迹与拖拽痕",
                    "翻倒的冷铁砧旁印满十来双尖爪小脚印，其中混着一对格外宽大沉重的毛靴深印。",
                    reveals="clue_goblin_trail",
                    tags=["investigate", "survival", "tracking"],
                    interaction="你俯身细辨泥地足迹：近十只哥布林与一名体格庞大的首领夹着少女贝丝向北奔入维兰村密林，距今不足一小时。",
                ),
                _obj(
                    "villane_chronicle",
                    "壁炉架上的《维兰村旧志》与骑士残卷",
                    "皮面磨损的维兰村编年史夹着一页古老羊皮纸，描绘着举剑立誓的古老骑士团。",
                    reveals="clue_delian_order_legend",
                    tags=["investigate", "history", "truth"],
                    interaction="残卷记载：数世纪前迪利安骑士团（当地亦称暗月誓约骑士）在北林丘陵修筑圣墓，"
                    "团员以‘恪守秩序、讨伐混沌、谨守骑士团之秘’立誓，传闻指挥官石像后方藏着先祖石棺密室。",
                ),
                _obj(
                    "inn_notice_board",
                    "绿龙酒馆的血月星历与林区告示",
                    "告示板上用红粉笔圈出今晚的血月星象，旁边钉着猎户关于北林哥布林聚众的警告。",
                    reveals="clue_blood_moon_deadline",
                    tags=["investigate", "public"],
                    interaction="今晚午夜血月将升至中天——村中老人忧心哥布林萨满必定选在血月当空时献祭人质，时间分秒必争。",
                ),
            ],
        ),
        _scene(
            "villane_woods_patrol",
            "维兰村密林古道与哥布林巡逻队",
            "暮色吞没高耸的古橡林与野猪林小径，枯叶在冷风里沙沙作响。"
            "前方林道转弯处，三名披着破皮甲、背负圆盾与短弓的哥布林巡逻兵正低声叽咕着巡视归路，"
            "路旁荆棘灌木齐腰处飘着一截格外显眼的蓝色发带。",
            "森林巡逻遭遇（Canonical 3 Goblins）：3 名哥布林巡逻兵(goblin_patrol_1/2/3)，"
            "严格 5e SRD 哥布林数据：AC 15, HP 7, Speed 30, 短弯刀/短弓 +4, 1d6+2 挥砍/穿刺, 灵巧逃脱(Nimble Escape 附赠撤离/躲藏)。"
            "可借密林隐匿埋伏(隐匿 DC 12)或直接开战；若放任巡逻兵逃入丘坡，可能惊动古墓入口哨兵。",
            [
                _exit("green_dragon_inn", "沿林间古道返回维兰村绿龙酒馆与铁匠铺"),
                _exit(
                    "tomb_exterior",
                    "循爪印与蓝发带登上迪利安古墓外坡",
                    description="林间足迹汇向北面一座苔藓密布的古老土丘，山坡隐约飘来呛人的烟味。",
                ),
            ],
            [
                _obj(
                    "bess_blue_ribbon",
                    "荆棘丛上刻意系留的蓝丝带",
                    "灌木齐腰高度缠着一截撕下的蓝色发带，打着活结指向北面土丘。",
                    reveals="clue_bess_blue_ribbon",
                    tags=["investigate", "perception", "tracking"],
                    interaction="这是铁匠女儿贝丝的发带！机灵的姑娘在被押送途中刻意扯下路标，证实她还活着且正被押往北坡古墓。",
                ),
                _obj(
                    "woodland_goblin_tracks",
                    "通往古墓土丘的泥泞足迹",
                    "松软腐叶上留着少女布鞋的拖痕与整齐指向北坡的哥布林爪印。",
                    reveals="clue_tomb_hill_tracks",
                    tags=["investigate", "survival", "tracking"],
                    interaction="足迹清清楚楚通往林坡深处一座半埋在土丘里的古代石墓，沿途还能闻到淡淡的兽油烟味。",
                ),
                _obj(
                    "patrol_campfire_scraps",
                    "巡逻队丢弃的兽骨与粗绘木片",
                    "林边树桩旁散落着啃剩的肉干和一块被匕首刻出歪扭记号的桦木片。",
                    reveals="clue_patrol_alert_chain",
                    tags=["investigate", "tactical"],
                    interaction="木片上的哥布林记号标着坡口有两名守门哨兵、古墓第一厅驻着四名同伙，最深处是大个子首领和萨满。",
                ),
            ],
        ),
        _scene(
            "tomb_exterior",
            "迪利安古墓外坡与入口哨兵",
            "密林在此豁然裂开一片荒凉土丘。风化斑驳的古代石门框半陷在草坡中，覆盖厚重苔藓的石阶向下切入幽暗地底。"
            "一股混杂焦油与湿木的青烟正从墓穴深处袅袅飘出，两名懒散的哥布林入口哨兵蹲在石阶两侧磨刀扯皮。",
            "古墓入口外坡遭遇（Canonical 2 Goblins）：2 名哥布林入口哨兵(goblin_guard_1/2)，"
            "严格 5e SRD 哥布林数据：AC 15, HP 7, Speed 30, 短弯刀/短弓 +4, 1d6+2 挥砍/穿刺, 灵巧逃脱(Nimble Escape)。"
            "他们正分神拌嘴，玩家可借灌木与石阶潜行突袭（隐匿对抗被动察觉 9）；若有人逃下石阶，会立刻惊动献祭前厅的 4 名哥布林！",
            [
                _exit("villane_woods_patrol", "退回维兰村密林古道"),
                _exit(
                    "offering_room",
                    "走下苔藓覆满的古墓石阶步入献祭前厅",
                    description="石阶湿滑幽深，下方传来青铜火盆的噼啪声与几名哥布林的尖笑争吵。",
                ),
            ],
            [
                _obj(
                    "mossy_stone_steps",
                    "苔藓石阶与墓内飘出的火盆烟气",
                    "青苔与枯藤半掩着通向地下的宽石阶，微弱橘红火光在阶底晃动，烟气里夹着刺鼻火油味。",
                    reveals="clue_brazier_smoke_voices",
                    tags=["investigate", "perception", "stealth"],
                    interaction="你伏在石阶上口倾听：下方前厅里至少有四只哥布林围着中央火盆喧哗，更深处隐约传来诡异的咒语吟诵。",
                ),
                _obj(
                    "goblin_sentry_slate",
                    "入口哨兵丢弃的炭笔石板",
                    "石阶旁的碎岩上用炭条歪歪斜斜画着一条长廊和挥落的铁镰刀。",
                    reveals="clue_sentry_trap_warning",
                    tags=["investigate", "tactical"],
                    interaction="粗陋涂鸦警告哥布林自己：‘过了火盆厅，中间走廊石板会弹刀！贴边跳过去！萨满和熊老大在雕像厅看人质。’",
                ),
                _obj(
                    "weathered_lintel_crest",
                    "风化的古墓门楣骑士纹章",
                    "石门横梁上雕着一柄立于新月与盾牌之间的古剑浮雕，虽历数百年风雨仍清晰可辨。",
                    reveals="clue_exterior_order_crest",
                    tags=["investigate", "history", "companion"],
                    interaction="古墓门楣刻着迪利安骑士团的古老徽记；并肩而立的游侠格雷戈呼吸微微一顿，左手下意识按向胸前衣襟。",
                ),
            ],
        ),
        _scene(
            "offering_room",
            "献祭前厅",
            "拾级而下，眼前是一座方正高阔的古石前厅。厅中央的巨大青铜火盆燃着呛人的油脂火苗，火光在四壁斑驳的古老壁画上剧烈跳动——"
            "画中披甲的迪利安骑士正举剑讨伐混沌魔物。四名哥布林正围着火盆与两只渗油木桶扎营喧闹，四根粗大刻纹石柱撑起阴暗穹顶。",
            "献祭前厅遭遇（Canonical Area 1 — 4 Goblins）：4 名哥布林(goblin_offering_1/2/3/4)，"
            "严格 5e SRD 哥布林数据：AC 15, HP 7, Speed 30, 短弯刀/短弓 +4, 1d6+2 挥砍/穿刺, 灵巧逃脱(Nimble Escape)。"
            "中央青铜火盆照明全厅；四根石柱提供半身掩体；柱脚火油木桶(oil_barrel)可用火焰/火把/炼金术士之火引爆（20尺范围 2d6 火焰伤害，敏捷豁免 DC 12 减半）。"
            "壁画(delian_chaos_murals)为第二条独立核心真相线索！",
            [
                _exit("tomb_exterior", "沿苔藓石阶退回迪利安古墓外坡"),
                _exit(
                    "trapped_corridor",
                    "穿过北侧拱门进入镰刀陷阱长廊",
                    description="北墙拱门后是一条阴冷狭窄的暗石长廊，地面石砖隐约有些许高低不平。",
                ),
            ],
            [
                _obj(
                    "central_bronze_brazier",
                    "中央青铜火盆",
                    "三足古铜祭盆原本用于焚香致敬迪利安骑士，如今被哥布林塞满焦木、兽油与暗红草药。",
                    reveals="clue_brazier_ritual_herbs",
                    tags=["investigate", "religion", "fire"],
                    interaction="火盆里混烧着血棘草与黑油脂，显然哥布林萨满正在更深处筹备血月献祭仪式。",
                ),
                _obj(
                    "delian_chaos_murals",
                    "迪利安骑士讨伐混沌的古老壁画",
                    "前厅四壁绘满庄严壁画：骑士们挥剑驱散混沌狂潮，随后在指挥官石像前单膝跪地宣誓。",
                    reveals="clue_offering_murals_truth",
                    tags=["investigate", "history", "truth"],
                    interaction="壁画下方的古通用语铭文清晰记录着迪利安誓言：‘我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘’，"
                    "最后一幅画更描绘着骑士石像后的石壁悄然滑开，露出一间安放石棺的秘密墓室。",
                ),
                _obj(
                    "oil_barrel",
                    "哥布林掠夺的火油木桶",
                    "两只开裂的松木桶靠在石柱脚下，黑亮刺鼻的火油在青石板上渗出大片油渍。",
                    reveals="clue_oil_barrel_tactic",
                    tags=["tactical", "hazard", "fire", "athletics_stunt"],
                    interaction="只要一星火把火星、火箭或炼金术士之火即可瞬间引爆火油桶，对周围 20 尺内聚集的哥布林造成 2d6 火焰伤害（敏捷豁免 DC 12 减半）！",
                ),
                _obj(
                    "carved_pillars",
                    "镌刻骑士纹章的石柱掩体",
                    "四根厚重石柱既能挡住哥布林短弓冷箭，柱身浮雕的断裂新月剑盾纹章也格外清晰。",
                    reveals="clue_gregor_crest_match",
                    tags=["tactical", "cover", "companion"],
                    interaction="你凝视石柱上古老的骑士团徽记时，察觉游侠格雷戈指节发白地按紧胸口内袋，显然与这座古墓有着难以言说的家族渊源。",
                ),
            ],
        ),
        _scene(
            "trapped_corridor",
            "镰刀陷阱长廊",
            "北侧拱门之后是一条仅容两人并行的阴暗石廊，冷风从前方门缝里灌入，带着血腥与祭坛香火味。"
            "长廊中段地面有几块青石板比两侧微微高出一指，左右石壁在齐腰高度各留着一道狭窄的黑色长槽，"
            "墙面斑驳处刻着一段历经风化的迪利安古碑铭文。",
            "经典陷阱长廊（Canonical Area 2 — Scythe Trap）！严格遵守原版数值："
            "1）感知（察觉）DC 12 发现地面压板机关与壁槽暗镰；"
            "2）敏捷（盗贼工具）DC 10 拆除卡死机关（亦可凭观察或敏捷跃过）；"
            "3）若踩中压力板触发巨镰，目标须进行敏捷豁免 DC 15，失败承受 1d6 挥砍伤害（成功闪避），"
            "且钢铁破空的脆响可能惊动前方誓言雕像大厅的敌人！风化铭文(weathered_inscription)为第三条独立核心真相线索。",
            [
                _exit("offering_room", "退回献祭前厅"),
                _exit(
                    "statue_hall",
                    "推开长廊尽头的石门进入誓言雕像大厅",
                    description="厚重石门虚掩着，门缝透出跳动的祭坛火光、哥布林萨满的尖声吟唱与少女的哭喊。",
                ),
            ],
            [
                _obj(
                    "scythe_trap",
                    "压力板镰刀陷阱",
                    "长廊中央几块微凸的青石板连着壁槽内的配重暗镰，石砖边缘留着新鲜刮痕与干涸血渍。",
                    reveals="clue_scythe_trap_trigger",
                    tags=["trap", "hazard", "perception", "thieves_tools"],
                    interaction="仔细检视（感知/察觉 DC 12）即可辨清压力板与壁槽镰刃的联动机关："
                    "用盗贼工具或铁钉卡死配重仅需敏捷（盗贼工具）DC 10；若贸然踏上触发巨镰，需过敏捷豁免 DC 15，否则承受 1d6 挥砍伤害！",
                ),
                _obj(
                    "weathered_inscription",
                    "风化的迪利安骑士长廊铭文",
                    "石廊西壁一处拱龛刻着斑驳古通用语文字与单膝持剑骑士浮雕，字迹被岁月磨蚀却仍可通读。",
                    reveals="clue_corridor_inscription_truth",
                    tags=["investigate", "history", "truth"],
                    interaction="铭文写道：‘入圣厅者须铭记谜题之语——“若要信守此物，必先将它予我”。"
                    "答以“誓言”并起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘，方得开启指挥官像后的先祖石棺墓室。’",
                ),
                _obj(
                    "corridor_blood_tracks",
                    "通往雕像大厅的巨靴足迹与血渍",
                    "长廊边缘绕开压板的石砖上留着一双特大号毛靴印、一串沾着红灰的赤脚印与微弱滴血。",
                    reveals="clue_statue_hall_enemies",
                    tags=["investigate", "survival"],
                    interaction="敌人显然熟知压板位置，全部贴着墙边走过；前方大厅内正蹲守着一名体格魁梧的熊地精首领与一名哥布林萨满。",
                ),
            ],
        ),
        _scene(
            "statue_hall",
            "誓言雕像大厅（主仪式室）",
            "穹顶高耸的主仪式室被火盆映得猩红。北端矗立着一尊披甲持剑的迪利安骑士指挥官巨像，基座刻满古老谜题与誓词；"
            "雕像前的染血石祭坛旁摆着一只粗铁牢笼，铁匠拉尔斯的女儿贝丝正蜷缩在笼中颤抖呼救。"
            "一名身高七尺、挥舞重型钉头锤的凶悍熊地精首领横在祭坛前，披挂骨饰的哥布林萨满高举法杖吟诵着血月咒文。",
            "主仪式室 Boss 战（Canonical Area 3 — Boss Room）！"
            "敌人：1 名熊地精首领 bugbear_boss（5e SRD：AC 16, HP 27, Speed 30, 钉头锤 Morningstar +4, 2d8+2 穿刺, 蛮力 Brute, 偷袭突击 Surprise Attack +2d6）"
            "+ 1 名哥布林萨满 goblin_shaman（AC 13, HP 14, 法术：圣火术 Sacred Flame / 祝福术 Bless / 疗伤术 Cure Wounds / 曳光弹 Guiding Bolt）。"
            "人质贝丝(blacksmith_bess)被锁在祭坛旁的铁笼(bess_iron_cage)内——击败/驱散敌人并开笼救出贝丝设 set_flag: bess_rescued=true（护送回村即达普通结局）。"
            "指挥官石像(commander_statue)刻有原版谜题：‘若要信守此物，必先将它予我’（答案：誓言）及迪利安誓言：‘我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘’。"
            "答出谜题并朗诵誓言（或嵌入格雷戈的骑士断徽 broken_oath_crest）即可开启雕像背后暗门 door_crypt 通往隐藏石棺墓室 burial_chamber！",
            [
                _exit("trapped_corridor", "退回镰刀陷阱长廊"),
                _exit(
                    "burial_chamber",
                    "雕像背后的秘密暗门（通往隐藏石棺墓室）",
                    locked=True,
                    key="broken_oath_crest",
                    dc=15,
                    description="藏在迪利安指挥官雕像背后的隐藏石门；答出谜题朗诵完整迪利安誓言，或将半枚骑士断徽嵌入基座凹槽即可滑开。",
                ),
            ],
            [
                _obj(
                    "commander_statue",
                    "迪利安指挥官石像与誓言谜题铭文",
                    "威严的石雕骑士双手拄剑而立，基座正面镌刻着一道古老谜题与庄严誓词，侧面暗藏一枚半月形凹槽。",
                    reveals="clue_statue_riddle_oath",
                    tags=["investigate", "truth", "puzzle", "religion"],
                    interaction="基座清晰刻着谜题：‘若要信守此物，必先将它予我。’（答案：誓言）"
                    "下方镌刻着迪利安骑士团誓言：‘我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘。’"
                    "当你在石像前庄严诵出此誓或嵌入匹配骑士断徽，雕像背后的隐藏暗门 door_crypt 便会隆隆滑开！",
                ),
                _obj(
                    "door_crypt",
                    "雕像背后的秘密石门",
                    "指挥官雕像后方石壁藏着一道近乎无缝的石门轮廓，微凉古风正从门缝深处渗出。",
                    locked=True,
                    key="broken_oath_crest",
                    dc=15,
                    reveals="clue_crypt_door_seam",
                    tags=["door", "hidden", "key", "mechanism"],
                    interaction="在石像前答出‘誓言’并朗诵迪利安誓词（宗教/历史 DC 15），或将半枚骑士断徽嵌入凹槽，石门便会无声滑开，露出通往隐藏石棺墓室的通道。",
                ),
                _obj(
                    "bess_iron_cage",
                    "祭坛旁的铁笼（关押着贝丝）",
                    "生锈的粗铁牢笼锁在染血祭坛一侧，挂着一把沉重铁锁，铁匠拉尔斯的女儿贝丝正隔着栏杆焦急望向你们。",
                    reveals="clue_bess_cage_rescue",
                    tags=["rescue", "npc", "ending"],
                    interaction="击败熊地精首领与哥布林萨满后，从萨满腰间取下铁笼钥匙（或以盗贼工具 DC 12 撬锁/强力砸锁）即可安全救出贝丝！",
                ),
            ],
        ),
        _scene(
            "burial_chamber",
            "隐藏石棺墓室",
            "踏入雕像背后的秘密暗门，尘封数百年的寒意扑面而来。微弱银光映照着六具沿壁整齐排列的迪利安骑士石棺，"
            "每一具棺盖上都雕着持剑骑士浮雕；墓室最深处矗立着更为华美的骑士团长石棺，棺盖旁安放着密封圣匣与铅封卷轴筒。"
            "空气庄严肃穆，六具沉眠的披甲骑士骸骨静卧棺中，宛如仍在默默注视闯入圣墓的生者。",
            "隐藏石棺墓室（Canonical Area 4 — Secret Crypt）！"
            "严格遵守原版机制：室内安放 6 名沉眠的迪利安骑士骸骨(delian_skeleton_1..6)，5e SRD 骷髅数据："
            "AC 13, HP 13, Speed 30, 短剑 Shortsword +4, 1d6+2 穿刺, 易伤：钝击(vulnerabilities=['bludgeoning']), 免疫：毒素。"
            "关键原则：6 名骸骨仅在来客未起誓而亵渎/盗掘石棺时才会苏醒战斗！"
            "若队伍在雕像前或墓室内诚挚恪守迪利安誓言（‘我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘’），"
            "且/或格雷戈坦白交出断徽向先祖致敬，6 名骑士骸骨会安静安息（或颔首致礼），"
            "先祖英灵首肯你们取走团长石棺内的斩哥布林魔法长剑 +1(goblin_slayer_longsword)、2 瓶治疗药水(crypt_healing_potions)与古老卷轴(delian_oath_scrolls)，"
            "设 set_flag: oath_honored=true 达成真结局！",
            [
                _exit("statue_hall", "走出隐藏石棺墓室返回誓言雕像大厅"),
            ],
            [
                _obj(
                    "commander_sarcophagus",
                    "迪利安骑士团长石棺（斩哥布林魔法长剑 +1）",
                    "墓室正中大理石棺盖镌刻着历代团长铭文，一柄泛着清冷微光的魔法长剑静卧于团长双掌之上。",
                    reveals="clue_commander_sarcophagus_oath",
                    yields_item={
                        "item_id": "goblin_slayer_longsword",
                        "name": "斩哥布林魔法长剑 +1",
                        "description": "迪利安骑士团长遗留的魔法长剑（+1 命中与伤害，1d8+1 挥砍；靠近哥布林类生物时剑刃散发幽蓝微光，对哥布林类额外造成 +1d6 伤害）。",
                        "item_type": "weapon",
                        "effects": {
                            "damage_dice": "1d8+1",
                            "damage_type": "slashing",
                            "attack_bonus": 1,
                            "bonus_vs_goblinoid": "1d6",
                            "magical": True,
                            "glows_near_goblins": True,
                        },
                    },
                    tags=["takeable", "weapon", "ritual", "ending"],
                    interaction="以诚挚的迪利安誓言与救人义举告慰先祖后，你恭敬托起斩哥布林魔法长剑 +1(goblin_slayer_longsword)，"
                    "剑身顿绽清澈微光——若未经立誓贸然盗取，六具骑士石棺内的骸骨将立刻破棺苏醒！",
                ),
                _obj(
                    "knight_healing_potions",
                    "骑士团治疗药水圣匣（2 瓶治疗药水）",
                    "团长石棺脚下摆放着一只银扣橡木圣匣，绒布内衬里整齐封存着两瓶晶莹赤红的治疗药水。",
                    reveals="clue_crypt_potions_cache",
                    yields_item={
                        "item_id": "crypt_healing_potions",
                        "name": "治疗药水（2 瓶）",
                        "description": "迪利安骑士团封存的两瓶标准治疗药水（Potions of Healing），每瓶饮下恢复 2d4+2 HP。",
                        "quantity": 2,
                        "item_type": "potion",
                        "effects": {"healing_dice": "2d4+2"},
                        "consumable": True,
                    },
                    tags=["takeable", "potion"],
                    interaction="你打开圣匣，取出两瓶保存完好的治疗药水（每瓶恢复 2d4+2 HP）。",
                ),
                _obj(
                    "delian_ancient_scrolls",
                    "迪利安骑士团古老卷轴筒",
                    "一只刻着秩序徽记的铅封圆筒斜倚在石棺底座旁，内藏法术羊皮卷与古老团史名册。",
                    reveals="clue_delian_scrolls_legacy",
                    yields_item={
                        "item_id": "delian_oath_scrolls",
                        "name": "迪利安古老卷轴（防护善恶与祝福术卷轴）",
                        "description": "封存于铅筒中的古代神圣法术卷轴（含防护善恶与祝福术）及迪利安骑士团历史纪要。",
                        "item_type": "scroll",
                        "effects": {"spells": ["Protection from Evil and Good", "Bless"]},
                        "consumable": True,
                    },
                    tags=["takeable", "scroll", "history"],
                    interaction="展开古老卷轴：除两份神圣法术卷轴外，团史附页还记录着百年前一名骑士蒙冤离团的旧案——此刻终于得以昭雪。",
                ),
                _obj(
                    "knight_sarcophagi_row",
                    "六具迪利安骑士石棺阵列",
                    "墓室左右各列三具风化石棺，棺身刻着‘誓者安眠，盗者伏诛’的古语警句，隐约可感骨骼间潜伏的古旧魔力。",
                    reveals="clue_skeleton_oath_protocol",
                    tags=["investigate", "religion", "tactical"],
                    interaction="六具石棺内安息着六位迪利安骑士的骸骨；只要恪守骑士誓言绝不亵渎遗骸，他们便安然长眠；若强行盗墓引发苏醒，骸骨惧怕钝击（钝击易伤）。",
                ),
            ],
        ),
    ]


def _build_clues() -> list[dict[str, Any]]:
    return [
        _clue(
            "clue_goblin_trail",
            "铁匠铺外的哥布林爪印与巨型毛靴深印",
            "一群哥布林不到一小时前闯入铁匠拉尔斯的铁匠铺掳走贝丝，沿北面密林古道逃向古老丘墓。",
            "足迹显示约有十名哥布林同行，其中混杂着一双格外宽大沉重的熊地精靴印，表明真正主谋并非普通哥布林。",
            "surface",
            "green_dragon_inn",
            keywords=["铁匠拉尔斯女儿贝丝被掳", "哥布林与熊地精足迹"],
        ),
        _clue(
            "clue_delian_order_legend",
            "《维兰村旧志》迪利安骑士团传说",
            "核心真相一：北林丘陵的迪利安古墓建于数世纪前，迪利安骑士团在指挥官雕像背后修建了以誓言开启的隐藏石棺墓室。",
            "旧志记载迪利安誓言的核心在于‘恪守秩序、讨伐混沌、谨守迪利安骑士团之秘’，唯诚挚立誓者可得见团长石棺。",
            "truth",
            "green_dragon_inn",
            is_core=True,
            keywords=["迪利安骑士团誓言传说", "雕像后隐藏石棺墓室"],
        ),
        _clue(
            "clue_blood_moon_deadline",
            "血月献祭的午夜死线",
            "今晚午夜血月升至中天，哥布林萨满企图在迪利安古墓深处以贝丝为祭品完成仪式。",
            "若在血月献祭倒计时走满 8 格前未能救出贝丝，仪式将不可逆转地完成并引发灾难。",
            "surface",
            "green_dragon_inn",
            keywords=["午夜血月献祭", "倒计时死线"],
        ),
        _clue(
            "clue_bess_blue_ribbon",
            "密林荆棘上的贝丝蓝丝带",
            "贝丝被押往古墓途中机智撕下蓝色发带系在灌木棘刺上，清楚标明她还活着且正被押向北坡古墓。",
            "丝带系结新鲜且指向土丘方向，沿着蓝丝带即可直抵迪利安古墓外坡入口。",
            "surface",
            "villane_woods_patrol",
            keywords=["贝丝蓝丝带路标", "人质尚在古墓"],
        ),
        _clue(
            "clue_tomb_hill_tracks",
            "通往古墓土丘的泥泞拖拽痕",
            "腐叶泥地上清晰印着少女布鞋的拖痕与哥布林巡逻队往返土丘的踩踏足迹。",
            "顺着足迹翻过前方林坡便能看见半陷在山丘里的迪利安古墓石门，顺风还能闻见墓内火盆烟气。",
            "surface",
            "villane_woods_patrol",
            keywords=["古墓土丘足迹", "拖痕直指入口"],
        ),
        _clue(
            "clue_patrol_alert_chain",
            "哥布林巡逻队的布防记号木片",
            "巡逻队丢弃的木片暴露了哥布林全线布防：林道 3 名巡逻兵、墓口 2 名哨兵、前厅 4 名驻守兵，深处由熊地精首领与萨满坐镇。",
            "若能在入口外坡迅速制服 2 名哨兵而不放跑报信者，就能抢得奇袭献祭前厅的先机。",
            "deep",
            "villane_woods_patrol",
            keywords=["3巡逻2哨兵4前厅布防", "防止哨兵报信"],
        ),
        _clue(
            "clue_brazier_smoke_voices",
            "石阶烟气与献祭前厅的哥布林喧闹",
            "苔藓石阶下方飘出混杂火油味的青烟，四名哥布林正围着中央青铜火盆吵嚷分赃。",
            "借石阶阴影潜行接近可看清前厅内的石柱掩体与火油桶位置，占据先手优势。",
            "surface",
            "tomb_exterior",
            keywords=["前厅中央青铜火盆", "四名哥布林喧闹"],
        ),
        _clue(
            "clue_sentry_trap_warning",
            "入口哨兵石板上的镰刀陷阱涂鸦",
            "哨兵的炭笔涂鸦清楚写着前厅后的狭窄长廊设有压板镰刀陷阱，哥布林自己都要贴墙跳过。",
            "涂鸦还画着深处雕像大厅里的铁笼人质、大个子熊地精与持杖萨满。",
            "surface",
            "tomb_exterior",
            keywords=["长廊压板镰刀涂鸦", "贴墙绕过陷阱"],
        ),
        _clue(
            "clue_exterior_order_crest",
            "古墓门楣的迪利安骑士徽记与格雷戈的异样",
            "门楣风化浮雕上的骑士团徽记让游侠格雷戈瞬间僵住，手掌下意识按紧了胸前内袋。",
            "格雷戈显然对迪利安骑士团怀有隐秘心事，随着探索深入与信任提升，他终会吐露真相。",
            "deep",
            "tomb_exterior",
            keywords=["门楣骑士团纹章", "格雷戈神色异样"],
        ),
        _clue(
            "clue_brazier_ritual_herbs",
            "青铜火盆中的血棘草与祭祀黑油",
            "献祭前厅中央青铜火盆焚烧着血棘草与油脂，证实哥布林萨满正于内厅加速举行血月仪式。",
            "前厅原本是迪利安骑士向先祖致敬焚香之所，如今被哥布林亵渎当作宿营地。",
            "surface",
            "offering_room",
            keywords=["青铜火盆血棘草", "萨满血月仪式"],
        ),
        _clue(
            "clue_offering_murals_truth",
            "献祭前厅壁画上的迪利安骑士誓言",
            "核心真相二：前厅古老壁画铭刻着完整迪利安誓言‘我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘’，并绘出指挥官石像后的隐藏石棺墓室。",
            "壁画还表明石棺密室的沉眠骑士只会接纳恪守誓言的义士，绝不容忍贪婪亵渎者。",
            "truth",
            "offering_room",
            is_core=True,
            keywords=["我起誓恪守秩序讨伐混沌", "壁画揭示石像后密室"],
        ),
        _clue(
            "clue_oil_barrel_tactic",
            "献祭前厅的渗漏火油木桶",
            "两只渗油木桶紧邻前厅石柱与中央火盆，一星火把火星或炼金术士之火就能瞬间引爆。",
            "引爆火油桶可对 20 尺范围内聚集的哥布林造成 2d6 火焰伤害（敏捷豁免 DC 12 减半），是最省力的清场战术。",
            "surface",
            "offering_room",
            keywords=["引爆火油木桶", "2d6火焰范围战术"],
        ),
        _clue(
            "clue_gregor_crest_match",
            "石柱断徽与格雷戈的家族隐秘",
            "前厅石柱浮雕与格雷戈贴身隐匿的旧物纹样如出一辙；信任度 >= 60 时，他会坦白家族与迪利安骑士团的渊源并交出暗月断徽。",
            "格雷戈的暗月断徽不仅能直接嵌入雕像基座开启暗门 door_crypt，更能告慰石棺墓室中的先祖骑士。",
            "deep",
            "offering_room",
            keywords=["格雷戈暗月断徽", "信任60坦白交出"],
        ),
        _clue(
            "clue_scythe_trap_trigger",
            "镰刀陷阱长廊压力板机关（DC 12 / 10 / 15）",
            "长廊中段微凸青石板连着壁槽暗镰：感知（察觉）DC 12 发现，敏捷（盗贼工具）DC 10 拆除；触发需敏捷豁免 DC 15，失败受 1d6 挥砍伤害。",
            "拆除或贴墙跨过压板不仅能避免 1d6 挥砍伤害，还能避免铁镰巨响提前惊动主仪式室的熊地精首领与哥布林萨满。",
            "surface",
            "trapped_corridor",
            keywords=["察觉DC12发现压板", "盗贼工具DC10拆除", "敏捷豁免DC15受1d6挥砍"],
        ),
        _clue(
            "clue_corridor_inscription_truth",
            "风化的长廊谜题与誓言铭文",
            "核心真相三：长廊壁刻记着迪利安谜题‘若要信守此物，必先将它予我’（答案：誓言），并明示唯起誓者可开雕像后隐藏墓室。",
            "铭文完整对应主仪式室指挥官石像机关：答出‘誓言’并朗诵‘我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘’即可开启暗门。",
            "truth",
            "trapped_corridor",
            is_core=True,
            keywords=["若要信守此物必先将它予我", "答案誓言", "长廊迪利安铭文"],
        ),
        _clue(
            "clue_statue_hall_enemies",
            "长廊边缘足迹与主仪式室敌情",
            "绕过压板的巨大靴印与赤脚灰印证实主仪式室内守着 1 名凶悍熊地精首领与 1 名施法哥布林萨满。",
            "熊地精拥有蛮力（钉头锤 2d8+2）与偷袭突击（+2d6），萨满掌握圣火术、祝福术、疗伤术与曳光弹；切忌被熊地精先手突袭！",
            "deep",
            "trapped_corridor",
            keywords=["熊地精首领与哥布林萨满", "防备熊地精偷袭突击"],
        ),
        _clue(
            "clue_statue_riddle_oath",
            "指挥官石像的经典谜题与迪利安誓言",
            "核心真相四：石像基座刻着谜题‘若要信守此物，必先将它予我’（答案：誓言）及迪利安誓言‘我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘’。",
            "答出谜题‘誓言’并庄严朗诵完整迪利安誓言（或嵌入格雷戈的暗月断徽），即可触发石像后暗门 door_crypt 滑开，进入隐藏石棺墓室。",
            "truth",
            "statue_hall",
            is_core=True,
            keywords=["若要信守此物必先将它予我", "我起誓恪守秩序讨伐混沌谨守迪利安骑士团之秘"],
        ),
        _clue(
            "clue_crypt_door_seam",
            "指挥官石像背后的秘密暗门接缝",
            "高大骑士雕像后方的石壁暗藏可滑开的秘密石门 door_crypt，石缝间渗出清冽寒气与微光。",
            "朗诵迪利安誓言（宗教/历史 DC 15）或嵌入格雷戈私藏的暗月断徽（broken_oath_crest）均可无声推开暗门。",
            "deep",
            "statue_hall",
            keywords=["雕像背后暗门door_crypt", "誓言或断徽开启"],
        ),
        _clue(
            "clue_bess_cage_rescue",
            "祭坛旁铁笼中被困的贝丝",
            "铁匠拉尔斯的女儿贝丝被反锁在祭坛边的粗铁笼中，虽受惊但安然无恙；钥匙挂在哥布林萨满腰间。",
            "击溃熊地精首领与哥布林萨满后用萨满钥匙（或盗贼工具 DC 12）打开铁笼即可救出贝丝（set_flag: bess_rescued=true）。",
            "deep",
            "statue_hall",
            keywords=["铁笼中的贝丝", "萨满携带铁笼钥匙"],
        ),
        _clue(
            "clue_commander_sarcophagus_oath",
            "团长石棺与斩哥布林魔法长剑 +1",
            "墓室正中迪利安骑士团长石棺珍藏着斩哥布林魔法长剑 +1（对哥布林类额外 +1d6 伤害并微光）；诚挚立誓即可获赐此剑。",
            "与格雷戈一同以迪利安誓言与暗月断徽告慰先祖后，六位沉眠骑士安然受礼，格雷戈家族百年污名得以洗雪（set_flag: oath_honored=true）。",
            "deep",
            "burial_chamber",
            keywords=["斩哥布林魔法长剑+1", "对哥布林额外+1d6并微光", "安抚先祖洗雪污名"],
        ),
        _clue(
            "clue_crypt_potions_cache",
            "骑士团圣匣中的两瓶治疗药水",
            "团长石棺脚下的银扣圣匣封存着 2 瓶标准治疗药水（每瓶恢复 2d4+2 HP），是留给守誓义士的补给。",
            "若在未立誓情况下贸然撬匣掠夺，会立刻惊醒两侧石棺中的六名迪利安骑士骸骨。",
            "surface",
            "burial_chamber",
            keywords=["2瓶治疗药水", "守誓者圣匣补给"],
        ),
        _clue(
            "clue_delian_scrolls_legacy",
            "铅封卷轴筒中的古代法术卷轴与团史",
            "古老铅筒保存着防护善恶与祝福术法术卷轴，以及记载格雷戈先祖蒙冤离团旧案的迪利安骑士团历史名录。",
            "这份原始团史为格雷戈的家族彻底平反，也印证了迪利安骑士团恪守秩序、讨伐混沌的百年传承。",
            "deep",
            "burial_chamber",
            keywords=["古代法术卷轴", "迪利安骑士团史平反"],
        ),
        _clue(
            "clue_skeleton_oath_protocol",
            "六具沉眠迪利安骑士骸骨的苏醒戒律",
            "墓室两侧石棺中沉眠着 6 名迪利安骑士骸骨（AC 13, HP 13, 短剑 +4 1d6+2, 钝击易伤）；只有未起誓而亵渎盗掘才会令其苏醒。",
            "恪守迪利安誓言可全程和平取得团长馈赠；若不慎触发战斗，切记骷髅对钝击伤害易伤（双倍伤害）且免疫毒素。",
            "deep",
            "burial_chamber",
            keywords=["6名迪利安骑士骸骨", "仅亵渎盗掘时苏醒", "钝击易伤"],
        ),
    ]


def _build_npcs() -> list[dict[str, Any]]:
    return [
        # --- Room 1: green_dragon_inn (Villane Village) ---
        _npc(
            "blacksmith_lars",
            "铁匠拉尔斯",
            "维兰村铁匠（委托人）",
            "臂膀粗壮、满身炉灰、前额擦伤渗血的维兰村铁匠拉尔斯紧握冷铁锻锤，声音沙哑地恳求你们在午夜血月前救回被哥布林掳走的女儿贝丝。",
            "green_dragon_inn",
            attitude="friendly",
            trust=75,
            hp=14,
            max_hp=14,
            ac=11,
            skills={"运动": 4, "锻造": 5, "察觉": 2},
            secret="拉尔斯祖父辈口口相传北林的迪利安古墓藏着一柄能克制哥布林的魔法宝剑，但数百年来谁也没能解开指挥官雕像上的誓言谜题。",
            secret_keywords=["铁匠拉尔斯求助", "古墓魔法长剑传说"],
            dialogue_hooks=["询问哥布林袭击铁匠铺的经过与逃跑方向", "打听北面森林里迪利安古墓的古老传说"],
        ),
        _npc(
            "innkeeper_martha",
            "玛莎",
            "绿龙酒馆老板娘兼补给商",
            "干练爽朗的老板娘把治疗药水、弩矢、镀银匕首、炼金术士之火与火把束整齐码上木吧台，愿意以平价支援营救贝丝的冒险者。",
            "green_dragon_inn",
            attitude="friendly",
            trust=70,
            hp=10,
            max_hp=10,
            ac=11,
            skills={"游说": 4, "洞悉": 4, "察觉": 3},
            secret="她曾看见游侠格雷戈在酒馆角落反复擦拭一枚断裂的银质骑士徽记，神情凝重而克制。",
            secret_keywords=["格雷戈擦拭断裂徽记"],
            dialogue_hooks=["采购治疗药水、弩矢、镀银匕首、炼金术士之火或火把束", "打听最近北林哥布林出没的传闻"],
            shop_items=[
                _shop_item(
                    "healing_potion",
                    "治疗药水",
                    "标准赤红治疗药水（Potion of Healing），饮下恢复 2d4+2 HP。",
                    5,
                    item_type="potion",
                    effects={"healing_dice": "2d4+2"},
                    consumable=True,
                ),
                _shop_item(
                    "crossbow_bolts_20",
                    "弩矢（20 支）",
                    "一捆 20 支精良钢尖弩矢，购入即可装填。",
                    1,
                    quantity=20,
                    item_type="ammo",
                    effects={"ammo": 20, "ammo_type": "crossbow"},
                ),
                _shop_item(
                    "silvered_dagger",
                    "镀银匕首",
                    "刃身镀银的精巧短刃（1d4 穿刺，可绕过非银质物理抗性）。",
                    8,
                    item_type="weapon",
                    effects={"damage_dice": "1d4", "damage_type": "piercing", "silvered": True},
                ),
                _shop_item(
                    "alchemists_fire",
                    "炼金术士之火",
                    "投掷后遇空气爆燃（1d4 火焰持续燃烧，亦可引爆前厅火油桶）。",
                    4,
                    item_type="consumable",
                    effects={"damage_dice": "1d4", "damage_type": "fire", "ongoing_fire": True},
                    consumable=True,
                ),
                _shop_item(
                    "torch_bundle",
                    "火把束",
                    "五支浸油松木火把，照亮古墓幽暗石廊。",
                    1,
                    quantity=5,
                    item_type="gear",
                    effects={"light": True},
                ),
            ],
            is_shopkeeper=True,
        ),
        _npc(
            "patron_walter",
            "老猎户沃尔特",
            "维兰村酒馆常客兼老猎户",
            "披着旧羊皮背心的老猎户在壁炉边敲了敲烟斗，他对维兰村北面的野猪林小径与古老的迪利安丘墓了如指掌。",
            "green_dragon_inn",
            attitude="friendly",
            trust=60,
            hp=10,
            max_hp=10,
            ac=11,
            skills={"生存": 4, "自然": 3, "历史": 2, "察觉": 3},
            secret="沃尔特前天在北林打猎时看见一伙哥布林拖着成桶火油和铁笼往迪利安古墓土丘方向搬运，还隐约听见低沉的熊地精咆哮。",
            secret_keywords=["北林哥布林搬运火油与铁笼", "维兰村古墓传闻"],
            dialogue_hooks=["打听维兰村北面密林的地形与捷径", "询问迪利安骑士团与丘墓的古老故事"],
        ),
        # --- Room 2: villane_woods_patrol (3 Canonical SRD Goblins) ---
        _goblin_npc(
            "goblin_patrol_1",
            "哥布林巡逻兵·尖耳",
            "密林古道哥布林巡逻兵",
            "矮小狡诈的绿皮哥布林伏在枯树根后，披着破皮甲与圆盾，一手紧握锯齿短弯刀盯着北来林道。",
            "villane_woods_patrol",
            zone="melee",
            secret="若被活捉威吓，尖耳会尖叫着招认古墓外坡还有两名守门哨兵、前厅有四名同伙，以及深处长廊有压板镰刀陷阱。",
            secret_keywords=["活捉巡逻兵套出布防"],
            dialogue_hooks=["借密林潜行突袭先手放倒", "留活口威吓套取古墓布防与陷阱情报"],
        ),
        _goblin_npc(
            "goblin_patrol_2",
            "哥布林巡逻兵·歪牙",
            "密林古道哥布林弓手",
            "蹲在林道旁青苔巨石上的哥布林弓手眯起黄眼，随时准备放箭并用灵巧逃脱钻入灌木隐匿。",
            "villane_woods_patrol",
            zone="far",
            primary_ranged=True,
            secret="一旦同伴倒下两人，歪牙会利用灵巧逃脱撤离并试图奔向古墓外坡通风报信。",
            secret_keywords=["歪牙企图逃往墓口报信"],
            dialogue_hooks=["远程集火阻止其撤离报信"],
        ),
        _goblin_npc(
            "goblin_patrol_3",
            "哥布林巡逻兵·灰爪",
            "密林古道哥布林斥候",
            "身材瘦小的哥布林斥候半蹲在灌木影子里，短弯刀与短弓齐备，负责侧翼包抄闯入密林的旅人。",
            "villane_woods_patrol",
            zone="mid",
            secret="灰爪腰袋里塞着几枚刚从维兰村掠来的铜币与半块烤肉干，熟悉通往古墓土丘的林间捷径。",
            secret_keywords=["密林捷径直通土丘"],
            dialogue_hooks=["提防其借灌木躲藏绕背夹击"],
        ),
        # --- Room 3: tomb_exterior (2 Canonical SRD Goblins) ---
        _goblin_npc(
            "goblin_guard_1",
            "古墓入口哨兵·烂皮",
            "迪利安古墓入口哨兵",
            "披着发臭旧皮甲的哥布林哨兵靠在苔藓石门框旁，一边拿碎石蹭着短弯刀一边与同伴拌嘴。",
            "tomb_exterior",
            zone="melee",
            secret="两名哨兵因贪吃肉干分神，被动察觉仅 9；但只要没在一回合内压制，其中一人会拼命冲下石阶通知前厅的四名同伙。",
            secret_keywords=["哨兵分神可潜行突袭", "防止逃下石阶报信"],
            dialogue_hooks=["潜行绕近打响突袭轮", "第一时间封堵通往石阶的退路"],
        ),
        _goblin_npc(
            "goblin_guard_2",
            "古墓入口哨兵·裂弓",
            "迪利安古墓入口弓手哨兵",
            "蹲在土丘石阶上沿的哥布林哨兵把短弓搭在膝上，时不时嗅着从墓口飘上来的火盆焦烟。",
            "tomb_exterior",
            zone="mid",
            primary_ranged=True,
            secret="裂弓口袋里揣着一块炭笔涂鸦石片，提醒自己献祭前厅后面的长廊藏着压力板镰刀陷阱。",
            secret_keywords=["哨兵知晓镰刀陷阱"],
            dialogue_hooks=["趁其与烂皮拌嘴时迅速先手压制"],
        ),
        # --- Room 4: offering_room (4 Canonical SRD Goblins) ---
        _goblin_npc(
            "goblin_offering_1",
            "献祭厅哥布林·红鼻",
            "献祭前厅哥布林守卫",
            "蹲在中央青铜火盆旁烤着肉块的绿皮哥布林，短弯刀插在脚边，圆盾靠着染满火油的石柱。",
            "offering_room",
            zone="melee",
            secret="红鼻紧挨着渗漏的火油木桶，一旦有人点燃火油，他将首当其冲遭到烈焰吞噬。",
            secret_keywords=["红鼻紧邻火油木桶"],
            dialogue_hooks=["用火把或炼金术士之火引爆火油桶重创营地"],
        ),
        _goblin_npc(
            "goblin_offering_2",
            "献祭厅哥布林·断耳",
            "献祭前厅哥布林弓手",
            "躲在东侧骑士纹章石柱后的哥布林弓手，习惯射箭后立刻用灵巧逃脱缩回柱后躲藏。",
            "offering_room",
            zone="far",
            primary_ranged=True,
            secret="断耳对北侧拱门外的长廊压力板避之唯恐不及，绝不肯贸然退入长廊中央。",
            secret_keywords=["哥布林忌惮长廊压板"],
            dialogue_hooks=["利用石柱掩体反制其游击短弓"],
        ),
        _goblin_npc(
            "goblin_offering_3",
            "献祭厅哥布林·铁锅",
            "献祭前厅哥布林守卫",
            "脑袋扣着抢来的破铁锅当头盔的凶狠哥布林，正守在北侧通往陷阱长廊的石拱门前。",
            "offering_room",
            zone="melee",
            secret="铁锅奉命把守北侧拱门，绝不放任何生人闯入后方长廊打断萨满与熊地精首领的血月仪式。",
            secret_keywords=["把守通往长廊拱门"],
            dialogue_hooks=["突破拱门防线或用火油制造混乱"],
        ),
        _goblin_npc(
            "goblin_offering_4",
            "献祭厅哥布林·黑齿",
            "献祭前厅哥布林弓手",
            "缩在西侧壁画阴影里的哥布林弓手，正拿脏布擦拭箭头，一边偷瞄中央火盆里噼啪作响的血棘草。",
            "offering_room",
            zone="mid",
            primary_ranged=True,
            secret="若四名哥布林折损过半，黑齿会惊恐溃散并试图贴墙绕过长廊陷阱向雕像大厅报信。",
            secret_keywords=["黑齿溃逃贴墙避陷阱"],
            dialogue_hooks=["拦住逃兵避免提前惊动主仪式室Boss"],
        ),
        # --- Room 6: statue_hall (Canonical Boss Room: 1 Bugbear + 1 Goblin Shaman + Bess) ---
        _npc(
            "bugbear_boss",
            "熊地精首领·血鬃",
            "掠夺团首领·熊地精（5e SRD：AC 16, HP 27, Speed 30, 蛮力 Brute, 偷袭突击 Surprise Attack +2d6）",
            "身高七尺、毛发暗红如血的魁梧熊地精披挂兽皮甲与圆盾，单手拎着沉重钉头锤横立在祭坛与指挥官巨像前，"
            "阴鸷黄眼死死盯着石门方向，随时准备发动致命一击（AC 16, HP 27）。",
            "statue_hall",
            attitude="hostile",
            trust=0,
            hp=27,
            max_hp=27,
            ac=16,
            zone="melee",
            skills={"隐匿": 6, "生存": 2},
            weapons=[
                {
                    "name": "钉头锤（Morningstar，含蛮力 Brute 额外伤害骰）",
                    "attack_bonus": 4,
                    "damage_dice": "2d8+2",
                    "damage_type": "piercing",
                },
                {
                    "name": "标枪近战（Javelin，含蛮力 Brute）",
                    "attack_bonus": 4,
                    "damage_dice": "2d6+2",
                    "damage_type": "piercing",
                },
                {
                    "name": "投掷标枪（Javelin，30/120尺）",
                    "attack_bonus": 4,
                    "damage_dice": "1d6+2",
                    "damage_type": "piercing",
                },
            ],
            attack_bonus=4,
            damage_dice="2d8+2",
            damage_type="piercing",
            secret="血鬃拥有蛮力（Brute：近战额外 1 枚伤害骰，钉头锤 2d8+2）与偷袭突击（Surprise Attack：首回合命中受惊目标额外 +2d6 伤害）；"
            "重伤后狂怒踉跄时会撞上指挥官石像基座，震落灰尘露出隐藏暗门 door_crypt 的接缝。",
            secret_keywords=["熊地精蛮力2d8+2", "偷袭突击+2d6", "重伤撞露暗门接缝"],
            dialogue_hooks=["避免陷入受惊被其触发+2d6偷袭突击", "借助牵制与集火避开钉头锤正面重击"],
        ),
        _npc(
            "goblin_shaman",
            "哥布林萨满·血月尼洛",
            "血月献祭主持萨满（法术：圣火术 Sacred Flame / 祝福术 Bless / 疗伤术 Cure Wounds / 曳光弹 Guiding Bolt）",
            "披着鸦羽与骨珠斗篷的哥布林萨满立在染血祭坛后，腰间挂着铁笼钥匙，正挥舞骨节法杖为熊地精加持祝福并吟唱血月咒文（AC 13, HP 14）。",
            "statue_hall",
            attitude="hostile",
            trust=0,
            hp=14,
            max_hp=14,
            ac=13,
            zone="far",
            skills={"宗教": 4, "奥秘": 3, "隐匿": 6, "察觉": 2},
            weapons=[
                {
                    "name": "曳光弹（Guiding Bolt，1环法术，命中后下一次攻击优势）",
                    "attack_bonus": 4,
                    "damage_dice": "4d6",
                    "damage_type": "radiant",
                },
                {
                    "name": "圣火术（Sacred Flame，戏法，敏捷豁免 DC 12 无视掩护）",
                    "attack_bonus": 4,
                    "damage_dice": "1d8",
                    "damage_type": "radiant",
                },
                {
                    "name": "骨节法杖（Quarterstaff）",
                    "attack_bonus": 2,
                    "damage_dice": "1d6",
                    "damage_type": "bludgeoning",
                },
            ],
            attack_bonus=4,
            damage_dice="1d8",
            damage_type="radiant",
            secret="萨满掌握圣火术（Sacred Flame）、祝福术（Bless，专注加持熊地精命中与豁免 +1d4）、疗伤术（Cure Wounds，1d8+2）与曳光弹（Guiding Bolt，4d6 光耀）；"
            "他腰间挂着开启贝丝铁笼的钥匙，倒下后血月献祭仪式便立即中止。",
            secret_keywords=["萨满四法术圣火祝福疗伤曳光弹", "萨满腰间携带铁笼钥匙"],
            dialogue_hooks=["优先打断萨满祝福术专注并夺取铁笼钥匙"],
        ),
        _npc(
            "blacksmith_bess",
            "贝丝",
            "铁匠拉尔斯的女儿（铁笼中的人质）",
            "满脸烟灰却咬紧牙关的年轻姑娘被锁在染血祭坛旁的粗铁笼里，看见冒险者冲入大厅的瞬间眼中燃起希望。",
            "statue_hall",
            attitude="friendly",
            trust=85,
            hp=4,
            max_hp=4,
            ac=10,
            zone="far",
            skills={"察觉": 3},
            secret="贝丝被押进来后曾听见指挥官雕像背后石壁传来极轻的金属机关回声，并记住萨满腰间挂着铁笼钥匙。",
            secret_keywords=["贝丝听见雕像后暗室机关声"],
            dialogue_hooks=["打开铁笼救出贝丝并安抚她的情绪", "询问她是否留意到雕像背后的异响"],
        ),
        # --- Room 7: burial_chamber (6 Canonical Dormant SRD Skeletons) ---
        _skeleton_npc(
            "delian_skeleton_1",
            "迪利安骑士骸骨·一号",
            "安卧于西侧第一具石棺中的古代迪利安骑士骸骨，身覆锈蚀残甲，枯骨双掌仍紧握斑驳短剑，空洞眼窝在未起誓者靠近时隐现幽光。",
            zone="melee",
        ),
        _skeleton_npc(
            "delian_skeleton_2",
            "迪利安骑士骸骨·二号",
            "安卧于东侧第一具石棺中的古代迪利安骑士骸骨，披挂残破锁甲与断徽盾牌，静候来者恪守秩序之誓。",
            zone="melee",
        ),
        _skeleton_npc(
            "delian_skeleton_3",
            "迪利安骑士骸骨·三号",
            "安卧于西侧中段石棺中的古代迪利安骑士骸骨，骨节泛白如霜，腰侧佩着短剑与古旧箭袋。",
            zone="melee",
        ),
        _skeleton_npc(
            "delian_skeleton_4",
            "迪利安骑士骸骨·四号",
            "安卧于东侧中段石棺中的古代迪利安骑士骸骨，胸甲刻着迪利安骑士团誓约纹章，若遭盗墓亵渎将立即破棺斩敌。",
            zone="melee",
        ),
        _skeleton_npc(
            "delian_skeleton_5",
            "迪利安骑士骸骨·五号",
            "安卧于西侧深处石棺中的古代迪利安骑士骸骨，骨臂搭在古老短弓与短剑之上，守卫团长棺椁左翼。",
            zone="mid",
        ),
        _skeleton_npc(
            "delian_skeleton_6",
            "迪利安骑士骸骨·六号",
            "安卧于东侧深处石棺中的古代迪利安骑士骸骨，残盔下仿佛仍凝视着团长石棺，唯守誓义士可令其永享安息。",
            zone="mid",
        ),
    ]


def _build_companion() -> dict[str, Any]:
    return {
        "companion_id": "companion",
        "name": "格雷戈",
        "role": "人类游侠（3 级）",
        "class_name": "ranger",
        "level": 3,
        "class_resource_name": "游侠法术位",
        "class_resource": 3,
        "max_class_resource": 3,
        "personality": "沉稳寡言、眼神锐利如鹰；追踪林间足迹与拉弓掩护时一丝不苟，"
        "对维兰村乡亲的安危极为上心，却对古老骑士团的荣誉与誓言话题格外敏感而克制。",
        "private_ho": "格雷戈的先祖曾是被逐出迪利安骑士团（当地亦称暗月骑士团）的叛逃骑士，家族世代背负耻辱。"
        "他表面上只为帮铁匠拉尔斯救回女儿贝丝而来，暗地里贴身藏着一枚断裂的家族遗物‘暗月断徽’"
        "（broken_oath_crest），严禁在首回合共享给主角！他渴望借这枚断徽进入雕像后的隐藏石棺墓室，"
        "在六位沉眠迪利安骑士与团长石棺前重立迪利安誓言（‘我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘’）洗刷家族污名。"
        "当信任度 >= 60 时，他会向主角坦白身世并交出暗月断徽（transfer_item），可直接开启誓言暗门 door_crypt "
        "并助你和平告慰六位沉眠骑士骸骨；若信任度 < 30，他会继续隐瞒断徽并独自寻找密室入口。",
        "secret_keywords": ["叛逃骑士先祖", "暗月断徽", "洗刷家族污名", "被逐出迪利安骑士团", "被逐出暗月骑士团"],
        "attributes": {"STR": 12, "DEX": 16, "CON": 14, "INT": 10, "WIS": 14, "CHA": 11},
        "skills": {"察觉": 4, "潜行": 5, "隐匿": 5, "生存": 4, "自然": 2, "运动": 3, "调查": 2},
        "hp": 28,
        "max_hp": 28,
        "ac": 15,
        "speed": 30,
        "trust": 50,
        "inventory": [
            _inv(
                "longbow",
                "白蜡木长弓",
                "游侠制式长弓（+5 命中，1d8+3 穿刺）。",
                item_type="weapon",
                effects={"damage_dice": "1d8+3", "damage_type": "piercing", "attack_bonus": 5},
            ),
            _inv(
                "shortsword",
                "精钢短剑",
                "轻便贴身短剑（+5 命中，1d6+3 穿刺）。",
                item_type="weapon",
                effects={"damage_dice": "1d6+3", "damage_type": "piercing", "attack_bonus": 5},
            ),
            _inv("studded_leather", "镶钉皮甲", "轻盈耐磨的林间皮甲（AC 12 + DEX）。", item_type="armor"),
            _inv(
                "broken_oath_crest",
                "暗月断徽",
                "格雷戈私藏的半枚断裂银质迪利安骑士徽记；信任 >= 60 时坦白交出，可直接开启暗门 door_crypt 并告慰先祖骑士骸骨。",
                item_type="key",
            ),
        ],
    }


def build_dnd_delian_tomb() -> ModuleBlueprint:
    """Build the unabridged classic D&D 5e module *The Delian Tomb* (``dnd_delian_tomb``)."""
    clocks = [
        {
            "clock_id": "blood_moon_ritual",
            "title": "血月献祭倒计时",
            "max_ticks": 8,
            "start_ticks": 0,
            "description": "每当队伍拖延、放走哥布林报信或仪式继续推进时增加 1 格；满 8 格时血月升顶献祭完成，触发坏结局。",
            "on_full": "bad_end",
        }
    ]
    endings = [
        {
            "ending_id": "true_end_delian_oath",
            "kind": "true_end",
            "title": "迪利安重誓·圣墓黎明",
            "summary": "你们击溃熊地精首领血鬃与哥布林萨满尼洛，打开铁笼平安救出铁匠拉尔斯的女儿贝丝；"
            "随后破解指挥官石像谜题、朗诵迪利安誓言并借格雷戈的暗月断徽开启隐藏石棺墓室，"
            "以诚挚誓言告慰六位沉眠的迪利安骑士骸骨。百年家族污名终得昭雪，斩哥布林魔法长剑 +1 在维兰村晨光下重绽清辉。",
            "require_flags": {"bess_rescued": True, "oath_honored": True},
            "require_unlocked_clues": ["clue_statue_riddle_oath", "clue_commander_sarcophagus_oath"],
            "priority": 100,
        },
        {
            "ending_id": "normal_end_delian_rescue",
            "kind": "normal_end",
            "title": "绿龙酒馆的凯歌",
            "summary": "你们击溃熊地精首领与哥布林萨满，打开铁笼护送贝丝安然返回维兰村绿龙酒馆。"
            "铁匠拉尔斯喜极而泣，全村举杯欢庆；唯有游侠格雷戈在欢呼声中沉默回头，望向北面密林深处尘封的迪利安古墓。",
            "require_flags": {"bess_rescued": True},
            "require_unlocked_clues": ["clue_goblin_trail"],
            "priority": 50,
        },
        {
            "ending_id": "bad_end_delian_bloodmoon",
            "kind": "bad_end",
            "title": "血月吞没维兰村",
            "summary": "血月献祭倒计时走满 8 格之际邪恶仪式完成，或小队全员倒在幽冷的迪利安古墓之中；"
            "猩红月光照亮维兰村北林，绿龙酒馆的炉火在绝望的钟声里黯然熄灭。",
            "require_clock_full": "blood_moon_ritual",
            "hp_zero": True,
            "priority": 10,
        },
    ]
    fallback_storylets = [
        {
            "id": "delian_stall_chronicle",
            "trigger": "turns_since_clue>=3",
            "text": "旅店老板娘玛莎顺手把壁炉架上的《维兰村旧志》推到你面前，书页恰好翻到迪利安骑士团誓言与丘墓传说那一章。",
            "clue_id": "clue_delian_order_legend",
        },
        {
            "id": "delian_fail_forward_trail",
            "trigger": "failed_investigation",
            "text": "虽然一时没辨清全部细节，但一阵夜风掀开铁匠铺门外的草屑，杂乱哥布林爪印与一对宽大毛靴深印顿时清晰指向北面维兰村密林。",
            "clue_id": "clue_goblin_trail",
        },
        {
            "id": "delian_enter_corridor_trap",
            "trigger": "enter:trapped_corridor",
            "text": "火把微光扫过狭窄石廊，你敏锐地瞥见中段青石板微微高出地面（感知/察觉 DC 12 辨清压板，盗贼工具 DC 10 拆除），两侧壁槽隐约寒光一闪！",
            "clue_id": "clue_scythe_trap_trigger",
        },
        {
            "id": "delian_enter_statue_hall",
            "trigger": "enter:statue_hall",
            "text": "冲入主仪式室的瞬间，火光映亮铁笼里焦急呼救的贝丝；游侠格雷戈的目光却越过熊地精，死死锁在北端指挥官石像基座的古老谜题与迪利安誓言上。",
            "clue_id": "clue_statue_riddle_oath",
        },
        {
            "id": "delian_enter_burial_chamber",
            "trigger": "enter:burial_chamber",
            "text": "秘密石门在身后合拢，六具迪利安骑士石棺在冷银微光中静默排列；石壁古语森然警示：唯有恪守骑士誓言不亵渎石棺，沉眠骸骨才不会破棺苏醒。",
            "clue_id": "clue_skeleton_oath_protocol",
        },
        {
            "id": "delian_boss_wounded_seam",
            "trigger": "boss_wounded",
            "text": "熊地精首领血鬃吃痛咆哮，魁梧身躯踉跄撞向指挥官雕像后壁，震落大片陈年灰尘，清晰露出一道隐藏石门 door_crypt 的冷硬接缝！",
            "clue_id": "clue_crypt_door_seam",
        },
        {
            "id": "delian_clock_bloodmoon",
            "trigger": "clock_tick",
            "text": "维兰村密林上空的血月又攀高一寸，古墓最深处哥布林萨满的尖利吟唱与骨鼓声愈发急促。",
            "clue_id": None,
        },
    ]

    return ModuleBlueprint.model_validate(
        {
            "id": "dnd_delian_tomb",
            "title": "迪利安古墓：暗月骑士团",
            "ruleset": "dnd5e",
            "teaser": "血月将临维兰村，铁匠拉尔斯冲进绿龙酒馆哭求救回被哥布林掳走的女儿贝丝。"
            "密林巡逻、古墓外坡、献祭前厅、镰刀长廊、熊地精与萨满盘踞的誓言雕像大厅，以及雕像背后沉眠六位古代骑士的隐藏石棺墓室——"
            "而同行游侠格雷戈的袖口下，还藏着一段尘封百年的骑士断誓。",
            "gm_truth": (
                "100% 完整忠实改编 Matt Colville 经典 D&D 5e 地下城《迪利安古墓（The Delian Tomb）》，7 个独立场景零合并、全部采用 5e SRD 精确数值："
                "1）green_dragon_inn（维兰村绿龙酒馆与铁匠铺）：铁匠拉尔斯(blacksmith_lars)冲入求救其女贝丝(blacksmith_bess)；"
                "老板娘玛莎(innkeeper_martha)补给店 5 件商品（healing_potion 5GP, crossbow_bolts_20 1GP, silvered_dagger 8GP, alchemists_fire 4GP, torch_bundle 1GP）；老猎户沃尔特(patron_walter)提供维兰村风土与古墓线索。"
                "2）villane_woods_patrol（维兰村密林古道与哥布林巡逻队）：3 名哥布林巡逻兵(goblin_patrol_1/2/3, 精确 SRD：AC 15, HP 7, Speed 30, Scimitar/Shortbow +4, 1d6+2, Nimble Escape) + 贝丝蓝丝带与通往古墓土丘足迹。"
                "3）tomb_exterior（迪利安古墓外坡与入口哨兵）：2 名哥布林入口哨兵(goblin_guard_1/2, 精确 SRD：AC 15, HP 7, +4, 1d6+2, Nimble Escape) 守卫苔藓石阶与墓内火盆青烟。"
                "4）offering_room（献祭前厅）：中央青铜火盆、迪利安骑士讨伐混沌古老壁画、4 名哥布林(goblin_offering_1/2/3/4, 精确 SRD：AC 15, HP 7, +4, 1d6+2, Nimble Escape)、战术火油桶 oil_barrel 与石柱掩体。"
                "5）trapped_corridor（镰刀陷阱长廊）：严格原版数值——感知（察觉）DC 12 发现压板，敏捷（盗贼工具）DC 10 拆除，触发则敏捷豁免 DC 15 否则承受 1d6 挥砍伤害！附风化迪利安长廊铭文。"
                "6）statue_hall（誓言雕像大厅 / 主仪式室）：1 名熊地精首领 bugbear_boss（精确 SRD：AC 16, HP 27, Speed 30, Morningstar +4, 2d8+2 piercing, Brute, Surprise Attack +2d6）"
                "+ 1 名哥布林萨满 goblin_shaman（AC 13, HP 14, 法术：Sacred Flame / Bless / Cure Wounds / Guiding Bolt）"
                "+ 铁笼中的人质贝丝(blacksmith_bess) + 迪利安指挥官石像铭刻经典谜题‘若要信守此物，必先将它予我’（答案：誓言）及迪利安誓言‘我起誓恪守秩序、讨伐混沌、谨守迪利安骑士团之秘’，开启暗门 door_crypt。"
                "7）burial_chamber（隐藏石棺墓室）：6 名沉眠迪利安骑士骸骨(delian_skeleton_1..6, 精确 SRD：AC 13, HP 13, Shortsword +4, 1d6+2, Vulnerability: bludgeoning, Immunity: poison；仅在未起誓而亵渎/盗掘石棺时苏醒！)"
                "+ 团长石棺内含斩哥布林魔法长剑 +1(goblin_slayer_longsword, 对哥布林类额外 +1d6 伤害并微光)、2 瓶治疗药水(crypt_healing_potions)与古老法术/团史卷轴(delian_oath_scrolls)。"
                "四条独立核心真相线索：clue_delian_order_legend、clue_offering_murals_truth、clue_corridor_inscription_truth、clue_statue_riddle_oath。"
                "独立 AI 队友格雷戈（3级游侠）私密 HO：先祖曾是被逐出迪利安/暗月骑士团的叛逃骑士，私藏暗月断徽(broken_oath_crest)，严禁首回合共享；信任 >= 60 时坦白并 transfer_item 交出断徽开启 door_crypt 并告慰先祖。"
                "真结局：救出贝丝且以誓言告慰先祖墓室(set_flag: bess_rescued=true, oath_honored=true)；"
                "普通结局：击败Boss打开铁笼平安护送贝丝回村(set_flag: bess_rescued=true)；"
                "坏结局：血月献祭倒计时 blood_moon_ritual 满 8 格或小队覆灭(HP 归零)。"
            ),
            "recommended_skills": ["察觉", "隐匿", "生存", "巧手", "宗教", "历史", "运动", "游说"],
            "estimated_turns": 16,
            "start_room": "green_dragon_inn",
            "opening_narration": (
                "血红的暮色压低了维兰村的茅草屋檐。绿龙酒馆的橡木门轰然撞开，满脸炉灰、额角渗血的铁匠拉尔斯跌撞着扑到炉火前，"
                "紧攥冷铁锤声音发颤：“哥布林……一群绿皮畜生！它们不到一小时前闯进铁匠铺抢走了贝丝，往北面密林的旧古墓逃了！求求你们救救我女儿！”"
                "吧台后的老板娘玛莎掀开补给箱盖子，老猎户沃尔特敲熄烟斗起身指路。"
                "血月还有不到四个小时就要升顶。人类游侠格雷戈靠在壁炉边，已经把白蜡木长弓背在身上，站在门边等着动身。"
            ),
            "opening_by_style": {
                "group_kp": [
                    {
                        "role": "kp",
                        "text": "傍晚的维兰村，天边压着血红色。你们正在绿龙酒馆里烤火，木门突然被撞开——满身炉灰、额头带血的铁匠拉尔斯跌进来，喊着不到一小时前有群哥布林闯进铁匠铺，把他女儿贝丝往北面密林里的旧古墓掳走了。",
                    },
                    {
                        "role": "kp",
                        "text": "血月还有不到四个小时就要升顶。老板娘玛莎已经把补给摆上吧台，老猎户沃尔特也起身指了北面密林的路；游侠格雷戈已经背起白蜡木长弓站到门边。",
                    },
                    {
                        "role": "kp",
                        "text": "（导入结束，你们可以行动了。）",
                    },
                ],
                "tabletop_crisp": [
                    {
                        "role": "kp",
                        "text": "傍晚的维兰村，天边泛着暗红。绿龙酒馆的门被撞开，满身炉灰、额头带血的铁匠拉尔斯冲进来——一群哥布林不到一小时前闯进铁匠铺，掳走了他女儿贝丝，往北面密林的旧古墓逃了。",
                    },
                    {
                        "role": "kp",
                        "text": "他说血月还有不到四个小时升顶，求你们救回女儿。老板娘玛莎把补给药水、弩矢和火把摆上吧台，老猎户沃尔特起身指了北面密林的方向。",
                    },
                    {
                        "role": "kp",
                        "text": "游侠格雷戈背起白蜡木长弓站在门边，酒馆里安静下来，等着你们回应。",
                    },
                ],
            },
            "tone": "古典剑与魔法 · D&D 5e 经典地城营救（Matt Colville 原版完整忠实改编）",
            "rooms": _build_rooms(),
            "clues": _build_clues(),
            "npcs": _build_npcs(),
            "companion_template": _build_companion(),
            "clocks": clocks,
            "endings": endings,
            "fallback_storylets": fallback_storylets,
            "core_clue_ids": [
                "clue_delian_order_legend",
                "clue_offering_murals_truth",
                "clue_corridor_inscription_truth",
                "clue_statue_riddle_oath",
            ],
            "starting_inventory": [
                _inv("explorer_pack", "探索者行囊", "绳索、火绒盒、铁钉与撬棍等基础地城工具。", item_type="gear"),
                _inv("thieves_tools", "盗贼工具", "细锉、拨锁针与小撬片，可用于拆除压力板机关（DC 10）或撬开铁笼锁。", item_type="tool"),
                _inv("torch", "松木火把", "照亮黑暗古墓，也可用来引爆献祭前厅的火油木桶。", quantity=2, item_type="gear"),
                _inv(
                    "healing_potion",
                    "治疗药水",
                    "饮下恢复 2d4+2 HP。",
                    item_type="potion",
                    effects={"healing_dice": "2d4+2"},
                    consumable=True,
                ),
                _inv("rations", "干粮口粮", "一日份风干肉与麦饼。", quantity=3, item_type="gear"),
            ],
            "start_minute": 1200,
        }
    )


build_delian_tomb_module = build_dnd_delian_tomb
