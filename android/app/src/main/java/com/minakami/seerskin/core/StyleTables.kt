package com.minakami.seerskin.core

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Pure-Kotlin lossless binary codecs & metadata tables for SeerSkin Studio Android v1.7.0:
 *  - ConfigPackage/mintmark.bytes (3,848+ mintmarks, exact 4-byte in-place rarity patching)
 *  - ConfigPackage/profilephoto.bytes (340+ profile namecards/avatars/frames/emojis, byte-exact roundtrip)
 *  - Official dynamic Spine catalog, Lobby dynamic BG slots (BG1/BG2/BG3), Featured BGMs & Battle Scene constants.
 */
object StyleTables {

    const val NAMECARD_SMALL_BUNDLE = "art_ui_namecard_smallcard"
    const val AVATAR_HEAD_BUNDLE = "art_ui_avatar_head"
    const val AVATAR_FRAME_BUNDLE = "art_ui_avatar_frame"
    const val EXPRESSION_BUNDLE = "art_ui_expression"
    const val COMMON_UI_BUNDLE = "art_ui_common"
    const val PET_TYPE_BUNDLE = "art_ui_pettype"
    const val MINTMARK_ICON_PREFIX = "assets/art/ui/assets/countermark/icon/"

    data class QualityFrameSpec(
        val sprite: String,
        val label: String,
        val colorArgb: Long,
    )

    val QUALITY_FRAMES: List<QualityFrameSpec> = listOf(
        QualityFrameSpec("rarity_item_5", "金色底框（传说 · 5档）", 0xFFF59E0BL),
        QualityFrameSpec("rarity_item_4", "紫色底框（史诗 · 4档）", 0xFFA855F7L),
        QualityFrameSpec("rarity_item_3", "蓝色底框（稀有 · 3档）", 0xFF3B82F6L),
        QualityFrameSpec("rarity_item_2", "绿色底框（精良 · 2档）", 0xFF10B981L),
        QualityFrameSpec("rarity_item_1", "灰白底框（普通 · 1档）", 0xFF94A3B8L),
        QualityFrameSpec("rarity_item_6", "绯红底框（隐藏 · 6档）", 0xFFEF4444L),
        QualityFrameSpec("rarity_item_0", "默认蓝框（0档兜底）", 0xFF64748BL),
    )

    const val LOBBY_SPINE_BUNDLE = "game_spine_mainpanel"
    const val LOBBY_THUMB_BUNDLE = "art_ui_mainbg"

    const val BATTLE_SCENE_BUNDLE = "game_scenes_scene_sc_pve"
    const val BATTLE_ENV_MAT_BUNDLE = "defaultpackage_share_assets_art_environmental_model_materials.bundle"
    const val BATTLE_ENV_TEX_BUNDLE = "defaultpackage_share_assets_art_environmental_texture.bundle"

    data class RarityTier(
        val value: Int,
        val label: String,
        val shortLabel: String,
        val colorArgb: Long,
    )

    val RARITY_TIERS: List<RarityTier> = listOf(
        RarityTier(5, "金色（传说最高档）", "金·传说", 0xFFF59E0BL),
        RarityTier(4, "紫色（史诗次高档）", "紫·史诗", 0xFFA855F7L),
        RarityTier(3, "蓝色（稀有档）", "蓝·稀有", 0xFF3B82F6L),
        RarityTier(2, "绿色（精良档）", "绿·精良", 0xFF10B981L),
        RarityTier(1, "灰白（普通基础档）", "灰·普通", 0xFF94A3B8L),
        RarityTier(6, "绯红（隐藏神框体验）", "红·隐藏", 0xFFEF4444L),
        RarityTier(0, "默认底框（碎片/无档）", "默认", 0xFF64748BL),
    )

    val RARITY_BY_VALUE: Map<Int, RarityTier> = RARITY_TIERS.associateBy { it.value }

    fun mintmarkTypeLabel(code: Int): String = when (code) {
        0 -> "能力刻印"
        1 -> "技能刻印"
        3 -> "全能刻印"
        4 -> "刻印碎片"
        else -> "刻印"
    }

