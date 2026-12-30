package com.minakami.seerskin.core

import android.graphics.Bitmap
import java.nio.ByteBuffer

/**
 * JNI bridge to native LZ4 and ARM astc-encoder (libseerskin_native.so).
 */
object NativeCodec {
    init {
        System.loadLibrary("seerskin_native")
    }

    @JvmStatic
    external fun lz4Decompress(src: ByteArray, uncompressedSize: Int): ByteArray

    @JvmStatic
    external fun lz4Compress(src: ByteArray): ByteArray

    @JvmStatic
    external fun astcDecode(
        astcBytes: ByteArray,
        width: Int,
        height: Int,
        blockW: Int,
        blockH: Int,
        flipVertical: Boolean,
    ): ByteArray

    @JvmStatic
    external fun astcDecodeDownsampled(
        astcBytes: ByteArray,
        width: Int,
        height: Int,
        blockW: Int,
        blockH: Int,
        flipVertical: Boolean,
        downsampleFactor: Int,
    ): ByteArray

    @JvmStatic
    external fun astcEncode(
        rgbaBytes: ByteArray,
        width: Int,
        height: Int,
        blockW: Int,
        blockH: Int,
        quality: Float,
        flipVertical: Boolean,
    ): ByteArray

    /**
     * Zero-Java-heap-spike ASTC encoder: locks native Android Bitmap pixels directly in C++
     * (via AndroidBitmap_lockPixels), avoiding a 256 MB Java ByteArray allocation for 8K atlases!
     */
    @JvmStatic
    external fun astcEncodeBitmap(
        bitmap: Bitmap,
        blockW: Int,
        blockH: Int,
        quality: Float,
        flipVertical: Boolean,
        unpremultiplyAlpha: Boolean,
    ): ByteArray

    /**
     * Map Unity TextureFormat ID to ASTC (blockW, blockH), or null if non-ASTC.
     * Unity 2022 TextureFormat enum:
     *   48 = ASTC_4x4, 49 = ASTC_5x5, 50 = ASTC_6x6, 51 = ASTC_8x8, 52 = ASTC_10x10, 53 = ASTC_12x12
     *   54..59 = ASTC_RGBA_* legacy aliases (same block sizes)
     */
    fun astcBlockSize(unityTexFormat: Int): Pair<Int, Int>? = when (unityTexFormat) {
        48, 54 -> 4 to 4
        49, 55 -> 5 to 5
        50, 56 -> 6 to 6
        51, 57 -> 8 to 8
        52, 58 -> 10 to 10
        53, 59 -> 12 to 12
        else -> null
    }

    fun decodeTextureToRgba(
        rawBytes: ByteArray,
        width: Int,
        height: Int,
        unityTexFormat: Int,
    ): ByteArray {
        val astc = astcBlockSize(unityTexFormat)
        return when {
            astc != null -> astcDecode(rawBytes, width, height, astc.first, astc.second, true)
            unityTexFormat == 4 -> flipVerticalRgba(rawBytes, width, height)
            unityTexFormat == 3 -> {
                val out = ByteArray(width * height * 4)
                val rowSrc = width * 3
                val rowDst = width * 4
                for (y in 0 until height) {
                    val sy = (height - 1 - y) * rowSrc
                    val dy = y * rowDst
                    for (x in 0 until width) {
                        out[dy + x * 4] = rawBytes[sy + x * 3]
                        out[dy + x * 4 + 1] = rawBytes[sy + x * 3 + 1]
                        out[dy + x * 4 + 2] = rawBytes[sy + x * 3 + 2]
                        out[dy + x * 4 + 3] = 0xFF.toByte()
                    }
                }
                out
            }
            else -> throw IllegalArgumentException("暂不支持的 Unity 纹理格式 ID=$unityTexFormat")
        }
    }

    /**
     * Scale any Bitmap safely even when `isPremultiplied == false`, avoiding Android Canvas'
     * `trying to use a non-premultiplied bitmap` IllegalArgumentException.
     */
    fun scaleBitmapSafe(src: Bitmap, dstW: Int, dstH: Int): Bitmap {
        if (src.width == dstW && src.height == dstH) return src
        if (src.isPremultiplied) return Bitmap.createScaledBitmap(src, dstW, dstH, true)

        val argb = if (src.config != Bitmap.Config.ARGB_8888) {
            src.copy(Bitmap.Config.ARGB_8888, false)
        } else {
            src
        }
        val inRgba = ByteArray(argb.width * argb.height * 4)
        argb.copyPixelsToBuffer(ByteBuffer.wrap(inRgba))
        val w = argb.width
        val h = argb.height
        if (argb !== src) argb.recycle()

        UnityFsBundle.premultiplyRgbaInPlace(inRgba)
        val preBmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        preBmp.copyPixelsFromBuffer(ByteBuffer.wrap(inRgba))
        val scaledPre = Bitmap.createScaledBitmap(preBmp, dstW, dstH, true)
        if (scaledPre !== preBmp) preBmp.recycle()

        val outRgba = ByteArray(dstW * dstH * 4)
        scaledPre.copyPixelsToBuffer(ByteBuffer.wrap(outRgba))
        scaledPre.recycle()

        UnityFsBundle.unpremultiplyRgbaInPlace(outRgba)
        val out = Bitmap.createBitmap(dstW, dstH, Bitmap.Config.ARGB_8888)
        out.isPremultiplied = false
        out.copyPixelsFromBuffer(ByteBuffer.wrap(outRgba))
        return out
    }

