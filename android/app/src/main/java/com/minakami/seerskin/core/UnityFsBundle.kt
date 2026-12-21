package com.minakami.seerskin.core

import android.graphics.Bitmap
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Self-contained UnityFS (v8, LZ4 chunked blocks, Unity 2022.3.51f1c1) +
 * SerializedFile (v22, little-endian) reader & writer.
 *
 * Verified byte-for-byte against live Android NewSeer PetAnimPackage, DefaultPackage & ConfigPackage bundles.
 */
object UnityFsBundle {

    /**
     * Pluggable LZ4 codecs (production defaults to native C++ JNI; JVM unit tests can swap in pure Kotlin).
     */
    var lz4DecompressFn: (ByteArray, Int) -> ByteArray = { src, uncompSize ->
        NativeCodec.lz4Decompress(src, uncompSize)
    }
    var lz4CompressFn: (ByteArray) -> ByteArray = { src ->
        NativeCodec.lz4Compress(src)
    }

    private const val BLOCK_SIZE = 128 * 1024 // 128 KiB standard Unity LZ4 chunk size
    private const val CLASS_TEXTURE2D = 28
    private const val CLASS_TEXT_ASSET = 49
    private const val CLASS_ASSET_BUNDLE = 142

    data class DirNode(
        var name: String,
        val flags: Int,
        var data: ByteArray,
    )

    class Bundle(
        val formatVersion: Int,
        val versionPlayer: String,
        val versionEngine: String,
        val nodes: MutableList<DirNode>,
    ) {
        fun mainSerializedNode(): DirNode =
            nodes.firstOrNull { !it.name.endsWith(".resS") && !it.name.endsWith(".resource") }
                ?: throw IllegalStateException("UnityFS 包中未找到主 SerializedFile")

        fun findNodeBySuffix(suffix: String): DirNode? =
            nodes.firstOrNull { it.name.endsWith(suffix) }
    }

    data class SfObject(
        val index: Int,
        val pathId: Long,
        val classId: Int,
        val typeId: Int,
        val byteStart: Long,
        val byteSize: Int,
        val entryOffInSf: Int, // offset of this object's 24-byte entry inside SF
    )

    class ParsedSerializedFile(
        val raw: ByteArray,
        val dataOffset: Long,
        val objects: List<SfObject>,
    ) {
        fun objectBytes(obj: SfObject): ByteArray {
            val start = (dataOffset + obj.byteStart).toInt()
            return raw.copyOfRange(start, start + obj.byteSize)
        }
    }

    data class Texture2DInfo(
        val obj: SfObject,
        val name: String,
        val width: Int,
        val height: Int,
        val completeImageSize: Int,
        val textureFormat: Int,
        val mipCount: Int,
        val streamOffset: Long,
        val streamSize: Int,
        val streamPath: String,
        val fieldBaseOff: Int,   // offset of m_ForcedFallbackFormat inside object bytes
        val streamBaseOff: Int,  // offset of m_StreamData.offset inside object bytes
    )

    // ------------------------------------------------------------------
    // 1. UnityFS Unpack & Repack
    // ------------------------------------------------------------------
    fun unpack(raw: ByteArray): Bundle {
        var pos = 0
        fun readCStr(): String {
            var end = pos
            while (end < raw.size && raw[end] != 0.toByte()) end++
            val s = String(raw, pos, end - pos, Charsets.UTF_8)
            pos = end + 1
            return s
        }

        val sig = readCStr()
        require(sig == "UnityFS") { "不支持的 AssetBundle 头部: $sig" }
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.BIG_ENDIAN)
        val formatVer = bb.getInt(pos); pos += 4
        val playerVer = readCStr()
        val engineVer = readCStr()
        val fileSize = bb.getLong(pos); pos += 8
        val compBiSize = bb.getInt(pos); pos += 4
        val uncompBiSize = bb.getInt(pos); pos += 4
        val flags = bb.getInt(pos); pos += 4

        val compType = flags and 0x3F
        val blocksAtEnd = (flags and 0x80) != 0
        val padAfterHeader = (flags and 0x200) != 0

        if (formatVer >= 7) {
            pos = (pos + 15) and 15.inv()
        }

        val biStart = if (blocksAtEnd) (fileSize.toInt() - compBiSize) else pos
        val compBi = raw.copyOfRange(biStart, biStart + compBiSize)
        val uncompBi = decompressChunk(compBi, uncompBiSize, compType)