    data class MintmarkRow(
        val id: Int,
        val name: String,
        val effect: String,
        val maxLevel: Int,
        val seriesId: Int,
        val levelGrade: Int,
        val rarity: Int,
        val rarityOff: Int,
        val typeCode: Int,
    ) {
        val typeLabel: String get() = mintmarkTypeLabel(typeCode)
    }

    /**
     * Exact binary parser for ConfigPackage/mintmark.bytes (script payload).
     * Captures exact 4-byte little-endian `rarityOff` for zero-drift in-place patching.
     */
    fun parseMintmarkBytes(raw: ByteArray): List<MintmarkRow> {
        require(raw.size >= 6 && (raw[0].toInt() and 0xFF) == 1 && (raw[1].toInt() and 0xFF) == 1) {
            "mintmark.bytes 文件头格式不匹配"
        }
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        val cnt = bb.getInt(2)
        var p = 6

        fun skipIntArr() {
            if ((raw[p].toInt() and 0xFF) != 0) {
                p += 1
                val n = bb.getInt(p)
                p += 4 + n * 4
            } else {
                p += 1
            }
        }

        fun readU16Str(): String {
            val n = bb.getShort(p).toInt() and 0xFFFF
            p += 2
            val s = String(raw, p, n, Charsets.UTF_8)
            p += n
            return s
        }

        val out = ArrayList<MintmarkRow>(cnt)
        for (i in 0 until cnt) {
            skipIntArr() // base_attr
            skipIntArr() // arg_arr
            p += 4 // _pre
            val name = readU16Str()
            val eff = readU16Str()
            skipIntArr() // extra_attr
            val maxLvl = bb.getInt(p)
            val mid = bb.getInt(p + 8)
            p += 20 // max_lvl, u2, mid, v0, max_stack
            skipIntArr() // max_attr
            val seriesId = bb.getInt(p)
            p += 4
            skipIntArr() // mon_ids
            skipIntArr() // move_ids
            val qOff = p
            val levelGrade = bb.getInt(p)
            val rarity = bb.getInt(p + 4)
            val typeCode = bb.getInt(p + 16)
            p += 20
            out.add(
                MintmarkRow(
                    id = mid,
                    name = name,
                    effect = eff,
                    maxLevel = maxLvl,
                    seriesId = seriesId,
                    levelGrade = levelGrade,
                    rarity = rarity,
                    rarityOff = qOff + 4,
                    typeCode = typeCode,
                )
            )
        }
        require(p <= raw.size) {
            "mintmark.bytes 边界校验失败: cursor=$p > len=${raw.size}"
        }
        return out
    }

    /**
     * Patch one or more mintmark rarities in-place (exact same byte length).
     * @param edits Map of mintmark ID -> target rarity value (0..6).
     */
    fun patchMintmarkRarities(raw: ByteArray, edits: Map<Int, Int>): ByteArray {
        if (edits.isEmpty()) return raw
        val rows = parseMintmarkBytes(raw)
        val byId = rows.associateBy { it.id }
        val out = raw.copyOf()
        val bb = ByteBuffer.wrap(out).order(ByteOrder.LITTLE_ENDIAN)
        for ((mid, newRarity) in edits) {
            val r = byId[mid] ?: continue
            bb.putInt(r.rarityOff, newRarity)
        }
        return out
    }

    // ------------------------------------------------------------------
    // ConfigPackage/profilephoto.bytes exact bidirectional codec
    // ------------------------------------------------------------------
    data class ProfilePhotoRecord(
        val u0: Int,
        val desc: String,
        val u1: Int,
        val jump: String,
        val u2: Int,
        val icon: Int,
        val id: Int,
        val name: String,
        val quality: Int,
        var s3: String, // dynamic Spine key (e.g. kingSkinDouble, weiSkinCard, kingSkinAvatar, emo_1_101)
        val tp: Int,
        val tagS4: String,
        val u4: Int, // 1=avatar_head, 2=avatar_frame, 3=namecard, 6=emoji
        val u5: Int,
        val u6: Int,
    ) {
        val category: String
            get() = when {
                u4 == 3 || tagS4 == "我是名片" -> "namecard"
                u4 == 1 || tagS4 == "我是头像" -> "avatar_head"
                u4 == 2 || tagS4 == "我是头像框" || (tagS4.contains("赛季") && tagS4.contains("证明")) -> "avatar_frame"
                u4 == 6 || tagS4 == "[#emj]" -> "emoji"
                else -> "other"
            }
    }

