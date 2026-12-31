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
 * Pure-Kotlin FTRuntime SwfClipAsset frame-0 extractor + Android Canvas thumbnail renderer.
 * Mirrors PC `core/anim_preview.py::render_pet_thumbnail_png` math exactly.
 */
object PetThumbnailRenderer {

    val DEFAULT_MAT_BLEND: Map<Long, String> = mapOf(
        -8829651964785685189L to "normal",
        5153968912407617786L to "normal",
        5600891845394965287L to "normal",
        -8568644747829339649L to "add",
        3268775101824798928L to "add",
        3865382328993057323L to "add",
        1023332466469250313L to "screen",
        8253945722365281607L to "screen",
        4633647443067385665L to "multiply",
        6149604684880814196L to "multiply",
        -5825414419149354349L to "lighten",
        6389445892409629393L to "darken",
        4302686352228801527L to "overlay",
        -6221287246330516382L to "overlay",
        3693667136763282965L to "hard-light",
        1208344322948866379L to "hard-light",
        -1443089619299642038L to "normal",
        7822116813309631363L to "mask_incr",
        -6851080937741916819L to "mask_decr",
    )

    data class QuadData(
        val v0x: Float,
        val v0y: Float,
        val v1x: Float,
        val v1y: Float,
        val v3x: Float,
        val v3y: Float,
        val sx: Float,
        val syTop: Float,
        val sw: Float,
        val sh: Float,
        val alpha: Float,
        val blend: String,
    )

