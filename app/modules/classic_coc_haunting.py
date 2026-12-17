"""Classic CoC 7e built-in module: 《波士顿鬼屋：科比特旧宅》 (*The Haunting*).

100% unabridged, zero-simplification adaptation of Chaosium's classic Call of
Cthulhu 7th Edition Quick-Start scenario *The Haunting* featuring:
- All 6 canonical 1920s Boston investigation sites (Stephen Knott's Office,
  Boston Globe Archives, Central Library, Hall of Records, Roxbury Sanitarium,
  and the ruined Chapel of Contemplation & collapsed cellar with *Liber Ivonis*);
- All 7 distinct areas of Corbitt House (Foyer/Living/Dining, Kitchen & Back
  Storage, Upstairs Hall & Bathroom, Small Bedrooms, Master Bedroom with the
  iconic Haunted Iron Bed attack, Cellar with Rat Swarm & Floating Magical
  Dagger, and the Hidden Secret Chamber);
- Exact canonical CoC 7e numbers, dates, handouts, traps, and Walter Corbitt's
  verbatim 7e Quick-Start statblock;
- Independent stateful AI companion 艾琳·哈珀 (Eileen Harper) with private HO;
- 8-tick crisis clock, contextual & fail-forward storylets, and 3 ending kinds.
"""
from __future__ import annotations

from typing import Any

from .schema import ModuleBlueprint

__all__ = ["build_coc_corbitt_house", "build_corbitt_house_module"]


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
    grants_item: dict[str, Any] | None = None,
    grants_gold: int | None = None,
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
        "grants_item": dict(grants_item) if grants_item else None,
        "grants_gold": grants_gold,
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
    ac: int = 11,
    armor: int = 0,
    zone: str = "mid",
    skills: dict[str, Any] | None = None,
    weapons: list[dict[str, Any]] | None = None,
    damage_dice: str | None = None,
    damage_type: str | None = None,
    vulnerabilities: list[str] | None = None,
    secret: str = "",
    secret_keywords: list[str] | None = None,
    dialogue_hooks: list[str] | None = None,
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
        "damage_dice": damage_dice,
        "damage_type": damage_type,
        "vulnerabilities": list(vulnerabilities or []),
        "secret": secret,
        "secret_keywords": list(secret_keywords or []),
        "dialogue_hooks": list(dialogue_hooks or []),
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


