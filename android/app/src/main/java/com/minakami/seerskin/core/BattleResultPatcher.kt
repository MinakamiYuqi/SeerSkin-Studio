package com.minakami.seerskin.core

import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.zip.ZipInputStream
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.sin

/**
 * Pure-Kotlin 1:1 port of PC `battle_result_studio.py` for Android v1.8.0 (JVM-testable!):
 *  - 5 built-in 1080p transparent-frame presets (P5R 6-Panel, P5R Burst, Ace Magazine, Cyber HUD, Tarot Polaroid)
 *    + 3 frameless grids (Official 6-Column, Slash 6, Comic 2x3)
 *  - Imports PC `.seerskin_result.zip` template packages (`layout.json` + `overlay.png`)
 *  - Patches `DefaultPackage/game_ui_battleresultpanel`:
 *      * 6-slot transforms, counter-rotation, z-order, hide bg/vignette/Lv.100 stats
 *      * `BattleResultPVE_Openwin.anim` slide-in X curves shift
 *      * `sactx-0` expansion (2048x2048 -> 2048x4096) + `pass_di` SpriteAtlas/Sprite/VertexData redirect
 *      * Full-screen `grpRight/img` stretch (`m_RaycastTarget = 0`)
 */
object BattleResultPatcher {

    const val RESULT_BUNDLE = "game_ui_battleresultpanel"
    const val CANVAS_W = 1136f
    const val CANVAS_H = 640f
    const val OVERLAY_W = 1920
    const val OVERLAY_H = 1080
    const val OVERLAY_Y_UNITY = 2048
    const val GRPRIGHT_POS_X = 369.0491943359375f
    const val GRPRIGHT_SD_X = -738.098876953125f
    const val BUILTIN_PREFIX = "builtin://"

    private const val CLASS_GAME_OBJECT = 1
    private const val CLASS_TEXTURE2D = 28
    private const val CLASS_ANIMATION_CLIP = 74
    private const val CLASS_MONO_BEHAVIOUR = 114
    private const val CLASS_ASSET_BUNDLE = 142
    private const val CLASS_SPRITE = 213
    private const val CLASS_RECT_TRANSFORM = 224
    private const val CLASS_CANVAS_GROUP = 225
    private const val CLASS_SPRITE_ATLAS = 687078895

    private val ORIG_SLOT_NAMES = listOf(
        "~petItem", "~petItem_1", "~petItem_2", "~petItem_3", "~petItem_4", "~petItem_5"
    )
    private val ORIG_SLOT_XS = listOf(60.5f, 183.5f, 306.5f, 429.5f, 552.5f, 675.5f)

    data class SlotCfg(
        val index: Int,
        val x: Float,
        val y: Float,
        val w: Float,
        val h: Float,
        val rot: Float = 0f,
        val petScale: Float = 1f,
        val petOx: Float = 0f,
        val petOy: Float = 0f,
        val uprightPet: Boolean = true,
        val zOrder: Int = index,
        val visible: Boolean = true,
    ) {
        fun toJson(): JSONObject = JSONObject().apply {
            put("index", index)
            put("x", x.toDouble())
            put("y", y.toDouble())
            put("w", w.toDouble())
            put("h", h.toDouble())
            put("rot", rot.toDouble())
            put("pet_scale", petScale.toDouble())
            put("pet_ox", petOx.toDouble())
            put("pet_oy", petOy.toDouble())
            put("upright_pet", uprightPet)
            put("z_order", zOrder)
            put("visible", visible)
        }
    }

    data class LayoutCfg(
        val id: String,
        val name: String,
        val shortTag: String = "",
        val desc: String = "",
        val slots: List<SlotCfg>,
        val overlayPath: String = "", // "builtin://<file.png>" or local cached PNG path or ""
        val overlayFit: String = "stretch",
        val hideSlotBg: Boolean = false,
        val hideSlotVignette: Boolean = false,
        val hideSlotStats: Boolean = false,
        val hideRightShade: Boolean = false,
    ) {
        fun toJson(): JSONObject = JSONObject().apply {
            put("id", id)
            put("name", name)
            put("short_tag", shortTag)
            put("desc", desc)
            put("canvas_w", CANVAS_W.toDouble())
            put("canvas_h", CANVAS_H.toDouble())
            put("overlay_png_path", overlayPath)
            put("overlay_fit", overlayFit)
            put("hide_slot_bg", hideSlotBg)
            put("hide_slot_vignette", hideSlotVignette)
            put("hide_slot_stats", hideSlotStats)
            put("hide_right_shade", hideRightShade)
            put("slots", JSONArray().apply { slots.forEach { put(it.toJson()) } })
        }
    }

    data class ImportedTemplate(
        val layout: LayoutCfg,
        val overlayPngBytes: ByteArray?,
    )

    private fun makeSlots(rows: List<FloatArray>): List<SlotCfg> =
        rows.mapIndexed { i, r ->
            SlotCfg(
                index = i,
                x = r[0],
                y = r[1],
                w = r[2],
                h = r[3],
                rot = r[4],
                petScale = r[5],
                petOx = 0f,
                petOy = r[6],
                uprightPet = true,
                zOrder = i,
                visible = true,
            )
        }

