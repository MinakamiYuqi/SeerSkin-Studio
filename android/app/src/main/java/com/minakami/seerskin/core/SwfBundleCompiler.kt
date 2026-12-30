package com.minakami.seerskin.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Rect
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * End-to-end Android native Flash .swf -> FTRuntime .bundle compiler & official F-end SWF fetcher.
 * Produces ASTC_5x5 2K/4K/8K atlases + multi-material SubMeshes + 200x200 heads on-device.
 */
object SwfBundleCompiler {

    private val OFFICIAL_SWF_URLS = listOf(
        "https://seer.61.com/resource/fightResource/pet/swf/%s.swf",
        "http://seer.61.com/resource/fightResource/pet/swf/%s.swf",
    )

    private val FULL_MATERIAL_PIDS: Map<String, Long> = mapOf(
        "normal:0" to -8829651964785685189L,
        "normal:1" to 5153968912407617786L,
        "normal:2" to 5600891845394965287L,
        "add:0" to -8568644747829339649L,
        "add:1" to 3268775101824798928L,
        "add:2" to 3865382328993057323L,
        "screen:0" to 1023332466469250313L,
        "screen:1" to 8253945722365281607L,
        "multiply:0" to 4633647443067385665L,
        "multiply:1" to 6149604684880814196L,
        "lighten:0" to -5825414419149354349L,
        "darken:0" to 6389445892409629393L,
        "subtract:0" to -1443089619299642038L,
        "overlay:0" to 4302686352228801527L,
        "overlay:1" to -6221287246330516382L,
        "hard-light:0" to 3693667136763282965L,
        "hard-light:1" to 1208344322948866379L,
        "mask_incr" to 7822116813309631363L,
        "mask_decr" to -6851080937741916819L,
    )

    /**
     * Auto-select 8192px (8K) on modern devices & emulators (maxHeap >= 480 MB) so complex skins
     * like 荒魂·混元天尊 match PC sharpness 1:1; simple SWFs still auto-pack into 2K/4K at scale=1.0!
     */
    fun defaultRecommendedMaxAtlas(): Int =
        if (Runtime.getRuntime().maxMemory() >= 480L * 1024L * 1024L) 8192 else 4096

    data class CompileOptions(
        val outputName: String = "",
        val zoom: Float = 1.5f,
        val maxAtlas: Int = defaultRecommendedMaxAtlas(),
        val fpsOverride: Float = 0f,
        val scaleAdjust: Float = 1.0f,
        val offsetX: Float = 0.0f,
        val offsetY: Float = 0.0f,
        val selectedSeqs: List<String>? = null,
        val hitOverrides: Map<String, List<Int>>? = null,
        val widescreenCurtain: Boolean = true,
        val alignOfficialPid: String = "",
        val sourcePid: String = "",
        val sourceCommunityId: String = "",
        val exportHead: Boolean = true,
        val astcQuality: Float = 10.0f,
    )

    data class CompiledBundleItem(
        val name: String,
        val bundleFilename: String,
        val bundlePath: String,
        val headFilename: String,
        val headPath: String,
        val sourceSwf: String,
        val sourcePid: String,
        val sourceCommunityId: String,
        val alignedOfficialPid: String,
        val fps: Float,
        val atlasSize: Int,
        val packScale: Float,
        val tileCount: Int,
        val totalFrames: Int,
        val maxQuadsPerFrame: Int,
        val sizeBytes: Long,
        val elapsedSec: Double,
        val createdAt: String,
        val sequenceLabels: List<String>,
    )

    fun customOutputDir(context: Context): File =
        File(context.filesDir, "swf_custom").apply { mkdirs() }

    fun officialCacheDir(context: Context): File =
        File(context.filesDir, "swf_official_cache").apply { mkdirs() }

    fun safeFilenameStem(raw: String): String {
        val bad = setOf('<', '>', ':', '"', '/', '\\', '|', '?', '*', '\u0000')
        val sb = StringBuilder()
        for (ch in raw.trim()) {
            sb.append(if (ch in bad || ch.code < 32) '_' else ch)
        }
        val cleaned = sb.toString().trim(' ', '.')
        return cleaned.ifEmpty { "swf_custom_${System.currentTimeMillis() / 1000}" }
    }

    fun normalizeOfficialSwfPid(rawPid: String, isSkin: Boolean = false): String {
        val s = rawPid.trim().removePrefix("#").trim()
        require(s.isNotEmpty() && s.all { it.isDigit() }) { "请输入纯数字精灵或皮肤序号：$rawPid" }
        var num = s.toLong()
        require(num > 0L) { "序号必须大于 0：$rawPid" }
        if (isSkin && num < 1_000_000L) num += 1_400_000L
        return num.toString()
    }