def _build_investigation_rooms() -> list[dict[str, Any]]:
    """Build the 6 canonical 1920s Boston investigation locations."""
    return [
        _scene(
            "knott_office",
            "史蒂芬·诺特办公室",
            "波士顿市中心一间弥漫雪茄烟丝与陈旧纸页气息的地产经纪办公室。红木书桌上压着"
            "谢夫街 20 号科比特旧宅的委托合同、现钞预付款与一串黄铜宅门钥匙。窗外秋雨绵密，"
            "有轨电车的铜铃声穿过潮湿街面隐约传来。",
            "模组起点（start_room）。房东史蒂芬·诺特正式雇佣调查员查清谢夫街 20 号科比特旧宅"
            "屡遭房客弃租的缘由并平息闹鬼流言：原典标准报酬为每日 20 美元（$20/day），另付 20 美元"
            "预付经费（advance），并交付老宅正门钥匙串 corbitt_house_keys。诺特交代前房客马卡里奥一家"
            "（维托里奥、加布里埃拉及两子保罗、弗兰克）失常送院的经过。由此可乘电车前往波士顿各处调查点"
            "或直接前往科比特旧宅。",
            [
                _exit("boston_globe", "前往《波士顿环球报》旧报档案室", description="乘电车十五分钟即可抵达华盛顿街报社大楼。"),
                _exit("central_library", "前往波士顿中央图书馆", description="科普利广场的宏伟花岗岩建筑藏有十九世纪波士顿史料。"),
                _exit("hall_of_records", "前往波士顿市政记录厅与法院档案室", description="查验老宅产权地契、遗嘱认证与警局刑事旧档。"),
                _exit("roxbury_sanitarium", "前往罗克斯伯里精神病院", description="探访前房客维托里奥与加布里埃拉·马卡里奥夫妇。"),
                _exit("chapel_of_contemplation", "前往波士顿旧城区沉思教堂废墟", description="贫民区一隅被 1912 年大火烧毁的神秘邪教残垣。"),
                _exit("corbitt_foyer_living", "前往谢夫街 20 号科比特旧宅", description="砖木老宅静卧在波士顿北端科普山脚的阴冷巷尾。"),
            ],
            [
                _obj(
                    "knott_commission_contract",
                    "诺特的委托函与每日 20 美元预付支票",
                    "盖有地产经纪火漆印的雇佣协议，压着 20 美元现钞预付款与一串贴有“谢夫街 20 号”标签的钥匙。",
                    reveals="clue_knott_commission",
                    yields_item={
                        "item_id": "corbitt_house_keys",
                        "name": "科比特旧宅钥匙串",
                        "description": "史蒂芬·诺特交付的谢夫街 20 号老宅正门与储藏室钥匙串。",
                        "item_type": "key",
                    },
                    grants_gold=20,
                    tags=["investigate", "takeable", "key", "handout"],
                    interaction="你收起每日 20 美元委托合同、20 美元预付经费与科比特旧宅钥匙串（corbitt_house_keys），诺特催促你们尽快平息凶宅传言。",
                ),
                _obj(
                    "macario_lease_folder",
                    "马卡里奥一家租约与旧宅平面图",
                    "文件夹里夹着 1918 年马卡里奥夫妇的租约副本与一张被铅笔反复涂改过的老宅简图。",
                    reveals="clue_macario_background",
                    tags=["investigate", "spot_hidden", "handout"],
                    interaction="租约记着维托里奥与加布里埃拉·马卡里奥一家入住后不久便双双发疯送往罗克斯伯里精神病院；平面图上地下室东侧的尺寸线似乎被人刻意擦改过。",
                ),
                _obj(
                    "office_supply_case",
                    "调查员应急装备箱",
                    "办公桌旁备有煤油防风提灯、备用电池与红十字止血急救包。",
                    reveals="clue_boston_leads_map",
                    yields_item={
                        "item_id": "lantern_med_pack",
                        "name": "黄铜防风提灯与急救包",
                        "description": "照亮老宅与废墟的煤油防风提灯，以及可应急止血的红十字急救包（急救恢复 1D3 HP）。",
                        "item_type": "tool",
                        "effects": {"light": True, "healing": "1D3"},
                    },
                    tags=["takeable", "tool", "first_aid"],
                    interaction="你清点并带上防风提灯与急救包，同时在随箱附带的波士顿街区地图上标出了报社、图书馆、市政记录厅、精神病院与老宅的位置。",
                ),
            ],
        ),
        _scene(
            "boston_globe",
            "《波士顿环球报》旧报档案室",
            "报社地下的剪报资料室（Morgue）摆满墨绿色铁皮档案柜，发脆的旧新闻纸与铅字油墨味"
            "交织弥漫。绿色玻璃台灯照亮长桌，1880 至 1920 年的波士顿社会版剪报与未刊发稿件盒"
            "按年份整齐排列。",
            "经典报社调查点。图书馆使用或凭艾琳·哈珀记者证可调阅原典 Handout 1（1918 年未刊发特稿）"
            "与历年剪报：精确原典时间线——1880 年法国移民一家惨遭连环意外（父母死亡、子女致残逃离）；"
            "1909 年新住户全家突发莫名重病仓皇搬离；1914 年房客长子发狂持厨房尖刀自尽；"
            "1918–1920 年马卡里奥一家惨剧（维托里奥发狂伤妻送入罗克斯伯里精神病院，加布里埃拉亦崩"
            "溃入院，两子保罗与弗兰克送往巴尔的摩寄养）；以及 1912 年被压稿的沉思教堂突袭风闻。",
            [
                _exit("knott_office", "返回史蒂芬·诺特办公室"),
                _exit("central_library", "前往波士顿中央图书馆"),
                _exit("hall_of_records", "前往波士顿市政记录厅与法院档案室"),
                _exit("roxbury_sanitarium", "前往罗克斯伯里精神病院"),
                _exit("corbitt_foyer_living", "前往谢夫街 20 号科比特旧宅"),
            ],
            [
                _obj(
                    "globe_1918_unpublished_feature",
                    "1918 年未刊发的旧宅特稿（Handout 1）",
                    "一叠盖着“暂缓刊发”红戳的打字机手稿，详述谢夫街 20 号数十年来接连发生的离奇灾厄。",
                    reveals="clue_globe_1880_1914_timeline",
                    tags=["investigate", "library", "handout"],
                    interaction="特稿记录了完整的惨案时间线：1880 年一户法国移民夫妇死于连环意外、子女残废；1909 年新租户全家骤染恶疾；1914 年住户长子突发狂乱，以厨房尖刀自尽。",
                ),
                _obj(
                    "globe_1920_macario_clipping",
                    "1918–1920 年马卡里奥一家惨剧剪报（Handout 2）",
                    "装订在社会版合订本中的泛黄短讯，折角处用红笔圈着“罗克斯伯里精神病院”。",
                    reveals="clue_globe_macario_tragedy",
                    tags=["investigate", "library", "handout"],
                    interaction="报道写明 1918 年搬入的意大利移民维托里奥·马卡里奥发狂殴伤家人，与崩溃的妻子加布里埃拉先后收治于罗克斯伯里精神病院，两个儿子保罗与弗兰克被送往巴尔的摩亲戚家寄养。",
                ),
                _obj(
                    "globe_1912_cult_draft",
                    "1912 年被压下的邪教突袭清样",
                    "塞在旧信封深处的残缺新闻清样，标题被人用蓝铅笔重重划掉。",
                    reveals="clue_globe_chapel_whisper",
                    tags=["investigate", "library", "spot_hidden"],
                    interaction="清样隐晦提及波士顿警方于 1912 年突袭了臭名昭著的“沉思教堂”，但因涉政界施压被压稿，完整刑事案卷封存在波士顿市政记录厅与法院档案室。",
                ),
                _obj(
                    "globe_microfilm_index",
                    "波士顿北端旧屋产权索引卡",
                    "木制卡匣里按街道门牌整理着十九世纪末波士顿老宅的旧新闻索引。",
                    reveals="clue_globe_corbitt_name",
                    tags=["investigate", "library"],
                    interaction="索引卡指向老宅最初的建造与居住者——沃尔特·科比特（Walter Corbitt），注明其 1852 年诉讼与 1866 年身故争议收录于波士顿中央图书馆历史特藏。",
                ),
            ],
        ),
        _scene(
            "central_library",
            "波士顿中央图书馆",
            "科普利广场旁恢宏的波士顿中央图书馆历史特藏室。挑高拱顶下书架林立，橡木阅览长桌"
            "陈列着十九世纪马萨诸塞地方法院年鉴、波士顿人物讣告集与旧城教派名录，翻纸声在静谧"
            "大厅里格外清晰。",
            "经典图书馆调查点。图书馆使用可查获原典 Handout 3（1852 年邻里起诉沃尔特·科比特驱逐案，"
            "因科比特古怪行径与恶名引发公愤却败诉）、Handout 4（1866 年科比特去世与地下室安葬争议，"
            "核心真相线索之一）以及沉思教堂（Chapel of Contemplation and Church of Our Lord Granter "
            "of Secrets）的历史渊源。",
            [
                _exit("knott_office", "返回史蒂芬·诺特办公室"),
                _exit("boston_globe", "前往《波士顿环球报》旧报档案室"),
                _exit("hall_of_records", "前往波士顿市政记录厅与法院档案室"),
                _exit("chapel_of_contemplation", "前往波士顿旧城区沉思教堂废墟"),
                _exit("corbitt_foyer_living", "前往谢夫街 20 号科比特旧宅"),
            ],
            [
                _obj(
                    "library_1852_lawsuit_file",
                    "1852 年邻里起诉沃尔特·科比特案卷摘录（Handout 3）",
                    "厚重的十九世纪《波士顿地方法院判例汇纂》，1852 年卷夹着一张泛黄书签。",
                    reveals="clue_library_1852_lawsuit",
                    tags=["investigate", "library", "handout"],
                    interaction="判例记载 1852 年谢夫街多名邻居联合起诉沃尔特·科比特，控告其举止诡异、深居简出且涉嫌不洁行径，要求法庭将其逐出街区，但原告最终败诉。",
                ),
                _obj(
                    "library_1866_obituary_chronicle",
                    "1866 年科比特死亡讣告与安葬风波录（Handout 4）",
                    "装帧考究的《1866 年波士顿城事纪略》，一则短评记录了一场令满城哗然的奇特葬礼诉讼。",
                    reveals="clue_library_1866_burial",
                    tags=["investigate", "library", "truth", "handout"],
                    interaction="你读到关键史料：1866 年沃尔特·科比特去世后，其遗嘱强硬要求安葬于自家地下室；邻里再度联名抗议却遭驳回，遗体最终按沉思教堂古法封葬于谢夫街 20 号地下室且从未迁葬。",
                ),
                _obj(
                    "library_chapel_directory",
                    "波士顿非正统教会名录与沉思教堂条目",
                    "一本罕见的旧城宗教志，末页手写补注着“沉思教堂暨赐秘之主教会”。",
                    reveals="clue_library_chapel_history",
                    tags=["investigate", "library", "occult"],
                    interaction="书页记载沉思教堂曾隐秘盘踞于波士顿旧城区贫民巷，沃尔特·科比特系其核心人物；该教派崇奉古老异神，于 1912 年遭警方取缔焚毁后化为荒废残垣。",
                ),
            ],
        ),
        _scene(
            "hall_of_records",
            "波士顿市政记录厅与法院档案室",
            "宏伟却阴冷的大理石走廊深处，市政地契库、遗嘱认证处与刑事法院密档室并列排开。"
            "发黄的牛皮登记册堆叠如山，火漆封印的旧诉讼箱散发着潮湿纸张与印泥的气味。",
            "核心政务与刑事档案调查点！可查到：1）原典 Handout 5（科比特宅产权契约与 1866 年遗嘱，"
            "明文任命沉思教堂首领迈克尔·托马斯牧师 Pastor Michael Thomas 为遗嘱执行人）；"
            "2）原典 Handout 6（1912 年 5 月 7 日警局秘密突袭沉思教堂刑事案卷，核心真相线索二！"
            "精确数字：54 名教徒被捕、3 名警员殉职、17 名教徒丧生，迈克尔·托马斯牧师被判 40 年监禁"
            "并于 1917 年越狱在逃！）；3）市政税务测绘蓝图（标出沉思教堂旧址并暴露地下室东墙少六英尺）。",
            [
                _exit("knott_office", "返回史蒂芬·诺特办公室"),
                _exit("boston_globe", "前往《波士顿环球报》旧报档案室"),
                _exit("central_library", "前往波士顿中央图书馆"),
                _exit("chapel_of_contemplation", "前往波士顿旧城区沉思教堂废墟"),
                _exit("corbitt_foyer_living", "前往谢夫街 20 号科比特旧宅"),
            ],
            [
                _obj(
                    "deed_and_1866_will",
                    "科比特旧宅地契与 1866 年遗嘱认证卷宗（Handout 5）",
                    "牛皮装订的遗嘱登记簿与产权转让契约，保留着 1866 年的火漆遗嘱副本。",
                    reveals="clue_will_michael_thomas",
                    tags=["investigate", "library", "law", "handout"],
                    interaction="1866 年遗嘱白纸黑字指定沉思教堂牧师迈克尔·托马斯（Pastor Michael Thomas）为执行人，遵嘱将沃尔特·科比特安葬于谢夫街 20 号自家地下室，并把老宅产权托管于教会名下。",
                ),
                _obj(
                    "court_1912_raid_dossier",
                    "1912 年警方突袭沉思教堂刑事密档（Handout 6）",
                    "封着波士顿高等法院与警局双印的灰色档案盒，标注“1912 年 5 月 7 日 · 沉思教堂案”。",
                    reveals="clue_1912_chapel_raid",
                    tags=["investigate", "library", "truth", "handout"],
                    interaction="刑事卷宗震慑人心：1912 年 5 月 7 日警方因儿童失踪控告秘密突袭沉思教堂，激战与大火造成 3 名警员与 17 名邪教徒丧生，当场逮捕 54 名教徒；首领迈克尔·托马斯牧师因二级谋杀获刑 40 年，却于 1917 年越狱潜逃至今！案卷并点名沃尔特·科比特是该邪教隐秘大祭司。",
                ),
                _obj(
                    "city_tax_assessor_map",
                    "波士顿市政税务测绘蓝图",
                    "摊开的靛蓝色建筑测绘图册，同时收录了沉思教堂旧址街区与谢夫街 20 号原始地基。",
                    reveals="clue_tax_map_chapel_and_cellar",
                    tags=["investigate", "spot_hidden", "map"],
                    interaction="蓝图精确定位了沉思教堂废墟的旧址巷口，同时揭示谢夫街 20 号地下室原始宽度比诺特平面图多出整整六英尺——东侧墙体背后藏着未登记的封闭空间。",
                ),
            ],
        ),
        _scene(
            "roxbury_sanitarium",
            "罗克斯伯里精神病院",
            "淡绿色剥漆走廊弥漫着石炭酸与湿毛毯的气味，铁栅窗外秋雨斜织。探视室内，前房客"
            "维托里奥·马卡里奥蜷缩在木椅上颤抖不止，隔壁安静病房住着神情惊惶的妻子加布里埃拉·"
            "马卡里奥；护士站木桌上整齐码着住院病历与两个孩子保罗、弗兰克的寄养转交记录。",
            "经典精神病院访谈点。同场景包含两位原典核心目击者 NPC——维托里奥·马卡里奥与加布里埃拉·"
            "马卡里奥，以及麦卡利斯特主治医师与护工克拉克。温和安抚（心理学/说服）维托里奥会听见"
            "地下室红眼恶影、二楼撞人铁床与“用恶魔自己的武器击败他”的提示；安抚加布里埃拉则能还原"
            "1918–1920 年入住惨况与孩子保罗（Paolo）、弗兰克（Frank）送往巴尔的摩亲戚寄养的详情；"
            "病历中隐藏着艾琳与马卡里奥家远亲关联（gm_only 线索，绝不可提前泄露）。",
            [
                _exit("knott_office", "返回史蒂芬·诺特办公室"),
                _exit("boston_globe", "前往《波士顿环球报》旧报档案室"),
                _exit("chapel_of_contemplation", "前往波士顿旧城区沉思教堂废墟"),
                _exit("corbitt_foyer_living", "前往谢夫街 20 号科比特旧宅"),
            ],
            [
                _obj(
                    "vittorio_sketchbook",
                    "维托里奥的炭笔素描本",
                    "粗糙纸页上用颤抖重笔反复涂画着砖缝后的燃烧红眼、凌空飞刀与暴起的铁床。",
                    reveals="clue_vittorio_red_eyes_dagger",
                    tags=["investigate", "psychology", "handout"],
                    interaction="翻至末页，歪斜的意大利文死死刻在纸背：东墙后面是空的，红眼老头就躲在里面——用恶魔自己的武器（漂浮匕首）才能制服他！",
                ),
                _obj(
                    "gabriela_prayer_notes",
                    "加布里埃拉的住院谈话与祷告手记",
                    "一叠浸满泪痕的祷告卡片，记述着马卡里奥一家在谢夫街 20 号度过的恐怖长夜。",
                    reveals="clue_gabriela_testimony",
                    tags=["investigate", "psychology", "persuade"],
                    interaction="手记详述二楼走廊天花板渗血、深夜主卧传出铁床重撞声、儿童房外低语回荡，以及维托里奥下过一次地下室后便彻底陷入疯狂的经过。",
                ),
                _obj(
                    "macario_foster_and_ward_chart",
                    "马卡里奥住院病历与保罗/弗兰克寄养档案",
                    "铁夹病历附着儿童福利署转交证明，紧急联系人一栏被人用黑钢笔重重划过。",
                    reveals="clue_macario_children_and_tie",
                    tags=["investigate", "spot_hidden", "medicine"],
                    interaction="寄养证明记载马卡里奥夫妇的两个男孩保罗（Paolo）与弗兰克（Frank）已由巴尔的摩亲戚接走抚养；逆光辨认划痕，隐约可见远亲缩写“E. Harper”及老神父赠圣水备注。",
                ),
            ],
        ),
        _scene(
            "chapel_of_contemplation",
            "沉思教堂废墟与塌陷地下室",
            "波士顿贫民区荒草半人高的窄巷尽头，1912 年警局突袭大火焚毁的沉思教堂只余焦黑"
            "石墙与歪斜木架。斑驳灰壁上赫然绘着一只令人眩晕的巨大三眼邪符；残破主厅地板早已"
            "腐朽发软，脚下黑洞洞的塌陷地下室散发着腐朽木灰与陈年白骨的霉气。",
            "100% 还原原典沉思教堂废墟与塌陷地下室！核心机关与发现："
            "1）腐朽木地板塌陷陷阱：踩过主厅朽木地板需侦查或敏捷/DEX 检定，失败则踏穿坠入下方塌陷"
            "地下室并承受精确 1D6 坠落伤害（1D6 falling damage）！"
            "2）塌陷地下室瓦砾下压着两具身穿残破长袍的邪教徒白骨（two cultist skeletons，1912 年大火"
            "塌方遇难者，直视理智 0/1D3）。"
            "3）焦黑教堂教务记录（Handout 7，核心真相线索三）：明文记载沃尔特·科比特被按遗愿与教会古法"
            "秘葬于谢夫街 20 号自家地下室夹墙内。"
            "4）发霉铁箱内藏有拉丁文神话典籍《伊波恩之书》（Liber Ivonis）残本，记载支配术、肉体保护"
            "与召唤/束缚次元蹒跚者等神话法术（粗读 SAN -1D4）。",
            [
                _exit("knott_office", "返回史蒂芬·诺特办公室"),
                _exit("central_library", "前往波士顿中央图书馆"),
                _exit("hall_of_records", "前往波士顿市政记录厅与法院档案室"),
                _exit("corbitt_foyer_living", "前往谢夫街 20 号科比特旧宅"),
            ],
            [
                _obj(
                    "rotting_floorboard_trap",
                    "摇摇欲坠的腐朽木地板陷阱",
                    "焦黑主厅中央的松木地板已被雨水泡得酥烂，下方是深约十英尺的塌陷地下室瓦砾坑。",
                    reveals="clue_chapel_floor_trap",
                    tags=["trap", "hazard", "dex", "spot_hidden"],
                    interaction="脚下腐朽木板骤然发出断裂脆响！未能及时侦查或翻身避开者将直坠塌陷地下室，承受 1D6 坠落伤害；借横梁绕行则可安全降入瓦砾坑。",
                ),
                _obj(
                    "two_cultist_skeletons",
                    "塌陷地下室的两具邪教徒白骨",
                    "焦黑断梁与碎砖下压着两具身披霉烂黑袍的人类骸骨，胸骨上挂着三眼铜徽。",
                    reveals="clue_chapel_two_skeletons",
                    tags=["investigate", "san_hazard", "occult"],
                    interaction="这是 1912 年 5 月 7 日警方突袭大火中被塌梁活埋的两名沉思教堂教徒遗骸（理智 0/1D3），其长袍暗袋中残留着前往谢夫街 20 号的密令残片。",
                ),
                _obj(
                    "chapel_burial_records",
                    "沉思教堂焦黑教务记录（Handout 7）",
                    "压在残破铁皮柜底层的教堂日志，纸边烧焦却仍保有清晰墨迹。",
                    reveals="clue_chapel_records_truth",
                    tags=["investigate", "truth", "occult", "handout"],
                    interaction="教务记录白纸黑字记载：1866 年迈克尔·托马斯牧师遵照沃尔特·科比特遗愿及教会律令，将其遗体封葬于谢夫街 20 号自家地下室东侧夹墙密室，以黑曜石祭坛维系不死意志。",
                ),
                _obj(
                    "liber_ivonis_tome",
                    "发霉铁箱中的《伊波恩之书》（Liber Ivonis）",
                    "一本沉重潮腐的拉丁文羊皮纸抄本，封面压印着亵渎星图与三眼徽记。",
                    reveals="clue_liber_ivonis_spells",
                    yields_item={
                        "item_id": "liber_ivonis",
                        "name": "《伊波恩之书》（Liber Ivonis 拉丁文残本）",
                        "description": "沉思教堂秘藏的克苏鲁神话典籍，详载「支配术」「肉体保护（2D6 护甲池）」「召唤/束缚次元蹒跚者」与破除不死邪法之要诀（粗读 SAN -1D4）。",
                        "item_type": "clue_item",
                        "effects": {"mythos_tome": True, "san_cost": "1D4"},
                    },
                    tags=["investigate", "takeable", "occult", "mythos", "handout"],
                    interaction="你小心捧出拉丁文残本《伊波恩之书》（Liber Ivonis）：字里行间充斥冰冷的异界几何（粗读 SAN -1D4），清楚解释了科比特所依仗的肉体保护、支配术与次元蹒跚者咒法。",
                ),
            ],
        ),
    ]