    fun builtinPresets(): List<LayoutCfg> = listOf(
        LayoutCfg(
            id = "p5r_6panel",
            name = "💥 P5R 总攻击六格",
            shortTag = "红黑裂框",
            desc = "内置 1920×1080 真透明 P5R 红黑错位六格前景框 + 精确零穿帮 -15° 六槽摆位，开箱即用！",
            slots = makeSlots(
                listOf(
                    floatArrayOf(84.1f, 186.5f, 242.3f, 369.0f, -15.0f, 1.04f, 18.0f),
                    floatArrayOf(337.1f, 140.4f, 249.8f, 326.9f, -15.0f, 1.04f, 26.0f),
                    floatArrayOf(635.1f, 96.6f, 328.2f, 257.3f, -15.0f, 1.02f, 48.0f),
                    floatArrayOf(104.4f, 523.3f, 227.4f, 271.9f, -15.0f, 1.04f, 22.0f),
                    floatArrayOf(340.8f, 492.5f, 224.8f, 334.8f, -15.0f, 1.04f, 24.0f),
                    floatArrayOf(634.8f, 441.1f, 349.3f, 387.7f, -15.0f, 1.05f, 12.0f),
                )
            ),
            overlayPath = "${BUILTIN_PREFIX}p5r_6panel_frame.png",
            hideSlotBg = true,
            hideSlotVignette = true,
            hideSlotStats = true,
        ),
        LayoutCfg(
            id = "p5r_burst",
            name = "🔥 P5R 爆裂王牌",
            shortTag = "大主格+集中线",
            desc = "1 号位通高大主格 + 5 格极速斜切分镜，叠加右侧漫画集中线与 ALL-OUT 红黑饰带！",
            slots = makeSlots(
                listOf(
                    floatArrayOf(98.5f, 335.2f, 294.8f, 663.3f, -13.0f, 1.04f, 12.0f),
                    floatArrayOf(344.8f, 145.4f, 249.4f, 325.6f, -13.0f, 1.04f, 26.0f),
                    floatArrayOf(638.8f, 108.3f, 318.9f, 265.5f, -13.0f, 1.02f, 44.0f),
                    floatArrayOf(369.1f, 483.8f, 144.4f, 323.6f, -13.0f, 1.05f, 20.0f),
                    floatArrayOf(519.0f, 466.3f, 134.4f, 357.1f, -13.0f, 1.05f, 20.0f),
                    floatArrayOf(693.4f, 434.2f, 198.7f, 372.8f, -13.0f, 1.05f, 14.0f),
                )
            ),
            overlayPath = "${BUILTIN_PREFIX}p5r_burst_frame.png",
            hideSlotBg = true,
            hideSlotVignette = true,
            hideSlotStats = true,
        ),
        LayoutCfg(
            id = "ace_magazine",
            name = "🏆 王牌 C 位杂志",
            shortTag = "高定黑金封面",
            desc = "1 号位占左侧半屏竖幅 MVP 特写 + 2~6 号位 2+3 胶片副画幅，香槟金极细双线高定封面！",
            slots = makeSlots(
                listOf(
                    floatArrayOf(180.0f, 321.0f, 320.0f, 562.0f, 0.0f, 1.02f, 18.0f),
                    floatArrayOf(443.0f, 179.0f, 182.0f, 278.0f, 0.0f, 1.05f, 26.0f),
                    floatArrayOf(635.0f, 179.0f, 182.0f, 278.0f, 0.0f, 1.05f, 28.0f),
                    floatArrayOf(412.0f, 466.0f, 120.0f, 272.0f, 0.0f, 1.04f, 10.0f),
                    floatArrayOf(539.0f, 466.0f, 120.0f, 272.0f, 0.0f, 1.04f, 12.0f),
                    floatArrayOf(666.0f, 466.0f, 120.0f, 272.0f, 0.0f, 1.04f, 10.0f),
                )
            ),
            overlayPath = "${BUILTIN_PREFIX}ace_magazine_frame.png",
            hideSlotBg = true,
            hideSlotVignette = true,
            hideSlotStats = true,
        ),
        LayoutCfg(
            id = "cyber_hud",
            name = "🌌 赛尔舰桥 HUD",
            shortTag = "青金科幻终端",
            desc = "6 格切角战术监测窗（UNIT-01~06）+ 扫描线与星舰标尺，贴合赛尔号本家科幻世界观！",
            slots = makeSlots(
                listOf(
                    floatArrayOf(133.0f, 189.0f, 226.0f, 274.0f, 0.0f, 1.05f, 20.0f),
                    floatArrayOf(371.0f, 177.0f, 226.0f, 274.0f, 0.0f, 1.05f, 24.0f),
                    floatArrayOf(609.0f, 189.0f, 226.0f, 274.0f, 0.0f, 1.05f, 24.0f),
                    floatArrayOf(133.0f, 477.0f, 226.0f, 266.0f, 0.0f, 1.05f, 18.0f),
                    floatArrayOf(371.0f, 465.0f, 226.0f, 266.0f, 0.0f, 1.05f, 20.0f),
                    floatArrayOf(609.0f, 477.0f, 226.0f, 266.0f, 0.0f, 1.05f, 14.0f),
                )
            ),
            overlayPath = "${BUILTIN_PREFIX}cyber_hud_frame.png",
            hideSlotBg = true,
            hideSlotVignette = true,
            hideSlotStats = true,
        ),
        LayoutCfg(
            id = "tarot_polaroid",
            name = "🎴 鎏金塔罗拍立得",
            shortTag = "错落倾角相纸",
            desc = "6 张不同倾角的奶油金边塔罗拍立得相片（I~VI）错落铺陈在星尘暗绒桌面上！",
            slots = makeSlots(
                listOf(
                    floatArrayOf(130.0f, 166.0f, 174.0f, 220.0f, -5.0f, 1.08f, 16.0f),
                    floatArrayOf(364.0f, 156.0f, 176.0f, 224.0f, 2.5f, 1.08f, 22.0f),
                    floatArrayOf(598.0f, 168.0f, 174.0f, 220.0f, -4.0f, 1.08f, 24.0f),
                    floatArrayOf(142.0f, 468.0f, 174.0f, 220.0f, 4.5f, 1.08f, 16.0f),
                    floatArrayOf(376.0f, 478.0f, 176.0f, 224.0f, -2.5f, 1.08f, 18.0f),
                    floatArrayOf(608.0f, 466.0f, 174.0f, 220.0f, 5.0f, 1.08f, 12.0f),
                )
            ),
            overlayPath = "${BUILTIN_PREFIX}tarot_polaroid_frame.png",
            hideSlotBg = true,
            hideSlotVignette = true,
            hideSlotStats = true,
        ),
        LayoutCfg(
            id = "p5r_slash",
            name = "⚔️ 斜切 6 连条",
            shortTag = "无框底板",
            desc = "6 个出战位以 -10.5° 错落斜切，简洁无框风格。",
            slots = makeSlots(
                listOf(
                    floatArrayOf(95.0f, 308.0f, 128.0f, 610.0f, -10.5f, 1.15f, 10.0f),
                    floatArrayOf(218.0f, 332.0f, 128.0f, 610.0f, -10.5f, 1.15f, 10.0f),
                    floatArrayOf(341.0f, 304.0f, 128.0f, 610.0f, -10.5f, 1.15f, 10.0f),
                    floatArrayOf(464.0f, 334.0f, 128.0f, 610.0f, -10.5f, 1.15f, 10.0f),
                    floatArrayOf(587.0f, 308.0f, 128.0f, 610.0f, -10.5f, 1.15f, 10.0f),
                    floatArrayOf(710.0f, 330.0f, 128.0f, 610.0f, -10.5f, 1.15f, 10.0f),
                )
            ),
            hideSlotBg = true,
            hideSlotVignette = true,
            hideSlotStats = false,
        ),
        LayoutCfg(
            id = "comic_2x3",
            name = "🎞️ 漫画 2×3 六宫格",
            shortTag = "无框底板",
            desc = "上 3 下 3 略带倾斜的日漫六宫格排版，隐藏灰框与等级条。",
            slots = makeSlots(
                listOf(
                    floatArrayOf(145.0f, 175.0f, 235.0f, 295.0f, -3.5f, 1.15f, 0.0f),
                    floatArrayOf(395.0f, 170.0f, 235.0f, 295.0f, 2.0f, 1.15f, 0.0f),
                    floatArrayOf(645.0f, 175.0f, 235.0f, 295.0f, -2.0f, 1.15f, 0.0f),
                    floatArrayOf(165.0f, 475.0f, 235.0f, 295.0f, 2.5f, 1.15f, 0.0f),
                    floatArrayOf(415.0f, 480.0f, 235.0f, 295.0f, -2.5f, 1.15f, 0.0f),
                    floatArrayOf(665.0f, 475.0f, 235.0f, 295.0f, 3.0f, 1.15f, 0.0f),
                )
            ),
            hideSlotBg = true,
            hideSlotVignette = true,
            hideSlotStats = true,
        ),
    )