    data class Frame0Data(
        val texWidth: Int,
        val texHeight: Int,
        val minX: Float,
        val minY: Float,
        val maxX: Float,
        val maxY: Float,
        val quads: List<QuadData>,
    )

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
     * Extract standby frame-0 geometry purely from UnityFS bundle bytes (JVM-testable without Android Bitmap).
     */
    @Suppress("UNCHECKED_CAST")
    fun extractStandbyFrame0(
        bundle: UnityFsBundle.Bundle,
        texWidthOverride: Int = 0,
        texHeightOverride: Int = 0,
        matBlendMap: Map<Long, String> = DEFAULT_MAT_BLEND,
    ): Frame0Data? {
        val sfRaw = bundle.mainSerializedNode().data
        val sf = UnityFsBundle.parseSerializedFile(sfRaw)
        val types = UnityTypeTree.parseTypesFromSerializedFile(sfRaw)

        val texList = UnityFsBundle.listTexture2Ds(sf)
        val firstTex = texList.firstOrNull()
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
            // Fast name scan: SwfClipAsset always has "Sequences" in its TypeTree
            val hasSeqField = root.children.any { it.name == "Sequences" }
            if (!hasSeqField) continue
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
        val seqs = (clipTree?.get("Sequences") as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: return null
        if (seqs.isEmpty()) return null

        val preferred = ArrayList<Map<*, *>>()
        val others = ArrayList<Map<*, *>>()
        for (s in seqs) {
            val nm = (s["Name"] as? String ?: "").lowercase()
            if (nm == "standby" || nm == "idle" || nm == "await") preferred.add(s) else others.add(s)
        }
        val orderedSeqs = preferred + others

        for (seq in orderedSeqs) {
            val frames = (seq["Frames"] as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: continue
            val scanCount = min(12, frames.size)
            for (fi in 0 until scanCount) {
                val fr = frames[fi]
                val md = fr["MeshData"] as? Map<*, *> ?: continue
                val verts = (md["Vertices"] as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: continue
                val uvs = asIntArray(md["UVs"])
                val muls = asIntArray(md["MulColors"])
                val submeshes = (md["SubMeshes"] as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: emptyList()
                val mats = (fr["Materials"] as? List<*>)?.mapNotNull { it as? Map<*, *> } ?: emptyList()

                val quadCount = min(verts.size / 4, uvs.size / 2)
                if (quadCount <= 0) continue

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

                val candQuads = ArrayList<QuadData>(quadCount)
                var cMinX = Float.POSITIVE_INFINITY
                var cMinY = Float.POSITIVE_INFINITY
                var cMaxX = Float.NEGATIVE_INFINITY
                var cMaxY = Float.NEGATIVE_INFINITY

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
                    cMinX = min(cMinX, min(min(v0x, v1x), min(v2x, v3x)))
                    cMaxX = max(cMaxX, max(max(v0x, v1x), max(v2x, v3x)))
                    cMinY = min(cMinY, min(min(v0y, v1y), min(v2y, v3y)))
                    cMaxY = max(cMaxY, max(max(v0y, v1y), max(v2y, v3y)))

                    candQuads.add(
                        QuadData(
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

                if (candQuads.isNotEmpty() && cMinX < cMaxX && cMinY < cMaxY) {
                    return Frame0Data(
                        texWidth = texW,
                        texHeight = texH,
                        minX = cMinX,
                        minY = cMinY,
                        maxX = cMaxX,
                        maxY = cMaxY,
                        quads = candQuads,
                    )
                }
            }
        }
        return null
    }

    /**
     * Render Frame0Data + premultiplied RGBA atlas Bitmap into a crisp `size x size` ARGB_8888 thumbnail.
     * Uses 2x supersampling (>= 512px) before downscaling so 4K/8K line art stays sharp.
     */
    fun renderFrame0Bitmap(atlas: Bitmap, frame: Frame0Data, size: Int = 320): Bitmap? {
        val hiSize = max(size * 2, 512)
        val bw = max(0.5f, frame.maxX - frame.minX)
        val bh = max(0.5f, frame.maxY - frame.minY)
        val cx = (frame.minX + frame.maxX) * 0.5f
        val cy = (frame.minY + frame.maxY) * 0.5f
        val scale = min((hiSize * 0.86f) / bw, (hiSize * 0.86f) / bh)
        val camX = hiSize * 0.5f - cx * scale
        val camY = hiSize * 0.5f + cy * scale

        val sxScale = if (frame.texWidth > 0) atlas.width.toFloat() / frame.texWidth else 1.0f
        val syScale = if (frame.texHeight > 0) atlas.height.toFloat() / frame.texHeight else 1.0f

        val hi = Bitmap.createBitmap(hiSize, hiSize, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(hi)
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

        var drawnAny = false
        for (q in frame.quads) {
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

            val blendLow = q.blend.lowercase()
            if (blendLow in setOf("overlay", "hard-light", "multiply", "darken", "lighten", "subtract")) {
                val tmpLayer = Bitmap.createBitmap(hiSize, hiSize, Bitmap.Config.ARGB_8888)
                try {
                    val tc = Canvas(tmpLayer)
                    paintNormal.alpha = (q.alpha * 255.0f).roundToInt().coerceIn(0, 255)
                    tc.save()
                    tc.concat(matrix)
                    tc.drawBitmap(atlas, srcRect, dstRect, paintNormal)
                    tc.restore()
                    SwfVectorRenderer.compositeBlendBitmap(hi, tmpLayer, blendLow)
                } finally {
                    tmpLayer.recycle()
                }
            } else {
                val p = when (blendLow) {
                    "add" -> paintAdd
                    "screen" -> paintScreen
                    else -> paintNormal
                }
                p.alpha = (q.alpha * 255.0f).roundToInt().coerceIn(0, 255)

                canvas.save()
                canvas.concat(matrix)
                canvas.drawBitmap(atlas, srcRect, dstRect, p)
                canvas.restore()
            }
            drawnAny = true
        }

        if (!drawnAny) {
            hi.recycle()
            return null
        }
        if (hiSize == size) return hi
        val scaled = Bitmap.createScaledBitmap(hi, size, size, true)
        if (scaled !== hi) hi.recycle()
        return scaled
    }

    /**
     * Crop a crisp 200x200 head icon from a rendered standby frame-0 bitmap (for special/custom models
     * that have no official head texture in DefaultPackage).
     */
    fun smartCropHead200(fullBmp: Bitmap): Bitmap {
        val w = fullBmp.width
        val h = fullBmp.height
        val px = IntArray(w * h)
        fullBmp.getPixels(px, 0, w, 0, 0, w, h)
        var minX = w
        var minY = h
        var maxX = -1
        var maxY = -1
        for (y in 0 until h) {
            val row = y * w
            for (x in 0 until w) {
                if (((px[row + x] ushr 24) and 0xFF) >= 24) {
                    if (x < minX) minX = x
                    if (x > maxX) maxX = x
                    if (y < minY) minY = y
                    if (y > maxY) maxY = y
                }
            }
        }
        val out = Bitmap.createBitmap(200, 200, Bitmap.Config.ARGB_8888)
        val c = Canvas(out)
        c.drawColor(0xFF141E30.toInt())
        if (maxX < minX || maxY < minY) {
            val p = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
            c.drawBitmap(fullBmp, null, Rect(0, 0, 200, 200), p)
            return out
        }
        val bw = (maxX - minX + 1).toFloat()
        val bh = (maxY - minY + 1).toFloat()
        // Focus gently on the upper-center 78% of the sprite so face/head fills the 200x200 avatar cleanly
        val side = max(bw, bh) * 0.82f
        val cx = (minX + maxX) * 0.5f
        val cy = minY + bh * 0.42f
        val half = side * 0.5f
        val srcLeft = (cx - half).roundToInt().coerceIn(0, max(0, w - 1))
        val srcTop = (cy - half).roundToInt().coerceIn(0, max(0, h - 1))
        val srcRight = (cx + half).roundToInt().coerceIn(srcLeft + 1, w)
        val srcBottom = (cy + half).roundToInt().coerceIn(srcTop + 1, h)
        val sw = srcRight - srcLeft
        val sh = srcBottom - srcTop
        val scale = min(188f / max(1, sw), 188f / max(1, sh))
        val dw = (sw * scale).roundToInt()
        val dh = (sh * scale).roundToInt()
        val dl = (200 - dw) / 2
        val dt = (200 - dh) / 2
        val p = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        c.drawBitmap(fullBmp, Rect(srcLeft, srcTop, srcRight, srcBottom), Rect(dl, dt, dl + dw, dt + dh), p)
        return out
    }

    /**
     * Render a high-resolution transparent standby frame-0 Bitmap directly from raw UnityFS
     * `.bundle` bytes (for example, a pristine official backup bundle before skin swap or a
     * live swapped bundle), optionally using a split-atlas dependency bundle (`share_assets_swf_*`).
     */
    fun renderBundleStandbyBitmap(
        bundleBytes: ByteArray,
        size: Int = 512,
        depBundleBytes: ByteArray? = null,
    ): Bitmap? {
        if (bundleBytes.isEmpty()) return null
        val targetSize = size.coerceIn(64, 1024)
        return try {
            val bundle = UnityFsBundle.unpack(bundleBytes)
            val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
            var atlasTex = UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            var atlasOwner = bundle

            if (atlasTex == null && depBundleBytes != null && depBundleBytes.isNotEmpty()) {
                val depBundle = UnityFsBundle.unpack(depBundleBytes)
                val depSf = UnityFsBundle.parseSerializedFile(depBundle.mainSerializedNode().data)
                val depTex = UnityFsBundle.listTexture2Ds(depSf).firstOrNull()
                if (depTex != null && depTex.width > 0 && depTex.height > 0) {
                    atlasTex = depTex
                    atlasOwner = depBundle
                }
            }
            val resolvedTex = atlasTex ?: return null
            val frame0 = extractStandbyFrame0(
                bundle = bundle,
                texWidthOverride = resolvedTex.width,
                texHeightOverride = resolvedTex.height,
            ) ?: return null
            val atlasBmp = UnityFsBundle.decodeTexture2D(
                bundle = atlasOwner,
                tex = resolvedTex,
                premultiplyAlpha = true,
                maxDim = 2048,
            )
            try {
                renderFrame0Bitmap(atlasBmp, frame0, size = targetSize)
            } finally {
                if (!atlasBmp.isRecycled) atlasBmp.recycle()
            }
        } catch (_: Throwable) {
            null
        }
    }
}