        if (!blocksAtEnd) {
            pos = biStart + compBiSize
            if (padAfterHeader) {
                pos = (pos + 15) and 15.inv()
            }
        }

        // Parse blocksInfo (big-endian)
        val bi = ByteBuffer.wrap(uncompBi).order(ByteOrder.BIG_ENDIAN)
        var bp = 16 // skip 16B uncompressedDataHash
        val blockCount = bi.getInt(bp); bp += 4
        data class BlockInfo(val uncompSize: Int, val compSize: Int, val flags: Int)
        val blocks = ArrayList<BlockInfo>(blockCount)
        var totalUncomp = 0L
        repeat(blockCount) {
            val u = bi.getInt(bp); bp += 4
            val c = bi.getInt(bp); bp += 4
            val f = bi.getShort(bp).toInt() and 0xFFFF; bp += 2
            blocks.add(BlockInfo(u, c, f))
            totalUncomp += u
        }

        val nodeCount = bi.getInt(bp); bp += 4
        data class RawNode(val offset: Long, val size: Long, val flags: Int, val name: String)
        val rawNodes = ArrayList<RawNode>(nodeCount)
        repeat(nodeCount) {
            val off = bi.getLong(bp); bp += 8
            val sz = bi.getLong(bp); bp += 8
            val fl = bi.getInt(bp); bp += 4
            var end = bp
            while (end < uncompBi.size && uncompBi[end] != 0.toByte()) end++
            val nm = String(uncompBi, bp, end - bp, Charsets.UTF_8)
            bp = end + 1
            rawNodes.add(RawNode(off, sz, fl, nm))
        }

        // Decompress all blocks into contiguous stream
        val stream = ByteArray(totalUncomp.toInt())
        var srcOff = pos
        var dstOff = 0
        for (blk in blocks) {
            val bCompType = blk.flags and 0x3F
            val chunk = raw.copyOfRange(srcOff, srcOff + blk.compSize)
            val dec = decompressChunk(chunk, blk.uncompSize, bCompType)
            System.arraycopy(dec, 0, stream, dstOff, dec.size)
            srcOff += blk.compSize
            dstOff += dec.size
        }

        val dirNodes = rawNodes.map { rn ->
            DirNode(
                name = rn.name,
                flags = rn.flags,
                data = stream.copyOfRange(rn.offset.toInt(), (rn.offset + rn.size).toInt()),
            )
        }.toMutableList()