    data class ParsedProfilePhoto(
        val headerVer: Int,
        val records: List<ProfilePhotoRecord>,
    )

    fun parseProfilePhotoBytes(raw: ByteArray): ParsedProfilePhoto {
        require(raw.size >= 5 && (raw[0].toInt() and 0xFF) == 1) {
            "profilephoto.bytes 文件头格式不匹配"
        }
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        val cnt = bb.getInt(1)
        var p = 5

        fun readStr(): String {
            val ln = bb.getShort(p).toInt() and 0xFFFF
            p += 2
            val s = String(raw, p, ln, Charsets.UTF_8)
            p += ln
            return s
        }

        val recs = ArrayList<ProfilePhotoRecord>(cnt)
        for (i in 0 until cnt) {
            val u0 = bb.getInt(p); p += 4
            val desc = readStr()
            val u1 = bb.getInt(p); p += 4
            val jump = readStr()
            val u2 = bb.getInt(p); val icon = bb.getInt(p + 4); val rid = bb.getInt(p + 8); p += 12
            val name = readStr()
            val quality = bb.getInt(p); p += 4
            val s3 = readStr()
            val tp = bb.getInt(p); p += 4
            val tagS4 = readStr()
            val u4 = bb.getInt(p); val u5 = bb.getInt(p + 4); val u6 = bb.getInt(p + 8); p += 12
            recs.add(
                ProfilePhotoRecord(
                    u0 = u0, desc = desc, u1 = u1, jump = jump,
                    u2 = u2, icon = icon, id = rid, name = name,
                    quality = quality, s3 = s3, tp = tp, tagS4 = tagS4,
                    u4 = u4, u5 = u5, u6 = u6,
                )
            )
        }
        require(p == raw.size) {
            "profilephoto.bytes 对齐校验失败: cursor=$p != len=${raw.size}"
        }
        return ParsedProfilePhoto(raw[0].toInt() and 0xFF, recs)
    }

    fun buildProfilePhotoBytes(parsed: ParsedProfilePhoto): ByteArray {
        val out = ByteArrayOutputStream(parsed.records.size * 64 + 16)
        val tmp4 = ByteArray(4)
        val bb4 = ByteBuffer.wrap(tmp4).order(ByteOrder.LITTLE_ENDIAN)
        fun wInt(v: Int) {
            bb4.putInt(0, v)
            out.write(tmp4)
        }
        fun wStr(s: String) {
            val b = s.toByteArray(Charsets.UTF_8)
            out.write(b.size and 0xFF)
            out.write((b.size ushr 8) and 0xFF)
            out.write(b)
        }

        out.write(parsed.headerVer and 0xFF)
        wInt(parsed.records.size)
        for (r in parsed.records) {
            wInt(r.u0)
            wStr(r.desc)
            wInt(r.u1)
            wStr(r.jump)
            wInt(r.u2); wInt(r.icon); wInt(r.id)
            wStr(r.name)
            wInt(r.quality)
            wStr(r.s3)
            wInt(r.tp)
            wStr(r.tagS4)
            wInt(r.u4); wInt(r.u5); wInt(r.u6)
        }
        return out.toByteArray()
    }

    /**
     * Patch `s3` dynamic Spine keys for selected items.
     * @param overrides Map of "$category:$iconStr" -> targetSpineKey (e.g. "namecard:1" -> "kingSkinDouble").
     */
    fun patchProfilePhotoDynamicBindings(raw: ByteArray, overrides: Map<String, String>): ByteArray {
        if (overrides.isEmpty()) return raw
        val parsed = parseProfilePhotoBytes(raw)
        val updated = parsed.records.map { r ->
            val key = "${r.category}:${r.icon}"
            val ov = overrides[key]
            if (ov != null) r.copy(s3 = ov) else r
        }
        return buildProfilePhotoBytes(ParsedProfilePhoto(parsed.headerVer, updated))
    }

