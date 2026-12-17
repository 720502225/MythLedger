"""Four handcrafted, fully playable built-in modules.

* ``coc_corbitt_house`` — Call of Cthulhu 7e, 《波士顿鬼屋：科比特旧宅》（*The Haunting*）
* ``dnd_delian_tomb`` — D&D 5e, 《迪利安古墓：暗月骑士团》（*The Delian Tomb*）
* ``coc_fogbell_library`` — Call of Cthulhu 7e, 《午夜雾钟图书馆》
* ``dnd_ashen_spire`` — D&D 5e, 《灰烬钟塔的密约》

All blueprints are intentionally complete: rooms, exits (with keys/DC
alternates), interactive objects, 3-clue truth redundancy, NPCs and shops,
secret HOs for the AI companion, 8-segment crisis clocks, three ending kinds
and stall-breaking fallback storylets.  They are designed to pass
``module_audit.audit_blueprint`` with zero errors *and* zero warnings.

Deliberate spec overrides recorded here: crisis clocks have 8 ticks, and
``dnd_ashen_spire`` uses 5 interconnected rooms (one extra connective room,
``collapsed_nave``, creating alternate routes).
"""
from __future__ import annotations

from typing import Any

from .classic_coc_haunting import build_coc_corbitt_house
from .classic_dnd_delian import build_dnd_delian_tomb
from .schema import ModuleBlueprint

__all__ = [
    "BUILTIN_MODULES",
    "get_builtin_modules",
    "get_builtin_module",
]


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
    hp: int = 8,
    max_hp: int | None = None,
    ac: int = 12,
    armor: int = 0,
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
        "armor": armor,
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


def _inv(
    item_id: str,
    name: str,
    description: str = "",
    *,
    quantity: int = 1,
    item_type: str = "misc",
    effects: dict[str, Any] | None = None,
    consumable: bool = False,
    charges: int | None = None,
) -> dict[str, Any]:
    return {
        "item_id": item_id,
        "name": name,
        "description": description,
        "quantity": quantity,
        "item_type": item_type,
        "effects": dict(effects or {}),
        "consumable": consumable,
        "charges": charges,
    }


def _clock(
    clock_id: str,
    title: str,
    max_ticks: int,
    start_ticks: int,
    description: str,
    on_full: str = "bad_end",
) -> dict[str, Any]:
    return {
        "clock_id": clock_id,
        "title": title,
        "max_ticks": max_ticks,
        "start_ticks": start_ticks,
        "description": description,
        "on_full": on_full,
    }


def _ending(
    ending_id: str,
    kind: str,
    title: str,
    summary: str,
    *,
    flags: dict[str, Any] | None = None,
    clues: list[str] | None = None,
    clock: str | None = None,
    hp_zero: bool = False,
    san_zero: bool = False,
    priority: int = 0,
) -> dict[str, Any]:
    return {
        "ending_id": ending_id,
        "kind": kind,
        "title": title,
        "summary": summary,
        "require_flags": dict(flags or {}),
        "require_unlocked_clues": list(clues or []),
        "require_clock_full": clock,
        "hp_zero": hp_zero,
        "san_zero": san_zero,
        "priority": priority,
    }


def _storylet(
    storylet_id: str, trigger: str, text: str, clue_id: str | None = None
) -> dict[str, Any]:
    return {"id": storylet_id, "trigger": trigger, "text": text, "clue_id": clue_id}