def _build_corbitt_house_rooms() -> list[dict[str, Any]]:
    """Build all 7 distinct areas of Corbitt House (20 Sheafe Street, Boston)."""
    return [
        _scene(
            "corbitt_foyer_living",
            "科比特宅一楼玄关、客厅与餐厅",
            "沉重的红木正门在锈蚀合页声中缓缓推开，一股潮腐石膏与陈年松脂混合的寒气扑面而来。"
            "昏暗玄关直通积满蛛网的客厅与空荡餐厅：客厅暗红花纹墙纸因潮气鼓泡渗液，角落老式留声"
            "机静立尘埃之中。西侧拱门通向厨房与后储藏室，正中橡木楼梯通往二楼走廊，楼梯下方则是"
            "一扇挂着沉重铁锁的地下室木门。",
            "科比特旧宅一楼入口枢纽（玄关+客厅+餐厅）。潮湿鼓泡墙纸与诡异压迫感可触发理智检定（0/1D3），"
            "老式留声机可自动奏出低哑拉丁语催眠警告。由此可去往一楼厨房与后储藏室 corbitt_kitchen_storage、"
            "二楼走廊与浴室 corbitt_upstairs_hall，或打开楼梯下反锁的地下室门进入 corbitt_cellar"
            "（需二楼卧室寻得的老宅铁钥匙 corbitt_iron_key，或撬锁/强行破门 DC 13）。",
            [
                _exit("knott_office", "返回波士顿市区 · 史蒂芬·诺特办公室"),
                _exit("roxbury_sanitarium", "前往罗克斯伯里精神病院"),
                _exit("chapel_of_contemplation", "前往波士顿旧城区沉思教堂废墟"),
                _exit("corbitt_kitchen_storage", "推开餐室拱门进入一楼厨房与后储藏室", description="厨房方向飘来发潮炭灰与一股隐约的腐臭味。"),
                _exit("corbitt_upstairs_hall", "沿嘎吱作响的橡木楼梯前往二楼走廊与浴室", description="楼上传来沉重而缓慢的拖行闷响。"),
                _exit(
                    "corbitt_cellar",
                    "楼梯下方反锁的地下室暗门",
                    locked=True,
                    key="corbitt_iron_key",
                    dc=13,
                    description="厚重橡木暗门挂着沉重铁锁，门缝里渗出刺骨的腐土寒气。",
                ),
            ],
            [
                _obj(
                    "damp_parlor_wallpaper",
                    "发潮渗液的客厅墙纸与餐厅长桌",
                    "客厅北墙的暗红绒面墙纸鼓起水泡，潮湿灰泥沿着接缝滴落腥冷黏液。",
                    reveals="clue_foyer_damp_atmosphere",
                    tags=["investigate", "san_hazard", "listen"],
                    interaction="黏液触手冰冷发腥（理智 0/1D3）；贴墙静听，整栋老宅深处竟隐隐传来沉缓如心跳般的回响与墙内鼠爪窸窣声。",
                ),
                _obj(
                    "parlor_gramophone",
                    "老式黄铜喇叭留声机",
                    "没人摇动手柄，积灰的黑胶唱盘却微微颤动，唱针悬在沟槽边缘蠢蠢欲动。",
                    reveals="clue_foyer_gramophone_warning",
                    tags=["investigate", "listen", "occult"],
                    interaction="唱盘忽然咔哒自转，沙哑男低音夹杂沉思教堂拉丁祷文回荡在客厅与餐厅间——这是意图动摇活人心神的支配术前奏。",
                ),
                _obj(
                    "cellar_stair_door",
                    "楼梯下反锁的地下室木门",
                    "楼梯拐角下的窄木门挂着老式大铁锁，门内侧边缘留有密集的指甲抓痕。",
                    locked=True,
                    key="corbitt_iron_key",
                    dc=13,
                    reveals="clue_cellar_door_marks",
                    tags=["door", "key", "lockpick"],
                    interaction="门锁锈沉而结实：需要二楼主卧藏着的老宅铁钥匙（corbitt_iron_key），或凭撬锁/强力（DC 13）硬开。",
                ),
            ],
        ),
        _scene(
            "corbitt_kitchen_storage",
            "科比特宅一楼厨房与后储藏室",
            "斑驳阴暗的厨房中央卧着一座冰冷铸铁燃木炉灶，案台和橱柜边缘满是老鼠啃咬的碎屑与"
            "污迹。后侧连着三间紧锁的狭窄储藏室，门缝渗出令人作呕的腐臭；靠墙还有一道向下延伸"
            "的地下室侧楼梯门，寒风顺着门槛阵阵倒灌。",
            "100% 还原原典一楼厨房与三间锁闭后储藏室！厨房铸铁燃木炉灶与餐刀架（正好少了一把长刃剔骨"
            "匕首，印证 1914 年长子发狂自尽与地下室飞刃）。三间反锁后储藏室可用诺特交付的钥匙串"
            " corbitt_house_keys 或撬锁（DC 12）打开，散发腐鼠与地底尸臭，内藏沉重铁撬棍 heavy_crowbar"
            "（可用于破开地下室空心砖墙或防身）。侧门直通地下室楼梯（同需 corbitt_iron_key 或 DC 13）。",
            [
                _exit("corbitt_foyer_living", "返回一楼玄关、客厅与餐厅"),
                _exit(
                    "corbitt_cellar",
                    "厨房侧通往地下室的锁闭楼梯门",
                    locked=True,
                    key="corbitt_iron_key",
                    dc=13,
                    description="窄梯门后泛着浓烈的腐土、煤灰与松脂尸臭。",
                ),
            ],
            [
                _obj(
                    "kitchen_wood_stove",
                    "铸铁燃木炉灶与缺失一刃的餐刀架",
                    "沉重老式燃木铁灶早已熄灭，灶膛灰烬里布满新鲜鼠爪印，墙上木刀架空出一个长槽。",
                    reveals="clue_kitchen_missing_knife",
                    tags=["investigate", "spot_hidden"],
                    interaction="木刀架上唯独少了一把磨得雪亮的长刃剔骨匕首——既呼应 1914 年住户长子持刀自尽惨案，也暗示地下室里潜伏着致命利刃。",
                ),
                _obj(
                    "locked_back_storage",
                    "三间反锁的后储藏室",
                    "厨房后廊并排三扇窄木门紧锁着，门缝不断透出令人作呕的霉烂腐臭。",
                    locked=True,
                    key="corbitt_house_keys",
                    dc=12,
                    reveals="clue_storage_foul_odor",
                    yields_item={
                        "item_id": "heavy_crowbar",
                        "name": "沉重铸铁撬棍",
                        "description": "从后储藏室旧煤工具堆里翻出的铸铁撬棍，砸开空心砖墙或近身防身（1D6+DB）皆极顺手。",
                        "item_type": "weapon",
                        "effects": {"damage_dice": "1D6+DB", "skill": "格斗", "breach_bonus": True},
                    },
                    tags=["door", "lockpick", "takeable", "tool"],
                    interaction="打开三间闷臭的储藏室，腐烂木柴与死鼠堆中躺着一根沉重的铸铁撬棍（heavy_crowbar），气味似乎正从地下室地基缝隙向上渗漏。",
                ),
                _obj(
                    "kitchen_cellar_hatch",
                    "厨房侧地下室楼梯门缝",
                    "厚实松木门紧紧抵着门框，冷风夹着陈年松脂味从门底缝隙呼呼涌上。",
                    reveals="clue_kitchen_cellar_draft",
                    tags=["investigate", "listen"],
                    interaction="你俯身倾听，下方地下室不时响起细碎鼠群奔逃声，还夹杂着金属尖端缓慢刮过砖壁的锐响。",
                ),
            ],
        ),
        _scene(
            "corbitt_upstairs_hall",
            "科比特宅二楼走廊与浴室",
            "阴冷压抑的二楼走廊光线昏暗，地板随脚步发出刺耳呻吟。天花板石膏裂缝间正缓缓渗出"
            "粘稠暗红的血渍，头顶与主卧门后断续传来沉闷撞击与重物拖行声。北侧是一间瓷砖发黑、"
            "铸铁浴缸蓄满浑浊死水的旧浴室，走廊两侧分列着次卧儿童房与科比特主卧的房门。",
            "100% 还原原典二楼走廊与浴室！进入走廊时天花板渗血/黏液滴落且压迫感骤增（理智检定 0/1D3），"
            "沉闷撞击声指向主卧。二楼浴室浴缸积满浑浊铁锈水，排水管直通地底，可隐约听见拉丁低语"
            "（靠近浊水可触发 0/1D2 SAN 寒意）。由此通向一楼玄关 corbitt_foyer_living、次卧与儿童房"
            " corbitt_small_bedrooms 以及科比特主卧 corbitt_master_bedroom。",
            [
                _exit("corbitt_foyer_living", "沿橡木楼梯返回一楼玄关与客厅"),
                _exit("corbitt_small_bedrooms", "推开木门进入二楼次卧与儿童房", description="门板内侧留有细小指甲抓痕，屋内冷得异常。"),
                _exit("corbitt_master_bedroom", "推开沉重橡木门进入二楼科比特主卧", description="主卧门后传来沉重金属床脚摩擦木地板的闷响。"),
            ],
            [
                _obj(
                    "oozing_hall_ceiling",
                    "渗血的二楼走廊天花板",
                    "泛黄石膏顶棚龟裂如网，暗红粘稠的液滴顺着缝隙啪嗒砸落在积灰地板上。",
                    reveals="clue_upstairs_bleeding_ceiling",
                    tags=["investigate", "san_hazard", "blood"],
                    interaction="腥冷暗红黏液在提灯光下像活物般蠕动（理智 0/1D3），同时主卧方向传来一阵沉闷如重锤砸地般的震响。",
                ),
                _obj(
                    "upstairs_bathroom_tub",
                    "二楼旧浴室与蓄满浊水的铸铁浴缸",
                    "斑驳发霉的旧浴缸里蓄着半缸铁锈色死水，镜面蒙着冰冷白雾，寒意透骨。",
                    reveals="clue_bathroom_chill_drain",
                    tags=["investigate", "listen", "san_hazard"],
                    interaction="你伏近排水管倾听，浑浊水面忽然泛起一圈无风涟漪（理智 0/1D2），管底回荡着来自地下室深处的低哑拉丁诵经声。",
                ),
                _obj(
                    "hallway_floorboards",
                    "走廊地板上的沉重刮擦痕迹",
                    "主卧门口的橡木地板上，几道新鲜深槽一路向主卧窗边延伸。",
                    reveals="clue_hall_drag_marks",
                    tags=["investigate", "spot_hidden"],
                    interaction="深槽边缘压出铁锈碎屑，像是某种数百磅重的铸铁家具曾多次在无人推动下高速猛撞向窗口。",
                ),
            ],
        ),
        _scene(
            "corbitt_small_bedrooms",
            "科比特宅二楼次卧与儿童房",
            "两间紧邻的二楼小卧室曾是马卡里奥夫妇与两个男孩保罗、弗兰克的居室。褪色墙纸上"
            "满是孩童用蜡笔抖着画下的怪异图画，门板与衣柜内侧刻着密密麻麻的小手抓痕。空摇椅"
            "在毫无风吹的刺骨寒意里轻轻摇晃，空气压抑得令人发颤。",
            "100% 还原原典二楼次卧与马卡里奥儿童房！保罗与弗兰克留下的蜡笔画清晰画着“隔壁主卧会"
            "飞撞窗户的铁床”与“地下室东墙后睁着红眼的瘦老头”，提前警告调查员主卧床袭陷阱；衣柜内"
            "保留着加布里埃拉逃离前仓促塞下的手写警告便笺。",
            [
                _exit("corbitt_upstairs_hall", "退回二楼走廊与浴室"),
            ],
            [
                _obj(
                    "children_crayon_drawings",
                    "保罗与弗兰克的蜡笔画与门板抓痕",
                    "墙角贴着几张皱巴巴的蜡笔画，门板内侧布满惊恐逃生时留下的细小抓痕。",
                    reveals="clue_children_drawings_bed_warning",
                    tags=["investigate", "spot_hidden", "psychology"],
                    interaction="蜡笔画触目惊心：一幅画着隔壁主卧的大铁床凌空飞起撞向高窗，另一幅画着地下室砖墙裂缝里一双燃烧的红眼睛——清晰预警了主卧陷阱与地底威胁。",
                ),
                _obj(
                    "macario_bedroom_wardrobe",
                    "马卡里奥次卧旧衣柜",
                    "半敞的木衣柜残留着潮湿衣物与一枚银质小圣牌，内侧夹着一张折皱便笺。",
                    reveals="clue_macario_left_note",
                    tags=["investigate", "spot_hidden"],
                    interaction="便笺上是加布里埃拉发抖的字迹：“别站到主卧窗户前面！不要信房东的话，地下室东墙后面是空的，那个东西就藏在墙里！”",
                ),
            ],
        ),
        _scene(
            "corbitt_master_bedroom",
            "科比特宅二楼科比特主卧",
            "沃尔特·科比特生前独居的主卧宽大却阴寒如停尸房。褪色天鹅绒窗帘半掩临街高窗，"
            "一张异常沉重的雕花铸铁大床横亘窗前，地板刻出两道新鲜笔直的深槽。旧书桌与五斗柜"
            "散落着发霉皮革日记，床头柜暗格半掩，空气冷得呼出白雾。",
            "经典名场面！原典《鬼屋》最具代表性的恐怖机关——暴起铸铁大床撞窗袭击（Iconic Haunted "
            "Iron Bed Attack）！调查员踏入主卧靠近铁床或高窗时，地下室中的科比特消耗魔力以念力驱使"
            "沉重铁床骤然暴起猛撞过来，企图将调查员撞穿二楼玻璃窗摔落街头！受害者须通过闪避（Dodge）"
            "或敏捷（DEX）检定，失败则被狠狠撞出窗户坠落受 1D6 伤害并损失 0/1D4 理智！"
            "主卧旧书桌上的沃尔特·科比特秘密日记为第四条独立核心真相线索；床头柜暗格藏有打开一楼"
            "地下室锁门的老宅生锈铁钥匙 corbitt_iron_key。",
            [
                _exit("corbitt_upstairs_hall", "离开科比特主卧返回二楼走廊与浴室"),
            ],
            [
                _obj(
                    "haunted_iron_bed",
                    "暴起撞窗的雕花铸铁大床",
                    "四根漆黑雕花铁柱冰冷刺骨，床脚下方地板刻满反复高速撞向二楼高窗的深槽。",
                    reveals="clue_haunted_bed_attack",
                    tags=["trap", "hazard", "dodge", "classic_haunting"],
                    interaction="铁床骤然发出金属尖啸朝你猛扑撞向高窗！必须立刻通过闪避/DEX 检定，否则将被撞破窗框摔出二楼（受 1D6 坠落/钝击伤害及 0/1D4 SAN）；惊魂未定间你瞥见床底刻着沉思教堂念力导引符。",
                ),
                _obj(
                    "corbitt_private_journals",
                    "沃尔特·科比特的皮革秘密日记（Handout 9）",
                    "暗褐色小牛皮日记散落着泛黄夹页，工整字迹在后半册扭曲为狂乱的神话拉丁祷文。",
                    reveals="clue_corbitt_journals_truth",
                    tags=["investigate", "truth", "occult", "handout"],
                    interaction="日记亲笔披露真相：科比特研习《伊波恩之书》习得「支配术」「肉体保护（2D6 护甲池）」「召唤/束缚次元蹒跚者」，于 1866 年自封地下室东墙夹室，借黑曜石祭坛延续不死生命，唯惧毁其真身、圣水破法与焚毁祭坛。",
                ),
                _obj(
                    "bedroom_iron_key_cache",
                    "主卧床头暗格与生锈地下室铁钥匙",
                    "五斗柜旁床头桌底板松动，暗格内静卧着一把沾染陈年蜡油与煤灰的沉重铁钥匙。",
                    reveals="clue_bedroom_iron_key",
                    yields_item={
                        "item_id": "corbitt_iron_key",
                        "name": "老宅地下室生锈铁钥匙",
                        "description": "科比特主卧床头暗格找到的沉重铁钥匙，正好开启一楼玄关与厨房通往地下室的锁闭木门。",
                        "item_type": "key",
                    },
                    tags=["takeable", "key", "spot_hidden"],
                    interaction="你摸出沉甸甸的老宅地下室生锈铁钥匙（corbitt_iron_key），齿痕沾着陈年蜡油与煤灰，正合楼下地下室铁锁。",
                ),
            ],
        ),
        _scene(
            "corbitt_cellar",
            "科比特宅地下室",
            "湿滑陡峭的阶梯向下没入闷暗阴冷的地下室。成堆黑煤与杂物间窸窣攒动着成群眼泛红光的"
            "巨鼠（Rat Swarm），锈蚀工具架上方悬着一把寒光凛冽的剔骨匕首；东侧灰泥砖墙灰浆色泽"
            "明显偏新，轻敲竟传出沉闷空响，砖缝间不断渗出令人作呕的尸腐与松脂寒气。",
            "100% 还原原典地下室三大名场面！"
            "1）地下室黑鼠群（cellar_rat_horde）：受科比特心智操控扑咬来客（伤害 1D3，火光/提灯可驱散），"
            "但全体鼠群惊恐地避开东侧空心灰泥砖墙。"
            "2）漂浮魔法匕首（Floating Magical Dagger）：科比特每回合消耗 1 MP 远程驱动，精确原典数据："
            "命中 50%，伤害 1D3+1D4（DB），理智 0/1D3；调查员可通过闪避、格挡或力量/意志对抗抢夺该匕首"
            "（corbitt_magic_dagger），呼应维托里奥“用恶魔自己的武器制服他”的经典破法！"
            "3）空心灰泥砖墙（hollow_plaster_brick_wall）：敲击作空响，可用铁撬棍/强力硬砸破墙（DC 14）"
            "或侦查撬开活砖拨动铁制暗栓 sanctum_latch，闯入东侧隐藏夹墙密室 corbitt_secret_chamber！",
            [
                _exit(
                    "corbitt_foyer_living",
                    "沿地下室正梯返回一楼玄关与客厅",
                    locked=True,
                    key="corbitt_iron_key",
                    dc=13,
                ),
                _exit(
                    "corbitt_kitchen_storage",
                    "沿侧梯返回一楼厨房与后储藏室",
                    locked=True,
                    key="corbitt_iron_key",
                    dc=13,
                ),
                _exit(
                    "corbitt_secret_chamber",
                    "空心灰泥砖墙后的地下室夹墙密室",
                    locked=True,
                    key="sanctum_latch",
                    dc=14,
                    description="伪装成承重墙的东侧空心灰泥砖壁，可砸墙硬破或拨开隐藏暗栓进入。",
                ),
            ],
            [
                _obj(
                    "cellar_rat_swarm",
                    "煤堆间躁动的黑鼠群",
                    "黑压压的鼠群挤在西侧煤堆间焦躁低嘶，红眼直勾勾盯向闯入者却死活不敢靠近东墙。",
                    reveals="clue_cellar_rat_swarm",
                    tags=["investigate", "hazard", "nature"],
                    interaction="你举高防风提灯逼退扑咬而来的鼠群（失手遭咬受 1D3 伤害），清晰看到所有老鼠都极度畏惧东侧那片异常干燥的新砌灰泥砖墙。",
                ),
                _obj(
                    "floating_magical_dagger",
                    "凌空袭杀的漂浮魔法匕首",
                    "一把磨得雪亮的屠宰剔骨匕首违背重力腾空悬停，刃尖森然锁定咽喉。",
                    reveals="clue_floating_dagger_mechanics",
                    yields_item={
                        "item_id": "corbitt_magic_dagger",
                        "name": "科比特的漂浮魔法匕首",
                        "description": "科比特耗 1 MP/回合隔空驱动的附魔匕首（原典 50% 命中，1D3+1D4 伤害）；夺下后可反手刺穿科比特干尸！",
                        "item_type": "weapon",
                        "effects": {"damage_dice": "1D3+1D4", "skill": "格斗", "magical": True, "anti_corbitt": True},
                    },
                    tags=["trap", "hazard", "combat", "takeable", "classic_haunting"],
                    interaction="寒光匕首骤然破空疾刺而来（50% 命中，1D3+1D4 伤害，科比特耗 1 MP/回合）！你惊险格开或以力量/意志对抗将这把附魔匕首（corbitt_magic_dagger）夺入手中。",
                ),
                _obj(
                    "hollow_plaster_brick_wall",
                    "敲击作响的东侧空心灰泥砖墙",
                    "东墙下方一块六英尺宽的灰泥砌砖灰浆偏新，指节轻叩竟回荡起空洞闷响。",
                    reveals="clue_hollow_wall_chamber",
                    yields_item={
                        "item_id": "sanctum_latch",
                        "name": "东墙砖缝隐藏铁栓",
                        "description": "撬松空心灰泥砖缝露出的隐藏铁栓，拨动即可悄无声息拉开夹墙密室入口（亦可用撬棍砸破）。",
                        "item_type": "key",
                    },
                    tags=["hidden", "mechanism", "athletics", "spot_hidden"],
                    interaction="砖缝间渗出防腐黑油与冰冷尸臭！你撬松活砖摸到一枚铁制暗栓（sanctum_latch），也可直接抡起铁撬棍将这堵空心灰泥砖墙砸穿。",
                ),
            ],
        ),
        _scene(
            "corbitt_secret_chamber",
            "地下室夹墙密室",
            "破开空心灰泥砖墙，逼仄窒息的夹墙墓室展露眼前，浓烈松脂、腐肉与陈年黑油味呛得人"
            "几乎窒息。石棺台与刻满三眼亵渎符文的黑曜石祭坛前，裹着发霉维多利亚礼服的干瘪枯尸"
            "沃尔特·科比特猛然睁开燃烧暗红幽光的双眼，枯骨利爪在刺骨寒气中缓缓抬起！",
            "最终 Boss 战！直视沃尔特·科比特干尸需理智检定 1/1D8！"
            "精确 CoC 7e Quick-Start 原典属性："
            "STR 90, CON 115, SIZ 55, DEX 35, INT 80, POW 90, HP 16, MP 18, Build +1, DB +1D4, "
            "MOV 8, Dodge 17%, Fighting/Claws 50% (1D3+1D4 + 幸运/CON 尸毒谵妄检定), "
            "Floating Dagger 50% (1D3+1D4, 1 MP/round), Flesh Ward (2D6 护甲池), "
            "法术：Dominate（支配术）/ Flesh Ward（肉体保护）/ Summon-Bind Dimensional Shambler"
            "（召唤/束缚次元蹒跚者）。"
            "克制破局：1）艾琳高信任（>=60）移交的铜质圣水瓶（holy_water_vial）可击溃其肉体保护并阻断施法；"
            "2）使用夺下的漂浮魔法匕首（corbitt_magic_dagger）或烈火重创其真身；"
            "3）消灭科比特干尸（set_flag: corbitt_destroyed=true）并砸毁/焚毁黑曜石祭坛"
            "（set_flag: house_purified=true）即可触发真结局！",
            [
                _exit("corbitt_cellar", "钻出空心砖墙退回地下室"),
            ],
            [
                _obj(
                    "obsidian_ritual_altar",
                    "三眼黑曜石祭坛与沉思教堂秘仪手札",
                    "冰冷黑曜石雕成的祭坛刻满三眼徽记，焦黑手札正持续向干尸灌注异界魔力。",
                    reveals="clue_secret_chamber_altar",
                    tags=["ritual", "destructible", "ending", "occult"],
                    interaction="手札详载沉思教堂以恐惧与祭坛锚定不死之身的秘仪；唯有砸毁或以烈火焚毁这座黑曜石祭坛，才能彻底净化谢夫街 20 号。",
                ),
                _obj(
                    "corbitt_burial_slab",
                    "浸满防腐黑油的石棺台",
                    "石棺台边缘留有几道刺眼的苍白灼蚀焦痕，隐约散发出旧教堂圣油与祝福圣水的气味。",
                    reveals="clue_corbitt_holy_weakness",
                    tags=["investigate", "weakness"],
                    interaction="你辨认出那是祝福圣水留下的克制灼痕——泼洒圣水可瓦解科比特的「肉体保护（2D6 护甲池）」并打断咒文，而夺下的附魔匕首与烈火同样能直击其真身。",
                ),
            ],
        ),
    ]