    // ------------------------------------------------------------------
    // Official Dynamic Spine Catalog (auto-enriched from profilephoto.bytes)
    // ------------------------------------------------------------------
    data class DynamicSpineOption(
        val category: String, // namecard | avatar_head | avatar_frame | emoji
        val spineKey: String,
        val displayName: String,
        val desc: String,
        val sourceIconId: String,
    )

    val OFFICIAL_DYNAMIC_SPINES: List<DynamicSpineOption> = listOf(
        DynamicSpineOption("namecard", "kingSkinDouble", "双生烈阳（动态名片）", "双生烈阳活动限定动态名片", "66"),
        DynamicSpineOption("namecard", "weiSkinCard", "虹辉颂歌（动态名片）", "于生命中得见·薇尔诗「虹辉的颂诗」动态名片", "57"),
        DynamicSpineOption("avatar_head", "kingSkinAvatar", "双生烈阳（动态头像）", "双生烈阳双人交替动态头像", "74"),
        DynamicSpineOption("avatar_head", "weiSkinAvatar", "流芳的微笑（动态头像）", "薇尔诗「虹辉的颂诗」动态头像", "71"),
        DynamicSpineOption("avatar_frame", "kingSkinFrame", "帝皇记忆（动态头像框）", "双生烈阳动态流光头像框", "101"),
        DynamicSpineOption("avatar_frame", "weiSkinFrame", "花蔓枝桠（动态头像框）", "薇尔诗花蔓动态头像框", "81"),
        DynamicSpineOption("emoji", "emo_1_101", "让你两只手（动态表情）", "暗渊之灾·洛基限定动态表情", "208"),
        DynamicSpineOption("emoji", "emo_2_101", "怕不怕（动态表情）", "浪浪山联动动态表情", "162"),
        DynamicSpineOption("emoji", "emo_3_101", "卡布达-挠头（动态表情）", "铁甲小宝联动动态表情", "179"),
        DynamicSpineOption("emoji", "emo_3_102", "鲨鱼辣椒-就你了！（动态表情）", "铁甲小宝联动动态表情", "180"),
        DynamicSpineOption("emoji", "emo_4_101", "敬你一杯（动态表情）", "夜宴余杯·潘多拉限定动态表情", "329"),
    )

    // ------------------------------------------------------------------
    // Lobby 3 Dynamic Backgrounds & Featured BGMs
    // ------------------------------------------------------------------
    data class LobbyBgSlot(
        val id: String,
        val prefix: String,
        val thumbItem: String,
        val name: String,
        val desc: String,
        val bgmBundle: String,
        val bgmTitle: String,
    )

    val LOBBY_BG_SLOTS: List<LobbyBgSlot> = listOf(
        LobbyBgSlot(
            id = "bg1",
            prefix = "BG1",
            thumbItem = "0",
            name = "默认背景（飞船大厅）",
            desc = "免费自带大厅飞船动态背景（BG1）",
            bgmBundle = "game_audios_bgm_sound_mss_bgm_1",
            bgmTitle = "大厅默认背景 BGM（MSS_BGM_1）",
        ),
        LobbyBgSlot(
            id = "bg2",
            prefix = "BG2",
            thumbItem = "1",
            name = "悦动星辰（演唱会舞台）",
            desc = "蒂朵星光演唱会动态舞台背景（BG2）",
            bgmBundle = "game_audios_bgm_sound_mss_bgm_2",
            bgmTitle = "悦动星辰专属 BGM（MSS_BGM_2）",
        ),
        LobbyBgSlot(
            id = "bg3",
            prefix = "BG3",
            thumbItem = "2",
            name = "古堡晚宴（古堡壁炉厅）",
            desc = "古堡晚宴动态烛火大厅背景（BG3）",
            bgmBundle = "game_audios_bgm_sound_mss_bgm_3",
            bgmTitle = "古堡晚宴专属 BGM（MSS_BGM_3）",
        ),
    )