# ===========================================================================
# Built-in 1 (CoC 7e): 《午夜雾钟图书馆》
# ===========================================================================
def _build_coc_fogbell_library() -> ModuleBlueprint:
    rooms = [
        _scene(
            "lobby",
            "一楼大堂",
            "雨水顺着彩绘玻璃往下爬，值班台后的黄铜挂钟停在两点十七分。"
            "空气里有旧纸、铁锈和雨水混在一起的气味。",
            "起点。值班簿与挂钟提供两条表层线索；馆长室木门锁着，可撬锁(DC13)或稍后用黄铜钥匙。"
            "若玩家始终不查值班簿，第三次搜索时让血字重新渗出（fail-forward）。",
            [
                _exit("reading_room", "通往主阅览室的拱门", description="拱门后是一片更深的黑暗。"),
                _exit(
                    "curator_office",
                    "馆长室木门",
                    locked=True,
                    key="brass_key",
                    dc=13,
                    description="门锁老旧，但锁孔被刻意堵过一半。",
                ),
            ],
            [
                _obj(
                    "bleeding_duty_log",
                    "染血值班簿",
                    "昨晚的值班记录只写到一半，最后一行被血指印盖住。",
                    reveals="clue_bleeding_duty_log",
                    tags=["investigate", "blood"],
                    interaction="你翻开值班簿：昨夜 23:40，馆长顾怀远签下了最后一条记录。",
                ),
                _obj(
                    "brass_clock",
                    "老式铜挂钟",
                    "钟摆仍在摆动，指针却死死停在两点十七分。",
                    reveals="clue_brass_clock_stopped",
                    tags=["investigate", "time"],
                    interaction="你打开钟壳，发现指针是被人为拨停的。",
                ),
                _obj(
                    "locked_drawer",
                    "上锁的接待台抽屉",
                    "抽屉缝里露出半张烫金信笺。",
                    locked=True,
                    dc=11,
                    reveals="clue_lobby_drawer_letter",
                    tags=["lockpick", "search"],
                    interaction="锁舌弹开，里面是一封没有落款的邀请函。",
                ),
                _obj(
                    "curator_door",
                    "被堵住锁孔的馆长室木门",
                    "门上贴着一张褪色的借阅须知，边角沾着新鲜蜡油。",
                    locked=True,
                    key="brass_key",
                    dc=13,
                    tags=["door", "key"],
                    interaction="黄铜钥匙能对上锁孔；否则只能撬锁或硬撞。",
                ),
            ],
        ),
        _scene(
            "reading_room",
            "主阅览室",
            "高耸的书架像一排排沉默的墓碑，倒扣的日记本压在长桌上，"
            "一束不属于这个时代的紫外线手电躺在旁边。",
            "紫外线手电 + 倒扣日记可得到核心线索。书架后的刮痕通向档案楼梯；"
            "图书管理员与 AI 队友都能核对借阅索引。",
            [
                _exit("lobby", "返回一楼大堂"),
                _exit("archive_stair", "书架后的档案楼梯", description="刮痕指向一道窄门。"),
            ],
            [
                _obj(
                    "upside_down_diary",
                    "倒扣的旧日记本",
                    "纸页被撕去几页，隐约留有荧光墨水的痕迹。",
                    reveals="clue_uv_diary",
                    required="uv_torch",
                    tags=["investigate", "uv"],
                    interaction="在紫外线下，被涂黑的字迹浮现出四位数：0217。",
                ),
                _obj(
                    "uv_torch",
                    "紫外线手电",
                    "灯罩上贴着档案馆的资产标签，电池还有余量。",
                    yields_item={
                        "item_id": "uv_torch",
                        "name": "紫外线手电",
                        "description": "能照出荧光墨水的紫外线手电。",
                        "item_type": "tool",
                    },
                    tags=["takeable", "tool"],
                    interaction="你拿起手电，按下开关，紫光在纸页上扫出一层冷色。",
                ),
                _obj(
                    "shelf_scratches",
                    "书架后的刮痕",
                    "木质背板上有反复摩擦留下的痕迹，像是有人长期搬动同一本书。",
                    reveals="clue_shelf_scratches",
                    tags=["investigate", "hidden"],
                    interaction="刮痕后是一道可以推开的窄门。",
                ),
                _obj(
                    "card_index",
                    "借阅索引卡匣",
                    "卡片按年份排列，最近三个月的一整格被人撕走。",
                    reveals="clue_library_index",
                    tags=["investigate", "index"],
                    interaction="你拼出缺失的索引：一本未登记的《雾钟借阅契约》。",
                ),
                _obj(
                    "key_press_mold",
                    "桌底的钥匙压痕",
                    "抽屉底板留着一道新鲜的黄铜压痕，形状像半枚断钥匙。",
                    reveals="clue_companion_half_key",
                    tags=["investigate", "companion", "key"],
                    interaction="林澈的目光在压痕上停了一瞬，手掌又按向胸口。",
                ),
            ],
        ),
        _scene(
            "curator_office",
            "馆长室",
            "窗帘被雨黏在玻璃上，书桌中央摊着一封写到一半的遗书。"
            "保险箱和墙上的画框都落着新鲜灰尘。",
            "遗书暗码是本模组三条核心真相线索之一。画框机关通往地下暗门；"
            "保险箱内账目可佐证献祭名单。",
            [
                _exit(
                    "lobby",
                    "回到一楼大堂",
                    locked=True,
                    key="brass_key",
                    dc=13,
                ),
            ],
            [
                _obj(
                    "curator_suicide_note",
                    "馆长遗书",
                    "字迹从工整逐渐变成潦草的暗码，末尾反复画着一座钟。",
                    reveals="clue_curator_note_cipher",
                    tags=["investigate", "cipher"],
                    interaction="你按钟面刻度错位解读，暗码读作：0217。",
                ),
                _obj(
                    "safe",
                    "老式保险箱",
                    "转盘上有一层薄灰，说明最近有人开过它。",
                    locked=True,
                    dc=12,
                    reveals="clue_safe_ledger",
                    tags=["lockpick", "safe"],
                    interaction="箱内是一册记录着名字与日期的献祭账本。",
                ),
                _obj(
                    "secret_frame",
                    "密室机关画框",
                    "画中图书馆多出一扇现实中不存在的门。",
                    reveals="clue_vault_door_hint",
                    tags=["investigate", "mechanism"],
                    interaction="你转动画框，墙后传来齿轮咬合的轻响。",
                ),
            ],
        ),
        _scene(
            "archive_stair",
            "地下档案楼梯",
            "狭窄石阶盘旋向下，墙角挂着铜铃，空气里混着蜡油和湿石灰的味道。"
            "一根几乎看不见的金属绊线横在第四级台阶上。",
            "陷阱触发：DEX/闪避检定失败则跌下台阶(1d4伤害)并让危机时钟+1。"
            "铜铃与仪式账本提示午夜献祭；暗门需要 0217 或机关/撬锁(DC16)开启。",
            [
                _exit("reading_room", "返回主阅览室"),
                _exit(
                    "underground_vault",
                    "书架暗门",
                    locked=True,
                    key="vault_passcode",
                    dc=16,
                    description="暗门上的四格数字盘只认得正确的年份/密码。",
                ),
            ],
            [
                _obj(
                    "ritual_ledger",
                    "仪式账本",
                    "账本记录着每次雾钟敲响后的失踪人数，最后一页写着今晚。",
                    reveals="clue_ritual_ledger",
                    tags=["investigate", "ritual"],
                    interaction="你数清账本上的名字，意识到献祭对象是今晚仍在馆内的读者。",
                ),
                _obj(
                    "brass_bell",
                    "雾钟铜铃",
                    "铜铃内壁刻着十二道刻度，却只有八道被磨得发亮。",
                    reveals="clue_bell_mechanism",
                    tags=["investigate", "bell"],
                    interaction="你辨认出铜铃与地下雾钟的联动机关。",
                ),
                _obj(
                    "tripwire",
                    "几乎看不见的绊线",
                    "细如发丝的金属线横在台阶上，尽头系着一枚空弹壳。",
                    reveals="clue_archive_trap",
                    tags=["trap", "hazard", "dex"],
                    interaction="你小心跨过绊线；若失败，会被弹壳的响声暴露行踪。",
                ),
                _obj(
                    "vault_door",
                    "藏书暗门",
                    "门面伪装成一整排旧年鉴，数字盘上留着四个拨轮。",
                    locked=True,
                    key="vault_passcode",
                    dc=16,
                    tags=["door", "hidden", "mechanism"],
                    interaction="你输入 0217，暗门无声滑开；否则只能强行破门。",
                ),
            ],
        ),
        _scene(
            "underground_vault",
            "地下禁书密室",
            "穹顶下悬着一座巨大铜钟，钟摆每一次晃动都让空气变冷。"
            "铁笼里传来微弱的呼吸声，祭坛上摊着《雾钟借阅契约》。",
            "最终场景。敲响雾钟前需先处理祭坛与契约；顾怀远还活着，"
            "可提供最后证言。危机时钟满格或玩家 HP/SAN 归零触发坏结局。",
            [
                _exit(
                    "archive_stair",
                    "返回档案楼梯",
                    locked=True,
                    key="vault_passcode",
                    dc=16,
                ),
            ],
            [
                _obj(
                    "contract_book",
                    "《雾钟借阅契约》",
                    "契约用银线装订，每一页都记着一个被“借走”的名字。",
                    reveals="clue_contract_truth",
                    tags=["ritual", "contract"],
                    interaction="你读完契约的最终条款：以全馆读者的记忆为祭。",
                ),
                _obj(
                    "curator_cage",
                    "铁笼中的顾怀远",
                    "老馆长还活着，但手腕上缠着封印用的黑线。",
                    reveals="clue_curator_alive",
                    tags=["npc", "rescue"],
                    interaction="顾怀远嘶哑地说：烧掉契约，别让第十二响落下。",
                ),
                _obj(
                    "ritual_altar",
                    "献祭祭坛",
                    "灰烬在石槽里逆着重力漂浮，四周刻满被涂改的祷文。",
                    reveals="clue_ritual_completion",
                    tags=["ritual", "hazard"],
                    interaction="你看出仪式还差最后一页契约才会完成。",
                ),
                _obj(
                    "fogbell_core",
                    "雾钟核心",
                    "钟腹内悬着一枚黑色齿轮，正是它把时间拨向午夜两点。",
                    tags=["mechanism", "clock"],
                    interaction="破坏齿轮可以拖延时间，但会惊动黑袍会。",
                ),
            ],
        ),
    ]

    clues = [
        _clue(
            "clue_bleeding_duty_log",
            "染血值班簿",
            "值班簿最后一行被血指印盖住：馆长顾怀远在 23:40 独自进入地下书库。",
            "血指印属于馆长；笔迹在末尾突然中断，说明他被人打断或匆忙离开。",
            "surface",
            "lobby",
            keywords=["顾怀远进入地下书库", "23:40"],
        ),
        _clue(
            "clue_brass_clock_stopped",
            "停在两点十七分的铜钟",
            "铜挂钟被人为拨停在 02:17，与雾钟仪式的时刻吻合。",
            "钟壳内没有灰尘，说明拨动发生在昨夜；02:17 与馆长女儿生日 2 月 17 日相同。",
            "surface",
            "lobby",
            keywords=["02:17", "铜钟被拨停"],
        ),
        _clue(
            "clue_lobby_drawer_letter",
            "未落款邀请函",
            "抽屉里的烫金信笺邀请馆长在午夜“交付借阅契约”，落款是一枚黑蜡印。",
            "黑蜡印属于黑袍收藏家；信笺背面有通往地下书库的旧楼层图。",
            "surface",
            "lobby",
            prereqs=["clue_bleeding_duty_log"],
            keywords=["黑蜡印邀请函"],
        ),
        _clue(
            "clue_uv_diary",
            "紫外线日记",
            "UV 手电照出被涂黑的字迹：真正的《雾钟借阅契约》藏在地下密室，密码 0217。",
            "日记主人是前任馆员；0217 对应馆长女儿生日 2 月 17 日，也是暗门数字盘密码。",
            "truth",
            "reading_room",
            is_core=True,
            required=["uv_torch"],
            keywords=["0217", "雾钟借阅契约", "紫外线日记"],
        ),
        _clue(
            "clue_shelf_scratches",
            "书架后的刮痕",
            "反复摩擦的刮痕指向一道暗门，暗门后是通往档案室的楼梯。",
            "刮痕高度与馆长手杖吻合；他显然长期秘密往返于此。",
            "deep",
            "reading_room",
            keywords=["书架暗门", "档案楼梯"],
        ),
        _clue(
            "clue_library_index",
            "借阅索引残页",
            "恢复被撕走的索引后可见：地下密室借阅记录密码 0217，借阅人只写了一个“钟”字。",
            "周芷兰或林澈都能协助核对索引；0217 同时是地下暗门数字盘密码。",
            "truth",
            "reading_room",
            is_core=True,
            prereqs=["clue_bleeding_duty_log"],
            keywords=["0217", "借阅索引", "地下密室"],
        ),
        _clue(
            "clue_companion_half_key",
            "半枚黄铜钥匙",
            "钥匙断口与林澈贴身收藏的另一半吻合；他自称只是“捡到的旧物”。",
            "信任 >=60 或出示善意证据时，林澈会交出另一半并承认自己是馆长的外甥；信任 <30 时他会隐瞒。",
            "deep",
            "reading_room",
            keywords=["林澈藏着半枚钥匙", "馆长外甥"],
        ),
        _clue(
            "clue_curator_note_cipher",
            "遗书暗码",
            "按钟面刻度错位解读遗书，得到暗门密码 0217，并说明馆长假失踪是为了阻止献祭。",
            "遗书点名黑袍收藏家要在雾钟第十二响完成仪式；馆长自愿被困以拖住对方。",
            "truth",
            "curator_office",
            is_core=True,
            required=["curator_suicide_note"],
            keywords=["0217", "遗书暗码", "假失踪"],
        ),
        _clue(
            "clue_safe_ledger",
            "献祭名单账本",
            "保险箱账本列着今晚仍在馆内的读者姓名，旁边统一标注“借阅到期”。",
            "名单末尾是馆长自己的名字，说明他原本准备以自己替换所有读者。",
            "deep",
            "curator_office",
            required=["safe"],
            keywords=["献祭名单", "借阅到期"],
        ),
        _clue(
            "clue_vault_door_hint",
            "密室机关画框",
            "画框机关对应地下暗门的数字盘；四格拨轮需要一组四位数字。",
            "画框背面刻着钟面刻度，暗示密码来自时间而非年份。",
            "deep",
            "curator_office",
            keywords=["机关画框", "四格数字盘"],
        ),
        _clue(
            "clue_archive_trap",
            "台阶绊线",
            "几乎看不见的绊线连着空弹壳，触发会暴露行踪并让仪式推进。",
            "成功 DEX/闪避检定可拆除；失败则时钟 +1，但玩家仍能抵达下一层。",
            "surface",
            "archive_stair",
            keywords=["绊线", "空弹壳"],
        ),
        _clue(
            "clue_ritual_ledger",
            "仪式账本",
            "账本记录每次雾钟敲响后的失踪人数，今晚的目标写着“全馆读者”。",
            "账本使用黑袍会的纪年法；最近一次记录正是十年前馆长女儿失踪那夜。",
            "deep",
            "archive_stair",
            keywords=["仪式账本", "全馆读者献祭"],
        ),
        _clue(
            "clue_bell_mechanism",
            "雾钟联动机关",
            "铜铃只有八道磨亮的刻度：倒计时并非十二响，而是八次推进后完成仪式。",
            "破坏雾钟核心可以延缓进度，但会立刻惊动韩墨。",
            "surface",
            "archive_stair",
            keywords=["八道刻度", "雾钟机关"],
        ),
        _clue(
            "clue_envoy_identity",
            "黑袍执事韩墨",
            "韩墨是黑袍收藏家的执事，负责确保午夜两点前无人离开图书馆。",
            "他随身携带的蜡印可以封门；击倒或说服他都能打开一条退路。",
            "deep",
            "archive_stair",
            prereqs=["clue_ritual_ledger"],
            keywords=["韩墨是黑袍会执事", "黑袍收藏家"],
        ),
        _clue(
            "clue_contract_truth",
            "雾钟借阅契约",
            "契约最终条款：以全馆读者的记忆为祭，完成后雾钟将第十二次响起。",
            "烧毁契约可阻止仪式；但需先救出顾怀远，否则他会随契约一同被反噬。",
            "truth",
            "underground_vault",
            prereqs=["clue_library_index"],
            keywords=["雾钟借阅契约", "献祭记忆"],
        ),
        _clue(
            "clue_curator_alive",
            "顾怀远还活着",
            "老馆长被囚在铁笼中，仍能提供最后证言：契约必须焚毁。",
            "他的手腕被黑线封印，直接破坏封印会让 SAN -1d4。",
            "deep",
            "underground_vault",
            keywords=["顾怀远还活着", "烧毁契约"],
        ),
        _clue(
            "clue_ritual_completion",
            "仪式最后一页",
            "祭坛只差契约最后一页；若钟声先响，地下密室将成为献祭核心。",
            "把契约最后一页投入祭坛会反向点燃仪式，是一条高风险但可行的破局方式。",
            "deep",
            "underground_vault",
            prereqs=["clue_ritual_ledger"],
            keywords=["最后一页", "第十二响"],
        ),
    ]

    npcs = [
        _npc(
            "librarian_zhou",
            "周芷兰",
            "夜班图书管理员",
            "她把借阅登记本抱在胸前，回答每个问题前都先看一眼通往地下的方向。",
            "reading_room",
            attitude="suspicious",
            trust=55,
            hp=9,
            ac=11,
            skills={"图书馆使用": 70, "心理学": 45, "侦查": 40},
            secret="她亲眼看见馆长把《雾钟借阅契约》送入地下密室，随后借阅索引被黑袍会的人撕走一页。",
            secret_keywords=["借阅索引被撕掉", "地下密室"],
            dialogue_hooks=["核对最近三个月的借阅记录", "询问馆长最后一次出现的时间"],
        ),
        _npc(
            "porter_shen",
            "沈伯",
            "老门房",
            "老人守着一盏煤油灯，反复擦拭已经擦不出亮光的门把手。",
            "lobby",
            trust=50,
            hp=6,
            ac=10,
            skills={"聆听": 55, "侦查": 45},
            secret="昨夜有人把铜钟拨到两点十七分，他看见了，却因为害怕没有敢说。",
            secret_keywords=["铜钟被拨快", "两点十七分"],
            dialogue_hooks=["问他昨夜有没有听到钟声", "请他回忆有没有陌生人进出"],
        ),
        _npc(
            "envoy_han",
            "韩墨",
            "黑袍会执事",
            "他穿着剪裁考究的黑外套，袖口有一枚黑蜡印，说话时从不提高音量。",
            "archive_stair",
            attitude="hostile",
            trust=10,
            hp=11,
            max_hp=11,
            ac=13,
            armor=1,
            zone="melee",
            skills={"格斗": 60, "射击": 45, "话术": 50, "潜行": 40, "闪避": 35},
            weapons=[
                {"name": "手杖剑", "skill": "格斗", "damage": "1D6+DB", "damage_type": "piercing"},
                {"name": ".32 自动手枪", "skill": "射击", "damage": "1D8", "malfunction": 100, "damage_type": "ballistic"},
            ],
            damage_dice="1D6",
            damage_type="piercing",
            secret="黑袍收藏家将在午夜两点敲响雾钟完成献祭；韩墨负责封死所有出口。",
            secret_keywords=["黑袍收藏家", "午夜两点献祭"],
            dialogue_hooks=["逼问他封门蜡印的用途", "假装愿意交出契约以套话"],
        ),
        _npc(
            "curator_gu",
            "顾怀远",
            "失踪的老馆长",
            "他被黑线缠住手腕，声音嘶哑，却仍努力挺直脊背。",
            "underground_vault",
            attitude="friendly",
            trust=40,
            hp=3,
            max_hp=3,
            ac=10,
            skills={"图书馆使用": 80, "神秘学": 65},
            secret="契约必须焚毁，否则雾钟会吞噬全馆读者的记忆；他假意失踪就是为了拖住仪式。",
            secret_keywords=["契约必须焚毁", "钟声吞噬记忆"],
            dialogue_hooks=["询问如何安全焚毁契约", "请他辨认黑袍会仪式的弱点"],
        ),
    ]

    companion = {
        "companion_id": "companion",
        "name": "林澈",
        "role": "古籍修复师",
        "personality": "外冷内热、谨慎而固执；对旧书与老馆长的执念远超常人，"
        "危险来临时会先护住手稿，再若无其事地护住同伴。",
        "private_ho": "林澈其实是老馆长顾怀远的外甥。他怀里私藏着能开启馆长室的半枚旧铜钥匙，"
        "却怀疑主角可能是黑袍会派来的内鬼；只有信任度 >=60 或主角出示善意证据时，"
        "他才会坦白并交出钥匙；若信任度跌破 30，他会隐瞒线索，甚至试图独自闯入地下密室。",
        "secret_keywords": ["半枚铜钥匙", "老馆长外甥", "独自闯入地下密室"],
        "attributes": {
            "STR": 65, "CON": 60, "SIZ": 60, "DEX": 55, "APP": 50,
            "INT": 70, "POW": 60, "EDU": 75, "LUCK": 55,
        },
        "skills": {
            "图书馆使用": 75, "力量": 65, "侦查": 55, "急救": 60,
            "聆听": 50, "心理学": 45, "撬锁": 35,
        },
        "hp": 12,
        "max_hp": 12,
        "san": 60,
        "max_san": 60,
        "ac": 12,
        "speed": 30,
        "trust": 50,
        "inventory": [
            _inv("repair_kit", "古籍修复工具包", "镊子、糨糊与一小瓶除霉剂。", item_type="tool"),
            _inv("reading_glasses", "旧式圆框眼镜", "镜片上有细密划痕。", item_type="gear"),
            _inv(
                "brass_key",
                "黄铜钥匙（半枚）",
                "断口很新的半枚旧钥匙，被林澈贴身藏着。",
                item_type="key",
            ),
        ],
    }

    clocks = [
        _clock(
            "fogbell_crisis",
            "雾钟十二响 · 雾钟敲响倒计时",
            8,
            0,
            "每过 30 分钟或发生一次严重失误推进 1 格；满 8 格时雾钟完成第十二响，"
            "全馆读者陷入永久迷失，触发坏结局。",
            on_full="bad_end",
        )
    ]

    endings = [
        _ending(
            "true_end_fogbell",
            "true_end",
            "黎明前的最后一页",
            "你救出顾怀远并烧毁《雾钟借阅契约》，雾钟在第十二响前沉默，"
            "全馆读者的记忆被归还，林澈也终于说出自己的身世。",
            flags={"contract_burned": True, "curator_rescued": True},
            clues=["clue_contract_truth", "clue_curator_alive"],
            priority=100,
        ),
        _ending(
            "normal_end_fogbell",
            "normal_end",
            "雨夜逃生",
            "你带着部分真相逃出图书馆，但契约与雾钟仍下落不明，"
            "港城的雨声里还留着下一次钟响的余韵。",
            flags={"escaped_library": True},
            clues=["clue_library_index"],
            priority=50,
        ),
        _ending(
            "bad_end_fogbell",
            "bad_end",
            "雾钟第十二响",
            "倒计时归零，雾钟的第十二响吞没整座图书馆；"
            "玩家的 HP 或 SAN 归零，或危机时钟满格时触发。",
            clock="fogbell_crisis",
            hp_zero=True,
            san_zero=True,
            priority=10,
        ),
    ]

    fallback_storylets = [
        _storylet(
            "fogbell_stall_log",
            "turns_since_clue>=3",
            "值班台上的血字忽然重新渗出，多出半行此前没见过的记录。",
            "clue_bleeding_duty_log",
        ),
        _storylet(
            "fogbell_stall_uv",
            "failed_investigation",
            "手电在墙面上闪了一下，一串荧光数字短暂浮现：0217。",
            "clue_uv_diary",
        ),
        _storylet(
            "fogbell_stall_index",
            "npc_trust_low",
            "周芷兰把一张写着索引编号的便签推到桌边，压低声音让你快走。",
            "clue_library_index",
        ),
        _storylet(
            "fogbell_clock_tick",
            "clock_tick",
            "地下传来一声沉闷的钟响，灰尘从天花板簌簌落下。",
            None,
        ),
        _storylet(
            "fogbell_stall_cage",
            "enter:underground_vault",
            "铁笼里的老人咳嗽着抬起头：先把契约烧了，别管我。",
            "clue_curator_alive",
        ),
    ]

    return ModuleBlueprint.model_validate(
        {
            "id": "coc_fogbell_library",
            "title": "午夜雾钟图书馆",
            "ruleset": "coc7e",
            "teaser": "1926 年港城暴雨夜，旧图书馆的雾钟将在午夜敲响。"
            "失踪的馆长、染血的值班簿，以及一名沉默的古籍修复师，"
            "都在等你走进那扇门。",
            "gm_truth": (
                "老馆长顾怀远并未失踪。他为了阻止黑袍收藏家在午夜两点敲响雾钟、"
                "献祭全馆读者的记忆，把真正的《雾钟借阅契约》锁进地下密室，"
                "并故意让自己也被困在其中拖住仪式。地下暗门密码是 0217。"
                "三处独立线索分别藏在：馆长室遗书暗码、主阅览室紫外线日记、"
                "以及被撕毁又复原的借阅索引（可套话图书管理员或由林澈协助）。"
                "林澈是馆长的外甥，私藏半枚铜钥匙；信任 >=60 或出示善意证据才会坦白并交出钥匙（transfer_item），"
                "信任 <30 时会隐瞒甚至独自闯入地下密室。主阅览室紫外线手电可用 interact_object 拾取。"
                "真结局须救出顾怀远并焚毁契约（set_flag: contract_burned=true, curator_rescued=true）；"
                "普通逃生结局设 set_flag: escaped_library=true；否则雾钟在第八格完成第十二响，全馆读者永久迷失。"
            ),
            "recommended_skills": ["侦查", "图书馆使用", "心理学", "聆听", "撬锁", "急救", "说服"],
            "estimated_turns": 15,
            "start_room": "lobby",
            "opening_narration": (
                "1926 年港城暴雨夜，雨水顺着彩绘玻璃往下爬。你推开旧图书馆沉重的木门，"
                "一楼大堂的黄铜挂钟停在两点十七分，染血的值班簿摊开在血迹未干的最后一页。"
                "老馆长顾怀远昨晚失踪了。一个穿灰呢外套的年轻人从书架阴影里抬起头——"
                "林澈，古籍修复师，手掌下意识按住了胸口，正打量着你。"
                "远处传来第一声极轻的钟响。"
            ),
            "opening_by_style": {
                "group_kp": [
                    {
                        "role": "kp",
                        "text": "1926 年的港城，外头暴雨下得正凶。你们推开旧图书馆沉重的木门，一楼大堂里黄铜挂钟停在两点十七分，值班簿摊在血迹未干的最后一页。",
                    },
                    {
                        "role": "kp",
                        "text": "老馆长顾怀远昨晚失踪了。书架阴影里站着个穿灰呢外套的年轻人，古籍修复师林澈——他也刚赶到，看样子是在等馆长的消息。",
                    },
                    {
                        "role": "kp",
                        "text": "（导入结束，你们可以行动了。）",
                    },
                ],
                "tabletop_crisp": [
                    {
                        "role": "kp",
                        "text": "1926 年暴雨夜，港城旧图书馆。你们推开木门走进一楼大堂，黄铜挂钟停在两点十七分，染血的值班簿摊开在值班台上。",
                    },
                    {
                        "role": "kp",
                        "text": "老馆长顾怀远昨晚失踪，没人知道他去了哪。古籍修复师林澈从书架阴影里走出来，手按在胸口打量你们。",
                    },
                    {
                        "role": "kp",
                        "text": "四周只有雨声。远处传来第一声极轻的钟响，林澈仍站在书架旁看着你们。",
                    },
                ],
            },
            "tone": "1926 年港城雨夜 · 洛夫克拉夫特式悬疑",
            "rooms": rooms,
            "clues": clues,
            "npcs": npcs,
            "companion_template": companion,
            "clocks": clocks,
            "endings": endings,
            "fallback_storylets": fallback_storylets,
            "core_clue_ids": [
                "clue_uv_diary",
                "clue_library_index",
                "clue_curator_note_cipher",
            ],
            "starting_inventory": [
                _inv("notebook", "记者笔记本", "记录线索与推论。", item_type="gear"),
                _inv("pocket_lamp", "袖珍电筒", "照亮一间小屋，电池有限。", item_type="tool"),
                _inv("bandage", "急救绷带", "止血用；恢复 1 HP。", item_type="consumable",
                     effects={"healing": 1}, consumable=True),
                _inv("lucky_coin", "磨损的幸运币", "握着它时心里会安定一点。", item_type="keepsake"),
            ],
            "start_minute": 1380,
        }
    )


