package com.minakami.seerskin.core

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Pure-Kotlin exact binary codecs for Somua (苏摩) & AutoCard (群星牌 / 小小精灵) ConfigPackage tables,
 * plus Spine 4.0 .skel binary skin remapper (with safe LinkedMesh inlining) and lossless animation cloner.
 *
 * Mirrors PC core/modes_catalog.py, core/sumo_studio.py and core/littlehero_studio.py byte-for-byte.
 */
object ModesTables {

    const val DEFAULT_PKG = "DefaultPackage"
    const val CONFIG_PKG = "ConfigPackage"

    const val SOMUA_PORTRAIT_BUNDLE = "art_ui_dangoactivity_somua"
    const val SOMUA_MASTER_BUNDLE = "defaultpackage_share_assets_game_spine_somuamodel.bundle"
    const val AUTOCARD_SCENE_BG_BUNDLE = "game_bg_dyna_autocardscene"
    const val AUTOCARD_COMBATBOARD_BUNDLE = "art_autocard_combatboard"
    const val AUTOCARD_LITTLEHERO_BUNDLE = "art_autocard_littlehero"
    const val AUTOCARD_MINIPET_BUNDLE = "art_autocard_texture_minipet"
    const val AUTOCARD_ROLE_CARD_BUNDLE = "defaultpackage_assets_art_autocard_texture_roles_card_0.bundle"
    const val AUTOCARD_ROLE_HEAD_BUNDLE = "defaultpackage_assets_art_autocard_texture_roles_head_0.bundle"
    const val AUTOCARD_MATERIAL_BUNDLE = "defaultpackage_share_assets_art_autocard_material.bundle"
    const val AUTOCARD_UI_CARD_PREFAB_BUNDLE = "art_autocard_uicardprefab"
    const val AUTOCARD_SCENE_CARD_PREFAB_BUNDLE = "art_autocard_scenecardprefab"
    const val AUTOCARD_VIDEO_BUNDLE = "art_autocard_video"
    const val AUTOCARD_SFX_DIDUO_BUNDLE = "art_autocard_audio_sfx_diduo"

    fun cvBundleName(playerId: String): String = "art_autocard_audio_cv_littlehero_$playerId"
    fun spineCharMetaBundle(res: String): String = "art_autocard_spine_character_${res.lowercase()}"
    fun spineCharShareBundle(res: String): String = "defaultpackage_share_assets_art_autocard_spine_character_${res.lowercase()}.bundle"
    fun roleSpineBundle(roleId: String): String = "art_autocard_spine_roles_role${roleId}_ani"
    fun cardAssetPath(cardRes: String): String = "Assets/Art/AutoCard/Texture/cards/$cardRes.png"
    fun uiCardPrefabPath(cardRes: String): String = "Assets/Art/AutoCard/UICardPrefab/$cardRes.prefab"
    fun uiCardBookPrefabPath(cardRes: String): String = "Assets/Art/AutoCard/UICardPrefab/${cardRes}_book.prefab"
    fun sceneCardPrefabPath(cardRes: String): String = "Assets/Art/AutoCard/SceneCardPrefab/$cardRes.prefab"
    fun combatBoardPrefabPath(res: String): String = "Assets/Art/AutoCard/CombatBoard/$res.prefab"
    fun littleHeroPrefabPath(res: String): String = "Assets/Art/AutoCard/LittleHero/$res.prefab"

    val SOMUA_PARTS: List<Pair<String, String>> = listOf(
        "body" to "身体",
        "expression" to "表情",
        "hair" to "头发",
        "topwear" to "头饰",
        "ear" to "耳饰",
        "hand" to "手持",
        "back" to "背饰",
        "tail" to "尾巴",
        "surrounding" to "光环",
    )
    val SOMUA_PART_KEYS: List<String> = SOMUA_PARTS.map { it.first }
    val REQUIRED_PARTS: Set<String> = setOf("body", "expression")

    val SOMUA_MODEL_PART_INT_INDEX: Map<String, Int> = mapOf(
        "back" to 1,
        "body" to 2,
        "ear" to 3,
        "expression" to 4,
        "hand" to 5,
        "hair" to 6,
        "surrounding" to 7,
        "tail" to 8,
        "topwear" to 9,
    )

    val MASTER_NON_NUMERIC_PREFIXES: Map<String, String> = mapOf(
        "2652" to "tianxie",
        "3788" to "hunyuan",
        "999999" to "sp_0",
    )

    val BABY_GENE_NAMES: Map<String, String> = mapOf(
        "1" to "宝宝(原始)",
        "2" to "白色幼年",
        "3" to "黑色幼年",
        "4" to "红色幼年",
        "5" to "绿色幼年",
        "6" to "紫色幼年",
        "7" to "黄色幼年",
        "8" to "蓝色幼年",
    )

    val TEEN_GENE_NAMES: Map<String, String> = mapOf(
        "1" to "原始成长",
        "2" to "白色成长",
        "3" to "黑色成长",
        "4" to "红色成长",
        "5" to "绿色成长",
        "6" to "紫色成长",
        "7" to "黄色成长",
        "8" to "蓝色成长",
    )

    val COND_TYPE_LABELS: Map<Int, String> = mapOf(
        1 to "日常冒泡 / 同屋彩蛋",
        2 to "事件触发 / 关系反应",
        3 to "抚摸 / 贴贴 / 抱抱互动",
    )

    val DIALOGUE_ANIM_LABELS: Map<String, String> = mapOf(
        "" to "默认（跟随当前动作）",
        "happy" to "开心 (happy)",
        "power" to "元气 / 发威 (power)",
        "sad" to "难过 (sad)",
        "pain" to "委屈 / 痛痛 (pain)",
        "normal" to "平常 (normal)",
    )

    val MASTER_ACTION_META: List<Pair<String, String>> = listOf(
        "await" to "待机",
        "move" to "移动",
        "attack" to "攻击",
        "hit" to "受击",
        "victory" to "胜利",
        "fail" to "失败",
    )

    val MASTER_EXPR_META: List<Pair<String, String>> = listOf(
        "normal" to "默认",
        "happy" to "开心",
        "sad" to "难过",
        "pain" to "委屈",
        "power" to "元气",
    )

    val TUANZI_ANIM_LABELS: Map<String, String> = mapOf(
        "wait" to "待机",
        "walk" to "走路",
        "happy" to "开心",
        "normal" to "平常",
        "sad" to "难过",
        "sick" to "生病",
    )