    data class FeaturedBgm(
        val bundleName: String,
        val title: String,
        val scene: String,
    )

    val FEATURED_BGMS: List<FeaturedBgm> = listOf(
        FeaturedBgm("game_audios_bgm_sound_mss_bgm_1", "大厅主页 · 默认背景专属 BGM（MSS_BGM_1）", "大厅主页"),
        FeaturedBgm("game_audios_bgm_sound_mss_bgm_2", "大厅主页 · 悦动星辰专属 BGM（MSS_BGM_2）", "大厅主页"),
        FeaturedBgm("game_audios_bgm_sound_mss_bgm_3", "大厅主页 · 古堡晚宴专属 BGM（MSS_BGM_3）", "大厅主页"),
        FeaturedBgm("game_audios_bgm_bgm_login", "首页登录界面 BGM（主）", "首页登录"),
        FeaturedBgm("game_audios_bgm_sound_bgm_login", "首页登录界面 BGM（同步副本）", "首页登录"),
        FeaturedBgm("game_audios_bgm_bgm_001", "赛尔号飞船地图经典 BGM（BGM_001）", "经典地图"),
        FeaturedBgm("game_audios_bgm_fightbg_sound", "常规对战背景音乐（FightBg_Sound）", "对战音乐"),
        FeaturedBgm("game_audios_bgm_boss_sound", "BOSS 战背景音乐（Boss_sound）", "对战音乐"),
        FeaturedBgm("game_audios_bgm_kingskin_bgm", "王者/传说皮肤展示 BGM", "皮肤展厅"),
        FeaturedBgm("game_audios_bgm_mark_wheel_bgm", "刻印轮盘界面 BGM", "刻印玩法"),
        FeaturedBgm("game_audios_bgm_sound_2026yearsvip", "2026 年费主题 BGM", "主题活动"),
    )

    fun buildLobbyWallpaperAtlasAndSkel(prefix: String, slotId: String): Pair<ByteArray, ByteArray> {
        val atlasTxt = buildString {
            append('\n')
            append(prefix).append(".png\n")
            append("size:1724,798\n")
            append("filter:Linear,Linear\n")
            append("pma:true\n")
            append("bg\n")
            append("bounds:0,0,1724,798\n")
            append("offsets:0,0,1724,798\n")
        }.toByteArray(Charsets.UTF_8)

        val skelJson = """{"skeleton":{"hash":"seerskin_$slotId","spine":"4.0.64","x":-862,"y":-399,"width":1724,"height":798},"bones":[{"name":"root"}],"slots":[{"name":"bg","bone":"root","attachment":"bg"}],"skins":[{"name":"default","attachments":{"bg":{"bg":{"width":1724,"height":798}}}}],"animations":{"animation":{}}}"""
            .toByteArray(Charsets.UTF_8)
        return atlasTxt to skelJson
    }

    // ------------------------------------------------------------------
    // v1.8.0: Pet Art (pet_half / pet_body), Battle HeadFrames & SignBuffs,
    //         Signboard.bytes (Main-Screen Voice), PetFightSkinSkillReplace.bytes
    // ------------------------------------------------------------------
    const val PET_HALF_BUNDLE_PREFIX = "art_ui_assets_pet_half_"
    const val PET_BODY_BUNDLE_PREFIX = "art_ui_assets_pet_body_"
    const val BATTLE_HEADFRAME_BUNDLE = "art_ui_battleeffect_headframe"
    const val BATTLE_SIGNBUFF_BUNDLE = "art_ui_battleeffect_signbuff"
    const val PETSPEAKER_TEMPLATE_BUNDLE = "game_audios_cv_petspeaker"

    data class SignIconRecord(
        val id: Int,
        val name: String,
        val des: String,
        val numDes: String,
        val headFrames: List<String>,
        val directPids: List<Int>,
        val subNames: List<String>,
    )

