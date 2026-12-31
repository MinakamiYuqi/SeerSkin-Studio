package com.minakami.seerskin.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.Rect
import android.graphics.RectF
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Full-clip FTRuntime SwfClipAsset extractor & 60FPS Android Canvas renderer,
 * plus Spine 4.0 atlas/descriptor models for in-app pet animation showcase.
 */
object PetAnimationEngine {

    val SEQ_LABELS: Map<String, String> = mapOf(
        "standby" to "待机",
        "idle" to "待机",
        "await" to "待机",
        "attack" to "物攻",
        "sa" to "特攻",
        "cp" to "属性",
        "hited" to "受击",
        "hit" to "受击",
        "transform" to "变形",
        "transform1" to "变形 1",
        "transform2" to "变形 2",
        "hidemove" to "隐藏/潜行",
        "kong" to "空帧",
        "win" to "胜利",
        "dead" to "阵亡",
        "appear" to "登场",
    )

    fun mapSequenceLabel(name: String): String {
        val low = name.lowercase()
        SEQ_LABELS[low]?.let { return it }
        if (low.startsWith("moves_")) return "第五/专属技 ($name)"
        return name
    }

    data class FormSwitchItem(
        val pid: String,
        val label: String,
        val name: String,
    )

    data class CompanionSpineData(
        val id: String,
        val bundleName: String,
        val skelBytes: ByteArray,
        val atlasText: String,
        val pagePngs: Map<String, ByteArray>,
        val animations: List<String>,
    )

    data class SpineAnimSpec(
        val name: String,
        val label: String,
        val mainAnim: String,
        val mainAfter: String = "",
        val companionId: String = "",
        val companionAnim: String = "",
    )

    data class PngZipExportResult(
        val zipFile: File,
        val shareFile: File,
        val frameCount: Int,
        val sizeBytes: Long,
        val relativeLabel: String,
    )

    data class AnimSequenceData(
        val name: String,
        val label: String,
        val frames: List<List<PetThumbnailRenderer.QuadData>>,
        val minX: Float,
        val minY: Float,
        val maxX: Float,
        val maxY: Float,
    )

    data class FTRuntimeClipData(
        val texWidth: Int,
        val texHeight: Int,
        val fps: Float,
        val minX: Float,
        val minY: Float,
        val maxX: Float,
        val maxY: Float,
        val sequences: List<AnimSequenceData>,
    )

    sealed class LoadedPetAnimation {
        abstract val pid: String
        abstract val name: String
        abstract val forms: List<FormSwitchItem>

        data class FTRuntime(
            override val pid: String,
            override val name: String,
            override val forms: List<FormSwitchItem>,
            val clip: FTRuntimeClipData,
            val atlasBitmap: Bitmap,
            val note: String = "",
        ) : LoadedPetAnimation()

        data class Spine4(
            override val pid: String,
            override val name: String,
            override val forms: List<FormSwitchItem>,
            val skelBytes: ByteArray,
            val atlasText: String,
            val pagePngs: Map<String, ByteArray>,
            val note: String = "",
            val animations: List<SpineAnimSpec> = emptyList(),
            val companions: List<CompanionSpineData> = emptyList(),
        ) : LoadedPetAnimation()

        data class Uncached(
            override val pid: String,
            override val name: String,
            override val forms: List<FormSwitchItem>,
            val resolvedPid: String = pid,
        ) : LoadedPetAnimation()

        data class Unsupported(
            override val pid: String,
            override val name: String,
            override val forms: List<FormSwitchItem>,
            val message: String,
        ) : LoadedPetAnimation()
    }

    private fun unpackU(packed: Int): Float = ((packed ushr 16) and 0xFFFF) / 65535.0f

    private fun unpackV(packed: Int): Float = (packed and 0xFFFF) / 65535.0f

    private fun unpackAlphaMul(@Suppress("UNUSED_PARAMETER") mulC0: Int, mulC1: Int): Float =
        ((mulC1 and 0xFFFF) / 512.0f).coerceIn(0.0f, 1.0f)

    private fun asIntArray(v: Any?): IntArray = when (v) {
        is IntArray -> v
        is LongArray -> IntArray(v.size) { v[it].toInt() }
        is List<*> -> IntArray(v.size) { (v[it] as? Number)?.toInt() ?: 0 }
        else -> IntArray(0)
    }