    data class LhUiSlotSpec(
        val prefix: String,
        val label: String,
        val width: Int,
        val height: Int,
        val fitMode: String,
    )

    val LH_UI_SLOTS: List<LhUiSlotSpec> = listOf(
        LhUiSlotSpec("miniPet", "藏品大图 / 展示立绘", 1280, 1280, "contain"),
        LhUiSlotSpec("miniPet_Bg", "竖条背景 / 选人条幅", 204, 692, "cover"),
        LhUiSlotSpec("minPet_item", "道具 / 奖励小图标", 128, 128, "contain"),
        LhUiSlotSpec("minpet_collection", "藏品列表与对局头像", 128, 128, "cover"),
    )

    val LH_ANIM_LABELS: Map<String, String> = mapOf(
        "stay" to "待机 (stay)",
        "walk" to "移动 / 跑步 (walk)",
        "attack" to "普攻 (attack)",
        "attack_sp" to "淘汰大招 (attack_sp)",
        "injured" to "受击 (injured)",
        "defeated" to "战败 (defeated)",
        "spact_1" to "个性动作 1",
        "spact_2" to "个性动作 2",
        "spact_3" to "个性动作 3",
        "spect_1" to "个性动作 1",
        "spect_2" to "个性动作 2",
        "enter" to "入场动画",
        "upgrade" to "升星动画",
        "hit" to "命中动作",
        "skill_end" to "大招收尾",
        "hat" to "帽子形态 1",
        "hat2" to "帽子形态 2",
        "idle" to "待机 (idle)",
        "animation" to "默认动画",
    )

    val LH_VIDEO_BY_PLAYER_ID: Map<String, String> = mapOf(
        "4" to "diduo_effect_attack_sp_mov",
        "13" to "akexiya_effect_attack_sp_mov",
        "20" to "lingshenSP_effect_attack_sp_mov",
    )

    val LH_VIDEO_LABELS: Map<String, String> = mapOf(
        "diduo_effect_attack_sp_mov" to "蒂朵 · 专属淘汰大招动画",
        "akexiya_effect_attack_sp_mov" to "极度冰凌·阿克希亚 · 专属淘汰大招动画",
        "lingshenSP_effect_attack_sp_mov" to "圣光灵神SP · 专属淘汰大招动画",
        "autocard_loadScene" to "群星牌 · 进场加载过场视频",
    )

    // ------------------------------------------------------------------
    // Binary Reader / Writer for ConfigPackage tables
    // ------------------------------------------------------------------
    private class BinReader(private val d: ByteArray) {
        var p: Int = 0
        private val bb = ByteBuffer.wrap(d).order(ByteOrder.LITTLE_ENDIAN)

        fun u8(): Int = d[p++].toInt() and 0xFF
        fun i32(): Int {
            val v = bb.getInt(p)
            p += 4
            return v
        }
        fun u32(): Int = i32()
        fun s(): String {
            val ln = bb.getShort(p).toInt() and 0xFFFF
            p += 2
            val v = String(d, p, ln, Charsets.UTF_8)
            p += ln
            return v
        }
    }

    private class BinWriter {
        private val out = ByteArrayOutputStream(1024)
        private val tmp4 = ByteArray(4)
        private val bb4 = ByteBuffer.wrap(tmp4).order(ByteOrder.LITTLE_ENDIAN)

        fun u8(v: Int) = out.write(v and 0xFF)
        fun i32(v: Int) {
            bb4.putInt(0, v)
            out.write(tmp4)
        }
        fun u32(v: Int) = i32(v)
        fun s(v: String) {
            val b = v.toByteArray(Charsets.UTF_8)
            out.write(b.size and 0xFF)
            out.write((b.size ushr 8) and 0xFF)
            if (b.isNotEmpty()) out.write(b)
        }
        fun toByteArray(): ByteArray = out.toByteArray()
    }

    // ------------------------------------------------------------------
    // Data Models & Exact Codecs
    // ------------------------------------------------------------------
    data class DangoRow(
        val id: Int,
        val name: String,
        val petId: Int,
        val res: String,
        val gene: String,
        val desc: String,
        val u1: Int,
        val u2: Int,
    )

    data class SomuaModelRow(
        val s1: String,
        val s2: String,
        val u1: Int,
        val u2: Int,
        val desc: String,
        val ints: IntArray, // 10 ints: [0]=index, [1..9]=part toggles
        val tagRaw: String,
        val name: String,
        val s3: String,
        val petId: Int,
        val s4: String,
    ) {
        val index: Int get() = ints[0]
        val tag: String get() = tagRaw.replace(Regex("<[^>]+>"), "")
    }

    data class DangoActionRow(
        val id: Int,
        val petId: Int,
        val stage: Int,
        val condType: Int,
        val condParams: List<Int>,
        val anim: String,
        val text: String,
        val weight: Int,
    )

    data class DangoStoryRow(
        val id: Int,
        val param1: Int,
        val param2: Int,
        val desc: String,
    )

    data class AutoCardSceneRow(
        val id: Int,
        val mapCode: String,
        val name: String,
        val res: String,
        val desc: String,
        val tag: String,
        val isDefault: Boolean,
        val u1: Int,
    )

    data class AutoCardPlayerRow(
        var u0: Int,
        var offset: String,
        var sp1: String,
        var sp2: String,
        var sp3: String,
        var acts: String,
        var atk: String,
        var atkSp: String,
        val desc: String,
        val gain: String,
        val id: Int,
        val itemId: Int,
        val u2: Int,
        val title: String,
        var u3: Int,
        val res: String,
        val name: String,
        val u4: Int,
        val rarityRaw: String,
    ) {
        val rarity: String get() = if ("_" in rarityRaw) rarityRaw.substringAfter("_") else rarityRaw
    }

    data class AutoCardVideoRow(
        val id: Int,
        val playerId: Int,
        val voiceKey: String,
        val text: String,
        val triggerDesc: String,
    )

    data class AutoCardSkinRow(
        val skinId: Int,
        val baseCardId: Int,
        val cardRes: String,
        val name: String,
        val rarity: String,
        val rarityLv: Int,
        val spine: String,
        val desc: String,
    )