    fun parseSignIconFightBytes(raw: ByteArray): Map<Int, SignIconRecord> {
        if (raw.size < 6) return emptyMap()
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        var p = 2
        val cnt = bb.getInt(p); p += 4
        fun rStr(): String {
            if (p + 2 > raw.size) { p = raw.size; return "" }
            val n = bb.getShort(p).toInt() and 0xFFFF; p += 2
            val end = (p + n).coerceAtMost(raw.size)
            val s = String(raw, p, end - p, Charsets.UTF_8)
            p = end
            return s
        }
        fun rStrArr(): List<String> {
            if (p >= raw.size) return emptyList()
            val flag = raw[p++].toInt() and 0xFF
            if (flag == 0 || p + 4 > raw.size) return emptyList()
            val n = bb.getInt(p); p += 4
            val arr = ArrayList<String>(n.coerceIn(0, 256))
            repeat(n.coerceAtLeast(0)) { arr.add(rStr()) }
            return arr
        }
        val out = LinkedHashMap<Int, SignIconRecord>()
        for (i in 0 until cnt) {
            if (p + 4 > raw.size) break
            val des = rStr()
            val numDes = rStr()
            if (p + 4 > raw.size) break
            p += 4 // kind_flag
            rStr() // s4
            val name = rStr()
            val headFrames = rStrArr()
            if (p + 8 > raw.size) break
            val recId = bb.getInt(p); p += 8 // recId + hasTips
            val monstersArr = rStrArr()
            if (p + 8 > raw.size) break
            p += 8
            rStrArr() // sub_des
            rStrArr() // sub_icons
            val subNames = rStrArr()
            val tail = rStr()

            val pids = LinkedHashSet<Int>()
            for (m in monstersArr) {
                val parts = m.split("_")
                val cand = if (parts.size >= 2) parts[1] else parts[0]
                cand.toIntOrNull()?.takeIf { it > 0 }?.let { pids.add(it) }
            }
            out[recId] = SignIconRecord(
                id = recId,
                name = name.ifBlank { tail.ifBlank { "印记 #$recId" } },
                des = des,
                numDes = numDes,
                headFrames = headFrames,
                directPids = pids.toList(),
                subNames = subNames,
            )
        }
        return out
    }

    data class EffectIconRecord(
        val id: Int,
        val title: String,
        val des: String,
        val tags: List<String>,
        val petIds: List<Int>,
    )

    fun parseEffectIconBytes(raw: ByteArray): List<EffectIconRecord> {
        if (raw.size < 6) return emptyList()
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        var p = 2
        val cnt = bb.getInt(p); p += 4
        fun rStr(): String {
            if (p + 2 > raw.size) { p = raw.size; return "" }
            val n = bb.getShort(p).toInt() and 0xFFFF; p += 2
            val end = (p + n).coerceAtMost(raw.size)
            val s = String(raw, p, end - p, Charsets.UTF_8)
            p = end
            return s
        }
        fun rStrArr(): List<String> {
            if (p >= raw.size) return emptyList()
            val flag = raw[p++].toInt() and 0xFF
            if (flag == 0 || p + 4 > raw.size) return emptyList()
            val n = bb.getInt(p); p += 4
            val arr = ArrayList<String>(n.coerceIn(0, 256))
            repeat(n.coerceAtLeast(0)) { arr.add(rStr()) }
            return arr
        }
        fun rIntArr(): List<Int> {
            if (p >= raw.size) return emptyList()
            val flag = raw[p++].toInt() and 0xFF
            if (flag == 0 || p + 4 > raw.size) return emptyList()
            val n = bb.getInt(p); p += 4
            val arr = ArrayList<Int>(n.coerceIn(0, 256))
            for (k in 0 until n.coerceAtLeast(0)) {
                if (p + 4 > raw.size) break
                arr.add(bb.getInt(p)); p += 4
            }
            return arr
        }
        val out = ArrayList<EffectIconRecord>()
        for (i in 0 until cnt) {
            if (p + 4 > raw.size) break
            val eid = bb.getInt(p); p += 4
            val desColor = rStr()
            rStr() // tag
            val title = rStr()
            rStrArr() // tips
            if (p + 16 > raw.size) break
            p += 16
            rIntArr()
            if (p + 8 > raw.size) break
            p += 8
            val petIds = rIntArr().filter { it > 0 }
            rIntArr()
            val buffTags = rStrArr()
            if (p + 4 > raw.size) break
            p += 4
            val desPlain = rStr()
            if (p + 8 > raw.size) break
            p += 8
            if (petIds.isNotEmpty()) {
                out.add(
                    EffectIconRecord(
                        id = eid,
                        title = title,
                        des = desColor.ifBlank { desPlain },
                        tags = buffTags,
                        petIds = petIds,
                    )
                )
            }
        }
        return out
    }