    private fun asFloat(m: Map<*, *>?, key: String, def: Float = 0f): Float =
        (m?.get(key) as? Number)?.toFloat() ?: def

    /**
     * Extract all sequences and frames of an FTRuntime SwfClipAsset bundle (JVM-testable).
     */
    @Suppress("UNCHECKED_CAST")
    fun extractFullFTRuntime(
        bundle: UnityFsBundle.Bundle,
        texWidthOverride: Int = 0,
        texHeightOverride: Int = 0,
        matBlendMap: Map<Long, String> = PetThumbnailRenderer.DEFAULT_MAT_BLEND,
    ): FTRuntimeClipData? {
        val sfRaw = bundle.mainSerializedNode().data
        val sf = UnityFsBundle.parseSerializedFile(sfRaw)
        val types = UnityTypeTree.parseTypesFromSerializedFile(sfRaw)

        val firstTex = UnityFsBundle.listTexture2Ds(sf).firstOrNull()
        val texW = when {
            firstTex != null && firstTex.width > 0 -> firstTex.width
            texWidthOverride > 0 -> texWidthOverride
            else -> 2048
        }
        val texH = when {
            firstTex != null && firstTex.height > 0 -> firstTex.height
            texHeightOverride > 0 -> texHeightOverride
            else -> 2048
        }

        var clipTree: MutableMap<String, Any?>? = null
        for (obj in sf.objects) {
            if (obj.classId != 114) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            if (!root.children.any { it.name == "Sequences" }) continue
            val map = try {
                UnityTypeTree.readObject(root, sf.objectBytes(obj))
            } catch (_: Throwable) {
                continue
            }
            if (map.containsKey("Sequences")) {
                clipTree = map
                break
            }
        }
        val rawSeqs = (clipTree?.get("Sequences") as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: return null
        if (rawSeqs.isEmpty()) return null

        val fps = ((clipTree["FrameRate"] as? Number)?.toFloat() ?: 24.0f).let { if (it > 0f) it else 24.0f }

        var allMinX = Float.POSITIVE_INFINITY
        var allMinY = Float.POSITIVE_INFINITY
        var allMaxX = Float.NEGATIVE_INFINITY
        var allMaxY = Float.NEGATIVE_INFINITY
        var sbMinX = Float.POSITIVE_INFINITY
        var sbMinY = Float.POSITIVE_INFINITY
        var sbMaxX = Float.NEGATIVE_INFINITY
        var sbMaxY = Float.NEGATIVE_INFINITY

        val seqList = ArrayList<AnimSequenceData>(rawSeqs.size)

        for (seq in rawSeqs) {
            val sName = (seq["Name"] as? String).orEmpty().ifEmpty { "anim" }
            val sLabel = mapSequenceLabel(sName)
            val isStandby = sName.lowercase() in setOf("standby", "idle", "await")
            val rawFrames = (seq["Frames"] as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: emptyList()

            var sMinX = Float.POSITIVE_INFINITY
            var sMinY = Float.POSITIVE_INFINITY
            var sMaxX = Float.NEGATIVE_INFINITY
            var sMaxY = Float.NEGATIVE_INFINITY
            val framesOut = ArrayList<List<PetThumbnailRenderer.QuadData>>(rawFrames.size)

            for (fr in rawFrames) {
                val md = fr["MeshData"] as? Map<*, *>
                val verts = (md?.get("Vertices") as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: emptyList()
                val uvs = asIntArray(md?.get("UVs"))
                val muls = asIntArray(md?.get("MulColors"))
                val submeshes = (md?.get("SubMeshes") as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: emptyList()
                val mats = (fr["Materials"] as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: emptyList()

                val quadCount = min(verts.size / 4, uvs.size / 2)
                if (quadCount <= 0) {
                    framesOut.add(emptyList())
                    continue
                }

                val quadBlends = Array(quadCount) { "normal" }
                for (smIdx in submeshes.indices) {
                    val sm = submeshes[smIdx]
                    val sv = (sm["StartVertex"] as? Number)?.toInt() ?: 0
                    val ic = (sm["IndexCount"] as? Number)?.toInt() ?: 0
                    val qStart = sv / 4
                    val qEnd = min(quadCount, qStart + (ic / 6))
                    var blend = "normal"
                    if (smIdx < mats.size) {
                        val mpid = (mats[smIdx]["m_PathID"] as? Number)?.toLong() ?: 0L
                        blend = matBlendMap[mpid] ?: "normal"
                    }
                    for (qi in qStart until qEnd) {
                        if (qi in quadBlends.indices) quadBlends[qi] = blend
                    }
                }

                val fQuads = ArrayList<PetThumbnailRenderer.QuadData>(quadCount)
                for (q in 0 until quadCount) {
                    val blend = quadBlends[q]
                    if (blend == "mask_incr" || blend == "mask_decr") continue

                    val v0 = verts[4 * q]
                    val v1 = verts[4 * q + 1]
                    val v3 = verts[4 * q + 3]
                    val v0x = asFloat(v0, "x")
                    val v0y = asFloat(v0, "y")
                    val v1x = asFloat(v1, "x")
                    val v1y = asFloat(v1, "y")
                    val v3x = asFloat(v3, "x")
                    val v3y = asFloat(v3, "y")

                    val uv0 = uvs[2 * q]
                    val uv1 = uvs[2 * q + 1]
                    val u0 = unpackU(uv0)
                    val uvV0 = unpackV(uv0)
                    val u1 = unpackU(uv1)
                    val uvV1 = unpackV(uv1)

                    val sx = u0 * texW
                    val ex = u1 * texW
                    val syTop = (1.0f - uvV1) * texH
                    val syBot = (1.0f - uvV0) * texH
                    val sw = ex - sx
                    val sh = syBot - syTop
                    if (abs(sw) < 0.5f || abs(sh) < 0.5f) continue

                    val alpha = if (2 * q + 1 < muls.size) {
                        unpackAlphaMul(muls[2 * q], muls[2 * q + 1])
                    } else {
                        1.0f
                    }
                    if (alpha <= 0.004f) continue

                    val v2x = v1x + v3x - v0x
                    val v2y = v1y + v3y - v0y
                    val qMinX = min(min(v0x, v1x), min(v2x, v3x))
                    val qMaxX = max(max(v0x, v1x), max(v2x, v3x))
                    val qMinY = min(min(v0y, v1y), min(v2y, v3y))
                    val qMaxY = max(max(v0y, v1y), max(v2y, v3y))

                    allMinX = min(allMinX, qMinX)
                    allMaxX = max(allMaxX, qMaxX)
                    allMinY = min(allMinY, qMinY)
                    allMaxY = max(allMaxY, qMaxY)

                    sMinX = min(sMinX, qMinX)
                    sMaxX = max(sMaxX, qMaxX)
                    sMinY = min(sMinY, qMinY)
                    sMaxY = max(sMaxY, qMaxY)

                    if (isStandby) {
                        sbMinX = min(sbMinX, qMinX)
                        sbMaxX = max(sbMaxX, qMaxX)
                        sbMinY = min(sbMinY, qMinY)
                        sbMaxY = max(sbMaxY, qMaxY)
                    }

                    fQuads.add(
                        PetThumbnailRenderer.QuadData(
                            v0x = v0x,
                            v0y = v0y,
                            v1x = v1x,
                            v1y = v1y,
                            v3x = v3x,
                            v3y = v3y,
                            sx = sx,
                            syTop = syTop,
                            sw = sw,
                            sh = sh,
                            alpha = alpha,
                            blend = blend,
                        )
                    )
                }
                framesOut.add(fQuads)
            }

            if (framesOut.isNotEmpty()) {
                seqList.add(
                    AnimSequenceData(
                        name = sName,
                        label = sLabel,
                        frames = framesOut,
                        minX = if (sMinX < sMaxX) sMinX else -2f,
                        minY = if (sMinY < sMaxY) sMinY else 0f,
                        maxX = if (sMinX < sMaxX) sMaxX else 2f,
                        maxY = if (sMinY < sMaxY) sMaxY else 4f,
                    )
                )
            }
        }

        if (seqList.isEmpty()) return null

        val useStandby = sbMinX < sbMaxX && sbMinY < sbMaxY
        val cMinX = if (useStandby) sbMinX else if (allMinX < allMaxX) allMinX else -2.0f
        val cMinY = if (useStandby) sbMinY else if (allMinY < allMaxY) allMinY else 0.0f
        val cMaxX = if (useStandby) sbMaxX else if (allMinX < allMaxX) allMaxX else 2.0f
        val cMaxY = if (useStandby) sbMaxY else if (allMinY < allMaxY) allMaxY else 4.0f

        return FTRuntimeClipData(
            texWidth = texW,
            texHeight = texH,
            fps = fps,
            minX = cMinX,
            minY = cMinY,
            maxX = cMaxX,
            maxY = cMaxY,
            sequences = seqList,
        )
    }

    /**
     * Extract Spine atlas texture page filenames from a Spine .atlas text asset.
     */
    fun parseSpineAtlasPageNames(atlasText: String): List<String> {
        val pages = ArrayList<String>()
        var expectHeader = true
        for (rawLine in atlasText.lines()) {
            val line = rawLine.trim()
            if (line.isEmpty()) {
                expectHeader = true
                continue
            }
            if (expectHeader) {
                pages.add(line)
                expectHeader = false
            }
        }
        return pages
    }

    /**
     * Build unified Spine 4.0 animation specs combining main skeleton clips with
     * companion summon combos (e.g. #1400901 Shenliu + 3-starter summons:
     * attack1 -> 鲁斯王, sa1 -> 魔焰猩猩, cp1 -> 丽莎布布).
     */
    fun buildSpineAnimSpecs(
        mainAnims: List<String>,
        companions: List<CompanionSpineData>,
    ): List<SpineAnimSpec> {
        val mainSet = mainAnims.toSet()
        val idleFallback = when {
            "await" in mainSet -> "await"
            "standby" in mainSet -> "standby"
            "idle" in mainSet -> "idle"
            else -> ""
        }
        val attackMain = when {
            "attack" in mainSet -> "attack"
            mainAnims.isNotEmpty() -> mainAnims.first()
            else -> ""
        }

        val out = ArrayList<SpineAnimSpec>()
        val handledMain = HashSet<String>()

        // 1) Idle & appear first
        for (a in listOf("await", "standby", "idle", "appear")) {
            if (a in mainSet && handledMain.add(a)) {
                out.add(SpineAnimSpec(name = a, label = mapSequenceLabel(a), mainAnim = a))
            }
        }

        // 2) Companion combo skills
        val comboEntries = ArrayList<Pair<Int, SpineAnimSpec>>()
        for (comp in companions) {
            val atlas = comp.atlasText
            val hasStarters = ("BBH_" in atlas) && ("LS_" in atlas) && ("XX_" in atlas)
            for (ca in comp.animations) {
                val cal = ca.lowercase()
                val (order, lbl, mAnim) = when {
                    cal.startsWith("attack") -> Triple(
                        10,
                        if (hasStarters) "物攻 · 召唤鲁斯王" else "物攻 · 伴生演出 ($ca)",
                        attackMain,
                    )
                    cal.startsWith("sa") -> Triple(
                        20,
                        if (hasStarters) "特攻 · 召唤魔焰猩猩" else "特攻 · 伴生演出 ($ca)",
                        if ("sa" in mainSet) "sa" else attackMain,
                    )
                    cal.startsWith("cp") -> Triple(
                        30,
                        if (hasStarters) "属性 · 召唤丽莎布布" else "属性 · 伴生演出 ($ca)",
                        if ("cp" in mainSet) "cp" else attackMain,
                    )
                    else -> Triple(
                        40,
                        "${mapSequenceLabel(ca)} · 伴生 (${comp.id})",
                        idleFallback.ifEmpty { attackMain },
                    )
                }
                val after = if (idleFallback.isNotEmpty() && mAnim != idleFallback) idleFallback else ""
                val specName = if (mAnim.isNotEmpty()) "$mAnim+$ca" else ca
                comboEntries.add(
                    order to SpineAnimSpec(
                        name = specName,
                        label = lbl,
                        mainAnim = mAnim,
                        mainAfter = after,
                        companionId = comp.id,
                        companionAnim = ca,
                    )
                )
            }
        }
        comboEntries.sortBy { it.first }
        for ((_, spec) in comboEntries) {
            out.add(spec)
        }

        // 3) Remaining main-skeleton-only animations
        for (a in mainAnims) {
            if (!handledMain.add(a)) continue
            val lbl = if (comboEntries.isNotEmpty() && a.lowercase() == "attack") {
                "物攻 (仅本体)"
            } else {
                mapSequenceLabel(a)
            }
            out.add(SpineAnimSpec(name = a, label = lbl, mainAnim = a))
        }

        return out
    }

    /**
     * Auto-discover & unpack companion Spine bundles in PetAnimPackage whose names start with
     * `${mainBundleName}_` (e.g. `pskilltimeline_spines_1400901_base` for Shenliu's 3-starter summons).
     */
    fun loadCompanionsForSpine(
        skinEngine: AndroidSkinEngine,
        pid: String,
        mainBundleName: String,
    ): List<CompanionSpineData> {
        val cleanBase = mainBundleName.trim().removeSuffix(".bundle").ifEmpty {
            "pskilltimeline_spines_${pid.trim()}"
        }
        val compPrefix = "${cleanBase}_"
        val petLm = runCatching { skinEngine.loadManifest(AndroidSkinEngine.PET_PKG) }.getOrNull()
            ?: return emptyList()

        val candidates = petLm.parsed.bundles
            .filter { it.name.startsWith(compPrefix) }
            .sortedBy { it.name }
        if (candidates.isEmpty()) return emptyList()

        val out = ArrayList<CompanionSpineData>(candidates.size)
        for (cb in candidates) {
            try {
                val cBytes = skinEngine.readBundleBytesOrApk(AndroidSkinEngine.PET_PKG, cb.fhash)
                    ?: runCatching {
                        skinEngine.downloadOfficialBundleFromCdn(AndroidSkinEngine.PET_PKG, cb)
                    }.getOrNull()
                    ?: continue

                val cBundle = UnityFsBundle.unpack(cBytes)
                val sfRaw = cBundle.mainSerializedNode().data
                val sf = UnityFsBundle.parseSerializedFile(sfRaw)
                val texList = UnityFsBundle.listTexture2Ds(sf)

                var cSkel: ByteArray? = null
                var cAtlas = ""
                for (obj in sf.objects) {
                    if (obj.classId != 49) continue // TextAsset
                    val ob = sf.objectBytes(obj)
                    val (tName, apos) = UnityFsBundle.readAlignedString(ob, 0)
                    if (apos + 4 > ob.size) continue
                    val len = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN).getInt(apos)
                    if (len <= 0 || apos + 4 + len > ob.size) continue
                    val raw = ob.copyOfRange(apos + 4, apos + 4 + len)
                    val low = tName.lowercase()
                    when {
                        low.endsWith(".skel") || "skel" in low -> if (cSkel == null) cSkel = raw
                        low.endsWith(".atlas") || "atlas" in low -> if (cAtlas.isEmpty()) cAtlas = raw.toString(Charsets.UTF_8)
                    }
                }
                if (cSkel == null || cAtlas.isEmpty()) continue

                val pageNames = parseSpineAtlasPageNames(cAtlas)
                val pagePngs = LinkedHashMap<String, ByteArray>(pageNames.size)
                for (pn in pageNames) {
                    val stem = pn.substringAfterLast('/').substringBeforeLast('.').lowercase()
                    val matchTex = texList.firstOrNull { it.name.lowercase() == stem } ?: continue
                    val bmp = UnityFsBundle.decodeTexture2D(cBundle, matchTex, premultiplyAlpha = false, maxDim = 2048)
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

                val cAnims = runCatching {
                    ModesTables.Spine4BinaryTool.listSpine4Animations(cSkel)
                }.getOrDefault(emptyList())

                val cid = cb.name.removePrefix(compPrefix).removeSuffix(".bundle").ifEmpty { "comp" }
                out.add(
                    CompanionSpineData(
                        id = cid,
                        bundleName = cb.name,
                        skelBytes = cSkel,
                        atlasText = cAtlas,
                        pagePngs = pagePngs,
                        animations = cAnims,
                    )
                )
            } catch (_: Throwable) {
                // Skip broken or unreadable companion bundle gracefully
            }
        }
        return out
    }

    /**
     * Export a single FTRuntime animation sequence as transparent PNG frames + meta.json into a .zip file
     * under `context.filesDir/exports/pet_png_zips/`, plus a FileProvider-shareable copy in cache.
     */
    fun exportFTRuntimeSequencePngZip(
        context: Context,
        anim: LoadedPetAnimation.FTRuntime,
        seq: AnimSequenceData,
        canvasSizePx: Int = 512,
        onProgress: ((Int, Int) -> Unit)? = null,
    ): PngZipExportResult {
        val frames = seq.frames
        require(frames.isNotEmpty()) { "当前动作没有任何可导出的帧" }
        val size = canvasSizePx.coerceIn(128, 1024)

        val exportDir = File(context.filesDir, "exports/pet_png_zips").apply { mkdirs() }
        val ts = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.CHINA).format(Date())
        val safeSeq = seq.name.replace(Regex("[^A-Za-z0-9_\\-]+"), "_").take(28).ifBlank { "seq" }
        val zipName = "pet_${anim.pid}_${safeSeq}_${ts}.zip"
        val zipFile = File(exportDir, zipName)

        // Use the sequence's own tight union bounds so wide attack/skill swings are never clipped
        val exportClip = anim.clip.copy(
            minX = min(anim.clip.minX, seq.minX),
            minY = min(anim.clip.minY, seq.minY),
            maxX = max(anim.clip.maxX, seq.maxX),
            maxY = max(anim.clip.maxY, seq.maxY),
        )

        val frameBmp = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val frameCanvas = Canvas(frameBmp)
        val scratch = FrameRenderScratch()
        val pngBuf = ByteArrayOutputStream(64 * 1024)

        try {
            ZipOutputStream(FileOutputStream(zipFile).buffered()).use { zos ->
                val meta = JSONObject().apply {
                    put("pid", anim.pid)
                    put("name", anim.name)
                    put("sequence", seq.name)
                    put("label", seq.label)
                    put("fps", anim.clip.fps.toDouble())
                    put("frameCount", frames.size)
                    put("width", size)
                    put("height", size)
                    put("exportedAt", SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date()))
                    put("generator", "SeerSkin Studio Android")
                }
                zos.putNextEntry(ZipEntry("meta.json"))
                zos.write(meta.toString(2).toByteArray(Charsets.UTF_8))
                zos.closeEntry()

                val total = frames.size
                for (i in 0 until total) {
                    frameBmp.eraseColor(0)
                    drawFrameToCanvas(
                        canvas = frameCanvas,
                        canvasW = size.toFloat(),
                        canvasH = size.toFloat(),
                        atlas = anim.atlasBitmap,
                        clip = exportClip,
                        quads = frames[i],
                        zoom = 1.0f,
                        panX = 0f,
                        panY = 0f,
                        scratch = scratch,
                    )
                    pngBuf.reset()
                    frameBmp.compress(Bitmap.CompressFormat.PNG, 100, pngBuf)
                    val entryName = String.format(Locale.US, "frame_%04d.png", i + 1)
                    zos.putNextEntry(ZipEntry(entryName))
                    zos.write(pngBuf.toByteArray())
                    zos.closeEntry()
                    onProgress?.invoke(i + 1, total)
                }
            }
        } finally {
            if (!frameBmp.isRecycled) frameBmp.recycle()
        }

        // Copy to cache/shared_stickers for FileProvider Intent.ACTION_SEND compatibility
        val shareDir = File(context.cacheDir, "shared_stickers").apply { mkdirs() }
        val shareFile = File(shareDir, zipName)
        zipFile.copyTo(shareFile, overwrite = true)

        return PngZipExportResult(
            zipFile = zipFile,
            shareFile = shareFile,
            frameCount = frames.size,
            sizeBytes = zipFile.length(),
            relativeLabel = "exports/pet_png_zips/$zipName",
        )
    }

    /**
     * Mutable render scratchpad reused across frames so 60FPS Compose playback causes zero allocations.
     */
    class FrameRenderScratch {
        val matrix = Matrix()
        val mVals = FloatArray(9)
        val srcRect = Rect()
        val dstRect = RectF()
        val paintNormal = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        val paintAdd = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply {
            xfermode = PorterDuffXfermode(PorterDuff.Mode.ADD)
        }
        val paintScreen = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply {
            xfermode = PorterDuffXfermode(PorterDuff.Mode.SCREEN)
        }
        val paintMultiply = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply {
            xfermode = PorterDuffXfermode(PorterDuff.Mode.MULTIPLY)
        }
    }

    /**
     * Draw a single FTRuntime frame directly onto an Android Canvas (Compose DrawScope nativeCanvas).
     */
    fun drawFrameToCanvas(
        canvas: Canvas,
        canvasW: Float,
        canvasH: Float,
        atlas: Bitmap,
        clip: FTRuntimeClipData,
        quads: List<PetThumbnailRenderer.QuadData>,
        zoom: Float = 1.0f,
        panX: Float = 0.0f,
        panY: Float = 0.0f,
        scratch: FrameRenderScratch = FrameRenderScratch(),
    ) {
        if (canvasW <= 1f || canvasH <= 1f || quads.isEmpty() || atlas.isRecycled) return
        val bw = max(0.5f, clip.maxX - clip.minX)
        val bh = max(0.5f, clip.maxY - clip.minY)
        val cx = (clip.minX + clip.maxX) * 0.5f
        val cy = (clip.minY + clip.maxY) * 0.5f
        val baseScale = min((canvasW * 0.80f) / bw, (canvasH * 0.80f) / bh)
        val scale = baseScale * max(0.25f, zoom)
        val camX = canvasW * 0.5f + panX - cx * scale
        val camY = canvasH * 0.5f + panY + cy * scale

        val sxScale = if (clip.texWidth > 0) atlas.width.toFloat() / clip.texWidth else 1.0f
        val syScale = if (clip.texHeight > 0) atlas.height.toFloat() / clip.texHeight else 1.0f

        val mVals = scratch.mVals
        val matrix = scratch.matrix
        val srcRect = scratch.srcRect
        val dstRect = scratch.dstRect

        for (q in quads) {
            val sx = q.sx * sxScale
            val sy = q.syTop * syScale
            val sw = q.sw * sxScale
            val sh = q.sh * syScale
            if (abs(sw) < 0.2f || abs(sh) < 0.2f) continue

            val rx = if (sw >= 0f) sx else sx + sw
            val ry = if (sh >= 0f) sy else sy + sh
            val rw = abs(sw)
            val rh = abs(sh)

            val x0 = max(0, floor(rx).toInt())
            val y0 = max(0, floor(ry).toInt())
            val x1 = min(atlas.width, ceil(rx + rw).toInt())
            val y1 = min(atlas.height, ceil(ry + rh).toInt())
            if (x1 <= x0 || y1 <= y0) continue

            val a = (q.v1x - q.v0x) / sw
            val b = -(q.v1y - q.v0y) / sw
            val c = (q.v0x - q.v3x) / sh
            val d = -(q.v0y - q.v3y) / sh
            var e = q.v3x
            var f = -q.v3y
            if (sw < 0f) {
                e += a * sw
                f += b * sw
            }
            if (sh < 0f) {
                e += c * sh
                f += d * sh
            }

            val dx = rx - x0
            val dy = ry - y0
            val mA = a * scale
            val mB = b * scale
            val mC = c * scale
            val mD = d * scale
            val mE = e * scale + camX - (mA * dx + mC * dy)
            val mF = f * scale + camY - (mB * dx + mD * dy)

            mVals[Matrix.MSCALE_X] = mA
            mVals[Matrix.MSKEW_X] = mC
            mVals[Matrix.MTRANS_X] = mE
            mVals[Matrix.MSKEW_Y] = mB
            mVals[Matrix.MSCALE_Y] = mD
            mVals[Matrix.MTRANS_Y] = mF
            mVals[Matrix.MPERSP_0] = 0f
            mVals[Matrix.MPERSP_1] = 0f
            mVals[Matrix.MPERSP_2] = 1f
            matrix.setValues(mVals)

            srcRect.set(x0, y0, x1, y1)
            dstRect.set(0f, 0f, (x1 - x0).toFloat(), (y1 - y0).toFloat())

            val p = when (q.blend) {
                "add" -> scratch.paintAdd
                "screen" -> scratch.paintScreen
                "multiply" -> scratch.paintMultiply
                else -> scratch.paintNormal
            }
            p.alpha = (q.alpha * 255.0f).roundToInt().coerceIn(0, 255)

            canvas.save()
            canvas.concat(matrix)
            canvas.drawBitmap(atlas, srcRect, dstRect, p)
            canvas.restore()
        }
    }
}
