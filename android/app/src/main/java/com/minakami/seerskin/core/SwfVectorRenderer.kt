package com.minakami.seerskin.core

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.ColorMatrix
import android.graphics.ColorMatrixColorFilter
import android.graphics.LinearGradient
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.RadialGradient
import android.graphics.Shader
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.util.zip.Inflater
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Native Android Skia 2D vector & Flash filter rasterizer + shelf-packer.
 * Renders DefineShape/1/2/3/4, DefineMorphShape/1/2, DefineBits* fills, gradients,
 * and Flash DropShadow/Glow/Blur/ColorMatrix filters with zero external FFDec dependency.
 */
object SwfVectorRenderer {

    private const val MAX_SHAPE_TILE_PX = 720
    private const val MAX_FILTER_TILE_PX = 680

    data class RenderedTile(
        val bitmap: Bitmap,
        val lx0: Float,
        val ly0: Float,
        val lx1: Float,
        val ly1: Float,
        val zoomUsed: Float,
        val solidSwatchArgb: Int? = null,
    )

    data class UniqueAtlasTile(
        val idx: Int,
        val bitmap: Bitmap,
        val w: Int,
        val h: Int,
        val solidSwatch: Boolean,
    )

    data class PackedAtlasResult(
        val atlasSize: Int,
        val packScale: Float,
        val straightRgba: ByteArray,
        val uvBoxes: List<IntArray>, // [x0, y0, x1, y1]
    )

    data class PackedAtlasBitmapResult(
        val atlasSize: Int,
        val packScale: Float,
        val atlasBitmap: Bitmap,
        val uvBoxes: List<IntArray>, // [x0, y0, x1, y1]
    )

    /**
     * Memory-safe lazy LRU bitmap map for huge bitmap-heavy SWFs (e.g. 40 MB / 211 bitmaps):
     * decodes each embedded JPEG/Lossless image on demand and recycles LRU evicted bitmaps
     * instead of holding all 211 decoded ARGB bitmaps in RAM simultaneously!
     */
    class LazySwfBitmapMap(
        private val swf: SwfParser.ParsedSwf,
        private val maxCached: Int = 20,
    ) : AbstractMap<Int, Bitmap>() {
        private val lru = object : LinkedHashMap<Int, Bitmap>(maxCached + 2, 0.75f, true) {
            override fun removeEldestEntry(eldest: MutableMap.MutableEntry<Int, Bitmap>?): Boolean {
                if (size > maxCached && eldest != null) {
                    val bmp = eldest.value
                    if (!bmp.isRecycled) bmp.recycle()
                    return true
                }
                return false
            }
        }

        override val entries: Set<Map.Entry<Int, Bitmap>> get() = emptySet()

        override fun get(key: Int): Bitmap? {
            lru[key]?.let { if (!it.isRecycled) return it else lru.remove(key) }
            val def = swf.bitmaps[key] ?: return null
            val decoded = try {
                when (def) {
                    is SwfParser.ParsedBitmap.Jpeg -> decodeSwfJpeg(def)
                    is SwfParser.ParsedBitmap.Lossless -> decodeSwfLossless(def)
                }
            } catch (_: Throwable) {
                null
            } ?: return null
            lru[key] = decoded
            return decoded
        }

        fun recycleAll() {
            for (b in lru.values) {
                if (!b.isRecycled) b.recycle()
            }
            lru.clear()
        }
    }

    // ------------------------------------------------------------------
    // SWF Embedded Bitmap Decoder (DefineBits / JPEG2 / JPEG3 / Lossless)
    // ------------------------------------------------------------------
    fun decodeEmbeddedBitmaps(swf: SwfParser.ParsedSwf): Map<Int, Bitmap> {
        val out = LinkedHashMap<Int, Bitmap>()
        for ((cid, bmpDef) in swf.bitmaps) {
            try {
                val decoded = when (bmpDef) {
                    is SwfParser.ParsedBitmap.Jpeg -> decodeSwfJpeg(bmpDef)
                    is SwfParser.ParsedBitmap.Lossless -> decodeSwfLossless(bmpDef)
                }
                if (decoded != null) out[cid] = decoded
            } catch (_: Throwable) {
                // Skip damaged individual bitmap silently
            }
        }
        return out
    }

    private fun decodeSwfJpeg(j: SwfParser.ParsedBitmap.Jpeg): Bitmap? {
        var raw = j.jpegBytes
        // Strip erroneous leading FF D9 FF D8 header seen in older Flash exporters
        if (raw.size >= 4 &&
            raw[0] == 0xFF.toByte() && raw[1] == 0xD9.toByte() &&
            raw[2] == 0xFF.toByte() && raw[3] == 0xD8.toByte()
        ) {
            raw = raw.copyOfRange(4, raw.size)
        }
        var bmp = try {
            BitmapFactory.decodeByteArray(raw, 0, raw.size)
        } catch (_: Throwable) {
            null
        }
        if (bmp == null && j.jpegTables != null && j.jpegTables.size > 4) {
            val tbl = j.jpegTables
            val tblEnd = if (tbl.size >= 2 && tbl[tbl.size - 2] == 0xFF.toByte() && tbl[tbl.size - 1] == 0xD9.toByte()) {
                tbl.size - 2
            } else {
                tbl.size
            }
            val rawStart = if (raw.size >= 2 && raw[0] == 0xFF.toByte() && raw[1] == 0xD8.toByte()) 2 else 0
            if (tblEnd > 0 && rawStart < raw.size) {
                val merged = ByteArray(tblEnd + (raw.size - rawStart))
                System.arraycopy(tbl, 0, merged, 0, tblEnd)
                System.arraycopy(raw, rawStart, merged, tblEnd, raw.size - rawStart)
                bmp = try {
                    BitmapFactory.decodeByteArray(merged, 0, merged.size)
                } catch (_: Throwable) {
                    null
                }
            }
        }
        if (bmp == null) return null
        val argbBmp = if (bmp.config != Bitmap.Config.ARGB_8888) {
            bmp.copy(Bitmap.Config.ARGB_8888, false).also { bmp.recycle() }
        } else {
            bmp
        }
        val alphaZ = j.alphaZlib
        if (alphaZ != null && alphaZ.isNotEmpty()) {
            val w = argbBmp.width
            val h = argbBmp.height
            val alphaBytes = inflateZlibExact(alphaZ, w * h)
            val pixels = IntArray(w * h)
            argbBmp.getPixels(pixels, 0, w, 0, 0, w, h)
            val lim = min(pixels.size, alphaBytes.size)
            for (i in 0 until lim) {
                val a = alphaBytes[i].toInt() and 0xFF
                val c = pixels[i]
                var r = (c ushr 16) and 0xFF
                var g = (c ushr 8) and 0xFF
                var b = c and 0xFF
                // SWF DefineBitsJPEG3 RGB is premultiplied against alpha; convert to straight for setPixels
                if (a in 1..254) {
                    val half = a ushr 1
                    r = min(255, (r * 255 + half) / a)
                    g = min(255, (g * 255 + half) / a)
                    b = min(255, (b * 255 + half) / a)
                } else if (a == 0) {
                    r = 0; g = 0; b = 0
                }
                pixels[i] = (a shl 24) or (r shl 16) or (g shl 8) or b
            }
            val combined = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
            combined.setPixels(pixels, 0, w, 0, 0, w, h)
            argbBmp.recycle()
            return combined
        }
        return argbBmp
    }

