package com.minakami.seerskin.core

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Typeface
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.core.content.FileProvider
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.OutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Pure-Kotlin high-quality transparent animated GIF89a encoder + cute speech-bubble overlay +
 * Android MediaStore gallery saver (Pictures/SeerSkinStudio/) & QQ/WeChat share helper.
 *
 * Uses Median-Cut 255-color quantization with index 0 reserved for full transparency and
 * Graphic Control Extension disposal=2 (restore to background) so animated Spine stickers
 * loop crisply with zero ghosting or dark fringes in QQ, WeChat, and Android Gallery.
 */
object TransparentGifEncoder {

    data class SavedStickerResult(
        val displayName: String,
        val galleryPath: String,
        val shareFile: File,
        val sizeBytes: Int,
        val frameCount: Int,
        val mimeType: String,
    )

    /**
     * Optionally draw a cute rounded speech bubble at the top of a transparent ARGB frame.
     */
    fun overlaySpeechBubble(src: Bitmap, text: String): Bitmap {
        val clean = text.trim()
        if (clean.isEmpty()) return src
        val w = src.width
        val h = src.height
        val out = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val cv = Canvas(out)

        // Draw character slightly lowered if bubble needs headroom
        val bubbleReserve = (h * 0.22f).toInt().coerceIn(52, 92)
        val charDst = RectF(
            w * 0.04f,
            bubbleReserve * 0.55f,
            w * 0.96f,
            h.toFloat(),
        )
        val bmpPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        cv.drawBitmap(src, null, charDst, bmpPaint)

        // Measure & wrap bubble text into at most 2 lines
        val fontSize = (w * 0.056f).coerceIn(14f, 24f)
        val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(24, 32, 54)
            textSize = fontSize
            typeface = Typeface.DEFAULT_BOLD
            textAlign = Paint.Align.CENTER
        }
        val maxTextW = w * 0.80f
        val lines = wrapText(clean, textPaint, maxTextW, maxLines = 2)
        val fm = textPaint.fontMetrics
        val lineH = (fm.descent - fm.ascent) * 1.12f
        val measuredW = lines.maxOfOrNull { textPaint.measureText(it) } ?: 60f
        val padX = fontSize * 0.85f
        val padY = fontSize * 0.48f
        val boxW = (measuredW + padX * 2f).coerceAtMost(w * 0.92f)
        val boxH = lines.size * lineH + padY * 2f
        val left = (w - boxW) * 0.5f
        val top = 6f
        val rect = RectF(left, top, left + boxW, top + boxH)
        val radius = minOf(boxH * 0.45f, 18f)

