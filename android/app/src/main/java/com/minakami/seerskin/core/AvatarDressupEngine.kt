package com.minakami.seerskin.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap

/**
 * Android v2.0.0 Seer Avatar Dress-Up, Fly Mounts, Follow Pets & NoNo Studio Engine.
 *
 * Mirrors PC `avatar_dressup_studio.py` with full Android ASTC/RGBA32 support:
 *  1. Suits (`ConfigPackage/suit.bytes` 482 suits incl. 2026-12-31 root-prefixed layout)
 *     + DragonBones surgical part-aligned swapping (`cloth/swf/<id>/skeleton_Data.asset`)
 *  2. Fly Mounts (`DefaultPackage/art_ui_flypetani_<id>` 36 mounts):
 *     - Full 1:1 skeleton/atlas swap & custom PNG texture replacement (preserving ASTC_5x5/RGBA32)
 *  3. Map Follow Pets (`FollowPackage/ffollows_<pid>` 5,841 pets):
 *     - Bundle clone + `AssetBundle.m_Container` retargeting + deterministic `CAB-<32hex>` rename
 *  4. NoNo Appearance (`game_spine_mainpanel`, scene NoNo, `nonopet_*`, `art_ui_nono_chip` 93 items):
 *     - Preview extraction, 1:1 texture swap & custom PNG replacement (coexisting with lobby BG edits)
 *  5. Isolated state persistence (`filesDir/avatar_dressup_state.json`) & pristine backups
 *     (`userdata/backup/original_bundles/<pkg>/...`) for 100% byte-exact single/full restore.
 */