def _build_rooms() -> list[dict[str, Any]]:
    return _build_investigation_rooms() + _build_corbitt_house_rooms()


def _build_investigation_clues() -> list[dict[str, Any]]:
    """Build all 20 clues & handouts across the 6 Boston investigation sites."""
    return [
        # --- 1. knott_office (3 clues) ---
        _clue(
            "clue_knott_commission",
            "诺特的委托函与每日 20 美元合同",
            "房东史蒂芬·诺特开出每日 $20 美元报酬外加 $20 预付开支，交付谢夫街 20 号科比特旧宅正门钥匙，要求查清闹鬼流言。",
            "诺特低价买下老宅却屡因房客发疯而无人问津，急切希望调查员出具安全证明或清除异常，以便尽快转租出售。",
            "surface",
            "knott_office",
            keywords=["每日20美元委托", "预付20美元经费", "谢夫街20号钥匙"],
        ),
        _clue(
            "clue_macario_background",
            "马卡里奥租约背景与涂改平面图",
            "前任房客维托里奥与加布里埃拉·马卡里奥 1918 年入住后陷入疯狂送院；诺特提供的平面图悄悄擦改了地下室东墙尺寸。",
            "诺特刻意淡化历任房客惨案，其手绘平面图的地下室进深似乎比整栋房屋占地少了约六英尺。",
            "surface",
            "knott_office",
            keywords=["马卡里奥1918年入住", "地下室平面图少六英尺"],
        ),
        _clue(
            "clue_boston_leads_map",
            "波士顿五大调查线索地图",
            "标注了《波士顿环球报》旧报室、波士顿中央图书馆、波士顿市政记录厅、罗克斯伯里精神病院与北端科比特旧宅的出行路线。",
            "在直闯凶宅前先走访报社、图书馆、法院档案室、精神病院与沉思教堂废墟，可拼凑出科比特旧宅七十年的完整黑历史。",
            "surface",
            "knott_office",
            keywords=["五大调查地点", "波士顿旧报与市政档案"],
        ),
        # --- 2. boston_globe (4 clues) ---
        _clue(
            "clue_globe_1880_1914_timeline",
            "Handout 1：《波士顿环球报》1918 年未刊发特稿",
            "1880 年法国移民一家惨遭连环意外（父母惨死、子女残废）、1909 年住户全家突发重病、1914 年长子发狂持厨房刀自尽。",
            "这份被压下未发行的 1918 年特稿串联起谢夫街 20 号近四十年的诡异惨剧，每一户房客都在短短数月内家破人亡或仓皇逃离。",
            "surface",
            "boston_globe",
            keywords=["1880年法国移民惨案", "1909年全家暴病", "1914年长子持刀自尽"],
        ),
        _clue(
            "clue_globe_macario_tragedy",
            "Handout 2：1918–1920 年马卡里奥一家惨剧报道",
            "1918 年入住的意大利移民维托里奥·马卡里奥发狂伤妻，与精神崩溃的加布里埃拉双双收治于罗克斯伯里精神病院，两子送往巴尔的摩寄养。",
            "报道附有罗克斯伯里精神病院收治记录，直指马卡里奥夫妇正是活着的最后一批近距离目击者。",
            "surface",
            "boston_globe",
            keywords=["维托里奥与加布里埃拉入院", "保罗与弗兰克寄养巴尔的摩"],
        ),
        _clue(
            "clue_globe_chapel_whisper",
            "1912 年被压稿的沉思教堂突袭风闻",
            "残缺清样提到波士顿警方曾于 1912 年秘密突袭贫民区的“沉思教堂”，因政界压制未能见报，刑事密档封存于市政记录厅。",
            "剪报边缘留有记者批注，怀疑沉思教堂的邪教活动与波士顿北端谢夫街一带的失踪和怪事存在隐秘牵连。",
            "deep",
            "boston_globe",
            keywords=["1912年沉思教堂突袭压稿", "市政记录厅刑事密档"],
        ),
        _clue(
            "clue_globe_corbitt_name",
            "北端旧屋索引：原屋主沃尔特·科比特",
            "旧报屋主索引查明谢夫街 20 号最早的主人是十九世纪怪人沃尔特·科比特，其 1852 与 1866 年司法记录藏于波士顿中央图书馆。",
            "顺着沃尔特·科比特之名追查中央图书馆与市政记录厅，便可揭开老宅诅咒的源头。",
            "surface",
            "boston_globe",
            keywords=["原屋主沃尔特·科比特", "1852与1866年诉讼"],
        ),
        # --- 3. central_library (3 clues) ---
        _clue(
            "clue_library_1852_lawsuit",
            "Handout 3：1852 年邻里起诉沃尔特·科比特案",
            "1852 年多位邻居联名起诉沃尔特·科比特，控告其深居简出、行迹骇人且涉嫌邪术恶行，试图通过法院将其驱逐，最终败诉。",
            "庭审记录显示科比特早年便因阴森习性与可疑仪式遭到整条街的畏惧与排斥，但背后似乎有隐秘势力替他撑腰。",
            "surface",
            "central_library",
            keywords=["1852年邻里起诉科比特", "驱逐诉讼败诉"],
        ),
        _clue(
            "clue_library_1866_burial",
            "Handout 4：1866 年科比特死亡与地下室安葬争议",
            "核心真相一：1866 年沃尔特·科比特身故，遗嘱坚持按沉思教堂古法葬于自家地下室；邻里诉讼阻拦再次败诉，遗体从未迁出谢夫街 20 号。",
            "《1866 年波士顿城事纪略》证实原屋主的尸体至今仍被封葬在科比特旧宅地下室之中。",
            "truth",
            "central_library",
            is_core=True,
            keywords=["1866年科比特死后葬于地下室", "遗体从未迁出谢夫街20号"],
        ),
        _clue(
            "clue_library_chapel_history",
            "波士顿宗教志：沉思教堂历史渊源",
            "史料记载“沉思教堂暨赐秘之主教会”曾盘踞波士顿旧城区，与沃尔特·科比特渊源极深，1912 年遭取缔大火后化为荒废残垣。",
            "条目附注该教会崇拜古老黑暗之主，其遗留废墟与地下室据称从未被警方彻底清理。",
            "deep",
            "central_library",
            keywords=["沉思教堂暨赐秘之主教会", "1912年大火焚毁废墟"],
        ),
        # --- 4. hall_of_records (3 clues) ---
        _clue(
            "clue_will_michael_thomas",
            "Handout 5：产权地契与 1866 年科比特遗嘱",
            "1866 年遗嘱正式指定沉思教堂牧师迈克尔·托马斯（Pastor Michael Thomas）为遗嘱执行人，要求将科比特安葬于地下室并将老宅托管于教会。",
            "产权流转表明此后数十年老宅一直受邪教暗中控制，直到 1912 年教派覆灭才被市政拍卖并最终落入史蒂芬·诺特手中。",
            "deep",
            "hall_of_records",
            keywords=["迈克尔·托马斯牧师为遗嘱执行人", "1866年遗嘱地下室安葬"],
        ),
        _clue(
            "clue_1912_chapel_raid",
            "Handout 6：1912 年 5 月 7 日警局突袭沉思教堂密档",
            "核心真相二：1912 年 5 月 7 日警方秘密突袭沉思教堂，激战大火致 3 名警员与 17 名教徒丧生、54 名教徒被捕；迈克尔·托马斯牧师获刑 40 年并于 1917 年越狱在逃！",
            "密档附卷证实沃尔特·科比特乃沉思教堂大祭司，其遗体与维系不死意志的黑曜石祭坛仍秘藏在谢夫街 20 号地下室，警方当年并未搜剿该宅。",
            "truth",
            "hall_of_records",
            is_core=True,
            keywords=["1912年突袭54人被捕", "3名警员17名教徒丧生", "迈克尔·托马斯40年刑期1917年越狱"],
        ),
        _clue(
            "clue_tax_map_chapel_and_cellar",
            "市政税务测绘蓝图：教堂旧址与地下室夹层",
            "蓝图标明沉思教堂废墟在波士顿旧城区贫民巷的具体位置，并暴露谢夫街 20 号地下室原始测绘比现存房间宽出整整六英尺。",
            "多出的六英尺位于地下室东侧墙体之后，恰好足够封筑一间隐蔽的墓室夹层。",
            "deep",
            "hall_of_records",
            keywords=["沉思教堂废墟坐标", "地下室东墙六英尺隐藏夹层"],
        ),
        # --- 5. roxbury_sanitarium (3 clues) ---
        _clue(
            "clue_vittorio_red_eyes_dagger",
            "维托里奥的红眼恶影证言与素描本",
            "维托里奥·马卡里奥在炭笔素描中画出地下室东墙后的燃烧红眼、二楼撞人铁床与凌空飞刀，并嘶喊“用恶魔自己的武器才能制服他”！",
            "这句看似疯癫的呐喊直指破局关键：夺下地下室那把受科比特念力操控的漂浮匕首，可反过来重创这具不死干尸。",
            "deep",
            "roxbury_sanitarium",
            keywords=["东墙后燃烧红眼", "用恶魔自己的武器制服他", "维托里奥素描"],
        ),
        _clue(
            "clue_gabriela_testimony",
            "加布里埃拉·马卡里奥的住院证言",
            "加布里埃拉含泪证实 1918–1920 年老宅接连发生二楼天花板渗血、主卧重物猛撞与儿童房低语，丈夫下地下室撞见红眼干尸后彻底崩溃。",
            "她警告调查员绝不要单独留在二楼科比特主卧的窗前，也不要轻信房东史蒂芬·诺特的说辞。",
            "deep",
            "roxbury_sanitarium",
            keywords=["加布里埃拉目击证言", "二楼天花板渗血与主卧异动"],
        ),
        _clue(
            "clue_macario_children_and_tie",
            "保罗与弗兰克寄养档案及病历远亲划痕",
            "档案记录马卡里奥夫妇的两个孩子保罗（Paolo）与弗兰克（Frank）已转送巴尔的摩亲戚寄养；病历被划掉的紧急联系人隐约可见“E. Harper”及老神父赠圣水备注。",
            "这条私密线索暗示同行女记者艾琳·哈珀与马卡里奥家存在隐秘亲缘；当她对你充分信任（>=60）时便会坦白一切并交出关键克制圣物。",
            "deep",
            "roxbury_sanitarium",
            keywords=["保罗与弗兰克寄养巴尔的摩", "病历划痕E. Harper", "老神父的圣水"],
        ),
        # --- 6. chapel_of_contemplation (4 clues) ---
        _clue(
            "clue_chapel_floor_trap",
            "沉思教堂三眼邪符与腐朽地板 1D6 塌陷陷阱",
            "残墙上绘着沉思教堂的三眼亵渎徽记，主厅松木地板已彻底腐朽——贸然踩踏将塌穿坠入十英尺下的地下室并承受 1D6 坠落伤害。",
            "谨慎侦查并沿承重石梁攀降可安全进入塌陷地下室瓦砾层，搜寻 1912 年大火遗留的邪教密藏。",
            "surface",
            "chapel_of_contemplation",
            keywords=["腐朽木地板1D6坠落陷阱", "三眼邪教徽记"],
        ),
        _clue(
            "clue_chapel_two_skeletons",
            "塌陷地下室的两具邪教徒白骨",
            "瓦砾与焦梁下压着两具身穿残破长袍的沉思教堂教徒白骨（1912 年突袭大火遇难者，目睹 SAN 0/1D3），暗袋留有谢夫街 20 号的密令残片。",
            "遗骸表明 1912 年大火中有教徒试图抢救教堂档案与秘典却被塌方活埋，正因如此关键记录与典籍才得以留存于瓦砾之下。",
            "surface",
            "chapel_of_contemplation",
            keywords=["两具邪教徒白骨", "1912年大火活埋"],
        ),
        _clue(
            "clue_chapel_records_truth",
            "Handout 7：沉思教堂焦黑教务记录",
            "核心真相三：教堂教务日记明文记载，迈克尔·托马斯牧师已按沃尔特·科比特遗愿及教会古法，将其封葬在谢夫街 20 号自家地下室东墙夹室，借黑曜石祭坛维系其不死存在。",
            "记录不仅铁证科比特干尸藏于自家地下室东侧夹墙，更说明唯有摧毁干尸真身与黑曜石祭坛方可彻底终止长达半世纪的诅咒。",
            "truth",
            "chapel_of_contemplation",
            is_core=True,
            keywords=["沉思教堂教务日记", "科比特封葬谢夫街20号地下室夹墙"],
        ),
        _clue(
            "clue_liber_ivonis_spells",
            "Handout 8：拉丁文神话典籍《伊波恩之书》（Liber Ivonis）",
            "塌陷地下室铁箱中藏着发霉拉丁文手抄本《伊波恩之书》（Liber Ivonis），详载「支配术」「肉体保护（2D6 护甲池）」「召唤/束缚次元蹒跚者」等神话法术与破法警示。",
            "粗读即令理智动摇（SAN -1D4），但也让调查员彻底看穿科比特的三大神话法术体系及肉体保护护甲池的消耗规律。",
            "deep",
            "chapel_of_contemplation",
            keywords=["伊波恩之书Liber Ivonis", "肉体保护2D6护甲池", "支配术与召唤次元蹒跚者"],
        ),
    ]