    data class AutoCardRoleRow(
        val id: Int,
        val name: String,
        val skillName: String,
        val skillDesc: String,
        val desc: String,
    )

    data class AutoCardContentRow(
        val contentId: Int,
        val cardResId: Int,
        val cardRes: String,
        val name: String,
        val desc: String,
        val skinIds: List<String>,
    )

    fun parseDangoBytes(raw: ByteArray): List<DangoRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid dango.bytes header" }
        val cnt = r.u32()
        return List(cnt) {
            val desc = r.s()
            val gene = r.s()
            val u1 = r.i32()
            val rowId = r.i32()
            val name = r.s()
            val petId = r.i32()
            val res = r.s()
            val u2 = r.i32()
            DangoRow(rowId, name, petId, res, gene, desc, u1, u2)
        }
    }

    fun parseSomuaModelFullBytes(raw: ByteArray): List<SomuaModelRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid SomuaModelConfig.bytes header" }
        val cnt = r.u32()
        val rows = List(cnt) {
            val s1 = r.s()
            val s2 = r.s()
            val u1 = r.i32()
            val u2 = r.i32()
            val desc = r.s()
            val ints = IntArray(10) { r.i32() }
            val tagRaw = r.s()
            val name = r.s()
            val s3 = r.s()
            val petId = r.i32()
            val s4 = r.s()
            SomuaModelRow(s1, s2, u1, u2, desc, ints, tagRaw, name, s3, petId, s4)
        }
        require(r.p == raw.size) { "SomuaModelConfig.bytes trailing bytes: ${r.p}/${raw.size}" }
        return rows
    }

    fun serializeSomuaModelFullBytes(rows: List<SomuaModelRow>): ByteArray {
        val w = BinWriter()
        w.u8(1)
        w.u32(rows.size)
        for (x in rows) {
            w.s(x.s1); w.s(x.s2); w.i32(x.u1); w.i32(x.u2); w.s(x.desc)
            for (v in x.ints) w.i32(v)
            w.s(x.tagRaw); w.s(x.name); w.s(x.s3); w.i32(x.petId); w.s(x.s4)
        }
        return w.toByteArray()
    }

    fun parseDangoActionBytes(raw: ByteArray): List<DangoActionRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid dangoAction.bytes header" }
        val cnt = r.u32()
        val rows = List(cnt) {
            val anim = r.s()
            val condType = r.i32()
            val hasParams = r.u8()
            val params = if (hasParams != 0) {
                val plen = r.i32()
                List(plen) { r.i32() }
            } else {
                emptyList()
            }
            val text = r.s()
            val rid = r.i32()
            val petId = r.i32()
            val stage = r.i32()
            val weight = r.i32()
            DangoActionRow(rid, petId, stage, condType, params, anim, text, weight)
        }
        require(r.p == raw.size) { "dangoAction.bytes trailing bytes: ${r.p}/${raw.size}" }
        return rows
    }

    fun serializeDangoActionBytes(rows: List<DangoActionRow>): ByteArray {
        val w = BinWriter()
        w.u8(1)
        w.u32(rows.size)
        for (row in rows) {
            w.s(row.anim)
            w.i32(row.condType)
            if (row.condParams.isNotEmpty()) {
                w.u8(1)
                w.i32(row.condParams.size)
                for (p in row.condParams) w.i32(p)
            } else {
                w.u8(0)
            }
            w.s(row.text)
            w.i32(row.id)
            w.i32(row.petId)
            w.i32(row.stage)
            w.i32(maxOf(1, row.weight))
        }
        return w.toByteArray()
    }

    fun parseDangoStoryBytes(raw: ByteArray): List<DangoStoryRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid dangoStory.bytes header" }
        val cnt = r.u32()
        val rows = List(cnt) {
            val p1 = r.i32()
            val p2 = r.i32()
            val desc = r.s()
            val rid = r.i32()
            DangoStoryRow(rid, p1, p2, desc)
        }
        require(r.p == raw.size) { "dangoStory.bytes trailing bytes: ${r.p}/${raw.size}" }
        return rows
    }

    fun serializeDangoStoryBytes(rows: List<DangoStoryRow>): ByteArray {
        val w = BinWriter()
        w.u8(1)
        w.u32(rows.size)
        for (row in rows) {
            w.i32(row.param1)
            w.i32(row.param2)
            w.s(row.desc)
            w.i32(row.id)
        }
        return w.toByteArray()
    }

    fun parseAutocardSceneBytes(raw: ByteArray): List<AutoCardSceneRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid autocardScene.bytes header" }
        val cnt = r.u32()
        return List(cnt) {
            val mapCode = r.s()
            val desc = r.s()
            val sceneId = r.i32()
            val name = r.s()
            val isDef = r.i32()
            val res = r.s()
            val u1 = r.i32()
            val tag = r.s()
            AutoCardSceneRow(
                id = sceneId,
                mapCode = mapCode,
                name = name,
                res = res,
                desc = desc,
                tag = if ("_" in tag) tag.substringAfter("_") else tag,
                isDefault = isDef == 1,
                u1 = u1,
            )
        }
    }

    fun parseAutocardPlayerBytes(raw: ByteArray): List<AutoCardPlayerRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid autocardPlayer.bytes header" }
        val cnt = r.u32()
        return List(cnt) {
            val u0 = r.i32()
            val offset = r.s()
            val sp1 = r.s()
            val sp2 = r.s()
            val sp3 = r.s()
            val acts = r.s()
            val atk = r.s()
            val atkSp = r.s()
            val desc = r.s()
            val gain = r.s()
            val pid = r.i32()
            val itemId = r.i32()
            val u2 = r.i32()
            val title = r.s()
            val u3 = r.i32()
            val res = r.s()
            val name = r.s()
            val u4 = r.i32()
            val rarityRaw = r.s()
            AutoCardPlayerRow(u0, offset, sp1, sp2, sp3, acts, atk, atkSp, desc, gain, pid, itemId, u2, title, u3, res, name, u4, rarityRaw)
        }
    }

    fun serializeAutocardPlayerBytes(rows: List<AutoCardPlayerRow>): ByteArray {
        val w = BinWriter()
        w.u8(1)
        w.u32(rows.size)
        for (row in rows) {
            w.i32(row.u0); w.s(row.offset); w.s(row.sp1); w.s(row.sp2); w.s(row.sp3)
            w.s(row.acts); w.s(row.atk); w.s(row.atkSp); w.s(row.desc); w.s(row.gain)
            w.i32(row.id); w.i32(row.itemId); w.i32(row.u2); w.s(row.title); w.i32(row.u3)
            w.s(row.res); w.s(row.name); w.i32(row.u4); w.s(row.rarityRaw)
        }
        return w.toByteArray()
    }

    fun parseAutocardVideoBytes(raw: ByteArray): List<AutoCardVideoRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid autoCardVideo.bytes header" }
        val cnt = r.u32()
        val rows = List(cnt) {
            val voiceKey = r.s()
            val rid = r.i32()
            val playerId = r.i32()
            val text = r.s()
            val triggerDesc = r.s()
            AutoCardVideoRow(rid, playerId, voiceKey, text, triggerDesc)
        }
        require(r.p == raw.size) { "autoCardVideo.bytes trailing bytes: ${r.p}/${raw.size}" }
        return rows
    }

    fun serializeAutocardVideoBytes(rows: List<AutoCardVideoRow>): ByteArray {
        val w = BinWriter()
        w.u8(1)
        w.u32(rows.size)
        for (row in rows) {
            w.s(row.voiceKey); w.i32(row.id); w.i32(row.playerId); w.s(row.text); w.s(row.triggerDesc)
        }
        return w.toByteArray()
    }

    fun parseAutocardSkinBytes(raw: ByteArray): List<AutoCardSkinRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid autocardSkin.bytes header" }
        val cnt = r.u32()
        return List(cnt) {
            val baseCardId = r.i32()
            val desc = r.s()
            val skinId = r.i32()
            r.i32() // isShow
            r.i32() // itemId
            val cardRes = r.s()
            r.s() // posStr
            val rarityLv = r.i32()
            val spine = r.s()
            r.i32(); r.i32()
            val name = r.s()
            r.i32()
            val rarity = r.s()
            r.i32()
            AutoCardSkinRow(
                skinId = skinId,
                baseCardId = baseCardId,
                cardRes = cardRes,
                name = name,
                rarity = if ("_" in rarity) rarity.substringAfter("_") else rarity,
                rarityLv = rarityLv,
                spine = spine,
                desc = desc,
            )
        }
    }

    fun parseAutocardRoleBytes(raw: ByteArray): List<AutoCardRoleRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid autocardRole.bytes header" }
        val cnt = r.u32()
        return List(cnt) {
            r.s(); r.s(); r.i32(); r.i32()
            val desc = r.s()
            r.i32()
            val rid = r.i32()
            val name = r.s()
            r.i32(); r.i32(); r.i32(); r.i32(); r.i32()
            val skillName = r.s()
            r.i32()
            val skillDesc = r.s()
            r.i32(); r.s()
            AutoCardRoleRow(rid, name, skillName, skillDesc, desc)
        }
    }

    fun parseAutocardContentBytes(raw: ByteArray): List<AutoCardContentRow> {
        val r = BinReader(raw)
        require(r.u8() == 1) { "Invalid autocardContent.bytes header" }
        val cnt = r.u32()
        return List(cnt) {
            r.s(); r.s(); r.i32(); r.i32(); r.i32(); r.i32()
            val desc = r.s()
            r.i32()
            val contentId = r.i32()
            r.i32(); r.s()
            r.i32(); r.i32(); r.i32(); r.i32(); r.i32()
            val name = r.s()
            r.i32()
            val cardResId = r.i32()
            val skinsStr = r.s()
            r.i32(); r.i32()
            val skinIds = skinsStr.split(',').map { it.trim() }.filter { it.isNotEmpty() && it != "0" }
            AutoCardContentRow(
                contentId = contentId,
                cardResId = cardResId,
                cardRes = if (cardResId > 0) "card_$cardResId" else "",
                name = name,
                desc = desc,
                skinIds = skinIds,
            )
        }
    }

    // ------------------------------------------------------------------
    // Spine 4.0 .atlas parser & .skel binary Skin Remapper / Anim Cloner
    // ------------------------------------------------------------------
    data class AtlasPageInfo(
        val name: String,
        var width: Int = 0,
        var height: Int = 0,
        var pma: Boolean = false,
    )

    data class AtlasRegionInfo(
        val page: String,
        val name: String,
        var x: Int = 0,
        var y: Int = 0,
        var w: Int = 0,
        var h: Int = 0,
        var rotate: Int = 0,
        var origW: Int = 0,
        var origH: Int = 0,
        var offX: Int = 0,
        var offY: Int = 0,
        var index: Int = -1,
    )

    fun parseSpineAtlasRegions(atlasText: String): Pair<List<AtlasPageInfo>, List<AtlasRegionInfo>> {
        val lines = atlasText.replace("\r\n", "\n").replace("\r", "\n").split('\n')
        val pages = ArrayList<AtlasPageInfo>()
        val regions = ArrayList<AtlasRegionInfo>()
        var curPage: AtlasPageInfo? = null
        var curReg: AtlasRegionInfo? = null
        var expectPage = true

        fun flushReg() {
            curReg?.let { regions.add(it); curReg = null }
        }

        for (rawLn in lines) {
            val ln = rawLn.trim()
            if (ln.isEmpty()) {
                flushReg()
                curPage = null
                expectPage = true
                continue
            }
            val colonIdx = ln.indexOf(':')
            if (colonIdx < 0) {
                flushReg()
                if (expectPage) {
                    curPage = AtlasPageInfo(ln)
                    pages.add(curPage)
                    expectPage = false
                } else {
                    curReg = AtlasRegionInfo(curPage?.name ?: "", ln)
                }
            } else {
                val k = ln.substring(0, colonIdx).trim().lowercase()
                val v = ln.substring(colonIdx + 1).trim()
                if (curReg == null && curPage != null) {
                    when (k) {
                        "size" -> {
                            val parts = v.split(',').mapNotNull { it.trim().toIntOrNull() }
                            if (parts.size >= 2) { curPage.width = parts[0]; curPage.height = parts[1] }
                        }
                        "pma" -> curPage.pma = v.equals("true", ignoreCase = true)
                    }
                } else if (curReg != null) {
                    val reg = curReg!!
                    when (k) {
                        "bounds" -> {
                            val p = v.split(',').mapNotNull { it.trim().toIntOrNull() }
                            if (p.size >= 4) { reg.x = p[0]; reg.y = p[1]; reg.w = p[2]; reg.h = p[3] }
                        }
                        "xy" -> {
                            val p = v.split(',').mapNotNull { it.trim().toIntOrNull() }
                            if (p.size >= 2) { reg.x = p[0]; reg.y = p[1] }
                        }
                        "size" -> {
                            val p = v.split(',').mapNotNull { it.trim().toIntOrNull() }
                            if (p.size >= 2) { reg.w = p[0]; reg.h = p[1] }
                        }
                        "offsets" -> {
                            val p = v.split(',').mapNotNull { it.trim().toIntOrNull() }
                            if (p.size >= 4) { reg.offX = p[0]; reg.offY = p[1]; reg.origW = p[2]; reg.origH = p[3] }
                        }
                        "orig" -> {
                            val p = v.split(',').mapNotNull { it.trim().toIntOrNull() }
                            if (p.size >= 2) { reg.origW = p[0]; reg.origH = p[1] }
                        }
                        "offset" -> {
                            val p = v.split(',').mapNotNull { it.trim().toIntOrNull() }
                            if (p.size >= 2) { reg.offX = p[0]; reg.offY = p[1] }
                        }
                        "rotate" -> {
                            val vl = v.lowercase()
                            reg.rotate = when (vl) {
                                "true" -> 90
                                "false" -> 0
                                else -> (v.toIntOrNull() ?: 0).mod(360)
                            }
                        }
                        "index" -> reg.index = v.toIntOrNull() ?: -1
                    }
                }
            }
        }
        flushReg()
        return pages to regions
    }

    object Spine4BinaryTool {

        private fun encodeVarintPos(v0: Int): ByteArray {
            val out = ByteArrayOutputStream(5)
            var v = v0
            while (true) {
                val b = v and 0x7F
                v = v ushr 7
                if (v != 0) out.write(b or 0x80) else { out.write(b); break }
            }
            return out.toByteArray()
        }

        private fun encodeSpineStr(s: String): ByteArray {
            val b = s.toByteArray(Charsets.UTF_8)
            val pre = encodeVarintPos(b.size + 1)
            return pre + b
        }

        data class AttachmentInfo(
            val skin: String,
            val slotIdx: Int,
            val attKey: String,
            val name: String,
            val nameBytes: ByteArray,
            val type: Int,
            val start: Int,
            val end: Int,
            val path: String?,
            val pathBytes: ByteArray,
            val colorBytes: ByteArray,
            val meshGeomBytes: ByteArray,
            val refSkin: String?,
            val refParent: String?,
        )

        data class SlotEntry(
            val slotIdx: Int,
            val attKey: String,
            val attKeyBytes: ByteArray,
            val info: AttachmentInfo,
        )

        data class SkinBlock(
            val name: String,
            val nameBytes: ByteArray,
            val bodyStart: Int,
            val bodyEnd: Int,
            val bones: List<Int>,
            val ik: List<Int>,
            val transform: List<Int>,
            val path: List<Int>,
            val attachments: List<AttachmentInfo>,
            val slotEntries: List<SlotEntry>,
        )

        data class ParsedSkins(
            val version: String,
            val namedSkinsDataStart: Int,
            val skinsSectionEnd: Int,
            val skins: List<SkinBlock>,
            val meshesIndex: Map<Triple<String, Int, String>, AttachmentInfo>,
            val linkedTargets: Set<String>,
        )

        data class AnimBlock(
            val name: String,
            val start: Int,
            val bodyStart: Int,
            val end: Int,
            val bodyBytes: ByteArray,
        )

        data class ParsedAnimations(
            val version: String,
            val animations: List<AnimBlock>,
            val animsCountOffset: Int,
            val animsCountBytesLen: Int,
            val animsEndOffset: Int,
            val trailingBytes: Int,
        )

        private open class Inspector(protected val d: ByteArray) {
            var p: Int = 0
            protected val strings = ArrayList<String?>()
            protected var nonessential: Boolean = false

            fun u8(): Int = d[p++].toInt() and 0xFF
            fun i8(): Int = d[p++].toInt()
            fun bool(): Boolean = u8() != 0

            fun varint(optimizePositive: Boolean = true): Int {
                var b = u8()
                var res = b and 0x7F
                if ((b and 0x80) != 0) {
                    b = u8(); res = res or ((b and 0x7F) shl 7)
                    if ((b and 0x80) != 0) {
                        b = u8(); res = res or ((b and 0x7F) shl 14)
                        if ((b and 0x80) != 0) {
                            b = u8(); res = res or ((b and 0x7F) shl 21)
                            if ((b and 0x80) != 0) {
                                b = u8(); res = res or ((b and 0x7F) shl 28)
                            }
                        }
                    }
                }
                return if (optimizePositive) res else ((res ushr 1) xor -(res and 1))
            }

            fun readStr(): String? {
                val n = varint(true)
                if (n == 0) return null
                if (n == 1) return ""
                val len = n - 1
                val s = String(d, p, len, Charsets.UTF_8)
                p += len
                return s
            }

            fun readStrRefWithBytes(): Pair<String?, ByteArray> {
                val st = p
                val idx = varint(true)
                val v = if (idx == 0) null else strings[idx - 1]
                return v to d.copyOfRange(st, p)
            }

            fun readStrRef(): String? {
                val idx = varint(true)
                return if (idx == 0) null else strings[idx - 1]
            }

            fun skipShortArr() {
                val n = varint(true)
                p += 2 * n
            }

            fun skipVertices(vc: Int) {
                if (!bool()) {
                    p += 4 * (vc shl 1)
                    return
                }
                repeat(vc) {
                    val bc = varint(true)
                    repeat(bc) {
                        varint(true)
                        p += 12
                    }
                }
            }

            fun readAttachmentInfo(skinName: String, slotIdx: Int, attKey: String): AttachmentInfo {
                val attStart = p
                val (nameVal, nameBytes) = readStrRefWithBytes()
                val effName = nameVal ?: attKey
                val atype = u8()
                var path: String? = null
                var pathBytes = ByteArray(0)
                var colorBytes = ByteArray(0)
                var meshGeomBytes = ByteArray(0)
                var refSkin: String? = null
                var refParent: String? = null

                when (atype) {
                    0 -> { // Region
                        val (pv, pb) = readStrRefWithBytes()
                        path = pv ?: effName
                        pathBytes = pb
                        p += 4 * 7 + 4
                    }
                    1 -> { // BoundingBox
                        val vc = varint(true)
                        skipVertices(vc)
                        if (nonessential) p += 4
                    }
                    2 -> { // Mesh
                        val (pv, pb) = readStrRefWithBytes()
                        path = pv ?: effName
                        pathBytes = pb
                        val cStart = p
                        p += 4
                        colorBytes = d.copyOfRange(cStart, p)
                        val gStart = p
                        val vc = varint(true)
                        p += 4 * (vc shl 1)
                        skipShortArr()
                        skipVertices(vc)
                        varint(true) // hullLength
                        if (nonessential) {
                            skipShortArr()
                            p += 8
                        }
                        meshGeomBytes = d.copyOfRange(gStart, p)
                    }
                    3 -> { // LinkedMesh
                        val (pv, pb) = readStrRefWithBytes()
                        path = pv ?: effName
                        pathBytes = pb
                        val cStart = p
                        p += 4
                        colorBytes = d.copyOfRange(cStart, p)
                        refSkin = readStrRef()
                        refParent = readStrRef()
                        bool() // inheritDeform
                        if (nonessential) p += 8
                    }
                    4 -> { // Path
                        bool(); bool()
                        val vc = varint(true)
                        skipVertices(vc)
                        p += 4 * (vc / 3)
                        if (nonessential) p += 4
                    }
                    5 -> { // Point
                        p += 12
                        if (nonessential) p += 4
                    }
                    6 -> { // Clipping
                        varint(true)
                        val vc = varint(true)
                        skipVertices(vc)
                        if (nonessential) p += 4
                    }
                    else -> throw IllegalStateException("Unsupported Spine 4.0 attachment type $atype at $p")
                }
                return AttachmentInfo(
                    skin = skinName,
                    slotIdx = slotIdx,
                    attKey = attKey,
                    name = effName,
                    nameBytes = nameBytes,
                    type = atype,
                    start = attStart,
                    end = p,
                    path = path,
                    pathBytes = pathBytes,
                    colorBytes = colorBytes,
                    meshGeomBytes = meshGeomBytes,
                    refSkin = refSkin,
                    refParent = refParent,
                )
            }

            fun parseSkins(): ParsedSkins {
                p += 8 // hash
                val ver = readStr() ?: ""
                p += 16 // x, y, w, h
                nonessential = bool()
                if (nonessential) {
                    p += 4 // fps
                    readStr(); readStr()
                }
                val nStr = varint(true)
                strings.clear()
                repeat(nStr) { strings.add(readStr()) }

                val nBones = varint(true)
                for (i in 0 until nBones) {
                    readStr()
                    if (i != 0) varint(true)
                    p += 4 * 8
                    varint(true)
                    bool()
                    if (nonessential) p += 4
                }

                val nSlots = varint(true)
                repeat(nSlots) {
                    readStr(); varint(true); p += 8; readStrRef(); varint(true)
                }

                val nIk = varint(true)
                repeat(nIk) {
                    readStr(); varint(true); bool()
                    repeat(varint(true)) { varint(true) }
                    varint(true); p += 8; i8(); bool(); bool(); bool()
                }

                val nTr = varint(true)
                repeat(nTr) {
                    readStr(); varint(true); bool()
                    repeat(varint(true)) { varint(true) }
                    varint(true); bool(); bool(); p += 4 * 12
                }

                val nPa = varint(true)
                repeat(nPa) {
                    readStr(); varint(true); bool()
                    repeat(varint(true)) { varint(true) }
                    repeat(4) { varint(true) }
                    p += 4 * 6
                }

                // Default skin
                val defSlots = varint(true)
                repeat(defSlots) {
                    val sidx = varint(true)
                    repeat(varint(true)) {
                        val akey = readStrRef() ?: ""
                        readAttachmentInfo("default", sidx, akey)
                    }
                }

                // Named skins
                val nSkins = varint(true)
                val namedSkinsDataStart = p
                val skins = ArrayList<SkinBlock>(nSkins)
                val meshesIndex = HashMap<Triple<String, Int, String>, AttachmentInfo>()
                val linkedTargets = HashSet<String>()

                repeat(nSkins) {
                    val (snameRaw, nameBytes) = readStrRefWithBytes()
                    val sname = snameRaw ?: ""
                    val bodyStart = p
                    val bones = List(varint(true)) { varint(true) }
                    val ik = List(varint(true)) { varint(true) }
                    val transform = List(varint(true)) { varint(true) }
                    val pathC = List(varint(true)) { varint(true) }
                    val slotsCnt = varint(true)
                    val atts = ArrayList<AttachmentInfo>()
                    val slotEntries = ArrayList<SlotEntry>()
                    repeat(slotsCnt) {
                        val sidx = varint(true)
                        repeat(varint(true)) {
                            val (akeyRaw, akeyBytes) = readStrRefWithBytes()
                            val akey = akeyRaw ?: ""
                            val ainfo = readAttachmentInfo(sname, sidx, akey)
                            atts.add(ainfo)
                            slotEntries.add(SlotEntry(sidx, akey, akeyBytes, ainfo))
                            if (ainfo.type == 2) {
                                meshesIndex[Triple(sname, sidx, akey)] = ainfo
                            } else if (ainfo.type == 3 && !ainfo.refSkin.isNullOrEmpty()) {
                                linkedTargets.add(ainfo.refSkin)
                            }
                        }
                    }
                    val bodyEnd = p
                    skins.add(SkinBlock(sname, nameBytes, bodyStart, bodyEnd, bones, ik, transform, pathC, atts, slotEntries))
                }

                return ParsedSkins(ver, namedSkinsDataStart, p, skins, meshesIndex, linkedTargets)
            }
        }

        private class AnimInspector(d: ByteArray) : Inspector(d) {
            private fun skipCurve(bezierChannels: Int) {
                val ct = u8()
                if (ct == 2) p += 16 * bezierChannels
            }
            private fun skipTimeline1(fc: Int) {
                varint(true) // bezierCount
                for (frame in 0 until fc) {
                    p += 8
                    if (frame > 0) skipCurve(1)
                }
            }
            private fun skipTimeline2(fc: Int) {
                varint(true) // bezierCount
                for (frame in 0 until fc) {
                    p += 12
                    if (frame > 0) skipCurve(2)
                }
            }

            fun parseAllAnimations(): ParsedAnimations {
                val skinInfo = parseSkins()
                p = skinInfo.skinsSectionEnd

                // Events
                val evCnt = varint(true)
                val eventAudioFlags = BooleanArray(evCnt)
                for (i in 0 until evCnt) {
                    readStrRef(); varint(false); p += 4; readStr()
                    val audioPath = readStr()
                    if (!audioPath.isNullOrEmpty()) {
                        p += 8
                        eventAudioFlags[i] = true
                    }
                }

                // Animations
                val animsCountOffset = p
                val animCnt = varint(true)
                val animsCountBytesLen = p - animsCountOffset
                val anims = ArrayList<AnimBlock>(animCnt)

                repeat(animCnt) {
                    val aStart = p
                    val aName = readStr() ?: ""
                    val bodyStart = p
                    varint(true) // numTimelines

                    // 1) Slot timelines
                    repeat(varint(true)) {
                        varint(true) // slotIndex
                        repeat(varint(true)) {
                            val tlType = u8()
                            val fc = varint(true)
                            when (tlType) {
                                0 -> repeat(fc) { p += 4; readStrRef() }
                                1 -> { varint(true); for (f in 0 until fc) { p += 8; if (f > 0) skipCurve(4) } }
                                2 -> { varint(true); for (f in 0 until fc) { p += 7; if (f > 0) skipCurve(3) } }
                                3 -> { varint(true); for (f in 0 until fc) { p += 11; if (f > 0) skipCurve(7) } }
                                4 -> { varint(true); for (f in 0 until fc) { p += 10; if (f > 0) skipCurve(6) } }
                                5 -> { varint(true); for (f in 0 until fc) { p += 5; if (f > 0) skipCurve(1) } }
                                else -> throw IllegalStateException("未知 Spine Slot Timeline 类型: $tlType")
                            }
                        }
                    }

                    // 2) Bone timelines
                    repeat(varint(true)) {
                        varint(true)
                        repeat(varint(true)) {
                            val tlType = u8()
                            val fc = varint(true)
                            when (tlType) {
                                0, 2, 3, 5, 6, 8, 9 -> skipTimeline1(fc)
                                1, 4, 7 -> skipTimeline2(fc)
                                else -> throw IllegalStateException("未知 Spine Bone Timeline 类型: $tlType")
                            }
                        }
                    }

                    // 3) IK
                    repeat(varint(true)) {
                        varint(true); val fc = varint(true); varint(true)
                        for (f in 0 until fc) { p += 12; if (f > 0) skipCurve(2); p += 3 }
                    }

                    // 4) Transform
                    repeat(varint(true)) {
                        varint(true); val fc = varint(true); varint(true)
                        for (f in 0 until fc) { p += 28; if (f > 0) skipCurve(6) }
                    }

                    // 5) Path
                    repeat(varint(true)) {
                        varint(true)
                        repeat(varint(true)) {
                            val tlType = u8()
                            val fc = varint(true)
                            when (tlType) {
                                0, 1 -> skipTimeline1(fc)
                                2 -> { varint(true); for (f in 0 until fc) { p += 16; if (f > 0) skipCurve(3) } }
                                else -> throw IllegalStateException("未知 Spine Path Timeline 类型: $tlType")
                            }
                        }
                    }

                    // 6) Deform
                    repeat(varint(true)) {
                        varint(true)
                        repeat(varint(true)) {
                            varint(true)
                            repeat(varint(true)) {
                                readStrRef()
                                val fc = varint(true)
                                varint(true)
                                for (f in 0 until fc) {
                                    p += 4
                                    if (f > 0) skipCurve(1)
                                    val endLen = varint(true)
                                    if (endLen > 0) {
                                        varint(true)
                                        p += 4 * endLen
                                    }
                                }
                            }
                        }
                    }

                    // 7) DrawOrder
                    repeat(varint(true)) {
                        p += 4
                        repeat(varint(true)) { varint(true); varint(true) }
                    }

                    // 8) Event timeline
                    repeat(varint(true)) {
                        p += 4
                        val evIdx = varint(true)
                        varint(false)
                        p += 4
                        if (bool()) readStr()
                        if (evIdx in eventAudioFlags.indices && eventAudioFlags[evIdx]) p += 8
                    }

                    val aEnd = p
                    anims.add(AnimBlock(aName, aStart, bodyStart, aEnd, d.copyOfRange(bodyStart, aEnd)))
                }

                return ParsedAnimations(
                    version = skinInfo.version,
                    animations = anims,
                    animsCountOffset = animsCountOffset,
                    animsCountBytesLen = animsCountBytesLen,
                    animsEndOffset = p,
                    trailingBytes = d.size - p,
                )
            }
        }

        fun parseSkins(skelBytes: ByteArray): ParsedSkins = Inspector(skelBytes).parseSkins()

        private fun attachmentBytesWithSafeInline(
            raw: ByteArray,
            a: AttachmentInfo,
            forbiddenRefSkins: Set<String>,
            meshesIndex: Map<Triple<String, Int, String>, AttachmentInfo>,
        ): ByteArray {
            if (a.type == 3) {
                val refSkin = a.refSkin ?: ""
                if (refSkin in forbiddenRefSkins) {
                    val parentKey = a.refParent ?: a.attKey
                    val parent = meshesIndex[Triple(refSkin, a.slotIdx, parentKey)]
                        ?: meshesIndex.entries.firstOrNull { (k, _) -> k.first == refSkin && k.third == parentKey }?.value
                    if (parent != null) {
                        val out = ByteArrayOutputStream(a.nameBytes.size + 1 + a.pathBytes.size + a.colorBytes.size + parent.meshGeomBytes.size)
                        out.write(a.nameBytes)
                        out.write(2)
                        out.write(a.pathBytes)
                        out.write(a.colorBytes)
                        out.write(parent.meshGeomBytes)
                        return out.toByteArray()
                    }
                }
            }
            return raw.copyOfRange(a.start, a.end)
        }

        private fun buildMergedSkinBody(
            raw: ByteArray,
            srcSkins: List<SkinBlock>,
            forbiddenRefSkins: Set<String>,
            meshesIndex: Map<Triple<String, Int, String>, AttachmentInfo>,
        ): ByteArray {
            val bones = LinkedHashSet<Int>()
            val ik = LinkedHashSet<Int>()
            val transform = LinkedHashSet<Int>()
            val pathC = LinkedHashSet<Int>()
            val slotsMap = LinkedHashMap<Int, LinkedHashMap<String, Pair<ByteArray, AttachmentInfo>>>()

            for (sk in srcSkins) {
                bones.addAll(sk.bones)
                ik.addAll(sk.ik)
                transform.addAll(sk.transform)
                pathC.addAll(sk.path)
                for (se in sk.slotEntries) {
                    val map = slotsMap.getOrPut(se.slotIdx) { LinkedHashMap() }
                    map[se.attKey] = se.attKeyBytes to se.info
                }
            }

            val out = ByteArrayOutputStream(512)
            for (arr in listOf(bones, ik, transform, pathC)) {
                out.write(encodeVarintPos(arr.size))
                for (idx in arr) out.write(encodeVarintPos(idx))
            }
            out.write(encodeVarintPos(slotsMap.size))
            for ((sidx, attsDict) in slotsMap) {
                out.write(encodeVarintPos(sidx))
                out.write(encodeVarintPos(attsDict.size))
                for ((_, pair) in attsDict) {
                    out.write(pair.first)
                    out.write(attachmentBytesWithSafeInline(raw, pair.second, forbiddenRefSkins, meshesIndex))
                }
            }
            return out.toByteArray()
        }

        /**
         * Remap named skins inside somua.skel according to DIY recipes.
         * Packs body + all 7 non-expression parts into `<target>/body`, keeps expression in `<target>/expression`,
         * and clears the other 7 skins (unless referenced as a LinkedMesh parent) with safe LinkedMesh inlining.
         */
        fun remapSomuaSkelBytes(
            origSkelBytes: ByteArray,
            recipesByTarget: Map<String, Map<String, String>>,
        ): ByteArray {
            if (recipesByTarget.isEmpty()) return origSkelBytes
            val parsed = parseSkins(origSkelBytes)
            val skinByName = parsed.skins.associateBy { it.name }
            val skinPlans = LinkedHashMap<String, List<SkinBlock>>()
            val bodyMergeParts = SOMUA_PART_KEYS.filter { it != "expression" }

            for ((targetIdRaw, partMap) in recipesByTarget) {
                val tid = targetIdRaw.trim()
                val dstBody = "$tid/body"
                val dstExpr = "$tid/expression"
                val origBody = skinByName[dstBody] ?: continue

                val mergeList = ArrayList<SkinBlock>()
                for (part in bodyMergeParts) {
                    val srcId = if (part in partMap) {
                        (partMap[part] ?: "").trim()
                    } else {
                        if (part == "body") tid else ""
                    }
                    if (srcId.isEmpty()) continue
                    skinByName["$srcId/$part"]?.let { mergeList.add(it) }
                }
                if (mergeList.isEmpty()) mergeList.add(origBody)
                skinPlans[dstBody] = mergeList

                val origExpr = skinByName[dstExpr]
                if (origExpr != null) {
                    val exprSrcId = (partMap["expression"] ?: tid).trim().ifEmpty { tid }
                    skinPlans[dstExpr] = listOf(skinByName["$exprSrcId/expression"] ?: origExpr)
                }

                for (part in bodyMergeParts) {
                    if (part == "body") continue
                    val dstP = "$tid/$part"
                    if (dstP in skinByName && dstP !in parsed.linkedTargets) {
                        skinPlans[dstP] = emptyList()
                    }
                }
            }

            if (skinPlans.isEmpty()) return origSkelBytes
            val modifiedParents = skinPlans.keys.intersect(parsed.linkedTargets)
            val out = ByteArrayOutputStream(origSkelBytes.size + 4096)
            out.write(origSkelBytes, 0, parsed.namedSkinsDataStart)
            val emptyBody = ByteArray(5)

            for (s in parsed.skins) {
                out.write(s.nameBytes)
                val plan = skinPlans[s.name]
                if (plan != null) {
                    if (plan.isEmpty()) {
                        out.write(emptyBody)
                    } else {
                        out.write(
                            buildMergedSkinBody(
                                raw = origSkelBytes,
                                srcSkins = plan,
                                forbiddenRefSkins = modifiedParents + s.name,
                                meshesIndex = parsed.meshesIndex,
                            )
                        )
                    }
                } else {
                    out.write(origSkelBytes, s.bodyStart, s.bodyEnd - s.bodyStart)
                }
            }
            out.write(origSkelBytes, parsed.skinsSectionEnd, origSkelBytes.size - parsed.skinsSectionEnd)
            return out.toByteArray()
        }

        fun listSpine4Animations(skelBytes: ByteArray): List<String> =
            AnimInspector(skelBytes).parseAllAnimations().animations.map { it.name }

        fun cloneSpine4Animations(skelBytes: ByteArray, aliasMap: Map<String, String>): ByteArray {
            if (aliasMap.isEmpty()) return skelBytes
            val info = AnimInspector(skelBytes).parseAllAnimations()
            require(info.trailingBytes == 0) {
                "Spine .skel 动画段末尾存在未知残留字节 (${info.trailingBytes} B)，已中止安全克隆"
            }
            val byName = LinkedHashMap<String, AnimBlock>()
            for (a in info.animations) byName[a.name] = a

            val toAppend = ByteArrayOutputStream()
            var added = 0
            for ((newNameRaw, srcNameRaw) in aliasMap) {
                val nn = newNameRaw.trim()
                val sn = srcNameRaw.trim()
                if (nn.isEmpty() || sn.isEmpty() || nn in byName) continue
                val src = byName[sn] ?: continue
                toAppend.write(encodeSpineStr(nn))
                toAppend.write(src.bodyBytes)
                byName[nn] = src
                added++
            }
            if (added == 0) return skelBytes

            val newCntBytes = encodeVarintPos(info.animations.size + added)
            val appendBytes = toAppend.toByteArray()
            val cntEnd = info.animsCountOffset + info.animsCountBytesLen
            val out = ByteArrayOutputStream(skelBytes.size + appendBytes.size + 8)
            out.write(skelBytes, 0, info.animsCountOffset)
            out.write(newCntBytes)
            out.write(skelBytes, cntEnd, info.animsEndOffset - cntEnd)
            out.write(appendBytes)
            return out.toByteArray()
        }
    }
}
