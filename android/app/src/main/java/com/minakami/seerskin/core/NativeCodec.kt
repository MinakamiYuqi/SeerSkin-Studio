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

    fun decodeTextureToBitmap(
        rawBytes: ByteArray,
        width: Int,
        height: Int,
        unityTexFormat: Int,
    ): Bitmap {
        val rgba: ByteArray = when {
            astcBlockSize(unityTexFormat) != null -> {
                val (bw, bh) = astcBlockSize(unityTexFormat)!!
                astcDecode(rawBytes, width, height, bw, bh, true)
            }
            unityTexFormat == 4 -> { // RGBA32
                flipVerticalRgba(rawBytes, width, height)
            }
            unityTexFormat == 3 -> { // RGB24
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
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        bmp.copyPixelsFromBuffer(ByteBuffer.wrap(rgba))
        return bmp
    }

    fun encodeBitmapToTexture(
        bitmap: Bitmap,
        targetWidth: Int,
        targetHeight: Int,
        unityTexFormat: Int,
        astcQuality: Float = 10.0f, // ASTCENC_PRE_FAST = 10.0f (crisp & ~1s for 4K)
    ): ByteArray {
        val scaled = if (bitmap.width != targetWidth || bitmap.height != targetHeight) {
            Bitmap.createScaledBitmap(bitmap, targetWidth, targetHeight, true)
        } else {
            bitmap
        }
        val argb = if (scaled.config != Bitmap.Config.ARGB_8888) {
            scaled.copy(Bitmap.Config.ARGB_8888, false)
        } else {
            scaled
        }
        val rgba = ByteArray(targetWidth * targetHeight * 4)
        argb.copyPixelsToBuffer(ByteBuffer.wrap(rgba))
        if (argb !== scaled) argb.recycle()
        if (scaled !== bitmap) scaled.recycle()

        val astc = astcBlockSize(unityTexFormat)
        return when {
            astc != null -> astcEncode(rgba, targetWidth, targetHeight, astc.first, astc.second, astcQuality, true)
            unityTexFormat == 4 -> flipVerticalRgba(rgba, targetWidth, targetHeight)
            else -> throw IllegalArgumentException("暂不支持回编的 Unity 纹理格式 ID=$unityTexFormat")
        }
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