        return Bundle(formatVer, playerVer, engineVer, dirNodes)
    }

    fun pack(bundle: Bundle): ByteArray {
        // Concatenate node streams
        var totalSize = 0L
        val offsets = LongArray(bundle.nodes.size)
        for (i in bundle.nodes.indices) {
            offsets[i] = totalSize
            totalSize += bundle.nodes[i].data.size
        }
        val combined = ByteArray(totalSize.toInt())
        for (i in bundle.nodes.indices) {
            val d = bundle.nodes[i].data
            System.arraycopy(d, 0, combined, offsets[i].toInt(), d.size)
        }

        // Split into 128 KiB blocks & LZ4-compress each block
        val compBlocks = ArrayList<ByteArray>()
        val blockMeta = ArrayList<Triple<Int, Int, Int>>() // (uncomp, comp, flags)
        var off = 0
        while (off < combined.size) {
            val len = minOf(BLOCK_SIZE, combined.size - off)
            val slice = combined.copyOfRange(off, off + len)
            val comp = lz4CompressFn(slice)
            if (comp.size < slice.size) {
                compBlocks.add(comp)
                blockMeta.add(Triple(len, comp.size, 0x0003)) // LZ4HC/LZ4 seekable block (NO 0x40 streamed bit!)
            } else {
                compBlocks.add(slice)
                blockMeta.add(Triple(len, slice.size, 0x0000)) // uncompressed seekable block
            }
            off += len
        }

        // Build blocksInfo buffer (big-endian)
        val biOut = ByteArrayOutputStream()
        biOut.write(ByteArray(16)) // 16-byte hash (zeros, Unity accepts)
        writeIntBE(biOut, blockMeta.size)
        for ((u, c, f) in blockMeta) {
            writeIntBE(biOut, u)
            writeIntBE(biOut, c)
            writeShortBE(biOut, f)
        }
        writeIntBE(biOut, bundle.nodes.size)
        for (i in bundle.nodes.indices) {
            val n = bundle.nodes[i]
            writeLongBE(biOut, offsets[i])
            writeLongBE(biOut, n.data.size.toLong())
            writeIntBE(biOut, n.flags)
            biOut.write(n.name.toByteArray(Charsets.UTF_8))
            biOut.write(0)
        }
        val uncompBi = biOut.toByteArray()
        val compBi = lz4CompressFn(uncompBi)

        // Assemble header + padding + blocksInfo + padding + data blocks
        // Header flags = 0x243: LZ4(3) | hasDirectory(0x40) | padAfterBlocksInfo(0x200)
        val hdrPrefix = ByteArrayOutputStream()
        hdrPrefix.write("UnityFS\u0000".toByteArray(Charsets.US_ASCII))
        writeIntBE(hdrPrefix, maxOf(7, bundle.formatVersion))
        hdrPrefix.write((bundle.versionPlayer + "\u0000").toByteArray(Charsets.UTF_8))
        hdrPrefix.write((bundle.versionEngine + "\u0000").toByteArray(Charsets.UTF_8))
        val prefixBytes = hdrPrefix.toByteArray()

        val hdrEnd = prefixBytes.size + 20 // 8B size + 4B compBi + 4B uncompBi + 4B flags
        val pad1 = ((hdrEnd + 15) and 15.inv()) - hdrEnd
        val afterBi = hdrEnd + pad1 + compBi.size
        val pad2 = ((afterBi + 15) and 15.inv()) - afterBi
        val dataBytesTotal = compBlocks.sumOf { it.size }
        val finalSize = (afterBi + pad2 + dataBytesTotal).toLong()

        val out = ByteArrayOutputStream(finalSize.toInt())
        out.write(prefixBytes)
        writeLongBE(out, finalSize)
        writeIntBE(out, compBi.size)
        writeIntBE(out, uncompBi.size)
        writeIntBE(out, 0x243)
        if (pad1 > 0) out.write(ByteArray(pad1))
        out.write(compBi)
        if (pad2 > 0) out.write(ByteArray(pad2))
        for (cb in compBlocks) out.write(cb)
        return out.toByteArray()
    }

    private fun decompressChunk(src: ByteArray, uncompSize: Int, compType: Int): ByteArray =
        when (compType) {
            0 -> src
            2, 3 -> lz4DecompressFn(src, uncompSize)
            else -> throw UnsupportedOperationException("不支持的 UnityFS 压缩类型: $compType")
        }

    // ------------------------------------------------------------------
    // 2. SerializedFile v22 Parser & Object Rebuilder
    // ------------------------------------------------------------------
    fun parseSerializedFile(raw: ByteArray): ParsedSerializedFile {
        val hdrBe = ByteBuffer.wrap(raw).order(ByteOrder.BIG_ENDIAN)
        val ver = hdrBe.getInt(8)
        require(ver == 22) { "仅支持 Unity 2022 SerializedFile v22，实际版本=$ver" }
        val endian = raw[16].toInt() and 0xFF
        require(endian == 0) { "不支持大端 SerializedFile" }
        val dataOffset = hdrBe.getLong(32)

        val le = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        var pos = 48
        while (raw[pos] != 0.toByte()) pos++
        pos++ // skip NUL of unityVersion
        pos += 4 // targetPlatform
        val enableTypeTree = (raw[pos++].toInt() and 0xFF) != 0
        val typeCount = le.getInt(pos); pos += 4

        val typeClassIds = IntArray(typeCount)
        for (ti in 0 until typeCount) {
            val classId = le.getInt(pos); pos += 4
            pos += 1 // isStripped
            pos += 2 // scriptTypeIndex
            if (classId == 114) pos += 16 // scriptId
            pos += 16 // oldTypeHash
            if (enableTypeTree) {
                val nodeCount = le.getInt(pos); pos += 4
                val strBufSize = le.getInt(pos); pos += 4
                pos += nodeCount * 32 + strBufSize
                val depCount = le.getInt(pos); pos += 4
                pos += depCount * 4
            }
            typeClassIds[ti] = classId
        }

        val objCount = le.getInt(pos); pos += 4
        val objects = ArrayList<SfObject>(objCount)
        for (oi in 0 until objCount) {
            pos = (pos + 3) and 3.inv()
            val entryOff = pos
            val pathId = le.getLong(pos); pos += 8
            val byteStart = le.getLong(pos); pos += 8
            val byteSize = le.getInt(pos); pos += 4
            val typeId = le.getInt(pos); pos += 4
            objects.add(
                SfObject(
                    index = oi,
                    pathId = pathId,
                    classId = typeClassIds[typeId],
                    typeId = typeId,
                    byteStart = byteStart,
                    byteSize = byteSize,
                    entryOffInSf = entryOff,
                )
            )
        }
        return ParsedSerializedFile(raw, dataOffset, objects)
    }

    /**
     * Replace one or more objects inside a SerializedFile v22, properly recalculating
     * 8-byte aligned data offsets, object table entries, and header fileSize.
     */
    fun rebuildSerializedFile(
        sf: ParsedSerializedFile,
        replacements: Map<Long, ByteArray>,
    ): ByteArray {
        val headerAndMeta = sf.raw.copyOfRange(0, sf.dataOffset.toInt())
        val dataOut = ByteArrayOutputStream()
        val newStarts = LongArray(sf.objects.size)
        val newSizes = IntArray(sf.objects.size)

        for (i in sf.objects.indices) {
            val obj = sf.objects[i]
            // 8-byte align every object in data section
            val cur = dataOut.size()
            val pad = ((cur + 7) and 7.inv()) - cur
            if (pad > 0) dataOut.write(ByteArray(pad))

            newStarts[i] = dataOut.size().toLong()
            val payload = replacements[obj.pathId] ?: sf.objectBytes(obj)
            newSizes[i] = payload.size
            dataOut.write(payload)
        }

        val dataBytes = dataOut.toByteArray()
        val totalFileSize = (headerAndMeta.size + dataBytes.size).toLong()

        // Patch object table entries (little-endian) + header fileSize (big-endian)
        val le = ByteBuffer.wrap(headerAndMeta).order(ByteOrder.LITTLE_ENDIAN)
        for (i in sf.objects.indices) {
            val eOff = sf.objects[i].entryOffInSf
            le.putLong(eOff + 8, newStarts[i])
            le.putInt(eOff + 16, newSizes[i])
        }
        val be = ByteBuffer.wrap(headerAndMeta).order(ByteOrder.BIG_ENDIAN)
        be.putLong(24, totalFileSize)

        val out = ByteArray(totalFileSize.toInt())
        System.arraycopy(headerAndMeta, 0, out, 0, headerAndMeta.size)
        System.arraycopy(dataBytes, 0, out, headerAndMeta.size, dataBytes.size)
        return out
    }

    // ------------------------------------------------------------------
    // 3. High-Level Object Helpers (TextAsset, Texture2D, AssetBundle)
    // ------------------------------------------------------------------
    fun findTextAsset(sf: ParsedSerializedFile, name: String): Pair<SfObject, ByteArray>? {
        val target = name.lowercase()
        for (obj in sf.objects) {
            if (obj.classId != CLASS_TEXT_ASSET) continue
            val ob = sf.objectBytes(obj)
            val nm = readAlignedString(ob, 0).first
            if (nm.lowercase() == target) return obj to ob
        }
        return null
    }

    fun listTexture2Ds(sf: ParsedSerializedFile): List<Texture2DInfo> {
        val out = ArrayList<Texture2DInfo>()
        for (obj in sf.objects) {
            if (obj.classId != CLASS_TEXTURE2D) continue
            val ob = sf.objectBytes(obj)
            val (name, apos) = readAlignedString(ob, 0)
            val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)
            // After m_Name: fallback(i32) + downscale(u8) + optAlpha(u8) + pad(2B) = +8
            val w = le.getInt(apos + 8)
            val h = le.getInt(apos + 12)
            val compSz = le.getInt(apos + 16)
            val fmt = le.getInt(apos + 24)
            val mipCnt = le.getInt(apos + 28)
            // StreamData is at apos + 96 in Unity 2022.3 Texture2D (offset u64, size u32, path str)
            val sdOff = apos + 96
            val streamOffset = if (sdOff + 16 <= ob.size) le.getLong(sdOff) else 0L
            val streamSize = if (sdOff + 16 <= ob.size) le.getInt(sdOff + 8) else 0
            val streamPath = if (sdOff + 16 <= ob.size) readAlignedString(ob, sdOff + 12).first else ""
            out.add(
                Texture2DInfo(
                    obj = obj,
                    name = name,
                    width = w,
                    height = h,
                    completeImageSize = compSz,
                    textureFormat = fmt,
                    mipCount = mipCnt,
                    streamOffset = streamOffset,
                    streamSize = streamSize,
                    streamPath = streamPath,
                    fieldBaseOff = apos,
                    streamBaseOff = sdOff,
                )
            )
        }
        return out
    }

    /**
     * Convert straight-alpha RGBA bytes to premultiplied alpha in-place so Android Skia Canvas
     * blending never leaks RGB bleed from A=0 ASTC transparent texels.
     */
    fun premultiplyRgbaInPlace(rgba: ByteArray) {
        var i = 0
        val n = rgba.size - 3
        while (i <= n) {
            val a = rgba[i + 3].toInt() and 0xFF
            if (a == 0) {
                rgba[i] = 0
                rgba[i + 1] = 0
                rgba[i + 2] = 0
            } else if (a < 255) {
                val r = rgba[i].toInt() and 0xFF
                val g = rgba[i + 1].toInt() and 0xFF
                val b = rgba[i + 2].toInt() and 0xFF
                rgba[i] = ((r * a + 127) / 255).toByte()
                rgba[i + 1] = ((g * a + 127) / 255).toByte()
                rgba[i + 2] = ((b * a + 127) / 255).toByte()
            }
            i += 4
        }
    }

    /**
     * Convert premultiplied-alpha RGBA bytes back to straight-alpha RGBA in-place.
     */
    fun unpremultiplyRgbaInPlace(rgba: ByteArray) {
        var i = 0
        val n = rgba.size - 3
        while (i <= n) {
            val a = rgba[i + 3].toInt() and 0xFF
            if (a in 1..254) {
                val half = a ushr 1
                val r = rgba[i].toInt() and 0xFF
                val g = rgba[i + 1].toInt() and 0xFF
                val b = rgba[i + 2].toInt() and 0xFF
                rgba[i] = minOf(255, (r * 255 + half) / a).toByte()
                rgba[i + 1] = minOf(255, (g * 255 + half) / a).toByte()
                rgba[i + 2] = minOf(255, (b * 255 + half) / a).toByte()
            }
            i += 4
        }
    }

    /**
     * Stamp a straight-alpha RGBA patch onto an atlas RGBA buffer with direct pixel overwrite
     * (clearing previous pixels including A=0 regions without touching Android Skia Canvas).
     */
    fun stampRgbaPatchInPlace(
        atlasRgba: ByteArray,
        atlasW: Int,
        atlasH: Int,
        patchRgba: ByteArray,
        patchW: Int,
        patchH: Int,
        dstX: Int,
        dstY: Int,
    ) {
        if (atlasW <= 0 || atlasH <= 0 || patchW <= 0 || patchH <= 0) return
        val xStart = maxOf(0, dstX)
        val xEnd = minOf(atlasW, dstX + patchW)
        val yStart = maxOf(0, dstY)
        val yEnd = minOf(atlasH, dstY + patchH)
        if (xStart >= xEnd || yStart >= yEnd) return

        val copyW = xEnd - xStart
        val rowBytes = copyW * 4
        val srcXOff = xStart - dstX
        val atlasStride = atlasW * 4
        val patchStride = patchW * 4
        for (y in yStart until yEnd) {
            val srcOff = (y - dstY) * patchStride + srcXOff * 4
            val dstOff = y * atlasStride + xStart * 4
            System.arraycopy(patchRgba, srcOff, atlasRgba, dstOff, rowBytes)
        }
    }

    fun decodeTexture2DToRgba(bundle: Bundle, tex: Texture2DInfo): ByteArray {
        val rawTexBytes = readTextureRawBytes(bundle, tex)
        return NativeCodec.decodeTextureToRgba(
            rawBytes = rawTexBytes,
            width = tex.width,
            height = tex.height,
            unityTexFormat = tex.textureFormat,
        )
    }

    fun decodeTexture2D(
        bundle: Bundle,
        tex: Texture2DInfo,
        premultiplyAlpha: Boolean = false,
        maxDim: Int = 0,
    ): Bitmap {
        val rawTexBytes = readTextureRawBytes(bundle, tex)
        return NativeCodec.decodeTextureToBitmap(
            rawBytes = rawTexBytes,
            width = tex.width,
            height = tex.height,
            unityTexFormat = tex.textureFormat,
            premultiplyAlpha = premultiplyAlpha,
            maxDim = maxDim,
        )
    }

    private fun readTextureRawBytes(bundle: Bundle, tex: Texture2DInfo): ByteArray {
        if (tex.streamSize > 0 && tex.streamPath.isNotEmpty()) {
            val resName = tex.streamPath.substringAfterLast('/')
            val resNode = bundle.nodes.firstOrNull { it.name == resName }
                ?: bundle.findNodeBySuffix(".resS")
                ?: throw IllegalStateException("未找到纹理流文件: $resName")
            val start = tex.streamOffset.toInt()
            return resNode.data.copyOfRange(start, start + tex.streamSize)
        }
        // Inline image data fallback (located right before StreamData at fieldBaseOff + 92)
        val sf = parseSerializedFile(bundle.mainSerializedNode().data)
        val ob = sf.objectBytes(tex.obj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)
        val imgDataLen = le.getInt(tex.fieldBaseOff + 92)
        return ob.copyOfRange(tex.fieldBaseOff + 96, tex.fieldBaseOff + 96 + imgDataLen)
    }

    private fun resolveTexture2D(sf: ParsedSerializedFile, texName: String): Texture2DInfo {
        val allTex = listTexture2Ds(sf)
        return allTex.firstOrNull { it.name == texName }
            ?: allTex.firstOrNull { it.name.equals(texName, ignoreCase = true) }
            ?: throw IllegalArgumentException("模型包中未找到 Texture2D: $texName")
    }

    private fun writeEncodedTexture(
        bundle: Bundle,
        sf: ParsedSerializedFile,
        mainNode: DirNode,
        tex: Texture2DInfo,
        encoded: ByteArray,
    ): Texture2DInfo {
        val resName = tex.streamPath.substringAfterLast('/')
        val resNode = bundle.nodes.firstOrNull { it.name == resName }
            ?: bundle.findNodeBySuffix(".resS")
            ?: throw IllegalStateException("未找到 .resS 纹理流文件")

        if (encoded.size == tex.streamSize) {
            // Fast & zero-risk fixed-size in-place overwrite inside .resS!
            System.arraycopy(encoded, 0, resNode.data, tex.streamOffset.toInt(), encoded.size)
        } else {
            // Append to .resS and update Texture2D completeImageSize + StreamData(offset, size)
            val newOff = resNode.data.size.toLong()
            val grown = ByteArray(resNode.data.size + encoded.size)
            System.arraycopy(resNode.data, 0, grown, 0, resNode.data.size)
            System.arraycopy(encoded, 0, grown, resNode.data.size, encoded.size)
            resNode.data = grown

            val ob = sf.objectBytes(tex.obj).copyOf()
            val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)
            le.putInt(tex.fieldBaseOff + 16, encoded.size)
            le.putLong(tex.streamBaseOff, newOff)
            le.putInt(tex.streamBaseOff + 8, encoded.size)
            mainNode.data = rebuildSerializedFile(sf, mapOf(tex.obj.pathId to ob))
        }
        return tex
    }

    fun patchTexture2DFromRgba(
        bundle: Bundle,
        texName: String,
        rgbaBytes: ByteArray,
        astcQuality: Float = 10.0f,
    ): Texture2DInfo {
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val tex = resolveTexture2D(sf, texName)
        val encoded = NativeCodec.encodeRgbaToTexture(
            rgba = rgbaBytes,
            targetWidth = tex.width,
            targetHeight = tex.height,
            unityTexFormat = tex.textureFormat,
            astcQuality = astcQuality,
        )
        return writeEncodedTexture(bundle, sf, mainNode, tex, encoded)
    }

    /**
     * Encode `newBitmap` into the texture's exact native Android ASTC format and write into `.resS`.
     * Because ASTC block formats have strictly fixed byte sizes, in-place replacement keeps the
     * SerializedFile 100% untouched!
     */
    fun patchTexture2D(
        bundle: Bundle,
        texName: String,
        newBitmap: Bitmap,
        astcQuality: Float = 10.0f,
    ): Texture2DInfo {
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val tex = resolveTexture2D(sf, texName)
        val encoded = NativeCodec.encodeBitmapToTexture(
            bitmap = newBitmap,
            targetWidth = tex.width,
            targetHeight = tex.height,
            unityTexFormat = tex.textureFormat,
            astcQuality = astcQuality,
        )
        return writeEncodedTexture(bundle, sf, mainNode, tex, encoded)
    }

    /**
     * Rewrite AssetBundle.m_Container key paths (e.g. "assets/pets/1400727.prefab" -> "assets/pets/4422.prefab")
     * for clean cross-pet swapping.
     */
    fun rewriteAssetBundleContainerPath(
        bundle: Bundle,
        newAssetPathLower: String,
        newBundleName: String? = null,
    ) {
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("模型包中未找到 AssetBundle 主对象")
        val ob = sf.objectBytes(abObj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)

        // Layout of AssetBundle (class 142):
        // 1. m_Name (aligned string)
        val (origName, p1) = readAlignedString(ob, 0)
        // 2. m_PreloadTable: i32 count + count * (i32 fileId + i64 pathId = 12B)
        val preloadCnt = le.getInt(p1)
        val preloadEnd = p1 + 4 + preloadCnt * 12
        // 3. m_Container: i32 count + count * (aligned string key + i32 preloadIdx + i32 preloadSz + i32 fileId + i64 pathId = +20B)
        val contCnt = le.getInt(preloadEnd)
        var pos = preloadEnd + 4

        val out = ByteArrayOutputStream(ob.size + 64)
        writeAlignedString(out, newBundleName ?: origName)
        // Copy m_PreloadTable verbatim
        out.write(ob, p1, preloadEnd - p1)
        // Rewrite m_Container
        writeIntLE(out, contCnt)
        var replaced = false
        for (i in 0 until contCnt) {
            val (key, afterKey) = readAlignedString(ob, pos)
            val newKey = if (i == 0 || key.lowercase().startsWith("assets/pets/")) {
                replaced = true
                newAssetPathLower
            } else {
                key
            }
            writeAlignedString(out, newKey)
            // Copy AssetInfo (20 bytes: preloadIndex, preloadSize, fileID, pathID)
            out.write(ob, afterKey, 20)
            pos = afterKey + 20
        }
        require(replaced) { "未在 AssetBundle.m_Container 中找到可重定向的精灵路径" }
        // Rewrite m_AssetBundleName right after m_MainAsset(20B) + m_RuntimeCompatibility(4B) if present
        if (newBundleName != null && pos + 28 <= ob.size) {
            out.write(ob, pos, 24) // m_MainAsset (20B) + m_RuntimeCompatibility (4B)
            val (_, afterAbName) = readAlignedString(ob, pos + 24)
            writeAlignedString(out, newBundleName)
            if (afterAbName < ob.size) {
                out.write(ob, afterAbName, ob.size - afterAbName)
            }
        } else if (pos < ob.size) {
            out.write(ob, pos, ob.size - pos)
        }

        mainNode.data = rebuildSerializedFile(sf, mapOf(abObj.pathId to out.toByteArray()))

        // Rename internal CAB-<32-hex> archive name so original pet & source skin NEVER collide
        // in Unity's global ArchiveFile table when both are loaded in the same game session!
        renameCabArchive(bundle, salt = "${newBundleName ?: origName}:$newAssetPathLower")
    }

    /**
     * Add AssetBundle.m_Container aliases from `assets/skilltimeline/effects/{srcPid}/...`
     * to `assets/skilltimeline/effects/{targetPid}/...` (idempotent; preserves all original entries & trailer).
     * Returns the number of newly added alias entries.
     */
    fun addSkillTimelineEffectAliases(
        bundle: Bundle,
        srcPid: String,
        targetPid: String,
    ): Int {
        val srcPrefix = "assets/skilltimeline/effects/$srcPid/"
        val dstPrefix = "assets/skilltimeline/effects/$targetPid/"
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE } ?: return 0
        val ob = sf.objectBytes(abObj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)

        // 1. m_Name
        val (origName, p1) = readAlignedString(ob, 0)
        // 2. m_PreloadTable
        val preloadCnt = le.getInt(p1)
        val preloadEnd = p1 + 4 + preloadCnt * 12
        // 3. m_Container
        val contCnt = le.getInt(preloadEnd)
        var pos = preloadEnd + 4

        val entries = ArrayList<Pair<String, ByteArray>>(contCnt + 8)
        val existingKeys = HashSet<String>(contCnt + 8)
        for (i in 0 until contCnt) {
            val (key, afterKey) = readAlignedString(ob, pos)
            val infoBytes = ob.copyOfRange(afterKey, afterKey + 20)
            entries.add(key to infoBytes)
            existingKeys.add(key.lowercase())
            pos = afterKey + 20
        }

        val added = ArrayList<Pair<String, ByteArray>>()
        for ((key, infoBytes) in entries) {
            val kl = key.lowercase()
            if (kl.startsWith(srcPrefix)) {
                val aliasKey = dstPrefix + kl.substring(srcPrefix.length)
                if (existingKeys.add(aliasKey)) {
                    added.add(aliasKey to infoBytes.copyOf())
                }
            }
        }
        if (added.isEmpty()) return 0

        entries.addAll(added)
        val out = ByteArrayOutputStream(ob.size + added.size * 80)
        writeAlignedString(out, origName)
        out.write(ob, p1, preloadEnd - p1)
        writeIntLE(out, entries.size)
        for ((k, info) in entries) {
            writeAlignedString(out, k)
            out.write(info)
        }
        if (pos < ob.size) {
            out.write(ob, pos, ob.size - pos)
        }

        mainNode.data = rebuildSerializedFile(sf, mapOf(abObj.pathId to out.toByteArray()))
        return added.size
    }

    /**
     * Deterministically rename the 36-byte `CAB-<32-hex>` archive identifier across all bundle nodes
     * and in-place inside the SerializedFile (e.g. `archive:/CAB-xxx/CAB-xxx.resS`).
     * Exact same byte length (36 bytes), zero offset shift.
     */
    private fun renameCabArchive(bundle: Bundle, salt: String) {
        val mainNode = bundle.mainSerializedNode()
        val oldCab = mainNode.name
        if (!oldCab.startsWith("CAB-") || oldCab.length != 36) return
        val newCab = "CAB-" + YooManifest.computeMd5("seerskin_cab:$salt:$oldCab".toByteArray(Charsets.UTF_8))
        if (newCab.length != 36 || newCab == oldCab) return

        for (node in bundle.nodes) {
            if (node.name.contains(oldCab)) {
                node.name = node.name.replace(oldCab, newCab)
            }
        }

        val oldBytes = oldCab.toByteArray(Charsets.US_ASCII)
        val newBytes = newCab.toByteArray(Charsets.US_ASCII)
        val data = mainNode.data
        replaceFixedBytesInPlace(data, oldBytes, newBytes)
    }

    private fun replaceFixedBytesInPlace(buf: ByteArray, target: ByteArray, replacement: ByteArray) {
        val tLen = target.size
        if (tLen == 0 || tLen != replacement.size || buf.size < tLen) return
        val first = target[0]
        var i = 0
        val limit = buf.size - tLen
        while (i <= limit) {
            if (buf[i] == first) {
                var match = true
                for (j in 1 until tLen) {
                    if (buf[i + j] != target[j]) {
                        match = false
                        break
                    }
                }
                if (match) {
                    System.arraycopy(replacement, 0, buf, i, tLen)
                    i += tLen
                    continue
                }
            }
            i++
        }
    }

    // ------------------------------------------------------------------
    // Low-level binary helpers
    // ------------------------------------------------------------------
    fun readAlignedString(buf: ByteArray, offset: Int): Pair<String, Int> {
        val le = ByteBuffer.wrap(buf).order(ByteOrder.LITTLE_ENDIAN)
        val len = le.getInt(offset)
        val s = String(buf, offset + 4, len, Charsets.UTF_8)
        val next = (offset + 4 + len + 3) and 3.inv()
        return s to next
    }

    private fun writeAlignedString(out: ByteArrayOutputStream, s: String) {
        val bytes = s.toByteArray(Charsets.UTF_8)
        writeIntLE(out, bytes.size)
        out.write(bytes)
        val pad = ((bytes.size + 3) and 3.inv()) - bytes.size
        if (pad > 0) out.write(ByteArray(pad))
    }

    private fun writeIntLE(out: ByteArrayOutputStream, v: Int) {
        out.write(v and 0xFF)
        out.write((v ushr 8) and 0xFF)
        out.write((v ushr 16) and 0xFF)
        out.write((v ushr 24) and 0xFF)
    }

    private fun writeShortBE(out: ByteArrayOutputStream, v: Int) {
        out.write((v ushr 8) and 0xFF)
        out.write(v and 0xFF)
    }

    private fun writeIntBE(out: ByteArrayOutputStream, v: Int) {
        out.write((v ushr 24) and 0xFF)
        out.write((v ushr 16) and 0xFF)
        out.write((v ushr 8) and 0xFF)
        out.write(v and 0xFF)
    }

    private fun writeLongBE(out: ByteArrayOutputStream, v: Long) {
        writeIntBE(out, (v ushr 32).toInt())
        writeIntBE(out, v.toInt())
    }
}