class AvatarDressupEngine(
    private val context: Context,
    private val skinEngine: AndroidSkinEngine,
) {
    companion object {
        const val DEF_PKG = "DefaultPackage"
        const val CFG_PKG = "ConfigPackage"
        const val FOLLOW_PKG = "FollowPackage"

        const val MAINPANEL_SPINE_BUNDLE = "game_spine_mainpanel"
        const val NONO_CHIP_BUNDLE = "art_ui_nono_chip"
        const val FLY_ICON_BUNDLE = "art_ui_flypet"

        private const val CLASS_TEXTURE2D = 28
        private const val CLASS_TEXT_ASSET = 49
        private const val CLASS_AUDIO_CLIP = 83
        private const val CLASS_MONO_BEHAVIOUR = 114
        private const val CLASS_ASSET_BUNDLE = 142
        private const val CLASS_SPRITE = 213

        val PART_LABELS: Map<String, String> = mapOf(
            "head" to "头部",
            "eye" to "眼部/面饰",
            "hand" to "手部/武器",
            "waist" to "腰部/上装",
            "foot" to "脚部/底座",
            "back" to "背部/翅膀",
            "bg" to "背景/特效",
            "mount" to "飞行坐骑",
            "other" to "其他",
        )

        val PART_SORT_ORDER: Map<String, Int> = mapOf(
            "head" to 0,
            "eye" to 1,
            "hand" to 2,
            "waist" to 3,
            "foot" to 4,
            "back" to 5,
            "bg" to 6,
            "mount" to 7,
            "other" to 99,
        )

        private data class NonoSceneSlot(
            val targetKey: String,
            val bundleName: String,
            val texName: String,
            val label: String,
        )

        private val NONO_SCENE_SLOTS: List<NonoSceneSlot> = listOf(
            NonoSceneSlot("scene_normal_nono", "art_ui_nono_scene_normal_nono", "texture", "普通 NoNo（地图跟随）"),
            NonoSceneSlot("scene_annual_extremenono", "art_ui_nono_scene_annual_extremenono", "texture", "年费至尊 NoNo（地图跟随）"),
            NonoSceneSlot("scene_super_1", "art_ui_nono_scene_super_supernono_1", "texture", "超能 NoNo · 1 级（地图跟随）"),
            NonoSceneSlot("scene_super_2", "art_ui_nono_scene_super_supernono_2", "texture", "超能 NoNo · 2 级（地图跟随）"),
            NonoSceneSlot("scene_super_3", "art_ui_nono_scene_super_supernono_3", "texture", "超能 NoNo · 3 级（地图跟随）"),
            NonoSceneSlot("scene_super_4", "art_ui_nono_scene_super_supernono_4", "texture", "超能 NoNo · 4 级（地图跟随）"),
            NonoSceneSlot("scene_super_5", "art_ui_nono_scene_super_supernono_5", "texture", "超能 NoNo · 5 级（地图跟随）"),
            NonoSceneSlot("scene_fly_1", "art_ui_nono_scene_nonofly_nonofly_1", "texture", "NoNo 飞行模式 · 1 型"),
            NonoSceneSlot("scene_fly_2", "art_ui_nono_scene_nonofly_nonofly_2", "texture", "NoNo 飞行模式 · 2 型"),
            NonoSceneSlot("scene_fly_3", "art_ui_nono_scene_nonofly_nonofly_3", "texture", "NoNo 飞行模式 · 3 型"),
            NonoSceneSlot("scene_fly_4", "art_ui_nono_scene_nonofly_nonofly_4", "texture", "NoNo 飞行模式 · 4 型"),
        )

        private val RE_SWF = Regex("item/cloth/swf/([^/]+)/skeleton_data\\.asset$", RegexOption.IGNORE_CASE)
        private val RE_CLOTH_ICON = Regex("item/cloth/icon/([^/]+)\\.png$", RegexOption.IGNORE_CASE)
        private val RE_SUIT_ICON = Regex("item/cloth/suiticon/([^/]+)\\.png$", RegexOption.IGNORE_CASE)
        private val RE_FLY_ANI = Regex("flypetani/([^/]+)/skeleton_data\\.asset$", RegexOption.IGNORE_CASE)
        private val RE_FLY_BUNDLE = Regex("^art_ui_flypetani_(.+)$", RegexOption.IGNORE_CASE)
        private val RE_FLY_ICON = Regex("assets/flypet/([^/]+)\\.png$", RegexOption.IGNORE_CASE)
        private val RE_NONOPET = Regex("^game_spinedata_nono_nonopet_(\\d+)$", RegexOption.IGNORE_CASE)
        private val RE_FOLLOW_BUNDLE = Regex("^ffollows_(\\d+)$", RegexOption.IGNORE_CASE)

        // ------------------------------------------------------------------
        // Pure-Kotlin ConfigPackage Binary Parsers (`suit.bytes`, `CatItems1/13`)
        // ------------------------------------------------------------------
        data class ParsedSuit(
            val suitId: Int,
            val name: String,
            val desc: String,
            val clothIds: List<Int>,
        )

        data class ParsedClothMeta(
            val clothId: Int,
            val name: String,
            val part: String,
        )

        /**
         * Locate the start of `(has_items=1, cnt:u32, first_suit...)` in `ConfigPackage/suit.bytes`.
         * Supports classic layout (offset 1), 2026-12-31 root-prefixed UTF-8 string layout (offset 3 + rlen),
         * and generic scan within the first 2048 bytes.
         */
        fun locateSuitListOffset(raw: ByteArray): Int {
            val n = raw.size
            if (n < 12 || (raw[0].toInt() and 0xFF) != 1) return -1
            val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)

            fun looksValid(pos: Int): Boolean {
                if (pos < 1 || pos + 5 > n || (raw[pos].toInt() and 0xFF) != 1) return false
                val cnt = bb.getInt(pos + 1).toLong() and 0xFFFFFFFFL
                if (cnt !in 50L..10000L) return false
                var p = pos + 5
                if (p >= n) return false
                val hasC = raw[p].toInt() and 0xFF
                if (hasC != 0 && hasC != 1) return false
                p += 1
                if (hasC == 1) {
                    if (p + 4 > n) return false
                    val clen = bb.getInt(p).toLong() and 0xFFFFFFFFL
                    if (clen !in 1L..30L || p + 4L + clen * 4L > n) return false
                    p += 4 + clen.toInt() * 4
                }
                if (p + 6 > n) return false
                val sid = bb.getInt(p).toLong() and 0xFFFFFFFFL
                val nlen = bb.getShort(p + 4).toInt() and 0xFFFF
                return sid in 1L..10000L && nlen in 1..120 && p + 6 + nlen <= n
            }

            // Fast path 1: classic layout (offset 1)
            if (looksValid(1)) return 1

            // Fast path 2: root u16-prefixed string immediately after raw[0] (2026-12-31+)
            if (n > 8) {
                val rlen = bb.getShort(1).toInt() and 0xFFFF
                val cand = 3 + rlen
                if (looksValid(cand)) return cand
            }

            // Generic scan within first 2048 bytes
            val limit = minOf(n - 10, 2048)
            for (off in 1 until limit) {
                if ((raw[off].toInt() and 0xFF) == 1 && looksValid(off)) return off
            }
            return -1
        }

        fun parseSuitBytes(raw: ByteArray): List<ParsedSuit> {
            val start = locateSuitListOffset(raw)
            if (start < 0) return emptyList()
            val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
            val cnt = bb.getInt(start + 1)
            var pos = start + 5
            val n = raw.size
            val out = ArrayList<ParsedSuit>(cnt.coerceIn(0, 2048))

            for (i in 0 until cnt) {
                if (pos >= n) break
                val hasCloths = raw[pos].toInt() and 0xFF
                pos += 1
                val cloths = ArrayList<Int>()
                if (hasCloths != 0) {
                    if (pos + 4 > n) break
                    val clen = bb.getInt(pos)
                    pos += 4
                    if (clen !in 0..1000 || pos + clen * 4 > n) break
                    for (k in 0 until clen) {
                        cloths.add(bb.getInt(pos))
                        pos += 4
                    }
                }
                if (pos + 6 > n) break
                val suitId = bb.getInt(pos); pos += 4
                val nlen = bb.getShort(pos).toInt() and 0xFFFF; pos += 2
                if (pos + nlen > n) break
                val name = String(raw, pos, nlen, Charsets.UTF_8).trim()
                pos += nlen
                if (pos + 2 > n) break
                val dlen = bb.getShort(pos).toInt() and 0xFFFF; pos += 2
                if (pos + dlen > n) break
                val desc = String(raw, pos, dlen, Charsets.UTF_8).trim()
                pos += dlen
                if (pos + 8 > n) break
                pos += 8 // u1, u2
                out.add(ParsedSuit(suitId = suitId, name = name, desc = desc, clothIds = cloths))
            }
            return out
        }

        private fun parseCatItemsExact(
            raw: ByteArray,
            preU32Count: Int,
            postU32Count: Int,
        ): List<ParsedClothMeta>? {
            if (raw.size < 5 || (raw[0].toInt() and 0xFF) != 1) return null
            val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
            val cnt = bb.getInt(1)
            if (cnt < 0 || cnt > 200_000) return null
            var pos = 5
            val n = raw.size
            val preBytes = preU32Count * 4
            val postBytes = postU32Count * 4
            val out = ArrayList<ParsedClothMeta>(cnt.coerceAtMost(8192))

            for (i in 0 until cnt) {
                if (pos + preBytes + 2 > n) return null
                val itemId = bb.getInt(pos + 8) // index 2 of pre u32s
                pos += preBytes
                val nlen = bb.getShort(pos).toInt() and 0xFFFF
                pos += 2
                if (nlen > 256 || pos + nlen + postBytes + 2 > n) return null
                val name = String(raw, pos, nlen, Charsets.UTF_8).trim()
                pos += nlen + postBytes
                val plen = bb.getShort(pos).toInt() and 0xFFFF
                pos += 2
                if (plen > 32 || pos + plen + 4 > n) return null
                val part = String(raw, pos, plen, Charsets.UTF_8).trim().lowercase()
                pos += plen + 4
                out.add(ParsedClothMeta(clothId = itemId, name = name, part = part))
            }
            return if (pos == n) out else null
        }

        private fun parseCatItemsFallback(raw: ByteArray): List<ParsedClothMeta> {
            val partBytesList = listOf("foot", "waist", "head", "hand", "eye", "back", "mount", "bg")
                .map { s ->
                    val b = s.toByteArray(Charsets.US_ASCII)
                    ByteArray(2 + b.size).also { arr ->
                        arr[0] = (b.size and 0xFF).toByte()
                        arr[1] = ((b.size ushr 8) and 0xFF).toByte()
                        System.arraycopy(b, 0, arr, 2, b.size)
                    } to s
                }
            val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
            val out = ArrayList<ParsedClothMeta>()
            val seen = HashSet<Int>()
            val n = raw.size
            var idx = 5
            while (idx < n - 4) {
                var matchedPart: String? = null
                for ((pat, label) in partBytesList) {
                    if (idx + pat.size <= n) {
                        var ok = true
                        for (j in pat.indices) {
                            if (raw[idx + j] != pat[j]) {
                                ok = false
                                break
                            }
                        }
                        if (ok) {
                            matchedPart = label
                            break
                        }
                    }
                }
                if (matchedPart != null) {
                    val partOff = idx
                    val winStart = maxOf(5, partOff - 120)
                    var best: Pair<Int, String>? = null
                    outer@ for (back in intArrayOf(28, 40, 32, 36, 44, 24)) {
                        val nameEnd = partOff - back
                        if (nameEnd <= winStart) continue
                        for (nlen in 3..63) {
                            val nStart = nameEnd - nlen
                            if (nStart - 2 < winStart) break
                            val storedLen = bb.getShort(nStart - 2).toInt() and 0xFFFF
                            if (storedLen == nlen) {
                                val cand = String(raw, nStart, nlen, Charsets.UTF_8).trim()
                                if (cand.isEmpty() || cand.contains('\uFFFD')) continue
                                for (idBack in intArrayOf(8, 12, 4, 16)) {
                                    val idOff = nStart - 2 - idBack
                                    if (idOff >= 5) {
                                        val cid = bb.getInt(idOff)
                                        if (cid in 100_000..9_999_999) {
                                            best = cid to cand
                                            break@outer
                                        }
                                    }
                                }
                            }
                        }
                    }
                    if (best != null && seen.add(best.first)) {
                        out.add(ParsedClothMeta(best.first, best.second, matchedPart))
                    }
                    idx += 4
                } else {
                    idx++
                }
            }
            return out
        }

        fun parseItemsCatTable(raw: ByteArray, catNum: Int): List<ParsedClothMeta> {
            val primary = when (catNum) {
                1 -> parseCatItemsExact(raw, 5, 10)
                13 -> parseCatItemsExact(raw, 4, 7)
                else -> null
            }
            if (primary != null) return primary
            parseCatItemsExact(raw, 5, 10)?.let { return it }
            parseCatItemsExact(raw, 4, 7)?.let { return it }
            return parseCatItemsFallback(raw)
        }
    }

    // ------------------------------------------------------------------
    // Public Data Models
    // ------------------------------------------------------------------
    data class SuitPartInfo(
        val clothId: Int,
        val name: String,
        val part: String,
        val partLabel: String,
        val hasSwf: Boolean,
        val swfCached: Boolean,
        val bundleName: String,
        val modified: Boolean,
        val modDesc: String,
    )

    data class SuitItem(
        val suitId: Int,
        val name: String,
        val desc: String,
        val clothIds: List<Int>,
        val parts: List<SuitPartInfo>,
        val hasIcon: Boolean,
        val iconCached: Boolean,
        val cached: Boolean,
        val anyCached: Boolean,
        val swfPartsCount: Int,
        val cachedPartsCount: Int,
        val modified: Boolean,
        val modifiedPartsCount: Int,
    )

    data class FlyMountItem(
        val id: String,
        val name: String,
        val bundleName: String,
        val assetPath: String,
        val fsize: Long,
        val cached: Boolean,
        val hasIcon: Boolean,
        val iconCached: Boolean,
        val modified: Boolean,
        val modDesc: String,
        val entryId: String,
    )

    data class FollowPetItem(
        val pid: String,
        val name: String,
        val bundleName: String,
        val fsize: Long,
        val cached: Boolean,
        val modified: Boolean,
        val modDesc: String,
        val entryId: String,
    )

    data class NonoTargetItem(
        val targetKey: String,
        val category: String,
        val categoryLabel: String,
        val name: String,
        val desc: String,
        val bundleName: String,
        val texName: String,
        val cached: Boolean,
        val modified: Boolean,
        val modDesc: String,
        val entryId: String,
    )

    data class DressupActiveEntry(
        val id: String,
        val kind: String, // cloth_swap | cloth_tex | fly_swap | fly_tex | follow_swap | nono_tex | nono_swap
        val groupId: String,
        val pkg: String,
        val bundleName: String,
        val targetId: String,
        val sourceId: String,
        val label: String,
        val sourceDesc: String,
        val origFhash: String,
        val newFhash: String,
        val updatedAt: String,
        val opPayloadJson: String = "{}",
    )

    data class SuitSwapResult(
        val groupId: String,
        val targetSuitId: Int,
        val targetSuitName: String,
        val sourceSuitId: Int,
        val sourceSuitName: String,
        val appliedCount: Int,
        val matchedCount: Int,
        val skippedDetails: List<String>,
        val touchedBundles: List<String>,
    )

    data class DressupSnapshot(
        val suits: List<SuitItem>,
        val flyMounts: List<FlyMountItem>,
        val followTotalCount: Int,
        val followCachedCount: Int,
        val followModifiedItems: List<FollowPetItem>,
        val nonoTargets: List<NonoTargetItem>,
        val activeEntries: List<DressupActiveEntry>,
    )

    // ------------------------------------------------------------------
    // Internal State & Caches
    // ------------------------------------------------------------------
    private data class OrigBundleRecord(
        val pkg: String,
        val bundleName: String,
        val origFhash: String,
        val origFcrc: String,
        val origFsize: Long,
        val backupPath: String,
    )

    private data class DressupState(
        val entries: MutableList<DressupActiveEntry> = ArrayList(),
        val origBundles: MutableMap<String, OrigBundleRecord> = LinkedHashMap(),
    )

    private data class DressupCatalog(
        val sig: String,
        val suits: List<ParsedSuit>,
        val suitsById: Map<Int, ParsedSuit>,
        val clothMeta: Map<String, ParsedClothMeta>,
        val monsterNames: Map<String, String>,
        val swfById: Map<String, Pair<String, String>>,        // clothId -> (bundleName, assetPath)
        val clothIconById: Map<String, Pair<String, String>>,
        val suitIconById: Map<String, Pair<String, String>>,
        val flyById: Map<String, Pair<String, String>>,        // flyId -> (bundleName, assetPath)
        val flyIconIds: Set<String>,
        val nonopetBundles: Map<String, String>,               // id -> bundleName
        val followBundlesByPid: Map<String, YooManifest.BundleRecord>,
    )

    private val lock = Any()
    private val stateFile: File by lazy { File(context.filesDir, "avatar_dressup_state.json") }
    private val origBackupRoot: File by lazy {
        File(context.filesDir, "userdata/backup/original_bundles").apply { mkdirs() }
    }
    private val opsCacheDir: File by lazy {
        File(context.filesDir, "avatar_dressup_ops_cache").apply { mkdirs() }
    }
    private val previewDiskCacheDir: File by lazy {
        File(context.cacheDir, "avatar_dressup_thumbs_v1").apply { mkdirs() }
    }
    private val previewMemCache = LruCache<String, Bitmap>(256)
    private val rawBundleCache = LruCache<String, ByteArray>(6)
    private val bundleReadLocks = ConcurrentHashMap<String, Any>()

    @Volatile
    private var cachedCatalog: DressupCatalog? = null

    private fun nowStr(): String =
        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())

    private fun ensureGameStopped(log: (String) -> Unit) {
        if (skinEngine.bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在安全停止游戏后再写入...")
            skinEngine.bridge.forceStopGame()
            try {
                Thread.sleep(350)
            } catch (_: InterruptedException) {
            }
        }
    }

    // ------------------------------------------------------------------
    // State Persistence (`filesDir/avatar_dressup_state.json`)
    // ------------------------------------------------------------------
    private fun loadStateLocked(): DressupState {
        if (!stateFile.isFile) return DressupState()
        return try {
            val root = JSONObject(stateFile.readText(Charsets.UTF_8))
            val entries = ArrayList<DressupActiveEntry>()
            val eArr = root.optJSONArray("entries") ?: JSONArray()
            for (i in 0 until eArr.length()) {
                val o = eArr.getJSONObject(i)
                entries.add(
                    DressupActiveEntry(
                        id = o.optString("id", ""),
                        kind = o.optString("kind", ""),
                        groupId = o.optString("group_id", ""),
                        pkg = o.optString("pkg", DEF_PKG),
                        bundleName = o.optString("bundle_name", ""),
                        targetId = o.optString("target_id", ""),
                        sourceId = o.optString("source_id", ""),
                        label = o.optString("label", ""),
                        sourceDesc = o.optString("source_desc", ""),
                        origFhash = o.optString("orig_fhash", ""),
                        newFhash = o.optString("new_fhash", ""),
                        updatedAt = o.optString("updated_at", ""),
                        opPayloadJson = o.optJSONObject("op_payload")?.toString()
                            ?: o.optString("op_payload_json", "{}"),
                    )
                )
            }
            val origMap = LinkedHashMap<String, OrigBundleRecord>()
            val obObj = root.optJSONObject("orig_bundles") ?: JSONObject()
            val keys = obObj.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                val bo = obObj.optJSONObject(k) ?: continue
                origMap[k] = OrigBundleRecord(
                    pkg = bo.optString("pkg", DEF_PKG),
                    bundleName = bo.optString("bundle_name", ""),
                    origFhash = bo.optString("orig_fhash", ""),
                    origFcrc = bo.optString("orig_fcrc", ""),
                    origFsize = bo.optLong("orig_fsize", 0L),
                    backupPath = bo.optString("backup_path", ""),
                )
            }
            DressupState(entries = entries, origBundles = origMap)
        } catch (_: Throwable) {
            DressupState()
        }
    }

    private fun saveStateLocked(st: DressupState) {
        val root = JSONObject()
        root.put("version", 1)
        val eArr = JSONArray()
        for (e in st.entries) {
            val payloadObj = try {
                JSONObject(e.opPayloadJson.ifBlank { "{}" })
            } catch (_: Throwable) {
                JSONObject()
            }
            eArr.put(
                JSONObject().apply {
                    put("id", e.id)
                    put("kind", e.kind)
                    put("group_id", e.groupId)
                    put("pkg", e.pkg)
                    put("bundle_name", e.bundleName)
                    put("target_id", e.targetId)
                    put("source_id", e.sourceId)
                    put("label", e.label)
                    put("source_desc", e.sourceDesc)
                    put("orig_fhash", e.origFhash)
                    put("new_fhash", e.newFhash)
                    put("updated_at", e.updatedAt)
                    put("op_payload", payloadObj)
                }
            )
        }
        root.put("entries", eArr)

        val obObj = JSONObject()
        for ((k, ob) in st.origBundles) {
            obObj.put(
                k,
                JSONObject().apply {
                    put("pkg", ob.pkg)
                    put("bundle_name", ob.bundleName)
                    put("orig_fhash", ob.origFhash)
                    put("orig_fcrc", ob.origFcrc)
                    put("orig_fsize", ob.origFsize)
                    put("backup_path", ob.backupPath)
                }
            )
        }
        root.put("orig_bundles", obObj)

        val tmp = File(stateFile.parentFile, ".tmp_avatar_dressup_state.json")
        tmp.writeText(root.toString(2), Charsets.UTF_8)
        if (!tmp.renameTo(stateFile)) {
            tmp.copyTo(stateFile, overwrite = true)
            tmp.delete()
        }
    }

    fun loadActiveEntries(): List<DressupActiveEntry> = synchronized(lock) {
        loadStateLocked().entries.toList()
    }

    private fun backupFileFor(pkg: String, origFhash: String): File =
        File(origBackupRoot, "$pkg/${origFhash.take(2)}/$origFhash/__data")

    private fun storeOpsFile(prefix: String, raw: ByteArray, ext: String): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(raw)
        val hex = digest.take(7).joinToString("") { "%02x".format(it) }
        val safe = prefix.replace(Regex("[^A-Za-z0-9_.-]+"), "_")
        val cleanExt = if (ext.startsWith(".")) ext else ".$ext"
        val f = File(opsCacheDir, "${safe}_$hex$cleanExt")
        if (!f.isFile || f.length().toInt() != raw.size) {
            val tmp = File(opsCacheDir, ".tmp_${f.name}")
            tmp.writeBytes(raw)
            if (!tmp.renameTo(f)) {
                tmp.copyTo(f, overwrite = true)
                tmp.delete()
            }
        }
        return f.absolutePath
    }

    private fun modesUsesMainpanelSpine(): Boolean {
        val f = File(context.filesDir, "active_modes.json")
        if (!f.isFile) return false
        return try {
            val txt = f.readText(Charsets.UTF_8)
            txt.contains(MAINPANEL_SPINE_BUNDLE)
        } catch (_: Throwable) {
            false
        }
    }

    private fun recordAndLoadPristineBundleLocked(
        st: DressupState,
        pkg: String,
        lm: AndroidSkinEngine.LoadedManifest,
        bname: String,
        log: (String) -> Unit,
    ): Triple<ByteArray, YooManifest.BundleRecord, OrigBundleRecord> {
        val b = lm.parsed.bundleByName[bname]
            ?: throw IllegalStateException("[$pkg] 清单中未找到资源包：$bname")
        val obKey = "$pkg:$bname"
        val existing = st.origBundles[obKey]

        // Detect official weekly update: if manifest hash is neither old orig nor any active new_fhash, refresh base
        val knownActiveNewHashes = st.entries
            .filter { it.pkg == pkg && it.bundleName == bname }
            .map { it.newFhash.lowercase() }
            .toSet()

        if (existing != null) {
            val curLow = b.fhash.lowercase()
            if (curLow != existing.origFhash.lowercase() && curLow !in knownActiveNewHashes) {
                log("[周更基底刷新] $pkg/$bname 官方原包已更新 (${existing.origFhash.take(8)} → ${b.fhash.take(8)})")
                val freshBytes = skinEngine.ensureBundleCached(pkg, b, log)
                val bak = backupFileFor(pkg, b.fhash)
                bak.parentFile?.mkdirs()
                if (!bak.isFile) bak.writeBytes(freshBytes)
                val refreshed = OrigBundleRecord(pkg, bname, b.fhash, b.fcrc, b.fsize, bak.absolutePath)
                st.origBundles[obKey] = refreshed
                return Triple(freshBytes, b, refreshed)
            }
            val bakFile = File(existing.backupPath.ifBlank { backupFileFor(pkg, existing.origFhash).absolutePath })
            if (bakFile.isFile) {
                return Triple(bakFile.readBytes(), b, existing)
            }
            // Fallback: read from game cache / APK by origFhash
            val fromCache = skinEngine.readBundleBytesOrApk(pkg, existing.origFhash)
            if (fromCache != null) {
                bakFile.parentFile?.mkdirs()
                bakFile.writeBytes(fromCache)
                val updated = existing.copy(backupPath = bakFile.absolutePath)
                st.origBundles[obKey] = updated
                return Triple(fromCache, b, updated)
            }
        }

        // First-time backup before touching this bundle
        val raw = skinEngine.ensureBundleCached(pkg, b, log)
        val preserved = skinEngine.preserveOriginalBundle(pkg, b.fhash, skinEngine.remoteBundleDataPath(pkg, b.fhash))
        val bakFile = if (preserved.isFile) preserved else backupFileFor(pkg, b.fhash).also {
            it.parentFile?.mkdirs()
            if (!it.isFile) it.writeBytes(raw)
        }
        val rec = OrigBundleRecord(
            pkg = pkg,
            bundleName = bname,
            origFhash = b.fhash,
            origFcrc = b.fcrc,
            origFsize = b.fsize,
            backupPath = bakFile.absolutePath,
        )
        st.origBundles[obKey] = rec
        return Triple(raw, b, rec)
    }

    private fun readPristineSourceBundleBytesLocked(
        st: DressupState,
        pkg: String,
        lm: AndroidSkinEngine.LoadedManifest,
        bname: String,
        log: (String) -> Unit,
    ): ByteArray {
        val ob = st.origBundles["$pkg:$bname"]
        if (ob != null) {
            val f = File(ob.backupPath.ifBlank { backupFileFor(pkg, ob.origFhash).absolutePath })
            if (f.isFile) return f.readBytes()
            skinEngine.readBundleBytesOrApk(pkg, ob.origFhash)?.let { return it }
        }
        val b = lm.parsed.bundleByName[bname]
            ?: throw IllegalStateException("[$pkg] 清单中未找到来源资源包：$bname")
        return skinEngine.ensureBundleCached(pkg, b, log)
    }

    private fun commitManifestPatches(
        pkg: String,
        lm: AndroidSkinEngine.LoadedManifest,
        updates: List<YooManifest.PatchUpdate>,
    ) {
        if (updates.isEmpty()) return
        val newRaw = YooManifest.patchManifestBytes(lm.raw, updates)
        val newMd5 = YooManifest.computeMd5(newRaw).toByteArray(Charsets.US_ASCII)
        skinEngine.bridge.writeBytes(lm.bytesPath, newRaw)
        skinEngine.bridge.writeBytes(lm.hashPath, newMd5)
        skinEngine.invalidateManifestCache(pkg)
    }

    // ------------------------------------------------------------------
    // Catalog Builder (ConfigPackage + DefaultPackage + FollowPackage)
    // ------------------------------------------------------------------
    private fun buildCatalog(forceRefresh: Boolean = false, log: (String) -> Unit = {}): DressupCatalog {
        val cfgLm = skinEngine.loadManifest(CFG_PKG, forceRefresh = forceRefresh)
        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = forceRefresh)
        val followLm = runCatching { skinEngine.loadManifest(FOLLOW_PKG, forceRefresh = forceRefresh) }.getOrNull()

        val cfgHash = cfgLm.parsed.bundles.firstOrNull()?.fhash.orEmpty()
        val sig = "${cfgLm.version}:$cfgHash:${defLm.version}:${defLm.parsed.bundles.size}:${followLm?.version.orEmpty()}"
        if (!forceRefresh) {
            cachedCatalog?.takeIf { it.sig == sig }?.let { return it }
        }

        // 1. Load ConfigPackage tables: suit.bytes, itemsOptimizeCatItems1, itemsOptimizeCatItems13, monsters.bytes
        val cfgBundleRec = cfgLm.parsed.bundles.firstOrNull()
            ?: throw IllegalStateException("ConfigPackage 清单中未找到配置包")
        val cfgRaw = skinEngine.ensureBundleCached(CFG_PKG, cfgBundleRec, log)
        val cfgBundle = UnityFsBundle.unpack(cfgRaw)
        val cfgSf = UnityFsBundle.parseSerializedFile(cfgBundle.mainSerializedNode().data)

        val suits: List<ParsedSuit> = UnityFsBundle.findTextAsset(cfgSf, "suit")?.let { (_, taRaw) ->
            val (_, script) = ConfigTables.extractTextAssetScript(taRaw)
            parseSuitBytes(script)
        } ?: emptyList()

        val clothMeta = LinkedHashMap<String, ParsedClothMeta>()
        for ((catNum, taName) in listOf(1 to "itemsOptimizeCatItems1", 13 to "itemsOptimizeCatItems13")) {
            val taHit = UnityFsBundle.findTextAsset(cfgSf, taName) ?: continue
            val (_, script) = ConfigTables.extractTextAssetScript(taHit.second)
            for (row in parseItemsCatTable(script, catNum)) {
                val k = row.clothId.toString()
                if (k !in clothMeta || clothMeta[k]?.name.isNullOrBlank()) {
                    clothMeta[k] = row
                }
            }
        }

        val monsterNames = HashMap<String, String>()
        UnityFsBundle.findTextAsset(cfgSf, "monsters")?.let { (_, monRaw) ->
            runCatching { ConfigTables.parseMonstersTextAssetRaw(monRaw) }.getOrNull()?.values?.forEach { m ->
                monsterNames[m.petId.toString()] = m.name
            }
        }

        // 2. Scan DefaultPackage assets & bundles
        val swfById = LinkedHashMap<String, Pair<String, String>>()
        val clothIconById = LinkedHashMap<String, Pair<String, String>>()
        val suitIconById = LinkedHashMap<String, Pair<String, String>>()
        val flyById = LinkedHashMap<String, Pair<String, String>>()
        val flyIconIds = HashSet<String>()
        val nonopetBundles = LinkedHashMap<String, String>()

        for ((ap, bid) in defLm.parsed.assets) {
            val bname = defLm.parsed.bundles.getOrNull(bid)?.name ?: continue
            val low = ap.lowercase()
            when {
                "item/cloth/" in low -> {
                    val mSwf = RE_SWF.find(ap)
                    if (mSwf != null) {
                        swfById[mSwf.groupValues[1]] = bname to ap
                    } else {
                        val mCloth = RE_CLOTH_ICON.find(ap)
                        if (mCloth != null) {
                            clothIconById[mCloth.groupValues[1]] = bname to ap
                        } else {
                            val mSuit = RE_SUIT_ICON.find(ap)
                            if (mSuit != null) {
                                suitIconById[mSuit.groupValues[1]] = bname to ap
                            }
                        }
                    }
                }
                "flypetani/" in low -> {
                    RE_FLY_ANI.find(ap)?.let { m ->
                        flyById[m.groupValues[1]] = bname to ap
                    }
                }
                "assets/flypet/" in low -> {
                    RE_FLY_ICON.find(ap)?.let { m ->
                        flyIconIds.add(m.groupValues[1])
                    }
                }
            }
        }

        for (b in defLm.parsed.bundles) {
            RE_NONOPET.matchEntire(b.name)?.let { m ->
                nonopetBundles[m.groupValues[1]] = b.name
            }
            // Fallback discovery if flyPetAni bundle exists without matching asset string casing
            RE_FLY_BUNDLE.matchEntire(b.name)?.let { m ->
                val fid = m.groupValues[1]
                if (fid !in flyById) {
                    flyById[fid] = b.name to "assets/art/ui/assets/flypetani/$fid/skeleton_data.asset"
                }
            }
        }

        // 3. Scan FollowPackage bundles
        val followMap = LinkedHashMap<String, YooManifest.BundleRecord>()
        if (followLm != null) {
            for (b in followLm.parsed.bundles) {
                RE_FOLLOW_BUNDLE.matchEntire(b.name)?.let { m ->
                    followMap[m.groupValues[1]] = b
                }
            }
        }

        val cat = DressupCatalog(
            sig = sig,
            suits = suits,
            suitsById = suits.associateBy { it.suitId },
            clothMeta = clothMeta,
            monsterNames = monsterNames,
            swfById = swfById,
            clothIconById = clothIconById,
            suitIconById = suitIconById,
            flyById = flyById,
            flyIconIds = flyIconIds,
            nonopetBundles = nonopetBundles,
            followBundlesByPid = followMap,
        )
        cachedCatalog = cat
        log("[赛尔装扮] 目录加载完成：套装 ${suits.size} 套，飞行坐骑 ${flyById.size} 款，跟随精灵 ${followMap.size} 只")
        return cat
    }

    private fun resolveClothMeta(cat: DressupCatalog, cidStr: String): ParsedClothMeta {
        cat.clothMeta[cidStr]?.let { return it }
        if ('_' in cidStr) {
            val base = cidStr.substringBefore('_')
            val suffix = cidStr.substringAfter('_')
            cat.clothMeta[base]?.let { bi ->
                return ParsedClothMeta(
                    clothId = base.toIntOrNull() ?: 0,
                    name = "${bi.name} (形态$suffix)",
                    part = bi.part,
                )
            }
        }
        return ParsedClothMeta(
            clothId = cidStr.toIntOrNull() ?: 0,
            name = "装扮 #$cidStr",
            part = "other",
        )
    }

    private fun resolveFlyName(cat: DressupCatalog, fid: String): String {
        cat.clothMeta[fid]?.name?.takeIf { it.isNotBlank() }?.let { return it }
        cat.monsterNames[fid]?.takeIf { it.isNotBlank() }?.let { return it }
        val skinName = skinEngine.getPetName(fid)
        if (skinName.isNotBlank() && skinName != "#$fid") return skinName
        return "飞行坐骑 #$fid"
    }

    fun getFollowPetName(pid: String): String {
        val clean = pid.trim()
        if (clean.isEmpty()) return ""
        cachedCatalog?.monsterNames?.get(clean)?.takeIf { it.isNotBlank() }?.let { return it }
        val n = skinEngine.getPetName(clean)
        if (n.isNotBlank() && n != "#$clean") return n
        return "精灵 #$clean"
    }

    // ------------------------------------------------------------------
    // Public Catalog & Snapshot Loaders
    // ------------------------------------------------------------------
    fun loadSnapshot(forceRefresh: Boolean = false, log: (String) -> Unit = {}): DressupSnapshot {
        val cat = buildCatalog(forceRefresh = forceRefresh, log = log)
        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = false)
        val defCachedHashes = skinEngine.listAllLocallyAvailableHashes(DEF_PKG)
        val followCachedHashes = runCatching { skinEngine.listAllLocallyAvailableHashes(FOLLOW_PKG) }.getOrDefault(emptySet())
        val st = synchronized(lock) { loadStateLocked() }

        val suits = buildSuitItems(cat, defLm.parsed, defCachedHashes, st)
        val flyMounts = buildFlyMountItems(cat, defLm.parsed, defCachedHashes, st)
        val nonoTargets = buildNonoTargets(cat, defLm.parsed, defCachedHashes, st)

        val followModByPid = st.entries
            .filter { it.kind == "follow_swap" }
            .associateBy { it.targetId }
        val followCachedCount = cat.followBundlesByPid.values.count { it.fhash in followCachedHashes }
        val followModItems = followModByPid.values.map { e ->
            val b = cat.followBundlesByPid[e.targetId]
            FollowPetItem(
                pid = e.targetId,
                name = cat.monsterNames[e.targetId] ?: getFollowPetName(e.targetId),
                bundleName = e.bundleName,
                fsize = b?.fsize ?: 0L,
                cached = b != null && b.fhash in followCachedHashes,
                modified = true,
                modDesc = e.sourceDesc,
                entryId = e.id,
            )
        }

        return DressupSnapshot(
            suits = suits,
            flyMounts = flyMounts,
            followTotalCount = cat.followBundlesByPid.size,
            followCachedCount = followCachedCount,
            followModifiedItems = followModItems,
            nonoTargets = nonoTargets,
            activeEntries = st.entries.toList(),
        )
    }

    fun loadSuits(forceRefresh: Boolean = false): List<SuitItem> {
        val cat = buildCatalog(forceRefresh = forceRefresh)
        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = false)
        val defCached = skinEngine.listAllLocallyAvailableHashes(DEF_PKG)
        val st = synchronized(lock) { loadStateLocked() }
        return buildSuitItems(cat, defLm.parsed, defCached, st)
    }

    fun loadFlyMounts(forceRefresh: Boolean = false): List<FlyMountItem> {
        val cat = buildCatalog(forceRefresh = forceRefresh)
        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = false)
        val defCached = skinEngine.listAllLocallyAvailableHashes(DEF_PKG)
        val st = synchronized(lock) { loadStateLocked() }
        return buildFlyMountItems(cat, defLm.parsed, defCached, st)
    }

    fun loadNonoTargets(forceRefresh: Boolean = false): List<NonoTargetItem> {
        val cat = buildCatalog(forceRefresh = forceRefresh)
        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = false)
        val defCached = skinEngine.listAllLocallyAvailableHashes(DEF_PKG)
        val st = synchronized(lock) { loadStateLocked() }
        return buildNonoTargets(cat, defLm.parsed, defCached, st)
    }

    fun searchFollowPets(query: String, limit: Int = 60): List<FollowPetItem> {
        val cat = buildCatalog(forceRefresh = false)
        val cachedHashes = runCatching { skinEngine.listAllLocallyAvailableHashes(FOLLOW_PKG) }.getOrDefault(emptySet())
        val st = synchronized(lock) { loadStateLocked() }
        val modMap = st.entries.filter { it.kind == "follow_swap" }.associateBy { it.targetId }
        val q = query.trim().lowercase()

        val out = ArrayList<FollowPetItem>(limit)
        val sortedPids = cat.followBundlesByPid.keys.sortedBy { it.toLongOrNull() ?: Long.MAX_VALUE }
        for (pid in sortedPids) {
            val b = cat.followBundlesByPid[pid] ?: continue
            val name = cat.monsterNames[pid] ?: "精灵 #$pid"
            if (q.isNotEmpty() && q !in pid && q !in name.lowercase()) continue
            val me = modMap[pid]
            out.add(
                FollowPetItem(
                    pid = pid,
                    name = name,
                    bundleName = b.name,
                    fsize = b.fsize,
                    cached = b.fhash in cachedHashes,
                    modified = me != null,
                    modDesc = me?.sourceDesc.orEmpty(),
                    entryId = me?.id.orEmpty(),
                )
            )
            if (out.size >= limit) break
        }
        return out
    }

    private fun buildSuitItems(
        cat: DressupCatalog,
        defManifest: YooManifest.ParsedManifest,
        defCachedHashes: Set<String>,
        st: DressupState,
    ): List<SuitItem> {
        fun isCached(bname: String): Boolean {
            val b = defManifest.bundleByName[bname] ?: return false
            return b.fhash in defCachedHashes
        }
        val modByCloth = st.entries
            .filter { it.kind == "cloth_swap" || it.kind == "cloth_tex" }
            .associateBy { it.targetId }

        val out = ArrayList<SuitItem>(cat.suits.size)
        for (s in cat.suits) {
            val sidStr = s.suitId.toString()
            val siconHit = cat.suitIconById[sidStr]
            val iconCached = siconHit != null && isCached(siconHit.first)

            var swfParts = 0
            var cachedParts = 0
            var modParts = 0
            val parts = ArrayList<SuitPartInfo>(s.clothIds.size)
            for (cid in s.clothIds) {
                val cidStr = cid.toString()
                val meta = resolveClothMeta(cat, cidStr)
                val swfHit = cat.swfById[cidStr]
                val hasSwf = swfHit != null
                val swfCached = swfHit != null && isCached(swfHit.first)
                if (hasSwf) {
                    swfParts++
                    if (swfCached) cachedParts++
                }
                val me = modByCloth[cidStr]
                if (me != null) modParts++
                val pCode = meta.part.ifBlank { "other" }
                parts.add(
                    SuitPartInfo(
                        clothId = cid,
                        name = meta.name,
                        part = pCode,
                        partLabel = PART_LABELS[pCode] ?: pCode,
                        hasSwf = hasSwf,
                        swfCached = swfCached,
                        bundleName = swfHit?.first.orEmpty(),
                        modified = me != null,
                        modDesc = me?.sourceDesc.orEmpty(),
                    )
                )
            }
            parts.sortWith(compareBy({ PART_SORT_ORDER[it.part] ?: 50 }, { it.clothId }))
            out.add(
                SuitItem(
                    suitId = s.suitId,
                    name = s.name,
                    desc = s.desc,
                    clothIds = s.clothIds,
                    parts = parts,
                    hasIcon = siconHit != null,
                    iconCached = iconCached,
                    cached = swfParts > 0 && cachedParts == swfParts,
                    anyCached = cachedParts > 0,
                    swfPartsCount = swfParts,
                    cachedPartsCount = cachedParts,
                    modified = modParts > 0,
                    modifiedPartsCount = modParts,
                )
            )
        }
        out.sortBy { it.suitId }
        return out
    }

    private fun buildFlyMountItems(
        cat: DressupCatalog,
        defManifest: YooManifest.ParsedManifest,
        defCachedHashes: Set<String>,
        st: DressupState,
    ): List<FlyMountItem> {
        val iconBundleCached = defManifest.bundleByName[FLY_ICON_BUNDLE]?.let { it.fhash in defCachedHashes } ?: false
        val modMap = st.entries
            .filter { it.kind == "fly_swap" || it.kind == "fly_tex" }
            .associateBy { it.targetId }

        val sortedIds = cat.flyById.keys.sortedWith(
            compareBy<String>({ if (it.all(Char::isDigit)) 0 else 1 }, { it.toLongOrNull() ?: Long.MAX_VALUE }, { it })
        )
        return sortedIds.map { fid ->
            val (bname, ap) = cat.flyById[fid]!!
            val b = defManifest.bundleByName[bname]
            val cached = b != null && b.fhash in defCachedHashes
            val me = modMap[fid]
            val hasIcon = fid in cat.flyIconIds
            FlyMountItem(
                id = fid,
                name = resolveFlyName(cat, fid),
                bundleName = bname,
                assetPath = ap,
                fsize = b?.fsize ?: 0L,
                cached = cached,
                hasIcon = hasIcon,
                iconCached = iconBundleCached && hasIcon,
                modified = me != null,
                modDesc = me?.sourceDesc.orEmpty(),
                entryId = me?.id.orEmpty(),
            )
        }
    }

    private fun buildNonoTargets(
        cat: DressupCatalog,
        defManifest: YooManifest.ParsedManifest,
        defCachedHashes: Set<String>,
        st: DressupState,
    ): List<NonoTargetItem> {
        fun isCached(bname: String): Boolean {
            val b = defManifest.bundleByName[bname] ?: return false
            return b.fhash in defCachedHashes
        }
        val modMap = st.entries
            .filter { it.kind == "nono_tex" || it.kind == "nono_swap" }
            .associateBy { it.targetId }

        val items = ArrayList<NonoTargetItem>(96)
        fun addItem(
            targetKey: String,
            category: String,
            categoryLabel: String,
            name: String,
            desc: String,
            bundleName: String,
            texName: String,
        ) {
            val me = modMap[targetKey]
            items.add(
                NonoTargetItem(
                    targetKey = targetKey,
                    category = category,
                    categoryLabel = categoryLabel,
                    name = name,
                    desc = desc,
                    bundleName = bundleName,
                    texName = texName,
                    cached = isCached(bundleName),
                    modified = me != null,
                    modDesc = me?.sourceDesc.orEmpty(),
                    entryId = me?.id.orEmpty(),
                )
            )
        }

        // 1. MainPanel giant NoNo Spine
        if (defManifest.bundleByName.containsKey(MAINPANEL_SPINE_BUNDLE)) {
            addItem(
                targetKey = "mainpanel_nono",
                category = "mainpanel",
                categoryLabel = "主界面大 NoNo",
                name = "大厅主界面 · 大 NoNo Spine",
                desc = "飞船大厅右下角可互动大 NoNo（game_spine_mainpanel / nono）",
                bundleName = MAINPANEL_SPINE_BUNDLE,
                texName = "nono",
            )
        }

        // 2. Scene NoNo forms (11 curated slots)
        for (slot in NONO_SCENE_SLOTS) {
            if (defManifest.bundleByName.containsKey(slot.bundleName)) {
                addItem(
                    targetKey = slot.targetKey,
                    category = "scene",
                    categoryLabel = "场景跟随 NoNo",
                    name = slot.label,
                    desc = "大地图场景跟随 NoNo 贴图（${slot.bundleName}）",
                    bundleName = slot.bundleName,
                    texName = slot.texName,
                )
            }
        }

        // 3. NoNo Spine pet forms (`game_spinedata_nono_nonopet_<id>`)
        val sortedNp = cat.nonopetBundles.keys.sortedBy { it.toIntOrNull() ?: Int.MAX_VALUE }
        for (npId in sortedNp) {
            val bname = cat.nonopetBundles[npId]!!
            addItem(
                targetKey = "nonopet_$npId",
                category = "nonopet",
                categoryLabel = "NoNo 形态 Spine",
                name = "NoNo 形态 #$npId",
                desc = "NoNo 专属/变身形态 Spine（$bname）",
                bundleName = bname,
                texName = "nonoPet_$npId",
            )
        }

        // 4. NoNo chip icons (`art_ui_nono_chip`)
        val chipBundle = defManifest.bundleByName[NONO_CHIP_BUNDLE]
        if (chipBundle != null) {
            val chipIds = LinkedHashSet<String>()
            for ((ap, bid) in defManifest.assets) {
                if (bid == chipBundle.index) {
                    val base = ap.substringAfterLast('/')
                    val stem = base.substringBeforeLast('.', base)
                    if (stem.isNotBlank()) chipIds.add(stem)
                }
            }
            val sortedChips = chipIds.sortedWith(
                compareBy<String>({ if (it.all(Char::isDigit)) 0 else 1 }, { it.toLongOrNull() ?: Long.MAX_VALUE }, { it })
            )
            for (cid in sortedChips) {
                addItem(
                    targetKey = "chip_$cid",
                    category = "chip",
                    categoryLabel = "NoNo 芯片图标",
                    name = "NoNo 芯片 #$cid",
                    desc = "NoNo 芯片贴图（art_ui_nono_chip / $cid）",
                    bundleName = NONO_CHIP_BUNDLE,
                    texName = cid,
                )
            }
        }

        return items
    }

    // ------------------------------------------------------------------
    // Preview Thumbnail Extraction (Memory LRU + Disk PNG Cache)
    // ------------------------------------------------------------------
    private fun readBundleBytesCached(
        pkg: String,
        bundle: YooManifest.BundleRecord,
        allowCdnPull: Boolean,
    ): ByteArray? {
        val k = "$pkg:${bundle.fhash}"
        rawBundleCache.get(k)?.let { return it }
        val bLock = bundleReadLocks.computeIfAbsent(k) { Any() }
        synchronized(bLock) {
            rawBundleCache.get(k)?.let { return it }
            val bytes = if (allowCdnPull) {
                runCatching { skinEngine.ensureBundleCached(pkg, bundle) }.getOrNull()
            } else {
                skinEngine.readBundleBytesOrApk(pkg, bundle.fhash)
            } ?: return null
            if (bytes.size <= 16 * 1024 * 1024) {
                rawBundleCache.put(k, bytes)
            }
            return bytes
        }
    }

    private fun previewDiskFile(kind: String, fhash: String, itemId: String): File {
        val safe = "${kind}_${itemId}".replace(Regex("[^A-Za-z0-9_.-]+"), "_")
        val shortHash = YooManifest.computeMd5("$kind:$itemId".toByteArray(Charsets.UTF_8)).take(6)
        return File(previewDiskCacheDir, "${safe}_${shortHash}_${fhash.take(10)}.png")
    }

    fun peekPreviewBitmap(kind: String, itemId: String): Bitmap? =
        previewMemCache.get("$kind::$itemId")?.takeIf { !it.isRecycled }

    fun clearPreviewCache(kind: String? = null, itemId: String? = null) {
        if (kind == null || itemId == null) {
            previewMemCache.evictAll()
        } else {
            previewMemCache.remove("$kind::$itemId")
        }
    }

    /**
     * Extract preview [Bitmap] for UI cards (suit_icon, cloth_icon, cloth_tex, fly_icon, fly_tex, nono_tex, follow_tex).
     */
    fun getPreviewBitmap(kind: String, itemId: String, allowCdnPull: Boolean = false): Bitmap? {
        val k = kind.trim().lowercase()
        val iid = itemId.trim()
        if (k.isEmpty() || iid.isEmpty()) return null

        val memKey = "$k::$iid"
        previewMemCache.get(memKey)?.takeIf { !it.isRecycled }?.let { return it }

        val cat = runCatching { buildCatalog(forceRefresh = false) }.getOrNull() ?: return null

        if (k == "follow_tex") {
            val b = cat.followBundlesByPid[iid] ?: return null
            val diskF = previewDiskFile(k, b.fhash, iid)
            if (diskF.isFile) {
                BitmapFactory.decodeFile(diskF.absolutePath)?.let {
                    previewMemCache.put(memKey, it)
                    return it
                }
            }
            val raw = readBundleBytesCached(FOLLOW_PKG, b, allowCdnPull) ?: return null
            val bmp = extractFirstTextureBitmap(raw, maxDim = 256) ?: return null
            savePreviewToDisk(diskF, bmp)
            previewMemCache.put(memKey, bmp)
            return bmp
        }

        val defLm = runCatching { skinEngine.loadManifest(DEF_PKG, forceRefresh = false) }.getOrNull() ?: return null

        var bname = ""
        var assetPath = ""
        var texName = ""
        when (k) {
            "suit_icon" -> {
                val hit = cat.suitIconById[iid]
                if (hit != null) {
                    bname = hit.first
                    assetPath = hit.second
                    texName = iid
                } else {
                    // Fallback to first part's cloth_icon if suiticon is missing
                    val suit = cat.suitsById[iid.toIntOrNull() ?: -1]
                    val firstCid = suit?.clothIds?.firstOrNull { cat.clothIconById.containsKey(it.toString()) }
                    if (firstCid != null) {
                        val ch = cat.clothIconById[firstCid.toString()]!!
                        bname = ch.first
                        assetPath = ch.second
                        texName = firstCid.toString()
                    } else {
                        return null
                    }
                }
            }
            "cloth_icon" -> {
                val hit = cat.clothIconById[iid] ?: return null
                bname = hit.first
                assetPath = hit.second
                texName = iid
            }
            "cloth_tex" -> {
                val hit = cat.swfById[iid] ?: return null
                bname = hit.first
                assetPath = hit.second
            }
            "fly_icon" -> {
                bname = FLY_ICON_BUNDLE
                texName = iid
            }
            "fly_tex" -> {
                val hit = cat.flyById[iid] ?: return null
                bname = hit.first
                assetPath = hit.second
            }
            "nono_tex" -> {
                val pair = resolveNonoBundleAndTexFast(iid, cat) ?: return null
                bname = pair.first
                texName = pair.second
            }
            else -> return null
        }

        val b = defLm.parsed.bundleByName[bname] ?: return null
        val diskF = previewDiskFile(k, b.fhash, iid)
        if (diskF.isFile) {
            BitmapFactory.decodeFile(diskF.absolutePath)?.let {
                previewMemCache.put(memKey, it)
                return it
            }
        }

        val raw = readBundleBytesCached(DEF_PKG, b, allowCdnPull)
        if (raw == null) {
            // For fly_icon, fall back to fly_tex if art_ui_flypet isn't cached yet
            if (k == "fly_icon") return getPreviewBitmap("fly_tex", iid, allowCdnPull)
            return null
        }

        val bmp: Bitmap? = runCatching {
            when (k) {
                "fly_icon" -> {
                    val rgba = StyleBundlePatcher.extractSpriteOrTextureRgba(raw, texName)
                    rgbaToPremulBitmap(rgba.rgba, rgba.width, rgba.height, maxDim = 256)
                }
                "suit_icon", "cloth_icon", "nono_tex" -> {
                    extractNamedSpriteOrTextureBitmap(raw, texName, fallbackSingle = (k == "nono_tex"), maxDim = 256)
                }
                "cloth_tex", "fly_tex" -> {
                    extractDragonBonesTextureBitmap(raw, assetPath.lowercase(), maxDim = 256)
                }
                else -> null
            }
        }.getOrNull() ?: if (k == "fly_icon") {
            getPreviewBitmap("fly_tex", iid, allowCdnPull)
        } else {
            null
        }

        if (bmp != null) {
            savePreviewToDisk(diskF, bmp)
            previewMemCache.put(memKey, bmp)
        }
        return bmp
    }

    private fun resolveNonoBundleAndTexFast(targetKey: String, cat: DressupCatalog): Pair<String, String>? {
        val tk = targetKey.trim()
        if (tk == "mainpanel_nono") return MAINPANEL_SPINE_BUNDLE to "nono"
        NONO_SCENE_SLOTS.firstOrNull { it.targetKey == tk }?.let { return it.bundleName to it.texName }
        if (tk.startsWith("nonopet_")) {
            val id = tk.removePrefix("nonopet_")
            val bname = cat.nonopetBundles[id] ?: return null
            return bname to "nonoPet_$id"
        }
        if (tk.startsWith("chip_")) {
            val id = tk.removePrefix("chip_")
            return NONO_CHIP_BUNDLE to id
        }
        return null
    }

    private fun savePreviewToDisk(file: File, bmp: Bitmap) {
        try {
            val tmp = File(previewDiskCacheDir, ".tmp_${file.name}")
            tmp.outputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 90, it) }
            if (!tmp.renameTo(file)) {
                tmp.copyTo(file, overwrite = true)
                tmp.delete()
            }
        } catch (_: Throwable) {
        }
    }

    private fun rgbaToPremulBitmap(straightRgba: ByteArray, w: Int, h: Int, maxDim: Int = 0): Bitmap {
        val copy = straightRgba.copyOf()
        UnityFsBundle.premultiplyRgbaInPlace(copy)
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        bmp.copyPixelsFromBuffer(ByteBuffer.wrap(copy))
        if (maxDim > 0 && maxOf(w, h) > maxDim) {
            val scale = maxDim.toFloat() / maxOf(w, h).toFloat()
            val nw = maxOf(1, (w * scale).toInt())
            val nh = maxOf(1, (h * scale).toInt())
            val scaled = Bitmap.createScaledBitmap(bmp, nw, nh, true)
            if (scaled !== bmp) bmp.recycle()
            return scaled
        }
        return bmp
    }

    private fun extractFirstTextureBitmap(bundleBytes: ByteArray, maxDim: Int = 256): Bitmap? {
        val bundle = UnityFsBundle.unpack(bundleBytes)
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull() ?: return null
        return UnityFsBundle.decodeTexture2D(bundle, tex, premultiplyAlpha = true, maxDim = maxDim)
    }

    private fun extractNamedSpriteOrTextureBitmap(
        bundleBytes: ByteArray,
        name: String,
        fallbackSingle: Boolean,
        maxDim: Int = 256,
    ): Bitmap? {
        val bundle = UnityFsBundle.unpack(bundleBytes)
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val allTex = UnityFsBundle.listTexture2Ds(sf)
        val direct = allTex.firstOrNull { it.name.equals(name, ignoreCase = true) }
        if (direct != null) {
            return UnityFsBundle.decodeTexture2D(bundle, direct, premultiplyAlpha = true, maxDim = maxDim)
        }
        val spRgba = runCatching { StyleBundlePatcher.extractSpriteOrTextureRgba(bundleBytes, name) }.getOrNull()
        if (spRgba != null) {
            return rgbaToPremulBitmap(spRgba.rgba, spRgba.width, spRgba.height, maxDim = maxDim)
        }
        if (fallbackSingle && allTex.size == 1) {
            return UnityFsBundle.decodeTexture2D(bundle, allTex[0], premultiplyAlpha = true, maxDim = maxDim)
        }
        return null
    }

    private fun extractDragonBonesTextureBitmap(
        bundleBytes: ByteArray,
        assetPathLower: String?,
        maxDim: Int = 256,
    ): Bitmap? {
        val bundle = UnityFsBundle.unpack(bundleBytes)
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(bundle.mainSerializedNode().data)
        val refs = findDragonBonesRefs(sf, types, assetPathLower)
        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.obj.pathId == refs.texObj.pathId } ?: return null
        return UnityFsBundle.decodeTexture2D(bundle, tex, premultiplyAlpha = true, maxDim = maxDim)
    }

    // ------------------------------------------------------------------
    // DragonBones Surgical Patching (Cloth Parts & Fly Mounts)
    // ------------------------------------------------------------------
    private data class DragonBonesRefs(
        val mbObj: UnityFsBundle.SfObject,
        val dbJsonObj: UnityFsBundle.SfObject,
        val taJsonObj: UnityFsBundle.SfObject,
        val texObj: UnityFsBundle.SfObject,
    )

    private fun toLong(v: Any?): Long = (v as? Number)?.toLong() ?: 0L

    @Suppress("UNCHECKED_CAST")
    private fun findDragonBonesRefs(
        sf: UnityFsBundle.ParsedSerializedFile,
        types: List<UnityTypeTree.ParsedTypeInfo>,
        containerAssetPathLower: String?,
    ): DragonBonesRefs {
        val objByPid = sf.objects.associateBy { it.pathId }
        var mbObj: UnityFsBundle.SfObject? = null

        if (!containerAssetPathLower.isNullOrBlank()) {
            val want = containerAssetPathLower.lowercase()
            for (obj in sf.objects) {
                if (obj.classId != CLASS_ASSET_BUNDLE) continue
                val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
                val tt = runCatching { UnityTypeTree.readObject(root, sf.objectBytes(obj)) }.getOrNull() ?: continue
                val cont = tt["m_Container"] as? List<Any?> ?: continue
                for (ent in cont) {
                    val pair = ent as? List<Any?> ?: continue
                    val key = (pair.getOrNull(0) as? String)?.lowercase() ?: continue
                    if (key == want) {
                        val valMap = pair.getOrNull(1) as? Map<String, Any?>
                        val assetMap = valMap?.get("asset") as? Map<String, Any?>
                        val pid = toLong(assetMap?.get("m_PathID"))
                        mbObj = objByPid[pid]
                        break
                    }
                }
                if (mbObj != null) break
            }
        }

        // Single-item bundle fallback (e.g., flyPetAni)
        if (mbObj == null) {
            for (obj in sf.objects) {
                if (obj.classId != CLASS_MONO_BEHAVIOUR) continue
                val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
                val tt = runCatching { UnityTypeTree.readObject(root, sf.objectBytes(obj)) }.getOrNull() ?: continue
                if (tt.containsKey("dragonBonesJSON") && (tt["textureAtlas"] as? List<*>)?.isNotEmpty() == true) {
                    mbObj = obj
                    break
                }
            }
        }

        val resolvedMb = mbObj
            ?: throw IllegalStateException("在资源包中未找到 DragonBones skeleton_Data：${containerAssetPathLower.orEmpty()}")
        val mbRoot = types.getOrNull(resolvedMb.typeId)?.rootNode
            ?: throw IllegalStateException("skeleton_Data 缺少 TypeTree 定义")
        val tr = UnityTypeTree.readObject(mbRoot, sf.objectBytes(resolvedMb))

        val dbPid = toLong((tr["dragonBonesJSON"] as? Map<String, Any?>)?.get("m_PathID"))
        val taList = tr["textureAtlas"] as? List<Any?>
        if (dbPid == 0L || taList.isNullOrEmpty()) {
            throw IllegalStateException("skeleton_Data 缺少 dragonBonesJSON 或 textureAtlas 引用")
        }
        val taEntry = taList[0] as? Map<String, Any?>
            ?: throw IllegalStateException("skeleton_Data.textureAtlas[0] 结构异常")
        val taPid = toLong((taEntry["textureAtlasJSON"] as? Map<String, Any?>)?.get("m_PathID"))
        val txPid = toLong((taEntry["texture"] as? Map<String, Any?>)?.get("m_PathID"))

        val dbObj = objByPid[dbPid]
        val taObj = objByPid[taPid]
        val txObj = objByPid[txPid]
        if (dbObj == null || taObj == null || txObj == null) {
            throw IllegalStateException("skeleton_Data 引用的内部 TextAsset/Texture2D 对象缺失")
        }
        return DragonBonesRefs(resolvedMb, dbObj, taObj, txObj)
    }

    private fun extractDragonBonesSnapshot(
        bundleBytes: ByteArray,
        assetPathLower: String?,
    ): Triple<JSONObject, JSONObject, ByteArray> {
        val bundle = UnityFsBundle.unpack(bundleBytes)
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(bundle.mainSerializedNode().data)
        val refs = findDragonBonesRefs(sf, types, assetPathLower)

        val (_, dbScript) = UnityFsBundle.readTextAssetNameAndPayload(sf.objectBytes(refs.dbJsonObj))
        val (_, taScript) = UnityFsBundle.readTextAssetNameAndPayload(sf.objectBytes(refs.taJsonObj))
        val dbJson = JSONObject(String(dbScript, Charsets.UTF_8))
        val taJson = JSONObject(String(taScript, Charsets.UTF_8))

        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.obj.pathId == refs.texObj.pathId }
            ?: throw IllegalStateException("未找到源 DragonBones 对应的 Texture2D")
        // Decode premultiplied so Bitmap.compress(PNG) unpremultiplies back to exact straight-alpha PNG!
        val bmp = UnityFsBundle.decodeTexture2D(bundle, tex, premultiplyAlpha = true)
        val pngBytes = try {
            val out = ByteArrayOutputStream()
            bmp.compress(Bitmap.CompressFormat.PNG, 100, out)
            out.toByteArray()
        } finally {
            bmp.recycle()
        }
        return Triple(dbJson, taJson, pngBytes)
    }

    /**
     * Replay ALL active DefaultPackage entries targeting `bname` cleanly onto the pristine backup bundle.
     * Supports stacking multiple cloth parts / fly mounts / NoNo edits inside shared bundles with
     * preserved ASTC/RGBA32 encoding and zero collateral impact on sibling assets!
     */
    @Suppress("UNCHECKED_CAST")
    private fun reapplyDefaultBundleLocked(
        st: DressupState,
        bname: String,
        defLm: AndroidSkinEngine.LoadedManifest,
        deferManifest: MutableList<YooManifest.PatchUpdate>?,
        log: (String) -> Unit,
    ): Boolean {
        val active = st.entries.filter { it.pkg == DEF_PKG && it.bundleName == bname }
        if (active.isEmpty()) {
            restoreBundleExactLocked(st, DEF_PKG, bname, defLm, deferManifest, log)
            return true // restored to pristine
        }

        val (origBytes, curB, origRec) = recordAndLoadPristineBundleLocked(st, DEF_PKG, defLm, bname, log)

        // Coexistence for `game_spine_mainpanel`: start from current disk bundle if ModesEngine modified BG1..3
        val baseBytes = if (bname == MAINPANEL_SPINE_BUNDLE && modesUsesMainpanelSpine()) {
            skinEngine.readBundleBytesOrApk(DEF_PKG, curB.fhash) ?: origBytes
        } else {
            origBytes
        }

        val bundle = UnityFsBundle.unpack(baseBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val allTex = UnityFsBundle.listTexture2Ds(sf)
        val texByPid = allTex.associateBy { it.obj.pathId }

        var resNode = bundle.findNodeBySuffix(".resS")
        val resOut = ByteArrayOutputStream((resNode?.data?.size ?: 0) + 65536)
        if (resNode != null) resOut.write(resNode.data)
        val resFileName = resNode?.name ?: "${mainNode.name}.resS"
        val resArchivePath = "archive:/${mainNode.name}/$resFileName"

        val reps = LinkedHashMap<Long, ByteArray>()

        fun writeBitmapToTexture2D(
            tex: UnityFsBundle.Texture2DInfo,
            bmp: Bitmap,
            targetW: Int,
            targetH: Int,
            astcQuality: Float = 10.0f,
        ) {
            val targetFmt = if (NativeCodec.astcBlockSize(tex.textureFormat) != null || tex.textureFormat == 4) {
                tex.textureFormat
            } else {
                4 // RGBA32 fallback
            }
            val encoded = NativeCodec.encodeBitmapToTexture(
                bitmap = bmp,
                targetWidth = targetW,
                targetHeight = targetH,
                unityTexFormat = targetFmt,
                astcQuality = astcQuality,
            )
            val pad = (-resOut.size()) and 15
            if (pad > 0) resOut.write(ByteArray(pad))
            val newOff = resOut.size().toLong()
            resOut.write(encoded)

            val root = types.getOrNull(tex.obj.typeId)?.rootNode
            if (root != null) {
                val tt = UnityTypeTree.readObject(root, reps[tex.obj.pathId] ?: sf.objectBytes(tex.obj))
                tt["m_Width"] = targetW
                tt["m_Height"] = targetH
                tt["m_CompleteImageSize"] = encoded.size
                tt["m_TextureFormat"] = targetFmt
                tt["m_MipCount"] = 1
                tt["image data"] = ByteArray(0)
                val sd = (tt["m_StreamData"] as? MutableMap<String, Any?>)
                    ?: LinkedHashMap<String, Any?>().also { tt["m_StreamData"] = it }
                sd["offset"] = newOff
                sd["size"] = encoded.size
                sd["path"] = resArchivePath
                reps[tex.obj.pathId] = UnityTypeTree.writeObject(root, tt)
            } else {
                val ob = (reps[tex.obj.pathId] ?: sf.objectBytes(tex.obj)).copyOf()
                val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)
                le.putInt(tex.fieldBaseOff + 8, targetW)
                le.putInt(tex.fieldBaseOff + 12, targetH)
                le.putInt(tex.fieldBaseOff + 16, encoded.size)
                le.putInt(tex.fieldBaseOff + 24, targetFmt)
                le.putInt(tex.fieldBaseOff + 28, 1)
                le.putLong(tex.streamBaseOff, newOff)
                le.putInt(tex.streamBaseOff + 8, encoded.size)
                reps[tex.obj.pathId] = ob
            }
        }

        // Group sprite-atlas NoNo edits if bundle uses SpriteAtlas (e.g. art_ui_nono_chip)
        val nonoSpriteEdits = LinkedHashMap<String, StyleBundlePatcher.RgbaImage>()

        for (e in active) {
            val payload = runCatching { JSONObject(e.opPayloadJson) }.getOrDefault(JSONObject())
            when (e.kind) {
                "cloth_swap", "fly_swap" -> {
                    val snapJsonFp = payload.optString("snapshot_json_path", "")
                    val snapPngFp = payload.optString("snapshot_png_path", "")
                    val targetAp = payload.optString("target_asset_path", "").lowercase().ifBlank { null }
                    val jf = File(snapJsonFp)
                    val pf = File(snapPngFp)
                    require(jf.isFile && pf.isFile) { "缺少换肤缓存快照文件（${e.id}），请重新应用或还原" }

                    val snapObj = JSONObject(jf.readText(Charsets.UTF_8))
                    val srcDb = snapObj.getJSONObject("db_json")
                    val srcTa = snapObj.getJSONObject("ta_json")
                    val refs = findDragonBonesRefs(sf, types, targetAp)

                    val origDbObjBytes = reps[refs.dbJsonObj.pathId] ?: sf.objectBytes(refs.dbJsonObj)
                    val origTaObjBytes = reps[refs.taJsonObj.pathId] ?: sf.objectBytes(refs.taJsonObj)
                    val (_, origDbScript) = UnityFsBundle.readTextAssetNameAndPayload(origDbObjBytes)
                    val (_, origTaScript) = UnityFsBundle.readTextAssetNameAndPayload(origTaObjBytes)
                    val origDb = JSONObject(String(origDbScript, Charsets.UTF_8))
                    val origTa = JSONObject(String(origTaScript, Charsets.UTF_8))

                    val newDb = JSONObject(srcDb.toString())
                    val newTa = JSONObject(srcTa.toString())

                    newDb.put("name", e.targetId)
                    val origArms = origDb.optJSONArray("armature")
                    val newArms = newDb.optJSONArray("armature")
                    if (newArms != null && newArms.length() > 0) {
                        val arm0 = newArms.getJSONObject(0)
                        val origArmName = origArms?.optJSONObject(0)?.optString("name", "").orEmpty()
                        arm0.put("name", origArmName.ifBlank { "cloth_${e.targetId}" })
                    }
                    newTa.put("name", e.targetId)
                    val origImgPath = origTa.optString("imagePath", "")
                    if (origImgPath.isNotEmpty()) newTa.put("imagePath", origImgPath)

                    reps[refs.dbJsonObj.pathId] = UnityFsBundle.buildTextAssetBytes(
                        origDbObjBytes,
                        newDb.toString().toByteArray(Charsets.UTF_8),
                    )
                    reps[refs.taJsonObj.pathId] = UnityFsBundle.buildTextAssetBytes(
                        origTaObjBytes,
                        newTa.toString().toByteArray(Charsets.UTF_8),
                    )

                    val texInfo = texByPid[refs.texObj.pathId]
                        ?: throw IllegalStateException("找不到目标 DragonBones Texture2D")
                    val srcBmp = BitmapFactory.decodeFile(pf.absolutePath)
                        ?: throw IllegalStateException("解码源 DragonBones 贴图失败")
                    try {
                        // Preserve source atlas dimensions so SubTexture UVs in newTa stay 100% aligned!
                        writeBitmapToTexture2D(texInfo, srcBmp, srcBmp.width, srcBmp.height, astcQuality = 10.0f)
                    } finally {
                        srcBmp.recycle()
                    }
                }
                "cloth_tex", "fly_tex" -> {
                    val pngFp = payload.optString("custom_png_path", "")
                    val targetAp = payload.optString("target_asset_path", "").lowercase().ifBlank { null }
                    val pf = File(pngFp)
                    require(pf.isFile) { "缺少自定义贴图缓存文件（${e.id}）" }

                    val refs = findDragonBonesRefs(sf, types, targetAp)
                    val texInfo = texByPid[refs.texObj.pathId]
                        ?: throw IllegalStateException("找不到目标 DragonBones Texture2D")
                    val customBmp = BitmapFactory.decodeFile(pf.absolutePath)
                        ?: throw IllegalStateException("解码自定义贴图失败")
                    try {
                        // Resize to original dimensions so DragonBones UV rects remain 100% aligned
                        val tw = if (texInfo.width > 0) texInfo.width else customBmp.width
                        val th = if (texInfo.height > 0) texInfo.height else customBmp.height
                        writeBitmapToTexture2D(texInfo, customBmp, tw, th, astcQuality = 10.0f)
                    } finally {
                        customBmp.recycle()
                    }
                }
                "nono_tex", "nono_swap" -> {
                    val pngFp = payload.optString("custom_png_path", "")
                    val texName = payload.optString("tex_name", "")
                    val pf = File(pngFp)
                    require(pf.isFile) { "缺少 NoNo 贴图缓存文件（${e.id}）" }

                    val directTex = allTex.firstOrNull { it.name.equals(texName, ignoreCase = true) }
                        ?: if (allTex.size == 1) allTex[0] else null

                    val customBmp = BitmapFactory.decodeFile(pf.absolutePath)
                        ?: throw IllegalStateException("解码 NoNo 贴图失败")
                    try {
                        if (directTex != null) {
                            val tw = if (directTex.width > 0) directTex.width else customBmp.width
                            val th = if (directTex.height > 0) directTex.height else customBmp.height
                            writeBitmapToTexture2D(directTex, customBmp, tw, th, astcQuality = 10.0f)
                        } else {
                            // SpriteAtlas fallback (e.g. art_ui_nono_chip packed in sactx-*)
                            nonoSpriteEdits[texName] = bitmapToStraightRgbaImage(customBmp)
                        }
                    } finally {
                        customBmp.recycle()
                    }
                }
            }
        }

        val finalRes = resOut.toByteArray()
        if (resNode != null) {
            resNode.data = finalRes
        } else if (finalRes.isNotEmpty()) {
            bundle.nodes.add(UnityFsBundle.DirNode(resFileName, 0, finalRes))
        }
        if (reps.isNotEmpty()) {
            mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, reps)
        }
        var packedBytes = UnityFsBundle.pack(bundle)
        if (nonoSpriteEdits.isNotEmpty()) {
            packedBytes = StyleBundlePatcher.patchSpritesOrTexturesInBundle(
                origBundleBytes = packedBytes,
                customItems = nonoSpriteEdits,
                fitMode = "stretch",
                astcQuality = 10.0f,
            )
        }

        val (nfh, nfc, nfs) = skinEngine.writePatchedCacheBundle(DEF_PKG, packedBytes)
        for (i in st.entries.indices) {
            val e = st.entries[i]
            if (e.pkg == DEF_PKG && e.bundleName == bname) {
                st.entries[i] = e.copy(origFhash = origRec.origFhash, newFhash = nfh)
            }
        }

        val upd = YooManifest.PatchUpdate(curB, nfh, nfc, nfs)
        if (deferManifest != null) {
            deferManifest.add(upd)
        } else {
            commitManifestPatches(DEF_PKG, defLm, listOf(upd))
        }
        return false
    }

    private fun bitmapToStraightRgbaImage(src: Bitmap): StyleBundlePatcher.RgbaImage {
        val argb = if (src.config != Bitmap.Config.ARGB_8888) {
            src.copy(Bitmap.Config.ARGB_8888, false)
        } else {
            src
        }
        val rgba = ByteArray(argb.width * argb.height * 4)
        argb.copyPixelsToBuffer(ByteBuffer.wrap(rgba))
        val wasPremul = argb.isPremultiplied
        val w = argb.width
        val h = argb.height
        if (argb !== src) argb.recycle()
        if (wasPremul) UnityFsBundle.unpremultiplyRgbaInPlace(rgba)
        return StyleBundlePatcher.RgbaImage(rgba, w, h)
    }

    private fun restoreBundleExactLocked(
        st: DressupState,
        pkg: String,
        bname: String,
        lm: AndroidSkinEngine.LoadedManifest,
        deferManifest: MutableList<YooManifest.PatchUpdate>?,
        log: (String) -> Unit,
    ): Boolean {
        val obKey = "$pkg:$bname"
        val ob = st.origBundles[obKey] ?: return false
        val curB = lm.parsed.bundleByName[bname]

        // Special coexistence check for `game_spine_mainpanel`
        if (pkg == DEF_PKG && bname == MAINPANEL_SPINE_BUNDLE && modesUsesMainpanelSpine() && curB != null) {
            val bakFile = File(ob.backupPath.ifBlank { backupFileFor(pkg, ob.origFhash).absolutePath })
            val curBytes = skinEngine.readBundleBytesOrApk(DEF_PKG, curB.fhash)
            if (bakFile.isFile && curBytes != null) {
                val origNono = runCatching {
                    StyleBundlePatcher.extractSpriteOrTextureRgba(bakFile.readBytes(), "nono")
                }.getOrNull()
                if (origNono != null) {
                    val patched = StyleBundlePatcher.patchSpritesOrTexturesInBundle(
                        origBundleBytes = curBytes,
                        customItems = mapOf("nono" to origNono),
                        fitMode = "stretch",
                        astcQuality = 10.0f,
                    )
                    val (nfh, nfc, nfs) = skinEngine.writePatchedCacheBundle(DEF_PKG, patched)
                    val upd = YooManifest.PatchUpdate(curB, nfh, nfc, nfs)
                    if (deferManifest != null) deferManifest.add(upd) else commitManifestPatches(DEF_PKG, lm, listOf(upd))
                    st.origBundles.remove(obKey)
                    log("[NoNo 还原] 已精确恢复大厅主界面大 NoNo（保留主页壁纸修改）")
                    return true
                }
            }
        }

        // Restore original pristine bytes into CacheBundleFiles if missing
        val bakFile = File(ob.backupPath.ifBlank { backupFileFor(pkg, ob.origFhash).absolutePath })
        val origRemoteData = skinEngine.remoteBundleDataPath(pkg, ob.origFhash)
        val origRemoteInfo = skinEngine.remoteBundleInfoPath(pkg, ob.origFhash)
        if (bakFile.isFile) {
            if (!skinEngine.bridge.exists(origRemoteData)) {
                skinEngine.bridge.writeBytes(origRemoteData, bakFile.readBytes())
            }
            if (!skinEngine.bridge.exists(origRemoteInfo)) {
                skinEngine.bridge.writeBytes(
                    origRemoteInfo,
                    YooManifest.buildCacheInfoBytes(ob.origFcrc, ob.origFsize),
                )
            }
        }

        if (curB != null && (curB.fhash != ob.origFhash || curB.fcrc != ob.origFcrc || curB.fsize != ob.origFsize)) {
            val upd = YooManifest.PatchUpdate(curB, ob.origFhash, ob.origFcrc, ob.origFsize)
            if (deferManifest != null) deferManifest.add(upd) else commitManifestPatches(pkg, lm, listOf(upd))
        }
        st.origBundles.remove(obKey)
        return true
    }

    // ------------------------------------------------------------------
    // Public Write API 1: Suit Swap & Cloth Part Swap / Custom Texture
    // ------------------------------------------------------------------
    private fun prepareClothSwapEntryLocked(
        st: DressupState,
        cat: DressupCatalog,
        defLm: AndroidSkinEngine.LoadedManifest,
        targetCidStr: String,
        sourceCidStr: String,
        groupId: String,
        log: (String) -> Unit,
    ): DressupActiveEntry {
        val tgtHit = cat.swfById[targetCidStr]
            ?: throw IllegalStateException("目标装扮 #$targetCidStr 在清单中没有 DragonBones 模型")
        val srcHit = cat.swfById[sourceCidStr]
            ?: throw IllegalStateException("来源装扮 #$sourceCidStr 在清单中没有 DragonBones 模型")

        val (tgtBname, tgtAp) = tgtHit
        val (srcBname, srcAp) = srcHit

        val srcBytes = readPristineSourceBundleBytesLocked(st, DEF_PKG, defLm, srcBname, log)
        val (srcDb, srcTa, srcPng) = extractDragonBonesSnapshot(srcBytes, srcAp.lowercase())

        val snapJsonObj = JSONObject().apply {
            put("db_json", srcDb)
            put("ta_json", srcTa)
        }
        val snapJsonFp = storeOpsFile("cloth_db_$sourceCidStr", snapJsonObj.toString().toByteArray(Charsets.UTF_8), ".json")
        val snapPngFp = storeOpsFile("cloth_tex_$sourceCidStr", srcPng, ".png")

        val tgtMeta = resolveClothMeta(cat, targetCidStr)
        val srcMeta = resolveClothMeta(cat, sourceCidStr)
        val payload = JSONObject().apply {
            put("target_asset_path", tgtAp)
            put("source_asset_path", srcAp)
            put("snapshot_json_path", snapJsonFp)
            put("snapshot_png_path", snapPngFp)
        }

        return DressupActiveEntry(
            id = "cloth_part:$targetCidStr",
            kind = "cloth_swap",
            groupId = groupId,
            pkg = DEF_PKG,
            bundleName = tgtBname,
            targetId = targetCidStr,
            sourceId = sourceCidStr,
            label = "${tgtMeta.name} (#$targetCidStr)",
            sourceDesc = "替换为 ${srcMeta.name} (#$sourceCidStr)",
            origFhash = "",
            newFhash = "",
            updatedAt = nowStr(),
            opPayloadJson = payload.toString(),
        )
    }

    /**
     * Swap all part-aligned DragonBones cloth pieces between [targetSuitId] and [sourceSuitId].
     */
    fun swapSuit(
        targetSuitId: Int,
        sourceSuitId: Int,
        log: (String) -> Unit = {},
    ): SuitSwapResult = synchronized(lock) {
        require(targetSuitId != sourceSuitId) { "目标套装与来源套装相同，无需互换" }
        ensureGameStopped(log)

        val cat = buildCatalog(forceRefresh = false, log = log)
        val tgtSuit = cat.suitsById[targetSuitId]
            ?: throw IllegalArgumentException("未在 suit.bytes 中找到目标套装 #$targetSuitId")
        val srcSuit = cat.suitsById[sourceSuitId]
            ?: throw IllegalArgumentException("未在 suit.bytes 中找到来源套装 #$sourceSuitId")

        fun groupByPart(clothIds: List<Int>): Map<String, List<Pair<Int, ParsedClothMeta>>> {
            val map = LinkedHashMap<String, MutableList<Pair<Int, ParsedClothMeta>>>()
            for (cid in clothIds) {
                val meta = resolveClothMeta(cat, cid.toString())
                val p = meta.part.ifBlank { "other" }
                map.getOrPut(p) { ArrayList() }.add(cid to meta)
            }
            return map
        }

        val tgtByPart = groupByPart(tgtSuit.clothIds)
        val srcByPart = groupByPart(srcSuit.clothIds)
        val allParts = (tgtByPart.keys + srcByPart.keys).sortedWith(
            compareBy({ PART_SORT_ORDER[it] ?: 50 }, { it })
        )

        val pairs = ArrayList<Triple<String, Pair<Int, ParsedClothMeta>, Pair<Int, ParsedClothMeta>>>()
        for (p in allParts) {
            val tList = tgtByPart[p].orEmpty()
            val sList = srcByPart[p].orEmpty()
            val cnt = minOf(tList.size, sList.size)
            for (i in 0 until cnt) {
                pairs.add(Triple(p, tList[i], sList[i]))
            }
        }
        require(pairs.isNotEmpty()) { "「${tgtSuit.name}」与「${srcSuit.name}」没有可对齐的共同部位" }

        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = true)
        val st = loadStateLocked()
        val groupId = "suit:$targetSuitId"
        val touchedBundles = LinkedHashSet<String>()
        val skipped = ArrayList<String>()
        var appliedCount = 0

        for ((part, tPair, sPair) in pairs) {
            val tcStr = tPair.first.toString()
            val scStr = sPair.first.toString()
            val pLabel = PART_LABELS[part] ?: part
            if (tcStr == scStr) {
                skipped.add("$pLabel：部件 ID 相同")
                continue
            }
            if (tcStr !in cat.swfById) {
                skipped.add("$pLabel(#$tcStr)：目标无 DragonBones 模型")
                continue
            }
            if (scStr !in cat.swfById) {
                skipped.add("$pLabel(#$scStr)：来源无 DragonBones 模型")
                continue
            }
            try {
                val entry = prepareClothSwapEntryLocked(st, cat, defLm, tcStr, scStr, groupId, log)
                st.entries.removeAll { it.id == entry.id }
                st.entries.add(entry)
                touchedBundles.add(entry.bundleName)
                appliedCount++
            } catch (e: Throwable) {
                skipped.add("$pLabel(#$tcStr)：${e.message}")
            }
        }

        if (appliedCount == 0) {
            throw IllegalStateException("未能替换任何套装部件：${skipped.joinToString("；")}")
        }

        val deferred = ArrayList<YooManifest.PatchUpdate>()
        for (bname in touchedBundles) {
            reapplyDefaultBundleLocked(st, bname, defLm, deferred, log)
        }
        commitManifestPatches(DEF_PKG, defLm, deferred)
        saveStateLocked(st)
        clearPreviewCache("suit_icon", targetSuitId.toString())

        log("[套装整套互换] 「${tgtSuit.name}」(#$targetSuitId) ← 「${srcSuit.name}」(#$sourceSuitId)：已替换 $appliedCount/${pairs.size} 个对齐部位")
        SuitSwapResult(
            groupId = groupId,
            targetSuitId = targetSuitId,
            targetSuitName = tgtSuit.name,
            sourceSuitId = sourceSuitId,
            sourceSuitName = srcSuit.name,
            appliedCount = appliedCount,
            matchedCount = pairs.size,
            skippedDetails = skipped,
            touchedBundles = touchedBundles.toList(),
        )
    }

    fun swapClothPart(
        targetClothId: Int,
        sourceClothId: Int,
        log: (String) -> Unit = {},
    ): DressupActiveEntry = synchronized(lock) {
        require(targetClothId != sourceClothId) { "目标部件与来源部件相同，无需替换" }
        ensureGameStopped(log)
        val cat = buildCatalog(forceRefresh = false, log = log)
        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = true)
        val st = loadStateLocked()

        val entry = prepareClothSwapEntryLocked(
            st, cat, defLm, targetClothId.toString(), sourceClothId.toString(), "", log
        )
        st.entries.removeAll { it.id == entry.id }
        st.entries.add(entry)
        reapplyDefaultBundleLocked(st, entry.bundleName, defLm, null, log)
        saveStateLocked(st)
        val finalEntry = st.entries.first { it.id == entry.id }
        log("[赛尔装扮] 已将 ${finalEntry.label} ${finalEntry.sourceDesc}")
        finalEntry
    }

    fun replaceClothTexture(
        targetClothId: Int,
        pngBytes: ByteArray,
        sourceName: String = "相册图片",
        log: (String) -> Unit = {},
    ): DressupActiveEntry = synchronized(lock) {
        ensureGameStopped(log)
        val cat = buildCatalog(forceRefresh = false, log = log)
        val tgtStr = targetClothId.toString()
        val (tgtBname, tgtAp) = cat.swfById[tgtStr]
            ?: throw IllegalArgumentException("目标装扮 #$tgtStr 没有 DragonBones 模型")

        val normPng = normalizeImageBytesToPng(pngBytes)
        val pngFp = storeOpsFile("cloth_custom_$tgtStr", normPng, ".png")
        val meta = resolveClothMeta(cat, tgtStr)
        val eid = "cloth_part:$tgtStr"

        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = true)
        val st = loadStateLocked()
        val payload = JSONObject().apply {
            put("target_asset_path", tgtAp)
            put("custom_png_path", pngFp)
        }
        val entry = DressupActiveEntry(
            id = eid,
            kind = "cloth_tex",
            groupId = "",
            pkg = DEF_PKG,
            bundleName = tgtBname,
            targetId = tgtStr,
            sourceId = "",
            label = "${meta.name} (#$tgtStr)",
            sourceDesc = "自定义贴图：$sourceName",
            origFhash = "",
            newFhash = "",
            updatedAt = nowStr(),
            opPayloadJson = payload.toString(),
        )
        st.entries.removeAll { it.id == eid }
        st.entries.add(entry)
        reapplyDefaultBundleLocked(st, tgtBname, defLm, null, log)
        saveStateLocked(st)
        clearPreviewCache("cloth_tex", tgtStr)
        val finalEntry = st.entries.first { it.id == eid }
        log("[赛尔装扮] 已替换 ${finalEntry.label} 贴图 ← $sourceName")
        finalEntry
    }

    // ------------------------------------------------------------------
    // Public Write API 2: Fly Mount Swap & Custom ASTC Texture Replace
    // ------------------------------------------------------------------
    fun swapFlyMount(
        targetId: String,
        sourceId: String,
        log: (String) -> Unit = {},
    ): DressupActiveEntry = synchronized(lock) {
        val tgtS = targetId.trim()
        val srcS = sourceId.trim()
        require(tgtS.isNotEmpty() && srcS.isNotEmpty()) { "目标与来源飞行坐骑 ID 不能为空" }
        require(tgtS != srcS) { "目标与来源飞行坐骑相同，无需互换" }
        ensureGameStopped(log)

        val cat = buildCatalog(forceRefresh = false, log = log)
        val (tgtBname, tgtAp) = cat.flyById[tgtS]
            ?: throw IllegalArgumentException("未找到目标飞行坐骑：$tgtS")
        val (srcBname, srcAp) = cat.flyById[srcS]
            ?: throw IllegalArgumentException("未找到来源飞行坐骑：$srcS")

        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = true)
        val st = loadStateLocked()

        val srcBytes = readPristineSourceBundleBytesLocked(st, DEF_PKG, defLm, srcBname, log)
        val (srcDb, srcTa, srcPng) = extractDragonBonesSnapshot(srcBytes, srcAp.lowercase())
        val snapJsonObj = JSONObject().apply {
            put("db_json", srcDb)
            put("ta_json", srcTa)
        }
        val snapJsonFp = storeOpsFile("fly_db_$srcS", snapJsonObj.toString().toByteArray(Charsets.UTF_8), ".json")
        val snapPngFp = storeOpsFile("fly_tex_$srcS", srcPng, ".png")

        val tgtName = resolveFlyName(cat, tgtS)
        val srcName = resolveFlyName(cat, srcS)
        val eid = "fly_mount:$tgtS"
        val payload = JSONObject().apply {
            put("target_asset_path", tgtAp)
            put("source_asset_path", srcAp)
            put("snapshot_json_path", snapJsonFp)
            put("snapshot_png_path", snapPngFp)
        }
        val entry = DressupActiveEntry(
            id = eid,
            kind = "fly_swap",
            groupId = "",
            pkg = DEF_PKG,
            bundleName = tgtBname,
            targetId = tgtS,
            sourceId = srcS,
            label = "飞行坐骑 · $tgtName (#$tgtS)",
            sourceDesc = "替换为 $srcName (#$srcS)",
            origFhash = "",
            newFhash = "",
            updatedAt = nowStr(),
            opPayloadJson = payload.toString(),
        )
        st.entries.removeAll { it.id == eid }
        st.entries.add(entry)
        reapplyDefaultBundleLocked(st, tgtBname, defLm, null, log)
        saveStateLocked(st)
        clearPreviewCache("fly_tex", tgtS)
        val finalEntry = st.entries.first { it.id == eid }
        log("[飞行坐骑] 已将 ${finalEntry.label} ${finalEntry.sourceDesc}")
        finalEntry
    }

    fun replaceFlyMountTexture(
        targetId: String,
        pngBytes: ByteArray,
        sourceName: String = "相册图片",
        log: (String) -> Unit = {},
    ): DressupActiveEntry = synchronized(lock) {
        val tgtS = targetId.trim()
        require(tgtS.isNotEmpty()) { "目标飞行坐骑 ID 不能为空" }
        ensureGameStopped(log)

        val cat = buildCatalog(forceRefresh = false, log = log)
        val (tgtBname, tgtAp) = cat.flyById[tgtS]
            ?: throw IllegalArgumentException("未找到目标飞行坐骑：$tgtS")

        val normPng = normalizeImageBytesToPng(pngBytes)
        val pngFp = storeOpsFile("fly_custom_$tgtS", normPng, ".png")
        val tgtName = resolveFlyName(cat, tgtS)
        val eid = "fly_mount:$tgtS"

        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = true)
        val st = loadStateLocked()
        val payload = JSONObject().apply {
            put("target_asset_path", tgtAp)
            put("custom_png_path", pngFp)
        }
        val entry = DressupActiveEntry(
            id = eid,
            kind = "fly_tex",
            groupId = "",
            pkg = DEF_PKG,
            bundleName = tgtBname,
            targetId = tgtS,
            sourceId = "",
            label = "飞行坐骑 · $tgtName (#$tgtS)",
            sourceDesc = "自定义贴图：$sourceName",
            origFhash = "",
            newFhash = "",
            updatedAt = nowStr(),
            opPayloadJson = payload.toString(),
        )
        st.entries.removeAll { it.id == eid }
        st.entries.add(entry)
        reapplyDefaultBundleLocked(st, tgtBname, defLm, null, log)
        saveStateLocked(st)
        clearPreviewCache("fly_tex", tgtS)
        val finalEntry = st.entries.first { it.id == eid }
        log("[飞行坐骑] 已替换 ${finalEntry.label} 贴图（保留原生 ASTC/RGBA32 格式）← $sourceName")
        finalEntry
    }

    // ------------------------------------------------------------------
    // Public Write API 3: Map Follow Pet 1:1 Swap (`FollowPackage`)
    // ------------------------------------------------------------------
    private fun retargetFollowBundleBytes(
        srcBytes: ByteArray,
        targetPid: String,
        targetBundleName: String,
    ): ByteArray {
        val bundle = UnityFsBundle.unpack(srcBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("来源跟随精灵包缺少 AssetBundle 对象")
        val ob = sf.objectBytes(abObj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)

        val (_, p1) = UnityFsBundle.readAlignedString(ob, 0)
        val preloadCnt = le.getInt(p1)
        val preloadEnd = p1 + 4 + preloadCnt * 12
        val contCnt = le.getInt(preloadEnd)
        require(contCnt > 0) { "来源跟随精灵包的 AssetBundle.m_Container 为空，无法重定位" }

        val targetPathLower = "assets/follows/$targetPid/$targetPid.follow.prefab".lowercase()
        var pos = preloadEnd + 4
        val entries = ArrayList<Pair<String, ByteArray>>(contCnt)
        var matchedFollowIdx = -1
        for (i in 0 until contCnt) {
            val (key, afterKey) = UnityFsBundle.readAlignedString(ob, pos)
            val info = ob.copyOfRange(afterKey, afterKey + 20)
            if (matchedFollowIdx < 0 && key.lowercase().endsWith(".follow.prefab")) {
                matchedFollowIdx = i
            }
            entries.add(key to info)
            pos = afterKey + 20
        }
        val replaceIdx = if (matchedFollowIdx >= 0) matchedFollowIdx else 0

        val out = ByteArrayOutputStream(ob.size + 128)
        writeAlignedString(out, targetBundleName)
        out.write(ob, p1, preloadEnd - p1)
        writeIntLE(out, entries.size)
        for (i in entries.indices) {
            val (k, info) = entries[i]
            writeAlignedString(out, if (i == replaceIdx) targetPathLower else k)
            out.write(info)
        }
        if (pos + 28 <= ob.size) {
            out.write(ob, pos, 24) // m_MainAsset (20B) + m_RuntimeCompatibility (4B)
            val (_, afterAbName) = UnityFsBundle.readAlignedString(ob, pos + 24)
            writeAlignedString(out, targetBundleName)
            if (afterAbName < ob.size) out.write(ob, afterAbName, ob.size - afterAbName)
        } else if (pos < ob.size) {
            out.write(ob, pos, ob.size - pos)
        }

        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, mapOf(abObj.pathId to out.toByteArray()))
        renameCabArchiveDeterministic(bundle, salt = "seerskin_follow_cab:$targetBundleName")
        return UnityFsBundle.pack(bundle)
    }

    private fun renameCabArchiveDeterministic(bundle: UnityFsBundle.Bundle, salt: String) {
        val mainNode = bundle.mainSerializedNode()
        val oldCab = mainNode.name
        if (!oldCab.startsWith("CAB-") || oldCab.length != 36) return
        val newCab = "CAB-" + YooManifest.computeMd5("$salt:$oldCab".toByteArray(Charsets.UTF_8))
        if (newCab.length != 36 || newCab == oldCab) return

        for (node in bundle.nodes) {
            if (node.name.contains(oldCab)) {
                node.name = node.name.replace(oldCab, newCab)
            }
        }
        val oldBytes = oldCab.toByteArray(Charsets.US_ASCII)
        val newBytes = newCab.toByteArray(Charsets.US_ASCII)
        val buf = mainNode.data
        val limit = buf.size - oldBytes.size
        var i = 0
        while (i <= limit) {
            if (buf[i] == oldBytes[0]) {
                var ok = true
                for (j in 1 until oldBytes.size) {
                    if (buf[i + j] != oldBytes[j]) {
                        ok = false
                        break
                    }
                }
                if (ok) {
                    System.arraycopy(newBytes, 0, buf, i, newBytes.size)
                    i += newBytes.size
                    continue
                }
            }
            i++
        }
    }

    fun swapFollowPet(
        targetPid: String,
        sourcePid: String,
        log: (String) -> Unit = {},
    ): DressupActiveEntry = synchronized(lock) {
        val tgtP = targetPid.trim()
        val srcP = sourcePid.trim()
        require(tgtP.isNotEmpty() && tgtP.all(Char::isDigit)) { "目标跟随精灵 ID 必须是纯数字：$targetPid" }
        require(srcP.isNotEmpty() && srcP.all(Char::isDigit)) { "来源跟随精灵 ID 必须是纯数字：$sourcePid" }
        require(tgtP != srcP) { "目标与来源跟随精灵相同，无需替换" }
        ensureGameStopped(log)

        val followLm = try {
            skinEngine.loadManifest(FOLLOW_PKG, forceRefresh = true)
        } catch (e: Throwable) {
            throw IllegalStateException("当前游戏目录未包含 FollowPackage：${e.message}", e)
        }

        val tgtBname = "ffollows_$tgtP"
        val srcBname = "ffollows_$srcP"
        val tgtB = followLm.parsed.bundleByName[tgtBname]
            ?: throw IllegalArgumentException("FollowPackage 清单中未找到目标跟随精灵：$tgtBname")
        if (!followLm.parsed.bundleByName.containsKey(srcBname)) {
            throw IllegalArgumentException("FollowPackage 清单中未找到来源跟随精灵：$srcBname")
        }

        val st = loadStateLocked()
        val obKey = "$FOLLOW_PKG:$tgtBname"
        val origRec = st.origBundles[obKey] ?: run {
            val remoteData = skinEngine.remoteBundleDataPath(FOLLOW_PKG, tgtB.fhash)
            val bak = if (skinEngine.bridge.exists(remoteData) || skinEngine.readBundleBytesOrApk(FOLLOW_PKG, tgtB.fhash) != null) {
                skinEngine.preserveOriginalBundle(FOLLOW_PKG, tgtB.fhash, remoteData)
            } else {
                backupFileFor(FOLLOW_PKG, tgtB.fhash)
            }
            OrigBundleRecord(
                pkg = FOLLOW_PKG,
                bundleName = tgtBname,
                origFhash = tgtB.fhash,
                origFcrc = tgtB.fcrc,
                origFsize = tgtB.fsize,
                backupPath = bak.absolutePath,
            ).also { st.origBundles[obKey] = it }
        }

        val srcBytes = readPristineSourceBundleBytesLocked(st, FOLLOW_PKG, followLm, srcBname, log)
        val patchedBytes = retargetFollowBundleBytes(srcBytes, tgtP, tgtBname)
        val (nfh, nfc, nfs) = skinEngine.writePatchedCacheBundle(FOLLOW_PKG, patchedBytes)
        commitManifestPatches(FOLLOW_PKG, followLm, listOf(YooManifest.PatchUpdate(tgtB, nfh, nfc, nfs)))

        val tgtName = getFollowPetName(tgtP)
        val srcName = getFollowPetName(srcP)
        val eid = "follow_pet:$tgtP"
        val entry = DressupActiveEntry(
            id = eid,
            kind = "follow_swap",
            groupId = "",
            pkg = FOLLOW_PKG,
            bundleName = tgtBname,
            targetId = tgtP,
            sourceId = srcP,
            label = "跟随精灵 · $tgtName (#$tgtP)",
            sourceDesc = "替换为 $srcName (#$srcP)",
            origFhash = origRec.origFhash,
            newFhash = nfh,
            updatedAt = nowStr(),
            opPayloadJson = JSONObject().put("source_bundle_name", srcBname).toString(),
        )
        st.entries.removeAll { it.id == eid }
        st.entries.add(entry)
        saveStateLocked(st)
        clearPreviewCache("follow_tex", tgtP)
        log("[大地图跟随精灵] 已将 $tgtBname ($tgtName) 替换为 $srcBname ($srcName) (${nfs / 1024} KB)")
        entry
    }

    // ------------------------------------------------------------------
    // Public Write API 4: NoNo Appearance Replace & 1:1 Swap
    // ------------------------------------------------------------------
    private fun resolveNonoTarget(targetKey: String, defManifest: YooManifest.ParsedManifest, cat: DressupCatalog): NonoTargetItem {
        val tk = when (targetKey.trim().lowercase()) {
            "nono", "mainpanel", "mainpanel_nono" -> "mainpanel_nono"
            else -> targetKey.trim()
        }
        return buildNonoTargets(cat, defManifest, emptySet(), DressupState())
            .firstOrNull { it.targetKey == tk }
            ?: throw IllegalArgumentException("未找到指定的 NoNo 外观目标：$targetKey")
    }

    fun replaceNonoTexture(
        targetKey: String,
        pngBytes: ByteArray,
        sourceName: String = "相册图片",
        log: (String) -> Unit = {},
    ): DressupActiveEntry = synchronized(lock) {
        ensureGameStopped(log)
        val cat = buildCatalog(forceRefresh = false, log = log)
        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = true)
        val nt = resolveNonoTarget(targetKey, defLm.parsed, cat)

        val normPng = normalizeImageBytesToPng(pngBytes)
        val pngFp = storeOpsFile("nono_custom_${nt.targetKey}", normPng, ".png")
        val eid = "nono:${nt.targetKey}"

        val st = loadStateLocked()
        val payload = JSONObject().apply {
            put("tex_name", nt.texName)
            put("custom_png_path", pngFp)
        }
        val entry = DressupActiveEntry(
            id = eid,
            kind = "nono_tex",
            groupId = "",
            pkg = DEF_PKG,
            bundleName = nt.bundleName,
            targetId = nt.targetKey,
            sourceId = "",
            label = nt.name,
            sourceDesc = "自定义贴图：$sourceName",
            origFhash = "",
            newFhash = "",
            updatedAt = nowStr(),
            opPayloadJson = payload.toString(),
        )
        st.entries.removeAll { it.id == eid }
        st.entries.add(entry)
        reapplyDefaultBundleLocked(st, nt.bundleName, defLm, null, log)
        saveStateLocked(st)
        clearPreviewCache("nono_tex", nt.targetKey)
        val finalEntry = st.entries.first { it.id == eid }
        log("[NoNo 外观] 已替换「${nt.name}」(${nt.bundleName}/${nt.texName}) ← $sourceName")
        finalEntry
    }

    fun swapNonoAppearance(
        targetKey: String,
        sourceKey: String,
        log: (String) -> Unit = {},
    ): DressupActiveEntry = synchronized(lock) {
        require(targetKey.trim() != sourceKey.trim()) { "目标与来源 NoNo 相同，无需互换" }
        ensureGameStopped(log)
        val cat = buildCatalog(forceRefresh = false, log = log)
        val defLm = skinEngine.loadManifest(DEF_PKG, forceRefresh = true)
        val tgt = resolveNonoTarget(targetKey, defLm.parsed, cat)
        val src = resolveNonoTarget(sourceKey, defLm.parsed, cat)

        val st = loadStateLocked()
        val srcBytes = readPristineSourceBundleBytesLocked(st, DEF_PKG, defLm, src.bundleName, log)
        val srcBmp = extractNamedSpriteOrTextureBitmap(srcBytes, src.texName, fallbackSingle = true, maxDim = 0)
            ?: throw IllegalStateException("无法从来源 NoNo「${src.name}」提取贴图")
        val pngBytes = try {
            val out = ByteArrayOutputStream()
            srcBmp.compress(Bitmap.CompressFormat.PNG, 100, out)
            out.toByteArray()
        } finally {
            srcBmp.recycle()
        }
        val pngFp = storeOpsFile("nono_swap_${src.targetKey}", pngBytes, ".png")
        val eid = "nono:${tgt.targetKey}"

        val payload = JSONObject().apply {
            put("tex_name", tgt.texName)
            put("custom_png_path", pngFp)
        }
        val entry = DressupActiveEntry(
            id = eid,
            kind = "nono_swap",
            groupId = "",
            pkg = DEF_PKG,
            bundleName = tgt.bundleName,
            targetId = tgt.targetKey,
            sourceId = src.targetKey,
            label = tgt.name,
            sourceDesc = "替换为 ${src.name}",
            origFhash = "",
            newFhash = "",
            updatedAt = nowStr(),
            opPayloadJson = payload.toString(),
        )
        st.entries.removeAll { it.id == eid }
        st.entries.add(entry)
        reapplyDefaultBundleLocked(st, tgt.bundleName, defLm, null, log)
        saveStateLocked(st)
        clearPreviewCache("nono_tex", tgt.targetKey)
        val finalEntry = st.entries.first { it.id == eid }
        log("[NoNo 外观] 已将「${tgt.name}」替换为「${src.name}」")
        finalEntry
    }

    // ------------------------------------------------------------------
    // Public Restore APIs (Single Entry / Suit Group / Full Byte-Exact Restore)
    // ------------------------------------------------------------------
    fun restoreEntry(entryId: String, log: (String) -> Unit = {}): Boolean = synchronized(lock) {
        val eid = entryId.trim()
        if (eid.isEmpty()) return@synchronized false
        ensureGameStopped(log)

        val st = loadStateLocked()
        val removed = st.entries.filter { it.id == eid || (it.groupId.isNotEmpty() && it.groupId == eid) }
        if (removed.isEmpty()) return@synchronized false

        val removedIds = removed.map { it.id }.toSet()
        st.entries.removeAll { it.id in removedIds }

        val affectedByPkg = LinkedHashMap<String, MutableSet<String>>()
        for (e in removed) {
            if (e.bundleName.isNotBlank()) {
                affectedByPkg.getOrPut(e.pkg) { LinkedHashSet() }.add(e.bundleName)
            }
        }

        for ((pkg, bnames) in affectedByPkg) {
            val lm = runCatching { skinEngine.loadManifest(pkg, forceRefresh = true) }.getOrNull() ?: continue
            val deferred = ArrayList<YooManifest.PatchUpdate>()
            for (bname in bnames) {
                if (pkg == DEF_PKG) {
                    reapplyDefaultBundleLocked(st, bname, lm, deferred, log)
                } else {
                    restoreBundleExactLocked(st, pkg, bname, lm, deferred, log)
                }
            }
            commitManifestPatches(pkg, lm, deferred)
        }

        saveStateLocked(st)
        clearPreviewCache()
        log("[赛尔装扮] 已还原 $eid（移除 ${removed.size} 条修改）")
        true
    }

    fun restoreAll(log: (String) -> Unit = {}): Int = synchronized(lock) {
        ensureGameStopped(log)
        val st = loadStateLocked()
        val removedCount = st.entries.size
        val touchedByPkg = LinkedHashMap<String, MutableSet<String>>()

        for (e in st.entries) {
            if (e.bundleName.isNotBlank()) {
                touchedByPkg.getOrPut(e.pkg) { LinkedHashSet() }.add(e.bundleName)
            }
        }
        for (ob in st.origBundles.values) {
            if (ob.bundleName.isNotBlank()) {
                touchedByPkg.getOrPut(ob.pkg) { LinkedHashSet() }.add(ob.bundleName)
            }
        }

        st.entries.clear()
        var restoredBundles = 0
        for ((pkg, bnames) in touchedByPkg) {
            val lm = runCatching { skinEngine.loadManifest(pkg, forceRefresh = true) }.getOrNull() ?: continue
            val deferred = ArrayList<YooManifest.PatchUpdate>()
            for (bname in bnames) {
                if (restoreBundleExactLocked(st, pkg, bname, lm, deferred, log)) {
                    restoredBundles++
                }
            }
            commitManifestPatches(pkg, lm, deferred)
        }
        st.origBundles.clear()
        saveStateLocked(st)
        clearPreviewCache()
        log("[赛尔装扮] 已一键全部还原：共恢复 $removedCount 条记录、$restoredBundles 个资源包")
        removedCount
    }

    // ------------------------------------------------------------------
    // Low-level Helpers
    // ------------------------------------------------------------------
    private fun normalizeImageBytesToPng(rawImageBytes: ByteArray): ByteArray {
        val bmp = BitmapFactory.decodeByteArray(rawImageBytes, 0, rawImageBytes.size)
            ?: throw IllegalArgumentException("无法解析所选图片，请选择有效的 PNG / JPG / WebP 图片")
        return try {
            val out = ByteArrayOutputStream()
            bmp.compress(Bitmap.CompressFormat.PNG, 100, out)
            out.toByteArray()
        } finally {
            bmp.recycle()
        }
    }

    private fun writeIntLE(out: ByteArrayOutputStream, v: Int) {
        out.write(v and 0xFF)
        out.write((v ushr 8) and 0xFF)
        out.write((v ushr 16) and 0xFF)
        out.write((v ushr 24) and 0xFF)
    }

    private fun writeAlignedString(out: ByteArrayOutputStream, s: String) {
        val bytes = s.toByteArray(Charsets.UTF_8)
        writeIntLE(out, bytes.size)
        out.write(bytes)
        val pad = ((bytes.size + 3) and 3.inv()) - bytes.size
        if (pad > 0) out.write(ByteArray(pad))
    }
}