    fun decodeTextureToBitmap(
        rawBytes: ByteArray,
        width: Int,
        height: Int,
        unityTexFormat: Int,
        premultiplyAlpha: Boolean = false,
        maxDim: Int = 0,
    ): Bitmap {
        var factor = 1
        if (maxDim > 0 && maxOf(width, height) > maxDim) {
            while (factor < 8 && maxOf(width / factor, height / factor) > maxDim) {
                val next = factor * 2
                if (width >= next && height >= next && (width % next) == 0 && (height % next) == 0) {
                    factor = next
                } else {
                    break
                }
            }
        }
        val astc = astcBlockSize(unityTexFormat)
        var outW = width
        var outH = height
        val rgba: ByteArray = if (astc != null && factor > 1) {
            outW = width / factor
            outH = height / factor
            astcDecodeDownsampled(rawBytes, width, height, astc.first, astc.second, true, factor)
        } else {
            decodeTextureToRgba(rawBytes, width, height, unityTexFormat)
        }
        if (premultiplyAlpha) {
            UnityFsBundle.premultiplyRgbaInPlace(rgba)
        }
        val bmp = Bitmap.createBitmap(outW, outH, Bitmap.Config.ARGB_8888)
        if (!premultiplyAlpha) {
            bmp.isPremultiplied = false
        }
        bmp.copyPixelsFromBuffer(ByteBuffer.wrap(rgba))
        if (astc == null && maxDim > 0 && maxOf(outW, outH) > maxDim) {
            val scale = maxDim.toFloat() / maxOf(outW, outH).toFloat()
            val nw = maxOf(1, (outW * scale).toInt())
            val nh = maxOf(1, (outH * scale).toInt())
            val scaled = scaleBitmapSafe(bmp, nw, nh)
            if (scaled !== bmp) bmp.recycle()
            return scaled
        }
        return bmp
    }

    fun encodeRgbaToTexture(
        rgba: ByteArray,
        targetWidth: Int,
        targetHeight: Int,
        unityTexFormat: Int,
        astcQuality: Float = 10.0f,
    ): ByteArray {
        val astc = astcBlockSize(unityTexFormat)
        return when {
            astc != null -> astcEncode(rgba, targetWidth, targetHeight, astc.first, astc.second, astcQuality, true)
            unityTexFormat == 4 -> flipVerticalRgba(rgba, targetWidth, targetHeight)
            else -> throw IllegalArgumentException("暂不支持回编的 Unity 纹理格式 ID=$unityTexFormat")
        }
    }

    fun encodeBitmapToTexture(
        bitmap: Bitmap,
        targetWidth: Int,
        targetHeight: Int,
        unityTexFormat: Int,
        astcQuality: Float = 10.0f, // ASTCENC_PRE_FAST = 10.0f (crisp & ~1s for 4K)
    ): ByteArray {
        val scaled = scaleBitmapSafe(bitmap, targetWidth, targetHeight)
        val argb = if (scaled.config != Bitmap.Config.ARGB_8888) {
            scaled.copy(Bitmap.Config.ARGB_8888, false)
        } else {
            scaled
        }
        val rgba = ByteArray(targetWidth * targetHeight * 4)
        argb.copyPixelsToBuffer(ByteBuffer.wrap(rgba))
        val wasPremul = argb.isPremultiplied
        if (argb !== scaled) argb.recycle()
        if (scaled !== bitmap) scaled.recycle()
        if (wasPremul) {
            UnityFsBundle.unpremultiplyRgbaInPlace(rgba)
        }
        return encodeRgbaToTexture(rgba, targetWidth, targetHeight, unityTexFormat, astcQuality)
    }

    private fun flipVerticalRgba(src: ByteArray, width: Int, height: Int): ByteArray {
        val row = width * 4
        val out = ByteArray(width * height * 4)
        for (y in 0 until height) {
            System.arraycopy(src, (height - 1 - y) * row, out, y * row, row)
        }
        return out
    }
}