def _build_house_clues() -> list[dict[str, Any]]:
    """Build all 19 clues & hazards across the 7 areas of Corbitt House."""
    return [
        # --- 7. corbitt_foyer_living (3 clues) ---
        _clue(
            "clue_foyer_damp_atmosphere",
            "客厅渗液墙纸与墙体脉动",
            "一楼玄关、客厅与餐厅潮湿发霉，鼓泡墙纸渗出腥冷暗红黏液（理智 0/1D3），贴墙可闻地底传来的缓慢心跳与鼠群奔走声。",
            "整栋老宅的砖木结构已被地下室的邪术浸染，将活人的惊恐持续输送给地底潜伏的不死存在。",
            "surface",
            "corbitt_foyer_living",
            keywords=["客厅渗液墙纸", "老宅地底心跳脉动"],
        ),
        _clue(
            "clue_foyer_gramophone_warning",
            "自转留声机的拉丁祷文警告",
            "无人上弦的老式留声机骤然自行旋转，沙哑低沉的沉思教堂拉丁语祷文恫吓来客立刻滚出老宅。",
            "神秘学或拉丁语检定可辨认这是「支配术（Dominate）」的催眠震慑前奏，意在瓦解活人意志。",
            "deep",
            "corbitt_foyer_living",
            keywords=["留声机拉丁语警告", "支配术催眠前奏"],
        ),
        _clue(
            "clue_cellar_door_marks",
            "地下室锁门内侧的绝望抓痕",
            "楼梯下反锁的地下室木门内侧布满指甲抓挠深痕；需二楼主卧藏着的生锈铁钥匙（corbitt_iron_key）或撬锁/破门（DC 13）开启。",
            "曾有受害者被科比特隔空锁死在地下室里；从二楼取得铁钥匙即可无声开锁，避免打草惊蛇。",
            "surface",
            "corbitt_foyer_living",
            keywords=["地下室锁门抓痕", "老宅生锈铁钥匙"],
        ),
        # --- 8. corbitt_kitchen_storage (3 clues) ---
        _clue(
            "clue_kitchen_missing_knife",
            "厨房燃木炉灶鼠迹与缺失的剔骨匕首",
            "铸铁燃木炉灶烟道满是新鲜鼠爪印，厨房木刀架恰好缺失一把长刃剔骨匕首，直指 1914 年自杀惨剧与地下室飞刃。",
            "厨房内四处可见老鼠啃咬痕迹，这把失踪的长刃剔骨匕首已被地下室的邪灵据为念力凶器。",
            "surface",
            "corbitt_kitchen_storage",
            keywords=["铸铁燃木炉灶", "缺失长刃剔骨匕首"],
        ),
        _clue(
            "clue_storage_foul_odor",
            "反锁后储藏室的腐臭与铸铁撬棍",
            "打开厨房后侧三间反锁的狭窄储藏室，腐烂木柴与死鼠散发出令人作呕的恶臭，角落藏着沉重铸铁撬棍（heavy_crowbar）。",
            "这根厚重的铸铁撬棍既可防身（1D6+DB），更是稍后在地下室砸穿东侧空心灰泥砖墙的绝佳工具。",
            "surface",
            "corbitt_kitchen_storage",
            keywords=["三间反锁后储藏室", "沉重铸铁撬棍"],
        ),
        _clue(
            "clue_kitchen_cellar_draft",
            "厨房侧地下室梯门的尸腐冷风",
            "厨房通往地下室的侧门缝持续倒灌夹杂陈年松脂与腐肉气息的刺骨阴风，楼下回荡着金属刮壁锐响。",
            "侧梯与正梯同样被地下室大锁封死，门后传来的金属轻响正是那把悬浮戒备的魔法匕首。",
            "surface",
            "corbitt_kitchen_storage",
            keywords=["厨房侧地下室门", "松脂尸腐冷风"],
        ),
        # --- 9. corbitt_upstairs_hall (3 clues) ---
        _clue(
            "clue_upstairs_bleeding_ceiling",
            "二楼走廊渗血天花板与沉重闷响",
            "二楼走廊石膏天花板缓缓渗出粘稠暗红血渍并伴随主卧传来的沉重撞击声（直视理智 0/1D3）。",
            "渗出血污系科比特制造的灵异威慑，而主卧的沉重撞击正预示着二楼最致命的铁床陷阱。",
            "deep",
            "corbitt_upstairs_hall",
            keywords=["二楼走廊天花板渗血", "主卧沉重撞击声"],
        ),
        _clue(
            "clue_bathroom_chill_drain",
            "二楼阴冷浴室与排水管低沉诵经",
            "二楼浴室铸铁浴缸蓄满铁锈色死水，俯近排水管竟可听见顺着管道从地下室传来的低哑拉丁语吟诵（理智 0/1D2）。",
            "老宅管道直通地下室砖壁，证实楼上一切异象的真正施法源头就在脚下的地下室之中。",
            "surface",
            "corbitt_upstairs_hall",
            keywords=["二楼浴室浊水浴缸", "排水管地下室诵经声"],
        ),
        _clue(
            "clue_hall_drag_marks",
            "指向主卧的沉重金属刮槽",
            "二楼走廊至主卧门槛的木地板刻着新鲜深槽与铁锈碎屑，暗示主卧内某件沉重铸铁家具曾多次高速撞击窗框。",
            "提前察觉这些铁脚拖痕能让调查员步入科比特主卧时提高警觉，避免猝不及防被撞出二楼高窗。",
            "surface",
            "corbitt_upstairs_hall",
            keywords=["主卧门口铁器刮槽", "铸铁床撞窗预警"],
        ),
        # --- 10. corbitt_small_bedrooms (2 clues) ---
        _clue(
            "clue_children_drawings_bed_warning",
            "保罗与弗兰克的蜡笔画预警",
            "二楼儿童房里保罗与弗兰克留下的蜡笔画生动画着“隔壁主卧会飞撞窗户的大铁床”与“地下室墙里的红眼老人”。",
            "孩子的直觉最精准地记录了老宅的两大杀机：主卧暴起的铸铁大床与地下室东墙内的不死干尸。",
            "deep",
            "corbitt_small_bedrooms",
            keywords=["保罗与弗兰克蜡笔画", "主卧飞床与墙内红眼"],
        ),
        _clue(
            "clue_macario_left_note",
            "加布里埃拉遗留在次卧衣柜的警告便笺",
            "次卧衣柜暗角藏着加布里埃拉逃离前仓促写下的便笺：“绝别靠近主卧窗户！地下室东墙是空的，恶魔就睡在墙里！”",
            "这封字迹颤抖的私密便笺与精神病院访谈及市政测绘蓝图相互印证，彻底锁定地下室东墙密室。",
            "deep",
            "corbitt_small_bedrooms",
            keywords=["加布里埃拉衣柜便笺", "别靠近主卧窗户", "地下室东墙为空心"],
        ),
        # --- 11. corbitt_master_bedroom (3 clues) ---
        _clue(
            "clue_haunted_bed_attack",
            "经典名场面：暴起撞窗的铸铁大床",
            "科比特主卧沉重的雕花铸铁大床会受念力驱使骤然暴起，把靠近窗口的调查员狠狠撞穿二楼玻璃窗（闪避/DEX 失败受 1D6 伤害且理智 0/1D4）。",
            "床架底面刻着反写的沉思教堂念力导引符，证明整栋二楼都处在地下室施法者的远程监视之下。",
            "deep",
            "corbitt_master_bedroom",
            keywords=["暴起铁床撞出二楼窗户", "床底念力导引符"],
        ),
        _clue(
            "clue_corbitt_journals_truth",
            "Handout 9：沃尔特·科比特的秘密日记",
            "核心真相四：科比特在皮革日记中亲笔记录了研习《伊波恩之书》、于 1866 年自封地下室东墙夹室，靠「肉体保护（2D6）」「支配术」与黑曜石祭坛永生的全过程。",
            "日记坦言他虽拥有强韧不死之躯与魔法护甲，却极度畏惧祝福圣水破法、被反夺的自家附魔匕首以及焚毁黑曜石祭坛。",
            "truth",
            "corbitt_master_bedroom",
            is_core=True,
            keywords=["科比特秘密日记", "自封地下室东墙夹室", "畏惧圣水与毁坛"],
        ),
        _clue(
            "clue_bedroom_iron_key",
            "主卧床头暗格里的生锈地下室铁钥匙",
            "二楼科比特主卧床头暗格藏着沾满蜡油与煤灰的沉重铁钥匙（corbitt_iron_key），正好开启一楼反锁的地下室木门。",
            "钥匙使用痕迹极重，说明科比特生前长年独自往返于主卧与地下室夹墙密室之间举行禁忌仪式。",
            "surface",
            "corbitt_master_bedroom",
            keywords=["主卧暗格生锈铁钥匙", "开启地下室锁门"],
        ),
        # --- 12. corbitt_cellar (3 clues) ---
        _clue(
            "clue_cellar_rat_swarm",
            "地下室受控黑鼠群与东墙异样回避",
            "地下室煤堆间受科比特心智驱使的躁动黑鼠群会扑咬闯入者（伤害 1D3，火光可驱退），但所有老鼠都惊恐地避开东侧新砌灰泥砖墙。",
            "野兽对不死邪灵的本能恐惧再一次准确标出了东侧空心灰泥砖墙背后的藏尸密室。",
            "surface",
            "corbitt_cellar",
            keywords=["地下室黑鼠群1D3撕咬", "鼠群回避东侧灰泥砖墙"],
        ),
        _clue(
            "clue_floating_dagger_mechanics",
            "漂浮魔法匕首（50%，1D3+1D4，1 MP/回合）",
            "科比特每回合耗 1 MP 隔空驱动这把寒光剔骨匕首凌空突刺（原典 50% 命中，1D3+1D4 伤害）；通过力量/格斗或意志对抗即可抢夺为己用！",
            "夺下科比特的漂浮魔法匕首（corbitt_magic_dagger）不仅切断了他的远程杀招，更印证了维托里奥“用恶魔自己的武器击败他”的预言。",
            "deep",
            "corbitt_cellar",
            keywords=["漂浮魔法匕首50%命中1D3+1D4", "每回合消耗1MP", "夺刀反杀科比特"],
        ),
        _clue(
            "clue_hollow_wall_chamber",
            "空心东侧灰泥砖墙与隐藏铁栓",
            "东侧新砌灰泥砖墙敲击传出沉闷空响，可用沉重撬棍强行砸穿（DC 14）或撬松活砖拉动铁制暗栓（sanctum_latch）进入夹墙密室。",
            "砖缝间渗出防腐黑油与刺骨尸腐寒风，墙后便是沉睡了半个多世纪的沃尔特·科比特干尸。",
            "deep",
            "corbitt_cellar",
            keywords=["空心灰泥砖墙", "砖缝隐藏铁栓sanctum_latch"],
        ),
        # --- 13. corbitt_secret_chamber (2 clues) ---
        _clue(
            "clue_secret_chamber_altar",
            "地下室夹墙密室：三眼黑曜石祭坛与邪教手札",
            "黑曜石祭坛是沉思教堂维系科比特魂魄与老宅怨诅的仪式核心；唯有消灭干尸并砸毁或焚毁祭坛，才能彻底净化谢夫街 20 号。",
            "手札记载只要祭坛尚存，科比特残魂便会借恐惧与黑夜卷土重来，吞噬下一批不知情的波士顿房客。",
            "deep",
            "corbitt_secret_chamber",
            keywords=["三眼黑曜石祭坛枢纽", "砸毁焚毁祭坛净化老宅"],
        ),
        _clue(
            "clue_corbitt_holy_weakness",
            "石棺台圣水灼痕与「肉体保护」破甲弱点",
            "石棺台留有祝福圣水留下的苍白灼蚀焦痕：泼洒铜质圣水瓶可瞬间击溃科比特的「肉体保护（2D6 护甲池）」并打断施法，烈火与夺下的附魔匕首亦可重创其真身。",
            "若与女记者艾琳·哈珀建立充分信任（信任 >= 60），她主动移交的铜质圣水瓶将成为决战翻盘的制胜王牌。",
            "deep",
            "corbitt_secret_chamber",
            keywords=["圣水击溃肉体保护2D6", "祝福圣水与烈火弱点"],
        ),
    ]