    fun downloadOfficialSwf(
        context: Context,
        rawPid: String,
        isSkin: Boolean = false,
        force: Boolean = false,
        log: (String) -> Unit = {},
    ): File {
        val normPid = normalizeOfficialSwfPid(rawPid, isSkin)
        val outFile = File(officialCacheDir(context), "$normPid.swf")
        if (!force && outFile.isFile && outFile.length() >= 12L) {
            val hdr = outFile.inputStream().use { ins ->
                val b = ByteArray(3)
                if (ins.read(b) == 3) String(b, Charsets.US_ASCII) else ""
            }
            if (hdr in setOf("FWS", "CWS", "ZWS")) {
                return outFile
            }
        }

        var lastErr: Throwable? = null
        var saw404 = false
        for (tmpl in OFFICIAL_SWF_URLS) {
            val url = tmpl.format(normPid)
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 15_000
                readTimeout = 25_000
                instanceFollowRedirects = true
                setRequestProperty("User-Agent", "Mozilla/5.0")
                setRequestProperty("Connection", "close")
            }
            try {
                val code = conn.responseCode
                if (code == HttpURLConnection.HTTP_OK) {
                    val data = conn.inputStream.use { it.readBytes() }
                    if (data.size < 12) throw IllegalStateException("官服 #$normPid 返回数据过小")
                    val sig = String(data, 0, 3, Charsets.US_ASCII)
                    if (sig !in setOf("FWS", "CWS", "ZWS")) {
                        throw IllegalStateException("官服 #$normPid 返回内容不是有效 SWF 文件")
                    }
                    val tmp = File(outFile.parentFile, "$normPid.swf.tmp")
                    tmp.writeBytes(data)
                    if (!tmp.renameTo(outFile)) {
                        outFile.writeBytes(data)
                        tmp.delete()
                    }
                    log("[官服SWF] 已拉取并缓存 #$normPid.swf (${data.size / 1024} KB)")
                    return outFile
                } else {
                    if (code == 404) saw404 = true
                    lastErr = IllegalStateException("HTTP $code")
                }
            } catch (t: Throwable) {
                lastErr = t
            } finally {
                conn.disconnect()
            }
        }
        if (saw404) {
            throw IllegalStateException("官服 F 端库未收录 #$normPid（HTTP 404）")
        }
        throw IllegalStateException("拉取官服 #$normPid.swf 失败：${lastErr?.message ?: "网络异常"}")
    }

    // ------------------------------------------------------------------
    // Material & Vertex/UV Packing Helpers (exact Unity FlashTools format)
    // ------------------------------------------------------------------
    private fun pickMaterialRef(blend: String, maskDepth: Int, fileId: Int): Map<String, Any> {
        if (blend == "mask_incr") {
            return mapOf("m_FileID" to fileId, "m_PathID" to (FULL_MATERIAL_PIDS["mask_incr"] ?: 7822116813309631363L))
        }
        if (blend == "mask_decr") {
            return mapOf("m_FileID" to fileId, "m_PathID" to (FULL_MATERIAL_PIDS["mask_decr"] ?: -6851080937741916819L))
        }
        val md = maskDepth.coerceIn(0, 2)
        for (d in listOf(md, 1, 0)) {
            val pid = FULL_MATERIAL_PIDS["$blend:$d"]
            if (pid != null) return mapOf("m_FileID" to fileId, "m_PathID" to pid)
        }
        val fallbackPid = FULL_MATERIAL_PIDS["normal:$md"] ?: FULL_MATERIAL_PIDS["normal:0"] ?: -8829651964785685189L
        return mapOf("m_FileID" to fileId, "m_PathID" to fallbackPid)
    }

    fun packUv(u: Float, v: Float): Int {
        val ui = (u * 65535f).roundToInt().coerceIn(0, 65535)
        val vi = (v * 65535f).roundToInt().coerceIn(0, 65535)
        return (ui shl 16) or vi
    }

    fun packMulPair(mr: Float, mg: Float, mb: Float, ma: Float): Pair<Int, Int> {
        fun q(v: Float) = (v * 512f).roundToInt().coerceIn(0, 65535) and 0xFFFF
        return ((q(mr) shl 16) or q(mg)) to ((q(mb) shl 16) or q(ma))
    }

    fun packAddPair(ar: Int, ag: Int, ab: Int, aa: Int): Pair<Int, Int> {
        fun q(v: Int) = (v * 2).coerceIn(-32768, 32767) and 0xFFFF
        return ((q(ar) shl 16) or q(ag)) to ((q(ab) shl 16) or q(aa))
    }

    /**
     * Pure-JVM helper to construct SwfClipAsset Sequences structure matching Unity TypeTree.
     */
    @Suppress("UNCHECKED_CAST")
    fun buildSwfClipSequencesTree(
        seqs: List<SwfParser.SeqMeta>,
        resolvedSeqs: Map<String, List<List<QuadOut>>>,
        hitMap: Map<String, List<Int>>,
        uvBoxes: List<IntArray>,
        solidSwatchFlags: BooleanArray,
        chosenAtlas: Int,
        defaultMaterialFileId: Int = 1,
    ): Pair<List<Map<String, Any?>>, Int> {
        var maxQuads = 0
        val outSeqs = ArrayList<Map<String, Any?>>(seqs.size)
        val atlasF = chosenAtlas.toFloat()

        for (seq in seqs) {
            val frames = resolvedSeqs[seq.name].orEmpty()
            val nFrames = frames.size
            val hitSet = hitMap[seq.name]?.toSet().orEmpty()
            val newFrames = ArrayList<Map<String, Any?>>(nFrames)

            for (fi in frames.indices) {
                val qlist = frames[fi]
                if (qlist.size > maxQuads) maxQuads = qlist.size
                val labels = ArrayList<String>(2)
                if (fi in hitSet) labels.add("action_hit")
                if (fi == nFrames - 1) labels.add("action_end")

                if (qlist.isEmpty()) {
                    newFrames.add(
                        mapOf(
                            "Labels" to labels,
                            "MeshData" to mapOf(
                                "SubMeshes" to emptyList<Map<String, Any?>>(),
                                "Vertices" to emptyList<Map<String, Any?>>(),
                                "UVs" to IntArray(0),
                                "AddColors" to IntArray(0),
                                "MulColors" to IntArray(0),
                            ),
                            "Materials" to emptyList<Map<String, Any?>>(),
                        )
                    )
                    continue
                }

                val qn = qlist.size
                val vertsOut = ArrayList<Map<String, Any?>>(qn * 4)
                val uvsOut = IntArray(qn * 2)
                val addsOut = IntArray(qn * 2)
                val mulsOut = IntArray(qn * 2)
                val submeshesOut = ArrayList<Map<String, Any?>>()
                val matsOut = ArrayList<Map<String, Any?>>()

                var curMatPid: Long? = null
                var curMatRef: Map<String, Any>? = null
                var curStartVert = 0
                var curIdxCnt = 0

                for (qi in 0 until qn) {
                    val qd = qlist[qi]
                    val box = uvBoxes[qd.tileIdx]
                    val x0 = box[0]
                    val y0 = box[1]
                    val x1 = box[2]
                    val y1 = box[3]
                    val inset = solidSwatchFlags[qd.tileIdx] && (x1 - x0) >= 8 && (y1 - y0) >= 8
                    val u0x = if (inset) x0 + 3f else x0.toFloat()
                    val u0y = if (inset) y0 + 3f else y0.toFloat()
                    val u1x = if (inset) x1 - 3f else x1.toFloat()
                    val u1y = if (inset) y1 - 3f else y1.toFloat()

                    uvsOut[qi * 2] = packUv(u0x / atlasF, 1f - (u1y / atlasF))
                    uvsOut[qi * 2 + 1] = packUv(u1x / atlasF, 1f - (u0y / atlasF))
                    mulsOut[qi * 2] = qd.mul0
                    mulsOut[qi * 2 + 1] = qd.mul1
                    addsOut[qi * 2] = qd.add0
                    addsOut[qi * 2 + 1] = qd.add1

                    for (vi in 0 until 4) {
                        vertsOut.add(mapOf("x" to qd.vx[vi], "y" to qd.vy[vi]))
                    }

                    val mref = pickMaterialRef(qd.blend, qd.maskDepth, defaultMaterialFileId)
                    val mpid = (mref["m_PathID"] as Number).toLong()
                    if (curMatPid == null) {
                        curMatPid = mpid
                        curMatRef = mref
                        curStartVert = qi * 4
                        curIdxCnt = 6
                    } else if (mpid == curMatPid) {
                        curIdxCnt += 6
                    } else {
                        submeshesOut.add(mapOf("StartVertex" to curStartVert, "IndexCount" to curIdxCnt))
                        matsOut.add(curMatRef!!)
                        curMatPid = mpid
                        curMatRef = mref
                        curStartVert = qi * 4
                        curIdxCnt = 6
                    }
                }
                if (curMatRef != null && curIdxCnt > 0) {
                    submeshesOut.add(mapOf("StartVertex" to curStartVert, "IndexCount" to curIdxCnt))
                    matsOut.add(curMatRef)
                }

                newFrames.add(
                    mapOf(
                        "Labels" to labels,
                        "MeshData" to mapOf(
                            "SubMeshes" to submeshesOut,
                            "Vertices" to vertsOut,
                            "UVs" to uvsOut,
                            "AddColors" to addsOut,
                            "MulColors" to mulsOut,
                        ),
                        "Materials" to matsOut,
                    )
                )
            }
            outSeqs.add(mapOf("Name" to seq.name, "Frames" to newFrames))
        }
        return outSeqs to maxQuads
    }

    class QuadOut(
        val tileIdx: Int,
        val vx: FloatArray,
        val vy: FloatArray,
        val mul0: Int,
        val mul1: Int,
        val add0: Int,
        val add1: Int,
        val blend: String,
        val maskDepth: Int,
    )

    // ------------------------------------------------------------------
    // Full On-Device Compilation Pipeline
    // ------------------------------------------------------------------
    fun compileSwfToBundle(
        context: Context,
        engine: AndroidSkinEngine,
        swfFile: File,
        options: CompileOptions,
        cancelFlag: AtomicBoolean? = null,
        onProgress: (percent: Int, message: String) -> Unit = { _, _ -> },
        log: (String) -> Unit = {},
    ): CompiledBundleItem {
        val t0 = System.nanoTime()
        fun checkCancel() {
            if (cancelFlag?.get() == true) throw IllegalStateException("已取消 SWF 转换任务")
        }

        val zoom = options.zoom.coerceIn(0.5f, 3.0f)
        val scaleAdj = options.scaleAdjust.coerceIn(0.25f, 4.0f)
        val maxAtlas = if (options.maxAtlas >= 8192) 8192 else 4096

        onProgress(5, "正在解析 SWF 显示列表、矢量图形与 DoABC 脚本...")
        // Scope swfBytes tightly so 40+ MB raw SWF buffer is immediately eligible for GC right after parse!
        var inspect: SwfParser.SwfInspectResult? = run {
            val rawSwfBytes = swfFile.readBytes()
            SwfParser.inspectSwf(rawSwfBytes, swfFile.name)
        }
        val insp0 = inspect!!
        checkCancel()

        val defaultSwfName = insp0.defaultName
        var seqs = insp0.sequences
        if (!options.selectedSeqs.isNullOrEmpty()) {
            val wanted = options.selectedSeqs.map { it.trim().lowercase() }.filter { it.isNotEmpty() }.toSet()
            seqs = seqs.filter { it.name.lowercase() in wanted || it.name == "standby" }
        }
        require(seqs.isNotEmpty()) { "没有选中的可编译动作序列" }

        val hitMap = LinkedHashMap<String, List<Int>>()
        for (s in seqs) hitMap[s.name] = s.hitFrames
        if (options.hitOverrides != null) {
            for ((k, v) in options.hitOverrides) {
                hitMap[k] = v.filter { it >= 0 }
            }
        }

        onProgress(12, "正在查找或拉取标准 FTRuntime 模型模板包...")
        var tplBytes: ByteArray? = engine.findOrPullTemplatePpetsBytes(log)
        checkCancel()

        val fps = if (options.fpsOverride > 0f) options.fpsOverride else if (insp0.fps > 0f) insp0.fps else 25f
        var pxPerUnit = 215.0f / scaleAdj

        onProgress(18, "正在展开嵌套时间轴 (${seqs.size} 动作)...")
        val expanded = SwfParser.expandTimelines(insp0, seqs)
        checkCancel()
        require(expanded.usedShapes.isNotEmpty() || expanded.usedMorphs.isNotEmpty()) {
            "未在选中动作中检测到任何可绘制的矢量或位图部件"
        }

        // Pre-check total 1x pixel area & giant single shapes (e.g. 41MB bitmap-heavy SWFs like 8002/8002sp)
        // Cap effective base zoom before rasterization so Android never OOMs or stalls.
        var tot1xArea = 0.0
        for (cid in expanded.usedShapes) {
            val sh = insp0.swf.shapes[cid] ?: continue
            tot1xArea += max(1.0, (sh.x1Px - sh.x0Px).toDouble()) * max(1.0, (sh.y1Px - sh.y0Px).toDouble())
        }
        val atlasBudget = maxAtlas.toDouble() * maxAtlas.toDouble()
        var effBaseZ = zoom
        if (tot1xArea * zoom * zoom > atlasBudget * 1.35) {
            val estZ = kotlin.math.sqrt((atlasBudget * 1.20) / max(1.0, tot1xArea)).toFloat()
            effBaseZ = max(0.35f, min(zoom, (estZ * 4f).roundToInt() / 4f))
            if (effBaseZ < zoom - 0.01f) {
                log(
                    "[SWF部件引擎] 检测到超大位图总面积 (%.1f Mpx)，智能预调导出倍率 %.2fx -> %.2fx（防爆内存且不损图集画质）"
                        .format(tot1xArea / 1e6, zoom, effBaseZ)
                )
            }
        }

        // Compute adaptive per-shape zoom buckets
        val shapeTargetZoom = HashMap<Int, Float>()
        for (cid in expanded.usedShapes) {
            val sh = insp0.swf.shapes[cid]
            val rw = max(1f, (sh?.let { it.x1Px - it.x0Px } ?: 100f))
            val rh = max(1f, (sh?.let { it.y1Px - it.y0Px } ?: 100f))
            val sc = expanded.shapeMaxScale[cid] ?: 1f
            // Giant single tile guard: cap any single exported tile <= 1600px max edge
            if (max(rw, rh) * effBaseZ > 1600f) {
                val cz = max(0.25f, ((1600f / max(rw, rh)) * 10f).roundToInt() / 10f)
                shapeTargetZoom[cid] = min(effBaseZ, cz)
                continue
            }
            val minDimPx = min(rw, rh) * effBaseZ
            val maxDimPx = max(rw, rh) * effBaseZ
            if (sc <= 2.2f || (minDimPx >= 120f && maxDimPx >= 260f)) {
                shapeTargetZoom[cid] = effBaseZ
            } else {
                val maxZByPx = min(650f / max(rw, rh), 220f / max(1f, min(rw, rh)))
                val effZ = max(effBaseZ, min(effBaseZ * sc, min(min(9f, effBaseZ * 5f), maxZByPx)))
                shapeTargetZoom[cid] = if (effZ > effBaseZ + 0.35f) {
                    (effZ * 2f).roundToInt() / 2f
                } else {
                    effBaseZ
                }
            }
        }

        onProgress(24, "正在准备流式位图解码器 (${insp0.swf.bitmaps.size} 张按需 LRU 解码)...")
        val embeddedBmps = SwfVectorRenderer.LazySwfBitmapMap(insp0.swf, maxCached = 20)
        val baseTiles = LinkedHashMap<Pair<Int, Int>, SwfVectorRenderer.RenderedTile>()

        try {
            val totalShapes = max(1, expanded.usedShapes.size)
            var doneShapes = 0
            for (cid in expanded.usedShapes) {
                checkCancel()
                val sh = insp0.swf.shapes[cid]
                if (sh != null) {
                    val tz = shapeTargetZoom[cid] ?: zoom
                    val tile = SwfVectorRenderer.renderShapeToTile(sh, embeddedBmps, tz)
                    if (tile != null) baseTiles[cid to 0] = tile
                }
                doneShapes++
                if (doneShapes % 8 == 0 || doneShapes == totalShapes) {
                    val pct = 25 + ((doneShapes.toFloat() / totalShapes) * 32f).roundToInt()
                    onProgress(pct, "正在光栅化矢量部件 ($doneShapes/$totalShapes)...")
                }
            }

            if (expanded.usedMorphs.isNotEmpty()) {
                onProgress(58, "正在采样 ${expanded.usedMorphs.size} 个渐变形变部件...")
                for ((mcid, qr) in expanded.usedMorphs) {
                    checkCancel()
                    val mp = insp0.swf.morphs[mcid] ?: continue
                    val interp = SwfParser.interpolateMorphShape(mp, qr)
                    val tile = SwfVectorRenderer.renderShapeToTile(interp, embeddedBmps, zoom)
                    if (tile != null) baseTiles[mcid to qr] = tile
                }
            }
        } finally {
            embeddedBmps.recycleAll()
        }
        // Release the entire parsed SWF (~40+ MB of raw embedded JPEG/Lossless byte arrays) BEFORE atlas packing!
        inspect = null

        // Bake filtered subtrees
        onProgress(64, "正在烘焙 Flash 发光/模糊滤镜并去重部件...")
        val filteredTiles = LinkedHashMap<String, SwfVectorRenderer.RenderedTile>()
        for (frs in expanded.seqFrames.values) {
            for (cmds in frs) {
                for (cmd in cmds) {
                    if (cmd !is SwfParser.DrawCmd.Filtered) continue
                    if (cmd.key in filteredTiles) continue
                    checkCancel()
                    val ft = SwfVectorRenderer.renderFilteredSubtree(
                        cmd,
                        baseTiles,
                        zoom,
                        expanded.filterMaxScale[cmd.key] ?: 1f,
                    )
                    if (ft != null) filteredTiles[cmd.key] = ft
                }
            }
        }

        // Resolve standby frame 0 origin & official alignment
        val sbCmds = expanded.seqFrames[seqs.first().name]?.firstOrNull().orEmpty()
        var sbMinX = Float.POSITIVE_INFINITY
        var sbMinY = Float.POSITIVE_INFINITY
        var sbMaxX = Float.NEGATIVE_INFINITY
        var sbMaxY = Float.NEGATIVE_INFINITY
        for (cmd in sbCmds) {
            if (cmd.blend == "mask_incr" || cmd.blend == "mask_decr") continue
            val t = when (cmd) {
                is SwfParser.DrawCmd.Filtered -> filteredTiles[cmd.key]
                is SwfParser.DrawCmd.Leaf -> baseTiles[cmd.cid to cmd.ratio]
                else -> null
            } ?: continue
            val m = cmd.matrix
            for ((cx, cy) in arrayOf(t.lx0 to t.ly0, t.lx1 to t.ly0, t.lx1 to t.ly1, t.lx0 to t.ly1)) {
                val (wx, wy) = m.apply(cx, cy)
                if (wx < sbMinX) sbMinX = wx
                if (wx > sbMaxX) sbMaxX = wx
                if (wy < sbMinY) sbMinY = wy
                if (wy > sbMaxY) sbMaxY = wy
            }
        }
        val originX = if (sbMinX < sbMaxX) (sbMinX + sbMaxX) * 0.5f else 0f
        val originY = if (sbMinY < sbMaxY) (sbMinY + sbMaxY) * 0.5f else 0f

        var effOffX = options.offsetX
        var effOffY = options.offsetY
        var alignedPid = ""
        val alignCand = options.alignOfficialPid.trim().removePrefix("#").trim()
        if (alignCand.isNotEmpty() && sbMinX < sbMaxX && sbMinY < sbMaxY) {
            val offB = engine.measureOfficialStandbyBounds(alignCand)
            if (offB != null) {
                val offW = offB[2] - offB[0]
                val offH = offB[3] - offB[1]
                if (offW > 0.1f && offH > 0.1f) {
                    val autoPpu = 0.5f * ((sbMaxX - sbMinX) / offW + (sbMaxY - sbMinY) / offH)
                    if (autoPpu > 10f) {
                        pxPerUnit = autoPpu / scaleAdj
                        effOffX = (offB[0] + offB[2]) * 0.5f + options.offsetX
                        effOffY = (offB[1] + offB[3]) * 0.5f + options.offsetY
                        alignedPid = alignCand
                        log("[官方站位对齐] 已对齐 #$alignedPid 待机基准 (PPU=${"%.2f".format(pxPerUnit)})")
                    }
                }
            }
        }

        // Deduplicate unique tiles & flatten all frames into QuadOut
        val uniqueByDigest = LinkedHashMap<String, SwfVectorRenderer.UniqueAtlasTile>()
        val uniqueList = ArrayList<SwfVectorRenderer.UniqueAtlasTile>()
        val cmdTileMap = HashMap<Any, Pair<Int, FloatArray>>() // tileIdx + [lx0, ly0, lx1, ly1]

        fun registerTile(keyObj: Any, tile: SwfVectorRenderer.RenderedTile): Pair<Int, FloatArray> {
            val dig = SwfVectorRenderer.computeTileDigest(tile.bitmap)
            var ent = uniqueByDigest[dig]
            if (ent == null) {
                ent = SwfVectorRenderer.UniqueAtlasTile(
                    idx = uniqueList.size,
                    bitmap = tile.bitmap,
                    w = tile.bitmap.width,
                    h = tile.bitmap.height,
                    solidSwatch = tile.solidSwatchArgb != null,
                )
                uniqueByDigest[dig] = ent
                uniqueList.add(ent)
            }
            return ent.idx to floatArrayOf(tile.lx0, tile.ly0, tile.lx1, tile.ly1)
        }

        val resolvedSeqs = LinkedHashMap<String, List<List<QuadOut>>>()
        var curtainExpanded = 0
        for (seq in seqs) {
            val frsIn = expanded.seqFrames[seq.name].orEmpty()
            val frsOut = ArrayList<List<QuadOut>>(frsIn.size)
            for (cmds in frsIn) {
                val qlist = ArrayList<QuadOut>(cmds.size)
                for (cmd in cmds) {
                    val tKey: Any
                    val tile: SwfVectorRenderer.RenderedTile
                    if (cmd is SwfParser.DrawCmd.Filtered) {
                        tKey = cmd.key
                        tile = filteredTiles[cmd.key] ?: continue
                    } else if (cmd is SwfParser.DrawCmd.Leaf) {
                        tKey = (cmd.cid.toLong() shl 20) or cmd.ratio.toLong()
                        tile = baseTiles[cmd.cid to cmd.ratio] ?: continue
                    } else {
                        continue
                    }
                    val (tIdx, bounds) = cmdTileMap.getOrPut(tKey) { registerTile(tKey, tile) }
                    val lx0 = bounds[0]; val ly0 = bounds[1]; val lx1 = bounds[2]; val ly1 = bounds[3]
                    val m = cmd.matrix
                    var (p0x, p0y) = m.apply(lx0, ly0)
                    var (p1x, p1y) = m.apply(lx1, ly0)
                    var (p2x, p2y) = m.apply(lx1, ly1)
                    var (p3x, p3y) = m.apply(lx0, ly1)

                    if (options.widescreenCurtain &&
                        tile.solidSwatchArgb != null &&
                        cmd.blend !in setOf("mask_incr", "mask_decr") &&
                        cmd.maskDepth == 0
                    ) {
                        val ww = abs(p1x - p0x)
                        val wh = abs(p3y - p0y)
                        if (abs(p1y - p0y) < 2f && abs(p3x - p0x) < 2f && ww >= 800f && wh >= 450f) {
                            val padX = max(1200f, ww * 0.6f)
                            val padY = max(800f, wh * 0.6f)
                            val sx = if (p1x >= p0x) 1f else -1f
                            val sy = if (p3y >= p0y) 1f else -1f
                            p0x -= sx * padX; p0y -= sy * padY
                            p1x += sx * padX; p1y -= sy * padY
                            p2x += sx * padX; p2y += sy * padY
                            p3x -= sx * padX; p3y += sy * padY
                            curtainExpanded++
                        }
                    }

                    val vx = floatArrayOf(
                        (p0x - originX) / pxPerUnit + effOffX,
                        (p1x - originX) / pxPerUnit + effOffX,
                        (p2x - originX) / pxPerUnit + effOffX,
                        (p3x - originX) / pxPerUnit + effOffX,
                    )
                    val vy = floatArrayOf(
                        (originY - p0y) / pxPerUnit + effOffY,
                        (originY - p1y) / pxPerUnit + effOffY,
                        (originY - p2y) / pxPerUnit + effOffY,
                        (originY - p3y) / pxPerUnit + effOffY,
                    )
                    val cx = cmd.cxform
                    val (mul0, mul1) = packMulPair(cx.mr, cx.mg, cx.mb, cx.ma)
                    val (add0, add1) = packAddPair(cx.ar, cx.ag, cx.ab, cx.aa)
                    qlist.add(QuadOut(tIdx, vx, vy, mul0, mul1, add0, add1, cmd.blend, cmd.maskDepth))
                }
                frsOut.add(qlist)
            }
            resolvedSeqs[seq.name] = frsOut
        }

        require(uniqueList.isNotEmpty()) { "所有绘制图层均为空" }
        onProgress(74, "正在打包 ${uniqueList.size} 张部件贴片进原生超清图集...")
        val solidFlags = BooleanArray(uniqueList.size) { uniqueList[it].solidSwatch }
        val tileCount = uniqueList.size
        val packedAtlas = try {
            SwfVectorRenderer.packAtlasToBitmap(uniqueList, maxAtlas = maxAtlas)
        } finally {
            for (t in baseTiles.values) if (!t.bitmap.isRecycled) t.bitmap.recycle()
            for (t in filteredTiles.values) if (!t.bitmap.isRecycled) t.bitmap.recycle()
            baseTiles.clear()
            filteredTiles.clear()
            uniqueList.clear()
            uniqueByDigest.clear()
        }
        checkCancel()

        onProgress(84, "正在 C++ 原生多核压缩 ${packedAtlas.atlasSize}×${packedAtlas.atlasSize} ASTC_5x5 并写入模型包...")
        val tplBundle = UnityFsBundle.unpack(tplBytes!!)
        tplBytes = null
        val stem = safeFilenameStem(options.outputName.ifEmpty { defaultSwfName })

        // Extract default Material FileID from template SwfClipAsset
        var defaultFileId = 1
        try {
            val sf = UnityFsBundle.parseSerializedFile(tplBundle.mainSerializedNode().data)
            val types = UnityTypeTree.parseTypesFromSerializedFile(tplBundle.mainSerializedNode().data)
            for (obj in sf.objects) {
                if (obj.classId != 114) continue
                val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
                if (!root.children.any { it.name == "Sequences" }) continue
                val mb = UnityTypeTree.readObject(root, sf.objectBytes(obj))
                val sqs = mb["Sequences"] as? List<*> ?: continue
                outer@ for (s in sqs) {
                    val frs = (s as? Map<*, *>)?.get("Frames") as? List<*> ?: continue
                    for (f in frs) {
                        val mats = (f as? Map<*, *>)?.get("Materials") as? List<*> ?: continue
                        val m0 = mats.firstOrNull() as? Map<*, *> ?: continue
                        defaultFileId = (m0["m_FileID"] as? Number)?.toInt() ?: 1
                        break@outer
                    }
                }
                break
            }
        } catch (_: Throwable) {
        }

        val (seqTreeList, maxQuads) = buildSwfClipSequencesTree(
            seqs = seqs,
            resolvedSeqs = resolvedSeqs,
            hitMap = hitMap,
            uvBoxes = packedAtlas.uvBoxes,
            solidSwatchFlags = solidFlags,
            chosenAtlas = packedAtlas.atlasSize,
            defaultMaterialFileId = defaultFileId,
        )

        try {
            UnityFsBundle.replaceTexture2DFullFromBitmap(
                bundle = tplBundle,
                newName = "swf_${stem}._Atlas_",
                bitmap = packedAtlas.atlasBitmap,
                targetTexFormat = 49, // ASTC_5x5
                astcQuality = options.astcQuality,
            )
        } finally {
            if (!packedAtlas.atlasBitmap.isRecycled) packedAtlas.atlasBitmap.recycle()
        }
        UnityFsBundle.rewriteFTRuntimeClipObjects(
            bundle = tplBundle,
            stem = stem,
            atlasSize = packedAtlas.atlasSize,
            fps = fps,
            sequences = seqTreeList,
            initialSequenceName = seqs.first().name,
        )

        val outBytes = UnityFsBundle.pack(tplBundle)
        val outDir = customOutputDir(context)
        val outBundleFile = File(outDir, "$stem.bundle")
        outBundleFile.writeBytes(outBytes)

        onProgress(95, "正在生成 200×200 专属头像与档案元信息...")
        val headFile = File(outDir, "${stem}_head.png")
        var savedHeadName = ""
        if (options.exportHead) {
            try {
                val frame0 = PetThumbnailRenderer.extractStandbyFrame0(tplBundle)
                if (frame0 != null) {
                    val decBmp = UnityFsBundle.decodeTexture2D(
                        tplBundle,
                        UnityFsBundle.listTexture2Ds(
                            UnityFsBundle.parseSerializedFile(tplBundle.mainSerializedNode().data)
                        ).first(),
                        premultiplyAlpha = true,
                        maxDim = min(2048, packedAtlas.atlasSize),
                    )
                    val render512 = PetThumbnailRenderer.renderFrame0Bitmap(decBmp, frame0, size = 512)
                    decBmp.recycle()
                    if (render512 != null) {
                        val head200 = smartCropHead200(render512)
                        render512.recycle()
                        headFile.outputStream().use { out ->
                            head200.compress(Bitmap.CompressFormat.PNG, 100, out)
                        }
                        head200.recycle()
                        savedHeadName = headFile.name
                    }
                }
            } catch (_: Throwable) {
            }
        }

        val dt = ((System.nanoTime() - t0) / 1e7).roundToInt() / 100.0
        val nowStr = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())
        val seqLabels = seqs.map { "${it.label}(${it.frameCount}f)" }
        val metaObj = JSONObject().apply {
            put("name", stem)
            put("compile_mode", "vector_parts")
            put("bundle_filename", outBundleFile.name)
            put("head_filename", savedHeadName)
            put("source_swf", swfFile.name)
            put("source_pid", options.sourcePid.ifEmpty { alignedPid })
            put("source_community_id", options.sourceCommunityId)
            put("aligned_official_pid", alignedPid)
            put("fps", fps.toDouble())
            put("atlas_size", packedAtlas.atlasSize)
            put("pack_scale", ((packedAtlas.packScale * 1000).roundToInt() / 1000.0))
            put("tile_count", tileCount)
            put("total_frames", expanded.totalFrames)
            put("max_quads_per_frame", maxQuads)
            put("size_bytes", outBytes.size.toLong())
            put("elapsed_sec", dt)
            put("created_at", nowStr)
            put("sequence_labels", JSONArray(seqLabels))
        }
        File(outDir, "$stem.meta.json").writeText(metaObj.toString(2))
        log(
            "[SWF矢量编译完成] ${outBundleFile.name} (${outBytes.size / 1024} KB, " +
                "${packedAtlas.atlasSize}px ASTC_5x5 scale=${"%.2f".format(packedAtlas.packScale)}, " +
                "$tileCount 贴片, 延展幕布 $curtainExpanded 帧次, ${dt}s)"
        )
        onProgress(100, "转换完成！")

        return CompiledBundleItem(
            name = stem,
            bundleFilename = outBundleFile.name,
            bundlePath = outBundleFile.absolutePath,
            headFilename = savedHeadName,
            headPath = if (savedHeadName.isNotEmpty()) headFile.absolutePath else "",
            sourceSwf = swfFile.name,
            sourcePid = options.sourcePid.ifEmpty { alignedPid },
            sourceCommunityId = options.sourceCommunityId,
            alignedOfficialPid = alignedPid,
            fps = fps,
            atlasSize = packedAtlas.atlasSize,
            packScale = packedAtlas.packScale,
            tileCount = tileCount,
            totalFrames = expanded.totalFrames,
            maxQuadsPerFrame = maxQuads,
            sizeBytes = outBytes.size.toLong(),
            elapsedSec = dt,
            createdAt = nowStr,
            sequenceLabels = seqLabels,
        )
    }

    private fun smartCropHead200(src: Bitmap): Bitmap {
        val w = src.width
        val h = src.height
        val px = IntArray(w * h)
        src.getPixels(px, 0, w, 0, 0, w, h)
        var x0 = w; var y0 = h; var x1 = -1; var y1 = -1
        for (y in 0 until h) {
            for (x in 0 until w) {
                if (((px[y * w + x] ushr 24) and 0xFF) > 8) {
                    if (x < x0) x0 = x
                    if (x > x1) x1 = x
                    if (y < y0) y0 = y
                    if (y > y1) y1 = y
                }
            }
        }
        val out = Bitmap.createBitmap(200, 200, Bitmap.Config.ARGB_8888)
        val cv = Canvas(out)
        cv.drawColor(0xFF141C2B.toInt())
        if (x1 >= x0 && y1 >= y0) {
            val bw = x1 - x0 + 1
            val bh = y1 - y0 + 1
            // Focus on upper-center portrait area (matches official Seer square portrait feel)
            val side = max(64, (min(bw, bh) * 0.72f).roundToInt())
            val cx = (x0 + x1) / 2
            val cy = (y0 + bh * 0.34f).roundToInt()
            val rx0 = (cx - side / 2).coerceIn(0, max(0, w - side))
            val ry0 = (cy - side / 2).coerceIn(0, max(0, h - side))
            val rx1 = min(w, rx0 + side)
            val ry1 = min(h, ry0 + side)
            cv.drawBitmap(src, Rect(rx0, ry0, rx1, ry1), Rect(0, 0, 200, 200), null)
        } else {
            cv.drawBitmap(src, Rect(0, 0, w, h), Rect(0, 0, 200, 200), null)
        }
        return out
    }

    fun listCompiledBundles(context: Context): List<CompiledBundleItem> {
        val dir = customOutputDir(context)
        val bundles = dir.listFiles { f -> f.isFile && f.name.endsWith(".bundle") } ?: return emptyList()
        val out = ArrayList<CompiledBundleItem>(bundles.size)
        for (bf in bundles) {
            val stem = bf.name.removeSuffix(".bundle")
            val metaFile = File(dir, "$stem.meta.json")
            val meta = if (metaFile.isFile) {
                try {
                    JSONObject(metaFile.readText())
                } catch (_: Throwable) {
                    JSONObject()
                }
            } else {
                JSONObject()
            }
            val headFn = meta.optString("head_filename", "").ifEmpty {
                if (File(dir, "${stem}_head.png").isFile) "${stem}_head.png" else ""
            }
            val headFile = if (headFn.isNotEmpty()) File(dir, headFn) else null
            val seqLabels = ArrayList<String>()
            meta.optJSONArray("sequence_labels")?.let { arr ->
                for (i in 0 until arr.length()) seqLabels.add(arr.getString(i))
            }
            out.add(
                CompiledBundleItem(
                    name = meta.optString("name", stem),
                    bundleFilename = bf.name,
                    bundlePath = bf.absolutePath,
                    headFilename = if (headFile?.isFile == true) headFn else "",
                    headPath = if (headFile?.isFile == true) headFile.absolutePath else "",
                    sourceSwf = meta.optString("source_swf", ""),
                    sourcePid = meta.optString("source_pid", ""),
                    sourceCommunityId = meta.optString("source_community_id", ""),
                    alignedOfficialPid = meta.optString("aligned_official_pid", ""),
                    fps = meta.optDouble("fps", 25.0).toFloat(),
                    atlasSize = meta.optInt("atlas_size", 4096),
                    packScale = meta.optDouble("pack_scale", 1.0).toFloat(),
                    tileCount = meta.optInt("tile_count", 0),
                    totalFrames = meta.optInt("total_frames", 0),
                    maxQuadsPerFrame = meta.optInt("max_quads_per_frame", 0),
                    sizeBytes = bf.length(),
                    elapsedSec = meta.optDouble("elapsed_sec", 0.0),
                    createdAt = meta.optString("created_at", ""),
                    sequenceLabels = seqLabels,
                )
            )
        }
        return out.sortedByDescending { it.createdAt }
    }

    fun deleteCompiledBundle(context: Context, bundleFilename: String): Boolean {
        val dir = customOutputDir(context)
        val bf = File(dir, File(bundleFilename).name)
        if (!bf.name.endsWith(".bundle")) return false
        val stem = bf.name.removeSuffix(".bundle")
        val ok = bf.delete()
        File(dir, "$stem.meta.json").delete()
        File(dir, "${stem}_head.png").delete()
        return ok
    }
}