    fun layoutFromJson(obj: JSONObject): LayoutCfg {
        val defaultSlots = ORIG_SLOT_XS.mapIndexed { i, cx ->
            SlotCfg(i, cx, 320f, 121f, 640f)
        }
        val arr = obj.optJSONArray("slots")
        val slots = if (arr != null && arr.length() >= 6) {
            (0 until 6).map { i ->
                val s = arr.optJSONObject(i)
                val d = defaultSlots[i]
                if (s == null) d else SlotCfg(
                    index = i,
                    x = s.optDouble("x", d.x.toDouble()).toFloat().coerceIn(-300f, 1500f),
                    y = s.optDouble("y", d.y.toDouble()).toFloat().coerceIn(-300f, 950f),
                    w = s.optDouble("w", d.w.toDouble()).toFloat().coerceIn(20f, 1200f),
                    h = s.optDouble("h", d.h.toDouble()).toFloat().coerceIn(20f, 900f),
                    rot = s.optDouble("rot", 0.0).toFloat().coerceIn(-180f, 180f),
                    petScale = s.optDouble("pet_scale", 1.0).toFloat().coerceIn(0.2f, 4.0f),
                    petOx = s.optDouble("pet_ox", 0.0).toFloat().coerceIn(-400f, 400f),
                    petOy = s.optDouble("pet_oy", 0.0).toFloat().coerceIn(-400f, 400f),
                    uprightPet = s.optBoolean("upright_pet", true),
                    zOrder = s.optInt("z_order", i),
                    visible = s.optBoolean("visible", true),
                )
            }
        } else {
            defaultSlots
        }
        val fit = obj.optString("overlay_fit", "stretch").lowercase().let {
            if (it in setOf("stretch", "cover", "contain")) it else "stretch"
        }
        return LayoutCfg(
            id = obj.optString("id", "imported"),
            name = obj.optString("name", "导入的战斗结算模板").take(60),
            shortTag = obj.optString("short_tag", "导入模板"),
            desc = obj.optString("desc", ""),
            slots = slots,
            overlayPath = obj.optString("overlay_png_path", ""),
            overlayFit = fit,
            hideSlotBg = obj.optBoolean("hide_slot_bg", false),
            hideSlotVignette = obj.optBoolean("hide_slot_vignette", false),
            hideSlotStats = obj.optBoolean("hide_slot_stats", false),
            hideRightShade = obj.optBoolean("hide_right_shade", false),
        )
    }