def _build_clues() -> list[dict[str, Any]]:
    return _build_investigation_clues() + _build_house_clues()


def _build_npcs() -> list[dict[str, Any]]:
    """Build all canonical NPCs across Boston investigation sites and Corbitt House."""
    return [
        _npc(
            "landlord_knott",
            "史蒂芬·诺特",
            "科比特旧宅房东（委托人 · 每日 $20 报酬）",
            "衣着考究却神色焦躁的波士顿房产投机商，手指不停叩着红木书桌上的委托合同，一提谢夫街 20 号便下意识避开眼神。",
            "knott_office",
            attitude="neutral",
            trust=50,
            hp=10,
            ac=10,
            skills={"话术": 65, "心理学": 50, "会计": 60, "信用评级": 60},
            secret="他早知谢夫街 20 号历任房客非疯即死且与沉思教堂有关，却为了尽快高价翻修出租而隐瞒 1880–1914 年惨案、擦改地下室东墙平面图，还塞给精神病院护工克拉克 20 美元封口费。他开出每日 20 美元外加 20 美元预付款雇佣调查员查清并平息闹鬼传言。",
            secret_keywords=["诺特隐瞒沉思教堂真相", "故意涂改平面图", "给护工20美元封口费"],
            dialogue_hooks=["商谈每日 20 美元报酬与 20 美元预付款并领取钥匙", "追问前房客马卡里奥一家发疯的经过", "用市政地契与旧报拆穿他的隐瞒"],
        ),
        _npc(
            "globe_archivist_ellis",
            "阿瑟·埃利斯",
            "《波士顿环球报》旧报档案室管理员",
            "戴着绿遮光眼罩的老报人，袖口沾满铅字油墨，对过去四十年波士顿每一桩离奇社会新闻如数家珍。",
            "boston_globe",
            attitude="friendly",
            trust=55,
            hp=9,
            ac=10,
            skills={"图书馆使用": 75, "历史": 60, "侦查": 50},
            secret="1918 年那篇详述 1880/1909/1914 年科比特旧宅惨案的深度特稿被主编压在资料室底盒里，而 1912 年警局突袭沉思教堂的清样也被上头勒令撤稿；他注意到同事艾琳·哈珀最近屡次悄悄来翻查沉思教堂旧闻。",
            secret_keywords=["1918年被压下的特稿", "1912年沉思教堂撤稿"],
            dialogue_hooks=["出示艾琳的记者证调阅 1880–1920 年谢夫街 20 号剪报", "打听 1912 年为何撤下沉思教堂报道"],
        ),
        _npc(
            "librarian_peabody",
            "伊芙琳·皮博迪",
            "波士顿中央图书馆特藏管理员",
            "佩戴玳瑁眼镜、神情一丝不苟的女馆员，能精准报出十九世纪波士顿司法判例与讣告汇编的索书号。",
            "central_library",
            attitude="friendly",
            trust=60,
            hp=9,
            ac=10,
            skills={"图书馆使用": 80, "历史": 70, "神秘学": 40},
            secret="她熟知 1852 年邻里起诉沃尔特·科比特的败诉案卷与 1866 年科比特要求葬于自家地下室的奇特讣告争议，并保留着收录“沉思教堂”条目的稀见旧城宗教志。",
            secret_keywords=["1852年邻里驱逐诉讼", "1866年地下室安葬争议"],
            dialogue_hooks=["请她检索 1852 与 1866 年关于沃尔特·科比特的历史记录", "询问波士顿旧城区沉思教堂的来历"],
        ),
        _npc(
            "records_clerk_harlan",
            "书吏哈兰",
            "波士顿市政记录厅与法院档案书吏",
            "戴着黑袖套的年迈公职书吏，守在铁栅窗口后翻检厚重地契册，对法院封存的旧刑事卷宗讳莫如深。",
            "hall_of_records",
            attitude="neutral",
            trust=45,
            hp=9,
            ac=10,
            skills={"图书馆使用": 65, "法律": 60, "侦查": 45},
            secret="他经手保管着 1866 年指定迈克尔·托马斯牧师为执行人的科比特遗嘱，以及 1912 年 5 月 7 日警方秘密突袭沉思教堂的刑事密档（54 名教徒被捕、3 名警员与 17 名教徒死亡、托马斯牧师判刑 40 年并于 1917 年越狱）。",
            secret_keywords=["迈克尔·托马斯牧师1917年越狱", "1912年突袭54人被捕"],
            dialogue_hooks=["出示信用评级/介绍信或温和说服调阅 1866 年遗嘱", "查证 1912 年 5 月 7 日沉思教堂突袭刑事案卷与市政测绘蓝图"],
        ),
        _npc(
            "vittorio_macario",
            "维托里奥·马卡里奥",
            "发疯的前房客（马卡里奥家男主人）",
            "瘦削憔悴的意大利移民蜷缩在木椅上，眼窝深陷，手指神经质地在桌面反复勾画着一双燃烧红眼与一把凌空悬停的尖刀。",
            "roxbury_sanitarium",
            attitude="suspicious",
            trust=45,
            hp=8,
            ac=10,
            skills={"聆听": 55, "侦查": 50, "心理学": 30},
            secret="他亲眼在科比特宅地下室见过东墙砖缝后那双燃烧的红眼与穿礼服的干瘦老头，曾被科比特心智折磨至发狂伤妻；他反复念叨经典破局真言：“用恶魔自己的武器（漂浮匕首）才能制服他！”且记得远房亲戚曾获老神父祝福的圣水。",
            secret_keywords=["地下室东墙红眼", "用恶魔自己的武器制服他", "老神父圣水交给远亲"],
            dialogue_hooks=["温和安抚（心理学/说服）询问地下室见闻", "拿出炭笔素描本追问漂浮匕首与东墙位置"],
        ),
        _npc(
            "gabriela_macario",
            "加布里埃拉·马卡里奥",
            "精神受创的前房客（维托里奥之妻）",
            "面色苍白的意大利妇人紧握胸前念珠，一听见“谢夫街 20 号”或“二楼卧室”便浑身颤栗、泪水直流。",
            "roxbury_sanitarium",
            attitude="suspicious",
            trust=50,
            hp=8,
            ac=10,
            skills={"聆听": 50, "侦查": 45, "心理学": 40},
            secret="她亲历 1918–1920 年科比特宅二楼天花板渗血、深夜主卧铁床剧震与儿童房墙内低语；她在崩溃前拼死托人将两个男孩保罗（Paolo）与弗兰克（Frank）送往巴尔的摩亲戚家避难，并确认地下室东墙后面藏着害人的红眼恶魔。",
            secret_keywords=["保罗与弗兰克送往巴尔的摩", "加布里埃拉证实地下室东墙密室"],
            dialogue_hooks=["安抚她的情绪询问 1918–1920 年入住经过", "打听保罗与弗兰克的下落及二楼老宅异象"],
        ),
        _npc(
            "dr_mcallister",
            "麦卡利斯特医生",
            "罗克斯伯里精神病院主治医师",
            "身着洁白医师袍的中年精神科医生，佩戴金丝眼镜，谈起马卡里奥夫妇的集体妄想病例时眉头紧锁。",
            "roxbury_sanitarium",
            attitude="friendly",
            trust=55,
            hp=10,
            ac=10,
            skills={"医学": 75, "精神分析": 70, "心理学": 65},
            secret="他从医学角度无法解释维托里奥与加布里埃拉为何在隔离病房中仍同时描述一模一样的“地下室东墙红眼老人”与“二楼撞窗铁床”；他保管着保罗与弗兰克转送巴尔的摩寄养的完整官方记录。",
            secret_keywords=["隔离病房一致幻觉证词", "保罗与弗兰克寄养记录"],
            dialogue_hooks=["说明调查来意请求探视维托里奥与加布里埃拉", "调阅马卡里奥夫妇住院病历与孩子寄养转交档案"],
        ),
        _npc(
            "orderly_clark",
            "护工克拉克",
            "罗克斯伯里精神病院男护工",
            "体格壮硕的男护工腰间挂着沉甸甸的铁钥匙串，回答陌生访客问题前总习惯性地瞄一眼病房走廊尽头。",
            "roxbury_sanitarium",
            attitude="neutral",
            trust=45,
            hp=12,
            ac=11,
            skills={"格斗": 50, "侦查": 45, "聆听": 45},
            secret="房东史蒂芬·诺特上个月塞给他 20 美元封口费，嘱咐他绝不要让记者或私家侦探翻看马卡里奥家的住院病历与紧急联系人记录。",
            secret_keywords=["诺特塞20美元封口费", "封锁马卡里奥病历"],
            dialogue_hooks=["塞小费或以心理学/威吓试探谁曾来打点过", "询问病历上被划掉的联系人"],
        ),
        _npc(
            "cellar_rat_horde",
            "地下室受控黑鼠群",
            "科比特心智操控的成群巨鼠（Rat Swarm）",
            "数十只眼泛妖异红光的漆黑巨鼠在煤堆间涌动低嘶，在地下室不死主人的意念驱使下成群扑向活人，却死死避开东侧空心灰泥砖墙。",
            "corbitt_cellar",
            attitude="hostile",
            trust=0,
            hp=6,
            max_hp=6,
            ac=12,
            armor=0,
            zone="melee",
            skills={"格斗": 40, "闪避": 45, "潜行": 60, "聆听": 65},
            weapons=[
                {"name": "鼠群撕咬", "skill": "格斗", "damage": "1D3", "damage_type": "piercing"},
            ],
            damage_dice="1D3",
            damage_type="piercing",
            vulnerabilities=["fire", "light"],
            secret="黑鼠群受沃尔特·科比特心智驱动干扰闯入者，挥舞火光、防风提灯或制造巨响即可轻易驱散，且它们的集体畏惧直接暴露了东侧空心砖墙后的秘密。",
            secret_keywords=["鼠群受科比特操控", "火光驱散鼠群"],
            dialogue_hooks=["高举提灯或火焰逼退鼠群", "观察鼠群集体回避的东墙区域"],
        ),
        _npc(
            "walter_corbitt",
            "沃尔特·科比特（不死干尸）",
            "沉思教堂大祭司 · 不死干尸（SAN 1/1D8 · 7e 原典数值）",
            "干瘪如焦木的维多利亚老者尸骸裹着霉烂礼服，双目燃烧诡异暗红幽光。精确 CoC 7e 属性："
            "STR 90, CON 115, SIZ 55, DEX 35, INT 80, POW 90, HP 16, MP 18, Build +1, DB +1D4, "
            "MOV 8, Dodge 17%，战前常预施「肉体保护（Flesh Ward，2D6 护甲池）」。",
            "corbitt_secret_chamber",
            attitude="hostile",
            trust=0,
            hp=16,
            max_hp=16,
            ac=14,
            armor=2,
            zone="melee",
            skills={
                "STR": 90,
                "CON": 115,
                "SIZ": 55,
                "DEX": 35,
                "INT": 80,
                "POW": 90,
                "APP": 5,
                "EDU": 80,
                "HP": 16,
                "MP": 18,
                "Build": 1,
                "DB": "+1D4",
                "MOV": 8,
                "闪避": 17,
                "Dodge": 17,
                "格斗": 50,
                "Fighting": 50,
                "漂浮匕首": 50,
                "神秘学": 85,
                "克苏鲁神话": 35,
                "意志": 90,
                "聆听": 70,
                "Flesh_Ward": "2D6",
                "SAN_loss": "1/1D8",
            },
            weapons=[
                {
                    "name": "腐骨利爪（Fighting/Claws）",
                    "skill": "格斗",
                    "skill_value": 50,
                    "damage": "1D3+1D4",
                    "damage_type": "slashing",
                    "effect": "命中后目标须过幸运检定，失败染尸热谵妄；次日须过 CON 检定，失败则持续 1D10 天并永久损 1D10 CON",
                },
                {
                    "name": "漂浮魔法匕首（Floating Dagger）",
                    "skill": "漂浮匕首",
                    "skill_value": 50,
                    "damage": "1D3+1D4",
                    "damage_type": "piercing",
                    "mp_cost": 1,
                    "effect": "科比特每回合消耗 1 MP 隔空驱动，可被力量/意志对抗抢夺反刺",
                },
                {
                    "name": "神话法术（Dominate 支配术 / Flesh Ward 肉体保护 2D6 / Summon-Bind Dimensional Shambler 召唤束缚次元蹒跚者）",
                    "skill": "意志",
                    "skill_value": 90,
                    "damage": "1D8",
                    "damage_type": "psychic",
                    "armor_pool": "2D6",
                    "san_loss": "1/1D8",
                    "spells": ["Dominate", "Flesh Ward", "Summon/Bind Dimensional Shambler"],
                },
            ],
            damage_dice="1D3+1D4",
            damage_type="slashing",
            vulnerabilities=["holy_water", "fire", "corbitt_magic_dagger"],
            secret="沃尔特·科比特完整 7e 原典数据：STR 90 / CON 115 / SIZ 55 / DEX 35 / INT 80 / POW 90 / HP 16 / MP 18 / Build +1 / DB +1D4 / MOV 8 / Dodge 17% / 格斗利爪 50% (1D3+1D4 + CON 尸毒谵妄) / 漂浮匕首 50% (1D3+1D4, 1 MP/回合) / Flesh Ward 肉体保护 (2D6 护甲池) / 法术：Dominate、Flesh Ward、Summon-Bind Dimensional Shambler / 目睹 SAN 损失 1/1D8。泼洒艾琳的铜质圣水瓶（holy_water_vial）可破其肉体保护并阻断法术，夺下的漂浮魔法匕首（corbitt_magic_dagger）与火焰亦可重创其真身，砸毁黑曜石祭坛即可彻底净化凶宅。",
            secret_keywords=["肉体保护2D6护甲池弱点", "圣水破除科比特护甲", "支配术与召唤次元蹒跚者", "夺下漂浮匕首反杀科比特"],
            dialogue_hooks=["趁施法间隙泼洒铜质圣水瓶破除肉体保护", "挥舞夺下的漂浮魔法匕首或烈火攻击干尸并砸毁黑曜石祭坛"],
        ),
    ]