    private fun decodeSwfLossless(l: SwfParser.ParsedBitmap.Lossless): Bitmap? {
        val w = l.width
        val h = l.height
        if (w <= 0 || h <= 0) return null
        val raw = inflateZlibAll(l.zlibData)
        val pixels = IntArray(w * h)
        when (l.format) {
            3 -> { // 8-bit colormapped
                val ctCount = l.colorTableSizeMinus1 + 1
                val entrySize = if (l.hasAlpha) 4 else 3
                val ctBytes = ctCount * entrySize
                if (raw.size < ctBytes) return null
                val palette = IntArray(ctCount)
                for (i in 0 until ctCount) {
                    val o = i * entrySize
                    val r0 = raw[o].toInt() and 0xFF
                    val g0 = raw[o + 1].toInt() and 0xFF
                    val b0 = raw[o + 2].toInt() and 0xFF
                    val a = if (l.hasAlpha) (raw[o + 3].toInt() and 0xFF) else 255
                    palette[i] = unpremulToArgb(a, r0, g0, b0)
                }
                val stride = (w + 3) and 3.inv()
                var srcRow = ctBytes
                for (y in 0 until h) {
                    val dstRow = y * w
                    for (x in 0 until w) {
                        val idx = if (srcRow + x < raw.size) (raw[srcRow + x].toInt() and 0xFF) else 0
                        pixels[dstRow + x] = palette.getOrElse(idx) { 0 }
                    }
                    srcRow += stride
                }
            }
            4 -> { // 15-bit RGB
                val stride = (w * 2 + 3) and 3.inv()
                var srcRow = 0
                for (y in 0 until h) {
                    val dstRow = y * w
                    for (x in 0 until w) {
                        val o = srcRow + x * 2
                        if (o + 1 < raw.size) {
                            val v = ((raw[o].toInt() and 0xFF) shl 8) or (raw[o + 1].toInt() and 0xFF)
                            val r = ((v ushr 10) and 0x1F) * 255 / 31
                            val g = ((v ushr 5) and 0x1F) * 255 / 31
                            val b = (v and 0x1F) * 255 / 31
                            pixels[dstRow + x] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
                        }
                    }
                    srcRow += stride
                }
            }
            5 -> { // 32-bit XRGB or premul ARGB
                var src = 0
                for (i in pixels.indices) {
                    if (src + 3 >= raw.size) break
                    val a = if (l.hasAlpha) (raw[src].toInt() and 0xFF) else 255
                    val r0 = raw[src + 1].toInt() and 0xFF
                    val g0 = raw[src + 2].toInt() and 0xFF
                    val b0 = raw[src + 3].toInt() and 0xFF
                    pixels[i] = if (l.hasAlpha) unpremulToArgb(a, r0, g0, b0) else ((0xFF shl 24) or (r0 shl 16) or (g0 shl 8) or b0)
                    src += 4
                }
            }
            else -> return null
        }
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        bmp.setPixels(pixels, 0, w, 0, 0, w, h)
        return bmp
    }

    private fun unpremulToArgb(a: Int, r: Int, g: Int, b: Int): Int {
        if (a == 0) return 0
        if (a >= 255) return (0xFF shl 24) or (r shl 16) or (g shl 8) or b
        val half = a ushr 1
        val sr = min(255, (r * 255 + half) / a)
        val sg = min(255, (g * 255 + half) / a)
        val sb = min(255, (b * 255 + half) / a)
        return (a shl 24) or (sr shl 16) or (sg shl 8) or sb
    }