    /**
     * Parse a PC-exported `.seerskin_result.zip` (containing `layout.json` + optional `overlay.png`).
     */
    fun parseTemplateZip(zipBytes: ByteArray): ImportedTemplate {
        var layoutJson: JSONObject? = null
        var overlayPng: ByteArray? = null
        ZipInputStream(ByteArrayInputStream(zipBytes)).use { zis ->
            while (true) {
                val ent = zis.nextEntry ?: break
                val nm = ent.name.lowercase().substringAfterLast('/')
                when (nm) {
                    "layout.json" -> layoutJson = JSONObject(String(zis.readBytes(), Charsets.UTF_8))
                    "overlay.png" -> overlayPng = zis.readBytes()
                }
                zis.closeEntry()
            }
        }
        val lj = layoutJson ?: throw IllegalArgumentException("无效的战斗结算模板包：缺少 layout.json")
        return ImportedTemplate(layoutFromJson(lj), overlayPng)
    }

    private fun quatZ(degCw: Float): MutableMap<String, Any?> {
        val rad = Math.toRadians(-degCw.toDouble()) * 0.5
        return linkedMapOf(
            "x" to 0f,
            "y" to 0f,
            "z" to sin(rad).toFloat(),
            "w" to cos(rad).toFloat(),
        )
    }

    private fun vec3(x: Float, y: Float, z: Float): MutableMap<String, Any?> =
        linkedMapOf("x" to x, "y" to y, "z" to z)

    private fun vec2(x: Float, y: Float): MutableMap<String, Any?> =
        linkedMapOf("x" to x, "y" to y)

    private fun buildSpriteVertexData4(w: Float, h: Float, ppu: Float = 100f): ByteArray {
        val hw = w / (2f * ppu)
        val hh = h / (2f * ppu)
        val bb = ByteBuffer.allocate(48 + 32).order(ByteOrder.LITTLE_ENDIAN)
        val pts = arrayOf(
            floatArrayOf(-hw, hh, 0f),
            floatArrayOf(hw, hh, 0f),
            floatArrayOf(-hw, -hh, 0f),
            floatArrayOf(hw, -hh, 0f),
        )
        for (p in pts) {
            bb.putFloat(p[0]); bb.putFloat(p[1]); bb.putFloat(p[2])
        }
        // 32 zero bytes for stream1 UV
        return bb.array()
    }

    @Suppress("UNCHECKED_CAST")
    private fun normRdk(rdk: Any?): String {
        val pair = rdk as? List<Any?> ?: return ""
        if (pair.size < 2) return ""
        val first = pair[0] as? Map<String, Any?> ?: return ""
        val sb = StringBuilder()
        for (i in 0..3) {
            sb.append(((first["data[$i]"] as? Number)?.toLong() ?: 0L)).append(':')
        }
        sb.append((pair[1] as? Number)?.toLong() ?: 0L)
        return sb.toString()
    }