    // ---- ConfigPackage/Signboard.bytes (Main-Screen Lobby Voice & Bubble Text) ----
    data class SignboardRecord(
        val id: Int,
        val monId: Int,
        val content: String,
        val endTime: List<Int>? = null,
        val month: List<Int>? = null,
        val startTime: List<Int>? = null,
        val voice: String = "",
        val x: Int = 260,
        val y: Int = 160,
    )

    fun parseSignboardBytes(raw: ByteArray): List<SignboardRecord> {
        if (raw.size < 5 || raw[0].toInt() == 0) return emptyList()
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        var p = 1
        val cnt = bb.getInt(p); p += 4
        fun rStr(): String {
            val n = bb.getShort(p).toInt() and 0xFFFF; p += 2
            val s = String(raw, p, n, Charsets.UTF_8); p += n
            return s
        }
        fun rOptIntArr(): List<Int>? {
            val f = raw[p++].toInt() and 0xFF
            if (f == 0) return null
            val n = bb.getInt(p); p += 4
            val arr = ArrayList<Int>(n)
            repeat(n) { arr.add(bb.getInt(p)); p += 4 }
            return arr
        }
        val out = ArrayList<SignboardRecord>(cnt)
        for (i in 0 until cnt) {
            val content = rStr()
            val endTime = rOptIntArr()
            val recId = bb.getInt(p); val monId = bb.getInt(p + 4); p += 8
            val month = rOptIntArr()
            val startTime = rOptIntArr()
            val voice = rStr()
            val x = bb.getInt(p); val y = bb.getInt(p + 4); p += 8
            out.add(SignboardRecord(recId, monId, content, endTime, month, startTime, voice, x, y))
        }
        require(p == raw.size) { "Signboard.bytes 对齐失败: $p != ${raw.size}" }
        return out
    }

    fun buildSignboardBytes(records: List<SignboardRecord>): ByteArray {
        val out = ByteArrayOutputStream(records.size * 48 + 16)
        val tmp4 = ByteArray(4)
        val bb4 = ByteBuffer.wrap(tmp4).order(ByteOrder.LITTLE_ENDIAN)
        fun wInt(v: Int) { bb4.putInt(0, v); out.write(tmp4) }
        fun wStr(s: String) {
            val b = s.toByteArray(Charsets.UTF_8)
            out.write(b.size and 0xFF); out.write((b.size ushr 8) and 0xFF)
            out.write(b)
        }
        fun wOptIntArr(arr: List<Int>?) {
            if (arr == null) {
                out.write(0)
            } else {
                out.write(1)
                wInt(arr.size)
                for (v in arr) wInt(v)
            }
        }
        out.write(1)
        wInt(records.size)
        for (r in records) {
            wStr(r.content)
            wOptIntArr(r.endTime)
            wInt(r.id); wInt(r.monId)
            wOptIntArr(r.month)
            wOptIntArr(r.startTime)
            wStr(r.voice)
            wInt(r.x); wInt(r.y)
        }
        return out.toByteArray()
    }

    // ---- ConfigPackage/PetFightSkinSkillReplace.bytes ----
    data class SkillReplaceSkill(
        val action: String,
        val id: Int,
        val replaceId: Int,
    )

    data class SkillReplaceRecord(
        val petId: Int,
        val skill: SkillReplaceSkill?,
        val skinId: Int,
    )