def _build_companion() -> dict[str, Any]:
    return {
        "companion_id": "companion",
        "name": "艾琳·哈珀",
        "role": "《波士顿环球报》调查记者",
        "personality": "冷静、敏锐、执拗得近乎倔强；无论撞见多诡异的异象都坚持先举起相机留证，"
        "对权贵与房东的说辞天然保持怀疑，却会在危急关头死死拽住同伴。",
        "private_ho": "艾琳·哈珀是前任疯掉房客维托里奥与加布里埃拉·马卡里奥一家的远房亲戚"
        "（两个孩子保罗与弗兰克的远房表姐）。她怀疑房东史蒂芬·诺特刻意隐瞒了“沉思教堂”与沃尔特·"
        "科比特的过往，私下藏着铜质圣水瓶（holy_water_vial）与半张沉思教堂剪报（chapel_clipping），"
        "严禁在首回合共享给主角！当信任度 >= 60 时，她会向主角坦白亲戚身份并主动移交铜质圣水瓶"
        "（泼向科比特干尸可破除其「肉体保护」护甲并阻断神话法术）；若信任度 < 30，她会隐瞒圣水并"
        "独自抢拍证据去揭发诺特。",
        "secret_keywords": ["马卡里奥家的远房亲戚", "铜质圣水瓶", "半张沉思教堂剪报", "私藏圣水瓶"],
        "attributes": {
            "STR": 45, "CON": 55, "SIZ": 50, "DEX": 65, "APP": 60,
            "INT": 75, "POW": 65, "EDU": 80, "LUCK": 60,
        },
        "skills": {
            "图书馆使用": 75,
            "侦查": 65,
            "摄影/技艺": 70,
            "心理学": 65,
            "手枪": 45,
            "射击": 45,
            "闪避": 40,
            "聆听": 55,
            "说服": 55,
        },
        "hp": 10,
        "max_hp": 10,
        "san": 65,
        "max_san": 65,
        "ac": 12,
        "speed": 30,
        "trust": 50,
        "inventory": [
            _inv("folding_camera", "柯达折叠相机", "带镁光灯粉的记者相机，可拍摄现场证据。", item_type="tool"),
            _inv("press_pass", "《波士顿环球报》记者证", "便于调阅旧报档案与进入医院探视。", item_type="gear"),
            _inv(
                "revolver_32",
                ".32 左轮手枪",
                "随身防身小口径左轮（伤害 1D8，故障值 100）。",
                item_type="weapon",
                effects={"damage_dice": "1D8", "skill": "手枪", "malfunction": 100},
            ),
            _inv(
                "holy_water_vial",
                "铜质圣水瓶",
                "艾琳私藏的祝福圣水；信任 >= 60 时坦白移交，泼向科比特干尸可破除「肉体保护」护甲并阻断法术。",
                item_type="consumable",
                effects={"breaks_armor": True, "disrupts_spell": True, "damage_dice": "2D6"},
                consumable=True,
            ),
            _inv(
                "chapel_clipping",
                "半张沉思教堂剪报",
                "艾琳私藏的残缺剪报，记录着 1912 年沉思教堂被取缔及马卡里奥一家求援的真相。",
                item_type="clue_item",
            ),
        ],
    }


