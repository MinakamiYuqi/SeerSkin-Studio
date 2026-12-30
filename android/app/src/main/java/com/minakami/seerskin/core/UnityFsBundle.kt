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
    var encodeRgbaToTexFn: (ByteArray, Int, Int, Int, Float) -> ByteArray = { rgba, w, h, fmt, qual ->
        NativeCodec.encodeRgbaToTexture(rgba, w, h, fmt, qual)
    }

    private const val BLOCK_SIZE = 128 * 1024 // 128 KiB standard Unity LZ4 chunk size
    private const val CLASS_GAME_OBJECT = 1
    private const val CLASS_TRANSFORM = 4
    private const val CLASS_TEXTURE2D = 28
    private const val CLASS_TEXT_ASSET = 49
    private const val CLASS_AUDIO_CLIP = 83
    private const val CLASS_MONO_BEHAVIOUR = 114
    private const val CLASS_ASSET_BUNDLE = 142
    private const val CLASS_SPRITE = 213
    private const val CLASS_RECT_TRANSFORM = 224
    private const val CLASS_VIDEO_PLAYER = 328
    private const val CLASS_VIDEO_CLIP = 329

    data class FileExternal(
        val tempEmpty: String = "",
        val guid: ByteArray = ByteArray(16),
        val type: Int = 0,
        var path: String,
    )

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
        val objectsEndOff: Int = 0,
        val externalsStartOff: Int = 0,
        val externalsEndOff: Int = 0,
        val externals: List<FileExternal> = emptyList(),
        val metadataEndOff: Int = 0,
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
        val objectsEndOff = pos
        val metaSize = hdrBe.getInt(20)
        val metadataEndOff = minOf(raw.size, 48 + metaSize)

        // Parse scriptTypes -> externals (SerializedFile v22)
        var externalsStartOff = pos
        var externalsEndOff = pos
        val externals = ArrayList<FileExternal>()
        if (pos + 4 <= metadataEndOff) {
            val scriptCnt = le.getInt(pos); pos += 4
            for (si in 0 until scriptCnt) {
                pos += 4 // localSerializedFileIndex
                pos = (pos + 3) and 3.inv()
                pos += 8 // localIdentifierInFile
            }
            externalsStartOff = pos
            if (pos + 4 <= metadataEndOff) {
                val extCnt = le.getInt(pos); pos += 4
                fun readNulStr(): String {
                    var e = pos
                    while (e < metadataEndOff && raw[e] != 0.toByte()) e++
                    val s = String(raw, pos, e - pos, Charsets.UTF_8)
                    pos = if (e < metadataEndOff) e + 1 else e
                    return s
                }
                for (ei in 0 until extCnt) {
                    val tempEmpty = readNulStr()
                    val guid = raw.copyOfRange(pos, pos + 16); pos += 16
                    val type = le.getInt(pos); pos += 4
                    val extPath = readNulStr()
                    externals.add(FileExternal(tempEmpty, guid, type, extPath))
                }
                externalsEndOff = pos
            }
        }
        return ParsedSerializedFile(
            raw = raw,
            dataOffset = dataOffset,
            objects = objects,
            objectsEndOff = objectsEndOff,
            externalsStartOff = externalsStartOff,
            externalsEndOff = externalsEndOff,
            externals = externals,
            metadataEndOff = metadataEndOff,
        )
    }

    /**
     * Rebuild SerializedFile v22 replacing object payloads and/or rewriting the m_Externals table.
     */
    fun rebuildSerializedFileWithExternals(
        sf: ParsedSerializedFile,
        replacements: Map<Long, ByteArray>,
        newExternals: List<FileExternal>? = null,
    ): ByteArray {
        if (newExternals == null) return rebuildSerializedFile(sf, replacements)

        val metaOut = ByteArrayOutputStream(sf.metadataEndOff + 256)
        metaOut.write(sf.raw, 0, sf.externalsStartOff)
        writeIntLE(metaOut, newExternals.size)
        for (ex in newExternals) {
            metaOut.write(ex.tempEmpty.toByteArray(Charsets.UTF_8))
            metaOut.write(0)
            val g = if (ex.guid.size == 16) ex.guid else ByteArray(16)
            metaOut.write(g)
            writeIntLE(metaOut, ex.type)
            metaOut.write(ex.path.toByteArray(Charsets.UTF_8))
            metaOut.write(0)
        }
        if (sf.externalsEndOff < sf.metadataEndOff) {
            metaOut.write(sf.raw, sf.externalsEndOff, sf.metadataEndOff - sf.externalsEndOff)
        }
        val newMetaSize = metaOut.size() - 48
        val paddedDataOffset = maxOf(
            if (sf.dataOffset >= 4096L) 4096 else 0,
            (metaOut.size() + 15) and 15.inv(),
        )
        if (paddedDataOffset > metaOut.size()) {
            metaOut.write(ByteArray(paddedDataOffset - metaOut.size()))
        }
        val headerAndMeta = metaOut.toByteArray()

        val dataOut = ByteArrayOutputStream()
        val newStarts = LongArray(sf.objects.size)
        val newSizes = IntArray(sf.objects.size)
        for (i in sf.objects.indices) {
            val obj = sf.objects[i]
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

        val le = ByteBuffer.wrap(headerAndMeta).order(ByteOrder.LITTLE_ENDIAN)
        for (i in sf.objects.indices) {
            val eOff = sf.objects[i].entryOffInSf
            le.putLong(eOff + 8, newStarts[i])
            le.putInt(eOff + 16, newSizes[i])
        }
        val be = ByteBuffer.wrap(headerAndMeta).order(ByteOrder.BIG_ENDIAN)
        be.putInt(20, newMetaSize)
        be.putLong(24, totalFileSize)
        be.putLong(32, headerAndMeta.size.toLong())

        val out = ByteArray(totalFileSize.toInt())
        System.arraycopy(headerAndMeta, 0, out, 0, headerAndMeta.size)
        System.arraycopy(dataBytes, 0, out, headerAndMeta.size, dataBytes.size)
        return out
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

    // ------------------------------------------------------------------
    // 4. Modes / Somua / AutoCard / LittleHero Binary Bundle Operations
    // ------------------------------------------------------------------
    fun readTextAssetNameAndPayload(objBytes: ByteArray): Pair<String, ByteArray> {
        val (name, afterName) = readAlignedString(objBytes, 0)
        val le = ByteBuffer.wrap(objBytes).order(ByteOrder.LITTLE_ENDIAN)
        val len = le.getInt(afterName)
        return name to objBytes.copyOfRange(afterName + 4, afterName + 4 + len)
    }

    fun buildTextAssetBytes(origObjBytes: ByteArray, newPayload: ByteArray): ByteArray {
        val (_, afterName) = readAlignedString(origObjBytes, 0)
        val pad = (-newPayload.size) and 3
        val out = ByteArrayOutputStream(afterName + 4 + newPayload.size + pad)
        out.write(origObjBytes, 0, afterName)
        writeIntLE(out, newPayload.size)
        out.write(newPayload)
        if (pad > 0) out.write(ByteArray(pad))
        return out.toByteArray()
    }

    fun readAllTextAssets(bundle: Bundle, filterLower: Set<String>? = null): Map<String, ByteArray> {
        val sf = parseSerializedFile(bundle.mainSerializedNode().data)
        val out = LinkedHashMap<String, ByteArray>()
        for (obj in sf.objects) {
            if (obj.classId != CLASS_TEXT_ASSET) continue
            val (nm, payload) = readTextAssetNameAndPayload(sf.objectBytes(obj))
            if (filterLower == null || nm.lowercase() in filterLower) {
                out[nm] = payload
            }
        }
        return out
    }

    fun replaceTextAssetsInBundle(bundle: Bundle, overridesByName: Map<String, ByteArray>): Int {
        if (overridesByName.isEmpty()) return 0
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val lowMap = overridesByName.entries.associate { (k, v) -> k.lowercase() to v }
        val reps = LinkedHashMap<Long, ByteArray>()
        for (obj in sf.objects) {
            if (obj.classId != CLASS_TEXT_ASSET) continue
            val ob = sf.objectBytes(obj)
            val nm = readAlignedString(ob, 0).first
            val repl = lowMap[nm.lowercase()] ?: continue
            reps[obj.pathId] = buildTextAssetBytes(ob, repl)
        }
        if (reps.isEmpty()) return 0
        mainNode.data = rebuildSerializedFile(sf, reps)
        return reps.size
    }

    data class RawTextureEntry(
        val name: String,
        val width: Int,
        val height: Int,
        val textureFormat: Int,
        val mipCount: Int,
        val rawPixels: ByteArray,
    )

    fun extractTextureRawEntry(bundle: Bundle, texName: String): RawTextureEntry {
        val sf = parseSerializedFile(bundle.mainSerializedNode().data)
        val tex = resolveTexture2D(sf, texName)
        val raw = readTextureRawBytes(bundle, tex)
        return RawTextureEntry(tex.name, tex.width, tex.height, tex.textureFormat, tex.mipCount, raw)
    }

    data class CustomTextureSpec(
        val bitmap: Bitmap,
        val targetW: Int, // 0 = inherit existing
        val targetH: Int,
        val fitMode: String = "cover", // "cover" | "contain" | "stretch"
        val premultiplyAlpha: Boolean = false,
    )

    private fun fitBitmapToRgba(spec: CustomTextureSpec, fallbackW: Int, fallbackH: Int): Triple<ByteArray, Int, Int> {
        val tw = if (spec.targetW > 0) spec.targetW else fallbackW
        val th = if (spec.targetH > 0) spec.targetH else fallbackH
        val src = spec.bitmap
        val srcW = maxOf(1, src.width)
        val srcH = maxOf(1, src.height)
        val outBmp = Bitmap.createBitmap(tw, th, Bitmap.Config.ARGB_8888)
        val cv = android.graphics.Canvas(outBmp)
        val paint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG or android.graphics.Paint.FILTER_BITMAP_FLAG)
        val premulSrc = if (!src.isPremultiplied) {
            val copy = src.copy(Bitmap.Config.ARGB_8888, true)
            val buf = ByteArray(copy.width * copy.height * 4)
            copy.copyPixelsToBuffer(ByteBuffer.wrap(buf))
            premultiplyRgbaInPlace(buf)
            copy.isPremultiplied = true
            copy.copyPixelsFromBuffer(ByteBuffer.wrap(buf))
            copy
        } else src
        try {
            when (spec.fitMode) {
                "contain" -> {
                    val scale = minOf(tw.toFloat() / srcW, th.toFloat() / srcH)
                    val dw = maxOf(1f, srcW * scale)
                    val dh = maxOf(1f, srcH * scale)
                    val l = (tw - dw) * 0.5f
                    val t = (th - dh) * 0.5f
                    cv.drawBitmap(premulSrc, null, android.graphics.RectF(l, t, l + dw, t + dh), paint)
                }
                "stretch" -> {
                    cv.drawBitmap(premulSrc, null, android.graphics.RectF(0f, 0f, tw.toFloat(), th.toFloat()), paint)
                }
                else -> { // cover (center-crop)
                    val scale = maxOf(tw.toFloat() / srcW, th.toFloat() / srcH)
                    val dw = srcW * scale
                    val dh = srcH * scale
                    val l = (tw - dw) * 0.5f
                    val t = (th - dh) * 0.5f
                    cv.drawBitmap(premulSrc, null, android.graphics.RectF(l, t, l + dw, t + dh), paint)
                }
            }
        } finally {
            if (premulSrc !== src) premulSrc.recycle()
        }
        val rgba = ByteArray(tw * th * 4)
        outBmp.copyPixelsToBuffer(ByteBuffer.wrap(rgba))
        outBmp.recycle()
        if (!spec.premultiplyAlpha) {
            unpremultiplyRgbaInPlace(rgba)
        }
        return Triple(rgba, tw, th)
    }

    /**
     * Patch one or more Texture2Ds inside a shared bundle:
     * - `rawSwaps`: targetTexName -> RawTextureEntry (copies exact native ASTC/RGBA pixels, zero quality loss)
     * - `customBitmaps`: targetTexName -> CustomTextureSpec (encodes into target's native ASTC/RGBA32 format)
     */
    @Suppress("UNCHECKED_CAST")
    fun patchTexturesInBundle(
        origBundleBytes: ByteArray,
        rawSwaps: Map<String, RawTextureEntry> = emptyMap(),
        customBitmaps: Map<String, CustomTextureSpec> = emptyMap(),
        astcQuality: Float = 10.0f,
    ): ByteArray {
        if (rawSwaps.isEmpty() && customBitmaps.isEmpty()) return origBundleBytes
        val bundle = unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val allTex = listTexture2Ds(sf)
        val texByLow = allTex.associateBy { it.name.lowercase() }

        var resNode = bundle.findNodeBySuffix(".resS")
        val resOut = ByteArrayOutputStream((resNode?.data?.size ?: 0) + 65536)
        if (resNode != null) resOut.write(resNode.data)
        val resFileName = resNode?.name ?: "${mainNode.name}.resS"
        val resArchivePath = "archive:/${mainNode.name}/$resFileName"

        val reps = LinkedHashMap<Long, ByteArray>()

        fun writeTexEntry(tex: Texture2DInfo, w: Int, h: Int, fmt: Int, mip: Int, encoded: ByteArray) {
            val root = types.getOrNull(tex.obj.typeId)?.rootNode
            // Fast in-place overwrite if dimensions/format/size match identically
            if (w == tex.width && h == tex.height && fmt == tex.textureFormat && mip == tex.mipCount &&
                encoded.size == tex.streamSize && resNode != null
            ) {
                val curBytes = resOut.toByteArray()
                System.arraycopy(encoded, 0, curBytes, tex.streamOffset.toInt(), encoded.size)
                resOut.reset()
                resOut.write(curBytes)
                return
            }
            // Append to .resS and rewrite Texture2D via TypeTree
            val pad = (-resOut.size()) and 15
            if (pad > 0) resOut.write(ByteArray(pad))
            val newOff = resOut.size().toLong()
            resOut.write(encoded)
            if (root != null) {
                val tt = UnityTypeTree.readObject(root, sf.objectBytes(tex.obj))
                tt["m_Width"] = w
                tt["m_Height"] = h
                tt["m_CompleteImageSize"] = encoded.size
                tt["m_TextureFormat"] = fmt
                tt["m_MipCount"] = mip
                tt["image data"] = ByteArray(0)
                val sd = (tt["m_StreamData"] as? MutableMap<String, Any?>) ?: LinkedHashMap<String, Any?>().also {
                    tt["m_StreamData"] = it
                }
                sd["offset"] = newOff
                sd["size"] = encoded.size
                sd["path"] = resArchivePath
                reps[tex.obj.pathId] = UnityTypeTree.writeObject(root, tt)
            } else {
                val ob = sf.objectBytes(tex.obj).copyOf()
                val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)
                le.putInt(tex.fieldBaseOff + 8, w)
                le.putInt(tex.fieldBaseOff + 12, h)
                le.putInt(tex.fieldBaseOff + 16, encoded.size)
                le.putInt(tex.fieldBaseOff + 24, fmt)
                le.putInt(tex.fieldBaseOff + 28, mip)
                le.putLong(tex.streamBaseOff, newOff)
                le.putInt(tex.streamBaseOff + 8, encoded.size)
                reps[tex.obj.pathId] = ob
            }
        }

        for ((tname, entry) in rawSwaps) {
            val tex = texByLow[tname.lowercase()]
                ?: throw IllegalArgumentException("目标合包中未找到贴图 '$tname'")
            writeTexEntry(tex, entry.width, entry.height, entry.textureFormat, entry.mipCount, entry.rawPixels)
        }

        for ((tname, spec) in customBitmaps) {
            val tex = texByLow[tname.lowercase()]
                ?: throw IllegalArgumentException("目标合包中未找到贴图 '$tname'")
            val (rgba, w, h) = fitBitmapToRgba(spec, tex.width, tex.height)
            val targetFmt = if (NativeCodec.astcBlockSize(tex.textureFormat) != null || tex.textureFormat == 4) {
                tex.textureFormat
            } else {
                4 // RGBA32 fallback
            }
            val encoded = encodeRgbaToTexFn(rgba, w, h, targetFmt, astcQuality)
            writeTexEntry(tex, w, h, targetFmt, 1, encoded)
        }

        val finalRes = resOut.toByteArray()
        if (resNode == null && finalRes.isNotEmpty()) {
            resNode = DirNode(resFileName, 0, finalRes)
            bundle.nodes.add(resNode)
        } else if (resNode != null) {
            resNode.data = finalRes
        }
        if (reps.isNotEmpty()) {
            mainNode.data = rebuildSerializedFile(sf, reps)
        }
        return pack(bundle)
    }

    /**
     * Remap AssetBundle.m_Container entries inside a shared bundle (targetKey -> sourceKey).
     * Mirrors PC modes_engine._remap_container_keys_in_bundle.
     */
    fun remapContainerKeysInBundle(
        origBundleBytes: ByteArray,
        keyMap: Map<String, String>,
    ): ByteArray {
        if (keyMap.isEmpty()) return origBundleBytes
        val bundle = unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("合包缺少 AssetBundle 对象")
        val ob = sf.objectBytes(abObj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)

        val (origName, p1) = readAlignedString(ob, 0)
        val preloadCnt = le.getInt(p1)
        val preloadEnd = p1 + 4 + preloadCnt * 12
        val contCnt = le.getInt(preloadEnd)
        var pos = preloadEnd + 4

        val origEntries = ArrayList<Pair<String, ByteArray>>(contCnt)
        val entriesByLow = LinkedHashMap<String, MutableList<ByteArray>>()
        for (i in 0 until contCnt) {
            val (key, afterKey) = readAlignedString(ob, pos)
            val info = ob.copyOfRange(afterKey, afterKey + 20)
            origEntries.add(key to info)
            entriesByLow.getOrPut(key.lowercase()) { ArrayList() }.add(info)
            pos = afterKey + 20
        }

        val normMap = keyMap.entries.associate { (k, v) -> k.lowercase() to v.lowercase() }
        for ((dstK, srcK) in normMap) {
            require(dstK in entriesByLow) { "合包中未找到目标容器项: $dstK" }
            require(srcK in entriesByLow) { "合包中未找到来源容器项: $srcK" }
        }

        val newEntries = ArrayList<Pair<String, ByteArray>>(contCnt + 8)
        val handled = HashSet<String>()
        for ((k, info) in origEntries) {
            val kl = k.lowercase()
            if (kl in normMap) {
                if (handled.add(kl)) {
                    val srcK = normMap[kl]!!
                    for (sv in entriesByLow[srcK]!!) {
                        newEntries.add(k to sv)
                    }
                }
            } else {
                newEntries.add(k to info)
            }
        }

        val out = ByteArrayOutputStream(ob.size + 128)
        writeAlignedString(out, origName)
        out.write(ob, p1, preloadEnd - p1)
        writeIntLE(out, newEntries.size)
        for ((k, info) in newEntries) {
            writeAlignedString(out, k)
            out.write(info)
        }
        if (pos < ob.size) out.write(ob, pos, ob.size - pos)
        mainNode.data = rebuildSerializedFile(sf, mapOf(abObj.pathId to out.toByteArray()))
        return pack(bundle)
    }

    /**
     * Retarget an independent Spine AssetBundle (Somua tuanzi / AutoCard role) to a new target.
     */
    fun retargetSpineBundleBytes(
        srcBundleBytes: ByteArray,
        targetBundleName: String,
        targetAtlasPath: String,
        targetSkelPath: String,
    ): ByteArray {
        val bundle = unpack(srcBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("来源 Spine 包缺少 AssetBundle 对象")
        val ob = sf.objectBytes(abObj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)

        val (_, p1) = readAlignedString(ob, 0)
        val preloadCnt = le.getInt(p1)
        val preloadEnd = p1 + 4 + preloadCnt * 12
        val contCnt = le.getInt(preloadEnd)
        var pos = preloadEnd + 4

        val tAtlasLow = targetAtlasPath.lowercase()
        val tSkelLow = targetSkelPath.lowercase()
        var atlasDone = false
        var skelDone = false

        val out = ByteArrayOutputStream(ob.size + 128)
        writeAlignedString(out, targetBundleName)
        out.write(ob, p1, preloadEnd - p1)
        writeIntLE(out, contCnt)
        for (i in 0 until contCnt) {
            val (key, afterKey) = readAlignedString(ob, pos)
            val kl = key.lowercase()
            val newKey = when {
                !atlasDone && kl.endsWith("_atlas.asset") -> { atlasDone = true; tAtlasLow }
                !skelDone && kl.endsWith("_skeletondata.asset") -> { skelDone = true; tSkelLow }
                else -> key
            }
            writeAlignedString(out, newKey)
            out.write(ob, afterKey, 20)
            pos = afterKey + 20
        }
        require(atlasDone && skelDone) { "来源 Spine 模型包缺少 _atlas.asset 或 _skeletondata.asset 容器条目" }
        if (pos + 28 <= ob.size) {
            out.write(ob, pos, 24)
            val (_, afterAbName) = readAlignedString(ob, pos + 24)
            writeAlignedString(out, targetBundleName)
            if (afterAbName < ob.size) out.write(ob, afterAbName, ob.size - afterAbName)
        } else if (pos < ob.size) {
            out.write(ob, pos, ob.size - pos)
        }

        mainNode.data = rebuildSerializedFile(sf, mapOf(abObj.pathId to out.toByteArray()))
        renameCabArchive(bundle, salt = "mode:$targetBundleName")
        return pack(bundle)
    }

    fun extractCabAndSpritePid(bundleBytes: ByteArray, spriteName: String): Pair<String, Long> {
        val bundle = unpack(bundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val cab = mainNode.name
        val sf = parseSerializedFile(mainNode.data)
        val low = spriteName.lowercase()
        for (obj in sf.objects) {
            if (obj.classId != CLASS_SPRITE) continue
            val nm = readAlignedString(sf.objectBytes(obj), 0).first
            if (nm.lowercase() == low) return cab to obj.pathId
        }
        throw IllegalArgumentException("卡面贴图包中未找到 Sprite '$spriteName'")
    }

    fun extractCabAndVideoClipPids(videoBundleBytes: ByteArray): Pair<String, Map<String, Long>> {
        val bundle = unpack(videoBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val cab = mainNode.name
        val sf = parseSerializedFile(mainNode.data)
        val map = LinkedHashMap<String, Long>()
        for (obj in sf.objects) {
            if (obj.classId != CLASS_VIDEO_CLIP) continue
            val nm = readAlignedString(sf.objectBytes(obj), 0).first
            map[nm.lowercase()] = obj.pathId
        }
        return cab to map
    }

    @Suppress("UNCHECKED_CAST")
    private fun readAssetBundleRootGos(sf: ParsedSerializedFile, abObj: SfObject, objByPid: Map<Long, SfObject>): Map<String, Long> {
        val ob = sf.objectBytes(abObj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)
        val (_, p1) = readAlignedString(ob, 0)
        val preloadCnt = le.getInt(p1)
        val preloadEnd = p1 + 4 + preloadCnt * 12
        val contCnt = le.getInt(preloadEnd)
        var pos = preloadEnd + 4
        val roots = LinkedHashMap<String, Long>()
        for (i in 0 until contCnt) {
            val (key, afterKey) = readAlignedString(ob, pos)
            val pathId = le.getLong(afterKey + 12)
            val kl = key.lowercase()
            val o = objByPid[pathId]
            if (o != null && o.classId == CLASS_GAME_OBJECT && kl !in roots) {
                roots[kl] = pathId
            }
            pos = afterKey + 20
        }
        return roots
    }

    private fun toLongVal(v: Any?): Long = when (v) {
        is Long -> v
        is Int -> v.toLong()
        is Number -> v.toLong()
        else -> 0L
    }

    @Suppress("UNCHECKED_CAST")
    fun patchAutocardUiPrefabsToStatic(
        origBundleBytes: ByteArray,
        staticCards: Map<String, Pair<String, Long>>,
    ): ByteArray {
        if (staticCards.isEmpty()) return origBundleBytes
        val bundle = unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("UICardPrefab 包缺少 AssetBundle 对象")
        val objByPid = sf.objects.associateBy { it.pathId }
        val rootGos = readAssetBundleRootGos(sf, abObj, objByPid)

        val exts = sf.externals.map { it.copy(guid = it.guid.copyOf()) }.toMutableList()
        val extCabToFid = HashMap<String, Int>()
        exts.forEachIndexed { idx, ex ->
            val cab = ex.path.substringAfterLast('/')
            if (cab.isNotEmpty()) extCabToFid[cab] = idx + 1
        }
        var extChanged = false
        fun ensureExternal(cab: String): Int {
            extCabToFid[cab]?.let { return it }
            val tmpl = exts.firstOrNull()
            exts.add(
                FileExternal(
                    tempEmpty = tmpl?.tempEmpty ?: "",
                    guid = ByteArray(16),
                    type = tmpl?.type ?: 0,
                    path = "archive:/$cab/$cab",
                )
            )
            extChanged = true
            val fid = exts.size
            extCabToFid[cab] = fid
            return fid
        }

        val reps = LinkedHashMap<Long, ByteArray>()
        fun readTt(obj: SfObject): MutableMap<String, Any?>? {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: return null
            val bytes = reps[obj.pathId] ?: sf.objectBytes(obj)
            return UnityTypeTree.readObject(root, bytes)
        }
        fun saveTt(obj: SfObject, tt: Map<String, Any?>) {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: return
            reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
        }

        for ((cardRes, pair) in staticCards) {
            val (cardsCab, spritePid) = pair
            val fid = ensureExternal(cardsCab)
            val keys = listOf(
                ModesTables.uiCardPrefabPath(cardRes).lowercase(),
                ModesTables.uiCardBookPrefabPath(cardRes).lowercase(),
            )
            for (kl in keys) {
                val rootPid = rootGos[kl] ?: continue
                val rootGo = objByPid[rootPid] ?: continue
                val rootTt = readTt(rootGo) ?: continue

                var imgPetPid: Long? = null
                val comps = rootTt["m_Component"] as? List<Map<String, Any?>> ?: emptyList()
                for (comp in comps) {
                    val cPid = toLongVal((comp["component"] as? Map<String, Any?>)?.get("m_PathID"))
                    val co = objByPid[cPid] ?: continue
                    if (co.classId == CLASS_MONO_BEHAVIOUR) {
                        val mtt = try { readTt(co) } catch (_: Throwable) { null } ?: continue
                        val ip = (mtt["imgPet"] as? Map<String, Any?>)?.get("m_PathID")?.let { toLongVal(it) } ?: 0L
                        if (ip != 0L) { imgPetPid = ip; break }
                    }
                }
                if (imgPetPid != null) {
                    val imgObj = objByPid[imgPetPid]
                    if (imgObj != null) {
                        val itt = readTt(imgObj)
                        if (itt != null) {
                            itt["m_Sprite"] = linkedMapOf("m_FileID" to fid, "m_PathID" to spritePid)
                            itt["m_Material"] = linkedMapOf("m_FileID" to 0, "m_PathID" to 0L)
                            itt["m_Enabled"] = 1
                            saveTt(imgObj, itt)
                            val petGoPid = toLongVal((itt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID"))
                            val petGo = objByPid[petGoPid]
                            if (petGo != null) {
                                val ptt = readTt(petGo)
                                if (ptt != null) {
                                    ptt["m_IsActive"] = true
                                    saveTt(petGo, ptt)
                                }
                            }
                        }
                    }
                }

                // Walk subtree to disable SkeletonGraphic and M_StencilMask graphic
                val stack = ArrayDeque<Long>()
                val visited = HashSet<Long>()
                stack.add(rootPid)
                while (stack.isNotEmpty()) {
                    val gpid = stack.removeLast()
                    if (!visited.add(gpid)) continue
                    val go = objByPid[gpid] ?: continue
                    val gtt = readTt(go) ?: continue
                    val nm = gtt["m_Name"]?.toString() ?: ""
                    var isSpineGo = nm.lowercase().contains("skeletongraphic")
                    val gComps = gtt["m_Component"] as? List<Map<String, Any?>> ?: emptyList()
                    for (comp in gComps) {
                        val cPid = toLongVal((comp["component"] as? Map<String, Any?>)?.get("m_PathID"))
                        val co = objByPid[cPid] ?: continue
                        if (co.classId == CLASS_TRANSFORM || co.classId == CLASS_RECT_TRANSFORM) {
                            val ctt = readTt(co) ?: continue
                            val chs = ctt["m_Children"] as? List<Map<String, Any?>> ?: emptyList()
                            for (ch in chs) {
                                val tr = objByPid[toLongVal(ch["m_PathID"])] ?: continue
                                val trTt = readTt(tr) ?: continue
                                val childGo = toLongVal((trTt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID"))
                                if (childGo != 0L) stack.add(childGo)
                            }
                        } else if (co.classId == CLASS_MONO_BEHAVIOUR && !isSpineGo) {
                            val mtt = try { readTt(co) } catch (_: Throwable) { null }
                            if (mtt != null && mtt.containsKey("skeletonDataAsset")) isSpineGo = true
                        }
                    }
                    if (isSpineGo && gtt["m_IsActive"] != false && gtt["m_IsActive"] != 0) {
                        gtt["m_IsActive"] = false
                        saveTt(go, gtt)
                    }
                    if (nm == "M_StencilMask") {
                        for (comp in gComps) {
                            val cPid = toLongVal((comp["component"] as? Map<String, Any?>)?.get("m_PathID"))
                            val co = objByPid[cPid] ?: continue
                            if (co.classId == CLASS_MONO_BEHAVIOUR) {
                                val mtt = try { readTt(co) } catch (_: Throwable) { null } ?: continue
                                if (mtt.containsKey("m_ShowMaskGraphic") && mtt["m_ShowMaskGraphic"] != 0 && mtt["m_ShowMaskGraphic"] != false) {
                                    mtt["m_ShowMaskGraphic"] = 0
                                    saveTt(co, mtt)
                                }
                            }
                        }
                    }
                }
            }
        }

        mainNode.data = rebuildSerializedFileWithExternals(sf, reps, if (extChanged) exts else null)
        return pack(bundle)
    }

    @Suppress("UNCHECKED_CAST")
    fun patchAutocardScenePrefabsToStatic(
        origBundleBytes: ByteArray,
        staticCardNames: Collection<String>,
    ): ByteArray {
        if (staticCardNames.isEmpty()) return origBundleBytes
        val bundle = unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("SceneCardPrefab 包缺少 AssetBundle 对象")
        val objByPid = sf.objects.associateBy { it.pathId }
        val rootGos = readAssetBundleRootGos(sf, abObj, objByPid)
        val reps = LinkedHashMap<Long, ByteArray>()

        fun readTt(obj: SfObject): MutableMap<String, Any?>? {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: return null
            return UnityTypeTree.readObject(root, reps[obj.pathId] ?: sf.objectBytes(obj))
        }
        fun saveTt(obj: SfObject, tt: Map<String, Any?>) {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: return
            reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
        }

        for (cardRes in staticCardNames) {
            val rootPid = rootGos[ModesTables.sceneCardPrefabPath(cardRes).lowercase()] ?: continue
            val stack = ArrayDeque<Pair<Long, String>>()
            val visited = HashSet<Long>()
            stack.add(rootPid to "")
            while (stack.isNotEmpty()) {
                val (gpid, parentName) = stack.removeLast()
                if (!visited.add(gpid)) continue
                val go = objByPid[gpid] ?: continue
                val gtt = readTt(go) ?: continue
                val nm = gtt["m_Name"]?.toString() ?: ""
                if (parentName == "Pet") {
                    if (nm == "Spine" && gtt["m_IsActive"] != false && gtt["m_IsActive"] != 0) {
                        gtt["m_IsActive"] = false
                        saveTt(go, gtt)
                    } else if (nm == "Texture" && (gtt["m_IsActive"] == false || gtt["m_IsActive"] == 0)) {
                        gtt["m_IsActive"] = true
                        saveTt(go, gtt)
                    }
                }
                val gComps = gtt["m_Component"] as? List<Map<String, Any?>> ?: emptyList()
                for (comp in gComps) {
                    val cPid = toLongVal((comp["component"] as? Map<String, Any?>)?.get("m_PathID"))
                    val co = objByPid[cPid] ?: continue
                    if (co.classId == CLASS_TRANSFORM || co.classId == CLASS_RECT_TRANSFORM) {
                        val ctt = readTt(co) ?: continue
                        val chs = ctt["m_Children"] as? List<Map<String, Any?>> ?: emptyList()
                        for (ch in chs) {
                            val tr = objByPid[toLongVal(ch["m_PathID"])] ?: continue
                            val trTt = readTt(tr) ?: continue
                            val childGo = toLongVal((trTt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID"))
                            if (childGo != 0L) stack.add(childGo to nm)
                        }
                    }
                }
            }
        }
        if (reps.isNotEmpty()) {
            mainNode.data = rebuildSerializedFile(sf, reps)
        }
        return pack(bundle)
    }

    /**
     * Rewire LittleHero shell meta bundle to point to model's shared Spine bundle while preserving
     * shell's own SkeletonData PathID and all AnimationReferenceAssets (keeps all Timeline clips alive!).
     */
    @Suppress("UNCHECKED_CAST")
    fun rewireLittleHeroMetaBundle(shellMetaBytes: ByteArray, modelMetaBytes: ByteArray): Pair<ByteArray, List<String>> {
        val mBundle = unpack(modelMetaBytes)
        val mMain = mBundle.mainSerializedNode()
        val mSf = parseSerializedFile(mMain.data)
        val mTypes = UnityTypeTree.parseTypesFromSerializedFile(mMain.data)
        val modelExtPath = mSf.externals.firstOrNull()?.path ?: ""
        require(modelExtPath.isNotEmpty()) { "外观模型 Meta 包缺少共享 Spine 外部引用" }

        var mSkelTt: Map<String, Any?>? = null
        var mAtlasTt: Map<String, Any?>? = null
        for (obj in mSf.objects) {
            if (obj.classId != CLASS_MONO_BEHAVIOUR) continue
            val root = mTypes.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = try { UnityTypeTree.readObject(root, mSf.objectBytes(obj)) } catch (_: Throwable) { continue }
            if (mSkelTt == null && tt.containsKey("skeletonJSON")) mSkelTt = tt
            else if (mAtlasTt == null && tt.containsKey("atlasFile")) mAtlasTt = tt
        }
        require(mSkelTt != null && mAtlasTt != null) { "外观模型 Meta 包缺少 SkeletonDataAsset 或 AtlasAsset" }

        val sBundle = unpack(shellMetaBytes)
        val sMain = sBundle.mainSerializedNode()
        val sSf = parseSerializedFile(sMain.data)
        val sTypes = UnityTypeTree.parseTypesFromSerializedFile(sMain.data)
        require(sSf.externals.isNotEmpty()) { "特效壳 Meta 包缺少外部引用槽位" }
        val newExts = sSf.externals.mapIndexed { idx, ex ->
            if (idx == 0) ex.copy(guid = ex.guid.copyOf(), path = modelExtPath) else ex.copy(guid = ex.guid.copyOf())
        }

        val shellAnims = LinkedHashSet<String>()
        val reps = LinkedHashMap<Long, ByteArray>()
        for (obj in sSf.objects) {
            if (obj.classId != CLASS_MONO_BEHAVIOUR) continue
            val root = sTypes.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = try { UnityTypeTree.readObject(root, sSf.objectBytes(obj)) } catch (_: Throwable) { continue }
            when {
                tt.containsKey("skeletonJSON") -> {
                    for (fk in listOf("skeletonJSON", "scale", "blendModeMaterials", "fromAnimation", "toAnimation", "duration", "defaultMix")) {
                        if (fk in mSkelTt && fk in tt) tt[fk] = mSkelTt[fk]
                    }
                    reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
                }
                tt.containsKey("atlasFile") -> {
                    for (fk in listOf("atlasFile", "materials")) {
                        if (fk in mAtlasTt && fk in tt) tt[fk] = mAtlasTt[fk]
                    }
                    reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
                }
                tt.containsKey("animationName") -> {
                    val an = tt["animationName"]?.toString()?.trim() ?: ""
                    if (an.isNotEmpty()) shellAnims.add(an)
                }
            }
        }
        sMain.data = rebuildSerializedFileWithExternals(sSf, reps, newExts)
        return pack(sBundle) to shellAnims.sorted()
    }

    @Suppress("UNCHECKED_CAST")
    fun patchLittleHeroPrefabVideo(
        origLhBundleBytes: ByteArray,
        shellResToVideoClip: Map<String, Pair<String, Long>>,
    ): ByteArray {
        if (shellResToVideoClip.isEmpty()) return origLhBundleBytes
        val bundle = unpack(origLhBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("art_autocard_littlehero 缺少 AssetBundle 对象")
        val objByPid = sf.objects.associateBy { it.pathId }
        val rootGos = readAssetBundleRootGos(sf, abObj, objByPid)

        val exts = sf.externals.map { it.copy(guid = it.guid.copyOf()) }.toMutableList()
        val extCabToFid = HashMap<String, Int>()
        exts.forEachIndexed { idx, ex ->
            val cab = ex.path.substringAfterLast('/')
            if (cab.isNotEmpty()) extCabToFid[cab] = idx + 1
        }
        var extChanged = false
        fun ensureExternal(cab: String): Int {
            extCabToFid[cab]?.let { return it }
            val tmpl = exts.firstOrNull()
            exts.add(FileExternal(tmpl?.tempEmpty ?: "", ByteArray(16), tmpl?.type ?: 0, "archive:/$cab/$cab"))
            extChanged = true
            val fid = exts.size
            extCabToFid[cab] = fid
            return fid
        }

        val reps = LinkedHashMap<Long, ByteArray>()
        fun readTt(obj: SfObject): MutableMap<String, Any?>? {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: return null
            return UnityTypeTree.readObject(root, reps[obj.pathId] ?: sf.objectBytes(obj))
        }
        fun saveTt(obj: SfObject, tt: Map<String, Any?>) {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: return
            reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
        }

        for ((shellRes, pair) in shellResToVideoClip) {
            val (vCab, vPid) = pair
            val vFid = ensureExternal(vCab)
            val rootPid = rootGos[ModesTables.littleHeroPrefabPath(shellRes).lowercase()] ?: continue
            val stack = ArrayDeque<Long>()
            val visited = HashSet<Long>()
            stack.add(rootPid)
            while (stack.isNotEmpty()) {
                val gp = stack.removeLast()
                if (!visited.add(gp)) continue
                val go = objByPid[gp] ?: continue
                val gtt = readTt(go) ?: continue
                val gComps = gtt["m_Component"] as? List<Map<String, Any?>> ?: emptyList()
                for (comp in gComps) {
                    val cPid = toLongVal((comp["component"] as? Map<String, Any?>)?.get("m_PathID"))
                    val co = objByPid[cPid] ?: continue
                    if (co.classId == CLASS_TRANSFORM || co.classId == CLASS_RECT_TRANSFORM) {
                        val ctt = readTt(co) ?: continue
                        val chs = ctt["m_Children"] as? List<Map<String, Any?>> ?: emptyList()
                        for (ch in chs) {
                            val tr = objByPid[toLongVal(ch["m_PathID"])] ?: continue
                            val trTt = readTt(tr) ?: continue
                            val childGo = toLongVal((trTt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID"))
                            if (childGo != 0L) stack.add(childGo)
                        }
                    } else if (co.classId == CLASS_VIDEO_PLAYER) {
                        val vtt = readTt(co) ?: continue
                        vtt["m_VideoClip"] = linkedMapOf("m_FileID" to vFid, "m_PathID" to vPid)
                        saveTt(co, vtt)
                    }
                }
            }
        }
        if (reps.isNotEmpty() || extChanged) {
            mainNode.data = rebuildSerializedFileWithExternals(sf, reps, if (extChanged) exts else null)
        }
        return pack(bundle)
    }

    /**
     * Patch one or more AudioClips inside a Unity AssetBundle with custom PCM16 FSB5 banks.
     */
    @Suppress("UNCHECKED_CAST")
    fun patchAudioClipsInBundle(
        origBundleBytes: ByteArray,
        clipFsb5Overrides: Map<String, Pair<ByteArray, Triple<Int, Int, Float>>>, // clipName -> (fsb5Bytes, (channels, sampleRate, durationSec))
    ): ByteArray {
        if (clipFsb5Overrides.isEmpty()) return origBundleBytes
        val bundle = unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val resNode = bundle.findNodeBySuffix(".resource")
            ?: throw IllegalStateException("音频包内缺少 .resource 流文件")
        val oldRes = resNode.data
        val newRes = ByteArrayOutputStream(oldRes.size + 65536)
        val normOv = clipFsb5Overrides.entries.associate { (k, v) -> k.lowercase() to v }
        val reps = LinkedHashMap<Long, ByteArray>()
        var matched = 0

        for (obj in sf.objects) {
            if (obj.classId != CLASS_AUDIO_CLIP) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val nm = tt["m_Name"]?.toString() ?: ""
            val mr = (tt["m_Resource"] as? MutableMap<String, Any?>) ?: LinkedHashMap<String, Any?>().also {
                tt["m_Resource"] = it
            }
            val curOff = toLongVal(mr["m_Offset"]).toInt()
            val curSz = toLongVal(mr["m_Size"]).toInt()
            val alignPad = (-newRes.size()) and 15
            if (alignPad > 0) newRes.write(ByteArray(alignPad))
            val newOff = newRes.size().toLong()

            val ov = normOv[nm.lowercase()]
            if (ov != null) {
                val (fsbBytes, meta) = ov
                newRes.write(fsbBytes)
                mr["m_Offset"] = newOff
                mr["m_Size"] = fsbBytes.size.toLong()
                tt["m_Channels"] = meta.first
                tt["m_Frequency"] = meta.second
                tt["m_BitsPerSample"] = 16
                tt["m_Length"] = meta.third
                tt["m_CompressionFormat"] = 0 // PCM
                reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
                matched++
            } else {
                val safeEnd = minOf(oldRes.size, curOff + curSz)
                val safeStart = minOf(safeEnd, maxOf(0, curOff))
                newRes.write(oldRes, safeStart, safeEnd - safeStart)
                mr["m_Offset"] = newOff
                mr["m_Size"] = (safeEnd - safeStart).toLong()
                reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
            }
        }
        require(matched > 0) { "音频包中未找到要替换的语音: ${clipFsb5Overrides.keys}" }
        resNode.data = newRes.toByteArray()
        mainNode.data = rebuildSerializedFile(sf, reps)
        return pack(bundle)
    }

    /**
     * Retarget a LittleHero CV AssetBundle (e.g. 4 -> 1) and return (bundleBytes, containerAssetPaths).
     */
    fun retargetCvBundleBytes(
        srcBundleBytes: ByteArray,
        targetPlayerId: String,
        srcPlayerId: String,
    ): Pair<ByteArray, List<String>> {
        val bundle = unpack(srcBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("来源 CV 语音包缺少 AssetBundle 对象")
        val ob = sf.objectBytes(abObj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)

        val tBn = ModesTables.cvBundleName(targetPlayerId)
        val srcSeg = "/littlehero/$srcPlayerId/"
        val dstSeg = "/littlehero/$targetPlayerId/"
        val newPaths = ArrayList<String>()

        val (_, p1) = readAlignedString(ob, 0)
        val preloadCnt = le.getInt(p1)
        val preloadEnd = p1 + 4 + preloadCnt * 12
        val contCnt = le.getInt(preloadEnd)
        var pos = preloadEnd + 4

        val out = ByteArrayOutputStream(ob.size + 128)
        writeAlignedString(out, tBn)
        out.write(ob, p1, preloadEnd - p1)
        writeIntLE(out, contCnt)
        for (i in 0 until contCnt) {
            val (key, afterKey) = readAlignedString(ob, pos)
            val nk = key.replace(srcSeg, dstSeg, ignoreCase = true).lowercase()
            writeAlignedString(out, nk)
            out.write(ob, afterKey, 20)
            if (nk.endsWith(".wav") && nk !in newPaths) newPaths.add(nk)
            pos = afterKey + 20
        }
        if (pos + 28 <= ob.size) {
            out.write(ob, pos, 24)
            val (_, afterAbName) = readAlignedString(ob, pos + 24)
            writeAlignedString(out, tBn)
            if (afterAbName < ob.size) out.write(ob, afterAbName, ob.size - afterAbName)
        } else if (pos < ob.size) {
            out.write(ob, pos, ob.size - pos)
        }

        mainNode.data = rebuildSerializedFile(sf, mapOf(abObj.pathId to out.toByteArray()))
        renameCabArchive(bundle, salt = "cv:$targetPlayerId:$srcPlayerId")
        return pack(bundle) to newPaths
    }

    /**
     * Build a valid FMOD FSB5 PCM16 sound bank from signed 16-bit LE PCM frames.
     */
    fun buildPcm16Fsb5(pcmBytes: ByteArray, sampleRate: Int = 48000, channels: Int = 1): ByteArray {
        val ch = if (channels <= 1) 1 else 2
        val freqMap = mapOf(8000 to 1, 11000 to 2, 11025 to 3, 16000 to 4, 22050 to 5, 24000 to 6, 32000 to 7, 44100 to 8, 48000 to 9)
        val sr = if (sampleRate in freqMap) sampleRate else 48000
        val freqIdx = freqMap[sr]!!
        val chBits = if (ch == 1) 0L else 1L
        val numFrames = (pcmBytes.size / (2 * ch)).toLong()
        val sh = (freqIdx.toLong() shl 1) or (chBits shl 5) or (numFrames shl 34)
        val pad = (-pcmBytes.size) and 15
        val dataSize = pcmBytes.size + pad
        val md = java.security.MessageDigest.getInstance("MD5")
        md.update(pcmBytes, 0, minOf(4096, pcmBytes.size))
        val digest = md.digest()

        val hdr = ByteBuffer.allocate(60 + 8).order(ByteOrder.LITTLE_ENDIAN)
        hdr.put("FSB5".toByteArray(Charsets.US_ASCII))
        hdr.putInt(1) // version
        hdr.putInt(1) // numSamples
        hdr.putInt(8) // sampleHeadersSize
        hdr.putInt(0) // nameTableSize
        hdr.putInt(dataSize)
        hdr.putInt(2) // FMOD_SOUND_FORMAT_PCM16
        hdr.putInt(0) // zero
        hdr.putInt(0) // flags
        hdr.put(digest) // 16B hash
        hdr.put(ByteArray(8)) // 8B zero
        hdr.putLong(sh) // 8B sample header

        val out = ByteArrayOutputStream(68 + dataSize)
        out.write(hdr.array())
        out.write(pcmBytes)
        if (pad > 0) out.write(ByteArray(pad))
        return out.toByteArray()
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
        val encoded = encodeRgbaToTexFn(
            rgbaBytes,
            tex.width,
            tex.height,
            tex.textureFormat,
            astcQuality,
        )
        return writeEncodedTexture(bundle, sf, mainNode, tex, encoded)
    }

    /**
     * Replace the bundle's primary Texture2D with arbitrary new dimensions, name, and straight-alpha RGBA data,
     * resetting `.resS` cleanly to hold only the new encoded texture so size never bloats from old assets.
     */
    @Suppress("UNCHECKED_CAST")
    fun replaceTexture2DFull(
        bundle: Bundle,
        newName: String,
        width: Int,
        height: Int,
        straightRgba: ByteArray,
        targetTexFormat: Int = 49,
        astcQuality: Float = 10.0f,
    ): Map<Long, ByteArray> {
        require(width > 0 && height > 0) { "无效的纹理尺寸: ${width}x${height}" }
        require(straightRgba.size == width * height * 4) {
            "RGBA 缓冲长度不匹配: ${straightRgba.size} != ${width * height * 4}"
        }
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val texObj = sf.objects.firstOrNull { it.classId == CLASS_TEXTURE2D }
            ?: throw IllegalStateException("模板模型包中未找到 Texture2D 对象")
        val texRoot = types.getOrNull(texObj.typeId)?.rootNode
            ?: throw IllegalStateException("模板包 Texture2D 缺少 TypeTree")

        val texTree = UnityTypeTree.readObject(texRoot, sf.objectBytes(texObj))
        val encoded = encodeRgbaToTexFn(straightRgba, width, height, targetTexFormat, astcQuality)

        var resNode = bundle.findNodeBySuffix(".resS")
        if (resNode == null) {
            resNode = DirNode("${mainNode.name}.resS", 0, encoded)
            bundle.nodes.add(resNode)
        } else {
            resNode.data = encoded
        }

        texTree["m_Name"] = newName
        texTree["m_Width"] = width
        texTree["m_Height"] = height
        texTree["m_CompleteImageSize"] = encoded.size
        texTree["m_TextureFormat"] = targetTexFormat
        texTree["m_MipCount"] = 1
        texTree["image data"] = ByteArray(0)
        val sd = (texTree["m_StreamData"] as? MutableMap<String, Any?>) ?: LinkedHashMap<String, Any?>().also {
            texTree["m_StreamData"] = it
        }
        sd["offset"] = 0L
        sd["size"] = encoded.size
        sd["path"] = "archive:/${mainNode.name}/${resNode.name}"

        val newBytes = UnityTypeTree.writeObject(texRoot, texTree)
        mainNode.data = rebuildSerializedFile(sf, mapOf(texObj.pathId to newBytes))
        return mapOf(texObj.pathId to newBytes)
    }

    /**
     * Zero-Java-heap-spike variant of [replaceTexture2DFull]: encodes an Android ARGB_8888 [Bitmap]
     * directly from native memory via [NativeCodec.astcEncodeBitmap], preventing 256 MB ART heap OOMs
     * when compiling 8192x8192 ASTC_5x5 atlases on 512 MB heap Android devices.
     */
    @Suppress("UNCHECKED_CAST")
    fun replaceTexture2DFullFromBitmap(
        bundle: Bundle,
        newName: String,
        bitmap: Bitmap,
        targetTexFormat: Int = 49,
        astcQuality: Float = 10.0f,
    ): Map<Long, ByteArray> {
        val width = bitmap.width
        val height = bitmap.height
        require(width > 0 && height > 0) { "无效的纹理尺寸: ${width}x${height}" }
        val astc = NativeCodec.astcBlockSize(targetTexFormat)
        if (astc == null) {
            val rgba = ByteArray(width * height * 4)
            bitmap.copyPixelsToBuffer(ByteBuffer.wrap(rgba))
            if (bitmap.isPremultiplied) unpremultiplyRgbaInPlace(rgba)
            return replaceTexture2DFull(bundle, newName, width, height, rgba, targetTexFormat, astcQuality)
        }

        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val texObj = sf.objects.firstOrNull { it.classId == CLASS_TEXTURE2D }
            ?: throw IllegalStateException("模板模型包中未找到 Texture2D 对象")
        val texRoot = types.getOrNull(texObj.typeId)?.rootNode
            ?: throw IllegalStateException("模板包 Texture2D 缺少 TypeTree")

        val texTree = UnityTypeTree.readObject(texRoot, sf.objectBytes(texObj))
        val encoded = NativeCodec.astcEncodeBitmap(
            bitmap = bitmap,
            blockW = astc.first,
            blockH = astc.second,
            quality = astcQuality,
            flipVertical = true,
            unpremultiplyAlpha = bitmap.isPremultiplied,
        )

        var resNode = bundle.findNodeBySuffix(".resS")
        if (resNode == null) {
            resNode = DirNode("${mainNode.name}.resS", 0, encoded)
            bundle.nodes.add(resNode)
        } else {
            resNode.data = encoded
        }

        texTree["m_Name"] = newName
        texTree["m_Width"] = width
        texTree["m_Height"] = height
        texTree["m_CompleteImageSize"] = encoded.size
        texTree["m_TextureFormat"] = targetTexFormat
        texTree["m_MipCount"] = 1
        texTree["image data"] = ByteArray(0)
        val sd = (texTree["m_StreamData"] as? MutableMap<String, Any?>) ?: LinkedHashMap<String, Any?>().also {
            texTree["m_StreamData"] = it
        }
        sd["offset"] = 0L
        sd["size"] = encoded.size
        sd["path"] = "archive:/${mainNode.name}/${resNode.name}"

        val newBytes = UnityTypeTree.writeObject(texRoot, texTree)
        mainNode.data = rebuildSerializedFile(sf, mapOf(texObj.pathId to newBytes))
        return mapOf(texObj.pathId to newBytes)
    }

    /**
     * Rewrite Sprite & SwfClipAsset & SwfClipController inside a template FTRuntime bundle in a single rebuild pass.
     */
    @Suppress("UNCHECKED_CAST")
    fun rewriteFTRuntimeClipObjects(
        bundle: Bundle,
        stem: String,
        atlasSize: Int,
        fps: Float,
        sequences: List<Map<String, Any?>>,
        initialSequenceName: String,
    ) {
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val replacements = LinkedHashMap<Long, ByteArray>()

        for (obj in sf.objects) {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            when (obj.classId) {
                CLASS_SPRITE -> {
                    val sp = UnityTypeTree.readObject(root, sf.objectBytes(obj))
                    sp["m_Name"] = "swf_${stem}._Atlas_"
                    val rect = (sp["m_Rect"] as? MutableMap<String, Any?>) ?: LinkedHashMap<String, Any?>().also {
                        sp["m_Rect"] = it
                    }
                    rect["x"] = 0.0f
                    rect["y"] = 0.0f
                    rect["width"] = atlasSize.toFloat()
                    rect["height"] = atlasSize.toFloat()
                    replacements[obj.pathId] = UnityTypeTree.writeObject(root, sp)
                }
                CLASS_MONO_BEHAVIOUR -> {
                    val hasSeq = root.children.any { it.name == "Sequences" }
                    val hasCtrl = root.children.any { it.name == "_sequence" } && root.children.any { it.name == "_clip" }
                    if (!hasSeq && !hasCtrl) continue
                    val mb = UnityTypeTree.readObject(root, sf.objectBytes(obj))
                    if (hasSeq) {
                        mb["m_Name"] = "swf_${stem}.pet"
                        mb["Name"] = "pet"
                        mb["FrameRate"] = fps
                        mb["Sequences"] = sequences
                        replacements[obj.pathId] = UnityTypeTree.writeObject(root, mb)
                    } else if (hasCtrl) {
                        mb["_sequence"] = initialSequenceName
                        mb["_currentFrame"] = 0
                        replacements[obj.pathId] = UnityTypeTree.writeObject(root, mb)
                    }
                }
            }
        }
        require(replacements.isNotEmpty()) { "模板包中未找到可重写的 SwfClipAsset 对象" }
        mainNode.data = rebuildSerializedFile(sf, replacements)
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
     * Rewrite single-asset AssetBundle.m_Container (e.g. virtual VideoClip bundle) so ALL distinct paths
     * in `newAssetPathsLower` point to the exact same embedded asset (zero extra bytes).
     */
    fun rewriteAssetBundleContainerPaths(
        bundle: Bundle,
        newAssetPathsLower: List<String>,
        newBundleName: String? = null,
    ) {
        val paths = newAssetPathsLower.map { it.lowercase() }.filter { it.isNotBlank() }.distinct()
        require(paths.isNotEmpty()) { "至少需要一个容器资源路径" }
        if (paths.size == 1) {
            rewriteAssetBundleContainerPath(bundle, paths[0], newBundleName)
            return
        }
        val mainNode = bundle.mainSerializedNode()
        val sf = parseSerializedFile(mainNode.data)
        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("模型包中未找到 AssetBundle 主对象")
        val ob = sf.objectBytes(abObj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)

        val (origName, p1) = readAlignedString(ob, 0)
        val preloadCnt = le.getInt(p1)
        val preloadEnd = p1 + 4 + preloadCnt * 12
        val contCnt = le.getInt(preloadEnd)
        require(contCnt > 0) { "AssetBundle.m_Container 为空" }
        var pos = preloadEnd + 4
        var firstInfo: ByteArray? = null
        for (i in 0 until contCnt) {
            val (_, afterKey) = readAlignedString(ob, pos)
            if (firstInfo == null) firstInfo = ob.copyOfRange(afterKey, afterKey + 20)
            pos = afterKey + 20
        }
        val infoBytes = firstInfo!!

        val out = ByteArrayOutputStream(ob.size + paths.size * 80)
        writeAlignedString(out, newBundleName ?: origName)
        out.write(ob, p1, preloadEnd - p1)
        writeIntLE(out, paths.size)
        for (p in paths) {
            writeAlignedString(out, p)
            out.write(infoBytes)
        }
        if (newBundleName != null && pos + 28 <= ob.size) {
            out.write(ob, pos, 24)
            val (_, afterAbName) = readAlignedString(ob, pos + 24)
            writeAlignedString(out, newBundleName)
            if (afterAbName < ob.size) out.write(ob, afterAbName, ob.size - afterAbName)
        } else if (pos < ob.size) {
            out.write(ob, pos, ob.size - pos)
        }
        mainNode.data = rebuildSerializedFile(sf, mapOf(abObj.pathId to out.toByteArray()))
        renameCabArchive(bundle, salt = "${newBundleName ?: origName}:${paths.joinToString("|")}")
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