    fun parseSkillReplaceBytes(raw: ByteArray): List<SkillReplaceRecord> {
        if (raw.size < 6 || raw[0].toInt() == 0 || raw[1].toInt() == 0) return emptyList()
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        var p = 2
        val cnt = bb.getInt(p); p += 4
        val out = ArrayList<SkillReplaceRecord>(cnt)
        for (i in 0 until cnt) {
            val petId = bb.getInt(p); p += 4
            val hasSk = (raw[p++].toInt() and 0xFF) != 0
            val sk = if (hasSk) {
                val alen = bb.getShort(p).toInt() and 0xFFFF; p += 2
                val act = String(raw, p, alen, Charsets.UTF_8); p += alen
                val sid = bb.getInt(p); val rid = bb.getInt(p + 4); p += 8
                SkillReplaceSkill(act, sid, rid)
            } else null
            val skinId = bb.getInt(p); p += 4
            out.add(SkillReplaceRecord(petId, sk, skinId))
        }
        require(p == raw.size) { "PetFightSkinSkillReplace.bytes 对齐失败: $p != ${raw.size}" }
        return out
    }

    fun buildSkillReplaceBytes(records: List<SkillReplaceRecord>): ByteArray {
        val out = ByteArrayOutputStream(records.size * 24 + 16)
        val tmp4 = ByteArray(4)
        val bb4 = ByteBuffer.wrap(tmp4).order(ByteOrder.LITTLE_ENDIAN)
        fun wInt(v: Int) { bb4.putInt(0, v); out.write(tmp4) }
        out.write(1); out.write(1)
        wInt(records.size)
        for (r in records) {
            wInt(r.petId)
            val sk = r.skill
            if (sk != null) {
                out.write(1)
                val ab = sk.action.toByteArray(Charsets.UTF_8)
                out.write(ab.size and 0xFF); out.write((ab.size ushr 8) and 0xFF)
                out.write(ab)
                wInt(sk.id); wInt(sk.replaceId)
            } else {
                out.write(0)
            }
            wInt(r.skinId)
        }
        return out.toByteArray()
    }

    // ---- ConfigPackage/skillTypes.bytes (142 single & dual pet/skill element type names) ----
    data class SkillTypeInfo(
        val id: String,
        val cnName: String,
        val isDouble: Boolean,
    )

    fun parseSkillTypesBytes(raw: ByteArray): Map<String, SkillTypeInfo> {
        val out = LinkedHashMap<String, SkillTypeInfo>()
        try {
            if (raw.size >= 6) {
                val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
                var off = 2
                val cnt = bb.getInt(off); off += 4
                for (i in 0 until cnt) {
                    if (off + 2 > raw.size) break
                    val al = bb.getShort(off).toInt() and 0xFFFF; off += 2 + al
                    if (off + 2 > raw.size) break
                    val cl = bb.getShort(off).toInt() and 0xFFFF; off += 2
                    val cn = if (off + cl <= raw.size) String(raw, off, cl, Charsets.UTF_8).trim() else ""
                    off += cl
                    if (off >= raw.size) break
                    val hasE = (raw[off++].toInt() and 0xFF) != 0
                    if (hasE) {
                        if (off + 4 > raw.size) break
                        val ec = bb.getInt(off); off += 4
                        for (j in 0 until ec) {
                            if (off + 2 > raw.size) break
                            val el = bb.getShort(off).toInt() and 0xFFFF; off += 2 + el
                        }
                    }
                    if (off + 8 > raw.size) break
                    val tid = bb.getInt(off); val isDou = bb.getInt(off + 4); off += 8
                    if (cn.isNotEmpty()) {
                        val k = tid.toString()
                        out[k] = SkillTypeInfo(k, cn, isDou != 0)
                    }
                }
            }
        } catch (_: Throwable) {
        }
        out.putIfAbsent("prop", SkillTypeInfo("prop", "属性技能", false))
        out.putIfAbsent("0", SkillTypeInfo("0", "未知/无属性", false))
        out.putIfAbsent("300", SkillTypeInfo("300", "特殊属性", false))
        return out
    }
}
