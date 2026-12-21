package com.minakami.seerskin.core

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.Rect
import android.graphics.RectF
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

    fun mapSequenceLabel(name: String): String =
        SEQ_LABELS[name.lowercase()] ?: name

    data class FormSwitchItem(
        val pid: String,
        val label: String,
        val name: String,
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