# ===========================================================================
# Built-in 2 (D&D 5e): 《灰烬钟塔的密约》
# ===========================================================================
def _build_dnd_ashen_spire() -> ModuleBlueprint:
    rooms = [
        _scene(
            "ash_market",
            "灰烬集市",
            "火山灰像黑雪一样落在摊位篷布上，商人阿伦把最后一瓶治疗药水"
            "摆在柜台最显眼的位置。集市尽头，灰烬钟塔的轮廓刺进铅灰色天空。",
            "起点。阿伦是可用 purchase_item 原子交易的商人（弩矢20支=1GP，"
            "治疗药水/银化匕首/火把）。区域触发：若在此高声逼问祭司，"
            "两名黑袍仆从远远跟踪，危机时钟 +1。",
            [
                _exit("collapsed_nave", "坍塌的中殿通道", description="碎砖间能容一人侧身通过。"),
                _exit("belfry_gate", "钟塔守卫门廊", description="两名腐化守卫的影子投在门廊上。"),
            ],
            [
                _obj(
                    "wanted_poster",
                    "皱巴巴的悬赏告示",
                    "告示画着灰烬祭司的侧脸，罪名一栏被反复涂改。",
                    reveals="clue_market_rumor",
                    tags=["investigate", "public"],
                    interaction="你从告示背面的旧告示纸层里读出一句：钟塔夜半钟声从不为活人而鸣。",
                ),
                _obj(
                    "ash_well",
                    "覆灰的许愿井",
                    "井水泛着不自然的银色微光，井沿刻着四枚相连的印记。",
                    reveals="clue_ash_taint",
                    tags=["investigate", "arcane"],
                    interaction="银尘混在井水里，是封印被啃蚀后留下的残余。",
                ),
                _obj(
                    "aron_stall",
                    "阿伦的货摊",
                    "摊位上钉着价目牌：弩矢、药水、火把，还有一柄蒙布的银化匕首。",
                    reveals="clue_aron_ledger",
                    tags=["shop", "investigate"],
                    interaction="阿伦的账本记录着祭司近三个月大量采购银尘与封蜡。",
                ),
            ],
        ),
        _scene(
            "collapsed_nave",
            "坍塌的中殿",
            "半座穹顶塌进中殿，碎彩窗把灰光切成一条条窄刃。"
            "墙上残存的壁画被烟熏得只剩四枚交错圆环。",
            "备用路线：从这里可绕开守卫直达齿轮中庭。壁画给出仪式顺序，"
            "倒塌的封印石柱下可取得 ritual_seal_shard。",
            [
                _exit("ash_market", "返回灰烬集市"),
                _exit("clockwork_hall", "齿轮中庭的裂口", description="裂口后方传来齿轮转动声。"),
            ],
            [
                _obj(
                    "cracked_mural",
                    "四印壁画",
                    "壁画绘着银、灰、钟、血四枚印记，彼此以锁链相连。",
                    reveals="clue_nave_mural",
                    tags=["investigate", "ritual"],
                    interaction="你辨认出四印的顺序：银、灰、钟、血——正是重新封印的敲击次序。",
                ),
                _obj(
                    "fallen_seal",
                    "倒塌的封印石柱",
                    "石柱断成两截，其中一截嵌着一片仍有余温的金属。",
                    reveals="clue_seal_shard",
                    yields_item={
                        "item_id": "ritual_seal_shard",
                        "name": "封印碎片",
                        "description": "嵌在倒塌石柱中的温热金属碎片，可开启封印之门。",
                        "item_type": "key",
                    },
                    tags=["takeable", "key"],
                    interaction="你撬下一片封印碎片（ritual_seal_shard），它能骗过祭坛封印的识别。",
                ),
                _obj(
                    "rubble_path",
                    "碎石通道",
                    "碎石堆下有新鲜拖拽痕迹，通向齿轮中庭。",
                    tags=["movement", "stealth"],
                    interaction="你可以从碎石间悄悄爬过去，避开守卫的视线。",
                ),
            ],
        ),
        _scene(
            "belfry_gate",
            "钟塔守卫门廊",
            "两名腐化守卫守在包铁木门前，头盔缝隙里渗出灰烬。"
            "墙上的执勤板被烟熏黑，只留下半张命令。",
            "区域遭遇触发：进入时 2 名腐化守卫（Ferren/Malk）进入警戒。"
            "可潜行绕过（DEX 隐匿 DC13）、游说（CHA 游说 DC14），或进入贴身区战斗。",
            [
                _exit("ash_market", "返回灰烬集市"),
                _exit("clockwork_hall", "齿轮中庭", description="守卫身后的铁门通向中庭。"),
            ],
            [
                _obj(
                    "guard_roster",
                    "被熏黑的执勤命令",
                    "命令用封蜡压着，末尾写着“以银、灰、钟、血为序，任何人不得中断”。",
                    reveals="clue_guards_orders",
                    tags=["investigate", "orders"],
                    interaction="你撕下封蜡：命令明确记录着敲击四枚封印的次序。",
                ),
                _obj(
                    "warning_bell",
                    "门廊警戒小钟",
                    "钟舌被刻意裹了布，显然守卫也不想让钟声传得太远。",
                    reveals="clue_guard_whisper",
                    tags=["investigate", "stealth"],
                    interaction="你听见守卫低声抱怨：祭司让他们守着门，自己却怕钟声。",
                ),
                _obj(
                    "gate_bar",
                    "包铁门闩",
                    "门闩沉重，但年久失修。",
                    tags=["athletics", "tactical"],
                    interaction="力量检定可以悄无声息地卸下门闩，为战斗创造突袭机会。",
                ),
            ],
        ),
        _scene(
            "clockwork_hall",
            "齿轮中庭",
            "巨大的齿轮在四壁缓慢咬合，铁链吊着一盏布满灰烬的水晶吊灯。"
            "一根粗钟绳垂到半空，钟塔的震动让所有铁链同时轻响。",
            "战术中枢：运动 DC13 可跃上高台获得远程优势；割断吊灯铁链（DEX DC12）"
            "可对下方区域造成 2d10 钝击并砸裂祭坛护罩；钟绳可用于攀爬或绊倒敌人。",
            [
                _exit("collapsed_nave", "钻回坍塌中殿"),
                _exit("belfry_gate", "返回守卫门廊"),
                _exit(
                    "spire_altar",
                    "封印之门",
                    locked=True,
                    key="ritual_seal_shard",
                    dc=14,
                    description="门上四枚凹槽与坍塌中殿的封印碎片吻合。",
                ),
            ],
            [
                _obj(
                    "chandelier",
                    "灰烬水晶吊灯",
                    "吊灯由三条锈蚀铁链固定，正下方就是祭坛护罩的能量脉络。",
                    reveals="clue_chandelier_mechanism",
                    tags=["athletics_stunt", "tactical", "zone_trigger"],
                    interaction="你看出只要割断主链，吊灯就会把护罩砸出一道裂缝。",
                ),
                _obj(
                    "bell_rope",
                    "粗大的钟绳",
                    "绳结磨得发亮，末端离地面有一人高。",
                    reveals="clue_bell_rope",
                    tags=["athletics_stunt", "movement"],
                    interaction="你可以荡上高台，或把钟绳甩向敌人制造绊倒机会。",
                ),
                _obj(
                    "gear_mechanism",
                    "巨型齿轮铭文",
                    "齿轮齿根刻着极细的铭文，随着转动一行行浮现。",
                    reveals="clue_gear_inscription",
                    tags=["investigate", "ritual"],
                    interaction="铭文重复着同一序列：银、灰、钟、血。",
                ),
                _obj(
                    "great_clock",
                    "钟塔主钟",
                    "钟面只剩七格刻度，第八格被灰烬填满。",
                    tags=["clock", "hazard"],
                    interaction="你能感觉到封印正在倒计时，钟声每响一次就少一格。",
                ),
            ],
        ),
        _scene(
            "spire_altar",
            "塔顶灰烬祭坛",
            "穹顶开着一圈缺口，灰烬逆着风往上飘。祭坛中央悬着一枚跳动的暗红核心，"
            "灰烬祭司站在四枚封印之间，两名灰烬随从伏在阴影里。",
            "Boss 战：灰烬祭司 + 2 名随从。区域分为贴身/中距/远距；"
            "打伤祭司后可威吓招降（CHA 威吓 DC15）。仪式谜题：按银→灰→钟→血"
            "敲击四枚封印可重封；祭司命匣在祭坛下方，先毁命匣可削弱 Boss。",
            [
                _exit(
                    "clockwork_hall",
                    "退回齿轮中庭",
                    locked=True,
                    key="ritual_seal_shard",
                    dc=14,
                ),
            ],
            [
                _obj(
                    "ash_altar",
                    "灰烬祭坛",
                    "祭坛表面刻满契约条款，最后一行留着一个空白的签名位。",
                    reveals="clue_altar_pact",
                    tags=["ritual", "contract"],
                    interaction="你读出契约背面：封印顺序为银、灰、钟、血。",
                ),
                _obj(
                    "reliquary",
                    "嵌在祭坛下的圣物匣",
                    "匣盖刻着矮人氏族的锤与盾徽记，锁扣被灰烬封死。",
                    locked=True,
                    dc=13,
                    reveals="clue_holy_symbol",
                    tags=["locked", "search", "companion_ho"],
                    interaction="匣内正是巴尔林被偷走的氏族圣徽——他看见后会不顾战术冲过来。",
                ),
                _obj(
                    "priest_phylactery",
                    "祭司命匣",
                    "祭坛下方藏着一枚黑曜石匣，里面传出与祭司同步的心跳。",
                    reveals="clue_priest_phylactery",
                    tags=["investigate", "boss_weakness"],
                    interaction="你确认命匣存在：摧毁它能让祭司失去再生能力。",
                ),
                _obj(
                    "ritual_circle",
                    "四印仪式环",
                    "四枚封印分别呈银、灰、钟、血四色，彼此以锁链相连。",
                    reveals="clue_ritual_order",
                    tags=["ritual", "puzzle"],
                    interaction="你辨认出正确敲击顺序与祭坛契约背面的记载完全一致。",
                ),
            ],
        ),
    ]

    clues = [
        _clue(
            "clue_market_rumor",
            "集市夜半钟声",
            "摊贩们压低声音说：钟塔夜半的钟声从不为活人而鸣，最近一次响后少了三个人。",
            "失踪者都在钟塔附近打过零工；阿伦肯开口，但要求先买点东西。",
            "surface",
            "ash_market",
            keywords=["夜半钟声不为活人"],
        ),
        _clue(
            "clue_ash_taint",
            "井水里的银尘",
            "许愿井泛着银色微光，井沿四印相连——封印正被银尘缓慢啃蚀。",
            "银尘是祭司从集市大量收购的材料，说明封印不是自然崩解。",
            "surface",
            "ash_market",
            keywords=["银尘灰烬"],
        ),
        _clue(
            "clue_aron_ledger",
            "阿伦的账本",
            "账本记录祭司三个月来持续采购银尘、封蜡与铁链，收货人写着“钟塔”。",
            "阿伦不愿招惹祭司，但若玩家先购买物品，他会把账本推过来。",
            "deep",
            "ash_market",
            prereqs=["clue_market_rumor"],
            keywords=["银尘采购", "阿伦账本"],
        ),
        _clue(
            "clue_nave_mural",
            "四印壁画",
            "壁画显示四枚封印以“银、灰、钟、血”为序相连，这是重新封印的唯一次序。",
            "顺序若错，封印会反弹并推进危机时钟；壁画是第一条独立证据。",
            "deep",
            "collapsed_nave",
            keywords=["银灰钟血", "四印顺序"],
        ),
        _clue(
            "clue_seal_shard",
            "封印碎片",
            "倒塌石柱里的金属碎片能骗过封印之门的识别（ritual_seal_shard）。",
            "碎片也可作为法师奥术检定的触媒，让门上的凹槽短暂发亮。",
            "surface",
            "collapsed_nave",
            keywords=["封印碎片", "ritual_seal_shard"],
        ),
        _clue(
            "clue_guards_orders",
            "守卫的封印命令",
            "被熏黑的命令明确写着：以银、灰、钟、血为序敲击四印，任何人不得中断。",
            "命令盖着祭司私印，证明守卫不是自发腐化，而是被契约控制。",
            "truth",
            "belfry_gate",
            is_core=True,
            keywords=["银、灰、钟、血", "封印敲击顺序"],
        ),
        _clue(
            "clue_guard_whisper",
            "守卫的抱怨",
            "警戒小钟的钟舌被裹布，守卫低声说祭司自己也怕钟声。",
            "祭司畏惧钟声说明封印核心与他的命匣相连，是战术突破口。",
            "surface",
            "belfry_gate",
            keywords=["守卫害怕钟声"],
        ),
        _clue(
            "clue_chandelier_mechanism",
            "吊灯铁链机关",
            "吊灯主链一旦割断，会砸裂祭坛护罩并对下方区域造成 2d10 伤害。",
            "运动或敏捷检定可安全割链；失败会提前惊动祭坛守卫。",
            "surface",
            "clockwork_hall",
            keywords=["吊灯铁链可割断"],
        ),
        _clue(
            "clue_bell_rope",
            "钟绳高台",
            "钟绳可荡上高台，获得远程攻击优势或避开近战随从。",
            "把钟绳甩向敌人可制造绊倒，为队友创造夹击。",
            "surface",
            "clockwork_hall",
            keywords=["钟绳可攀上高台"],
        ),
        _clue(
            "clue_gear_inscription",
            "齿轮铭文",
            "齿根铭文重复同一序列：银、灰、钟、血；这是第二条独立封印证据。",
            "铭文还提示第八格钟响前封印会完成崩解，对应危机时钟。",
            "truth",
            "clockwork_hall",
            is_core=True,
            keywords=["银灰钟血", "齿轮铭文"],
        ),
        _clue(
            "clue_altar_pact",
            "灰烬契约",
            "祭坛刻着完整契约：以集市居民的寿命换取钟塔永生；背面写着同一封印顺序。",
            "契约还点名巴尔林氏族圣徽是维系封印的关键祭品。",
            "truth",
            "spire_altar",
            is_core=True,
            keywords=["灰烬契约", "银灰钟血"],
        ),
        _clue(
            "clue_holy_symbol",
            "祭坛下的氏族圣徽",
            "圣物匣里锁着巴尔林被偷走的氏族圣徽，它正是封印缺失的锚点。",
            "巴尔林看见圣徽会优先夺回；结团时揭示他的隐藏誓言。",
            "deep",
            "spire_altar",
            keywords=["巴尔林氏族圣徽", "圣徽在祭司手中"],
        ),
        _clue(
            "clue_priest_phylactery",
            "祭司命匣",
            "祭坛下方藏有黑曜石命匣，摧毁它可让灰烬祭司失去再生。",
            "命匣与封印核心共用一条能量脉络，破坏时会触发一次范围灰烬爆发。",
            "deep",
            "spire_altar",
            keywords=["祭司命匣", "祭坛下方"],
        ),
        _clue(
            "clue_ritual_order",
            "四印重封法",
            "按银→灰→钟→血敲击四枚封印，可借契约反噬重封钟塔。",
            "若祭司仍在场，重封会将其困入契约；先毁命匣能让重封更容易成功。",
            "truth",
            "spire_altar",
            prereqs=["clue_gear_inscription"],
            keywords=["封印顺序银灰钟血", "仪式破绽"],
        ),
    ]

    npcs = [
        _npc(
            "aron",
            "阿伦",
            "灰烬集市商人",
            "他半张脸藏在围巾后，算账很快，眼神却总往钟塔方向飘。",
            "ash_market",
            attitude="friendly",
            trust=60,
            hp=10,
            ac=12,
            skills={"游说": 4, "察觉": 3, "估价": 5},
            secret="他的弟弟三个月前在钟塔打零工后失踪；他一直在偷偷记录祭司的采购。",
            secret_keywords=["阿伦弟弟失踪", "祭司采购账本"],
            dialogue_hooks=["购买弩矢/药水后打听钟塔", "询问失踪的弟弟"],
            shop_items=[
                _shop_item(
                    "crossbow_bolts_20",
                    "弩矢（20 支）",
                    "一捆 20 支标准弩矢；购买后立即可装填使用。",
                    1,
                    quantity=20,
                    item_type="ammo",
                    effects={"ammo": 20, "ammo_type": "crossbow"},
                ),
                _shop_item(
                    "healing_potion",
                    "治疗药水",
                    "饮下后恢复 2d4+2 HP。",
                    10,
                    item_type="potion",
                    effects={"healing_dice": "2d4+2"},
                    consumable=True,
                ),
                _shop_item(
                    "silvered_dagger",
                    "银化匕首",
                    "对灰烬生物有效的银化短刃（1d4 穿刺）。",
                    15,
                    item_type="weapon",
                    effects={"damage_dice": "1d4", "damage_type": "piercing", "silvered": True},
                ),
                _shop_item(
                    "torch",
                    "火把",
                    "燃烧一小时，照亮黑暗区域。",
                    1,
                    item_type="gear",
                ),
            ],
            is_shopkeeper=True,
        ),
        _npc(
            "guard_ferren",
            "费伦",
            "腐化守卫队长",
            "他的铠甲缝隙渗出灰烬，说话像两把钝刀互相摩擦。",
            "belfry_gate",
            attitude="hostile",
            trust=15,
            hp=16,
            max_hp=16,
            ac=16,
            zone="melee",
            skills={"运动": 3, "威吓": 2, "察觉": 2},
            weapons=[{"name": "腐化长剑", "attack_bonus": 5, "damage_dice": "1d8+3", "damage_type": "slashing"}],
            attack_bonus=5,
            damage_dice="1d8+3",
            damage_type="slashing",
            resistances=["non_silvered_physical"],
            secret="守卫们被灰烬契约控制；击碎头盔上的灰烬符记可解除控制。",
            secret_keywords=["灰烬符记控制守卫"],
            dialogue_hooks=["喝问来意", "指出符记试探他的反应"],
        ),
        _npc(
            "guard_malk",
            "马尔克",
            "腐化守卫",
            "年轻守卫握矛的姿势还很生涩，目光偶尔会短暂恢复清明。",
            "belfry_gate",
            attitude="hostile",
            trust=20,
            hp=11,
            max_hp=11,
            ac=14,
            zone="mid",
            skills={"运动": 2, "察觉": 1},
            weapons=[{"name": "短矛", "attack_bonus": 4, "damage_dice": "1d6+2", "damage_type": "piercing"}],
            attack_bonus=4,
            damage_dice="1d6+2",
            damage_type="piercing",
            resistances=["non_silvered_physical"],
            secret="他记得自己曾把圣徽的事偷偷告诉巴尔林。",
            secret_keywords=["守卫见过圣徽"],
            dialogue_hooks=["试图劝降", "提到巴尔林的氏族"],
        ),
        _npc(
            "ash_priest",
            "灰烬祭司",
            "钟塔主祭",
            "他的脸被灰烬覆盖，只露出一双燃烧的眼睛，声音却异常平静。",
            "spire_altar",
            attitude="hostile",
            trust=0,
            hp=45,
            max_hp=45,
            ac=15,
            zone="far",
            skills={"宗教": 6, "奥秘": 5, "威吓": 4},
            weapons=[
                {"name": "灰烬权杖", "attack_bonus": 6, "damage_dice": "2d6+3", "damage_type": "necrotic"},
                {"name": "燃灰射线", "attack_bonus": 6, "damage_dice": "2d8", "damage_type": "fire"},
            ],
            attack_bonus=6,
            damage_dice="2d6+3",
            damage_type="necrotic",
            resistances=["non_silvered_physical", "fire"],
            secret="他的命匣藏在祭坛下方；巴尔林的氏族圣徽是封印缺失的锚点。",
            secret_keywords=["祭司命匣在祭坛下", "圣徽是封印锚点"],
            dialogue_hooks=["质问他契约的代价", "暗示已知命匣位置以动摇他"],
        ),
        _npc(
            "ash_minion_ember",
            "余烬随从",
            "灰烬仆从",
            "由契约碎片拼成的人形，胸腔里悬着一枚暗红灰烬核心。",
            "spire_altar",
            attitude="hostile",
            trust=0,
            hp=13,
            max_hp=13,
            ac=13,
            zone="melee",
            skills={"运动": 2},
            weapons=[{"name": "灰烬利爪", "attack_bonus": 4, "damage_dice": "1d6+2", "damage_type": "slashing"}],
            attack_bonus=4,
            damage_dice="1d6+2",
            damage_type="slashing",
            resistances=["non_silvered_physical"],
            secret="击碎胸口灰烬核心可令其立即溃散。",
            secret_keywords=["灰烬核心弱点"],
            dialogue_hooks=["观察它的动作规律"],
        ),
        _npc(
            "ash_minion_cinder",
            "烬屑随从",
            "灰烬仆从",
            "它贴地滑行，移动时留下一条发红的灰痕。",
            "spire_altar",
            attitude="hostile",
            trust=0,
            hp=13,
            max_hp=13,
            ac=13,
            zone="mid",
            skills={"运动": 2},
            weapons=[{"name": "余烬鞭挞", "attack_bonus": 4, "damage_dice": "1d6+2", "damage_type": "fire"}],
            attack_bonus=4,
            damage_dice="1d6+2",
            damage_type="fire",
            resistances=["non_silvered_physical"],
            secret="它害怕钟声；敲响主钟可令其短暂僵直。",
            secret_keywords=["随从害怕钟声"],
            dialogue_hooks=["利用钟绳或主钟制造声响"],
        ),
    ]

    companion = {
        "companion_id": "companion",
        "name": "巴尔林",
        "role": "矮人圣武士",
        "class_name": "paladin",
        "level": 2,
        "class_resource_name": "圣疗池",
        "class_resource": 10,
        "max_class_resource": 10,
        "personality": "耿直、固执、把承诺看得比命重；嘴上抱怨战术，真到危险时"
        "永远第一个举盾顶在前面。对氏族荣誉近乎偏执。",
        "private_ho": "巴尔林的氏族圣徽被灰烬祭司偷走，并嵌在塔顶祭坛下作为封印锚点。"
        "他发誓要夺回圣徽；一旦在祭坛看见圣徽，他会不顾战术与自身安危优先冲向圣物匣。"
        "这个秘密只会在结团复盘时完整揭晓。",
        "secret_keywords": ["氏族圣徽", "圣徽被祭司偷走", "不顾战术夺回圣徽"],
        "attributes": {"STR": 16, "DEX": 8, "CON": 16, "INT": 10, "WIS": 12, "CHA": 14},
        "skills": {"运动": 3, "威吓": 4, "宗教": 2, "医药": 2, "察觉": 1, "历史": 2},
        "hp": 22,
        "max_hp": 22,
        "ac": 16,
        "speed": 25,
        "trust": 55,
        "inventory": [
            _inv("shield", "塔盾", "厚重重盾，提供 +2 AC。", item_type="armor"),
            _inv(
                "lay_on_hands",
                "圣疗（职业能力）",
                "每日可分配 5 次圣疗能量（每次恢复 5 HP），耗尽后需长休恢复。",
                item_type="ability",
                effects={"healing_pool": 5},
                consumable=True,
                charges=5,
            ),
            _inv("chain_mail", "链甲", "矮人锻造的厚重链甲。", item_type="armor"),
        ],
    }

    clocks = [
        _clock(
            "seal_collapse",
            "封印崩解",
            8,
            2,
            "钟塔封印每过 30 分钟或一次仪式失误推进 1 格；满 8 格时契约完成，"
            "灰烬吞没集市，触发坏结局。",
            on_full="bad_end",
        )
    ]

    endings = [
        _ending(
            "true_end_reforge_seal",
            "true_end",
            "以血重铸的黎明",
            "你们按银、灰、钟、血的顺序重封四印，毁掉祭司命匣并夺回氏族圣徽；"
            "灰烬钟塔在第八声前沉默，巴尔林终于找回氏族的荣誉。",
            flags={"seal_reforged": True, "holy_symbol_recovered": True},
            clues=["clue_altar_pact", "clue_priest_phylactery"],
            priority=100,
        ),
        _ending(
            "normal_end_escape",
            "normal_end",
            "灰烬中的生还者",
            "你带着阿伦和幸存者冲出钟塔，封印仍在缓慢崩解；"
            "你知道自己还会回来，但至少今晚的钟声没有落下。",
            flags={"escaped_spire": True},
            clues=["clue_market_rumor"],
            priority=50,
        ),
        _ending(
            "bad_end_seal_broken",
            "bad_end",
            "第八声封印崩解",
            "封印完全崩解，灰烬契约把整座集市拖入钟塔；"
            "危机时钟满格或玩家 HP 归零时触发。",
            clock="seal_collapse",
            hp_zero=True,
            priority=10,
        ),
    ]

    fallback_storylets = [
        _storylet(
            "ashen_stall_mural",
            "turns_since_clue>=3",
            "一块被震落的彩窗碎片翻了个面，露出壁画上此前没看清的第四枚印记。",
            "clue_nave_mural",
        ),
        _storylet(
            "ashen_stall_gear",
            "failed_investigation",
            "齿轮忽然卡住，齿根铭文正好停在最亮的一行：银、灰、钟、血。",
            "clue_gear_inscription",
        ),
        _storylet(
            "ashen_stall_phylactery",
            "boss_wounded",
            "祭司受伤时下意识护住祭坛下方，命匣的暗红微光一闪而逝。",
            "clue_priest_phylactery",
        ),
        _storylet(
            "ashen_clock_tick",
            "clock_tick",
            "钟塔深处传来一声闷响，墙角的灰烬又厚了一层。",
            None,
        ),
        _storylet(
            "ashen_stall_symbol",
            "enter:spire_altar",
            "巴尔林的脚步猛地顿住——祭坛下方，一枚熟悉的氏族徽记正在灰烬里发亮。",
            "clue_holy_symbol",
        ),
    ]

    return ModuleBlueprint.model_validate(
        {
            "id": "dnd_ashen_spire",
            "title": "灰烬钟塔的密约",
            "ruleset": "dnd5e",
            "teaser": "火山灰覆盖的集市旁，灰烬钟塔每夜敲响一次。"
            "失踪的居民、被腐化的守卫、塔顶等待签署的契约——"
            "一位矮人圣武士已经握紧了盾牌。",
            "gm_truth": (
                "灰烬祭司利用《灰烬契约》窃取集市居民的寿命，以维持钟塔深处的封印。"
                "封印原本由巴尔林氏族的圣徽作为锚点，祭司偷走圣徽后封印开始崩解。"
                "重封四印的唯一顺序是“银、灰、钟、血”，三处独立证据分别藏在："
                "守卫被熏黑的封印命令、齿轮中庭的齿根铭文、塔顶祭坛背面的契约。"
                "祭司的命匣藏在祭坛下方，毁掉它才能阻止再生；打伤祭司后可用威吓招降。"
                "巴尔林一旦看见祭坛下的氏族圣徽，会不顾战术优先夺回，这是他的秘密 HO，结团时揭示。"
                "坍塌中殿的封印碎片可用 interact_object 拾取；灰烬怪物具有非银物理抗性（银化匕首可绕过）。"
                "真结局须重封四印并夺回圣徽（set_flag: seal_reforged=true, holy_symbol_recovered=true）；"
                "撤离结局设 set_flag: escaped_spire=true；危机时钟“封印崩解”满 8 格或玩家 HP 归零触发坏结局。"
            ),
            "recommended_skills": ["察觉", "游说", "运动", "奥秘", "宗教", "隐匿", "威吓"],
            "estimated_turns": 12,
            "start_room": "ash_market",
            "opening_narration": (
                "灰烬像黑雪一样落在灰烬集市的篷布上，灰烬钟塔的轮廓刺进铅灰色天空。"
                "集市摊贩压低叫卖声，阿伦把最后一瓶治疗药水推到柜台边，朝钟塔方向抬了抬下巴。"
                "“又少了一个人，”他说，“守卫说是自愿去塔里做工。”"
                "身旁的矮人圣武士巴尔林把塔盾往地上一顿，望着钟塔方向站在你身侧。"
                "钟塔深处传来第一声闷响。"
            ),
            "opening_by_style": {
                "group_kp": [
                    {
                        "role": "kp",
                        "text": "火山灰像黑雪一样落在灰烬集市的篷布上。你们正站在阿伦的货摊前，他刚把最后一瓶治疗药水摆到柜台最显眼的位置，朝远处的灰烬钟塔抬了抬下巴。",
                    },
                    {
                        "role": "kp",
                        "text": "“又少了一个人，”阿伦压低声音，“守卫说是自愿去塔里做工。”钟塔每夜敲响一次，最近失踪的人都在塔边打过零工。",
                    },
                    {
                        "role": "kp",
                        "text": "（导入结束，你们可以行动了。）",
                    },
                ],
                "tabletop_crisp": [
                    {
                        "role": "kp",
                        "text": "火山灰落在灰烬集市的摊位上，灰烬钟塔的轮廓立在铅灰天空下。商人阿伦把最后一瓶治疗药水摆到柜台边，说塔里又少了一个人。",
                    },
                    {
                        "role": "kp",
                        "text": "“守卫说是自愿去塔里做工。”阿伦朝钟塔方向抬了抬下巴，集市上的人都在压低声音说话。",
                    },
                    {
                        "role": "kp",
                        "text": "矮人圣武士巴尔林把塔盾往地上一顿，站在你身旁望向钟塔方向。",
                    },
                ],
            },
            "tone": "灰烬奇幻 · 高魔短篇 · 战术冒险",
            "rooms": rooms,
            "clues": clues,
            "npcs": npcs,
            "companion_template": companion,
            "clocks": clocks,
            "endings": endings,
            "fallback_storylets": fallback_storylets,
            "core_clue_ids": [
                "clue_guards_orders",
                "clue_gear_inscription",
                "clue_altar_pact",
            ],
            "starting_inventory": [
                _inv("explorer_pack", "探索者行囊", "装有干粮、火绒与基本工具。", item_type="gear"),
                _inv("torch", "火把", "燃烧一小时，照亮黑暗区域。", item_type="gear"),
                _inv("rope_50ft", "50 尺麻绳", "攀爬与捆缚时 +2 环境加值。", item_type="gear"),
                _inv(
                    "healing_potion",
                    "治疗药水",
                    "饮下后恢复 2d4+2 HP。",
                    item_type="potion",
                    effects={"healing_dice": "2d4+2"},
                    consumable=True,
                ),
                _inv("rations", "旅行口粮", "一日份干粮。", quantity=3, item_type="gear"),
            ],
            "start_minute": 1380,
        }
    )


BUILTIN_MODULES: list[ModuleBlueprint] = [
    build_coc_corbitt_house(),
    build_dnd_delian_tomb(),
    _build_coc_fogbell_library(),
    _build_dnd_ashen_spire(),
]

_BUILTIN_INDEX: dict[str, ModuleBlueprint] = {
    module.id: module for module in BUILTIN_MODULES
}


def get_builtin_modules() -> list[ModuleBlueprint]:
    """Return the built-in blueprints (fresh list, classics first)."""
    return list(BUILTIN_MODULES)


def get_builtin_module(module_id: str) -> ModuleBlueprint | None:
    """Look up a built-in module by its exact id."""
    return _BUILTIN_INDEX.get(str(module_id or "").strip())