        // Bubble shadow
        val shadowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(64, 15, 23, 42)
            style = Paint.Style.FILL
        }
        cv.drawRoundRect(RectF(rect.left, rect.top + 3f, rect.right, rect.bottom + 3f), radius, radius, shadowPaint)

        // Bubble body + tail
        val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(246, 255, 255, 255)
            style = Paint.Style.FILL
        }
        val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(59, 130, 246)
            strokeWidth = maxOf(2.2f, w * 0.007f)
            style = Paint.Style.STROKE
            strokeJoin = Paint.Join.ROUND
        }
        val tailPath = Path().apply {
            val cx = w * 0.5f
            moveTo(cx - 8f, rect.bottom - 1f)
            lineTo(cx, rect.bottom + 9f)
            lineTo(cx + 8f, rect.bottom - 1f)
            close()
        }
        cv.drawRoundRect(rect, radius, radius, fillPaint)
        cv.drawPath(tailPath, fillPaint)
        cv.drawRoundRect(rect, radius, radius, strokePaint)

        // Draw lines
        var baseline = rect.top + padY - fm.ascent
        for (ln in lines) {
            cv.drawText(ln, w * 0.5f, baseline, textPaint)
            baseline += lineH
        }
        return out
    }

    private fun wrapText(text: String, paint: Paint, maxW: Float, maxLines: Int): List<String> {
        if (paint.measureText(text) <= maxW) return listOf(text)
        val lines = ArrayList<String>(maxLines)
        var cur = StringBuilder()
        for (ch in text) {
            val next = cur.toString() + ch
            if (cur.isNotEmpty() && paint.measureText(next) > maxW) {
                lines.add(cur.toString())
                if (lines.size >= maxLines) {
                    val last = lines.last()
                    lines[lines.lastIndex] = if (last.length > 1) last.dropLast(1) + "…" else last
                    return lines
                }
                cur = StringBuilder().append(ch)
            } else {
                cur.append(ch)
            }
        }
        if (cur.isNotEmpty()) lines.add(cur.toString())
        return lines
    }

    /**
     * Encode a list of transparent ARGB_8888 Bitmaps into a looping transparent GIF89a ByteArray.
     */
    fun encodeTransparentGif(
        frames: List<Bitmap>,
        fps: Int = 14,
        alphaThreshold: Int = 96,
    ): ByteArray {
        require(frames.isNotEmpty()) { "至少需要 1 帧图像才能导出 GIF" }
        val width = frames[0].width
        val height = frames[0].height
        val delayCs = maxOf(2, (100.0 / maxOf(1, fps) + 0.5).toInt())

        // Extract ARGB pixel arrays for all frames
        val allPixels = ArrayList<IntArray>(frames.size)
        for (bmp in frames) {
            val px = IntArray(width * height)
            val src = if (bmp.width == width && bmp.height == height) {
                bmp
            } else {
                Bitmap.createScaledBitmap(bmp, width, height, true)
            }
            src.getPixels(px, 0, width, 0, 0, width, height)
            if (src !== bmp) src.recycle()
            allPixels.add(px)
        }

        // Build global 255-color Median-Cut palette across all frames (index 0 = transparent)
        val palette = buildMedianCutPalette(allPixels, alphaThreshold)

        val out = ByteArrayOutputStream(width * height * maxOf(1, frames.size / 3))
        // 1. GIF89a Header
        out.write("GIF89a".toByteArray(Charsets.US_ASCII))
        // 2. Logical Screen Descriptor (Global Color Table = 256 entries -> packed 0xF7)
        writeShortLE(out, width)
        writeShortLE(out, height)
        out.write(0xF7) // GCT flag(1) | colorRes(7) | sort(0) | size(7 => 2^(7+1)=256)
        out.write(0)    // Background color index = 0 (transparent)
        out.write(0)    // Pixel aspect ratio
        // 3. Global Color Table (256 * 3 bytes)
        out.write(palette)
        // 4. Netscape 2.0 Application Extension (infinite loop)
        out.write(byteArrayOf(0x21, 0xFF.toByte(), 0x0B))
        out.write("NETSCAPE2.0".toByteArray(Charsets.US_ASCII))
        out.write(byteArrayOf(0x03, 0x01, 0x00, 0x00, 0x00))

        // Fast 5-bit RGB -> palette index lookup cache
        val lut = ByteArray(32 * 32 * 32) { -1 }

        // 5. Encode each frame
        val indices = ByteArray(width * height)
        for (px in allPixels) {
            mapPixelsToPalette(px, palette, lut, alphaThreshold, indices)

            // Graphic Control Extension: disposal=2 (restore to bg), transparent flag=1, index=0
            out.write(byteArrayOf(0x21, 0xF9.toByte(), 0x04, 0x09)) // (2 << 2) | 1 = 0x09
            writeShortLE(out, delayCs)
            out.write(0) // transparent color index = 0
            out.write(0) // block terminator

            // Image Descriptor
            out.write(0x2C)
            writeShortLE(out, 0)
            writeShortLE(out, 0)
            writeShortLE(out, width)
            writeShortLE(out, height)
            out.write(0) // no local color table, not interlaced

            // LZW Image Data (minCodeSize = 8)
            out.write(8)
            lzwEncode(indices, 8, out)
            out.write(0) // block terminator
        }

        // 6. GIF Trailer
        out.write(0x3B)
        return out.toByteArray()
    }

    /**
     * Pure-JVM entry point for unit testing without Android Bitmap dependency.
     */
    fun encodeTransparentGifFromArgb(
        width: Int,
        height: Int,
        framesArgb: List<IntArray>,
        fps: Int = 14,
        alphaThreshold: Int = 96,
    ): ByteArray {
        require(framesArgb.isNotEmpty() && width > 0 && height > 0)
        val delayCs = maxOf(2, (100.0 / maxOf(1, fps) + 0.5).toInt())
        val palette = buildMedianCutPalette(framesArgb, alphaThreshold)

        val out = ByteArrayOutputStream(width * height)
        out.write("GIF89a".toByteArray(Charsets.US_ASCII))
        writeShortLE(out, width)
        writeShortLE(out, height)
        out.write(0xF7)
        out.write(0)
        out.write(0)
        out.write(palette)
        out.write(byteArrayOf(0x21, 0xFF.toByte(), 0x0B))
        out.write("NETSCAPE2.0".toByteArray(Charsets.US_ASCII))
        out.write(byteArrayOf(0x03, 0x01, 0x00, 0x00, 0x00))

        val lut = ByteArray(32 * 32 * 32) { -1 }
        val indices = ByteArray(width * height)
        for (px in framesArgb) {
            mapPixelsToPalette(px, palette, lut, alphaThreshold, indices)
            out.write(byteArrayOf(0x21, 0xF9.toByte(), 0x04, 0x09))
            writeShortLE(out, delayCs)
            out.write(0)
            out.write(0)
            out.write(0x2C)
            writeShortLE(out, 0); writeShortLE(out, 0)
            writeShortLE(out, width); writeShortLE(out, height)
            out.write(0)
            out.write(8)
            lzwEncode(indices, 8, out)
            out.write(0)
        }
        out.write(0x3B)
        return out.toByteArray()
    }

    // ------------------------------------------------------------------
    // Median-Cut 255-Color Quantizer (index 0 reserved for transparent)
    // ------------------------------------------------------------------
    private class ColorBox(val items: IntArray, val counts: IntArray, val start: Int, val end: Int) {
        var rMin = 255; var rMax = 0
        var gMin = 255; var gMax = 0
        var bMin = 255; var bMax = 0
        var totalCount = 0L

        init {
            for (i in start until end) {
                val c = items[i]
                val r = (c ushr 16) and 0xFF
                val g = (c ushr 8) and 0xFF
                val b = c and 0xFF
                if (r < rMin) rMin = r; if (r > rMax) rMax = r
                if (g < gMin) gMin = g; if (g > gMax) gMax = g
                if (b < bMin) bMin = b; if (b > bMax) bMax = b
                totalCount += counts[i]
            }
        }

        fun longestRange(): Int = maxOf(rMax - rMin, maxOf(gMax - gMin, bMax - bMin))
        fun canSplit(): Boolean = (end - start) > 1 && longestRange() > 0

        fun averageRgb(): Triple<Int, Int, Int> {
            var rSum = 0L; var gSum = 0L; var bSum = 0L; var cnt = 0L
            for (i in start until end) {
                val c = items[i]
                val w = counts[i].toLong()
                rSum += ((c ushr 16) and 0xFF) * w
                gSum += ((c ushr 8) and 0xFF) * w
                bSum += (c and 0xFF) * w
                cnt += w
            }
            if (cnt <= 0L) return Triple(0, 0, 0)
            return Triple((rSum / cnt).toInt(), (gSum / cnt).toInt(), (bSum / cnt).toInt())
        }
    }

    private fun buildMedianCutPalette(allFrames: List<IntArray>, alphaThreshold: Int): ByteArray {
        // 5-5-5 RGB histogram (32768 buckets) — blazingly fast & accurate
        val hist = IntArray(32768)
        val stride = maxOf(1, (allFrames.size * allFrames[0].size) / 260_000)
        var step = 0
        for (px in allFrames) {
            var i = step % stride
            while (i < px.size) {
                val argb = px[i]
                val a = (argb ushr 24) and 0xFF
                if (a >= alphaThreshold) {
                    val r5 = (argb ushr 19) and 0x1F
                    val g5 = (argb ushr 11) and 0x1F
                    val b5 = (argb ushr 3) and 0x1F
                    hist[(r5 shl 10) or (g5 shl 5) or b5]++
                }
                i += stride
            }
            step++
        }

        var unique = 0
        for (v in hist) if (v > 0) unique++
        val pal = ByteArray(256 * 3)
        // Index 0 = magenta-free dark placeholder for transparent
        pal[0] = 0; pal[1] = 0; pal[2] = 0

        if (unique == 0) return pal

        val colors = IntArray(unique)
        val counts = IntArray(unique)
        var k = 0
        for (idx in hist.indices) {
            val cnt = hist[idx]
            if (cnt > 0) {
                val r = ((idx ushr 10) and 0x1F) * 255 / 31
                val g = ((idx ushr 5) and 0x1F) * 255 / 31
                val b = (idx and 0x1F) * 255 / 31
                colors[k] = (r shl 16) or (g shl 8) or b
                counts[k] = cnt
                k++
            }
        }

        if (unique <= 255) {
            for (i in 0 until unique) {
                val c = colors[i]
                pal[(i + 1) * 3] = ((c ushr 16) and 0xFF).toByte()
                pal[(i + 1) * 3 + 1] = ((c ushr 8) and 0xFF).toByte()
                pal[(i + 1) * 3 + 2] = (c and 0xFF).toByte()
            }
            return pal
        }

        val boxes = ArrayList<ColorBox>(256)
        boxes.add(ColorBox(colors, counts, 0, unique))
        while (boxes.size < 255) {
            var bestIdx = -1
            var bestScore = -1L
            for (i in boxes.indices) {
                val bx = boxes[i]
                if (!bx.canSplit()) continue
                val score = bx.longestRange().toLong() * bx.totalCount
                if (score > bestScore) {
                    bestScore = score
                    bestIdx = i
                }
            }
            if (bestIdx < 0) break
            val bx = boxes.removeAt(bestIdx)
            val rR = bx.rMax - bx.rMin
            val gR = bx.gMax - bx.gMin
            val bR = bx.bMax - bx.bMin
            val shift = when {
                rR >= gR && rR >= bR -> 16
                gR >= bR -> 8
                else -> 0
            }
            // Sort slice [start, end) along dominant channel
            val sliceIndices = (bx.start until bx.end).sortedBy { (colors[it] ushr shift) and 0xFF }
            val tmpC = IntArray(sliceIndices.size)
            val tmpN = IntArray(sliceIndices.size)
            for (j in sliceIndices.indices) {
                tmpC[j] = colors[sliceIndices[j]]
                tmpN[j] = counts[sliceIndices[j]]
            }
            System.arraycopy(tmpC, 0, colors, bx.start, tmpC.size)
            System.arraycopy(tmpN, 0, counts, bx.start, tmpN.size)

            val half = bx.totalCount / 2L
            var acc = 0L
            var split = bx.start + 1
            for (j in bx.start until bx.end - 1) {
                acc += counts[j]
                if (acc >= half) {
                    split = j + 1
                    break
                }
            }
            boxes.add(ColorBox(colors, counts, bx.start, split))
            boxes.add(ColorBox(colors, counts, split, bx.end))
        }

        for (i in boxes.indices) {
            val (r, g, b) = boxes[i].averageRgb()
            val off = (i + 1) * 3
            pal[off] = r.toByte()
            pal[off + 1] = g.toByte()
            pal[off + 2] = b.toByte()
        }
        return pal
    }

    private fun mapPixelsToPalette(
        px: IntArray,
        palette: ByteArray,
        lut: ByteArray,
        alphaThreshold: Int,
        outIndices: ByteArray,
    ) {
        for (i in px.indices) {
            val argb = px[i]
            val a = (argb ushr 24) and 0xFF
            if (a < alphaThreshold) {
                outIndices[i] = 0
                continue
            }
            val r = (argb ushr 16) and 0xFF
            val g = (argb ushr 8) and 0xFF
            val b = argb and 0xFF
            val key = ((r ushr 3) shl 10) or ((g ushr 3) shl 5) or (b ushr 3)
            var cached = lut[key].toInt() and 0xFF
            if (lut[key].toInt() == -1) {
                var bestIdx = 1
                var bestDist = Int.MAX_VALUE
                for (ci in 1..255) {
                    val pr = palette[ci * 3].toInt() and 0xFF
                    val pg = palette[ci * 3 + 1].toInt() and 0xFF
                    val pb = palette[ci * 3 + 2].toInt() and 0xFF
                    val dr = r - pr
                    val dg = g - pg
                    val db = b - pb
                    val d = dr * dr * 2 + dg * dg * 4 + db * db
                    if (d < bestDist) {
                        bestDist = d
                        bestIdx = ci
                        if (d == 0) break
                    }
                }
                lut[key] = bestIdx.toByte()
                cached = bestIdx
            }
            outIndices[i] = cached.toByte()
        }
    }

    // ------------------------------------------------------------------
    // Standard GIF Variable-Length LZW Encoder (8-bit -> 12-bit)
    // ------------------------------------------------------------------
    private fun lzwEncode(indices: ByteArray, minCodeSize: Int, out: OutputStream) {
        val clearCode = 1 shl minCodeSize
        val eoiCode = clearCode + 1
        var codeSize = minCodeSize + 1
        var nextCode = eoiCode + 1
        val maxCode = 4096

        // Hash table for fast (prefix << 8 | suffix) -> code lookup (size 5003 prime)
        val tableSize = 5003
        val keys = IntArray(tableSize) { -1 }
        val vals = IntArray(tableSize)

        val subBlock = ByteArray(256)
        var subLen = 0
        var bitBuf = 0
        var bitCnt = 0

        fun flushSubBlock() {
            if (subLen > 0) {
                out.write(subLen)
                out.write(subBlock, 0, subLen)
                subLen = 0
            }
        }

        fun emitCode(code: Int) {
            bitBuf = bitBuf or (code shl bitCnt)
            bitCnt += codeSize
            while (bitCnt >= 8) {
                subBlock[subLen++] = (bitBuf and 0xFF).toByte()
                bitBuf = bitBuf ushr 8
                bitCnt -= 8
                if (subLen == 255) flushSubBlock()
            }
        }

        fun resetTable() {
            keys.fill(-1)
            nextCode = eoiCode + 1
            codeSize = minCodeSize + 1
        }

        emitCode(clearCode)
        if (indices.isEmpty()) {
            emitCode(eoiCode)
            if (bitCnt > 0) {
                subBlock[subLen++] = (bitBuf and 0xFF).toByte()
            }
            flushSubBlock()
            return
        }

        var prefix = indices[0].toInt() and 0xFF
        for (i in 1 until indices.size) {
            val k = indices[i].toInt() and 0xFF
            val fcode = (prefix shl 8) or k
            var slot = ((k shl 4) xor prefix) % tableSize
            if (slot < 0) slot += tableSize
            var found = false
            while (keys[slot] != -1) {
                if (keys[slot] == fcode) {
                    prefix = vals[slot]
                    found = true
                    break
                }
                slot -= if (slot == 0) -(tableSize - 1) else 1
            }
            if (!found) {
                emitCode(prefix)
                if (nextCode < maxCode) {
                    keys[slot] = fcode
                    vals[slot] = nextCode++
                    if (nextCode > (1 shl codeSize) && codeSize < 12) {
                        codeSize++
                    }
                } else {
                    emitCode(clearCode)
                    resetTable()
                }
                prefix = k
            }
        }
        emitCode(prefix)
        emitCode(eoiCode)
        if (bitCnt > 0) {
            subBlock[subLen++] = (bitBuf and 0xFF).toByte()
        }
        flushSubBlock()
    }

    private fun writeShortLE(out: OutputStream, v: Int) {
        out.write(v and 0xFF)
        out.write((v ushr 8) and 0xFF)
    }

    // ------------------------------------------------------------------
    // Save to Android Gallery (Pictures/SeerSkinStudio/) + Share Intent
    // ------------------------------------------------------------------
    fun saveStickerToGallery(
        context: Context,
        bytes: ByteArray,
        prefix: String,
        isGif: Boolean,
        frameCount: Int,
    ): SavedStickerResult {
        val ext = if (isGif) "gif" else "png"
        val mime = if (isGif) "image/gif" else "image/png"
        val ts = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.CHINA).format(Date())
        val safePref = prefix.replace(Regex("[^A-Za-z0-9_\\-\u4E00-\u9FA5]+"), "_").take(24).ifBlank { "sticker" }
        val fileName = "${safePref}_$ts.$ext"

        // Always keep a shareable copy in app cache for FileProvider Intent.ACTION_SEND
        val shareDir = File(context.cacheDir, "shared_stickers").apply { mkdirs() }
        val shareFile = File(shareDir, fileName).apply { writeBytes(bytes) }

        val galleryPath: String = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val cv = ContentValues().apply {
                put(MediaStore.Images.Media.DISPLAY_NAME, fileName)
                put(MediaStore.Images.Media.MIME_TYPE, mime)
                put(MediaStore.Images.Media.RELATIVE_PATH, "${Environment.DIRECTORY_PICTURES}/SeerSkinStudio")
                put(MediaStore.Images.Media.IS_PENDING, 1)
            }
            val resolver = context.contentResolver
            val uri: Uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, cv)
                ?: throw IllegalStateException("无法写入系统相册 MediaStore")
            resolver.openOutputStream(uri)?.use { it.write(bytes) }
                ?: throw IllegalStateException("无法打开相册输出流")
            cv.clear()
            cv.put(MediaStore.Images.Media.IS_PENDING, 0)
            resolver.update(uri, cv, null, null)
            "相册 / Pictures/SeerSkinStudio/$fileName"
        } else {
            @Suppress("DEPRECATION")
            val picDir = File(
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES),
                "SeerSkinStudio",
            ).apply { mkdirs() }
            val outFile = File(picDir, fileName).apply { writeBytes(bytes) }
            MediaScannerConnection.scanFile(context, arrayOf(outFile.absolutePath), arrayOf(mime), null)
            outFile.absolutePath
        }

        return SavedStickerResult(
            displayName = fileName,
            galleryPath = galleryPath,
            shareFile = shareFile,
            sizeBytes = bytes.size,
            frameCount = frameCount,
            mimeType = mime,
        )
    }

    fun buildShareIntent(context: Context, result: SavedStickerResult): Intent {
        val uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.fileprovider",
            result.shareFile,
        )
        return Intent(Intent.ACTION_SEND).apply {
            type = result.mimeType
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
    }
}
