package com.minakami.seerskin.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import com.minakami.seerskin.storage.StorageBridge
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.nio.ByteBuffer
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.Semaphore
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.zip.ZipFile

/**
 * Full-featured Android skin engine v1.1.0:
 *  - Local live catalog from ConfigPackage/monsters.bytes (6,500+ pets + Transform & modelKind auto-detection)
 *  - Free pet swap + dual-form linked swap + 200x200 ASTC_6x6 head sync
 *  - SkillTimeline Spine 4.0 detection, 10 pet videos lossless speed-up (0.25x-10x) & MP4 replace
 *  - Full SkillTimeline acceleration (m_InfiniteClip, m_StreamedClip, FixedLength) to eliminate post-video stall
 *  - Cross-arch multi-form special call (4950 -> 1400871) with atomic Effects routing alias injection
 *  - Built-in author-made Nailong delta-patch synthesis (4K/8K ASTC_5x5 + head)
 *  - Custom gallery PNG head injection & custom atlas PNG import/export
 *  - Live active-status inspection, one-tap reload & byte-exact restore
 */
class AndroidSkinEngine(
    private val context: Context,
    val bridge: StorageBridge,
) {
    companion object {
        const val PET_PKG = "PetAnimPackage"
        const val HEAD_PKG = "DefaultPackage"
        const val CONFIG_PKG = "ConfigPackage"
        const val ANDROID_CDN_ROOT = "https://newseer.61.com/Assets/Android"
        private const val PET_PREFAB_FMT = "assets/pets/%s.prefab"
        private const val HEAD_ASSET_FMT = "assets/art/ui/assets/pet/head/%s.png"
        private const val SKILLTIMELINE_SPINE_PREFIX = "pskilltimeline_spines_"
        private const val SKILLTIMELINE_VIDEO_PREFIX = "pskilltimeline_videos_"
        private const val GAME_VIDEO_PREFIX = "pgame_videos_"
        private const val SHARE_SKILLTIMELINE_VIDEO_FMT = "defaultpackage_share_assets_skilltimeline_videos_%s.bundle"
        private const val CONFIG_MONSTERS_PATH = "assets/game/configs/bytes/monsters.bytes"
        private const val CONFIG_POLY_PATH = "assets/game/configs/bytes/pet_skin_poly.bytes"
        const val EMPTY_SHELL_MAX_BYTES = 16384L

        val SPECIAL_MODEL_NOTES: Map<String, String> = mapOf(
            "2900500" to "疑似混元天尊废案（未实装变形皮肤建模）",
            "15823" to "疑似奥菲利娅剧情立绘（独立活动包）",
            "5357" to "旧圣雷（圣霆雷伊 / 雷伊废案）",
            "5525" to "疑似卡修斯废案",
            "5528" to "疑似布莱克废案",
            "15003" to "疑似机械塔克林剧情废案（独立旧建模）",
            "9999" to "初代经典雷伊 / 2009 原版纪念建模",
            "13311" to "圣光灵神 SP（特殊形态）",
            "5818" to "绝版剧情对决建模（怒雷神裁·雷伊）",
            "5819" to "绝版剧情对决建模（灭战神决·盖亚）",
            "5826" to "绝版剧情建模（至高真神）",
            "5830" to "绝版剧情对决建模（宿命的对决·雷伊）",
            "5831" to "绝版剧情对决建模（宿命的对决·盖亚）",
            "15767" to "官服号段错位旧包（实为 #1400573 黑猫惊魂·佩特菲德皮肤动画，非帕斯裟帝）",
            "15794" to "官服号段错位旧包（仅129帧待机展示建模；真正卡布达巨人在 #5794 / #11400768）",
            "15795" to "官服号段错位旧包（实为 #1400390 墨影星魂皮肤动画，非神裁·雷伊）",
            "15796" to "官服号段错位旧包（早年测试皮肤建模，非神决·盖亚）",
            "15818" to "官服号段错位旧包（实为 #1400612 布蕾里克皮肤动画；真正怒雷神裁·雷伊在 #5818）",
            "15819" to "官服号段错位旧包（早年测试皮肤建模；真正灭战神决·盖亚在 #5819）",
            "15820" to "官服号段错位旧包（带专属技能序列的红袍BOSS建模，非星光·纳多雷）",
            "15821" to "官服号段错位旧包（同批81帧蓝底座建模，疑似王之查尔顿，非巡航赛尔）",
            "15822" to "81帧蓝底座迷你建模（超算鲁比克同批活动底座）",
            "15824" to "81帧蓝底座迷你建模（对神兵器肯扎特同批活动底座）",
            "15825" to "81帧蓝底座迷你建模（镇魂约凡撒同批活动底座；原版剧情建模在 #5825）",
            "15827" to "81帧蓝底座迷你建模（命运玛酷索同批活动底座）",
        )

        fun shouldUseCleanBackupForSwapSource(existingKind: String?): Boolean = existingKind == "swap"

        fun statusKey(targetPid: String, isVideo: Boolean): String =
            if (isVideo) "$targetPid::video" else targetPid

        internal fun parsePetIdList(raw: String): List<String> {
            val out = ArrayList<String>()
            val tokens = raw.trim().split(Regex("[\\s,，;；/]+"))
            for (tok in tokens) {
                if (tok.isEmpty()) continue
                require(tok.all { it.isDigit() }) { "非法的精灵序号：$tok（请输入纯数字，多个序号用逗号或空格分隔）" }
                if (tok !in out) out.add(tok)
            }
            return out
        }

        /**
         * Build full v1.2.1 catalog items matching PC v1.4.5 rules 1:1 (reverse naming,
         * empty-shell detection, UI flypet/config-only classification, real_id conflict, avatar rules).
         */
        fun buildCatalogItems(
            monsters: Map<Int, ConfigTables.MonsterEntry>,
            petManifest: YooManifest.ParsedManifest,
            cachedPetHashes: Set<String>,
            headManifest: YooManifest.ParsedManifest? = null,
            cachedHeadHashes: Set<String> = emptySet(),
        ): List<PetCatalogItem> {
            val transformParent = HashMap<Int, ConfigTables.MonsterEntry>()
            for (ent in monsters.values) {
                if (ent.transform > 0) {
                    transformParent[ent.transform] = ent
                }
            }

            val petIdsInAnim = HashSet<Int>()
            for ((apath, _) in petManifest.assets) {
                val low = apath.lowercase()
                if (low.startsWith("assets/pets/") && low.endsWith(".prefab")) {
                    val stem = low.removePrefix("assets/pets/").removeSuffix(".prefab")
                    val pidInt = stem.toIntOrNull()
                    if (pidInt != null) petIdsInAnim.add(pidInt)
                }
            }

            val cachedPpetsIds = HashSet<String>()
            val cachedSpineIds = HashSet<String>()
            val tlSpineBundles = HashMap<String, YooManifest.BundleRecord>()
            for (b in petManifest.bundles) {
                if (b.name.startsWith(SKILLTIMELINE_SPINE_PREFIX)) {
                    val sid = b.name.removePrefix(SKILLTIMELINE_SPINE_PREFIX)
                    val sidInt = sid.toIntOrNull()
                    if (sidInt != null && sidInt > 0) {
                        petIdsInAnim.add(sidInt)
                        tlSpineBundles[sid] = b
                        if (b.fhash in cachedPetHashes) {
                            cachedSpineIds.add(sid)
                        }
                    }
                } else if (b.name.startsWith("ppets_") && b.fhash in cachedPetHashes) {
                    cachedPpetsIds.add(b.name.removePrefix("ppets_"))
                }
            }

            val headExistsCache = HashMap<Int, Boolean>()
            fun hasCachedHead(targetPid: Int): Boolean {
                if (targetPid <= 0 || headManifest == null) return false
                headExistsCache[targetPid]?.let { return it }
                val hh = headManifest.findAsset(HEAD_ASSET_FMT.format(targetPid.toString()))
                val ok = hh != null && hh.second.fhash in cachedHeadHashes
                headExistsCache[targetPid] = ok
                return ok
            }

            val allIds = (monsters.keys + petIdsInAnim).toSortedSet()
            val items = ArrayList<PetCatalogItem>(allIds.size)

            for (pid in allIds) {
                val pidS = pid.toString()
                val ent = monsters[pid]
                val parentEnt = transformParent[pid] ?: when {
                    pid in 290_000_000 until 300_000_000 -> monsters[pid - 290_000_000]
                    else -> null
                }

                val displayName = when {
                    ent != null -> ent.name
                    parentEnt != null -> "${parentEnt.name}（变形后）"
                    else -> {
                        val basePlus = monsters[pid + 10000]
                        val baseMinus = if (pid > 10000) monsters[pid - 10000] else null
                        val baseAlt = when {
                            pid in 11_400_000 until 11_500_000 -> monsters[pid - 10_000_000]
                            pid in 1_900_000 until 2_000_000 -> monsters[pid - 500_000]
                            pid in 2_900_000 until 3_000_000 -> monsters[pid - 1_500_000]?.takeIf { it.transform > 0 }
                            pid in 190_000_000 until 200_000_000 -> monsters[pid - 190_000_000]
                            pid in 14_000_000 until 15_000_000 -> monsters[pid / 10] ?: monsters[pid - 14_000_000]
                            else -> null
                        }
                        when {
                            basePlus != null -> basePlus.name
                            baseMinus != null -> "${baseMinus.name}（特殊/SP）"
                            baseAlt != null -> "${baseAlt.name}（特殊建模）"
                            else -> "特殊模型 #$pidS"
                        }
                    }
                }

                val pHit = petManifest.findAsset(PET_PREFAB_FMT.format(pidS))
                val tlBundle = tlSpineBundles[pidS]
                val hasPpetsModel = pHit != null && pHit.second.fhash in cachedPetHashes
                val hasTlSpineCached = pidS in cachedSpineIds
                val hasModel = hasPpetsModel || hasTlSpineCached
                val realId = ent?.realId ?: 0

                val hasAnim = when {
                    pHit != null -> pHit.second.fsize > EMPTY_SHELL_MAX_BYTES
                    tlBundle != null -> true
                    realId > 0 -> {
                        val rHit = petManifest.findAsset(PET_PREFAB_FMT.format(realId.toString()))
                        rHit != null && rHit.second.fsize > EMPTY_SHELL_MAX_BYTES
                    }
                    else -> false
                }
                val isEmptyShell = (pHit != null) && !hasAnim
                val bundleFsize = pHit?.second?.fsize ?: tlBundle?.fsize ?: 0L
                var migratedTo = ""
                if (isEmptyShell && pid < 10000) {
                    val m10 = petManifest.findAsset(PET_PREFAB_FMT.format((pid + 10000).toString()))
                    if (m10 != null && m10.second.fsize > EMPTY_SHELL_MAX_BYTES) {
                        migratedTo = (pid + 10000).toString()
                    }
                }

                val modelKind = when {
                    hasPpetsModel -> "ppets"
                    hasTlSpineCached -> "skilltimeline"
                    realId > 0 && realId.toString() in cachedPpetsIds -> "real_id"
                    realId > 0 && realId.toString() in cachedSpineIds -> "real_id"
                    else -> "uncached"
                }

                // Verified F-end pure-vector SWF scope (100% HTTP 200 & 0 bitmap-heavy, synced with PC v1.5.2):
                // Only legacy special/scrapped models in 5001..5599 and 15001..15599 (excluding 404s 5146/15036/15498)
                // suffer from low-res/black-face Unity auto-ports while having true pure-vector F-end SWFs.
                val isLegacyVecRange = (pid in 5001..5599) || (pid in 15001..15599)
                val isFend404 = pid == 5146 || pid == 15036 || pid == 15498
                val canFlashRevive = isEmptyShell && migratedTo.isEmpty() && pid in 5001..5599 && !isFend404
                val canFlashRemaster = (pHit != null) && hasAnim && !isEmptyShell &&
                    modelKind != "skilltimeline" && isLegacyVecRange && !isFend404
                val remasterRecommended = canFlashRemaster

                val hasHead = hasCachedHead(pid)
                val realIdName = if (realId > 0) (monsters[realId]?.name ?: "") else ""
                val hasRealIdConflict = hasModel && realId > 0 && realId != pid

                val isUiFlypet = headManifest != null && (
                    headManifest.findAsset("assets/art/ui/assets/flypet/$pidS.png") != null ||
                        headManifest.findAsset("assets/art/ui/assets/flypetani/$pidS/skeleton_data.asset") != null
                    )

                val isUnlistedAnim = (ent == null && parentEnt == null)
                val isUniqueEventBoss = (pid in 10000 until 20000 && ent != null && pHit != null)
                val isSpecialModel = (pid in 5001..6000) || isUnlistedAnim || isUniqueEventBoss

                val hasTlBundle = listOf(
                    SKILLTIMELINE_SPINE_PREFIX,
                    SKILLTIMELINE_VIDEO_PREFIX,
                    GAME_VIDEO_PREFIX,
                ).any { pfx ->
                    petManifest.bundleByName.containsKey("$pfx$pidS") ||
                        petManifest.bundleByName.containsKey("$pfx$pidS.bundle")
                }
                val isConfigOnly = (ent != null) && !isSpecialModel && !isUiFlypet &&
                    pHit == null && !hasTlBundle && realId == 0

                val specialGroup = when {
                    !isSpecialModel -> ""
                    pid in 5001..6000 -> when {
                        listOf("对决", "神裁", "神决", "至高真神").any { it in displayName } -> "duel"
                        listOf("幻影", "分身", "真身", "暗黑", "倒影", "黑影", "之影").any { it in displayName } -> "shadow"
                        else -> "5000"
                    }
                    else -> "10000"
                }

                val kindTag = when {
                    pid in 1_400_000 until 1_500_000 && parentEnt == null -> "skin"
                    parentEnt != null -> "transform"
                    isSpecialModel -> "special"
                    pid in 10000 until 20000 && ent != null -> "boss"
                    else -> ""
                }

                val (avatarKind, avatarPid) = if (isSpecialModel) {
                    when {
                        hasAnim && hasModel -> "model_thumb" to pidS
                        !hasAnim -> "no_anim" to ""
                        else -> "uncached" to ""
                    }
                } else {
                    when {
                        hasHead -> "head" to pidS
                        hasModel && hasAnim -> "model_thumb" to pidS
                        realId > 0 && hasCachedHead(realId) -> "head_real" to realId.toString()
                        parentEnt != null && hasCachedHead(parentEnt.petId) -> "head_real" to parentEnt.petId.toString()
                        else -> "none" to ""
                    }
                }

                items.add(
                    PetCatalogItem(
                        id = pidS,
                        name = displayName,
                        transform = ent?.transform ?: 0,
                        isSkinRange = (kindTag == "skin"),
                        cached = hasModel || modelKind == "skilltimeline",
                        modelKind = modelKind,
                        realId = realId,
                        realIdName = realIdName,
                        baseFormId = parentEnt?.petId?.toString() ?: "",
                        hasHead = hasHead,
                        hasAnim = hasAnim,
                        isEmptyShell = isEmptyShell,
                        isSpecialModel = isSpecialModel,
                        specialGroup = specialGroup,
                        kindTag = kindTag,
                        hasRealIdConflict = hasRealIdConflict,
                        isConfigOnly = isConfigOnly,
                        isUiFlypet = isUiFlypet,
                        avatarKind = avatarKind,
                        avatarPid = avatarPid,
                        specialNote = SPECIAL_MODEL_NOTES[pidS].orEmpty(),
                        bundleFsize = bundleFsize,
                        migratedTo = migratedTo,
                        canFlashRevive = canFlashRevive,
                        canFlashRemaster = canFlashRemaster,
                        remasterRecommended = remasterRecommended,
                    )
                )
            }

            items.sortBy { it.id.toLongOrNull() ?: Long.MAX_VALUE }
            return items
        }

        fun filterAndSortCatalog(
            items: List<PetCatalogItem>,
            query: String,
            filterMode: String,
            specialSubFilter: String = "all",
            descOrder: Boolean = true,
        ): Pair<List<PetCatalogItem>, SpecialCounts> {
            var spAll = 0
            var sp5000 = 0
            var sp10000 = 0
            var spDuel = 0
            var spShadow = 0
            var spNoAnim = 0
            for (it in items) {
                if (!it.isSpecialModel) continue
                if (!it.hasAnim) {
                    spNoAnim++
                    continue
                }
                spAll++
                val pidI = it.id.toIntOrNull() ?: 0
                if (pidI in 5001..6000) sp5000++
                when (it.specialGroup) {
                    "10000" -> sp10000++
                    "duel" -> spDuel++
                    "shadow" -> spShadow++
                }
            }
            val counts = SpecialCounts(spAll, sp5000, sp10000, spDuel, spShadow, spNoAnim)

            val q = query.trim().lowercase()
            val out = ArrayList<PetCatalogItem>()
            for (it in items) {
                val matchFilter = when (filterMode) {
                    "cached" -> it.cached
                    "uncached" -> !it.cached && it.modelKind != "real_id" &&
                        !it.isEmptyShell && !it.isConfigOnly && !it.isUiFlypet &&
                        !(it.realId > 0 && !it.isSpecialModel)
                    "spine" -> it.modelKind == "skilltimeline"
                    "skin" -> it.kindTag == "skin"
                    "transform" -> it.transform > 0 || it.baseFormId.isNotEmpty()
                    "boss" -> it.kindTag == "boss"
                    "real_id" -> it.modelKind == "real_id" ||
                        (it.realId > 0 && !it.cached && !it.isSpecialModel)
                    "ui_flypet" -> it.isUiFlypet
                    "config_only" -> it.isConfigOnly
                    "noanim" -> it.isEmptyShell
                    "special" -> {
                        if (!it.isSpecialModel) {
                            false
                        } else if (specialSubFilter == "noanim") {
                            !it.hasAnim
                        } else if (!it.hasAnim) {
                            false
                        } else {
                            when (specialSubFilter) {
                                "5000" -> (it.id.toIntOrNull() ?: 0) in 5001..6000
                                "10000", "duel", "shadow" -> it.specialGroup == specialSubFilter
                                else -> true
                            }
                        }
                    }
                    else -> true
                }
                if (!matchFilter) continue
                if (q.isNotEmpty()) {
                    val ridStr = if (it.realId > 0) it.realId.toString() else ""
                    if (
                        q !in it.id &&
                        q !in it.name.lowercase() &&
                        q != ridStr &&
                        q !in it.specialNote.lowercase()
                    ) {
                        continue
                    }
                }
                out.add(it)
            }
            if (descOrder) out.reverse()
            return out to counts
        }
    }

    data class SpecialCounts(
        val all: Int = 0,
        val range5000: Int = 0,
        val range10000: Int = 0,
        val duel: Int = 0,
        val shadow: Int = 0,
        val noanim: Int = 0,
    )

    data class PetCatalogItem(
        val id: String,
        val name: String,
        val transform: Int,
        val isSkinRange: Boolean,
        val cached: Boolean,
        val modelKind: String = if (cached) "ppets" else "uncached", // ppets | skilltimeline | real_id | uncached
        val realId: Int = 0,
        val realIdName: String = "",
        val baseFormId: String = "",
        val hasHead: Boolean = false,
        val hasAnim: Boolean = true,
        val isEmptyShell: Boolean = false,
        val isSpecialModel: Boolean = false,
        val specialGroup: String = "",
        val kindTag: String = "",
        val hasRealIdConflict: Boolean = false,
        val isConfigOnly: Boolean = false,
        val isUiFlypet: Boolean = false,
        val avatarKind: String = "none",
        val avatarPid: String = "",
        val specialNote: String = "",
        val bundleFsize: Long = 0L,
        val migratedTo: String = "",
        val canFlashRevive: Boolean = false,
        val canFlashRemaster: Boolean = false,
        val remasterRecommended: Boolean = false,
    )

    data class PetVideoItem(
        val pid: String,
        val name: String,
        val bundleName: String,
        val kind: String, // skilltimeline | game_video
        val cached: Boolean,
        val shareCached: Boolean = false,
        val hasTimeline: Boolean,
        val isModified: Boolean,
        val speed: Double,
        val width: Int,
        val height: Int,
        val fps: Double,
        val durationSec: Double,
        val sizeBytes: Long,
        val reencoded: Boolean = false,
    )

    data class PetVideoPreviewInfo(
        val pid: String,
        val kind: String, // skilltimeline | game_video
        val cached: Boolean,
        val sizeBytes: Long,
        val mp4File: File? = null,
        val width: Int = 0,
        val height: Int = 0,
        val durationSec: Double = 0.0,
        val speed: Double = 1.0,
    )

    data class SpecialCacheSummary(
        val totalAnimCount: Int,
        val cachedCount: Int,
        val uncachedPids: List<String>,
        val uncachedBytes: Long,
    )

    data class BuiltinSkinItem(
        val id: String,
        val pid: String,
        val title: String,
        val petName: String,
        val author: String,
        val tags: List<String>,
        val desc: String,
        val texName: String,
        val patchCount: Int,
        val cached: Boolean,
    )

    data class ActiveSwapRecord(
        val pkg: String,
        val targetPid: String,
        val skinLabel: String,
        val kind: String,
        val bundleName: String,
        val origFhash: String,
        val origFcrc: String,
        val origFsize: Long,
        val newFhash: String,
        val backupPath: String,
        val time: String,
        val extraJson: String = "",
    )

    data class LiveStatus(
        val live: Boolean,
        val reason: String,
    )

    data class AvatarSourceCandidates(
        val officialHead: Bitmap?,
        val officialLabel: String,
        val modelFullBmp: Bitmap?,
        val modelLabel: String,
        val currentHead: Bitmap?,
    )

    data class PetSkillItem(
        val id: Int,
        val name: String,
        val category: Int,
        val categoryLabel: String,
        val power: Int,
        val isFifth: Boolean,
    )

    data class PetSkillProfile(
        val petId: String,
        val petName: String,
        val ownerMonId: Int,
        val fifthSkillIds: List<Int>,
        val skills: List<PetSkillItem>,
    )

    private data class ReusedSkinRef(
        val skinPid: Int,
        val skinName: String,
        val ownerMonId: Int,
        val ownerMonName: String,
    )

    private data class CachedSkillsDb(
        val cfgHash: String,
        val moves: Map<Int, ConfigTables.MoveInfo>,
        val hideMoves: Map<Int, List<Int>>,
        val monsters: Map<Int, ConfigTables.MonsterEntry>,
        val skinToMon: Map<Int, Int>,
        val skinNames: Map<Int, String>,
        val reusedBy: Map<Int, List<ReusedSkinRef>>,
    )

    private val dataRoot: File by lazy { File(context.filesDir, "userdata").apply { mkdirs() } }
    private val backupDir: File by lazy { File(dataRoot, "backup/original_bundles").apply { mkdirs() } }
    private val headCacheDir: File by lazy { File(dataRoot, "head_cache").apply { mkdirs() } }
    private val activeSwapsFile: File by lazy { File(dataRoot, "active_swaps.json") }
    private val lock = Any()

    private var cachedCatalog: List<PetCatalogItem> = emptyList()
    private var cachedCatalogById: Map<String, PetCatalogItem> = emptyMap()
    private var cachedNameMap: Map<String, String> = emptyMap()
    private var cachedRealIdMap: Map<String, Int> = emptyMap()
    private var cachedSkillsDb: CachedSkillsDb? = null
    private val videoMetaCache = HashMap<String, SkillTimelinePatcher.VideoClipMeta>()
    private val thumbRenderSemaphore = Semaphore(1)
    private val avatarMemCache = LruCache<String, Bitmap>(64)

    private data class ManifestCacheEntry(
        val version: String,
        val hashMd5: String,
        val loadedAtMs: Long,
        val manifest: LoadedManifest,
    )

    private data class ApkHashesCacheEntry(
        val signature: String,
        val hashes: Set<String>,
    )

    private val manifestCache = ConcurrentHashMap<String, ManifestCacheEntry>()
    private val apkHashesCache = ConcurrentHashMap<String, ApkHashesCacheEntry>()

    fun invalidateManifestCache(pkg: String? = null) {
        if (pkg == null) {
            manifestCache.clear()
        } else {
            manifestCache.remove(pkg)
        }
    }

    private fun nowStr(): String =
        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())

    private fun cleanPid(pid: String): String {
        val s = pid.trim()
        require(s.isNotEmpty() && s.all { it.isDigit() }) { "无效的精灵序号：$pid" }
        return s
    }

    // ------------------------------------------------------------------
    // Manifest & Backup Helpers
    // ------------------------------------------------------------------
    data class LoadedManifest(
        val version: String,
        val bytesPath: String,
        val hashPath: String,
        val raw: ByteArray,
        val parsed: YooManifest.ParsedManifest,
    )

    fun loadManifest(pkg: String, forceRefresh: Boolean = false): LoadedManifest {
        val now = System.currentTimeMillis()
        val cached = if (!forceRefresh) manifestCache[pkg] else null
        // 2.5s fast window: scrolling thumbnails or adjacent catalog tabs reuse parsed manifest with 0 IPC
        if (cached != null && (now - cached.loadedAtMs) < 2_500L) {
            return cached.manifest
        }

        val mdir = "${StorageBridge.YOO_ROOT}/$pkg/ManifestFiles"
        val verPath = "$mdir/PackageManifest_$pkg.version"
        val ver = String(bridge.readBytes(verPath), Charsets.UTF_8).trim()
        val bytesPath = "$mdir/PackageManifest_${pkg}_$ver.bytes"
        val hashPath = "$mdir/PackageManifest_${pkg}_$ver.hash"

        if (cached != null && cached.version == ver) {
            val remoteHash = runCatching { String(bridge.readBytes(hashPath), Charsets.US_ASCII).trim() }.getOrDefault("")
            if (remoteHash.isNotEmpty() && remoteHash.equals(cached.hashMd5, ignoreCase = true)) {
                manifestCache[pkg] = cached.copy(loadedAtMs = now)
                return cached.manifest
            }
        }

        val raw = bridge.readBytes(bytesPath)
        val parsed = YooManifest.parse(raw)
        val lm = LoadedManifest(ver, bytesPath, hashPath, raw, parsed)
        val md5 = YooManifest.computeMd5(raw)
        manifestCache[pkg] = ManifestCacheEntry(ver, md5, now, lm)
        return lm
    }

    internal fun remoteBundleDataPath(pkg: String, fhash: String): String =
        "${StorageBridge.YOO_ROOT}/$pkg/CacheBundleFiles/${fhash.take(2)}/$fhash/__data"

    internal fun remoteBundleInfoPath(pkg: String, fhash: String): String =
        "${StorageBridge.YOO_ROOT}/$pkg/CacheBundleFiles/${fhash.take(2)}/$fhash/__info"

    private fun findGameApkPath(): String? = try {
        context.packageManager.getApplicationInfo(StorageBridge.GAME_PKG, 0).sourceDir
    } catch (_: Throwable) {
        null
    }

    /**
     * Read official bundle bytes from sdcard YooAsset CacheBundleFiles first, falling back to
     * built-in `assets/yoo/<pkg>/<fhash>` inside the game's base.apk when not yet cached externally.
     */
    internal fun readBundleBytesOrApk(pkg: String, fhash: String): ByteArray? {
        val remote = remoteBundleDataPath(pkg, fhash)
        if (bridge.exists(remote)) {
            return bridge.readBytes(remote)
        }
        val apkPath = findGameApkPath() ?: return null
        return try {
            ZipFile(apkPath).use { zf ->
                val entry = zf.getEntry("assets/yoo/$pkg/$fhash")
                    ?: zf.getEntry("assets/yoo/$pkg/$fhash.bundle")
                    ?: return@use null
                zf.getInputStream(entry).use { it.readBytes() }
            }
        } catch (_: Throwable) {
            null
        }
    }

    internal fun isBundleLocallyAvailable(pkg: String, fhash: String, apkHashes: Set<String> = emptySet()): Boolean {
        if (fhash in apkHashes) return true
        return bridge.exists(remoteBundleDataPath(pkg, fhash))
    }

    internal fun preserveOriginalBundle(pkg: String, origFhash: String, remoteDataPath: String): File {
        val dst = File(backupDir, "$pkg/${origFhash.take(2)}/$origFhash/__data")
        if (!dst.isFile) {
            if (bridge.exists(remoteDataPath)) {
                bridge.copyToLocalFile(remoteDataPath, dst)
            } else {
                val apkBytes = readBundleBytesOrApk(pkg, origFhash)
                if (apkBytes != null) {
                    dst.parentFile?.mkdirs()
                    dst.writeBytes(apkBytes)
                }
            }
        }
        return dst
    }

    /**
     * Download an official uncached bundle from the NewSeer Android CDN, verify its MD5,
     * cache it into `<YOO_ROOT>/<pkg>/CacheBundleFiles`, and store a pristine backup copy.
     */
    internal fun downloadOfficialBundleFromCdn(
        pkg: String,
        bundle: YooManifest.BundleRecord,
        log: (String) -> Unit = {},
    ): ByteArray {
        val url = "$ANDROID_CDN_ROOT/$pkg/${bundle.fhash}"
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 15000
            readTimeout = 30000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "UnityPlayer/2022.3")
            setRequestProperty("Connection", "close")
        }
        val bytes = try {
            val code = conn.responseCode
            if (code != HttpURLConnection.HTTP_OK) {
                throw IllegalStateException("官服 CDN 返回 HTTP $code（${bundle.name}）")
            }
            val expectedLen = if (bundle.fsize > 0L && bundle.fsize < Int.MAX_VALUE) bundle.fsize.toInt() else 64 * 1024
            val baos = ByteArrayOutputStream(expectedLen)
            val buf = ByteArray(64 * 1024)
            val deadlineNs = System.nanoTime() + 60_000_000_000L
            conn.inputStream.use { ins ->
                while (true) {
                    if (System.nanoTime() > deadlineNs) {
                        throw IllegalStateException("官服 CDN 下载超时（${bundle.name}，已下载 ${baos.size() / 1024} KB）")
                    }
                    val n = ins.read(buf)
                    if (n <= 0) break
                    baos.write(buf, 0, n)
                }
            }
            baos.toByteArray()
        } finally {
            conn.disconnect()
        }
        val actualMd5 = YooManifest.computeMd5(bytes)
        if (!actualMd5.equals(bundle.fhash, ignoreCase = true)) {
            throw IllegalStateException("官服 CDN 下载校验失败：${bundle.name} 期望 MD5 ${bundle.fhash}，实际 $actualMd5")
        }
        bridge.writeBytes(remoteBundleDataPath(pkg, bundle.fhash), bytes)
        bridge.writeBytes(
            remoteBundleInfoPath(pkg, bundle.fhash),
            YooManifest.buildCacheInfoBytes(bundle.fcrc, bundle.fsize),
        )
        val bak = File(backupDir, "$pkg/${bundle.fhash.take(2)}/${bundle.fhash}/__data")
        if (!bak.isFile) {
            bak.parentFile?.mkdirs()
            bak.writeBytes(bytes)
        }
        log("[云端拉取] 已从官服 CDN 下载 $pkg/${bundle.name} (${bytes.size / 1024} KB，MD5 校验通过)")
        return bytes
    }

    internal fun ensureBundleCached(
        pkg: String,
        bundle: YooManifest.BundleRecord,
        log: (String) -> Unit = {},
    ): ByteArray {
        readBundleBytesOrApk(pkg, bundle.fhash)?.let { return it }
        return downloadOfficialBundleFromCdn(pkg, bundle, log)
    }

    internal fun writePatchedCacheBundle(pkg: String, dataBytes: ByteArray): Triple<String, String, Long> {
        val newHash = YooManifest.computeMd5(dataBytes)
        val newCrc = YooManifest.computeYooCrc(dataBytes)
        val newSize = dataBytes.size.toLong()
        val infoBytes = YooManifest.buildCacheInfoBytes(newCrc, newSize)
        bridge.writeBytes(remoteBundleDataPath(pkg, newHash), dataBytes)
        bridge.writeBytes(remoteBundleInfoPath(pkg, newHash), infoBytes)
        return Triple(newHash, newCrc, newSize)
    }

    private fun commitManifestUpdates(lm: LoadedManifest, updates: List<YooManifest.PatchUpdate>) {
        if (updates.isEmpty()) return
        val newRaw = YooManifest.patchManifestBytes(lm.raw, updates)
        val newMd5 = YooManifest.computeMd5(newRaw).toByteArray(Charsets.US_ASCII)
        bridge.writeBytes(lm.bytesPath, newRaw)
        bridge.writeBytes(lm.hashPath, newMd5)
        invalidateManifestCache()
    }

    internal fun commitManifestRebuilt(
        lm: LoadedManifest,
        bundleUpdates: Map<String, Triple<String, String, Long>>,
        extraAssets: List<YooManifest.AssetRecord> = emptyList(),
        removeAssetPathsLower: Set<String> = emptySet(),
        assetDependUpdates: Map<String, IntArray> = emptyMap(),
        extraBundles: List<YooManifest.BundleRecord> = emptyList(),
        removeBundleNames: Set<String> = emptySet(),
    ) {
        val newRaw = YooManifest.rebuildManifestBytes(
            manifest = lm.parsed,
            bundleUpdates = bundleUpdates,
            extraAssets = extraAssets,
            removeAssetPathsLower = removeAssetPathsLower,
            assetDependUpdates = assetDependUpdates,
            extraBundles = extraBundles,
            removeBundleNames = removeBundleNames,
        )
        val newMd5 = YooManifest.computeMd5(newRaw).toByteArray(Charsets.US_ASCII)
        bridge.writeBytes(lm.bytesPath, newRaw)
        bridge.writeBytes(lm.hashPath, newMd5)
        invalidateManifestCache()
    }

    private fun parseExtraJson(s: String): JSONObject =
        if (s.isBlank()) JSONObject() else try {
            JSONObject(s)
        } catch (_: Throwable) {
            JSONObject()
        }

    // ------------------------------------------------------------------
    // Active Swaps Persistence
    // ------------------------------------------------------------------
    fun loadActiveSwaps(): MutableList<ActiveSwapRecord> {
        if (!activeSwapsFile.isFile) return mutableListOf()
        return try {
            val arr = JSONArray(activeSwapsFile.readText(Charsets.UTF_8))
            val list = ArrayList<ActiveSwapRecord>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                list.add(
                    ActiveSwapRecord(
                        pkg = o.getString("pkg"),
                        targetPid = o.getString("targetPid"),
                        skinLabel = o.getString("skinLabel"),
                        kind = o.getString("kind"),
                        bundleName = o.getString("bundleName"),
                        origFhash = o.getString("origFhash"),
                        origFcrc = o.getString("origFcrc"),
                        origFsize = o.getLong("origFsize"),
                        newFhash = o.getString("newFhash"),
                        backupPath = o.getString("backupPath"),
                        time = o.optString("time", ""),
                        extraJson = o.optString("extraJson", ""),
                    )
                )
            }
            list
        } catch (_: Throwable) {
            mutableListOf()
        }
    }

    private fun saveActiveSwaps(list: List<ActiveSwapRecord>) {
        val arr = JSONArray()
        for (r in list) {
            arr.put(
                JSONObject().apply {
                    put("pkg", r.pkg)
                    put("targetPid", r.targetPid)
                    put("skinLabel", r.skinLabel)
                    put("kind", r.kind)
                    put("bundleName", r.bundleName)
                    put("origFhash", r.origFhash)
                    put("origFcrc", r.origFcrc)
                    put("origFsize", r.origFsize)
                    put("newFhash", r.newFhash)
                    put("backupPath", r.backupPath)
                    put("time", r.time)
                    if (r.extraJson.isNotEmpty()) put("extraJson", r.extraJson)
                }
            )
        }
        val tmp = File(activeSwapsFile.parentFile, ".tmp_swaps.json")
        tmp.writeText(arr.toString(2), Charsets.UTF_8)
        tmp.renameTo(activeSwapsFile)
    }

    private fun upsertRecord(
        records: MutableList<ActiveSwapRecord>,
        pkg: String,
        targetPid: String,
        skinLabel: String,
        kind: String,
        bundle: YooManifest.BundleRecord,
        newFhash: String,
        backupFile: File,
        extraJson: String = "",
    ) {
        // Preserve original official hash/crc/size if this bundle was already modded earlier
        val prevForBundle = records.firstOrNull { it.pkg == pkg && it.bundleName == bundle.name }
        val origFhash = prevForBundle?.origFhash ?: bundle.fhash
        val origFcrc = prevForBundle?.origFcrc ?: bundle.fcrc
        val origFsize = prevForBundle?.origFsize ?: bundle.fsize
        val origBak = prevForBundle?.backupPath ?: backupFile.absolutePath

        val isVid = kind == "pet_video"
        records.removeAll { it.pkg == pkg && it.targetPid == targetPid && it.bundleName == bundle.name && (it.kind == "pet_video") == isVid }
        records.add(
            ActiveSwapRecord(
                pkg = pkg,
                targetPid = targetPid,
                skinLabel = skinLabel,
                kind = kind,
                bundleName = bundle.name,
                origFhash = origFhash,
                origFcrc = origFcrc,
                origFsize = origFsize,
                newFhash = newFhash,
                backupPath = origBak,
                time = nowStr(),
                extraJson = extraJson,
            )
        )
    }

    private fun listApkYooBundleHashes(pkg: String): Set<String> {
        val apkPath = findGameApkPath() ?: return emptySet()
        val f = File(apkPath)
        val sig = "$apkPath|${f.lastModified()}|${f.length()}"
        apkHashesCache[pkg]?.let { if (it.signature == sig) return it.hashes }
        val prefix = "assets/yoo/$pkg/"
        val set = HashSet<String>()
        try {
            ZipFile(apkPath).use { zf ->
                val entries = zf.entries()
                while (entries.hasMoreElements()) {
                    val nm = entries.nextElement().name
                    if (nm.startsWith(prefix)) {
                        val h = nm.removePrefix(prefix).removeSuffix(".bundle")
                        if (h.isNotEmpty() && '/' !in h) set.add(h)
                    }
                }
            }
        } catch (_: Throwable) {
        }
        apkHashesCache[pkg] = ApkHashesCacheEntry(sig, set)
        return set
    }

    /**
     * Batch-collect all locally available YooAsset bundle hashes (sdcard CacheBundleFiles + base.apk)
     * in a single directory scan instead of hundreds of per-bundle remote `exists` IPC calls.
     */
    internal fun listAllLocallyAvailableHashes(pkg: String): Set<String> {
        val out = HashSet<String>(bridge.listCachedBundleHashes(pkg))
        out.addAll(listApkYooBundleHashes(pkg))
        return out
    }

    // ------------------------------------------------------------------
    // 1. Live Local Catalog & Head / Frame-0 Thumbnail Extraction
    // ------------------------------------------------------------------
    fun loadCatalog(forceRefresh: Boolean = false, log: (String) -> Unit = {}): List<PetCatalogItem> {
        if (!forceRefresh && cachedCatalog.isNotEmpty()) return cachedCatalog
        if (forceRefresh) invalidateManifestCache()

        val petLm = loadManifest(PET_PKG, forceRefresh = forceRefresh)
        val cachedPetHashes = listAllLocallyAvailableHashes(PET_PKG)
        val headLm = try { loadManifest(HEAD_PKG, forceRefresh = forceRefresh) } catch (_: Throwable) { null }
        val cachedHeadHashes = if (headLm != null) {
            listAllLocallyAvailableHashes(HEAD_PKG)
        } else {
            emptySet()
        }
        val cfgLm = loadManifest(CONFIG_PKG, forceRefresh = forceRefresh)

        val monHit = cfgLm.parsed.findAsset("assets/game/configs/bytes/monsters.bytes")
            ?: cfgLm.parsed.assets.firstOrNull { it.first.lowercase().endsWith("/monsters.bytes") }
                ?.let { it.first to cfgLm.parsed.bundles[it.second] }
            ?: throw IllegalStateException("未在 ConfigPackage 清单中找到 monsters.bytes")

        val cfgBytes = readBundleBytesOrApk(CONFIG_PKG, monHit.second.fhash)
            ?: bridge.readBytes(remoteBundleDataPath(CONFIG_PKG, monHit.second.fhash))
        val cfgBundle = UnityFsBundle.unpack(cfgBytes)
        val cfgSf = UnityFsBundle.parseSerializedFile(cfgBundle.mainSerializedNode().data)
        val (_, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters")
            ?: throw IllegalStateException("ConfigPackage 中未找到 monsters TextAsset")
        val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)

        val items = buildCatalogItems(
            monsters = monsters,
            petManifest = petLm.parsed,
            cachedPetHashes = cachedPetHashes,
            headManifest = headLm?.parsed,
            cachedHeadHashes = cachedHeadHashes,
        )

        val names = HashMap<String, String>(items.size)
        val realIds = HashMap<String, Int>(items.size)
        val byId = HashMap<String, PetCatalogItem>(items.size)
        for (it in items) {
            names[it.id] = it.name
            byId[it.id] = it
            if (it.realId > 0) realIds[it.id] = it.realId
        }

        cachedCatalog = items
        cachedCatalogById = byId
        cachedNameMap = names
        cachedRealIdMap = realIds

        val spCount = items.count { it.isSpecialModel && it.hasAnim }
        val noAnimCount = items.count { it.isSpecialModel && !it.hasAnim }
        log("[图鉴] 已解析本地安卓图鉴 ${items.size} 只精灵（特殊有演出 $spCount / 无演出空壳 $noAnimCount）")
        return items
    }

    private fun ensureRealIdMapLoaded(): Map<String, Int> {
        if (cachedRealIdMap.isNotEmpty()) return cachedRealIdMap
        try {
            val cfgLm = loadManifest(CONFIG_PKG)
            val monHit = cfgLm.parsed.findAsset("assets/game/configs/bytes/monsters.bytes")
                ?: cfgLm.parsed.assets.firstOrNull { it.first.lowercase().endsWith("/monsters.bytes") }
                    ?.let { it.first to cfgLm.parsed.bundles[it.second] }
            if (monHit != null) {
                val cfgBytes = bridge.readBytes(remoteBundleDataPath(CONFIG_PKG, monHit.second.fhash))
                val cfgBundle = UnityFsBundle.unpack(cfgBytes)
                val cfgSf = UnityFsBundle.parseSerializedFile(cfgBundle.mainSerializedNode().data)
                val (_, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters") ?: return emptyMap()
                val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)
                val map = HashMap<String, Int>(monsters.size)
                val names = HashMap<String, String>(cachedNameMap)
                for (m in monsters.values) {
                    val ps = m.petId.toString()
                    if (m.realId > 0) map[ps] = m.realId
                    if (ps !in names) names[ps] = m.name
                }
                cachedRealIdMap = map
                cachedNameMap = names
            }
        } catch (_: Throwable) {
        }
        return cachedRealIdMap
    }

    /**
     * Parse comma/space/newline-separated pet IDs (incl. hidden/test IDs), resolve `realId`
     * when applicable, download uncached official bundles from Android CDN, verify MD5,
     * and write them into the game's CacheBundleFiles.
     */
    fun cachePetsFromCdn(
        rawPids: String,
        includeHead: Boolean = true,
        includeSkillTimeline: Boolean = true,
        onProgress: (String) -> Unit = {},
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val pids = parsePetIdList(rawPids)
        if (pids.isEmpty()) throw IllegalArgumentException("请输入至少一个纯数字精灵序号（多个可用逗号或空格分隔）")

        val petLm = loadManifest(PET_PKG)
        val headLm = loadManifest(HEAD_PKG)
        val realIdMap = ensureRealIdMapLoaded()

        var downloaded = 0
        var skipped = 0
        val resolved = ArrayList<String>()
        val notFound = ArrayList<String>()

        for ((idx, pid) in pids.withIndex()) {
            onProgress("正在检查/拉取 #${pid}（${idx + 1}/${pids.size}）...")
            var effPid = pid
            var hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(effPid))
            if (hit == null) {
                val rid = realIdMap[pid] ?: 0
                if (rid > 0) {
                    val rHit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(rid.toString()))
                    if (rHit != null) {
                        effPid = rid.toString()
                        hit = rHit
                        resolved.add("#$pid→#$effPid")
                        log("[模型解析] #$pid (${getPetName(pid)}) 复用本体 #$effPid 模型，改为拉取 #$effPid")
                    }
                }
            }

            var matchedAny = false
            val petBundles = LinkedHashMap<String, YooManifest.BundleRecord>()
            if (hit != null) {
                petBundles[hit.second.name] = hit.second
                val rec = petLm.parsed.findAssetRecord(hit.first)
                if (rec != null) {
                    for (bid in rec.dependIds) {
                        val depB = petLm.parsed.bundles.getOrNull(bid) ?: continue
                        if ("share_assets_swf" in depB.name.lowercase()) {
                            petBundles[depB.name] = depB
                        }
                    }
                }
            }
            if (includeSkillTimeline) {
                for (cid in listOf(pid, effPid).distinct()) {
                    for (prefix in listOf(
                        SKILLTIMELINE_SPINE_PREFIX,
                        SKILLTIMELINE_VIDEO_PREFIX,
                        GAME_VIDEO_PREFIX,
                    )) {
                        val b = petLm.parsed.bundles.firstOrNull { it.name == "$prefix$cid" || it.name == "$prefix$cid.bundle" }
                        if (b != null) petBundles[b.name] = b
                    }
                }
            }

            for (b in petBundles.values) {
                matchedAny = true
                if (readBundleBytesOrApk(PET_PKG, b.fhash) != null) {
                    skipped++
                } else {
                    downloadOfficialBundleFromCdn(PET_PKG, b, log)
                    downloaded++
                }
            }

            if (includeHead) {
                val seenHead = HashSet<String>()
                for (cid in listOf(pid, effPid).distinct()) {
                    val hh = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(cid)) ?: continue
                    val hb = hh.second
                    if (!seenHead.add(hb.name)) continue
                    matchedAny = true
                    if (readBundleBytesOrApk(HEAD_PKG, hb.fhash) != null) {
                        skipped++
                    } else {
                        downloadOfficialBundleFromCdn(HEAD_PKG, hb, log)
                        downloaded++
                    }
                }
            }

            if (!matchedAny) {
                val isFlypet = headLm.parsed.findAsset("assets/art/ui/assets/flypet/$pid.png") != null ||
                    headLm.parsed.findAsset("assets/art/ui/assets/flypetani/$pid/skeleton_data.asset") != null
                when {
                    isFlypet -> {
                        notFound.add("#$pid(仅UI飞宠)")
                        log("[云端拉取] 跳过 #$pid：该序号仅存在 UI 飞宠资源，不属于战斗精灵模型")
                    }
                    pid in cachedRealIdMap || (realIdMap[pid] ?: 0) == 0 && cachedCatalogById[pid]?.isConfigOnly == true -> {
                        notFound.add("#$pid(仅配置无模型)")
                        log("[云端拉取] 跳过 #$pid (${getPetName(pid)})：仅配置记录，清单中无模型/头像资源")
                    }
                    else -> {
                        notFound.add("#$pid")
                        log("[云端拉取] 跳过 #$pid：PetAnimPackage/DefaultPackage 清单中未找到任何资源")
                    }
                }
            }
        }

        try {
            loadCatalog(forceRefresh = true, log = log)
        } catch (_: Throwable) {
        }

        val parts = ArrayList<String>()
        if (downloaded > 0) parts.add("新下载 $downloaded 包")
        if (skipped > 0) parts.add("已存在 $skipped 包")
        if (resolved.isNotEmpty()) parts.add("复用解析 ${resolved.joinToString("/")}")
        if (notFound.isNotEmpty()) parts.add("无法拉取 ${notFound.joinToString("、")}")
        return if (parts.isEmpty()) "处理完成" else parts.joinToString(" · ")
    }

    /**
     * Inspect uncached playable special models (`isSpecialModel && hasAnim`) and exact download bytes.
     */
    fun inspectSpecialAnimCacheSummary(): SpecialCacheSummary {
        val cat = if (cachedCatalog.isNotEmpty()) cachedCatalog else loadCatalog()
        val petLm = loadManifest(PET_PKG)
        val cachedPetHashes = bridge.listCachedBundleHashes(PET_PKG) + listApkYooBundleHashes(PET_PKG)
        val spAnim = cat.filter { it.isSpecialModel && it.hasAnim }
        val uncachedPids = ArrayList<String>()
        var cachedCnt = 0
        var totalBytes = 0L

        for (item in spAnim) {
            if (item.cached || item.modelKind == "real_id") {
                cachedCnt++
                continue
            }
            uncachedPids.add(item.id)
            val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(item.id)) ?: continue
            val pb = hit.second
            if (pb.fhash !in cachedPetHashes) {
                totalBytes += pb.fsize
            }
            val rec = petLm.parsed.findAssetRecord(hit.first)
            if (rec != null) {
                val seenDep = HashSet<String>()
                for (bid in rec.dependIds) {
                    val depB = petLm.parsed.bundles.getOrNull(bid) ?: continue
                    if ("share_assets_swf" in depB.name.lowercase() && seenDep.add(depB.name)) {
                        if (depB.fhash !in cachedPetHashes) {
                            totalBytes += depB.fsize
                        }
                    }
                }
            }
        }
        return SpecialCacheSummary(
            totalAnimCount = spAnim.size,
            cachedCount = cachedCnt,
            uncachedPids = uncachedPids,
            uncachedBytes = totalBytes,
        )
    }

    private fun fetchOfficialManifest(pkg: String, version: String): YooManifest.ParsedManifest? {
        val url = "$ANDROID_CDN_ROOT/$pkg/PackageManifest_${pkg}_$version.bytes"
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 8000
            readTimeout = 15000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "UnityPlayer/2022.3")
            setRequestProperty("Connection", "close")
        }
        return try {
            if (conn.responseCode != HttpURLConnection.HTTP_OK) return null
            val bytes = conn.inputStream.use { it.readBytes() }
            YooManifest.parse(bytes)
        } catch (_: Throwable) {
            null
        } finally {
            conn.disconnect()
        }
    }

    private fun fetchPristineHeadBundleBytes(
        headLm: LoadedManifest,
        bundleName: String,
        fallbackBakFile: File? = null,
        officialManifest: YooManifest.ParsedManifest? = null,
    ): ByteArray? {
        val offM = officialManifest ?: fetchOfficialManifest(HEAD_PKG, headLm.version)
        val offB = offM?.bundleByName?.get(bundleName)
        if (offB != null) {
            val bakF = File(backupDir, "${HEAD_PKG}_${offB.fhash}.bundle")
            if (bakF.isFile && bakF.length() == offB.fsize) {
                val b = bakF.readBytes()
                if (YooManifest.computeMd5(b) == offB.fhash) return b
            }
            val cached = readBundleBytesOrApk(HEAD_PKG, offB.fhash)
            if (cached != null && YooManifest.computeMd5(cached) == offB.fhash) {
                if (!bakF.isFile) bakF.writeBytes(cached)
                return cached
            }
            val dl = try {
                downloadRawCdnBundleBytes(HEAD_PKG, offB)
            } catch (_: Throwable) {
                null
            }
            if (dl != null) {
                if (!bakF.isFile) bakF.writeBytes(dl)
                return dl
            }
        }
        if (fallbackBakFile != null && fallbackBakFile.isFile) return fallbackBakFile.readBytes()
        return null
    }

    fun restoreOfficialHeadFromCdn(
        targetPid: String,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val pidS = cleanPid(targetPid)
        val headLm = loadManifest(HEAD_PKG)
        val hit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(pidS))
            ?: throw IllegalStateException("DefaultPackage 清单中未找到精灵 #$pidS 的头像槽位")
        val curBundle = hit.second
        val offM = fetchOfficialManifest(HEAD_PKG, headLm.version)
            ?: throw IllegalStateException("联网获取官服 DefaultPackage 清单失败，请检查网络连接")
        val offB = offM.bundleByName[curBundle.name]
            ?: throw IllegalStateException("官服清单中未找到头像包 ${curBundle.name}")

        val origBytes = fetchPristineHeadBundleBytes(headLm, curBundle.name, officialManifest = offM)
            ?: throw IllegalStateException("从官服拉取原版头像包 ${curBundle.name} 失败")

        val records = loadActiveSwaps()
        val otherSame = records.filter {
            it.pkg == HEAD_PKG && it.bundleName == curBundle.name && it.targetPid != pidS
        }
        val (nfh, nfc, nfs) = if (otherSame.isEmpty()) {
            bridge.writeBytes(remoteBundleDataPath(HEAD_PKG, offB.fhash), origBytes)
            bridge.writeBytes(remoteBundleInfoPath(HEAD_PKG, offB.fhash), YooManifest.buildCacheInfoBytes(offB.fcrc, offB.fsize))
            Triple(offB.fhash, offB.fcrc, offB.fsize)
        } else {
            val curBytes = readBundleBytesOrApk(HEAD_PKG, curBundle.fhash)
                ?: throw IllegalStateException("读取当前头像合包 ${curBundle.name} 失败")
            val origU = UnityFsBundle.unpack(origBytes)
            val origSf = UnityFsBundle.parseSerializedFile(origU.mainSerializedNode().data)
            val origTex = UnityFsBundle.listTexture2Ds(origSf).firstOrNull {
                it.name == pidS || it.name.equals(pidS, ignoreCase = true)
            } ?: throw IllegalStateException("官服原版头像包中未找到 #$pidS 纹理")
            val origBmp = UnityFsBundle.decodeTexture2D(origU, origTex)
            val curU = UnityFsBundle.unpack(curBytes)
            try {
                UnityFsBundle.patchTexture2D(curU, pidS, origBmp, astcQuality = 20.0f)
            } finally {
                origBmp.recycle()
            }
            val packed = UnityFsBundle.pack(curU)
            val t = writePatchedCacheBundle(HEAD_PKG, packed)
            for (i in records.indices) {
                val r = records[i]
                if (r.pkg == HEAD_PKG && r.bundleName == curBundle.name && r.targetPid != pidS) {
                    records[i] = r.copy(newFhash = t.first, origFhash = offB.fhash, origFcrc = offB.fcrc, origFsize = offB.fsize)
                }
            }
            t
        }

        commitManifestUpdates(headLm, listOf(YooManifest.PatchUpdate(curBundle, nfh, nfc, nfs)))
        records.removeAll { it.pkg == HEAD_PKG && it.bundleName == curBundle.name && it.targetPid == pidS }
        saveActiveSwaps(records)
        clearHeadCacheForPid(pidS)
        log("[头像救援] 已从官服拉取纯净原版并将 #$pidS (${getPetName(pidS)}) 恢复为官方头像！")
        "已将 #$pidS (${getPetName(pidS)}) 恢复为官服原版头像，重开游戏生效！"
    }

    fun repairAllHeadBundlesFromCdn(log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val headLm = loadManifest(HEAD_PKG)
        val offM = fetchOfficialManifest(HEAD_PKG, headLm.version)
            ?: throw IllegalStateException("联网获取官服 DefaultPackage 清单失败，请检查网络连接")
        val updates = ArrayList<YooManifest.PatchUpdate>()
        for (b in headLm.parsed.bundles) {
            if ("pet_head" !in b.name.lowercase()) continue
            val offB = offM.bundleByName[b.name] ?: continue
            if (b.fhash == offB.fhash) continue
            val origBytes = fetchPristineHeadBundleBytes(headLm, b.name, officialManifest = offM) ?: continue
            bridge.writeBytes(remoteBundleDataPath(HEAD_PKG, offB.fhash), origBytes)
            bridge.writeBytes(remoteBundleInfoPath(HEAD_PKG, offB.fhash), YooManifest.buildCacheInfoBytes(offB.fcrc, offB.fsize))
            updates.add(YooManifest.PatchUpdate(b, offB.fhash, offB.fcrc, offB.fsize))
            log("[头像包修复] ${b.name} 已恢复为官服原版 (${offB.fhash.take(10)}...)")
        }
        if (updates.isNotEmpty()) {
            commitManifestUpdates(headLm, updates)
        }
        val records = loadActiveSwaps()
        val before = records.size
        records.removeAll { it.pkg == HEAD_PKG && "pet_head" in it.bundleName.lowercase() }
        if (records.size != before) saveActiveSwaps(records)
        avatarMemCache.evictAll()
        headCacheDir.listFiles()?.forEach { it.delete() }
        if (updates.isEmpty()) "🟢 所有头像合包当前均已是官服原版，无需修复"
        else "已强制恢复 ${updates.size} 个偏离官方的头像合包，重开游戏生效！"
    }

    private fun downloadRawCdnBundleBytes(
        pkg: String,
        bundle: YooManifest.BundleRecord,
    ): ByteArray {
        val url = "$ANDROID_CDN_ROOT/$pkg/${bundle.fhash}"
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 15000
            readTimeout = 30000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "UnityPlayer/2022.3")
            setRequestProperty("Connection", "close")
        }
        val bytes = try {
            val code = conn.responseCode
            if (code != HttpURLConnection.HTTP_OK) {
                throw IllegalStateException("官服 CDN 返回 HTTP $code（${bundle.name}）")
            }
            val expectedLen = if (bundle.fsize > 0L && bundle.fsize < Int.MAX_VALUE) bundle.fsize.toInt() else 64 * 1024
            val baos = ByteArrayOutputStream(expectedLen)
            val buf = ByteArray(64 * 1024)
            val deadlineNs = System.nanoTime() + 60_000_000_000L
            conn.inputStream.use { ins ->
                while (true) {
                    if (System.nanoTime() > deadlineNs) {
                        throw IllegalStateException("官服 CDN 下载超时（${bundle.name}）")
                    }
                    val n = ins.read(buf)
                    if (n <= 0) break
                    baos.write(buf, 0, n)
                }
            }
            baos.toByteArray()
        } finally {
            conn.disconnect()
        }
        val actualMd5 = YooManifest.computeMd5(bytes)
        if (!actualMd5.equals(bundle.fhash, ignoreCase = true)) {
            throw IllegalStateException("MD5 校验失败：${bundle.name}")
        }
        return bytes
    }

    /**
     * Batch-pull all uncached special animation models (`ppets_*` + `share_assets_swf_*` deps only)
     * using 3 concurrent HTTP workers and synchronized local StorageBridge writes, supporting cancel.
     */
    fun cacheSpecialAnimModels(
        pids: List<String>,
        cancelFlag: AtomicBoolean,
        onProgress: (done: Int, total: Int, msg: String) -> Unit = { _, _, _ -> },
        log: (String) -> Unit = {},
    ): String {
        val uniquePids = pids.mapNotNull { it.trim().takeIf { s -> s.isNotEmpty() && s.all(Char::isDigit) } }.distinct()
        if (uniquePids.isEmpty()) return "所有有演出的特殊模型均已缓存！"

        val petLm = loadManifest(PET_PKG)
        val cachedHashes = (bridge.listCachedBundleHashes(PET_PKG) + listApkYooBundleHashes(PET_PKG)).toMutableSet()
        val tasks = ArrayList<Pair<String, List<YooManifest.BundleRecord>>>()

        for (pid in uniquePids) {
            val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(pid)) ?: continue
            val bundles = LinkedHashMap<String, YooManifest.BundleRecord>()
            bundles[hit.second.name] = hit.second
            val rec = petLm.parsed.findAssetRecord(hit.first)
            if (rec != null) {
                for (bid in rec.dependIds) {
                    val depB = petLm.parsed.bundles.getOrNull(bid) ?: continue
                    if ("share_assets_swf" in depB.name.lowercase()) {
                        bundles[depB.name] = depB
                    }
                }
            }
            for (nm in listOf("petanimpackage_share_assets_swf_$pid.bundle", "petanimpackage_share_assets_swf_$pid")) {
                petLm.parsed.bundleByName[nm]?.let { bundles[it.name] = it }
            }
            val missing = bundles.values.filter { it.fhash !in cachedHashes }
            if (missing.isNotEmpty()) {
                tasks.add(pid to missing)
            }
        }
        if (tasks.isEmpty()) {
            try { loadCatalog(forceRefresh = true, log = log) } catch (_: Throwable) {}
            return "所有有演出的特殊模型均已缓存！"
        }

        val total = tasks.size
        val doneCnt = AtomicInteger(0)
        val okCnt = AtomicInteger(0)
        val failCnt = AtomicInteger(0)
        val pool = Executors.newFixedThreadPool(3)
        val futures = try {
            tasks.map { (pid, bundles) ->
                pool.submit {
                    if (cancelFlag.get()) return@submit
                    try {
                        for (b in bundles) {
                            if (cancelFlag.get()) return@submit
                            val needDownload = synchronized(lock) {
                                b.fhash !in cachedHashes && readBundleBytesOrApk(PET_PKG, b.fhash) == null
                            }
                            if (!needDownload) continue
                            val bytes = downloadRawCdnBundleBytes(PET_PKG, b)
                            if (cancelFlag.get()) return@submit
                            synchronized(lock) {
                                if (b.fhash !in cachedHashes) {
                                    bridge.writeBytes(remoteBundleDataPath(PET_PKG, b.fhash), bytes)
                                    bridge.writeBytes(
                                        remoteBundleInfoPath(PET_PKG, b.fhash),
                                        YooManifest.buildCacheInfoBytes(b.fcrc, b.fsize),
                                    )
                                    val bak = File(backupDir, "$PET_PKG/${b.fhash.take(2)}/${b.fhash}/__data")
                                    if (!bak.isFile) {
                                        bak.parentFile?.mkdirs()
                                        bak.writeBytes(bytes)
                                    }
                                    cachedHashes.add(b.fhash)
                                }
                            }
                        }
                        okCnt.incrementAndGet()
                    } catch (e: Throwable) {
                        failCnt.incrementAndGet()
                        log("[特殊模型拉取] 跳过 #$pid (${getPetName(pid)})：${e.message}")
                    } finally {
                        val d = doneCnt.incrementAndGet()
                        onProgress(d, total, "正在拉取特殊模型 ($d/$total) #${pid} ${getPetName(pid)}...")
                    }
                }
            }
        } finally {
            pool.shutdown()
        }
        for (f in futures) {
            try { f.get() } catch (_: Throwable) {}
        }

        synchronized(lock) {
            try { loadCatalog(forceRefresh = true, log = log) } catch (_: Throwable) {}
        }

        val ok = okCnt.get()
        val fail = failCnt.get()
        return if (cancelFlag.get()) {
            "已取消特殊模型拉取（已完成 $ok 只${if (fail > 0) "，跳过 $fail 只" else ""}）"
        } else if (fail == 0) {
            "已成功拉取全部 $ok 只特殊有演出模型！"
        } else {
            "特殊模型拉取完成：成功 $ok 只，跳过 $fail 只（详情见日志）"
        }
    }

    fun getPetName(pid: String): String = cachedNameMap[pid] ?: "#$pid"

    fun getHeadBitmap(pid: String): Bitmap? {
        val pidS = pid.trim()
        if (pidS.isEmpty() || !pidS.all { it.isDigit() }) return null
        val memKey = "h_$pidS"
        avatarMemCache.get(memKey)?.takeIf { !it.isRecycled }?.let { return it }

        val cacheFile = File(headCacheDir, "$pidS.png")
        if (cacheFile.isFile) {
            BitmapFactory.decodeFile(cacheFile.absolutePath)?.let {
                avatarMemCache.put(memKey, it)
                return it
            }
        }
        return try {
            val headLm = loadManifest(HEAD_PKG)
            val hit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(pidS)) ?: return null
            val bytes = readBundleBytesOrApk(HEAD_PKG, hit.second.fhash) ?: return null
            val bundle = UnityFsBundle.unpack(bytes)
            val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
            val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.name == pidS }
                ?: UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.name.equals(pidS, ignoreCase = true) }
                ?: return null
            val bmp = UnityFsBundle.decodeTexture2D(bundle, tex, premultiplyAlpha = true)
            FileOutputStream(cacheFile).use { bmp.compress(Bitmap.CompressFormat.PNG, 95, it) }
            avatarMemCache.put(memKey, bmp)
            bmp
        } catch (_: Throwable) {
            null
        }
    }

    /**
     * Render & disk-cache a real-model standby frame-0 PNG thumbnail from local PetAnimPackage
     * (with shared-swf dependency fallback for split-atlas pets like #13291 / #11400184).
     */
    fun getPetThumbBitmap(pid: String): Bitmap? {
        val pidS = pid.trim()
        if (pidS.isEmpty() || !pidS.all { it.isDigit() }) return null
        val memKey = "t_$pidS"
        avatarMemCache.get(memKey)?.takeIf { !it.isRecycled }?.let { return it }

        val petLm = try { loadManifest(PET_PKG) } catch (_: Throwable) { return null }
        val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(pidS)) ?: return null
        val pb = hit.second
        if (pb.fsize <= EMPTY_SHELL_MAX_BYTES) return null

        val cacheFile = File(headCacheDir, "model_v2_${pidS}_${pb.fhash.take(8)}.png")
        if (cacheFile.isFile) {
            BitmapFactory.decodeFile(cacheFile.absolutePath)?.let {
                avatarMemCache.put(memKey, it)
                return it
            }
        }
        // Clean up any legacy straight-alpha v1 thumbnail files for this PID
        headCacheDir.listFiles { _, name ->
            name.startsWith("model_${pidS}_") && name.endsWith(".png")
        }?.forEach { it.delete() }

        val bundleBytes = readBundleBytesOrApk(PET_PKG, pb.fhash) ?: return null
        thumbRenderSemaphore.acquire()
        return try {
            if (cacheFile.isFile) {
                BitmapFactory.decodeFile(cacheFile.absolutePath)?.let {
                    avatarMemCache.put(memKey, it)
                    return it
                }
            }
            val bundle = UnityFsBundle.unpack(bundleBytes)
            val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
            var atlasTex = UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            var atlasOwner = bundle

            if (atlasTex == null) {
                // Split-atlas fallback: look in share_assets_swf dependency bundle
                val depCands = ArrayList<YooManifest.BundleRecord>()
                val rec = petLm.parsed.findAssetRecord(hit.first)
                if (rec != null) {
                    for (bid in rec.dependIds) {
                        val depB = petLm.parsed.bundles.getOrNull(bid) ?: continue
                        if ("share_assets_swf" in depB.name.lowercase()) depCands.add(depB)
                    }
                }
                for (nm in listOf(
                    "petanimpackage_share_assets_swf_$pidS.bundle",
                    "petanimpackage_share_assets_swf_$pidS",
                )) {
                    petLm.parsed.bundleByName[nm]?.let { b ->
                        if (depCands.none { it.index == b.index }) depCands.add(b)
                    }
                }
                for (depB in depCands) {
                    val depBytes = readBundleBytesOrApk(PET_PKG, depB.fhash) ?: continue
                    val depBundle = UnityFsBundle.unpack(depBytes)
                    val depSf = UnityFsBundle.parseSerializedFile(depBundle.mainSerializedNode().data)
                    val depTex = UnityFsBundle.listTexture2Ds(depSf).firstOrNull()
                    if (depTex != null && depTex.width > 0 && depTex.height > 0) {
                        atlasTex = depTex
                        atlasOwner = depBundle
                        break
                    }
                }
            }
            if (atlasTex == null) return null

            val frame0 = PetThumbnailRenderer.extractStandbyFrame0(
                bundle = bundle,
                texWidthOverride = atlasTex.width,
                texHeightOverride = atlasTex.height,
            ) ?: return null

            val atlasBmp = UnityFsBundle.decodeTexture2D(atlasOwner, atlasTex, premultiplyAlpha = true, maxDim = 2048)
            val thumb = try {
                PetThumbnailRenderer.renderFrame0Bitmap(atlasBmp, frame0, size = 320)
            } finally {
                atlasBmp.recycle()
            } ?: return null

            try {
                FileOutputStream(cacheFile).use { thumb.compress(Bitmap.CompressFormat.PNG, 95, it) }
            } catch (_: Throwable) {
            }
            avatarMemCache.put(memKey, thumb)
            thumb
        } catch (_: Throwable) {
            null
        } finally {
            thumbRenderSemaphore.release()
        }
    }

    fun getCatalogAvatarBitmap(item: PetCatalogItem): Bitmap? = when (item.avatarKind) {
        "model_thumb" -> getPetThumbBitmap(item.avatarPid.ifEmpty { item.id })
        "head", "head_real" -> getHeadBitmap(item.avatarPid.ifEmpty { item.id })
        else -> null
    }

    fun getAvatarBitmapByPid(pid: String): Bitmap? {
        val pidS = pid.trim()
        if (pidS.isEmpty() || !pidS.all { it.isDigit() }) return null
        val item = cachedCatalogById[pidS]
        if (item != null) return getCatalogAvatarBitmap(item)
        return getHeadBitmap(pidS) ?: getPetThumbBitmap(pidS)
    }

    /**
     * Load a compiled local SWF custom `.bundle` for instant 60FPS interactive preview before installing.
     */
    fun loadLocalBundleAnimation(bundleFile: File, title: String = ""): PetAnimationEngine.LoadedPetAnimation {
        if (!bundleFile.isFile) {
            return PetAnimationEngine.LoadedPetAnimation.Unsupported(
                pid = "local",
                name = title.ifEmpty { bundleFile.name },
                forms = emptyList(),
                message = "模型包文件不存在：${bundleFile.name}",
            )
        }
        val raw = bundleFile.readBytes()
        val bundle = UnityFsBundle.unpack(raw)
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val atlasTex = UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            ?: return PetAnimationEngine.LoadedPetAnimation.Unsupported(
                pid = "local",
                name = title.ifEmpty { bundleFile.name },
                forms = emptyList(),
                message = "模型包中未找到 Texture2D 贴图",
            )
        val clip = PetAnimationEngine.extractFullFTRuntime(
            bundle = bundle,
            texWidthOverride = atlasTex.width,
            texHeightOverride = atlasTex.height,
        ) ?: return PetAnimationEngine.LoadedPetAnimation.Unsupported(
            pid = "local",
            name = title.ifEmpty { bundleFile.name },
            forms = emptyList(),
            message = "未提取到有效 FTRuntime SwfClipAsset 序列",
        )
        val atlasBmp = UnityFsBundle.decodeTexture2D(
            bundle = bundle,
            tex = atlasTex,
            premultiplyAlpha = true,
            maxDim = 2048,
        )
        return PetAnimationEngine.LoadedPetAnimation.FTRuntime(
            pid = "local",
            name = title.ifEmpty { bundleFile.nameWithoutExtension },
            forms = emptyList(),
            clip = clip,
            atlasBitmap = atlasBmp,
            note = "本地自制工坊成品（未写入游戏 · ${atlasTex.width}×${atlasTex.height}）",
        )
    }

    /**
     * Read-only standby frame-0 bounding box measurement of an official `ppets_<pid>` bundle for single-pass alignment.
     */
    fun measureOfficialStandbyBounds(pid: String): FloatArray? {
        val pidS = pid.trim().removePrefix("#").trim()
        if (pidS.isEmpty() || !pidS.all { it.isDigit() }) return null
        return try {
            val petLm = loadManifest(PET_PKG)
            val b = petLm.parsed.bundleByName["ppets_$pidS"] ?: return null
            if (b.fsize <= EMPTY_SHELL_MAX_BYTES) return null
            val bytes = readBundleBytesOrApk(PET_PKG, b.fhash) ?: return null
            val bundle = UnityFsBundle.unpack(bytes)
            val frame0 = PetThumbnailRenderer.extractStandbyFrame0(bundle) ?: return null
            if (frame0.minX < frame0.maxX && frame0.minY < frame0.maxY) {
                floatArrayOf(frame0.minX, frame0.minY, frame0.maxX, frame0.maxY)
            } else {
                null
            }
        } catch (_: Throwable) {
            null
        }
    }

    /**
     * Locate a valid cached FTRuntime `ppets_*.bundle` template (with Texture2D + Sprite + SwfClipAsset + SwfClipController)
     * or auto-pull a compact official bundle from CDN so SWF compilation works even on fresh installs.
     */
    fun findOrPullTemplatePpetsBytes(log: (String) -> Unit = {}): ByteArray {
        val petLm = loadManifest(PET_PKG)
        val cachedHashes = bridge.listCachedBundleHashes(PET_PKG) + listApkYooBundleHashes(PET_PKG)

        fun isValidFTRuntimeTemplate(bytes: ByteArray): Boolean {
            return try {
                val u = UnityFsBundle.unpack(bytes)
                val sf = UnityFsBundle.parseSerializedFile(u.mainSerializedNode().data)
                val types = UnityTypeTree.parseTypesFromSerializedFile(u.mainSerializedNode().data)
                val hasTex = sf.objects.any { it.classId == 28 }
                val hasSprite = sf.objects.any { it.classId == 213 }
                var hasClip = false
                for (o in sf.objects) {
                    if (o.classId != 114) continue
                    val root = types.getOrNull(o.typeId)?.rootNode ?: continue
                    if (root.children.any { it.name == "Sequences" }) {
                        hasClip = true
                        break
                    }
                }
                hasTex && hasSprite && hasClip
            } catch (_: Throwable) {
                false
            }
        }

        // Prefer cached medium-sized ppets bundle first
        val cachedCands = petLm.parsed.bundles
            .filter { it.name.startsWith("ppets_") && it.fsize > EMPTY_SHELL_MAX_BYTES && it.fhash in cachedHashes }
            .sortedBy { it.fsize }
        for (b in cachedCands.take(8)) {
            val bytes = readBundleBytesOrApk(PET_PKG, b.fhash) ?: continue
            if (isValidFTRuntimeTemplate(bytes)) return bytes
        }

        // Fallback: pull a compact official template from CDN (prefer 4422 or smallest 500KB..3MB ppets)
        val cdnCands = (listOfNotNull(petLm.parsed.bundleByName["ppets_4422"]) +
            petLm.parsed.bundles.filter {
                it.name.startsWith("ppets_") && it.fsize in (128 * 1024L)..(4 * 1024 * 1024L)
            }.sortedBy { it.fsize }).distinctBy { it.name }

        for (b in cdnCands.take(5)) {
            try {
                val bytes = ensureBundleCached(PET_PKG, b, log)
                if (isValidFTRuntimeTemplate(bytes)) return bytes
            } catch (_: Throwable) {
            }
        }
        throw IllegalStateException("未找到可用的 FTRuntime 模型模板包，请先在游戏或图鉴内缓存任意一只经典精灵")
    }

    /**
     * Install a compiled custom FTRuntime `.bundle` into any target pet ID (rewriting m_Container & CAB-),
     * optionally syncing its 200x200 head icon to DefaultPackage.
     */
    fun installCustomModelBundle(
        targetPid: String,
        bundleFile: File,
        skinLabel: String = "",
        syncHead: Boolean = true,
        headPngFile: File? = null,
        customHeadBitmap: Bitmap? = null,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        require(bundleFile.isFile) { "自定义模型包不存在：${bundleFile.name}" }
        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val tPid = cleanPid(targetPid)
        val petLm = loadManifest(PET_PKG)
        val tPath = PET_PREFAB_FMT.format(tPid)
        val tHit = petLm.parsed.findAsset(tPath) ?: run {
            val rid = ensureRealIdMapLoaded()[tPid] ?: 0
            if (rid > 0) {
                throw IllegalArgumentException(
                    "目标精灵 #$tPid (${getPetName(tPid)}) 在游戏内复用 #$rid 模型（无独立模型包），" +
                        "请将目标设为 #$rid 或先在「多形态改调用」建立独立指向。"
                )
            }
            throw IllegalArgumentException("PetAnimPackage 清单中未找到精灵 #$tPid")
        }
        val tBundle = tHit.second
        val tRemote = remoteBundleDataPath(PET_PKG, tBundle.fhash)
        ensureBundleCached(PET_PKG, tBundle, log)
        val origBak = preserveOriginalBundle(PET_PKG, tBundle.fhash, tRemote)

        val bundle = UnityFsBundle.unpack(bundleFile.readBytes())
        UnityFsBundle.rewriteAssetBundleContainerPath(
            bundle = bundle,
            newAssetPathLower = tPath,
            newBundleName = tBundle.name,
        )
        var packed = UnityFsBundle.pack(bundle)
        // Dynamically bind carried `moves_*` / `sa5` exclusive sequences onto actual target pet/skin's fifth skill
        try {
            val fifthId = listPetSkills(tPid).fifthSkillIds.firstOrNull() ?: 0
            if (fifthId > 0) {
                val (rewritten, inherited) = SkillTimelinePatcher.rewritePetBundleInheritMoves(packed, fifthId)
                if (inherited.isNotEmpty()) {
                    packed = rewritten
                    log("[专属大招动态绑定] 已根据目标 #$tPid 真实第五技能自动绑定: ${inherited.joinToString(", ")}")
                }
            }
        } catch (_: Throwable) {
        }
        val (newHash, newCrc, newSize) = writePatchedCacheBundle(PET_PKG, packed)
        commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(tBundle, newHash, newCrc, newSize)))

        val lbl = skinLabel.ifEmpty { bundleFile.nameWithoutExtension }
        val records = loadActiveSwaps()
        val extra = JSONObject().apply {
            put("bundlePath", bundleFile.absolutePath)
            if (headPngFile != null && headPngFile.isFile) put("headPath", headPngFile.absolutePath)
            put("skinLabel", lbl)
        }.toString()
        upsertRecord(records, PET_PKG, tPid, lbl, "custom_model", tBundle, newHash, origBak, extra)
        log("[自定义模型] 已将「$lbl」装入 #$tPid (${getPetName(tPid)})（${newSize / 1024} KB）")

        var headDone = false
        var headReason = ""
        if (syncHead && (customHeadBitmap != null || (headPngFile != null && headPngFile.isFile))) {
            try {
                val bmp = customHeadBitmap ?: BitmapFactory.decodeFile(headPngFile!!.absolutePath)
                if (bmp != null) {
                    val headLm = loadManifest(HEAD_PKG)
                    val hh = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(tPid))
                    if (hh != null) {
                        ensureBundleCached(HEAD_PKG, hh.second, log)
                        injectHeadInternal(tPid, bmp, "$lbl(头像)", "custom_model", records, log)
                        headDone = true
                    } else {
                        headReason = "清单中无 #$tPid 头像资源"
                    }
                    if (customHeadBitmap == null) bmp.recycle()
                }
            } catch (e: Throwable) {
                headReason = e.message ?: e.javaClass.simpleName
                log("[头像] 跳过 #$tPid 专属头像同步：$headReason")
            }
        }
        saveActiveSwaps(records)
        buildString {
            append("已将「$lbl」装入 #$tPid (${getPetName(tPid)})")
            if (headDone) append("，并同步专属头像")
            else if (syncHead && headReason.isNotEmpty()) append("（头像未同步：$headReason）")
            append("，重启游戏生效！")
        }
    }

    /**
     * Load playable FTRuntime or Spine 4.0 animation data for in-app showcase (`🎬 演出`).
     */
    fun loadPetAnimation(pid: String): PetAnimationEngine.LoadedPetAnimation {
        val pidS = cleanPid(pid)
        if (cachedCatalog.isEmpty()) {
            try { loadCatalog() } catch (_: Throwable) {}
        }
        val item = cachedCatalogById[pidS]
        val petName = item?.name ?: getPetName(pidS)

        val forms = ArrayList<PetAnimationEngine.FormSwitchItem>()
        if (item != null) {
            if (item.transform > 0) {
                val tPid = item.transform.toString()
                val tName = cachedCatalogById[tPid]?.name ?: "${item.name}（变形后）"
                forms.add(PetAnimationEngine.FormSwitchItem(pidS, "变形前", item.name))
                forms.add(PetAnimationEngine.FormSwitchItem(tPid, "变形后", tName))
            } else if (item.baseFormId.isNotEmpty()) {
                val bPid = item.baseFormId
                val bName = cachedCatalogById[bPid]?.name ?: item.name.removeSuffix("（变形后）")
                forms.add(PetAnimationEngine.FormSwitchItem(bPid, "变形前", bName))
                forms.add(PetAnimationEngine.FormSwitchItem(pidS, "变形后", item.name))
            }
        }

        val petLm = loadManifest(PET_PKG)
        var effPid = pidS
        var hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(effPid))
        var bundleRec: YooManifest.BundleRecord? = hit?.second
        var note = ""

        if (bundleRec == null) {
            val spineB = petLm.parsed.bundleByName["$SKILLTIMELINE_SPINE_PREFIX$effPid"]
            if (spineB != null) {
                bundleRec = spineB
            } else {
                val rid = cachedRealIdMap[pidS] ?: item?.realId ?: 0
                if (rid > 0) {
                    val rHit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(rid.toString()))
                    val rSpine = petLm.parsed.bundleByName["$SKILLTIMELINE_SPINE_PREFIX$rid"]
                    if (rHit != null) {
                        hit = rHit
                        bundleRec = rHit.second
                        effPid = rid.toString()
                        note = "复用 #$effPid（${getPetName(effPid)}）演出模型"
                    } else if (rSpine != null) {
                        bundleRec = rSpine
                        effPid = rid.toString()
                        note = "复用 #$effPid（${getPetName(effPid)}）Spine 演出"
                    }
                }
            }
        }

        if (bundleRec == null) {
            return PetAnimationEngine.LoadedPetAnimation.Unsupported(
                pid = pidS,
                name = petName,
                forms = forms,
                message = "PetAnimPackage 清单中未找到 #$pidS 的模型或动画资源。",
            )
        }

        val bundleBytes = readBundleBytesOrApk(PET_PKG, bundleRec.fhash)
            ?: return PetAnimationEngine.LoadedPetAnimation.Uncached(
                pid = pidS,
                name = petName,
                forms = forms,
                resolvedPid = effPid,
            )

        val bundle = UnityFsBundle.unpack(bundleBytes)
        val sfRaw = bundle.mainSerializedNode().data
        val sf = UnityFsBundle.parseSerializedFile(sfRaw)
        val texList = UnityFsBundle.listTexture2Ds(sf)

        // Resolve atlas owner for split-atlas FTRuntime pets if needed
        var atlasTex = texList.firstOrNull()
        var atlasOwner = bundle
        if (atlasTex == null && hit != null) {
            val depCands = ArrayList<YooManifest.BundleRecord>()
            val rec = petLm.parsed.findAssetRecord(hit.first)
            if (rec != null) {
                for (bid in rec.dependIds) {
                    val depB = petLm.parsed.bundles.getOrNull(bid) ?: continue
                    if ("share_assets_swf" in depB.name.lowercase()) depCands.add(depB)
                }
            }
            for (nm in listOf("petanimpackage_share_assets_swf_$effPid.bundle", "petanimpackage_share_assets_swf_$effPid")) {
                petLm.parsed.bundleByName[nm]?.let { b ->
                    if (depCands.none { it.index == b.index }) depCands.add(b)
                }
            }
            for (depB in depCands) {
                val depBytes = readBundleBytesOrApk(PET_PKG, depB.fhash) ?: continue
                val depBundle = UnityFsBundle.unpack(depBytes)
                val depSf = UnityFsBundle.parseSerializedFile(depBundle.mainSerializedNode().data)
                val depTex = UnityFsBundle.listTexture2Ds(depSf).firstOrNull()
                if (depTex != null && depTex.width > 0 && depTex.height > 0) {
                    atlasTex = depTex
                    atlasOwner = depBundle
                    break
                }
            }
        }

        // 1. Try FTRuntime SwfClipAsset first
        val clip = PetAnimationEngine.extractFullFTRuntime(
            bundle = bundle,
            texWidthOverride = atlasTex?.width ?: 0,
            texHeightOverride = atlasTex?.height ?: 0,
        )
        if (clip != null && atlasTex != null) {
            val atlasBmp = UnityFsBundle.decodeTexture2D(atlasOwner, atlasTex, premultiplyAlpha = true, maxDim = 2048)
            return PetAnimationEngine.LoadedPetAnimation.FTRuntime(
                pid = pidS,
                name = petName,
                forms = forms,
                clip = clip,
                atlasBitmap = atlasBmp,
                note = note,
            )
        }

        // 2. Try Spine 4.0 (.skel + .atlas + Texture2D pages)
        var skelBytes: ByteArray? = null
        var atlasText = ""
        for (obj in sf.objects) {
            if (obj.classId != 49) continue // TextAsset
            val ob = sf.objectBytes(obj)
            val (tName, apos) = UnityFsBundle.readAlignedString(ob, 0)
            if (apos + 4 > ob.size) continue
            val len = java.nio.ByteBuffer.wrap(ob).order(java.nio.ByteOrder.LITTLE_ENDIAN).getInt(apos)
            if (len <= 0 || apos + 4 + len > ob.size) continue
            val raw = ob.copyOfRange(apos + 4, apos + 4 + len)
            val low = tName.lowercase()
            when {
                low.endsWith(".skel") || "skel" in low -> if (skelBytes == null) skelBytes = raw
                low.endsWith(".atlas") || "atlas" in low -> if (atlasText.isEmpty()) atlasText = raw.toString(Charsets.UTF_8)
            }
        }
        if (skelBytes != null && atlasText.isNotEmpty()) {
            val pageNames = PetAnimationEngine.parseSpineAtlasPageNames(atlasText)
            val pagePngs = LinkedHashMap<String, ByteArray>()
            for (pn in pageNames) {
                val stem = pn.substringAfterLast('/').substringBeforeLast('.').lowercase()
                val matchTex = texList.firstOrNull { it.name.lowercase() == stem } ?: continue
                val bmp = UnityFsBundle.decodeTexture2D(bundle, matchTex, premultiplyAlpha = false, maxDim = 2048)
                val pngBytes = try {
                    ByteArrayOutputStream().use { bos ->
                        bmp.compress(Bitmap.CompressFormat.PNG, 95, bos)
                        bos.toByteArray()
                    }
                } finally {
                    bmp.recycle()
                }
                pagePngs[pn] = pngBytes
            }
            val mainAnims = runCatching {
                ModesTables.Spine4BinaryTool.listSpine4Animations(skelBytes)
            }.getOrDefault(emptyList())
            val companions = runCatching {
                PetAnimationEngine.loadCompanionsForSpine(this, effPid, bundleRec.name)
            }.getOrDefault(emptyList())
            val animSpecs = PetAnimationEngine.buildSpineAnimSpecs(mainAnims, companions)
            return PetAnimationEngine.LoadedPetAnimation.Spine4(
                pid = pidS,
                name = petName,
                forms = forms,
                skelBytes = skelBytes,
                atlasText = atlasText,
                pagePngs = pagePngs,
                note = note,
                animations = animSpecs,
                companions = companions,
            )
        }

        return PetAnimationEngine.LoadedPetAnimation.Unsupported(
            pid = pidS,
            name = petName,
            forms = forms,
            message = "该精灵包中未检测到可播放的 FTRuntime 或 Spine 4.0 动画序列（可能为空壳占位包）。",
        )
    }

    /**
     * Locate and extract the pet's skill/entrance MP4 video for in-app preview (mirrors PC `updateAnimVideoPanel`).
     */
    fun loadPetVideoForPreview(pid: String): PetVideoPreviewInfo? {
        val pidS = cleanPid(pid)
        val petLm = loadManifest(PET_PKG)
        val (vb, vKind) = findPetVideoBundle(petLm, pidS) ?: return null
        val records = loadActiveSwaps()
        val curSpeed = readVideoSpeedFromRecords(records, pidS)

        val defLm = try { loadManifest(HEAD_PKG) } catch (_: Throwable) { null }
        val shareB = defLm?.parsed?.bundleByName?.get(SHARE_SKILLTIMELINE_VIDEO_FMT.format(pidS))

        val (pkgForRead, targetBundle) = when {
            readBundleBytesOrApk(PET_PKG, vb.fhash) != null -> PET_PKG to vb
            shareB != null && readBundleBytesOrApk(HEAD_PKG, shareB.fhash) != null -> HEAD_PKG to shareB
            else -> return PetVideoPreviewInfo(
                pid = pidS,
                kind = vKind,
                cached = false,
                sizeBytes = vb.fsize,
                speed = curSpeed,
            )
        }

        val bundleBytes = readBundleBytesOrApk(pkgForRead, targetBundle.fhash) ?: return PetVideoPreviewInfo(
            pid = pidS,
            kind = vKind,
            cached = false,
            sizeBytes = vb.fsize,
            speed = curSpeed,
        )
        val bundle = UnityFsBundle.unpack(bundleBytes)
        val (meta, mp4Bytes) = SkillTimelinePatcher.extractFirstVideoMp4(bundle) ?: return PetVideoPreviewInfo(
            pid = pidS,
            kind = vKind,
            cached = false,
            sizeBytes = targetBundle.fsize,
            speed = curSpeed,
        )
        val dir = File(context.cacheDir, "video_preview").apply { mkdirs() }
        val mp4File = File(dir, "vid_${pidS}_${targetBundle.fhash.take(8)}.mp4")
        if (!mp4File.isFile || mp4File.length() != mp4Bytes.size.toLong()) {
            mp4File.writeBytes(mp4Bytes)
        }
        return PetVideoPreviewInfo(
            pid = pidS,
            kind = vKind,
            cached = true,
            sizeBytes = mp4Bytes.size.toLong(),
            mp4File = mp4File,
            width = meta.width,
            height = meta.height,
            durationSec = meta.durationSec,
            speed = curSpeed,
        )
    }

    // ------------------------------------------------------------------
    // 2. Free Swap & Dual-Form Swap (+ Head Sync)
    // ------------------------------------------------------------------
    fun swapPets(
        pairs: List<Pair<String, String>>,
        syncHead: Boolean = true,
        customHeadBitmap: Bitmap? = null,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        // Always ensure NewSeer is stopped before updating manifests so it reloads fresh bundles & heads
        try {
            bridge.forceStopGame()
            Thread.sleep(300)
        } catch (_: Throwable) {
        }

        val petLm = loadManifest(PET_PKG)
        val headLm = if (syncHead) loadManifest(HEAD_PKG) else null
        val petUpdates = LinkedHashMap<Int, YooManifest.PatchUpdate>()
        val headBundleCache = LinkedHashMap<String, Pair<YooManifest.BundleRecord, UnityFsBundle.Bundle>>()
        val headModifiedTargets = ArrayList<Triple<String, String, YooManifest.BundleRecord>>()
        val headSkippedReasons = ArrayList<String>()
        val records = loadActiveSwaps()

        val realIdMap = ensureRealIdMapLoaded()

        val cleanedPairs = pairs.map { (rawT, rawS) -> cleanPid(rawT) to cleanPid(rawS) }
        val hasTlSpineSkin = cleanedPairs.any { (_, sp) ->
            petLm.parsed.findAsset(PET_PREFAB_FMT.format(sp)) == null &&
                petLm.parsed.bundleByName.containsKey("$SKILLTIMELINE_SPINE_PREFIX$sp")
        }
        if (hasTlSpineSkin && cleanedPairs.isNotEmpty()) {
            val (baseT, baseS) = cleanedPairs[0]
            if (!realIdMap.containsKey(baseT)) {
                throw IllegalArgumentException(
                    "#$baseS 为次世代 Spine 模型，无法单独写入传统变形包 #$baseT；" +
                        "请将目标设为本体精灵并勾选「同时联动替换变形后形态」执行双形态换肤。"
                )
            }
            val baseSB = petLm.parsed.bundleByName["$SKILLTIMELINE_SPINE_PREFIX$baseS"]
                ?: petLm.parsed.findAsset(PET_PREFAB_FMT.format(baseS))?.second
                ?: throw IllegalArgumentException("清单中未找到皮肤精灵 #$baseS")
            ensureBundleCached(PET_PKG, baseSB, log)

            var tfT = ""
            var tfS = ""
            if (cleanedPairs.size >= 2) {
                tfT = cleanedPairs[1].first
                tfS = cleanedPairs[1].second
                val tfSB = petLm.parsed.bundleByName["$SKILLTIMELINE_SPINE_PREFIX$tfS"]
                    ?: petLm.parsed.findAsset(PET_PREFAB_FMT.format(tfS))?.second
                    ?: throw IllegalArgumentException("清单中未找到变形皮肤模型 #$tfS")
                ensureBundleCached(PET_PKG, tfSB, log)
            }

            val headPairs = ArrayList<Pair<String, String>>()
            if (syncHead) {
                if (customHeadBitmap == null) headPairs.add(baseT to baseS)
                if (tfT.isNotEmpty() && tfS.isNotEmpty()) headPairs.add(tfT to tfS)
            }
            log(
                "[Spine换肤] 检测到次世代 Spine 皮肤 #$baseS" +
                    (if (tfS.isNotEmpty()) "（同步联动变形形态 #$tfT ← #$tfS）" else "") +
                    "，自动启用 ConfigPackage 配置调用 + SkillTimeline 特效别名路由..."
            )
            val msg = installSpecialCall(
                targetPid = baseT,
                realId = baseS,
                transformId = tfS.ifEmpty { null },
                headPairs = headPairs,
                presetLabel = "自由换肤Spine:$baseT→$baseS",
                log = log,
            )
            if (syncHead && customHeadBitmap != null) {
                updatePetHeadOnly(baseT, customHeadBitmap, log = log)
            }
            return@synchronized msg
        }

        // Pre-validate ALL pairs in a traditional ppets batch before writing any cache/manifest (all-or-nothing)
        data class ResolvedSwapPair(
            val tPid: String,
            val sPid: String,
            val effSkinPid: String,
            val tPath: String,
            val tBundle: YooManifest.BundleRecord,
            val sBundle: YooManifest.BundleRecord,
        )
        val resolvedPairs = ArrayList<ResolvedSwapPair>(cleanedPairs.size)
        for ((tPid, sPid) in cleanedPairs) {
            val tPath = PET_PREFAB_FMT.format(tPid)
            val tHit = petLm.parsed.findAsset(tPath) ?: run {
                val rid = realIdMap[tPid] ?: 0
                if (rid > 0) {
                    throw IllegalArgumentException(
                        "目标精灵 #$tPid (${getPetName(tPid)}) 在游戏内复用本体 #$rid 的模型（无独立模型包），" +
                            "请将目标设为 #$rid 或前往「多形态改调用」修改。"
                    )
                }
                throw IllegalArgumentException("清单中未找到目标精灵 #$tPid")
            }

            var effSkinPid = sPid
            val sHit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(effSkinPid)) ?: run {
                val rid = realIdMap[sPid] ?: 0
                val rHit = if (rid > 0) petLm.parsed.findAsset(PET_PREFAB_FMT.format(rid.toString())) else null
                if (rHit != null) {
                    effSkinPid = rid.toString()
                    log("[模型解析] 皮肤 #$sPid (${getPetName(sPid)}) 复用本体 #$effSkinPid 模型，已自动解析")
                    rHit
                } else {
                    throw IllegalArgumentException("清单中未找到皮肤精灵 #$sPid")
                }
            }
            ensureBundleCached(PET_PKG, tHit.second, log)
            ensureBundleCached(PET_PKG, sHit.second, log)
            resolvedPairs.add(ResolvedSwapPair(tPid, sPid, effSkinPid, tPath, tHit.second, sHit.second))
        }

        for (rp in resolvedPairs) {
            val tPid = rp.tPid
            val sPid = rp.sPid
            val effSkinPid = rp.effSkinPid
            val tPath = rp.tPath
            val tBundle = rp.tBundle
            val sBundle = rp.sBundle

            val tRemote = remoteBundleDataPath(PET_PKG, tBundle.fhash)
            ensureBundleCached(PET_PKG, tBundle, log)

            // Preserve pristine original target bundle before modifying
            val origBak = preserveOriginalBundle(PET_PKG, tBundle.fhash, tRemote)

            // Read source skin bundle: if the source itself was replaced via `swap`, read its clean
            // original backup to prevent cyclic overwrite; if it carries a `builtin` / `recolor` custom
            // look (e.g. Nailong), inherit its live custom bundle directly!
            val srcRec = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == sBundle.name }
            val cleanSkinSrc = if (shouldUseCleanBackupForSwapSource(srcRec?.kind)) {
                srcRec?.backupPath?.let { File(it) }?.takeIf { it.isFile }
            } else {
                if (srcRec != null && srcRec.kind in listOf("builtin", "recolor")) {
                    log("[模型] 皮肤 #$effSkinPid 已启用自制外观（${srcRec.skinLabel}），将直接继承该自制模型")
                }
                null
            }
            val skinBytes = cleanSkinSrc?.readBytes() ?: ensureBundleCached(PET_PKG, sBundle, log)

            val bundle = UnityFsBundle.unpack(skinBytes)
            UnityFsBundle.rewriteAssetBundleContainerPath(
                bundle = bundle,
                newAssetPathLower = tPath,
                newBundleName = tBundle.name,
            )
            var newBytes = UnityFsBundle.pack(bundle)
            if (tPid != effSkinPid) {
                try {
                    val fifthId = listPetSkills(tPid).fifthSkillIds.firstOrNull() ?: 0
                    if (fifthId > 0) {
                        val (rewritten, inherited) = SkillTimelinePatcher.rewritePetBundleInheritMoves(newBytes, fifthId)
                        if (inherited.isNotEmpty()) {
                            newBytes = rewritten
                            log("[专属大招动态绑定] 已根据目标 #$tPid 真实第五技能自动继承: ${inherited.joinToString(", ")}")
                        }
                    }
                } catch (_: Throwable) {
                }
            }
            val (newHash, newCrc, newSize) = writePatchedCacheBundle(PET_PKG, newBytes)
            petUpdates[tBundle.index] = YooManifest.PatchUpdate(tBundle, newHash, newCrc, newSize)
            val swapExtra = JSONObject().apply { put("skinPid", sPid) }.toString()
            upsertRecord(records, PET_PKG, tPid, getPetName(sPid), "swap", tBundle, newHash, origBak, swapExtra)
            log("[模型] #$tPid (${getPetName(tPid)}) ← #$effSkinPid (${getPetName(sPid)}) (${newSize / 1024} KB，已重写独立 CAB 标识)")

            // Optional head sync:
            //  1) Try official head in DefaultPackage (sPid / effSkinPid / +10000 / 1140xxxx->140xxxx / 29000xxxx->xxxx)
            //  2) For special models (e.g. #5607/#15607 闪光英卡洛斯) or any skin missing an official head texture,
            //     automatically render a crisp 200x200 head directly from the skin's own model bundle!
            if (syncHead && headLm != null) {
                try {
                    val thHit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(tPid))
                    if (thHit == null) {
                        val r = "清单中无目标 #$tPid 头像槽位"
                        headSkippedReasons.add(r)
                        log("[头像] 跳过 #$tPid：$r")
                    } else {
                        val thB = thHit.second
                        val thRemote = remoteBundleDataPath(HEAD_PKG, thB.fhash)
                        val tgtHeadBytes = if (thB.name in headBundleCache) null else try {
                            ensureBundleCached(HEAD_PKG, thB, log)
                        } catch (_: Throwable) {
                            null
                        }

                        if (thB.name !in headBundleCache && tgtHeadBytes == null) {
                            val r = "缺少目标头像包 ${thB.name}（请先在游戏背包查看一次 #$tPid）"
                            headSkippedReasons.add(r)
                            log("[头像] 跳过 #$tPid：$r")
                        } else {
                            // Resolve official head candidate IDs
                            val sPidInt = sPid.toIntOrNull() ?: 0
                            val skinCatalogItem = cachedCatalogById[sPid]
                            val isKnownMismatchedHead = sPid in setOf("5819", "15767") || skinCatalogItem?.hasRealIdConflict == true
                            val hasOwnDirectOfficialHead = !isKnownMismatchedHead &&
                                headLm.parsed.findAsset(HEAD_ASSET_FMT.format(sPid)) != null
                            val preferRenderedModelHead = (skinCatalogItem?.isSpecialModel == true) && !hasOwnDirectOfficialHead
                            val headCandIds = buildList {
                                add(sPid)
                                if (effSkinPid != sPid) add(effSkinPid)
                                if (sPidInt in 5001..9999) add((sPidInt + 10000).toString())
                                if (sPid.length == 8 && sPid.startsWith("1140")) add(sPid.drop(1))
                                if (sPidInt in 290_000_000 until 300_000_000) add((sPidInt - 290_000_000).toString())
                            }.distinct()

                            var resolvedHeadBmp: Bitmap? = null
                            var resolvedOwned = true
                            var headSourceDesc = ""

                            fun tryDecodeOfficialHead(): Boolean {
                                for (candPid in headCandIds) {
                                    val shHit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(candPid)) ?: continue
                                    val shB = shHit.second
                                    val srcHeadRec = records.firstOrNull {
                                        it.pkg == HEAD_PKG && it.targetPid == candPid
                                    }
                                    val cleanHeadSrc = if (shouldUseCleanBackupForSwapSource(srcHeadRec?.kind)) {
                                        srcHeadRec?.backupPath?.let { File(it) }?.takeIf { it.isFile }
                                    } else {
                                        null
                                    }
                                    val srcHeadBytes = when {
                                        cleanHeadSrc != null -> cleanHeadSrc.readBytes()
                                        shB.name in headBundleCache && thB.name == shB.name ->
                                            UnityFsBundle.pack(headBundleCache[shB.name]!!.second)
                                        else -> try {
                                            ensureBundleCached(HEAD_PKG, shB, log)
                                        } catch (_: Throwable) {
                                            null
                                        }
                                    } ?: continue
                                    val srcHeadBundle = UnityFsBundle.unpack(srcHeadBytes)
                                    val srcSf = UnityFsBundle.parseSerializedFile(srcHeadBundle.mainSerializedNode().data)
                                    val srcTex = UnityFsBundle.listTexture2Ds(srcSf).firstOrNull {
                                        it.name == candPid || it.name.equals(candPid, ignoreCase = true)
                                    } ?: continue
                                    resolvedHeadBmp = UnityFsBundle.decodeTexture2D(srcHeadBundle, srcTex)
                                    resolvedOwned = true
                                    headSourceDesc = "#$candPid (${shB.name})"
                                    return true
                                }
                                return false
                            }

                            fun tryRenderModelHead(): Boolean {
                                val thumb = renderHeadBitmapFromSkinBytes(effSkinPid, skinBytes, petLm)
                                if (thumb != null) {
                                    resolvedHeadBmp = thumb
                                    resolvedOwned = true
                                    headSourceDesc = "#$effSkinPid 实机模型自动生成"
                                    return true
                                }
                                return false
                            }

                            if (customHeadBitmap != null) {
                                resolvedHeadBmp = customHeadBitmap
                                resolvedOwned = false
                                headSourceDesc = "用户自定义微调 200×200 头像"
                            } else if (preferRenderedModelHead) {
                                if (!tryRenderModelHead()) {
                                    tryDecodeOfficialHead()
                                }
                            } else {
                                if (!tryDecodeOfficialHead()) {
                                    tryRenderModelHead()
                                }
                            }

                            val finalHeadBmp = resolvedHeadBmp
                            if (finalHeadBmp == null) {
                                val r = "皮肤 #$sPid 既无官方头像也无法从模型渲染头像"
                                headSkippedReasons.add(r)
                                log("[头像] 跳过 #$tPid：$r")
                            } else {
                                try {
                                    preserveOriginalBundle(HEAD_PKG, thB.fhash, thRemote)
                                    val entry = headBundleCache.getOrPut(thB.name) {
                                        thB to UnityFsBundle.unpack(tgtHeadBytes!!)
                                    }
                                    UnityFsBundle.patchTexture2D(entry.second, tPid, finalHeadBmp, astcQuality = 20.0f)
                                    headModifiedTargets.add(Triple(tPid, getPetName(sPid), thB))
                                    clearHeadCacheForPid(tPid)
                                    log("[头像] #$tPid 头像已同步 ← $headSourceDesc -> ${thB.name}")
                                } finally {
                                    if (resolvedOwned) finalHeadBmp.recycle()
                                }
                            }
                        }
                    }
                } catch (e: Throwable) {
                    val r = e.message ?: e.javaClass.simpleName
                    headSkippedReasons.add(r)
                    log("[头像] 跳过 #$tPid 头像同步：$r")
                }
            }
        }

        commitManifestUpdates(petLm, petUpdates.values.toList())
        log("[清单] PetAnimPackage 清单已更新")

        if (headLm != null && headBundleCache.isNotEmpty()) {
            val headUpdates = ArrayList<YooManifest.PatchUpdate>()
            val newHashByBundle = HashMap<String, String>()
            for ((bname, pair) in headBundleCache) {
                val (hb, uBundle) = pair
                val packed = UnityFsBundle.pack(uBundle)
                val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, packed)
                headUpdates.add(YooManifest.PatchUpdate(hb, nh, nc, ns))
                newHashByBundle[bname] = nh
            }
            for ((tPid, skinLbl, hb) in headModifiedTargets) {
                val bakFile = File(backupDir, "$HEAD_PKG/${hb.fhash.take(2)}/${hb.fhash}/__data")
                upsertRecord(records, HEAD_PKG, tPid, skinLbl, "swap", hb, newHashByBundle[hb.name]!!, bakFile)
            }
            commitManifestUpdates(headLm, headUpdates)
            log("[清单] DefaultPackage 头像清单已更新（共 ${headModifiedTargets.size} 个头像）")
        }

        saveActiveSwaps(records)
        if (!syncHead) {
            "换肤完成（共 ${pairs.size} 项，仅替换模型），重新打开赛尔号即可生效！"
        } else if (headModifiedTargets.isNotEmpty() && headSkippedReasons.isEmpty()) {
            "换肤完成（模型 + 头像均已同步），重新打开赛尔号即可生效！"
        } else if (headModifiedTargets.isNotEmpty()) {
            "换肤完成（已同步 ${headModifiedTargets.size} 个头像，部分跳过见日志），重开游戏生效！"
        } else {
            val reason = headSkippedReasons.firstOrNull() ?: "头像包未就绪"
            "模型已生效！但头像未同步：$reason"
        }
    }

    // ------------------------------------------------------------------
    // 3. Built-in Author-Made Skins (East-Hui, Gaia, Yingzheng Nailong!)
    // ------------------------------------------------------------------
    fun listBuiltinSkins(): List<BuiltinSkinItem> {
        val raw = context.assets.open("builtin_skins/catalog.json").bufferedReader().use { it.readText() }
        val arr = JSONArray(raw)
        val cachedPids = HashSet<String>()
        if (bridge.mode != StorageBridge.Mode.NONE && bridge.isGameInstalledAndValid()) {
            try {
                val petLm = loadManifest(PET_PKG)
                val hashes = bridge.listCachedBundleHashes(PET_PKG)
                for ((ap, bid) in petLm.parsed.assets) {
                    if (petLm.parsed.bundles[bid].fhash in hashes && ap.lowercase().startsWith("assets/pets/")) {
                        cachedPids.add(ap.substringAfterLast('/').substringBefore('.'))
                    }
                }
            } catch (_: Throwable) {
            }
        }
        val list = ArrayList<BuiltinSkinItem>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val tagsArr = o.optJSONArray("tags")
            val tags = mutableListOf<String>()
            if (tagsArr != null) {
                for (j in 0 until tagsArr.length()) tags.add(tagsArr.getString(j))
            }
            val pid = o.getString("pid")
            list.add(
                BuiltinSkinItem(
                    id = o.getString("id"),
                    pid = pid,
                    title = o.getString("title"),
                    petName = o.getString("pet_name"),
                    author = o.optString("author", "作者自制"),
                    tags = tags,
                    desc = o.optString("desc", ""),
                    texName = o.getString("tex_name"),
                    patchCount = o.optInt("patch_count", 0),
                    cached = pid in cachedPids,
                )
            )
        }
        return list
    }

    fun applyBuiltinSkin(
        skinId: String,
        syncHead: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(500)
        }

        val manifestRaw = context.assets.open("builtin_skins/$skinId/manifest.json")
            .bufferedReader().use { it.readText() }
        val manifest = JSONObject(manifestRaw)
        val pid = manifest.getString("pid")
        val title = manifest.getString("title")
        val texName = manifest.getString("tex_name")
        val patches = manifest.getJSONArray("patches")

        val petLm = loadManifest(PET_PKG)
        val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(pid))
            ?: throw IllegalArgumentException("清单中未找到精灵 #$pid")
        val tBundle = hit.second
        val tRemote = remoteBundleDataPath(PET_PKG, tBundle.fhash)
        if (!bridge.exists(tRemote)) {
            throw IllegalStateException("本地未缓存精灵 #$pid，请先在赛尔号图鉴里点开查看一次该精灵后再应用！")
        }

        val records = loadActiveSwaps()
        val origBak = preserveOriginalBundle(PET_PKG, tBundle.fhash, tRemote)
        // Always stamp delta patches onto pristine official backup so repeated applies stay 100% lossless!
        val pristineFile = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == tBundle.name }
            ?.backupPath?.let { File(it) }?.takeIf { it.isFile } ?: origBak

        log("[作者自制] 正在解包 #$pid 官方原包并解码 ASTC 贴图...")
        val bundle = UnityFsBundle.unpack(pristineFile.readBytes())
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.name == texName }
            ?: UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            ?: throw IllegalStateException("未在模型包中找到 Texture2D 贴图")

        val atlasRgba = UnityFsBundle.decodeTexture2DToRgba(bundle, tex)

        log("[作者自制] 正在无损合成 ${patches.length()} 个奶龙部件至 ${tex.width}×${tex.height} 图集...")
        val opts = BitmapFactory.Options().apply {
            inPremultiplied = false
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }

        for (i in 0 until patches.length()) {
            val po = patches.getJSONObject(i)
            val pFile = po.getString("file")
            val rectArr = po.getJSONArray("rect")
            val x0 = rectArr.getInt(0)
            val y0 = rectArr.getInt(1)
            val x1 = rectArr.getInt(2)
            val y1 = rectArr.getInt(3)
            val dstW = x1 - x0
            val dstH = y1 - y0
            if (dstW <= 0 || dstH <= 0) continue

            context.assets.open("builtin_skins/$skinId/patches/$pFile").use { ins ->
                val partBmp = BitmapFactory.decodeStream(ins, null, opts)
                    ?: throw IllegalStateException("无法读取内置部件: $pFile")
                val sized = NativeCodec.scaleBitmapSafe(partBmp, dstW, dstH)
                val argb = if (sized.config != Bitmap.Config.ARGB_8888) {
                    sized.copy(Bitmap.Config.ARGB_8888, false)
                } else {
                    sized
                }
                val patchRgba = ByteArray(dstW * dstH * 4)
                argb.copyPixelsToBuffer(ByteBuffer.wrap(patchRgba))
                val isPremul = argb.isPremultiplied
                if (argb !== sized) argb.recycle()
                if (sized !== partBmp) partBmp.recycle() else partBmp.recycle()
                if (isPremul) {
                    UnityFsBundle.unpremultiplyRgbaInPlace(patchRgba)
                }
                UnityFsBundle.stampRgbaPatchInPlace(
                    atlasRgba = atlasRgba,
                    atlasW = tex.width,
                    atlasH = tex.height,
                    patchRgba = patchRgba,
                    patchW = dstW,
                    patchH = dstH,
                    dstX = x0,
                    dstY = y0,
                )
            }
        }

        log("[作者自制] 正在多核回编 ASTC_5x5 高清纹理并封装 UnityFS...")
        UnityFsBundle.patchTexture2DFromRgba(bundle, tex.name, atlasRgba, astcQuality = 10.0f)

        val packed = UnityFsBundle.pack(bundle)
        val (newHash, newCrc, newSize) = writePatchedCacheBundle(PET_PKG, packed)
        commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(tBundle, newHash, newCrc, newSize)))
        upsertRecord(records, PET_PKG, pid, title, "builtin", tBundle, newHash, origBak)
        log("[模型] 「$title」(#$pid) 已写入 (${newSize / 1024} KB)")

        var headDone = false
        if (syncHead) {
            try {
                context.assets.open("builtin_skins/$skinId/head.png").use { ins ->
                    val headBmp = BitmapFactory.decodeStream(ins)
                    if (headBmp != null) {
                        injectHeadInternal(pid, headBmp, title, "builtin", records, log)
                        headBmp.recycle()
                        headDone = true
                    }
                }
            } catch (e: Throwable) {
                log("[头像] 跳过专属头像写入：${e.message}")
            }
        }

        saveActiveSwaps(records)
        "「$title」已一键生效（${if (headDone) "模型 + 专属头像" else "仅模型"}），打开赛尔号即可查看！"
    }

    // ------------------------------------------------------------------
    // 4. Custom Head Injection & Custom Atlas Recolor Import
    // ------------------------------------------------------------------
    fun injectCustomHead(targetPid: String, bitmap: Bitmap, log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val pid = cleanPid(targetPid)
        try {
            val hDir = File(backupDir, "custom_heads").apply { mkdirs() }
            File(hDir, "head_$pid.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        } catch (_: Throwable) {}
        val records = loadActiveSwaps()
        injectHeadInternal(pid, bitmap, "自定义头像", "custom_head", records, log)
        saveActiveSwaps(records)
        "精灵 #$pid 自定义 200×200 头像已写入，重启游戏生效！"
    }

    /**
     * Update ONLY the pet's 200x200 head in DefaultPackage without touching PetAnimPackage or restoring anything.
     * Preserves existing active swap kind/label and pristine original head backup so later restore remains byte-exact!
     */
    fun updatePetHeadOnly(targetPid: String, bitmap: Bitmap, log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            bridge.forceStopGame()
            Thread.sleep(350)
        }
        val pid = cleanPid(targetPid)
        val records = loadActiveSwaps()
        val existingPrimary = records.firstOrNull { it.targetPid == pid && it.kind != "pet_video" && it.pkg != HEAD_PKG }
            ?: records.firstOrNull { it.targetPid == pid && it.kind != "pet_video" }
        val keepKind = existingPrimary?.kind ?: "custom_head"
        val keepLabel = existingPrimary?.skinLabel?.ifEmpty { "自定义头像" } ?: "自定义头像"
        injectHeadInternal(pid, bitmap, keepLabel, keepKind, records, log)
        saveActiveSwaps(records)
        "已原地更新 #$pid (${getPetName(pid)}) 头像（保留当前模型不变），重开游戏生效！"
    }

    /**
     * Load both official head and high-res (512x512) rendered model bitmap for the QQ-style AvatarCropDialog.
     * Lets the user visually compare official head vs model render and pinch-zoom/pan freely.
     */
    fun loadAvatarEditorSources(
        targetPid: String,
        skinPidHint: String = "",
        localBundlePath: String = "",
        log: (String) -> Unit = {},
    ): AvatarSourceCandidates {
        val tPid = targetPid.trim().removePrefix("#").trim()
        val records = loadActiveSwaps()
        val activeRec = if (tPid.isNotEmpty()) {
            records.firstOrNull { it.targetPid == tPid && it.kind != "pet_video" && it.pkg == PET_PKG }
                ?: records.firstOrNull { it.targetPid == tPid && it.kind != "pet_video" }
        } else null
        val activeExtra = activeRec?.let { parseExtraJson(it.extraJson) }

        val resolvedBundlePath = localBundlePath.trim().ifEmpty {
            activeExtra?.optString("bundlePath", "").orEmpty()
        }
        val resolvedSkinPid = skinPidHint.trim().removePrefix("#").trim().ifEmpty {
            activeExtra?.optString("skinPid", "").orEmpty()
        }
        val srcPid = resolvedSkinPid.ifEmpty { tPid }

        val petLm = try { loadManifest(PET_PKG) } catch (_: Throwable) { null }
        val headLm = try { loadManifest(HEAD_PKG) } catch (_: Throwable) { null }
        val realIdMap = try { ensureRealIdMapLoaded() } catch (_: Throwable) { emptyMap() }

        // 1) Official head candidate (auto-pulls from CDN if uncached!)
        var officialHead: Bitmap? = null
        var officialLabel = ""
        if (headLm != null && srcPid.isNotEmpty() && srcPid.all(Char::isDigit)) {
            val sInt = srcPid.toIntOrNull() ?: 0
            val effPid = (realIdMap[srcPid]?.takeIf { it > 0 }?.toString()) ?: srcPid
            val cands = buildList {
                add(srcPid)
                if (effPid != srcPid) add(effPid)
                if (sInt in 5001..9999) add((sInt + 10000).toString())
                if (srcPid.length == 8 && srcPid.startsWith("1140")) add(srcPid.drop(1))
                if (sInt in 290_000_000 until 300_000_000) add((sInt - 290_000_000).toString())
            }.distinct()
            for (cand in cands) {
                val hh = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(cand)) ?: continue
                val hb = hh.second
                val srcRec = records.firstOrNull { it.pkg == HEAD_PKG && it.targetPid == cand }
                val pristineBak = if (shouldUseCleanBackupForSwapSource(srcRec?.kind)) {
                    srcRec?.backupPath?.let { File(it) }?.takeIf { it.isFile }
                } else null
                val rawBytes = try {
                    pristineBak?.readBytes() ?: ensureBundleCached(HEAD_PKG, hb, log)
                } catch (_: Throwable) {
                    null
                } ?: continue
                try {
                    val u = UnityFsBundle.unpack(rawBytes)
                    val sf = UnityFsBundle.parseSerializedFile(u.mainSerializedNode().data)
                    val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull {
                        it.name == cand || it.name.equals(cand, ignoreCase = true)
                    } ?: continue
                    officialHead = UnityFsBundle.decodeTexture2D(u, tex, premultiplyAlpha = true)
                    officialLabel = "#$cand 官方头像"
                    break
                } catch (_: Throwable) {
                }
            }
        }

        // 2) High-res 512x512 model bitmap (from local SWF bundle OR skin's PetAnimPackage bundle OR target's live bundle)
        var modelFullBmp: Bitmap? = null
        var modelLabel = ""
        if (resolvedBundlePath.isNotEmpty() && File(resolvedBundlePath).isFile) {
            try {
                val bytes = File(resolvedBundlePath).readBytes()
                modelFullBmp = renderFullModelBitmapFromBytes("local", bytes, null, size = 512)
                if (modelFullBmp != null) {
                    modelLabel = File(resolvedBundlePath).nameWithoutExtension
                }
            } catch (_: Throwable) {
            }
        }
        if (modelFullBmp == null && petLm != null && srcPid.isNotEmpty() && srcPid.all(Char::isDigit)) {
            var effModelPid = srcPid
            var hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(effModelPid))
            if (hit == null) {
                val rid = realIdMap[srcPid] ?: 0
                if (rid > 0) {
                    hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(rid.toString()))
                    if (hit != null) effModelPid = rid.toString()
                }
            }
            if (hit != null) {
                val mb = hit.second
                val srcRec = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == mb.name }
                val cleanBak = if (resolvedSkinPid.isNotEmpty() && shouldUseCleanBackupForSwapSource(srcRec?.kind)) {
                    srcRec?.backupPath?.let { File(it) }?.takeIf { it.isFile }
                } else null
                val bytes = try {
                    cleanBak?.readBytes() ?: ensureBundleCached(PET_PKG, mb, log)
                } catch (_: Throwable) {
                    null
                }
                if (bytes != null) {
                    modelFullBmp = renderFullModelBitmapFromBytes(effModelPid, bytes, petLm, size = 512)
                    if (modelFullBmp != null) {
                        modelLabel = "#$effModelPid 实机模型"
                    }
                }
            }
        }

        // 3) Current in-game head of targetPid (for visual reference)
        val currentHead = if (tPid.isNotEmpty() && tPid.all(Char::isDigit) && headLm != null) {
            try {
                val hh = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(tPid))
                val bytes = hh?.let { readBundleBytesOrApk(HEAD_PKG, it.second.fhash) }
                if (bytes != null) {
                    val u = UnityFsBundle.unpack(bytes)
                    val sf = UnityFsBundle.parseSerializedFile(u.mainSerializedNode().data)
                    val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull {
                        it.name == tPid || it.name.equals(tPid, ignoreCase = true)
                    }
                    tex?.let { UnityFsBundle.decodeTexture2D(u, it, premultiplyAlpha = true) }
                } else null
            } catch (_: Throwable) {
                null
            }
        } else null

        return AvatarSourceCandidates(
            officialHead = officialHead,
            officialLabel = officialLabel,
            modelFullBmp = modelFullBmp,
            modelLabel = modelLabel,
            currentHead = currentHead,
        )
    }

    private fun injectHeadInternal(
        pid: String,
        bitmap: Bitmap,
        label: String,
        kind: String,
        records: MutableList<ActiveSwapRecord>,
        log: (String) -> Unit,
    ) {
        val headLm = loadManifest(HEAD_PKG)
        val hit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(pid))
            ?: throw IllegalArgumentException("未在 DefaultPackage 中找到精灵 #$pid 的头像资源")
        val hb = hit.second
        val hRemote = remoteBundleDataPath(HEAD_PKG, hb.fhash)
        val rawHeadBytes = ensureBundleCached(HEAD_PKG, hb, log)
        val bak = preserveOriginalBundle(HEAD_PKG, hb.fhash, hRemote)
        val bundle = UnityFsBundle.unpack(rawHeadBytes)
        UnityFsBundle.patchTexture2D(bundle, pid, bitmap, astcQuality = 20.0f)
        val packed = UnityFsBundle.pack(bundle)
        val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, packed)
        commitManifestUpdates(headLm, listOf(YooManifest.PatchUpdate(hb, nh, nc, ns)))
        upsertRecord(records, HEAD_PKG, pid, label, kind, hb, nh, bak)
        clearHeadCacheForPid(pid)
        log("[头像] #$pid 专属头像已写入 DefaultPackage (${ns / 1024} KB)")
    }

    fun applyCustomAtlas(targetPid: String, bitmap: Bitmap, log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val pid = cleanPid(targetPid)
        val petLm = loadManifest(PET_PKG)
        val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(pid))
            ?: throw IllegalArgumentException("清单中未找到精灵 #$pid")
        val tb = hit.second
        val tRemote = remoteBundleDataPath(PET_PKG, tb.fhash)
        if (!bridge.exists(tRemote)) {
            throw IllegalStateException("本地未缓存精灵 #$pid，请先在游戏图鉴查看一次")
        }
        val records = loadActiveSwaps()
        val origBak = preserveOriginalBundle(PET_PKG, tb.fhash, tRemote)
        val pristine = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == tb.name }
            ?.backupPath?.let { File(it) }?.takeIf { it.isFile } ?: origBak

        val bundle = UnityFsBundle.unpack(pristine.readBytes())
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            ?: throw IllegalStateException("模型包中未找到 Texture2D 贴图")

        log("[自制图集] 正在将图片编码为 ${tex.width}×${tex.height} ASTC 并回填 #$pid...")
        UnityFsBundle.patchTexture2D(bundle, tex.name, bitmap, astcQuality = 10.0f)
        val packed = UnityFsBundle.pack(bundle)
        val (nh, nc, ns) = writePatchedCacheBundle(PET_PKG, packed)
        commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(tb, nh, nc, ns)))
        upsertRecord(records, PET_PKG, pid, "自定义图集", "recolor", tb, nh, origBak)
        saveActiveSwaps(records)
        log("[自制图集] #$pid 回填完成 (${ns / 1024} KB)")
        "精灵 #$pid 自定义图集已回填进游戏，重启游戏生效！"
    }

    // ------------------------------------------------------------------
    // 5. Skill/Entrance Videos: List, Lossless Speed-Up, Timeline Sync & Replace
    // ------------------------------------------------------------------
    private fun findPetVideoBundle(petLm: LoadedManifest, pidS: String): Pair<YooManifest.BundleRecord, String>? {
        petLm.parsed.bundleByName["$SKILLTIMELINE_VIDEO_PREFIX$pidS"]?.let { return it to "skilltimeline" }
        petLm.parsed.bundleByName["$GAME_VIDEO_PREFIX$pidS"]?.let { return it to "game_video" }
        return null
    }

    private fun readVideoSpeedFromRecords(records: List<ActiveSwapRecord>, pidS: String): Double {
        for (r in records) {
            if (r.kind == "pet_video" && r.targetPid == pidS) {
                val spd = parseExtraJson(r.extraJson).optDouble("speed", 0.0)
                if (spd > 0.0) return spd
            }
        }
        return 1.0
    }

    fun listAllPetVideos(): List<PetVideoItem> {
        val petLm = loadManifest(PET_PKG)
        val petCached = bridge.listCachedBundleHashes(PET_PKG)
        val defLm = try { loadManifest(HEAD_PKG) } catch (_: Throwable) { null }
        val defCached = try { bridge.listCachedBundleHashes(HEAD_PKG) } catch (_: Throwable) { emptySet() }
        val records = loadActiveSwaps()

        val activeByPid = records.filter { it.kind == "pet_video" }.groupBy { it.targetPid }
        val items = ArrayList<PetVideoItem>()
        for (b in petLm.parsed.bundles) {
            val (pidS, vKind) = when {
                b.name.startsWith(SKILLTIMELINE_VIDEO_PREFIX) ->
                    b.name.removePrefix(SKILLTIMELINE_VIDEO_PREFIX) to "skilltimeline"
                b.name.startsWith(GAME_VIDEO_PREFIX) ->
                    b.name.removePrefix(GAME_VIDEO_PREFIX) to "game_video"
                else -> continue
            }
            if (pidS.isEmpty() || !pidS.all { it.isDigit() } || (pidS.toIntOrNull() ?: 0) <= 0) continue
            val isCached = b.fhash in petCached
            val shareBundle = defLm?.parsed?.bundleByName?.get(SHARE_SKILLTIMELINE_VIDEO_FMT.format(pidS))
            val isShareCached = shareBundle != null && shareBundle.fhash in defCached
            val tlBundle = defLm?.parsed?.bundleByName?.get("skilltimeline_timelines_$pidS")
            val hasTimeline = tlBundle != null && tlBundle.fhash in defCached
            val meta = try {
                val cacheKey = when {
                    isCached -> b.fhash
                    isShareCached -> shareBundle.fhash
                    else -> null
                }
                if (cacheKey != null) {
                    videoMetaCache[cacheKey] ?: run {
                        val raw = when {
                            isCached -> bridge.readBytes(remoteBundleDataPath(PET_PKG, b.fhash))
                            isShareCached -> bridge.readBytes(remoteBundleDataPath(HEAD_PKG, shareBundle.fhash))
                            else -> null
                        }
                        val parsed = raw?.let { SkillTimelinePatcher.readFirstVideoClipMeta(UnityFsBundle.unpack(it)) }
                        if (parsed != null) videoMetaCache[cacheKey] = parsed
                        parsed
                    }
                } else {
                    null
                }
            } catch (_: Throwable) {
                null
            }
            val recs = activeByPid[pidS].orEmpty()
            val curSpeed = readVideoSpeedFromRecords(recs, pidS)
            val isReencoded = recs.any { parseExtraJson(it.extraJson).optBoolean("reencoded", false) }
            val displayName = cachedNameMap[pidS]
                ?: if (pidS == "2900871") "直至烈阳升起·帝皇之戎（变形后）" else "精灵 #$pidS"
            items.add(
                PetVideoItem(
                    pid = pidS,
                    name = displayName,
                    bundleName = b.name,
                    kind = vKind,
                    cached = isCached,
                    shareCached = isShareCached,
                    hasTimeline = hasTimeline,
                    isModified = recs.isNotEmpty(),
                    speed = curSpeed,
                    width = meta?.width ?: 0,
                    height = meta?.height ?: 0,
                    fps = meta?.fps ?: 0.0,
                    durationSec = meta?.durationSec ?: 0.0,
                    sizeBytes = meta?.sizeBytes ?: b.fsize,
                    reencoded = isReencoded,
                )
            )
        }
        items.sortWith(compareBy({ if (it.kind == "skilltimeline") 0 else 1 }, { it.pid.toLongOrNull() ?: 0L }))
        return items
    }

    fun cachePetVideoFromCdn(pid: String, log: (String) -> Unit = {}): String = synchronized(lock) {
        val pidS = cleanPid(pid)
        val petLm = loadManifest(PET_PKG)
        val (vb, _) = findPetVideoBundle(petLm, pidS)
            ?: throw IllegalArgumentException("精灵 #$pidS 没有配套的技能演出视频包")
        val vRemote = remoteBundleDataPath(PET_PKG, vb.fhash)
        if (bridge.exists(vRemote)) {
            return "精灵 #$pidS 视频包已存在本地缓存，无需重复下载。"
        }
        val bytes = downloadOfficialBundleFromCdn(PET_PKG, vb, log)
        "已成功拉取精灵 #$pidS 官方视频包（${bytes.size / (1024 * 1024)} MB，MD5 校验通过）！"
    }

    fun setPetVideoSpeed(
        pid: String,
        speed: Double,
        syncTimeline: Boolean = true,
        reencodeSmooth: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val pidS = cleanPid(pid)
        val spd = Math.round(speed * 1000.0) / 1000.0
        require(spd in 0.25..10.0) { "倍速范围须在 0.25x ~ 10x 之间，收到: $spd" }
        if (kotlin.math.abs(spd - 1.0) < 1e-3) {
            return restorePetVideo(pidS, log)
        }

        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }

        val petLm = loadManifest(PET_PKG)
        val (vb, vKind) = findPetVideoBundle(petLm, pidS)
            ?: throw IllegalArgumentException("精灵 #$pidS 没有配套的技能演出视频包")
        val vRemote = remoteBundleDataPath(PET_PKG, vb.fhash)
        val defLm = try { loadManifest(HEAD_PKG) } catch (_: Throwable) { null }
        val shareName = SHARE_SKILLTIMELINE_VIDEO_FMT.format(pidS)
        val shareB = defLm?.parsed?.bundleByName?.get(shareName)
        val shareAvailable = shareB != null && bridge.exists(remoteBundleDataPath(HEAD_PKG, shareB.fhash))

        val records = loadActiveSwaps()
        val spdLbl = if (spd == spd.toInt().toDouble()) "倍速 ${spd.toInt()}x" else "倍速 ${spd}x"
        var petDone = false
        var shareDone = false
        var tlPatched = 0
        var displayDur = 0.0
        var audioMutedAny = false
        var usedReencode = false
        var transcodeFailReason: String? = null

        // Cache single transcode result so PetAnimPackage + DefaultPackage share video reuse the exact same MP4
        var cachedPreEncoded: SkillTimelinePatcher.PreEncodedVideo? = null
        var transcodeAttempted = false
        val preEncodedProvider: ((ByteArray, Double) -> SkillTimelinePatcher.PreEncodedVideo?)? =
            if (!reencodeSmooth) {
                null
            } else {
                { rawMp4, s ->
                    if (!transcodeAttempted) {
                        transcodeAttempted = true
                        cachedPreEncoded = try {
                            val tr = AndroidVideoTranscoder.transcodeSpeed(context.cacheDir, rawMp4, s)
                            log("[流畅重编码] #$pidS 已转码为 ${tr.width}×${tr.height}@${tr.fps.toInt()}fps (${tr.frameCount}帧，${tr.durationSec}s，${tr.bytes.size / 1024} KB)")
                            usedReencode = true
                            SkillTimelinePatcher.PreEncodedVideo(
                                mp4Bytes = tr.bytes,
                                width = tr.width,
                                height = tr.height,
                                fps = tr.fps,
                                frameCount = tr.frameCount,
                                durationSec = tr.durationSec,
                            )
                        } catch (e: Throwable) {
                            transcodeFailReason = e.message ?: e.javaClass.simpleName
                            android.util.Log.w("SeerSkinEngine", "transcode #$pidS failed: $transcodeFailReason", e)
                            log("[流畅重编码] #$pidS 转码失败，自动降级为无损改头：$transcodeFailReason")
                            null
                        }
                    }
                    cachedPreEncoded
                }
            }

        // 1. PetAnimPackage video bundle (auto-fetch from official Android CDN if not yet cached)
        val existingVid = records.firstOrNull {
            it.pkg == PET_PKG && it.bundleName == vb.name && it.kind == "pet_video"
        }
        val origBytesFromPet = try {
            val bakFile = existingVid?.backupPath?.let { File(it) }?.takeIf { it.isFile }
            if (bakFile != null) {
                bakFile.readBytes()
            } else {
                val downloaded = ensureBundleCached(PET_PKG, vb, log)
                preserveOriginalBundle(PET_PKG, vb.fhash, vRemote)
                downloaded
            }
        } catch (e: Throwable) {
            if (shareAvailable) {
                log("[演出倍速] 拉取 PetAnimPackage/${vb.name} 失败，继续处理已缓存的 DefaultPackage 共享视频包：${e.message}")
                null
            } else {
                throw IllegalStateException("未缓存且无法从官服 CDN 拉取精灵 #$pidS 视频包（${vb.name}）：${e.message}")
            }
        }

        if (origBytesFromPet != null) {
            val origBak = existingVid?.backupPath?.let { File(it) }?.takeIf { it.isFile }
                ?: preserveOriginalBundle(PET_PKG, vb.fhash, vRemote)
            val vRes = SkillTimelinePatcher.patchVideoBundleSpeed(origBytesFromPet, spd, preEncodedProvider)
            val (newHash, newCrc, newSize) = writePatchedCacheBundle(PET_PKG, vRes.bundleBytes)
            commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(vb, newHash, newCrc, newSize)))
            val vidExtra = JSONObject().apply {
                put("speed", spd)
                put("syncTimeline", syncTimeline)
                put("reencodeSmooth", reencodeSmooth)
                put("reencoded", usedReencode)
                put("clipName", vRes.clipName)
                put("videoKind", vKind)
                put("audioMuted", vRes.audioMuted)
            }.toString()
            upsertRecord(records, PET_PKG, pidS, spdLbl, "pet_video", vb, newHash, origBak, vidExtra)
            petDone = true
            displayDur = vRes.durationSec
            audioMutedAny = audioMutedAny || vRes.audioMuted
        }

        // 2. DefaultPackage atomic update: share video bundle + SkillTimeline timeline bundle
        if (defLm != null) {
            val defUpdates = ArrayList<YooManifest.PatchUpdate>()

            if (shareB != null) {
                try {
                    val shareRemote = remoteBundleDataPath(HEAD_PKG, shareB.fhash)
                    val exShare = records.firstOrNull {
                        it.pkg == HEAD_PKG && it.bundleName == shareName && it.kind == "pet_video"
                    }
                    val shareBakFile = exShare?.backupPath?.let { File(it) }?.takeIf { it.isFile }
                    val shareOrigBytes = shareBakFile?.readBytes() ?: readBundleBytesOrApk(HEAD_PKG, shareB.fhash)
                    if (shareOrigBytes != null) {
                        val shareBak = shareBakFile ?: preserveOriginalBundle(HEAD_PKG, shareB.fhash, shareRemote)
                        val sRes = SkillTimelinePatcher.patchVideoBundleSpeed(shareOrigBytes, spd, preEncodedProvider)
                        val (shHash, shCrc, shSize) = writePatchedCacheBundle(HEAD_PKG, sRes.bundleBytes)
                        defUpdates.add(YooManifest.PatchUpdate(shareB, shHash, shCrc, shSize))
                        val shExtra = JSONObject().apply {
                            put("speed", spd)
                            put("syncTimeline", syncTimeline)
                            put("reencodeSmooth", reencodeSmooth)
                            put("reencoded", usedReencode)
                            put("clipName", sRes.clipName)
                            put("videoKind", "share_skilltimeline")
                            put("audioMuted", sRes.audioMuted)
                        }.toString()
                        upsertRecord(records, HEAD_PKG, pidS, spdLbl, "pet_video", shareB, shHash, shareBak, shExtra)
                        shareDone = true
                        if (displayDur <= 0.0) displayDur = sRes.durationSec
                        audioMutedAny = audioMutedAny || sRes.audioMuted
                    }
                } catch (e: Throwable) {
                    log("[共享视频加速] 跳过精灵 #$pidS 共享视频包：${e.message}")
                }
            }

            if (syncTimeline) {
                try {
                    val tlName = "skilltimeline_timelines_$pidS"
                    val tlB = defLm.parsed.bundleByName[tlName]
                    if (tlB != null) {
                        val tlRemote = remoteBundleDataPath(HEAD_PKG, tlB.fhash)
                        val exTl = records.firstOrNull {
                            it.pkg == HEAD_PKG && it.bundleName == tlName && it.kind == "pet_video"
                        }
                        val tlBakFile = exTl?.backupPath?.let { File(it) }?.takeIf { it.isFile }
                        val tlOrigBytes = tlBakFile?.readBytes() ?: readBundleBytesOrApk(HEAD_PKG, tlB.fhash)
                        if (tlOrigBytes != null) {
                            val tlOrigBak = tlBakFile ?: preserveOriginalBundle(HEAD_PKG, tlB.fhash, tlRemote)
                            val (newTlBytes, cnt) = SkillTimelinePatcher.patchSkillTimelineSpeed(tlOrigBytes, spd)
                            if (cnt > 0) {
                                tlPatched = cnt
                                val (th, tc, tsz) = writePatchedCacheBundle(HEAD_PKG, newTlBytes)
                                defUpdates.add(YooManifest.PatchUpdate(tlB, th, tc, tsz))
                                val tlExtra = JSONObject().apply {
                                    put("speed", spd)
                                    put("syncTimeline", true)
                                    put("tlPatched", cnt)
                                }.toString()
                                upsertRecord(records, HEAD_PKG, pidS, spdLbl, "pet_video", tlB, th, tlOrigBak, tlExtra)
                            }
                        }
                    }
                } catch (e: Throwable) {
                    log("[时间轴加速] 跳过精灵 #$pidS 时间轴同步：${e.message}")
                }
            }

            if (defUpdates.isNotEmpty()) {
                commitManifestUpdates(defLm, defUpdates)
            }
        }

        if (!petDone && !shareDone) {
            throw IllegalStateException("精灵 #$pidS 未能成功处理任何视频包")
        }

        saveActiveSwaps(records)
        val msg = "精灵 #$pidS 已调至 $spdLbl（约 ${displayDur}s" +
            when {
                usedReencode -> "，720p30 流畅重编码"
                reencodeSmooth && transcodeFailReason != null -> "，转码失败已降级无损改头（$transcodeFailReason）"
                else -> ""
            } +
            (if (shareDone) "，含共享视频包" else "") +
            (if (audioMutedAny) "，已静音防错位" else "") +
            (if (tlPatched > 0) "，已同步加速 $tlPatched 条时间轴与录制轨道" else "") +
            "）"
        log("[演出倍速] $msg")
        return msg
    }

    fun upgradeLegacySpeedVideos(
        onProgress: (String) -> Unit = {},
        log: (String) -> Unit = {},
    ): String {
        val legacy = listAllPetVideos().filter {
            it.isModified && kotlin.math.abs(it.speed - 1.0) >= 1e-3 && !it.reencoded
        }
        if (legacy.isEmpty()) return "当前没有需要升级的旧版无损改头视频！"
        var okReenc = 0
        var failCount = 0
        for ((idx, item) in legacy.withIndex()) {
            onProgress("正在升级流畅重编码 (${idx + 1}/${legacy.size}) ${item.name} #${item.pid}...")
            try {
                val res = setPetVideoSpeed(item.pid, item.speed, syncTimeline = true, reencodeSmooth = true, log = log)
                if (res.contains("720p30 流畅重编码")) okReenc++ else failCount++
            } catch (e: Throwable) {
                failCount++
                log("[升级失败] #${item.pid}：${e.message}")
            }
        }
        return if (failCount == 0) {
            "已将全部 $okReenc 支旧版无损视频升级为 720p·30fps 流畅重编码！"
        } else {
            "流畅重编码升级完成：成功 $okReenc / ${legacy.size} 支（失败/降级 $failCount 支，请查看日志）"
        }
    }

    fun setAllPetVideosSpeed(
        speed: Double,
        syncTimeline: Boolean = true,
        reencodeSmooth: Boolean = true,
        onProgress: (String) -> Unit = {},
        log: (String) -> Unit = {},
    ): String {
        val list = listAllPetVideos()
        if (list.isEmpty()) return "清单中未找到任何技能演出视频。"
        if (kotlin.math.abs(speed - 1.0) < 1e-3) {
            val modded = list.filter { it.isModified }
            if (modded.isEmpty()) return "当前没有需要恢复原速的演出视频。"
            var okCount = 0
            for ((idx, item) in modded.withIndex()) {
                onProgress("正在还原 (${idx + 1}/${modded.size}) ${item.name} #${item.pid}...")
                restorePetVideo(item.pid, log)
                okCount++
            }
            return "已将全部 $okCount 支已修改演出视频恢复 1x 原速！"
        }
        var okCount = 0
        var failCount = 0
        val actionWord = if (reencodeSmooth) "正在流畅转码" else "正在处理"
        for ((idx, item) in list.withIndex()) {
            onProgress("$actionWord (${idx + 1}/${list.size}) ${item.name} #${item.pid}...")
            try {
                setPetVideoSpeed(item.pid, speed, syncTimeline = syncTimeline, reencodeSmooth = reencodeSmooth, log = log)
                okCount++
            } catch (e: Throwable) {
                failCount++
                log("[演出倍速] 跳过 #${item.pid}：${e.message}")
            }
        }
        val spdText = if (speed == speed.toInt().toDouble()) speed.toInt().toString() else speed.toString()
        return if (failCount == 0) {
            "已将全部 $okCount 支演出视频调至 ${spdText}x 倍速！"
        } else {
            "已将 $okCount / ${list.size} 支演出视频调至 ${spdText}x 倍速（跳过 $failCount 支，详见日志）"
        }
    }

    fun replacePetVideoMp4(
        pid: String,
        mp4Bytes: ByteArray,
        sourceLabel: String = "自定义视频.mp4",
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val pidS = cleanPid(pid)
        require(Mp4SpeedPatcher.isValidMp4(mp4Bytes)) { "所选文件不是有效的 MP4 视频（缺少 ftyp 头）" }
        if (bridge.isGameRunning()) {
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val petLm = loadManifest(PET_PKG)
        val (vb, vKind) = findPetVideoBundle(petLm, pidS)
            ?: throw IllegalArgumentException("精灵 #$pidS 没有配套的技能演出视频包")
        val vRemote = remoteBundleDataPath(PET_PKG, vb.fhash)
        val records = loadActiveSwaps()

        val curPetBytes = ensureBundleCached(PET_PKG, vb, log)
        val origBak = preserveOriginalBundle(PET_PKG, vb.fhash, vRemote)
        val rep = SkillTimelinePatcher.replaceVideoBundleMp4(curPetBytes, mp4Bytes)
        val (nh, nc, ns) = writePatchedCacheBundle(PET_PKG, rep.bundleBytes)
        commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(vb, nh, nc, ns)))

        val extra = JSONObject().apply {
            put("clipName", rep.clipName)
            put("videoKind", vKind)
            put("sourceLabel", sourceLabel)
        }.toString()
        upsertRecord(records, PET_PKG, pidS, sourceLabel, "pet_video", vb, nh, origBak, extra)

        var shareReplaced = false
        try {
            val defLm = loadManifest(HEAD_PKG)
            val shareName = SHARE_SKILLTIMELINE_VIDEO_FMT.format(pidS)
            val shareB = defLm.parsed.bundleByName[shareName]
            if (shareB != null) {
                val shareBytes = readBundleBytesOrApk(HEAD_PKG, shareB.fhash)
                if (shareBytes != null) {
                    val shareBak = preserveOriginalBundle(HEAD_PKG, shareB.fhash, remoteBundleDataPath(HEAD_PKG, shareB.fhash))
                    val sRep = SkillTimelinePatcher.replaceVideoBundleMp4(shareBytes, mp4Bytes)
                    val (shHash, shCrc, shSize) = writePatchedCacheBundle(HEAD_PKG, sRep.bundleBytes)
                    commitManifestUpdates(defLm, listOf(YooManifest.PatchUpdate(shareB, shHash, shCrc, shSize)))
                    val shExtra = JSONObject().apply {
                        put("clipName", sRep.clipName)
                        put("videoKind", "share_skilltimeline")
                        put("sourceLabel", sourceLabel)
                    }.toString()
                    upsertRecord(records, HEAD_PKG, pidS, sourceLabel, "pet_video", shareB, shHash, shareBak, shExtra)
                    shareReplaced = true
                }
            }
        } catch (e: Throwable) {
            log("[演出视频替换] 跳过精灵 #$pidS 共享视频包替换：${e.message}")
        }

        saveActiveSwaps(records)
        log("[演出视频替换] #$pidS (${vb.name}/${rep.clipName}${if (shareReplaced) " + 共享包" else ""}) ← $sourceLabel (${mp4Bytes.size / 1024} KB)")
        "精灵 #$pidS 演出视频已替换为「$sourceLabel」${if (shareReplaced) "（含共享视频包）" else ""}，重启游戏生效！"
    }

    fun restorePetVideo(pid: String, log: (String) -> Unit = {}): String =
        restore(onlyPid = cleanPid(pid), onlyVideo = true, log = log)

    // ------------------------------------------------------------------
    // 5b. Skills Database, Battle Video Direct Audio & Arbitrary-Pet MP4 Skill Binding
    // ------------------------------------------------------------------
    private fun loadSkillsDb(): CachedSkillsDb {
        val cfgLm = loadManifest(CONFIG_PKG)
        val cfgBundle = cfgLm.parsed.bundles.firstOrNull()
            ?: throw IllegalStateException("ConfigPackage 清单为空")
        cachedSkillsDb?.let { if (it.cfgHash == cfgBundle.fhash) return it }
        val cfgBytes = readBundleBytesOrApk(CONFIG_PKG, cfgBundle.fhash)
            ?: throw IllegalStateException("本地缺少 ConfigPackage 缓存文件")
        val uCfg = UnityFsBundle.unpack(cfgBytes)
        val cfgSf = UnityFsBundle.parseSerializedFile(uCfg.mainSerializedNode().data)

        var moves: Map<Int, ConfigTables.MoveInfo> = emptyMap()
        var hideMoves: Map<Int, List<Int>> = emptyMap()
        var monsters: Map<Int, ConfigTables.MonsterEntry> = emptyMap()
        var skinToMon = HashMap<Int, Int>()
        var skinNames = HashMap<Int, String>()

        UnityFsBundle.findTextAsset(cfgSf, "moves")?.let { (_, raw) ->
            moves = ConfigTables.parseMovesScript(ConfigTables.extractTextAssetScript(raw).second)
        }
        UnityFsBundle.findTextAsset(cfgSf, "hide_moves")?.let { (_, raw) ->
            hideMoves = ConfigTables.parseHideMovesScript(ConfigTables.extractTextAssetScript(raw).second)
        }
        UnityFsBundle.findTextAsset(cfgSf, "monsters")?.let { (_, raw) ->
            monsters = ConfigTables.parseMonstersTextAssetRaw(raw)
        }
        UnityFsBundle.findTextAsset(cfgSf, "pet_skin")?.let { (_, raw) ->
            val (s2m, snm) = ConfigTables.parsePetSkinScript(ConfigTables.extractTextAssetScript(raw).second)
            skinToMon.putAll(s2m)
            skinNames.putAll(snm)
        }
        UnityFsBundle.findTextAsset(cfgSf, "pet_skin_poly")?.let { (_, raw) ->
            try {
                val poly = ConfigTables.parsePolyTextAssetRaw(raw)
                for (rec in poly.entries) {
                    if (rec.monId > 0) {
                        for (m in Regex("\\d+").findAll(rec.replaceId)) {
                            val rpid = m.value.toIntOrNull() ?: continue
                            if (rpid > 0 && rpid !in skinToMon) skinToMon[rpid] = rec.monId
                        }
                    }
                }
            } catch (_: Throwable) {
            }
        }

        // Reverse index: modelPid -> classic/reused skins that render using `ppets_<modelPid>`
        val reusedBy = HashMap<Int, MutableList<ReusedSkinRef>>()
        for ((mId, mEnt) in monsters) {
            val rid = mEnt.realId
            if (rid <= 0) continue
            var cur = rid
            val visited = hashSetOf(mId, cur)
            for (hop in 0 until 2) {
                val nxt = monsters[cur]?.realId ?: 0
                if (nxt <= 0 || !visited.add(nxt)) break
                cur = nxt
            }
            val ownId = skinToMon[mId] ?: mId
            val rootOwnId = skinToMon[cur] ?: cur
            if (ownId <= 0 || ownId == rootOwnId) continue
            val ownM = monsters[ownId]
            if (ownM == null && hideMoves[ownId].isNullOrEmpty()) continue
            val ownName = ownM?.name?.ifBlank { null } ?: "#$ownId"
            val skName = skinNames[mId] ?: mEnt.name.ifBlank { "#$mId" }
            reusedBy.getOrPut(cur) { ArrayList() }.add(ReusedSkinRef(mId, skName, ownId, ownName))
        }

        val db = CachedSkillsDb(cfgBundle.fhash, moves, hideMoves, monsters, skinToMon, skinNames, reusedBy)
        cachedSkillsDb = db
        return db
    }

    fun listPetSkills(pid: String): PetSkillProfile = synchronized(lock) {
        val pidS = cleanPid(pid)
        val pidI = pidS.toInt()
        val db = loadSkillsDb()
        val monSelf = db.monsters[pidI]
        val hasOwn = !db.hideMoves[pidI].isNullOrEmpty() ||
            (monSelf != null && (monSelf.learnMoves.isNotEmpty() || monSelf.extraMoves.isNotEmpty()))
        val ownerId = if (hasOwn) pidI else (db.skinToMon[pidI] ?: pidI)
        val mon = db.monsters[ownerId]
        // Descending order so newly released fifth skills (higher ID, e.g. #37808 over #32669) always come first!
        val fifthIds = db.hideMoves[ownerId].orEmpty().distinct().sortedDescending()
        val seen = HashSet<Int>()
        val items = ArrayList<PetSkillItem>()

        fun addId(sid: Int, isFifth: Boolean, reusedOwnerName: String = "") {
            if (sid <= 0 || !seen.add(sid)) return
            val mv = db.moves[sid]
            val baseName = mv?.name?.ifBlank { "技能 #$sid" } ?: "技能 #$sid"
            val fullName = if (reusedOwnerName.isNotEmpty()) "$baseName [复用·$reusedOwnerName]" else baseName
            items.add(
                PetSkillItem(
                    id = sid,
                    name = fullName,
                    category = mv?.category ?: 2,
                    categoryLabel = mv?.categoryLabel ?: "特攻",
                    power = mv?.power ?: 0,
                    isFifth = isFifth,
                )
            )
        }
        for (sid in fifthIds) addId(sid, true)
        if (mon != null) {
            for (sid in mon.extraMoves.reversed()) addId(sid, false)
            for (sid in mon.learnMoves.reversed()) addId(sid, false)
        }
        // Also surface skills of other monsters whose classic/reused skins share this model (e.g. #1400812 / #3403 -> #4911)
        var modelPidInt = pidI
        val petLmOpt = try { loadManifest(PET_PKG) } catch (_: Throwable) { null }
        if (petLmOpt != null && petLmOpt.parsed.bundleByName["ppets_$modelPidInt"] == null) {
            var cur = pidI
            val visited = hashSetOf(cur)
            for (hop in 0 until 3) {
                val rid = db.monsters[cur]?.realId ?: 0
                if (rid <= 0 || !visited.add(rid)) break
                if (petLmOpt.parsed.bundleByName["ppets_$rid"] != null) {
                    modelPidInt = rid
                    break
                }
                cur = rid
            }
        }
        val reusedOwnersSeen = hashSetOf(ownerId)
        for (rref in db.reusedBy[modelPidInt].orEmpty()) {
            if (!reusedOwnersSeen.add(rref.ownerMonId)) continue
            val rMon = db.monsters[rref.ownerMonId]
            for (sid in db.hideMoves[rref.ownerMonId].orEmpty().distinct().sortedDescending()) {
                addId(sid, true, rref.ownerMonName)
            }
            if (rMon != null) {
                for (sid in rMon.extraMoves.reversed()) addId(sid, false, rref.ownerMonName)
                for (sid in rMon.learnMoves.reversed()) addId(sid, false, rref.ownerMonName)
            }
        }
        val petName = db.skinNames[pidI] ?: monSelf?.name?.ifBlank { null } ?: mon?.name ?: cachedNameMap[pidS] ?: "#$pidS"
        PetSkillProfile(
            petId = pidS,
            petName = petName,
            ownerMonId = ownerId,
            fifthSkillIds = fifthIds,
            skills = items,
        )
    }

    fun getBattleVideoAudioEnabled(): Boolean = synchronized(lock) {
        try {
            val defLm = loadManifest(HEAD_PKG)
            val b = defLm.parsed.bundleByName["game_ui_battle"] ?: return@synchronized false
            val bytes = readBundleBytesOrApk(HEAD_PKG, b.fhash) ?: return@synchronized false
            SkillTimelinePatcher.readBattleVideoDirectAudioEnabled(bytes)
        } catch (_: Throwable) {
            false
        }
    }

    fun setBattleVideoAudioEnabled(enabled: Boolean, log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 正在安全停止赛尔号...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val defLm = loadManifest(HEAD_PKG)
        val b = defLm.parsed.bundleByName["game_ui_battle"]
            ?: throw IllegalStateException("DefaultPackage 中未找到 game_ui_battle")
        val records = loadActiveSwaps()
        if (!enabled) {
            val rec = records.firstOrNull { it.pkg == HEAD_PKG && it.bundleName == "game_ui_battle" && it.kind == "battle_audio" }
            if (rec != null) {
                return@synchronized restore(onlyPid = rec.targetPid, onlyVideo = false, log = log)
            }
            val curBytes = readBundleBytesOrApk(HEAD_PKG, b.fhash)
                ?: throw IllegalStateException("本地未找到 game_ui_battle 缓存")
            val (patched, _) = SkillTimelinePatcher.patchBattleVideoDirectAudio(curBytes, false)
            val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, patched)
            commitManifestUpdates(defLm, listOf(YooManifest.PatchUpdate(b, nh, nc, ns)))
            log("[战斗视频声音] 已还原 game_ui_battle 为静音模式")
            return@synchronized "已还原战斗视频为官方静音模式"
        }

        val curBytes = readBundleBytesOrApk(HEAD_PKG, b.fhash)
            ?: downloadRawCdnBundleBytes(HEAD_PKG, b)
        val remotePath = remoteBundleDataPath(HEAD_PKG, b.fhash)
        val origBak = if (bridge.exists(remotePath)) {
            preserveOriginalBundle(HEAD_PKG, b.fhash, remotePath)
        } else {
            val bf = File(backupDir, "${HEAD_PKG}_${b.fhash}.bundle")
            if (!bf.isFile) bf.writeBytes(curBytes)
            bf
        }
        val (patched, cnt) = SkillTimelinePatcher.patchBattleVideoDirectAudio(curBytes, true)
        val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, patched)
        commitManifestUpdates(defLm, listOf(YooManifest.PatchUpdate(b, nh, nc, ns)))
        upsertRecord(records, HEAD_PKG, "0", "战斗视频直出声音", "battle_audio", b, nh, origBak)
        saveActiveSwaps(records)
        log("[战斗视频声音] 已开启 game_ui_battle 直出声音（修改 $cnt 个 VideoPlayer -> Direct）")
        "已开启战斗视频直出声音（重启游戏生效）！"
    }

    fun installPetSkillVideo(
        targetPid: String,
        skillId: Int,
        mp4Bytes: ByteArray,
        sourceSeqMode: String = "__hit_tail__:auto",
        enableAudio: Boolean = true,
        sourceLabel: String = "自定义MP4大招",
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val pidS = cleanPid(targetPid)
        val profile = listPetSkills(pidS)
        val effSkillId = when {
            skillId > 0 -> skillId
            profile.fifthSkillIds.isNotEmpty() -> profile.fifthSkillIds.first()
            profile.skills.isNotEmpty() -> profile.skills.first().id
            else -> throw IllegalStateException("未能自动识别精灵 #$pidS 的技能 ID，请手动填写")
        }
        val skillInfo = profile.skills.firstOrNull { it.id == effSkillId }
        val skillCat = skillInfo?.category ?: 2

        val petLm = loadManifest(PET_PKG)
        val db = loadSkillsDb()
        var modelPid = pidS
        if (petLm.parsed.bundleByName["ppets_$modelPid"] == null) {
            var cur = pidS.toIntOrNull() ?: 0
            val visited = HashSet<Int>().apply { add(cur) }
            for (hop in 0 until 3) {
                val rid = db.monsters[cur]?.realId ?: 0
                if (rid <= 0 || !visited.add(rid)) break
                if (petLm.parsed.bundleByName["ppets_$rid"] != null) {
                    modelPid = rid.toString()
                    break
                }
                cur = rid
            }
        }
        val petBundleName = "ppets_$modelPid"
        val petBundle = petLm.parsed.bundleByName[petBundleName]
            ?: throw IllegalStateException("PetAnimPackage 中未找到精灵 #$pidS 的模型包 $petBundleName")
        if (modelPid != pidS) {
            log("[技能大招] 精灵 #$pidS (${profile.petName}) 复用模型包 $petBundleName，已自动穿透挂载")
        }

        val petBytes = readBundleBytesOrApk(PET_PKG, petBundle.fhash)
            ?: run {
                log("[技能大招] 模型 $petBundleName 未缓存，正在从官服 CDN 拉取...")
                downloadRawCdnBundleBytes(PET_PKG, petBundle)
            }
        val petRemote = remoteBundleDataPath(PET_PKG, petBundle.fhash)
        val origPetBak = if (bridge.exists(petRemote)) {
            preserveOriginalBundle(PET_PKG, petBundle.fhash, petRemote)
        } else {
            val bf = File(backupDir, "${PET_PKG}_${petBundle.fhash}.bundle")
            if (!bf.isFile) bf.writeBytes(petBytes)
            bf
        }

        // Find or pull an official pgame_videos_* template bundle
        val tplBundle = listOf("pgame_videos_4853", "pgame_videos_4706", "pgame_videos_1400691")
            .firstNotNullOfOrNull { petLm.parsed.bundleByName[it] }
            ?: petLm.parsed.bundles.firstOrNull { it.name.startsWith(GAME_VIDEO_PREFIX) }
            ?: throw IllegalStateException("PetAnimPackage 中未找到官方 pgame_videos_* 视频模板包")
        val tplBytes = readBundleBytesOrApk(PET_PKG, tplBundle.fhash)
            ?: run {
                log("[技能大招] 正在从官服 CDN 拉取视频模板包 ${tplBundle.name}...")
                downloadRawCdnBundleBytes(PET_PKG, tplBundle)
            }

        val videoName = "seerskin_${pidS}_${effSkillId}"
        val reusedRefs = modelPid.toIntOrNull()?.let { db.reusedBy[it] }.orEmpty()
        val extraAliasPids = buildList {
            add(modelPid)
            add(profile.ownerMonId.toString())
            for (rref in reusedRefs) {
                add(rref.skinPid.toString())
                add(rref.ownerMonId.toString())
            }
        }.filter { it.isNotBlank() && it != "0" && it != pidS }.distinct()
        val virtVid = SkillTimelinePatcher.buildVirtualVideoClipBundle(
            templateBundleBytes = tplBytes,
            petId = pidS,
            videoName = videoName,
            mp4Bytes = mp4Bytes,
            extraAliasPids = extraAliasPids,
        )
        val virtBundleName = virtVid.bundleName
        val (vh, vc, vsz) = writePatchedCacheBundle(PET_PKG, virtVid.bundleBytes)

        val (patchedPetBytes, usedBaseSeq) = SkillTimelinePatcher.injectSkillVideoSequence(
            petBundleBytes = petBytes,
            skillId = effSkillId,
            videoName = videoName,
            sourceSeqMode = sourceSeqMode,
            skillCategory = skillCat,
            triggerFrame = 0,
        )
        val (ph, pc, psz) = writePatchedCacheBundle(PET_PKG, patchedPetBytes)

        // Append virtual bundle & all alias asset paths into PetAnimPackage manifest atomically
        val existingVirtIdx = petLm.parsed.bundles.indexOfFirst { it.name.equals(virtBundleName, ignoreCase = true) }
        val virtBundleId = if (existingVirtIdx >= 0) existingVirtIdx else petLm.parsed.bundles.size
        val virtRec = YooManifest.BundleRecord(
            index = virtBundleId,
            name = virtBundleName,
            unityCrc = 0,
            fhash = vh,
            fcrc = vc,
            fsize = vsz,
            isRaw = false,
            loadMethod = 0,
            tags = emptyList(),
            refIds = IntArray(0),
            off = 0,
            fhashOff = 0,
            fcrcOff = 0,
            fsizeOff = 0,
        )
        val virtAssets = virtVid.allAssetPaths.map { ap ->
            YooManifest.AssetRecord(
                address = "",
                assetPath = ap,
                assetGuid = "",
                bundleId = virtBundleId,
                dependIds = IntArray(0),
            )
        }
        commitManifestRebuilt(
            lm = petLm,
            bundleUpdates = mapOf(
                petBundle.name to Triple(ph, pc, psz),
                virtBundleName to Triple(vh, vc, vsz),
            ),
            extraAssets = virtAssets,
            extraBundles = listOf(virtRec),
        )

        val skillVidDir = File(backupDir, "skill_videos").apply { mkdirs() }
        val cachedMp4 = File(skillVidDir, "$videoName.mp4")
        try {
            if (!cachedMp4.isFile || cachedMp4.length() != mp4Bytes.size.toLong()) {
                cachedMp4.writeBytes(mp4Bytes)
            }
        } catch (_: Throwable) {}

        val records = loadActiveSwaps()
        val aliasJsonArr = JSONArray()
        for (ap in virtVid.allAssetPaths) aliasJsonArr.put(ap)
        val extra = JSONObject().apply {
            put("skillId", effSkillId)
            put("skillName", skillInfo?.name ?: "#$effSkillId")
            put("modelPid", modelPid)
            put("videoName", videoName)
            put("virtualBundleName", virtBundleName)
            put("aliasAssetPaths", aliasJsonArr)
            put("sourceSeq", usedBaseSeq)
            put("sourceSeqMode", sourceSeqMode)
            put("sourceLabel", sourceLabel)
            put("mp4Path", cachedMp4.absolutePath)
            put("virtFhash", vh)
            put("virtFcrc", vc)
            put("virtFsize", vsz)
        }
        val labelTxt = "大招 #${effSkillId} ${skillInfo?.name ?: ""} ← $sourceLabel"
        upsertRecord(records, PET_PKG, pidS, labelTxt, "skill_video", petBundle, ph, origPetBak, extra.toString())
        saveActiveSwaps(records)

        if (enableAudio && !getBattleVideoAudioEnabled()) {
            try {
                setBattleVideoAudioEnabled(true, log)
            } catch (e: Throwable) {
                log("[战斗视频声音] 自动开启跳过：${e.message}")
            }
        }
        val reuseNote = if (modelPid != pidS) "，复用模型 $petBundleName" else ""
        log("[技能大招] 已为 #$pidS ${profile.petName} 的技能 #$effSkillId (${skillInfo?.name ?: ""}) 绑定高清 MP4 大招（收招底板：$usedBaseSeq$reuseNote，${mp4Bytes.size / 1024} KB）")
        "已为 #$pidS ${profile.petName} 的 #${effSkillId} ${skillInfo?.name ?: ""} 绑定高清 MP4 大招$reuseNote，重启游戏生效！"
    }

    // ------------------------------------------------------------------
    // 6. Special Call Swap (ConfigPackage monsters.bytes + pet_skin_poly + atomic Effects aliases)
    // ------------------------------------------------------------------
    fun applyPreset4950To1400871(log: (String) -> Unit = {}): String = installSpecialCall(
        targetPid = "4950",
        realId = "1400871",
        transformId = "2900871",
        polyUpdates = mapOf(1 to "2900871"),
        headPairs = listOf("4950" to "1400871", "290004950" to "2900871"),
        presetLabel = "帝皇之戎跨架构→1400871",
        log = log,
    )

    fun installSpecialCall(
        targetPid: String,
        realId: String,
        transformId: String? = null,
        extraMonsterIds: List<String> = emptyList(),
        polyUpdates: Map<Int, String> = emptyMap(),
        headPairs: List<Pair<String, String>> = emptyList(),
        presetLabel: String = "",
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }

        val tPid = cleanPid(targetPid).toInt()
        val rId = cleanPid(realId).toInt()
        val trId = transformId?.trim()?.takeIf { it.isNotEmpty() }?.let { cleanPid(it).toInt() }

        val cfgLm = loadManifest(CONFIG_PKG)
        val cfgHit = cfgLm.parsed.findAsset(CONFIG_MONSTERS_PATH)
            ?: cfgLm.parsed.assets.firstOrNull { it.first.lowercase().endsWith("/monsters.bytes") }
                ?.let { it.first to cfgLm.parsed.bundles[it.second] }
            ?: throw IllegalStateException("ConfigPackage 中未找到 monsters.bytes")
        val cfgBundle = cfgHit.second
        val cfgRemote = remoteBundleDataPath(CONFIG_PKG, cfgBundle.fhash)
        val cfgBytes = readBundleBytesOrApk(CONFIG_PKG, cfgBundle.fhash)
            ?: throw IllegalStateException("本地缺少 ConfigPackage 缓存文件")
        val origCfgBak = preserveOriginalBundle(CONFIG_PKG, cfgBundle.fhash, cfgRemote)

        val uCfg = UnityFsBundle.unpack(cfgBytes)
        val cfgMain = uCfg.mainSerializedNode()
        val cfgSf = UnityFsBundle.parseSerializedFile(cfgMain.data)
        val replacements = LinkedHashMap<Long, ByteArray>()

        val monsterEdits = LinkedHashMap<Int, Pair<Int?, Int?>>()
        monsterEdits[tPid] = rId to trId
        for (eidStr in extraMonsterIds) {
            val eid = cleanPid(eidStr).toInt()
            monsterEdits[eid] = rId to trId
        }

        val (monObj, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters")
            ?: throw IllegalStateException("未在 ConfigPackage 中定位到 monsters TextAsset")
        replacements[monObj.pathId] = ConfigTables.patchMonstersTextAssetRaw(monRaw, monsterEdits)
        log("[配置] monsters.bytes 已更新 ${monsterEdits.keys} -> RealId=$rId, Transform=$trId")

        var polyPatched = false
        if (polyUpdates.isNotEmpty()) {
            val polyHit = UnityFsBundle.findTextAsset(cfgSf, "pet_skin_poly")
            if (polyHit != null) {
                replacements[polyHit.first.pathId] = ConfigTables.patchPolyTextAssetRaw(polyHit.second, polyUpdates)
                polyPatched = true
                log("[配置] pet_skin_poly 已更新索引 $polyUpdates")
            }
        }

        cfgMain.data = UnityFsBundle.rebuildSerializedFile(cfgSf, replacements)
        val packedCfg = UnityFsBundle.pack(uCfg)
        val (ch, cc, csz) = writePatchedCacheBundle(CONFIG_PKG, packedCfg)
        commitManifestUpdates(cfgLm, listOf(YooManifest.PatchUpdate(cfgBundle, ch, cc, csz)))

        val records = loadActiveSwaps()
        val cfgLabel = presetLabel.ifEmpty { "改调用 #$rId" + (if (trId != null) "/#$trId" else "") }
        val cfgExtra = JSONObject().apply {
            put("realId", rId.toString())
            if (trId != null) put("transformId", trId.toString())
            put("extraMonsterIds", JSONArray(extraMonsterIds))
            put("polyUpdates", JSONObject().apply {
                polyUpdates.forEach { (k, v) -> put(k.toString(), v) }
            })
            put("headPairs", JSONArray().apply {
                headPairs.forEach { (a, b) -> put(JSONArray(listOf(a, b))) }
            })
            if (presetLabel.isNotEmpty()) put("presetLabel", presetLabel)
        }.toString()
        upsertRecord(records, CONFIG_PKG, tPid.toString(), cfgLabel, "special_call", cfgBundle, ch, origCfgBak, cfgExtra)

        // Single atomic DefaultPackage transaction: headPairs + SkillTimeline Effects routing aliases
        val headLm = loadManifest(HEAD_PKG)
        val headBundleCache = LinkedHashMap<String, Pair<YooManifest.BundleRecord, UnityFsBundle.Bundle>>()
        val headModTargets = ArrayList<Triple<String, String, YooManifest.BundleRecord>>()
        val headUpdates = LinkedHashMap<String, Triple<String, String, Long>>()
        val extraEffectAssets = ArrayList<YooManifest.AssetRecord>()
        var effectAliasCount = 0

        for ((hTargetRaw, hSrcRaw) in headPairs) {
            try {
                val ht = cleanPid(hTargetRaw)
                val hs = cleanPid(hSrcRaw)
                val thHit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(ht)) ?: continue
                val shHit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(hs)) ?: continue
                val thB = thHit.second
                val shB = shHit.second
                val srcBytes = readBundleBytesOrApk(HEAD_PKG, shB.fhash) ?: continue
                val tgtBytes = if (thB.name in headBundleCache) null else readBundleBytesOrApk(HEAD_PKG, thB.fhash)
                if (thB.name !in headBundleCache && tgtBytes == null) continue
                preserveOriginalBundle(HEAD_PKG, thB.fhash, remoteBundleDataPath(HEAD_PKG, thB.fhash))

                val srcBundle = UnityFsBundle.unpack(srcBytes)
                val srcSf = UnityFsBundle.parseSerializedFile(srcBundle.mainSerializedNode().data)
                val srcTex = UnityFsBundle.listTexture2Ds(srcSf).firstOrNull { it.name == hs } ?: continue
                val srcBmp = UnityFsBundle.decodeTexture2D(srcBundle, srcTex)
                val entry = headBundleCache.getOrPut(thB.name) { thB to UnityFsBundle.unpack(tgtBytes!!) }
                UnityFsBundle.patchTexture2D(entry.second, ht, srcBmp, astcQuality = 20.0f)
                srcBmp.recycle()
                headModTargets.add(Triple(ht, getPetName(hs), thB))
                File(headCacheDir, "$ht.png").delete()
            } catch (e: Throwable) {
                log("[头像] 跳过多形态头像同步 $hTargetRaw ← $hSrcRaw：${e.message}")
            }
        }

        for ((bname, pair) in headBundleCache) {
            val (hb, uBundle) = pair
            val packed = UnityFsBundle.pack(uBundle)
            val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, packed)
            headUpdates[bname] = Triple(nh, nc, ns)
        }
        for ((ht, skinLbl, hb) in headModTargets) {
            val bakFile = File(backupDir, "$HEAD_PKG/${hb.fhash.take(2)}/${hb.fhash}/__data")
            val nh = headUpdates[hb.name]?.first ?: continue
            upsertRecord(records, HEAD_PKG, ht, skinLbl, "special_call", hb, nh, bakFile)
        }

        // Inject SkillTimeline Effects routing aliases when target lacks its own effects bundle
        val srcEffName = "skilltimeline_effects_$rId"
        val dstEffName = "skilltimeline_effects_$tPid"
        val srcEffB = headLm.parsed.bundleByName[srcEffName]
        if (srcEffB != null && headLm.parsed.bundleByName[dstEffName] == null) {
            val effRemote = remoteBundleDataPath(HEAD_PKG, srcEffB.fhash)
            val curEffBytes = readBundleBytesOrApk(HEAD_PKG, srcEffB.fhash)
            if (curEffBytes != null) {
                val origEffBak = preserveOriginalBundle(HEAD_PKG, srcEffB.fhash, effRemote)
                val effBundle = UnityFsBundle.unpack(curEffBytes)
                val addedCnt = UnityFsBundle.addSkillTimelineEffectAliases(effBundle, rId.toString(), tPid.toString())
                val effNewHash = if (addedCnt > 0) {
                    val packedEff = UnityFsBundle.pack(effBundle)
                    val (eh, ec, esz) = writePatchedCacheBundle(HEAD_PKG, packedEff)
                    headUpdates[srcEffB.name] = Triple(eh, ec, esz)
                    eh
                } else {
                    srcEffB.fhash
                }

                val srcPrefixLower = "assets/skilltimeline/effects/$rId/"
                val matchedAliasPaths = ArrayList<String>()
                val aliasPaths = ArrayList<String>()
                for (ar in headLm.parsed.assetRecords) {
                    if (ar.bundleId == srcEffB.index && ar.assetPath.lowercase().startsWith(srcPrefixLower)) {
                        val fname = ar.assetPath.substringAfterLast('/')
                        val aliasPath = "Assets/SkillTimeline/Effects/$tPid/$fname"
                        matchedAliasPaths.add(aliasPath)
                        if (headLm.parsed.findAsset(aliasPath) == null) {
                            aliasPaths.add(aliasPath)
                            extraEffectAssets.add(
                                YooManifest.AssetRecord(
                                    address = "",
                                    assetPath = aliasPath,
                                    assetGuid = "",
                                    bundleId = srcEffB.index,
                                    dependIds = ar.dependIds.copyOf(),
                                )
                            )
                        }
                    }
                }
                if (aliasPaths.isNotEmpty()) {
                    val prevAliases = records.firstOrNull {
                        it.pkg == HEAD_PKG && it.bundleName == srcEffB.name && it.targetPid == tPid.toString()
                    }?.let { old ->
                        val arr = parseExtraJson(old.extraJson).optJSONArray("aliasAssetPaths")
                        (0 until (arr?.length() ?: 0)).mapNotNull { arr?.optString(it)?.takeIf { s -> s.isNotEmpty() } }
                    }.orEmpty()
                    val mergedAliases = (prevAliases + aliasPaths).distinct()
                    val effExtra = JSONObject().apply {
                        put("aliasAssetPaths", JSONArray(mergedAliases))
                    }.toString()
                    upsertRecord(records, HEAD_PKG, tPid.toString(), cfgLabel, "special_call", srcEffB, effNewHash, origEffBak, effExtra)
                    log("[时间轴路由] 已为 #$tPid 新增 ${aliasPaths.size} 条 SkillTimeline 演出入口（共匹配 ${matchedAliasPaths.size} 条）-> $srcEffName")
                }
                effectAliasCount = matchedAliasPaths.size
            } else {
                log("[时间轴路由] 提示：本地未缓存 $srcEffName，跳过变形前演出路由注入（请先在游戏内查看一次 #$rId）")
            }
        }

        if (headUpdates.isNotEmpty() || extraEffectAssets.isNotEmpty()) {
            if (extraEffectAssets.isNotEmpty()) {
                commitManifestRebuilt(headLm, headUpdates, extraAssets = extraEffectAssets)
            } else {
                val updatesList = headUpdates.entries.mapNotNull { (bname, triple) ->
                    headLm.parsed.bundleByName[bname]?.let { YooManifest.PatchUpdate(it, triple.first, triple.second, triple.third) }
                }
                commitManifestUpdates(headLm, updatesList)
            }
            log("[清单] DefaultPackage 已原子更新（头像 ${headModTargets.size} 项，演出路由 $effectAliasCount 条）")
        }

        saveActiveSwaps(records)
        buildString {
            append("多形态改调用已生效：#$tPid → #$rId")
            if (trId != null) append("（变形 #$trId）")
            if (polyPatched) append(" · 已同步变身表")
            if (effectAliasCount > 0) append(" · 已注入 $effectAliasCount 条演出路由")
            append("，重启游戏生效！")
        }
    }

    private fun clearHeadCacheForPid(pid: String) {
        val pidS = pid.trim()
        if (pidS.isEmpty()) return
        try {
            File(headCacheDir, "$pidS.png").delete()
            avatarMemCache.remove("h_$pidS")
            avatarMemCache.remove("t_$pidS")
        } catch (_: Throwable) {
        }
    }

    /**
     * Render a crisp full-body standby frame-0 bitmap from a PetAnimPackage or compiled SWF bundle
     * (supporting split-atlas share_assets_swf dependency bundles).
     */
    private fun renderFullModelBitmapFromBytes(
        effSkinPid: String,
        skinBytes: ByteArray,
        petLm: LoadedManifest?,
        size: Int = 512,
    ): Bitmap? {
        return try {
            val bundle = UnityFsBundle.unpack(skinBytes)
            val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
            var atlasTex = UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            var atlasOwner = bundle
            if (atlasTex == null && petLm != null) {
                val depCands = ArrayList<YooManifest.BundleRecord>()
                val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(effSkinPid))
                val rec = hit?.let { petLm.parsed.findAssetRecord(it.first) }
                if (rec != null) {
                    for (bid in rec.dependIds) {
                        val depB = petLm.parsed.bundles.getOrNull(bid) ?: continue
                        if ("share_assets_swf" in depB.name.lowercase()) depCands.add(depB)
                    }
                }
                for (nm in listOf(
                    "petanimpackage_share_assets_swf_$effSkinPid.bundle",
                    "petanimpackage_share_assets_swf_$effSkinPid",
                )) {
                    petLm.parsed.bundleByName[nm]?.let { b ->
                        if (depCands.none { it.index == b.index }) depCands.add(b)
                    }
                }
                for (depB in depCands) {
                    val depBytes = readBundleBytesOrApk(PET_PKG, depB.fhash) ?: continue
                    val depBundle = UnityFsBundle.unpack(depBytes)
                    val depSf = UnityFsBundle.parseSerializedFile(depBundle.mainSerializedNode().data)
                    val depTex = UnityFsBundle.listTexture2Ds(depSf).firstOrNull()
                    if (depTex != null && depTex.width > 0 && depTex.height > 0) {
                        atlasTex = depTex
                        atlasOwner = depBundle
                        break
                    }
                }
            }
            if (atlasTex == null) return null
            val frame0 = PetThumbnailRenderer.extractStandbyFrame0(
                bundle = bundle,
                texWidthOverride = atlasTex.width,
                texHeightOverride = atlasTex.height,
            ) ?: return null
            val atlasBmp = UnityFsBundle.decodeTexture2D(atlasOwner, atlasTex, premultiplyAlpha = true, maxDim = 2048)
            try {
                PetThumbnailRenderer.renderFrame0Bitmap(atlasBmp, frame0, size = size)
            } finally {
                atlasBmp.recycle()
            }
        } catch (_: Throwable) {
            null
        }
    }

    /**
     * Render a crisp 200x200 head icon directly from a PetAnimPackage bundle's standby frame 0.
     */
    private fun renderHeadBitmapFromSkinBytes(
        effSkinPid: String,
        skinBytes: ByteArray,
        petLm: LoadedManifest,
    ): Bitmap? {
        val fullThumb = renderFullModelBitmapFromBytes(effSkinPid, skinBytes, petLm, size = 320) ?: return null
        return try {
            PetThumbnailRenderer.smartCropHead200(fullThumb)
        } finally {
            fullThumb.recycle()
        }
    }

    // ------------------------------------------------------------------
    // 7. Byte-Exact Restore (Single / Video-only / All) + Live Status & Reload
    // ------------------------------------------------------------------
    fun restore(
        onlyPid: String? = null,
        onlyVideo: Boolean = false,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 正在安全关闭赛尔号...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val records = loadActiveSwaps()
        val targets = when {
            onlyPid != null && onlyVideo -> records.filter { it.targetPid == onlyPid && it.kind == "pet_video" }
            onlyPid != null -> records.filter { it.targetPid == onlyPid && it.kind != "pet_video" }
            else -> records.toList()
        }
        if (targets.isEmpty()) return "当前没有需要还原的记录。"

        val keepRecords = if (onlyPid != null) {
            records.filterNot { it in targets }.toMutableList()
        } else {
            mutableListOf()
        }
        val sharedActiveBundles = keepRecords.map { it.pkg to it.bundleName }.toSet()

        val byPkg = targets.groupBy { it.pkg }
        var restoredBundles = 0
        val restoredHeadPids = HashSet<String>()

        for ((pkg, list) in byPkg) {
            val lm = loadManifest(pkg)
            val bundleUpdates = LinkedHashMap<String, Triple<String, String, Long>>()
            val rmAssetPathsLower = HashSet<String>()
            val rmBundleNames = HashSet<String>()
            val seenBundles = HashSet<String>()
            val partialHeadReverts = LinkedHashMap<String, MutableList<ActiveSwapRecord>>()
            val partialSkillSeqReverts = LinkedHashMap<String, MutableSet<Int>>()
            val keepBundleSkills = keepRecords.mapNotNull { kr ->
                if (kr.pkg == PET_PKG && kr.kind == "skill_video") {
                    val s = parseExtraJson(kr.extraJson).optInt("skillId", 0)
                    if (s > 0) (kr.bundleName to s) else null
                } else null
            }.toSet()

            for (rec in list) {
                if (pkg == HEAD_PKG) restoredHeadPids.add(rec.targetPid)
                val extObj = parseExtraJson(rec.extraJson)
                val aliases = extObj.optJSONArray("aliasAssetPaths")
                if (aliases != null) {
                    for (i in 0 until aliases.length()) {
                        val ap = aliases.optString(i, "")
                        if (ap.isNotEmpty()) rmAssetPathsLower.add(ap.lowercase())
                    }
                }
                val vbn = extObj.optString("virtualBundleName", "")
                if (vbn.isNotEmpty()) rmBundleNames.add(vbn)
                if (onlyPid != null && (pkg to rec.bundleName) in sharedActiveBundles) {
                    // Shared head bundle (300 pet heads per bundle): NEVER skip! Surgically restore this pet's original
                    // 200x200 head from the pristine backup into the live shared bundle while preserving other active pets!
                    if (pkg == HEAD_PKG && "pet_head" in rec.bundleName.lowercase()) {
                        partialHeadReverts.getOrPut(rec.bundleName) { ArrayList() }.add(rec)
                    } else if (pkg == PET_PKG && rec.kind == "skill_video") {
                        val sid = extObj.optInt("skillId", 0)
                        if (sid > 0 && (rec.bundleName to sid) !in keepBundleSkills) {
                            partialSkillSeqReverts.getOrPut(rec.bundleName) { HashSet() }.add(sid)
                        }
                    } else {
                        log("[还原] 跳过共享包 $pkg / ${rec.bundleName}（其余活跃记录仍在引用，全部还原可彻底恢复）")
                    }
                    continue
                }
                if (!seenBundles.add(rec.bundleName)) continue
                val curBundle = lm.parsed.bundleByName[rec.bundleName] ?: continue
                val bakFile = File(rec.backupPath)
                var origBytes: ByteArray? = if (bakFile.isFile) bakFile.readBytes() else null
                if (origBytes == null) {
                    // Fallback: read pristine original from base.apk or official CDN if backup file was ever cleaned
                    origBytes = readBundleBytesOrApk(pkg, rec.origFhash) ?: try {
                        downloadRawCdnBundleBytes(
                            pkg,
                            curBundle.copy(fhash = rec.origFhash, fcrc = rec.origFcrc, fsize = rec.origFsize),
                        )
                    } catch (_: Throwable) {
                        null
                    }
                }
                if (origBytes != null) {
                    bridge.writeBytes(remoteBundleDataPath(pkg, rec.origFhash), origBytes)
                    bridge.writeBytes(
                        remoteBundleInfoPath(pkg, rec.origFhash),
                        YooManifest.buildCacheInfoBytes(rec.origFcrc, rec.origFsize),
                    )
                }
                bundleUpdates[rec.bundleName] = Triple(rec.origFhash, rec.origFcrc, rec.origFsize)
                restoredBundles++
                log("[还原] $pkg / ${rec.bundleName} -> 官方原版 (${rec.origFhash.take(10)}...)")
            }

            // Surgically remove reverted moves_<sid> sequences from shared ppets_* bundles (reused skins)
            for ((bname, rmSids) in partialSkillSeqReverts) {
                if (bname in bundleUpdates) continue
                val curBundle = lm.parsed.bundleByName[bname] ?: continue
                val curBytes = readBundleBytesOrApk(PET_PKG, curBundle.fhash) ?: continue
                try {
                    val patched = SkillTimelinePatcher.removeSkillVideoSequences(curBytes, rmSids)
                    if (patched != null) {
                        val (nh, nc, ns) = writePatchedCacheBundle(PET_PKG, patched)
                        bundleUpdates[bname] = Triple(nh, nc, ns)
                        restoredBundles++
                        for (i in keepRecords.indices) {
                            val kr = keepRecords[i]
                            if (kr.pkg == PET_PKG && kr.bundleName == bname) {
                                keepRecords[i] = kr.copy(newFhash = nh)
                            }
                        }
                        log("[还原] 已从共享模型包 $bname 精准移除已还原技能序列 (${rmSids.joinToString()})")
                    }
                } catch (e: Throwable) {
                    log("[还原] 局部清理共享模型包 $bname 失败：${e.message}")
                }
            }

            val officialHeadManifest = if (pkg == HEAD_PKG) fetchOfficialManifest(HEAD_PKG, lm.version) else null
            // Surgically revert individual pet heads inside shared DefaultPackage head bundles
            for ((bname, revertRecs) in partialHeadReverts) {
                val curBundle = lm.parsed.bundleByName[bname] ?: continue
                val sampleRec = revertRecs.first()
                val bakFile = File(sampleRec.backupPath)
                val origBundleBytes = fetchPristineHeadBundleBytes(
                    lm,
                    bname,
                    fallbackBakFile = bakFile,
                    officialManifest = officialHeadManifest,
                )
                    ?: readBundleBytesOrApk(HEAD_PKG, sampleRec.origFhash)
                    ?: try {
                        downloadRawCdnBundleBytes(
                            HEAD_PKG,
                            curBundle.copy(
                                fhash = sampleRec.origFhash,
                                fcrc = sampleRec.origFcrc,
                                fsize = sampleRec.origFsize,
                            ),
                        )
                    } catch (_: Throwable) {
                        null
                    }
                val curBundleBytes = readBundleBytesOrApk(HEAD_PKG, curBundle.fhash)
                if (origBundleBytes == null || curBundleBytes == null) {
                    log("[还原] 共享头像包 $bname 缺少原包或当前包，无法局部还原头像（请点「一键恢复全部官方头像包」）")
                    continue
                }
                try {
                    val origU = UnityFsBundle.unpack(origBundleBytes)
                    val origSf = UnityFsBundle.parseSerializedFile(origU.mainSerializedNode().data)
                    val origTextures = UnityFsBundle.listTexture2Ds(origSf)
                    val curU = UnityFsBundle.unpack(curBundleBytes)
                    var patchedAny = false
                    for (rr in revertRecs) {
                        val origTex = origTextures.firstOrNull {
                            it.name == rr.targetPid || it.name.equals(rr.targetPid, ignoreCase = true)
                        } ?: continue
                        val origBmp = UnityFsBundle.decodeTexture2D(origU, origTex)
                        try {
                            UnityFsBundle.patchTexture2D(curU, rr.targetPid, origBmp, astcQuality = 20.0f)
                            patchedAny = true
                            log("[还原] 已将共享头像包 $bname 中 #${rr.targetPid} 精准还原为官方原版头像")
                        } finally {
                            origBmp.recycle()
                        }
                    }
                    if (patchedAny) {
                        val packed = UnityFsBundle.pack(curU)
                        val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, packed)
                        bundleUpdates[bname] = Triple(nh, nc, ns)
                        restoredBundles++
                        // Update remaining active records pointing to this shared head bundle so live status stays green
                        for (i in keepRecords.indices) {
                            val kr = keepRecords[i]
                            if (kr.pkg == HEAD_PKG && kr.bundleName == bname) {
                                keepRecords[i] = kr.copy(newFhash = nh)
                            }
                        }
                    }
                } catch (e: Throwable) {
                    log("[还原] 局部还原共享头像包 $bname 失败：${e.message}")
                }
            }

            // During full restore, also sweep any drifted/orphaned pet_head_* bundles back to official CDN state
            if (onlyPid == null && pkg == HEAD_PKG && officialHeadManifest != null) {
                for (b in lm.parsed.bundles) {
                    if ("pet_head" !in b.name.lowercase() || b.name in bundleUpdates) continue
                    val offB = officialHeadManifest.bundleByName[b.name] ?: continue
                    if (b.fhash == offB.fhash) continue
                    val origBytes = fetchPristineHeadBundleBytes(lm, b.name, officialManifest = officialHeadManifest) ?: continue
                    bridge.writeBytes(remoteBundleDataPath(HEAD_PKG, offB.fhash), origBytes)
                    bridge.writeBytes(remoteBundleInfoPath(HEAD_PKG, offB.fhash), YooManifest.buildCacheInfoBytes(offB.fcrc, offB.fsize))
                    bundleUpdates[b.name] = Triple(offB.fhash, offB.fcrc, offB.fsize)
                    restoredBundles++
                    log("[还原] 已自动清理历史残留头像包 ${b.name} -> 官方原版 (${offB.fhash.take(10)}...)")
                }
            }

            if (rmAssetPathsLower.isNotEmpty() || rmBundleNames.isNotEmpty()) {
                commitManifestRebuilt(
                    lm,
                    bundleUpdates,
                    removeAssetPathsLower = rmAssetPathsLower,
                    removeBundleNames = rmBundleNames,
                )
            } else if (bundleUpdates.isNotEmpty()) {
                val updatesList = bundleUpdates.entries.mapNotNull { (bn, t) ->
                    lm.parsed.bundleByName[bn]?.let { YooManifest.PatchUpdate(it, t.first, t.second, t.third) }
                }
                commitManifestUpdates(lm, updatesList)
            }
        }

        // Clear local head thumbnail disk & memory caches so in-app avatars refresh immediately too
        for (hp in restoredHeadPids) {
            clearHeadCacheForPid(hp)
        }
        for (rec in targets) {
            clearHeadCacheForPid(rec.targetPid)
        }

        saveActiveSwaps(keepRecords)
        "已逐字节还原 $restoredBundles 个官方资源包！"
    }

    fun inspectActiveLiveStatus(): Map<String, LiveStatus> {
        val records = loadActiveSwaps()
        if (records.isEmpty()) return emptyMap()

        val pkgState = HashMap<String, Pair<LoadedManifest, Set<String>>>()
        for (pkg in listOf(PET_PKG, HEAD_PKG, CONFIG_PKG)) {
            try {
                pkgState[pkg] = loadManifest(pkg) to bridge.listCachedBundleHashes(pkg)
            } catch (_: Throwable) {
            }
        }

        val grouped = records.groupBy { statusKey(it.targetPid, it.kind == "pet_video") }
        val out = LinkedHashMap<String, LiveStatus>()
        for ((key, recs) in grouped) {
            var allLive = true
            var reason = "已生效"
            for (r in recs) {
                val st = pkgState[r.pkg]
                if (st == null) {
                    allLive = false; reason = "未找到 ${r.pkg} 清单"; break
                }
                val (lm, cachedHashes) = st
                val b = lm.parsed.bundleByName[r.bundleName]
                if (b == null) {
                    allLive = false; reason = "清单缺少资源包"; break
                }
                if (r.pkg == PET_PKG && r.kind != "skill_video") {
                    if (b.fhash != r.newFhash) {
                        allLive = false; reason = "清单已被覆写（可能已周更）"; break
                    }
                } else {
                    if (b.fhash == r.origFhash) {
                        allLive = false; reason = "${r.pkg} 已恢复官方原包"; break
                    }
                }
                if (b.fhash !in cachedHashes && !bridge.exists(remoteBundleDataPath(r.pkg, b.fhash))) {
                    allLive = false; reason = "本地缓存缺失"; break
                }
                val aliases = parseExtraJson(r.extraJson).optJSONArray("aliasAssetPaths")
                if (aliases != null) {
                    for (i in 0 until aliases.length()) {
                        val ap = aliases.optString(i, "")
                        if (ap.isNotEmpty() && lm.parsed.findAsset(ap) == null) {
                            allLive = false; reason = "SkillTimeline 路由别名缺失"; break
                        }
                    }
                    if (!allLive) break
                }
                if (r.kind == "pet_video") {
                    val extra = parseExtraJson(r.extraJson)
                    val isVideoBundle = r.pkg == PET_PKG || extra.optString("videoKind", "") == "share_skilltimeline"
                    if (isVideoBundle &&
                        kotlin.math.abs(extra.optDouble("speed", 1.0) - 1.0) >= 1e-3 &&
                        extra.optBoolean("reencodeSmooth", true) &&
                        !extra.optBoolean("reencoded", false)
                    ) {
                        allLive = false
                        reason = "旧版无损改头（高倍速易卡顿），请点重载升级 720p·30fps 流畅重编码"
                        break
                    }
                }
            }
            out[key] = LiveStatus(allLive, reason)
        }
        return out
    }

    fun reloadActiveItem(targetPid: String, isVideo: Boolean, log: (String) -> Unit = {}): String {
        val pidS = cleanPid(targetPid)
        val records = loadActiveSwaps().filter { it.targetPid == pidS && (it.kind == "pet_video") == isVideo }
        if (records.isEmpty()) return "未找到 #$pidS 的活跃记录。"

        val primary = records.firstOrNull { it.pkg == PET_PKG || it.pkg == CONFIG_PKG } ?: records.first()
        val extra = parseExtraJson(primary.extraJson)
        return when (primary.kind) {
            "pet_video" -> {
                val spd = extra.optDouble("speed", 0.0)
                if (spd > 0.0) {
                    setPetVideoSpeed(
                        pidS,
                        spd,
                        syncTimeline = extra.optBoolean("syncTimeline", true),
                        reencodeSmooth = extra.optBoolean("reencodeSmooth", true),
                        log = log,
                    )
                } else {
                    "精灵 #$pidS 为自定义视频替换，请在「演出倍速」页重新选择视频文件。"
                }
            }
            "special_call" -> {
                val rId = extra.optString("realId", "").ifEmpty {
                    if (primary.skinLabel.contains("1400871")) "1400871" else ""
                }
                if (rId.isEmpty()) {
                    "精灵 #$pidS 缺少改调用参数，请在「多形态改调用」页重新应用。"
                } else {
                    val tfId = extra.optString("transformId", "").ifEmpty { null }
                    val extraIds = ArrayList<String>()
                    extra.optJSONArray("extraMonsterIds")?.let { arr ->
                        for (i in 0 until arr.length()) extraIds.add(arr.getString(i))
                    }
                    val poly = LinkedHashMap<Int, String>()
                    extra.optJSONObject("polyUpdates")?.let { obj ->
                        obj.keys().forEach { k -> k.toIntOrNull()?.let { poly[it] = obj.getString(k) } }
                    }
                    val hp = ArrayList<Pair<String, String>>()
                    extra.optJSONArray("headPairs")?.let { arr ->
                        for (i in 0 until arr.length()) {
                            val pair = arr.optJSONArray(i) ?: continue
                            if (pair.length() >= 2) hp.add(pair.getString(0) to pair.getString(1))
                        }
                    }
                    installSpecialCall(
                        targetPid = pidS,
                        realId = rId,
                        transformId = tfId,
                        extraMonsterIds = extraIds,
                        polyUpdates = poly,
                        headPairs = hp,
                        presetLabel = extra.optString("presetLabel", ""),
                        log = log,
                    )
                }
            }
            "builtin" -> {
                val skinObj = listBuiltinSkins().firstOrNull { it.pid == pidS }
                    ?: return "未找到 #$pidS 对应的内置作者皮肤。"
                applyBuiltinSkin(skinObj.id, syncHead = records.any { it.pkg == HEAD_PKG }, log = log)
            }
            "swap" -> {
                val skinPid = extra.optString("skinPid", "").ifEmpty {
                    cachedNameMap.entries.firstOrNull { it.value == primary.skinLabel }?.key ?: ""
                }
                if (skinPid.isEmpty()) return "请回到「自由换肤」页重新选择 #$pidS 的目标皮肤。"
                swapPets(listOf(pidS to skinPid), syncHead = records.any { it.pkg == HEAD_PKG }, log = log)
            }
            "custom_model" -> {
                val bPath = extra.optString("bundlePath", "")
                val hPath = extra.optString("headPath", "")
                val bf = if (bPath.isNotEmpty()) File(bPath) else null
                if (bf == null || !bf.isFile) return "本地自制模型包已删除，请在「⚡ Flash .swf」页重新编译并装入。"
                installCustomModelBundle(
                    targetPid = pidS,
                    bundleFile = bf,
                    skinLabel = extra.optString("skinLabel", primary.skinLabel),
                    syncHead = records.any { it.pkg == HEAD_PKG },
                    headPngFile = if (hPath.isNotEmpty()) File(hPath) else null,
                    log = log,
                )
            }
            "battle_audio" -> {
                setBattleVideoAudioEnabled(true, log)
            }
            "skill_video" -> {
                val effSkillId = extra.optInt("skillId", 0)
                val videoName = extra.optString("videoName", "seerskin_${pidS}_${effSkillId}")
                val sourceSeqMode = extra.optString("sourceSeqMode", "__hit_tail__:auto")
                val sourceLabel = extra.optString("sourceLabel", "").ifEmpty {
                    primary.skinLabel.substringAfter("← ", "自定义MP4大招")
                }
                // 1) Try saved mp4 cache
                var mp4File: File? = extra.optString("mp4Path", "").takeIf { it.isNotEmpty() }?.let { File(it) }?.takeIf { it.isFile }
                    ?: File(File(backupDir, "skill_videos"), "$videoName.mp4").takeIf { it.isFile }
                // 2) Fallback for legacy records (e.g. SeerPlan ult bound before v1.7.0): match downloaded SeerPlan mp4 by label!
                if (mp4File == null) {
                    val cleanLbl = sourceLabel.removePrefix("赛计·").trim()
                    val spItems = try { SeerPlanRepository.loadCatalog(context).second } catch (_: Throwable) { emptyList() }
                    val hit = spItems.firstOrNull {
                        it.downloaded && (
                            it.title == cleanLbl ||
                                it.targetName == cleanLbl ||
                                sourceLabel.contains(it.title) ||
                                (it.targetName.isNotEmpty() && sourceLabel.contains(it.targetName)) ||
                                it.id == cleanLbl
                            )
                    }
                    if (hit != null && hit.localFilePath.isNotEmpty()) {
                        File(hit.localFilePath).takeIf { f -> f.isFile }?.let { f -> mp4File = f }
                    }
                }
                val f = mp4File
                if (f != null && f.isFile) {
                    installPetSkillVideo(
                        targetPid = pidS,
                        skillId = effSkillId,
                        mp4Bytes = f.readBytes(),
                        sourceSeqMode = sourceSeqMode,
                        enableAudio = true,
                        sourceLabel = sourceLabel,
                        log = log,
                    )
                } else {
                    "未找到 #$pidS 的大招原视频缓存，请在「赛计大招」或「演出倍速」页重新绑定一次。"
                }
            }
            "custom_head" -> {
                val hFile = File(File(backupDir, "custom_heads"), "head_$pidS.png")
                if (!hFile.isFile) return "未找到 #$pidS 的自定义头像缓存，请点「改头像」重新裁剪写入。"
                val bmp = BitmapFactory.decodeFile(hFile.absolutePath)
                    ?: return "无法读取 #$pidS 的自定义头像缓存。"
                try {
                    injectCustomHead(pidS, bmp, log)
                } finally {
                    bmp.recycle()
                }
            }
            else -> "该类型记录（${primary.kind}）请在对应工坊页重新写入。"
        }
    }

    /**
     * Render high-res (512px) true Before (official original backup) vs After (current live) Bitmaps
     * for interactive Before/After comparison slider (`CompareSliderDialog`).
     */
    fun renderPetBeforeAfterBitmaps(
        targetPid: String,
        fallbackAfterPid: String = "",
        size: Int = 512,
    ): Pair<Bitmap?, Bitmap?> {
        val pidS = cleanPid(targetPid)
        val afterPid = cleanPid(fallbackAfterPid).ifEmpty { pidS }
        val sz = size.coerceIn(256, 768)

        fun renderFromBundleBytes(bytes: ByteArray?, depPid: String): Bitmap? {
            if (bytes == null || bytes.isEmpty()) return null
            val depBytes = runCatching {
                val petLm = loadManifest(PET_PKG)
                val depB = petLm.parsed.bundleByName["petanimpackage_share_assets_swf_$depPid.bundle"]
                    ?: petLm.parsed.bundleByName["petanimpackage_share_assets_swf_$depPid"]
                depB?.let { readBundleBytesOrApk(PET_PKG, it.fhash) }
            }.getOrNull()
            return runCatching {
                PetThumbnailRenderer.renderBundleStandbyBitmap(bytes, size = sz, depBundleBytes = depBytes)
            }.getOrNull()
        }

        // 1) BEFORE: prefer pristine official backup bundle if targetPid is currently swapped
        var beforeBmp: Bitmap? = null
        val petSwapRec = loadActiveSwaps().firstOrNull { it.targetPid == pidS && it.pkg == PET_PKG && it.origFhash.isNotEmpty() }
        if (petSwapRec != null) {
            val origFile = listOfNotNull(
                petSwapRec.backupPath.takeIf { it.isNotEmpty() }?.let { File(it) },
                File(backupDir, "$PET_PKG/${petSwapRec.origFhash.take(2)}/${petSwapRec.origFhash}/__data"),
            ).firstOrNull { it.isFile }
            val origBytes = origFile?.let { f -> runCatching { f.readBytes() }.getOrNull() }
            beforeBmp = renderFromBundleBytes(origBytes, pidS)
        }
        if (beforeBmp == null) {
            val liveBytes = runCatching {
                val petLm = loadManifest(PET_PKG)
                val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(pidS))
                hit?.second?.let { readBundleBytesOrApk(PET_PKG, it.fhash) }
            }.getOrNull()
            beforeBmp = renderFromBundleBytes(liveBytes, pidS)
        }
        if (beforeBmp == null) {
            beforeBmp = runCatching { getHeadBitmap(pidS) }.getOrNull()
        }

        // 2) AFTER: render current live bundle (or fallbackAfterPid)
        var afterBmp: Bitmap? = null
        val liveAfterBytes = runCatching {
            val petLm = loadManifest(PET_PKG)
            val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(afterPid))
            hit?.second?.let { readBundleBytesOrApk(PET_PKG, it.fhash) }
        }.getOrNull()
        afterBmp = renderFromBundleBytes(liveAfterBytes, afterPid)
        if (afterBmp == null) {
            afterBmp = runCatching { getHeadBitmap(afterPid) }.getOrNull()
        }

        return beforeBmp to afterBmp
    }

    fun reloadAllInactive(log: (String) -> Unit = {}): String {
        val status = inspectActiveLiveStatus()
        val records = loadActiveSwaps()
        fun keyPriority(key: String): Int {
            if (key.endsWith("::video")) return 3
            val recs = records.filter { it.targetPid == key && it.kind != "pet_video" }
            return when {
                recs.any { it.kind in listOf("builtin", "recolor", "custom_head") } -> 0
                recs.any { it.kind == "special_call" } -> 1
                else -> 2
            }
        }
        val inactive = status.filterValues { !it.live }.keys.sortedBy { keyPriority(it) }
        if (inactive.isEmpty()) return "全部活跃项均已生效，无需重载！"
        var count = 0
        for (k in inactive) {
            val isVid = k.endsWith("::video")
            val pid = k.removeSuffix("::video")
            try {
                reloadActiveItem(pid, isVid, log)
                count++
            } catch (e: Throwable) {
                log("[重载失败] #$pid: ${e.message}")
            }
        }
        return "已完成重载 $count / ${inactive.size} 项失效修改！"
    }
}