    /**
     * Patch `DefaultPackage/game_ui_battleresultpanel` with custom 6-slot layout + optional transparent overlay RGBA.
     */
    @Suppress("UNCHECKED_CAST")
    fun patchBattleResultBundle(
        origBundleBytes: ByteArray,
        layout: LayoutCfg,
        overlayRgba: StyleBundlePatcher.RgbaImage? = null,
        astcQuality: Float = 10.0f,
    ): ByteArray {
        val bundle = UnityFsBundle.unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val byPid = sf.objects.associateBy { it.pathId }

        fun readTt(obj: UnityFsBundle.SfObject): MutableMap<String, Any?>? {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: return null
            return try {
                UnityTypeTree.readObject(root, sf.objectBytes(obj))
            } catch (_: Throwable) {
                null
            }
        }

        val reps = LinkedHashMap<Long, ByteArray>()
        fun saveTt(obj: UnityFsBundle.SfObject, tt: MutableMap<String, Any?>) {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: return
            reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
        }

        val goMap = HashMap<Long, Pair<UnityFsBundle.SfObject, MutableMap<String, Any?>>>()
        val rtMap = HashMap<Long, Pair<UnityFsBundle.SfObject, MutableMap<String, Any?>>>()
        var pveRootPid = 0L

        for (obj in sf.objects) {
            when (obj.classId) {
                CLASS_GAME_OBJECT -> readTt(obj)?.let { goMap[obj.pathId] = obj to it }
                CLASS_RECT_TRANSFORM -> readTt(obj)?.let { rtMap[obj.pathId] = obj to it }
                CLASS_ASSET_BUNDLE -> readTt(obj)?.let { ab ->
                    val cont = ab["m_Container"] as? List<Any?> ?: emptyList()
                    for (entry in cont) {
                        val pair = entry as? List<Any?> ?: continue
                        val k = (pair.getOrNull(0) as? String).orEmpty()
                        if (k.lowercase().contains("battleresultpve.prefab")) {
                            val v = pair.getOrNull(1) as? Map<String, Any?>
                            val a = v?.get("asset") as? Map<String, Any?>
                            pveRootPid = (a?.get("m_PathID") as? Number)?.toLong() ?: 0L
                        }
                    }
                }
            }
        }
        require(pveRootPid != 0L && goMap.containsKey(pveRootPid)) {
            "未能定位 BattleResultPVE.prefab 根节点"
        }

        fun findRt(goPid: Long): Pair<UnityFsBundle.SfObject, MutableMap<String, Any?>> {
            val comps = goMap[goPid]?.second?.get("m_Component") as? List<Any?> ?: emptyList()
            for (c in comps) {
                val cm = c as? Map<String, Any?> ?: continue
                val ptr = cm["component"] as? Map<String, Any?> ?: continue
                val cp = (ptr["m_PathID"] as? Number)?.toLong() ?: continue
                rtMap[cp]?.let { return it }
            }
            throw IllegalStateException("节点 $goPid 缺少 RectTransform")
        }

        fun findChildByName(parentRt: MutableMap<String, Any?>, name: String): Long? {
            val chs = parentRt["m_Children"] as? List<Any?> ?: return null
            for (ch in chs) {
                val cp = ((ch as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: continue
                val crt = rtMap[cp]?.second ?: continue
                val cg = ((crt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: continue
                if (goMap[cg]?.second?.get("m_Name") == name) return cg
            }
            return null
        }

        fun findImageMb(goPid: Long): Pair<UnityFsBundle.SfObject, MutableMap<String, Any?>>? {
            val comps = goMap[goPid]?.second?.get("m_Component") as? List<Any?> ?: return null
            for (c in comps) {
                val cp = (((c as? Map<String, Any?>)?.get("component") as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: continue
                val co = byPid[cp] ?: continue
                if (co.classId == CLASS_MONO_BEHAVIOUR) {
                    val tr = readTt(co) ?: continue
                    if (tr.containsKey("m_Sprite") && tr.containsKey("m_Color")) return co to tr
                }
            }
            return null
        }

        fun hideSubtreePermanently(rootRtObj: UnityFsBundle.SfObject, rootRt: MutableMap<String, Any?>) {
            (rootRt["m_AnchoredPosition"] as? MutableMap<String, Any?>)?.set("y", -9999f)
            rootRt["m_LocalScale"] = vec3(0f, 0f, 0f)
            saveTt(rootRtObj, rootRt)

            val stack = ArrayDeque<Any?>()
            (rootRt["m_Children"] as? List<Any?>)?.forEach { stack.addLast(it) }
            while (stack.isNotEmpty()) {
                val ref = stack.removeLast() as? Map<String, Any?> ?: continue
                val cp = (ref["m_PathID"] as? Number)?.toLong() ?: continue
                val pair = rtMap[cp] ?: continue
                val (cRtObj, cRt) = pair
                cRt["m_LocalScale"] = vec3(0f, 0f, 0f)
                saveTt(cRtObj, cRt)
                val cGo = ((cRt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: continue
                val comps = goMap[cGo]?.second?.get("m_Component") as? List<Any?> ?: emptyList()
                for (compRef in comps) {
                    val compPid = (((compRef as? Map<String, Any?>)?.get("component") as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: continue
                    val co = byPid[compPid] ?: continue
                    if (co.classId == CLASS_MONO_BEHAVIOUR) {
                        val tr = readTt(co) ?: continue
                        val col = tr["m_Color"] as? MutableMap<String, Any?>
                        if (col != null) {
                            col["a"] = 0f
                            saveTt(co, tr)
                        }
                    } else if (co.classId == CLASS_CANVAS_GROUP) {
                        val tr = readTt(co) ?: continue
                        if (tr.containsKey("m_Alpha")) {
                            tr["m_Alpha"] = 0f
                            saveTt(co, tr)
                        }
                    }
                }
                (cRt["m_Children"] as? List<Any?>)?.forEach { stack.addLast(it) }
            }
        }

        val (_, rootRt) = findRt(pveRootPid)
        val grpPetGo = findChildByName(rootRt, "grpPet")
            ?: throw IllegalStateException("未找到 grpPet 节点")
        val grpRightGo = findChildByName(rootRt, "grpRight")
            ?: throw IllegalStateException("未找到 grpRight 节点")

        val (grpPetRtObj, grpPetRt) = findRt(grpPetGo)
        val (_, grpRightRt) = findRt(grpRightGo)

        // Disable grpPet HorizontalLayoutGroup
        val grpPetComps = goMap[grpPetGo]?.second?.get("m_Component") as? List<Any?> ?: emptyList()
        for (c in grpPetComps) {
            val cp = (((c as? Map<String, Any?>)?.get("component") as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: continue
            val co = byPid[cp] ?: continue
            if (co.classId == CLASS_MONO_BEHAVIOUR) {
                val tr = readTt(co) ?: continue
                if (tr.containsKey("m_Spacing") && tr.containsKey("m_ChildAlignment")) {
                    tr["m_Enabled"] = 0
                    saveTt(co, tr)
                }
            }
        }

        // Map ~petItem .. ~petItem_5
        val slotGoByIdx = HashMap<Int, Long>()
        val slotRtRefByIdx = HashMap<Int, Any?>()
        val otherPetChildren = ArrayList<Any?>()
        val petChildren = grpPetRt["m_Children"] as? List<Any?> ?: emptyList()
        for (ch in petChildren) {
            val cp = ((ch as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong()
            val crt = cp?.let { rtMap[it]?.second }
            if (crt == null) {
                otherPetChildren.add(ch)
                continue
            }
            val cg = ((crt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
            val nm = (goMap[cg]?.second?.get("m_Name") as? String).orEmpty()
            val idx = ORIG_SLOT_NAMES.indexOf(nm)
            if (idx >= 0) {
                slotGoByIdx[idx] = cg
                slotRtRefByIdx[idx] = ch
            } else {
                otherPetChildren.add(ch)
            }
        }
        require(slotGoByIdx.size == 6) { "预期 6 个精灵槽位，实际找到 ${slotGoByIdx.size} 个" }

        // 2. Patch all 6 slots
        val slotTargetX = HashMap<Int, Float>()
        for (s in layout.slots) {
            val idx = s.index
            val sGo = slotGoByIdx[idx] ?: continue
            val (sRtObj, sRt) = findRt(sGo)
            slotTargetX[idx] = s.x

            (sRt["m_AnchoredPosition"] as? MutableMap<String, Any?>)?.apply {
                put("x", s.x); put("y", -s.y)
            }
            (sRt["m_SizeDelta"] as? MutableMap<String, Any?>)?.apply {
                put("x", s.w); put("y", s.h)
            }
            sRt["m_LocalRotation"] = quatZ(s.rot)
            sRt["m_LocalScale"] = if (s.visible) vec3(1f, 1f, 1f) else vec3(0f, 0f, 0f)
            saveTt(sRtObj, sRt)

            val sChildren = sRt["m_Children"] as? List<Any?> ?: emptyList()
            for (chRef in sChildren) {
                val cp = ((chRef as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: continue
                val (chRtObj, chRt) = rtMap[cp] ?: continue
                val cg = ((chRt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: continue
                val cnm = (goMap[cg]?.second?.get("m_Name") as? String).orEmpty()

                when (cnm) {
                    "imgNull", "imgNotNull" -> {
                        (chRt["m_SizeDelta"] as? MutableMap<String, Any?>)?.apply {
                            put("x", s.w); put("y", s.h)
                        }
                        saveTt(chRtObj, chRt)
                        if (layout.hideSlotBg) {
                            findImageMb(cg)?.let { (co, tr) ->
                                (tr["m_Color"] as? MutableMap<String, Any?>)?.set("a", 0f)
                                saveTt(co, tr)
                            }
                        }
                    }
                    "img" -> {
                        (chRt["m_SizeDelta"] as? MutableMap<String, Any?>)?.set("x", s.w)
                        saveTt(chRtObj, chRt)
                        if (layout.hideSlotVignette) {
                            findImageMb(cg)?.let { (co, tr) ->
                                (tr["m_Color"] as? MutableMap<String, Any?>)?.set("a", 0f)
                                saveTt(co, tr)
                            }
                        }
                    }
                    "grpNotNull" -> {
                        if (layout.hideSlotStats) {
                            hideSubtreePermanently(chRtObj, chRt)
                        } else {
                            (chRt["m_AnchoredPosition"] as? MutableMap<String, Any?>)?.set("y", -s.h * 0.5f + 58f)
                            (chRt["m_SizeDelta"] as? MutableMap<String, Any?>)?.set("x", s.w)
                            saveTt(chRtObj, chRt)
                        }
                    }
                    "viewport" -> {
                        val petContGo = findChildByName(chRt, "grpPetContainer")
                        if (petContGo != null) {
                            val (pcRtObj, pcRt) = findRt(petContGo)
                            pcRt["m_Pivot"] = vec2(0.5f, 0.5f)
                            (pcRt["m_AnchoredPosition"] as? MutableMap<String, Any?>)?.apply {
                                put("x", s.petOx); put("y", -s.petOy)
                            }
                            pcRt["m_LocalScale"] = vec3(s.petScale, s.petScale, 1f)
                            pcRt["m_LocalRotation"] = if (s.uprightPet && abs(s.rot) > 1e-3f) {
                                quatZ(-s.rot)
                            } else {
                                linkedMapOf("x" to 0f, "y" to 0f, "z" to 0f, "w" to 1f)
                            }
                            saveTt(pcRtObj, pcRt)
                        }
                    }
                }
            }
        }

        // Reorder grpPet.m_Children by zOrder
        val ordered = layout.slots.sortedWith(compareBy({ it.zOrder }, { it.index }))
        val newChildren = ArrayList<Any?>()
        for (s in ordered) slotRtRefByIdx[s.index]?.let { newChildren.add(it) }
        newChildren.addAll(otherPetChildren)
        grpPetRt["m_Children"] = newChildren
        saveTt(grpPetRtObj, grpPetRt)

        // 3. Shift BattleResultPVE_Openwin.anim slide-in X curves
        for (obj in sf.objects) {
            if (obj.classId != CLASS_ANIMATION_CLIP) continue
            val tr = readTt(obj) ?: continue
            if (tr["m_Name"] != "BattleResultPVE_Openwin") continue
            val fcs = tr["m_FloatCurves"] as? List<Any?> ?: break
            var mod = false
            for (fcAny in fcs) {
                val fc = fcAny as? MutableMap<String, Any?> ?: continue
                val path = (fc["path"] as? String).orEmpty()
                val attr = (fc["attribute"] as? String).orEmpty()
                if (attr == "m_AnchoredPosition.x" && path.startsWith("grpPet/")) {
                    val tail = path.removePrefix("grpPet/")
                    val idx = ORIG_SLOT_NAMES.indexOf(tail)
                    val targetX = slotTargetX[idx]
                    if (idx >= 0 && targetX != null) {
                        val curve = fc["curve"] as? MutableMap<String, Any?>
                        val keys = curve?.get("m_Curve") as? List<Any?>
                        if (!keys.isNullOrEmpty()) {
                            val lastKey = keys.last() as? MutableMap<String, Any?>
                            val origEnd = (lastKey?.get("value") as? Number)?.toFloat() ?: continue
                            val delta = targetX - origEnd
                            for (kAny in keys) {
                                val km = kAny as? MutableMap<String, Any?> ?: continue
                                val cur = (km["value"] as? Number)?.toFloat() ?: continue
                                km["value"] = cur + delta
                            }
                            mod = true
                        }
                    }
                }
            }
            if (mod) saveTt(obj, tr)
            break
        }

        // 4. Optional full-screen transparent foreground PNG -> expand sactx-0 & redirect pass_di
        val rightImgGo = findChildByName(grpRightRt, "img")
        var resNode = bundle.findNodeBySuffix(".resS")
        var resOutBytes: ByteArray? = null

        if (rightImgGo != null) {
            val (rImgRtObj, rImgRt) = findRt(rightImgGo)
            val rImgMb = findImageMb(rightImgGo)

            if (overlayRgba != null) {
                var passDiObj: UnityFsBundle.SfObject? = null
                var passDiTr: MutableMap<String, Any?>? = null
                var atlasObj: UnityFsBundle.SfObject? = null
                var atlasTr: MutableMap<String, Any?>? = null
                val allTex = UnityFsBundle.listTexture2Ds(sf)
                val sactx0Tex = allTex.firstOrNull { it.name.contains("sactx-0-", ignoreCase = true) }

                for (obj in sf.objects) {
                    when (obj.classId) {
                        CLASS_SPRITE -> {
                            val tr = readTt(obj) ?: continue
                            if (tr["m_Name"] == "pass_di") {
                                passDiObj = obj; passDiTr = tr
                            }
                        }
                        CLASS_SPRITE_ATLAS -> {
                            val tr = readTt(obj) ?: continue
                            atlasObj = obj; atlasTr = tr
                        }
                    }
                }
                require(passDiObj != null && passDiTr != null && atlasObj != null && atlasTr != null && sactx0Tex != null) {
                    "未能定位结算图集 sactx-0 / pass_di / SpriteAtlas"
                }

                // Decode original sactx-0 (top-down RGBA) and expand to 2048x4096
                val origRgba = UnityFsBundle.decodeTexture2DToRgba(bundle, sactx0Tex)
                var ow = sactx0Tex.width
                var oh = sactx0Tex.height
                val baseRgba = if (oh >= OVERLAY_Y_UNITY + OVERLAY_H) {
                    val crop = ByteArray(ow * OVERLAY_Y_UNITY * 4)
                    val srcStartRow = oh - OVERLAY_Y_UNITY
                    System.arraycopy(origRgba, srcStartRow * ow * 4, crop, 0, crop.size)
                    oh = OVERLAY_Y_UNITY
                    crop
                } else {
                    origRgba
                }
                val newW = max(ow, 2048)
                val newH = max(oh + OVERLAY_H + 64, 4096)
                val expanded = ByteArray(newW * newH * 4)
                // Copy original bottom region at PIL y = [newH - oh .. newH)
                val baseTop = newH - oh
                for (y in 0 until oh) {
                    System.arraycopy(baseRgba, y * ow * 4, expanded, (baseTop + y) * newW * 4, ow * 4)
                }
                // Fit overlay PNG to 1920x1080 and paste at Unity y=[2048..3128] -> PIL top = newH - (2048 + 1080)
                val fittedOv = StyleBundlePatcher.resizeRgba(overlayRgba, OVERLAY_W, OVERLAY_H, layout.overlayFit)
                val ovTop = newH - (OVERLAY_Y_UNITY + OVERLAY_H)
                for (y in 0 until OVERLAY_H) {
                    System.arraycopy(fittedOv.rgba, y * OVERLAY_W * 4, expanded, (ovTop + y) * newW * 4, OVERLAY_W * 4)
                }

                // Encode expanded 2048x4096 texture (preserve ASTC on Android for low RAM, or RGBA32 fallback on JVM)
                val targetFmt = if (sactx0Tex.textureFormat in 48..59 || sactx0Tex.textureFormat == 4) {
                    sactx0Tex.textureFormat
                } else {
                    4
                }
                val encoded = UnityFsBundle.encodeRgbaToTexFn(expanded, newW, newH, targetFmt, astcQuality)

                // Append to .resS
                val resBuf = ByteArrayOutputStream((resNode?.data?.size ?: 0) + encoded.size + 64)
                if (resNode != null) resBuf.write(resNode.data)
                val pad = (-resBuf.size()) and 15
                if (pad > 0) resBuf.write(ByteArray(pad))
                val newOff = resBuf.size().toLong()
                resBuf.write(encoded)
                resOutBytes = resBuf.toByteArray()
                val resFileName = resNode?.name ?: "${mainNode.name}.resS"
                val resArchivePath = "archive:/${mainNode.name}/$resFileName"

                val texTt = readTt(sactx0Tex.obj)
                    ?: throw IllegalStateException("读取 sactx-0 TypeTree 失败")
                texTt["m_Width"] = newW
                texTt["m_Height"] = newH
                texTt["m_CompleteImageSize"] = encoded.size
                texTt["m_TextureFormat"] = targetFmt
                texTt["m_MipCount"] = 1
                texTt["image data"] = ByteArray(0)
                val sd = (texTt["m_StreamData"] as? MutableMap<String, Any?>) ?: LinkedHashMap<String, Any?>().also {
                    texTt["m_StreamData"] = it
                }
                sd["offset"] = newOff
                sd["size"] = encoded.size
                sd["path"] = resArchivePath
                saveTt(sactx0Tex.obj, texTt)

                // Update SpriteAtlas m_RenderDataMap entry for pass_di
                val pdRdk = normRdk(passDiTr["m_RenderDataKey"])
                val rdm = atlasTr["m_RenderDataMap"] as? List<Any?> ?: emptyList()
                var updatedAtlas = false
                for (ent in rdm) {
                    val pair = ent as? List<Any?> ?: continue
                    if (normRdk(pair.getOrNull(0)) == pdRdk) {
                        val v = pair.getOrNull(1) as? MutableMap<String, Any?> ?: continue
                        v["texture"] = linkedMapOf("m_FileID" to 0, "m_PathID" to sactx0Tex.obj.pathId)
                        v["textureRect"] = linkedMapOf(
                            "x" to 0f,
                            "y" to OVERLAY_Y_UNITY.toFloat(),
                            "width" to OVERLAY_W.toFloat(),
                            "height" to OVERLAY_H.toFloat(),
                        )
                        v["textureRectOffset"] = vec2(0f, 0f)
                        v["atlasRectOffset"] = vec2(0f, OVERLAY_Y_UNITY.toFloat())
                        v["uvTransform"] = linkedMapOf(
                            "x" to 100f,
                            "y" to OVERLAY_W * 0.5f,
                            "z" to 100f,
                            "w" to OVERLAY_Y_UNITY + OVERLAY_H * 0.5f,
                        )
                        v["settingsRaw"] = 67
                        updatedAtlas = true
                        break
                    }
                }
                require(updatedAtlas) { "未能在 SpriteAtlas 中找到 pass_di 映射条目" }
                saveTt(atlasObj, atlasTr)

                // Update pass_di Sprite metadata & 4-vertex mesh
                passDiTr["m_Rect"] = linkedMapOf(
                    "x" to 0f, "y" to 0f, "width" to OVERLAY_W.toFloat(), "height" to OVERLAY_H.toFloat()
                )
                passDiTr["m_Border"] = linkedMapOf("x" to 0f, "y" to 0f, "z" to 0f, "w" to 0f)
                val rd = passDiTr["m_RD"] as? MutableMap<String, Any?>
                if (rd != null) {
                    rd["textureRect"] = linkedMapOf(
                        "x" to 0f, "y" to 0f, "width" to OVERLAY_W.toFloat(), "height" to OVERLAY_H.toFloat()
                    )
                    rd["uvTransform"] = linkedMapOf(
                        "x" to 100f, "y" to OVERLAY_W * 0.5f, "z" to 100f, "w" to OVERLAY_H * 0.5f
                    )
                    val vd = rd["m_VertexData"] as? MutableMap<String, Any?>
                    if (vd != null) {
                        vd["m_DataSize"] = buildSpriteVertexData4(OVERLAY_W.toFloat(), OVERLAY_H.toFloat(), 100f)
                    }
                }
                saveTt(passDiObj, passDiTr)

                // Stretch grpRight/img across entire full-screen canvas
                rImgRt["m_AnchorMin"] = vec2(0f, 0f)
                rImgRt["m_AnchorMax"] = vec2(1f, 1f)
                rImgRt["m_Pivot"] = vec2(0.5f, 0.5f)
                rImgRt["m_AnchoredPosition"] = vec2(-GRPRIGHT_POS_X, 0f)
                rImgRt["m_SizeDelta"] = vec2(-GRPRIGHT_SD_X, 0f)
                saveTt(rImgRtObj, rImgRt)

                if (rImgMb != null) {
                    val (co, tr) = rImgMb
                    tr["m_Type"] = 0
                    tr["m_PreserveAspect"] = 0
                    tr["m_Color"] = linkedMapOf("r" to 1f, "g" to 1f, "b" to 1f, "a" to 1f)
                    tr["m_RaycastTarget"] = 0
                    saveTt(co, tr)
                }
            } else if (layout.hideRightShade && rImgMb != null) {
                val (co, tr) = rImgMb
                (tr["m_Color"] as? MutableMap<String, Any?>)?.set("a", 0f)
                saveTt(co, tr)
            }
        }

        if (resOutBytes != null) {
            if (resNode != null) {
                resNode.data = resOutBytes
            } else {
                bundle.nodes.add(UnityFsBundle.DirNode("${mainNode.name}.resS", 0, resOutBytes))
            }
        }
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, reps)
        return UnityFsBundle.pack(bundle)
    }
}