    // ------------------------------------------------------------------
    // DefineShape & DefineMorphShape Rasterization via Skia
    // ------------------------------------------------------------------
    fun renderShapeToTile(
        shape: SwfParser.ParsedShape,
        bitmaps: Map<Int, Bitmap>,
        targetZoom: Float,
    ): RenderedTile? {
        val rawW = max(1f, (shape.xmaxTwips - shape.xminTwips) / 20f)
        val rawH = max(1f, (shape.ymaxTwips - shape.yminTwips) / 20f)
        val maxSpan = max(rawW, rawH)
        // Guard oversized canvas (e.g. widescreen solid curtain) so single tile <= MAX_SHAPE_TILE_PX
        val effZoom = if (maxSpan * targetZoom > MAX_SHAPE_TILE_PX) {
            max(0.15f, MAX_SHAPE_TILE_PX / maxSpan)
        } else {
            targetZoom
        }
        val padPx = 2
        val cw = max(4, min(MAX_SHAPE_TILE_PX + 8, ceil(rawW * effZoom).toInt() + padPx * 2))
        val ch = max(4, min(MAX_SHAPE_TILE_PX + 8, ceil(rawH * effZoom).toInt() + padPx * 2))

        val oxPx = shape.x0Px * effZoom - padPx
        val oyPx = shape.y0Px * effZoom - padPx

        val bmp = Bitmap.createBitmap(cw, ch, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.save()
        canvas.translate(-oxPx, -oyPx)
        canvas.scale(effZoom / 20f, effZoom / 20f)

        val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        for (layer in shape.layers) {
            drawShapeLayer(canvas, layer, bitmaps, effZoom, paint)
        }
        canvas.restore()

        val bb = findTightAlphaBounds(bmp)
        if (bb == null) {
            bmp.recycle()
            return null
        }
        val bx0 = bb[0]
        val by0 = bb[1]
        val bx1 = bb[2]
        val by1 = bb[3]
        val crop = if (bx0 == 0 && by0 == 0 && bx1 == cw && by1 == ch) {
            bmp
        } else {
            val c = Bitmap.createBitmap(bmp, bx0, by0, bx1 - bx0, by1 - by0)
            bmp.recycle()
            c
        }

        val lx0 = (oxPx + bx0) / effZoom
        val ly0 = (oyPx + by0) / effZoom
        val lx1 = (oxPx + bx1) / effZoom
        val ly1 = (oyPx + by1) / effZoom

        val solidArgb = detectSolidColorRect(crop)
        val finalTile = if (solidArgb != null) {
            crop.recycle()
            val sw = Bitmap.createBitmap(16, 16, Bitmap.Config.ARGB_8888)
            sw.eraseColor(solidArgb)
            sw
        } else {
            crop
        }

        return RenderedTile(
            bitmap = finalTile,
            lx0 = lx0,
            ly0 = ly0,
            lx1 = lx1,
            ly1 = ly1,
            zoomUsed = effZoom,
            solidSwatchArgb = solidArgb,
        )
    }

    private data class DirEdge(
        val x0: Int,
        val y0: Int,
        val x1: Int,
        val y1: Int,
        val cx: Int,
        val cy: Int,
        val isCurve: Boolean,
        var used: Boolean = false,
    )

    private fun packPointKey(x: Int, y: Int): Long =
        (x.toLong() shl 32) or (y.toLong() and 0xFFFFFFFFL)

    private fun buildClosedFillPath(edges: List<DirEdge>): Path {
        val path = Path()
        path.fillType = Path.FillType.EVEN_ODD
        if (edges.isEmpty()) return path

        val byStart = HashMap<Long, MutableList<DirEdge>>(edges.size * 2)
        for (e in edges) {
            byStart.getOrPut(packPointKey(e.x0, e.y0)) { ArrayList(2) }.add(e)
        }

        for (seed in edges) {
            if (seed.used) continue
            seed.used = true
            val startX = seed.x0
            val startY = seed.y0
            path.moveTo(startX.toFloat(), startY.toFloat())
            var cur = seed
            while (true) {
                if (cur.isCurve) {
                    path.quadTo(cur.cx.toFloat(), cur.cy.toFloat(), cur.x1.toFloat(), cur.y1.toFloat())
                } else {
                    path.lineTo(cur.x1.toFloat(), cur.y1.toFloat())
                }
                if (cur.x1 == startX && cur.y1 == startY) break
                val cands = byStart[packPointKey(cur.x1, cur.y1)] ?: break
                var nextEdge: DirEdge? = null
                for (c in cands) {
                    if (!c.used) {
                        nextEdge = c
                        break
                    }
                }
                if (nextEdge == null) break
                nextEdge.used = true
                cur = nextEdge
            }
            path.close()
        }
        return path
    }

    private fun applyFillPaint(paint: Paint, fs: SwfParser.FillStyle, bitmaps: Map<Int, Bitmap>) {
        paint.style = Paint.Style.FILL
        paint.shader = null
        paint.color = 0xFF000000.toInt()
        when (fs) {
            is SwfParser.FillStyle.Solid -> {
                paint.color = fs.argb
            }
            is SwfParser.FillStyle.Gradient -> {
                if (fs.stops.isEmpty()) return
                val colors = IntArray(fs.stops.size) { fs.stops[it].argb }
                val pos = FloatArray(fs.stops.size) { (fs.stops[it].ratio / 255f).coerceIn(0f, 1f) }
                // Ensure strictly non-decreasing stop positions
                for (i in 1 until pos.size) {
                    if (pos[i] < pos[i - 1]) pos[i] = pos[i - 1]
                }
                val tm = when (fs.spreadMode) {
                    1 -> Shader.TileMode.MIRROR
                    2 -> Shader.TileMode.REPEAT
                    else -> Shader.TileMode.CLAMP
                }
                val shader: Shader = if (fs.isRadial) {
                    val fx = fs.focalPoint * 16384f
                    if (abs(fx) > 1f) {
                        // Approximate focal offset by shifting center slightly toward focal point
                        RadialGradient(fx * 0.45f, 0f, 16384f, colors, pos, tm)
                    } else {
                        RadialGradient(0f, 0f, 16384f, colors, pos, tm)
                    }
                } else {
                    LinearGradient(-16384f, 0f, 16384f, 0f, colors, pos, tm)
                }
                val m = swfMatrixToAndroid(fs.matrixTwips)
                shader.setLocalMatrix(m)
                paint.shader = shader
                paint.color = 0xFFFFFFFF.toInt()
            }
            is SwfParser.FillStyle.BitmapFill -> {
                val bmp = bitmaps[fs.bitmapId] ?: return
                val tm = if (fs.repeat) Shader.TileMode.REPEAT else Shader.TileMode.CLAMP
                val sh = BitmapShader(bmp, tm, tm)
                sh.setLocalMatrix(swfMatrixToAndroid(fs.matrixTwips))
                paint.shader = sh
                paint.isFilterBitmap = fs.smooth
                paint.color = 0xFFFFFFFF.toInt()
            }
        }
    }

    private fun drawShapeLayer(
        canvas: Canvas,
        layer: SwfParser.ShapeLayer,
        bitmaps: Map<Int, Bitmap>,
        effZoom: Float,
        paint: Paint,
    ) {
        if (layer.edges.isEmpty()) return

        // 1. Collect directed fill edges per 1-based FillStyle index
        val fillBuckets = LinkedHashMap<Int, MutableList<DirEdge>>()
        val lineBuckets = LinkedHashMap<Int, MutableList<SwfParser.ShapeEdge>>()

        for (e in layer.edges) {
            if (e.fill1 > 0) {
                fillBuckets.getOrPut(e.fill1) { ArrayList() }.add(
                    DirEdge(e.x0, e.y0, e.x1, e.y1, e.cx, e.cy, e.isCurve)
                )
            }
            if (e.fill0 > 0) {
                fillBuckets.getOrPut(e.fill0) { ArrayList() }.add(
                    DirEdge(e.x1, e.y1, e.x0, e.y0, e.cx, e.cy, e.isCurve)
                )
            }
            if (e.line > 0) {
                lineBuckets.getOrPut(e.line) { ArrayList() }.add(e)
            }
        }

        // Draw fills in style order (1..N)
        for (styleIdx in fillBuckets.keys.sorted()) {
            val fs = layer.fills.getOrNull(styleIdx - 1) ?: continue
            val edges = fillBuckets[styleIdx] ?: continue
            val path = buildClosedFillPath(edges)
            applyFillPaint(paint, fs, bitmaps)
            canvas.drawPath(path, paint)
        }

        // 2. Draw strokes
        for (lineIdx in lineBuckets.keys.sorted()) {
            val ls = layer.lines.getOrNull(lineIdx - 1) ?: continue
            val edges = lineBuckets[lineIdx] ?: continue
            val path = Path()
            var lastX = Int.MIN_VALUE
            var lastY = Int.MIN_VALUE
            for (e in edges) {
                if (e.x0 != lastX || e.y0 != lastY) {
                    path.moveTo(e.x0.toFloat(), e.y0.toFloat())
                }
                if (e.isCurve) {
                    path.quadTo(e.cx.toFloat(), e.cy.toFloat(), e.x1.toFloat(), e.y1.toFloat())
                } else {
                    path.lineTo(e.x1.toFloat(), e.y1.toFloat())
                }
                lastX = e.x1
                lastY = e.y1
            }
            paint.shader = null
            paint.style = Paint.Style.STROKE
            paint.strokeWidth = max(20f / max(0.5f, effZoom), ls.widthTwips.toFloat())
            paint.strokeCap = when (ls.capStyle) {
                1 -> Paint.Cap.BUTT
                2 -> Paint.Cap.SQUARE
                else -> Paint.Cap.ROUND
            }
            paint.strokeJoin = when (ls.joinStyle) {
                1 -> Paint.Join.BEVEL
                2 -> Paint.Join.MITER
                else -> Paint.Join.ROUND
            }
            paint.strokeMiter = ls.miterLimit.coerceIn(1f, 4f)
            if (ls.fillStyle != null) {
                applyFillPaint(paint, ls.fillStyle, bitmaps)
                paint.style = Paint.Style.STROKE
            } else {
                paint.color = ls.argb
            }
            canvas.drawPath(path, paint)
        }
    }

    private fun swfMatrixToAndroid(m: SwfParser.SwfMatrix): Matrix {
        val mat = Matrix()
        mat.setValues(
            floatArrayOf(
                m.a, m.c, m.tx,
                m.b, m.d, m.ty,
                0f, 0f, 1f,
            )
        )
        return mat
    }

    // ------------------------------------------------------------------
    // Exact Flash / Porter-Duff Blend Mode Compositor (API 26+ consistent)
    // ------------------------------------------------------------------
    private val blendLutCache = HashMap<String, ByteArray>()

    private fun getBlendLut(mode: String): ByteArray? = synchronized(blendLutCache) {
        blendLutCache[mode]?.let { return it }
        if (mode !in setOf("overlay", "hard-light", "multiply", "darken", "lighten", "subtract", "screen")) {
            return null
        }
        val lut = ByteArray(65536)
        for (d in 0..255) {
            val df = d / 255f
            val base = d shl 8
            for (s in 0..255) {
                val sf = s / 255f
                val out = when (mode) {
                    "overlay" -> if (df < 0.5f) 2f * df * sf else 1f - 2f * (1f - df) * (1f - sf)
                    "hard-light" -> if (sf < 0.5f) 2f * sf * df else 1f - 2f * (1f - sf) * (1f - df)
                    "multiply" -> df * sf
                    "darken" -> if (df < sf) df else sf
                    "lighten" -> if (df > sf) df else sf
                    "subtract" -> max(0f, df - sf)
                    else -> 1f - (1f - df) * (1f - sf)
                }
                lut[base or s] = (out * 255f + 0.5f).toInt().coerceIn(0, 255).toByte()
            }
        }
        blendLutCache[mode] = lut
        lut
    }

    /**
     * Blend a premultiplied ARGB_8888 src Bitmap onto premultiplied ARGB_8888 dst Bitmap
     * using exact Flash Porter-Duff source-over formulas for overlay/hard-light/multiply/darken/lighten/subtract.
     */
    fun compositeBlendBitmap(dst: Bitmap, src: Bitmap, mode: String) {
        val m = mode.lowercase()
        val lut = getBlendLut(m) ?: return
        val w = min(dst.width, src.width)
        val h = min(dst.height, src.height)
        if (w <= 0 || h <= 0) return
        val n = w * h
        val dPx = IntArray(n)
        val sPx = IntArray(n)
        dst.getPixels(dPx, 0, w, 0, 0, w, h)
        src.getPixels(sPx, 0, w, 0, 0, w, h)

        for (i in 0 until n) {
            val sp = sPx[i]
            val sa = (sp ushr 24) and 0xFF
            if (sa == 0) continue
            val dp = dPx[i]
            val da = (dp ushr 24) and 0xFF
            if (da == 0) {
                dPx[i] = sp
                continue
            }
            // Android ARGB_8888 getPixels() returns unpremultiplied straight ARGB!
            val sr = (sp ushr 16) and 0xFF
            val sg = (sp ushr 8) and 0xFF
            val sb = sp and 0xFF
            val dr = (dp ushr 16) and 0xFF
            val dg = (dp ushr 8) and 0xFF
            val db = dp and 0xFF

            val br = lut[(dr shl 8) or sr].toInt() and 0xFF
            val bg = lut[(dg shl 8) or sg].toInt() and 0xFF
            val bb = lut[(db shl 8) or sb].toInt() and 0xFF

            if (sa == 255 && da == 255) {
                dPx[i] = (0xFF shl 24) or (br shl 16) or (bg shl 8) or bb
            } else {
                val ws = sa * (255 - da)
                val wd = da * (255 - sa)
                val wb = sa * da
                val aoNum = sa * 255 + wd
                if (aoNum <= 0) {
                    dPx[i] = 0
                } else {
                    val half = aoNum ushr 1
                    val nr = ((ws * sr + wd * dr + wb * br + half) / aoNum).coerceIn(0, 255)
                    val ng = ((ws * sg + wd * dg + wb * bg + half) / aoNum).coerceIn(0, 255)
                    val nb = ((ws * sb + wd * db + wb * bb + half) / aoNum).coerceIn(0, 255)
                    val na = ((aoNum + 127) / 255).coerceIn(0, 255)
                    dPx[i] = (na shl 24) or (nr shl 16) or (ng shl 8) or nb
                }
            }
        }
        dst.setPixels(dPx, 0, w, 0, 0, w, h)
    }

    // ------------------------------------------------------------------
    // Filtered Subtree Compositing + Flash Filters
    // ------------------------------------------------------------------
    fun renderFilteredSubtree(
        cmd: SwfParser.DrawCmd.Filtered,
        baseTiles: Map<Pair<Int, Int>, RenderedTile>,
        baseZoom: Float,
        filterMaxScale: Float,
    ): RenderedTile? {
        var minx = Float.POSITIVE_INFINITY
        var miny = Float.POSITIVE_INFINITY
        var maxx = Float.NEGATIVE_INFINITY
        var maxy = Float.NEGATIVE_INFINITY
        val leafOps = ArrayList<Pair<SwfParser.DrawCmd, RenderedTile?>>(cmd.leaves.size)

        for (op in cmd.leaves) {
            if (op is SwfParser.DrawCmd.MaskPush || op is SwfParser.DrawCmd.MaskPop) {
                leafOps.add(op to null)
                continue
            }
            val lf = op as? SwfParser.DrawCmd.Leaf ?: continue
            val t = baseTiles[lf.cid to lf.ratio] ?: continue
            val m = lf.matrix
            val pts = arrayOf(
                m.apply(t.lx0, t.ly0),
                m.apply(t.lx1, t.ly0),
                m.apply(t.lx1, t.ly1),
                m.apply(t.lx0, t.ly1),
            )
            for ((wx, wy) in pts) {
                if (wx < minx) minx = wx
                if (wx > maxx) maxx = wx
                if (wy < miny) miny = wy
                if (wy > maxy) maxy = wy
            }
            leafOps.add(lf to t)
        }
        if (leafOps.none { it.second != null } || maxx <= minx || maxy <= miny) return null

        val pSc = max(1f, filterMaxScale)
        val subSpan = max(1f, max(maxx - minx, maxy - miny))
        val subZoom = max(baseZoom, min(baseZoom * pSc, min(min(6f, baseZoom * 4f), MAX_FILTER_TILE_PX / subSpan)))

        val cw = max(4, min(2048, ceil((maxx - minx) * subZoom).toInt() + 4))
        val ch = max(4, min(2048, ceil((maxy - miny) * subZoom).toInt() + 4))
        val oxPx = minx * subZoom - 2f
        val oyPx = miny * subZoom - 2f

        val subCanvasBmp = Bitmap.createBitmap(cw, ch, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(subCanvasBmp)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        val m = Matrix()
        val maskStack = ArrayList<Bitmap>()

        fun drawLeafOnto(targetCanvas: Canvas, lf: SwfParser.DrawCmd.Leaf, tile: RenderedTile, p: Paint) {
            val rz = subZoom / tile.zoomUsed
            val lm = lf.matrix
            val mA = lm.a * rz
            val mB = lm.b * rz
            val mC = lm.c * rz
            val mD = lm.d * rz
            val txPx = (lm.a * tile.lx0 + lm.c * tile.ly0 + lm.tx) * subZoom - oxPx
            val tyPx = (lm.b * tile.lx0 + lm.d * tile.ly0 + lm.ty) * subZoom - oyPx
            m.setValues(
                floatArrayOf(
                    mA, mC, txPx,
                    mB, mD, tyPx,
                    0f, 0f, 1f,
                )
            )
            if (tile.solidSwatchArgb != null) {
                targetCanvas.save()
                targetCanvas.concat(m)
                val dstW = (tile.lx1 - tile.lx0) * tile.zoomUsed
                val dstH = (tile.ly1 - tile.ly0) * tile.zoomUsed
                val scM = Matrix()
                scM.setScale(dstW / tile.bitmap.width.toFloat(), dstH / tile.bitmap.height.toFloat())
                targetCanvas.drawBitmap(tile.bitmap, scM, p)
                targetCanvas.restore()
            } else {
                targetCanvas.drawBitmap(tile.bitmap, m, p)
            }
        }

        try {
            for ((op, tile) in leafOps) {
                when (op) {
                    is SwfParser.DrawCmd.MaskPush -> {
                        val maskBmp = Bitmap.createBitmap(cw, ch, Bitmap.Config.ARGB_8888)
                        val mc = Canvas(maskBmp)
                        val mp = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
                        for (ml in op.leaves) {
                            val mt = baseTiles[ml.cid to ml.ratio] ?: continue
                            drawLeafOnto(mc, ml, mt, mp)
                        }
                        if (maskStack.isNotEmpty()) {
                            val interPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                                xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_IN)
                            }
                            mc.drawBitmap(maskStack.last(), 0f, 0f, interPaint)
                        }
                        maskStack.add(maskBmp)
                    }
                    is SwfParser.DrawCmd.MaskPop -> {
                        if (maskStack.isNotEmpty()) {
                            maskStack.removeAt(maskStack.size - 1).recycle()
                        }
                    }
                    is SwfParser.DrawCmd.Leaf -> {
                        if (tile == null) continue
                        val blend = op.blend.lowercase()
                        val needsCustomBlend = blend in setOf("overlay", "hard-light", "multiply", "darken", "lighten", "subtract")
                        val hasMask = maskStack.isNotEmpty()

                        if (needsCustomBlend || hasMask) {
                            val tmpBmp = Bitmap.createBitmap(cw, ch, Bitmap.Config.ARGB_8888)
                            try {
                                val tc = Canvas(tmpBmp)
                                paint.colorFilter = if (op.cxform.isIdentity) null else cxformToColorFilter(op.cxform)
                                paint.xfermode = null
                                drawLeafOnto(tc, op, tile, paint)
                                if (hasMask) {
                                    val clipPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                                        xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_IN)
                                    }
                                    tc.drawBitmap(maskStack.last(), 0f, 0f, clipPaint)
                                }
                                if (needsCustomBlend) {
                                    compositeBlendBitmap(subCanvasBmp, tmpBmp, blend)
                                } else {
                                    paint.colorFilter = null
                                    paint.xfermode = when (blend) {
                                        "add" -> PorterDuffXfermode(PorterDuff.Mode.ADD)
                                        "screen" -> PorterDuffXfermode(PorterDuff.Mode.SCREEN)
                                        else -> null
                                    }
                                    canvas.drawBitmap(tmpBmp, 0f, 0f, paint)
                                }
                            } finally {
                                tmpBmp.recycle()
                            }
                        } else {
                            paint.colorFilter = if (op.cxform.isIdentity) null else cxformToColorFilter(op.cxform)
                            paint.xfermode = when (blend) {
                                "add" -> PorterDuffXfermode(PorterDuff.Mode.ADD)
                                "screen" -> PorterDuffXfermode(PorterDuff.Mode.SCREEN)
                                else -> null
                            }
                            drawLeafOnto(canvas, op, tile, paint)
                        }
                    }
                    else -> {}
                }
            }
        } finally {
            for (mb in maskStack) if (!mb.isRecycled) mb.recycle()
            maskStack.clear()
        }

        val preBb = findTightAlphaBounds(subCanvasBmp)
        if (preBb == null) {
            subCanvasBmp.recycle()
            return null
        }
        val subCrop = Bitmap.createBitmap(subCanvasBmp, preBb[0], preBb[1], preBb[2] - preBb[0], preBb[3] - preBb[1])
        subCanvasBmp.recycle()
        val preLx = (oxPx + preBb[0]) / subZoom
        val preLy = (oyPx + preBb[1]) / subZoom

        val (fltBmp, padL, padT) = applyFlashFilters(subCrop, cmd.filters, subZoom)
        if (fltBmp !== subCrop) subCrop.recycle()

        val postBb = findTightAlphaBounds(fltBmp)
        if (postBb == null) {
            fltBmp.recycle()
            return null
        }
        val finalCrop = Bitmap.createBitmap(fltBmp, postBb[0], postBb[1], postBb[2] - postBb[0], postBb[3] - postBb[1])
        if (finalCrop !== fltBmp) fltBmp.recycle()

        val flx0 = preLx + (postBb[0] - padL) / subZoom
        val fly0 = preLy + (postBb[1] - padT) / subZoom
        val flx1 = flx0 + finalCrop.width / subZoom
        val fly1 = fly0 + finalCrop.height / subZoom

        return RenderedTile(finalCrop, flx0, fly0, flx1, fly1, subZoom, solidSwatchArgb = null)
    }

    private fun cxformToColorFilter(cx: SwfParser.SwfCxform): ColorMatrixColorFilter =
        ColorMatrixColorFilter(
            ColorMatrix(
                floatArrayOf(
                    cx.mr, 0f, 0f, 0f, cx.ar.toFloat(),
                    0f, cx.mg, 0f, 0f, cx.ag.toFloat(),
                    0f, 0f, cx.mb, 0f, cx.ab.toFloat(),
                    0f, 0f, 0f, cx.ma, cx.aa.toFloat(),
                )
            )
        )

    private fun applyFlashFilters(
        src: Bitmap,
        filters: List<SwfParser.SwfFilter>,
        zoom: Float,
    ): Triple<Bitmap, Int, Int> {
        var cur = src
        var padLeftTotal = 0
        var padTopTotal = 0

        for (f in filters) {
            when (f) {
                is SwfParser.SwfFilter.ColorMatrix -> {
                    if (f.matrix20.size == 20) {
                        val dst = Bitmap.createBitmap(cur.width, cur.height, Bitmap.Config.ARGB_8888)
                        val c = Canvas(dst)
                        val p = Paint().apply {
                            colorFilter = ColorMatrixColorFilter(ColorMatrix(f.matrix20))
                        }
                        c.drawBitmap(cur, 0f, 0f, p)
                        if (cur !== src) cur.recycle()
                        cur = dst
                    }
                }
                is SwfParser.SwfFilter.Blur -> {
                    val rad = max(f.blurX * zoom, f.blurY * zoom) * 0.38f
                    if (rad < 0.2f) continue
                    val pad = ceil(rad * 2.2f).toInt() + 2
                    val nw = min(2048, cur.width + pad * 2)
                    val nh = min(2048, cur.height + pad * 2)
                    val blurred = blurRgbaBitmap(cur, pad, nw, nh, rad)
                    if (cur !== src) cur.recycle()
                    cur = blurred
                    padLeftTotal += pad
                    padTopTotal += pad
                }
                is SwfParser.SwfFilter.Glow, is SwfParser.SwfFilter.DropShadow -> {
                    val argb: Int
                    val bx: Float
                    val by: Float
                    val strength: Float
                    val inner: Boolean
                    val knockout: Boolean
                    val dxOff: Int
                    val dyOff: Int
                    if (f is SwfParser.SwfFilter.DropShadow) {
                        argb = f.argb; bx = f.blurX; by = f.blurY
                        strength = max(0f, f.strength); inner = f.inner; knockout = f.knockout
                        val dist = f.distance * zoom
                        dxOff = (dist * cos(f.angle)).roundToInt()
                        dyOff = (dist * sin(f.angle)).roundToInt()
                    } else {
                        val g = f as SwfParser.SwfFilter.Glow
                        argb = g.argb; bx = g.blurX; by = g.blurY
                        strength = max(0f, g.strength); inner = g.inner; knockout = g.knockout
                        dxOff = 0; dyOff = 0
                    }

                    val rad = max(bx * zoom, by * zoom) * 0.38f
                    val cr = (argb ushr 16) and 0xFF
                    val cg = (argb ushr 8) and 0xFF
                    val cb = argb and 0xFF
                    val ca = (argb ushr 24) and 0xFF
                    val aScale = strength * (ca / 255f)

                    if (inner) {
                        val w = cur.width
                        val h = cur.height
                        val srcPx = IntArray(w * h)
                        cur.getPixels(srcPx, 0, w, 0, 0, w, h)
                        val invA = IntArray(w * h) { i -> 255 - ((srcPx[i] ushr 24) and 0xFF) }
                        if (rad >= 0.2f) boxBlurAlpha3Pass(invA, w, h, rad)
                        val glowBmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
                        val glowPx = IntArray(w * h)
                        for (y in 0 until h) {
                            for (x in 0 until w) {
                                val i = y * w + x
                                val oa = (srcPx[i] ushr 24) and 0xFF
                                if (oa == 0) continue
                                val sx = x - dxOff
                                val sy = y - dyOff
                                val ia = if (sx in 0 until w && sy in 0 until h) invA[sy * w + sx] else 255
                                val ga = ((ia * aScale).roundToInt().coerceIn(0, 255) * oa + 127) / 255
                                glowPx[i] = (ga shl 24) or (cr shl 16) or (cg shl 8) or cb
                            }
                        }
                        glowBmp.setPixels(glowPx, 0, w, 0, 0, w, h)
                        val out = if (knockout) {
                            glowBmp
                        } else {
                            val merged = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
                            val cv = Canvas(merged)
                            cv.drawBitmap(cur, 0f, 0f, null)
                            cv.drawBitmap(glowBmp, 0f, 0f, null)
                            glowBmp.recycle()
                            merged
                        }
                        if (cur !== src) cur.recycle()
                        cur = out
                        continue
                    }

                    val pad = ceil(rad * 2.4f + max(abs(dxOff), abs(dyOff))).toInt() + 2
                    val nw = min(2048, cur.width + pad * 2)
                    val nh = min(2048, cur.height + pad * 2)
                    val w = cur.width
                    val h = cur.height
                    val srcPx = IntArray(w * h)
                    cur.getPixels(srcPx, 0, w, 0, 0, w, h)
                    val alphaBuf = IntArray(nw * nh)
                    for (y in 0 until h) {
                        val dy = y + pad + dyOff
                        if (dy !in 0 until nh) continue
                        for (x in 0 until w) {
                            val dx = x + pad + dxOff
                            if (dx !in 0 until nw) continue
                            alphaBuf[dy * nw + dx] = (srcPx[y * w + x] ushr 24) and 0xFF
                        }
                    }
                    if (rad >= 0.2f) boxBlurAlpha3Pass(alphaBuf, nw, nh, rad)
                    val glowPx = IntArray(nw * nh)
                    for (i in glowPx.indices) {
                        val ga = (alphaBuf[i] * aScale).roundToInt().coerceIn(0, 255)
                        if (ga > 0) glowPx[i] = (ga shl 24) or (cr shl 16) or (cg shl 8) or cb
                    }
                    val out = Bitmap.createBitmap(nw, nh, Bitmap.Config.ARGB_8888)
                    out.setPixels(glowPx, 0, nw, 0, 0, nw, nh)
                    if (!knockout) {
                        val cv = Canvas(out)
                        cv.drawBitmap(cur, pad.toFloat(), pad.toFloat(), null)
                    }
                    if (cur !== src) cur.recycle()
                    cur = out
                    padLeftTotal += pad
                    padTopTotal += pad
                }
            }
        }
        return Triple(cur, padLeftTotal, padTopTotal)
    }

    private fun boxBlurAlpha3Pass(buf: IntArray, w: Int, h: Int, sigma: Float) {
        val r = max(1, (sigma * 1.15f).roundToInt().coerceAtMost(64))
        val tmp = IntArray(buf.size)
        val win = r * 2 + 1
        repeat(3) {
            // Horizontal pass
            for (y in 0 until h) {
                val row = y * w
                var sum = 0
                for (kx in -r..r) {
                    sum += buf[row + kx.coerceIn(0, w - 1)]
                }
                for (x in 0 until w) {
                    tmp[row + x] = sum / win
                    val rem = buf[row + (x - r).coerceIn(0, w - 1)]
                    val add = buf[row + (x + r + 1).coerceIn(0, w - 1)]
                    sum += add - rem
                }
            }
            // Vertical pass
            for (x in 0 until w) {
                var sum = 0
                for (ky in -r..r) {
                    sum += tmp[ky.coerceIn(0, h - 1) * w + x]
                }
                for (y in 0 until h) {
                    buf[y * w + x] = sum / win
                    val rem = tmp[(y - r).coerceIn(0, h - 1) * w + x]
                    val add = tmp[(y + r + 1).coerceIn(0, h - 1) * w + x]
                    sum += add - rem
                }
            }
        }
    }

    private fun blurRgbaBitmap(src: Bitmap, pad: Int, nw: Int, nh: Int, sigma: Float): Bitmap {
        val w = src.width
        val h = src.height
        val srcPx = IntArray(w * h)
        src.getPixels(srcPx, 0, w, 0, 0, w, h)
        val aArr = IntArray(nw * nh)
        val rArr = IntArray(nw * nh)
        val gArr = IntArray(nw * nh)
        val bArr = IntArray(nw * nh)
        for (y in 0 until h) {
            val dy = y + pad
            if (dy !in 0 until nh) continue
            for (x in 0 until w) {
                val dx = x + pad
                if (dx !in 0 until nw) continue
                val c = srcPx[y * w + x]
                val a = (c ushr 24) and 0xFF
                if (a == 0) continue
                val idx = dy * nw + dx
                aArr[idx] = a
                // Premultiply RGB by A before blurring so transparent edges don't bleed black
                rArr[idx] = ((c ushr 16) and 0xFF) * a
                gArr[idx] = ((c ushr 8) and 0xFF) * a
                bArr[idx] = (c and 0xFF) * a
            }
        }
        boxBlurAlpha3Pass(aArr, nw, nh, sigma)
        boxBlurAlpha3Pass(rArr, nw, nh, sigma)
        boxBlurAlpha3Pass(gArr, nw, nh, sigma)
        boxBlurAlpha3Pass(bArr, nw, nh, sigma)
        val outPx = IntArray(nw * nh)
        for (i in outPx.indices) {
            val a = aArr[i].coerceIn(0, 255)
            if (a == 0) continue
            val half = a ushr 1
            val r = min(255, (rArr[i] + half) / a)
            val g = min(255, (gArr[i] + half) / a)
            val b = min(255, (bArr[i] + half) / a)
            outPx[i] = (a shl 24) or (r shl 16) or (g shl 8) or b
        }
        val out = Bitmap.createBitmap(nw, nh, Bitmap.Config.ARGB_8888)
        out.setPixels(outPx, 0, nw, 0, 0, nw, nh)
        return out
    }

    // ------------------------------------------------------------------
    // Solid Color Rect Detection, Tight Bounds, Shelf-Pack & Straight RGBA
    // ------------------------------------------------------------------
    private fun findTightAlphaBounds(bmp: Bitmap): IntArray? {
        val w = bmp.width
        val h = bmp.height
        val row = IntArray(w)
        var minX = w
        var maxX = -1
        var minY = h
        var maxY = -1
        for (y in 0 until h) {
            bmp.getPixels(row, 0, w, 0, y, w, 1)
            for (x in 0 until w) {
                if (((row[x] ushr 24) and 0xFF) > 0) {
                    if (x < minX) minX = x
                    if (x > maxX) maxX = x
                    if (y < minY) minY = y
                    if (y > maxY) maxY = y
                }
            }
        }
        if (maxX < minX || maxY < minY) return null
        return intArrayOf(minX, minY, maxX + 1, maxY + 1)
    }

    private fun detectSolidColorRect(bmp: Bitmap): Int? {
        val w = bmp.width
        val h = bmp.height
        if (w < 128 || h < 128) return null
        val cPx = bmp.getPixel(w / 2, h / 2)
        val ca = (cPx ushr 24) and 0xFF
        if (ca < 20) return null
        val cr = (cPx ushr 16) and 0xFF
        val cg = (cPx ushr 8) and 0xFF
        val cb = cPx and 0xFF

        for ((cx, cy) in listOf(3 to 3, (w - 4) to 3, 3 to (h - 4), (w - 4) to (h - 4))) {
            if (((bmp.getPixel(cx, cy) ushr 24) and 0xFF) < 20) return null
        }

        val row = IntArray(w)
        val stepY = max(1, (h - 4) / 32)
        val stepX = max(1, (w - 4) / 32)
        var y = 2
        while (y < h - 2) {
            bmp.getPixels(row, 0, w, 0, y, w, 1)
            var x = 2
            while (x < w - 2) {
                val p = row[x]
                val a = (p ushr 24) and 0xFF
                val r = (p ushr 16) and 0xFF
                val g = (p ushr 8) and 0xFF
                val b = p and 0xFF
                if (abs(a - ca) > 2 || abs(r - cr) > 2 || abs(g - cg) > 2 || abs(b - cb) > 2) {
                    return null
                }
                x += stepX
            }
            y += stepY
        }
        return cPx
    }

    fun computeTileDigest(bmp: Bitmap): String {
        val w = bmp.width
        val h = bmp.height
        val px = IntArray(w * h)
        bmp.getPixels(px, 0, w, 0, 0, w, h)
        val md = MessageDigest.getInstance("SHA-256")
        val bb = ByteBuffer.allocate(px.size * 4)
        bb.asIntBuffer().put(px)
        md.update(bb.array())
        val dig = md.digest().joinToString("") { "%02x".format(it) }
        return "${dig}_${w}x${h}"
    }

    fun shelfPack(sizes: List<Pair<Int, Int>>, atlasSize: Int, pad: Int = 2): List<Pair<Int, Int>>? {
        if (sizes.isEmpty()) return emptyList()
        val indexed = sizes.indices.sortedByDescending { sizes[it].second * 100000 + sizes[it].first }
        val positions = Array(sizes.size) { 0 to 0 }
        var curX = pad
        var curY = pad
        var rowH = 0
        for (i in indexed) {
            val (w, h) = sizes[i]
            if (w + pad * 2 > atlasSize || h + pad * 2 > atlasSize) return null
            if (curX + w + pad > atlasSize) {
                curX = pad
                curY += rowH + pad
                rowH = 0
            }
            if (curY + h + pad > atlasSize) return null
            positions[i] = curX to curY
            curX += w + pad
            if (h > rowH) rowH = h
        }
        return positions.toList()
    }

    /**
     * Pack unique tiles directly onto a native-heap ARGB_8888 [Bitmap] WITHOUT allocating a 256 MB
     * Java RGBA ByteArray (for 8192px atlases). Caller MUST recycle [PackedAtlasBitmapResult.atlasBitmap]!
     */
    fun packAtlasToBitmap(
        tiles: List<UniqueAtlasTile>,
        maxAtlas: Int = 4096,
    ): PackedAtlasBitmapResult {
        val rawSizes = tiles.map { it.w to it.h }
        val candidates = listOf(2048, 4096, maxAtlas).filter { it <= maxAtlas }.distinct()
        var chosenAtlas = maxAtlas
        var chosenScale = 1.0f
        var chosenPos: List<Pair<Int, Int>>? = null

        for (targetSz in candidates) {
            val pos = shelfPack(rawSizes, targetSz, pad = 2)
            if (pos != null) {
                chosenAtlas = targetSz
                chosenScale = 1.0f
                chosenPos = pos
                break
            }
        }

        if (chosenPos == null) {
            chosenAtlas = maxAtlas
            var lo = 0.1f
            var hi = 1.0f
            var bestSc = 0.1f
            var bestPos: List<Pair<Int, Int>>? = null
            repeat(18) {
                val mid = (lo + hi) * 0.5f
                val scaledSizes = rawSizes.map { (w, h) ->
                    max(1, (w * mid).roundToInt()) to max(1, (h * mid).roundToInt())
                }
                val pos = shelfPack(scaledSizes, chosenAtlas, pad = 2)
                if (pos != null) {
                    bestSc = mid
                    bestPos = pos
                    lo = mid
                } else {
                    hi = mid
                }
            }
            chosenScale = bestSc
            chosenPos = bestPos ?: throw IllegalStateException("部件贴片过多，无法打包进 ${chosenAtlas}x${chosenAtlas} 图集")
        }

        val atlasBmp = Bitmap.createBitmap(chosenAtlas, chosenAtlas, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(atlasBmp)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply {
            xfermode = PorterDuffXfermode(PorterDuff.Mode.SRC)
        }
        val uvBoxes = ArrayList<IntArray>(tiles.size)
        val flipMatrix = Matrix()

        for (i in tiles.indices) {
            val u = tiles[i]
            val (px, py) = chosenPos[i]
            val sw = if (chosenScale < 0.9999f) max(1, (u.w * chosenScale).roundToInt()) else u.w
            val sh = if (chosenScale < 0.9999f) max(1, (u.h * chosenScale).roundToInt()) else u.h

            val partBmp = if (sw != u.w || sh != u.h) {
                NativeCodec.scaleBitmapSafe(u.bitmap, sw, sh)
            } else {
                u.bitmap
            }
            // Flip vertically so Unity bottom-origin UV maps upright cleanly
            flipMatrix.reset()
            flipMatrix.postScale(1f, -1f)
            flipMatrix.postTranslate(px.toFloat(), (py + sh).toFloat())
            canvas.drawBitmap(partBmp, flipMatrix, paint)
            if (partBmp !== u.bitmap) partBmp.recycle()

            uvBoxes.add(intArrayOf(px, py, px + sw, py + sh))
        }

        return PackedAtlasBitmapResult(chosenAtlas, chosenScale, atlasBmp, uvBoxes)
    }

    fun packAtlasAndExportStraightRgba(
        tiles: List<UniqueAtlasTile>,
        maxAtlas: Int = 4096,
    ): PackedAtlasResult {
        val packed = packAtlasToBitmap(tiles, maxAtlas)
        val rgba = ByteArray(packed.atlasSize * packed.atlasSize * 4)
        packed.atlasBitmap.copyPixelsToBuffer(ByteBuffer.wrap(rgba))
        packed.atlasBitmap.recycle()
        UnityFsBundle.unpremultiplyRgbaInPlace(rgba)
        return PackedAtlasResult(packed.atlasSize, packed.packScale, rgba, packed.uvBoxes)
    }

    // ------------------------------------------------------------------
    // Inflate helpers
    // ------------------------------------------------------------------
    private fun inflateZlibAll(src: ByteArray): ByteArray {
        val inf = Inflater()
        inf.setInput(src)
        val out = java.io.ByteArrayOutputStream(max(1024, src.size * 3))
        val buf = ByteArray(8192)
        try {
            while (!inf.finished()) {
                val n = inf.inflate(buf)
                if (n > 0) out.write(buf, 0, n)
                else if (inf.needsInput() || inf.needsDictionary()) break
            }
        } finally {
            inf.end()
        }
        return out.toByteArray()
    }

    private fun inflateZlibExact(src: ByteArray, expectedLen: Int): ByteArray {
        val out = ByteArray(expectedLen)
        val inf = Inflater()
        inf.setInput(src)
        try {
            var off = 0
            while (!inf.finished() && off < expectedLen) {
                val n = inf.inflate(out, off, expectedLen - off)
                if (n > 0) off += n
                else if (inf.needsInput() || inf.needsDictionary()) break
            }
        } finally {
            inf.end()
        }
        return out
    }
}