def build_coc_corbitt_house() -> ModuleBlueprint:
    """Build the 100% unabridged classic CoC 7e module *The Haunting* (``coc_corbitt_house``)."""
    clocks = [
        {
            "clock_id": "corbitt_awakening",
            "title": "午夜怨灵苏醒",
            "max_ticks": 8,
            "start_ticks": 0,
            "description": "每当调查员拖延、触发沉思教堂或老宅陷阱、或惊动地下室存在时推进 1 格；满 8 格时科比特彻底苏醒并吞噬整栋宅邸，触发坏结局。",
            "on_full": "bad_end",
        }
    ]
    endings = [
        {
            "ending_id": "true_end_corbitt_purified",
            "kind": "true_end",
            "title": "晨光净化谢夫街 20 号",
            "summary": "你们借助圣水、附魔匕首与烈火彻底消灭了沃尔特·科比特干尸并砸毁三眼黑曜石祭坛；"
            "渗血的墙纸化作枯灰，缠绕波士顿北端半个多世纪的怨诅终于终结，艾琳也为马卡里奥一家讨回了公道。",
            "require_flags": {"corbitt_destroyed": True, "house_purified": True},
            "require_unlocked_clues": ["clue_secret_chamber_altar", "clue_corbitt_journals_truth"],
            "priority": 100,
        },
        {
            "ending_id": "normal_end_corbitt_banished",
            "kind": "normal_end",
            "title": "暂封凶宅",
            "summary": "你成功击退或驱逐了科比特的怨灵，凭借 1866 年遗嘱与沉思教堂案卷督促波士顿市政查封了谢夫街 20 号，"
            "只是夹墙深处的寒意似乎仍未彻底散去，而 1917 年越狱的迈克尔·托马斯牧师依然下落不明。",
            "require_flags": {"corbitt_banished": True},
            "require_unlocked_clues": ["clue_library_1866_burial"],
            "priority": 60,
        },
        {
            "ending_id": "normal_end_corbitt_escaped",
            "kind": "normal_end",
            "title": "雨夜脱身与舆论封锁",
            "summary": "你们带着旧报档案与马卡里奥夫妇的证言惊险逃离科比特旧宅，由《波士顿环球报》刊发深度调查迫使警方永久封锁该宅，"
            "保住了性命，却也知道地底那双燃烧的红眼仍在黑暗里注视着波士顿。",
            "require_flags": {"escaped_corbitt_house": True},
            "require_unlocked_clues": ["clue_globe_1880_1914_timeline"],
            "priority": 50,
        },
        {
            "ending_id": "bad_end_corbitt_awakened",
            "kind": "bad_end",
            "title": "谢夫街 20 号的新房客",
            "summary": "午夜怨灵彻底苏醒，或调查员在老宅与废墟中倒下、染上尸热谵妄或陷入永久疯狂；"
            "次日清晨，波士顿报端只会多出一则语焉不详的失踪短讯。",
            "require_clock_full": "corbitt_awakening",
            "hp_zero": True,
            "san_zero": True,
            "priority": 10,
        },
    ]
    fallback_storylets = [
        {
            "id": "corbitt_stall_knott_leads",
            "trigger": "turns_since_clue>=3",
            "text": "史蒂芬·诺特紧张地整理桌面文件时，一份夹着马卡里奥租约与涂改平面图的牛皮文件夹滑落到你手边。",
            "clue_id": "clue_macario_background",
        },
        {
            "id": "corbitt_fail_forward_globe",
            "trigger": "failed_investigation",
            "text": "剪报柜虽一时无果，但管理员埃利斯顺手抽出底盒里那叠 1918 年未刊发的旧宅特稿推到台灯下。",
            "clue_id": "clue_globe_1880_1914_timeline",
        },
        {
            "id": "corbitt_fail_forward_library",
            "trigger": "failed_investigation",
            "text": "目录卡虽未查全，但夹在年鉴封底的一页 1866 年波士顿讣告剪录飘落脚边——沃尔特·科比特的地下室安葬争议赫然在目。",
            "clue_id": "clue_library_1866_burial",
        },
        {
            "id": "corbitt_fail_forward_records",
            "trigger": "failed_investigation",
            "text": "地契库检索虽受阻，但书吏哈兰低声指向铁栏后那只标着“1912 年沉思教堂突袭案”的积灰刑事档案盒。",
            "clue_id": "clue_1912_chapel_raid",
        },
        {
            "id": "corbitt_enter_chapel",
            "trigger": "enter:chapel_of_contemplation",
            "text": "你刚踏进焦黑的沉思教堂废墟，墙上那只巨大的三眼邪符便逼入眼帘；脚下发潮腐朽的松木地板骤然发出脆响，随时可能塌陷坠入十英尺下的地下室（1D6 坠落伤害）！",
            "clue_id": "clue_chapel_floor_trap",
        },
        {
            "id": "corbitt_enter_upstairs_hall",
            "trigger": "enter:corbitt_upstairs_hall",
            "text": "踏上二楼走廊的刹那，阴冷压迫感迎面压下——石膏天花板渗出腥冷暗红的粘稠血渍滴落肩头，科比特主卧门后随即传来沉闷的重物撞击声！",
            "clue_id": "clue_upstairs_bleeding_ceiling",
        },
        {
            "id": "corbitt_enter_master_bedroom",
            "trigger": "enter:corbitt_master_bedroom",
            "text": "你刚步入二楼科比特主卧，临街高窗前那张沉重的雕花铸铁大床骤然发出刺耳金属尖啸，仿佛被无形巨力猛推着朝你与玻璃窗狂撞而来！",
            "clue_id": "clue_haunted_bed_attack",
        },
        {
            "id": "corbitt_enter_cellar",
            "trigger": "enter:corbitt_cellar",
            "text": "一踏入阴冷的科比特宅地下室，煤堆间的黑鼠群齐声低嘶窜动，工具架上那把寒光剔骨匕首骤然违背重力腾空而起，刃尖森然锁定你的咽喉！",
            "clue_id": "clue_floating_dagger_mechanics",
        },
        {
            "id": "corbitt_boss_wounded_weakness",
            "trigger": "boss_wounded",
            "text": "沃尔特·科比特干尸受创后嘶吼着后退半步，撞在浸满黑油的石棺台上，台沿几道刺眼的苍白圣水灼痕在提灯光下格外醒目。",
            "clue_id": "clue_corbitt_holy_weakness",
        },
        {
            "id": "corbitt_trust_low_vittorio",
            "trigger": "npc_trust_low",
            "text": "探视室里的维托里奥在极度惊恐中把炭笔素描本甩到你脚边，颤抖着嘶喊东墙后燃烧的红眼与“用恶魔自己的武器制服他”。",
            "clue_id": "clue_vittorio_red_eyes_dagger",
        },
        {
            "id": "corbitt_clock_heartbeat",
            "trigger": "clock_tick",
            "text": "老宅墙体与地底深处传来一声低沉如雷的心跳回响，潮湿空气里的松脂尸腐气味又浓重了一分。",
            "clue_id": None,
        },
    ]

    return ModuleBlueprint.model_validate(
        {
            "id": "coc_corbitt_house",
            "title": "波士顿鬼屋：科比特旧宅",
            "ruleset": "coc7e",
            "teaser": "1920 年代秋雨笼罩波士顿。房东史蒂芬·诺特开出每日 20 美元酬金委托调查谢夫街 20 号科比特旧宅——"
            "从 1852 年邻里诉讼、1880 至 1920 年历任房客的疯癫惨剧，到 1912 年遭取缔的沉思教堂废墟，"
            "与你同行的《波士顿环球报》女记者艾琳·哈珀，眼神里也藏着不愿言说的秘密。",
            "gm_truth": (
                "100% 完整还原经典 CoC 7e Quick-Start 名模《鬼屋（The Haunting）》，共 13 个独立场景"
                "（6 处波士顿调查地点 + 7 处科比特旧宅区域）。"
                "核心历史线：1852 年邻里起诉沃尔特·科比特败诉；1866 年科比特去世，遗嘱指定沉思教堂首领"
                "迈克尔·托马斯牧师（Pastor Michael Thomas）为执行人并将其安葬于谢夫街 20 号自家地下室；"
                "1880 年法国移民一家惨遭连环意外、1909 年房客全家暴病、1914 年住户长子持刀自杀、"
                "1918–1920 年维托里奥与加布里埃拉·马卡里奥夫妇入住发疯送入罗克斯伯里精神病院（两子保罗与弗兰克"
                "送往巴尔的摩寄养）；1912 年 5 月 7 日警方秘密突袭沉思教堂致 3 名警员与 17 名教徒丧生、54 名教徒被捕，"
                "迈克尔·托马斯获刑 40 年并于 1917 年越狱在逃。沉思教堂废墟含 1D6 腐朽地板塌陷陷阱、两具邪教徒白骨、"
                "教堂封葬记录与《伊波恩之书》（Liber Ivonis）。"
                "四条独立核心真相线索：1）中央图书馆 1866 葬礼记录（clue_library_1866_burial）；"
                "2）市政记录厅 1912 突袭案卷（clue_1912_chapel_raid）；"
                "3）沉思教堂焦黑教务记录（clue_chapel_records_truth）；"
                "4）二楼主卧科比特秘密日记（clue_corbitt_journals_truth）。"
                "科比特旧宅二楼主卧触发经典暴起铸铁床撞窗陷阱（闪避/DEX 失败 1D6 伤害 + 0/1D4 SAN）并藏地下室铁钥匙"
                "（corbitt_iron_key）；地下室含受控黑鼠群、漂浮魔法匕首（50%，1D3+1D4，1 MP/回合，可抢夺反杀）与"
                "东侧空心灰泥砖墙（撬棍砸开 DC 14 或铁栓 sanctum_latch）。"
                "最终 Boss 沃尔特·科比特（不死干尸，corbitt_secret_chamber）精确 7e 属性："
                "STR 90, CON 115, SIZ 55, DEX 35, INT 80, POW 90, HP 16, MP 18, Build +1, DB +1D4, MOV 8, "
                "Dodge 17%, Fighting/Claws 50% (1D3+1D4 + CON 尸毒谵妄), Floating Dagger 50% (1D3+1D4), "
                "Flesh Ward (2D6 护甲池), 法术 Dominate / Flesh Ward / Summon-Bind Dimensional Shambler, SAN 1/1D8。"
                "独立 AI 队友艾琳·哈珀私密 HO：马卡里奥一家远房亲戚，私藏铜质圣水瓶（holy_water_vial）与半张沉思教堂剪报"
                "（chapel_clipping），严禁首回合共享；信任 >= 60 坦白并移交圣水瓶，可破除肉体保护护甲并阻断法术。"
                "真结局：消灭科比特并毁掉三眼黑曜石祭坛（set_flag: corbitt_destroyed=true, house_purified=true）；"
                "普通结局：驱逐怨灵或带核心档案逃离封锁凶宅（set_flag: corbitt_banished=true 或 escaped_corbitt_house=true）；"
                "坏结局：8 格危机时钟 corbitt_awakening 满格或调查员 HP/SAN 归零。"
            ),
            "recommended_skills": [
                "图书馆使用", "侦查", "心理学", "聆听", "撬锁", "闪避", "神秘学", "说服", "信用评级", "急救", "格斗",
            ],
            "estimated_turns": 24,
            "start_room": "knott_office",
            "opening_narration": (
                "十月的冷雨敲打着波士顿市中心地产经纪事务所的玻璃窗。房东史蒂芬·诺特将一纸委托合同、"
                "20 美元现钞预付款与一串黄铜钥匙推过红木书桌：谢夫街 20 号科比特旧宅屡屡逼疯房客，"
                "上一任房客马卡里奥一家刚被送进罗克斯伯里精神病院，他请你们查清闹鬼的底细、平息流言，"
                "按每日 20 美元支付报酬。同行的《波士顿环球报》调查记者艾琳·哈珀正坐在你身旁。"
            ),
            "opening_by_style": {
                "group_kp": [
                    {
                        "role": "kp",
                        "text": "十月的波士顿，外头下着冷雨。你们现在在市中心一家地产经纪事务所里，对面坐着房东史蒂芬·诺特，同行的《波士顿环球报》记者艾琳·哈珀坐在你旁边。",
                    },
                    {
                        "role": "kp",
                        "text": "诺特的委托很直白——谢夫街 20 号那栋科比特旧宅老出怪事，上一任房客马卡里奥一家刚被送进罗克斯伯里精神病院，房子彻底租不出去了。他请你们查清闹鬼的底细、平息流言，报酬按每天 20 美元算。",
                    },
                    {
                        "role": "kp",
                        "text": "他刚把一纸委托合同、20 美元现钞预付款和一串黄铜钥匙推到桌面上。",
                    },
                    {
                        "role": "kp",
                        "text": "（导入结束，你们可以行动了。）",
                    },
                ],
                "tabletop_crisp": [
                    {
                        "role": "kp",
                        "text": "十月的波士顿，窗外下着雨。你和同行的《波士顿环球报》记者艾琳·哈珀坐在市中心地产经纪史蒂芬·诺特的办公室里。",
                    },
                    {
                        "role": "kp",
                        "text": "诺特委托你们调查他名下谢夫街 20 号的科比特旧宅——前房客马卡里奥一家不久前精神失常被送进了罗克斯伯里精神病院，流言让这栋房子彻底租不出去。",
                    },
                    {
                        "role": "kp",
                        "text": "桌上推过来一纸委托合同、20 美元现钞预付款和一串老宅的黄铜钥匙，报酬每日 20 美元。诺特靠回椅背，等着你们回应。",
                    },
                ],
            },
            "tone": "1920s 波士顿古典调查 · 克苏鲁经典恐怖（原典完整版）",
            "rooms": _build_rooms(),
            "clues": _build_clues(),
            "npcs": _build_npcs(),
            "companion_template": _build_companion(),
            "clocks": clocks,
            "endings": endings,
            "fallback_storylets": fallback_storylets,
            "core_clue_ids": [
                "clue_library_1866_burial",
                "clue_1912_chapel_raid",
                "clue_chapel_records_truth",
                "clue_corbitt_journals_truth",
            ],
            "starting_inventory": [
                _inv("investigator_notebook", "调查员笔记本", "记录人物关系、旧报日期、遗嘱摘要与平面图草图。", item_type="gear"),
                _inv("pocket_flashlight", "电筒", "手电筒，在阴暗走廊、教堂废墟与地下室提供照明。", item_type="tool"),
                _inv("lockpick_set", "简易开锁工具", "用于尝试撬开反锁的后储藏室或地下室门锁。", item_type="tool"),
                _inv(
                    "bandage_roll",
                    "急救纱布卷",
                    "止血包扎用；急救恢复 1D3 HP。",
                    item_type="consumable",
                    effects={"healing": "1D3"},
                    consumable=True,
                ),
            ],
            "start_minute": 600,
        }
    )


build_corbitt_house_module = build_coc_corbitt_house
