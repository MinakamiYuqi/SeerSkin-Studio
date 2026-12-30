package com.minakami.seerskin.core

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.zip.Inflater
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Pure-Kotlin Flash .swf (FWS / CWS / ZWS-uncompressed header check) parser,
 * DefineShape/2/3/4 + DefineMorphShape/2 + DefineSprite + DisplayList + AVM2 DoABC hit/stop analyzer.
 * Zero Android dependencies so it runs natively under JVM unit tests as well as on-device.
 */
object SwfParser {

    val SEQ_LABELS: Map<String, String> = mapOf(
        "standby" to "待机",
        "attack" to "物攻",
        "sa" to "特攻",
        "cp" to "属性",
        "hited" to "受击",
        "appear" to "登场",
        "transform" to "变形",
        "transform1" to "变形 1",
        "transform2" to "变形 2",
        "win" to "胜利",
        "dead" to "阵亡",
    )

    val SEQ_ORDER: List<String> = listOf(
        "standby",
        "attack",
        "sa",
        "cp",
        "hited",
        "appear",
        "transform",
        "transform1",
        "transform2",
        "win",
        "dead",
    )

    val SEQ_ALIASES: Map<String, String> = mapOf(
        "standby" to "standby",
        "idle" to "standby",
        "await" to "standby",
        "wait" to "standby",
        "待机" to "standby",
        "attack" to "attack",
        "phy" to "attack",
        "phys" to "attack",
        "物攻" to "attack",
        "攻击" to "attack",
        "sa" to "sa",
        "spec" to "sa",
        "skill" to "sa",
        "特攻" to "sa",
        "必杀" to "sa",
        "cp" to "cp",
        "attr" to "cp",
        "buff" to "cp",
        "属性" to "cp",
        "hited" to "hited",
        "hit" to "hited",
        "hurt" to "hited",
        "受击" to "hited",
        "受伤" to "hited",
        "appear" to "appear",
        "enter" to "appear",
        "出场" to "appear",
        "登场" to "appear",
        "transform" to "transform",
        "变形" to "transform",
        "transform1" to "transform1",
        "transform2" to "transform2",
        "win" to "win",
        "胜利" to "win",
        "dead" to "dead",
        "阵亡" to "dead",
    )

    val BLEND_MAP: Map<Int, String> = mapOf(
        0 to "normal",
        1 to "normal",
        2 to "normal",
        3 to "multiply",
        4 to "screen",
        5 to "lighten",
        6 to "darken",
        7 to "normal",
        8 to "add",
        9 to "subtract",
        10 to "normal",
        11 to "normal",
        12 to "normal",
        13 to "overlay",
        14 to "hard-light",
    )

    fun canonSeqName(raw: String): String {
        val low = raw.trim().lowercase()
        return SEQ_ALIASES[low] ?: low
    }

    fun seqSortKey(name: String): Pair<Int, String> {
        val idx = SEQ_ORDER.indexOf(name)
        return (if (idx >= 0) idx else 100) to name
    }

    // ------------------------------------------------------------------
    // Core geometric & style models
    // ------------------------------------------------------------------
    data class SwfMatrix(
        val a: Float = 1f,
        val b: Float = 0f,
        val c: Float = 0f,
        val d: Float = 1f,
        val tx: Float = 0f, // pixels (twips / 20)
        val ty: Float = 0f,
    ) {
        fun mul(child: SwfMatrix): SwfMatrix = SwfMatrix(
            a = a * child.a + c * child.b,
            b = b * child.a + d * child.b,
            c = a * child.c + c * child.d,
            d = b * child.c + d * child.d,
            tx = a * child.tx + c * child.ty + tx,
            ty = b * child.tx + d * child.ty + ty,
        )

        fun apply(x: Float, y: Float): Pair<Float, Float> =
            (a * x + c * y + tx) to (b * x + d * y + ty)

        fun axisMaxScale(): Float = max(hypot(a, b), hypot(c, d))

        fun det(): Float = abs(a * d - b * c)

        companion object {
            val IDENTITY = SwfMatrix()
        }
    }

    data class SwfCxform(
        val mr: Float = 1f,
        val mg: Float = 1f,
        val mb: Float = 1f,
        val ma: Float = 1f,
        val ar: Int = 0,
        val ag: Int = 0,
        val ab: Int = 0,
        val aa: Int = 0,
    ) {
        fun mul(c: SwfCxform): SwfCxform = SwfCxform(
            mr = mr * c.mr,
            mg = mg * c.mg,
            mb = mb * c.mb,
            ma = ma * c.ma,
            ar = (ar + mr * c.ar).roundToInt(),
            ag = (ag + mg * c.ag).roundToInt(),
            ab = (ab + mb * c.ab).roundToInt(),
            aa = (aa + ma * c.aa).roundToInt(),
        )

        val isIdentity: Boolean
            get() = abs(mr - 1f) < 1e-3f && abs(mg - 1f) < 1e-3f &&
                abs(mb - 1f) < 1e-3f && abs(ma - 1f) < 1e-3f &&
                ar == 0 && ag == 0 && ab == 0 && aa == 0

        companion object {
            val IDENTITY = SwfCxform()
        }
    }

    data class GradStop(val ratio: Int, val argb: Int)

    sealed class FillStyle {
        data class Solid(val argb: Int) : FillStyle()
        data class Gradient(
            val isRadial: Boolean,
            val matrixTwips: SwfMatrix, // tx/ty in twips!
            val spreadMode: Int, // 0=pad, 1=reflect, 2=repeat
            val stops: List<GradStop>,
            val focalPoint: Float = 0f,
        ) : FillStyle()

        data class BitmapFill(
            val bitmapId: Int,
            val matrixTwips: SwfMatrix, // tx/ty in twips; unit in bitmap pixels * 20
            val repeat: Boolean,
            val smooth: Boolean,
        ) : FillStyle()
    }

    data class LineStyle(
        val widthTwips: Int,
        val argb: Int,
        val capStyle: Int = 0, // 0=round, 1=butt, 2=square
        val joinStyle: Int = 0, // 0=round, 1=bevel, 2=miter
        val miterLimit: Float = 3f,
        val noHScale: Boolean = false,
        val noVScale: Boolean = false,
        val fillStyle: FillStyle? = null,
    )

    data class ShapeEdge(
        val x0: Int,
        val y0: Int,
        val x1: Int,
        val y1: Int,
        val cx: Int,
        val cy: Int,
        val isCurve: Boolean,
        val fill0: Int,
        val fill1: Int,
        val line: Int,
    )

    data class ShapeLayer(
        val fills: List<FillStyle>, // 1-based indexed externally (index 0 in list = fillStyle 1)
        val lines: List<LineStyle>,
        val edges: List<ShapeEdge>,
    )

    data class ParsedShape(
        val cid: Int,
        val xminTwips: Int,
        val xmaxTwips: Int,
        val yminTwips: Int,
        val ymaxTwips: Int,
        val layers: List<ShapeLayer>,
    ) {
        val x0Px: Float get() = xminTwips / 20f
        val x1Px: Float get() = xmaxTwips / 20f
        val y0Px: Float get() = yminTwips / 20f
        val y1Px: Float get() = ymaxTwips / 20f
    }

    data class MorphFillPair(val start: FillStyle, val end: FillStyle)
    data class MorphLinePair(val start: LineStyle, val end: LineStyle)

    data class ParsedMorph(
        val cid: Int,
        val startBounds: IntArray, // xmin, xmax, ymin, ymax twips
        val endBounds: IntArray,
        val fillPairs: List<MorphFillPair>,
        val linePairs: List<MorphLinePair>,
        val startEdges: List<ShapeEdge>,
        val endEdges: List<ShapeEdge>, // only geometry/curves used in order alongside startEdges
    )

    sealed class ParsedBitmap {
        abstract val cid: Int

        data class Jpeg(
            override val cid: Int,
            val jpegBytes: ByteArray,
            val alphaZlib: ByteArray? = null,
            val jpegTables: ByteArray? = null,
        ) : ParsedBitmap()

        data class Lossless(
            override val cid: Int,
            val format: Int,
            val width: Int,
            val height: Int,
            val colorTableSizeMinus1: Int,
            val zlibData: ByteArray,
            val hasAlpha: Boolean,
        ) : ParsedBitmap()
    }

    sealed class SwfFilter {
        data class DropShadow(
            val argb: Int,
            val blurX: Float,
            val blurY: Float,
            val angle: Float,
            val distance: Float,
            val strength: Float,
            val inner: Boolean,
            val knockout: Boolean,
        ) : SwfFilter()

        data class Blur(val blurX: Float, val blurY: Float) : SwfFilter()

        data class Glow(
            val argb: Int,
            val blurX: Float,
            val blurY: Float,
            val strength: Float,
            val inner: Boolean,
            val knockout: Boolean,
        ) : SwfFilter()

        data class ColorMatrix(val matrix20: FloatArray) : SwfFilter()
    }

    data class PlaceCmd(
        val isRemove: Boolean,
        val depth: Int,
        val hasMove: Boolean = false,
        val hasChar: Boolean = false,
        val charId: Int? = null,
        val name: String = "",
        val matrix: SwfMatrix? = null,
        val cxform: SwfCxform? = null,
        val ratio: Int? = null,
        val clipDepth: Int? = null,
        val filters: List<SwfFilter>? = null,
        val blendMode: String? = null,
    )

    data class SpriteFrameInfo(
        val labels: List<String>,
        val places: List<PlaceCmd>,
        val sounds: List<Int>,
    )

    data class ParsedSprite(
        val cid: Int,
        val frameCount: Int,
        val frames: List<SpriteFrameInfo>,
    )

    data class SoundMeta(
        val cid: Int,
        val formatId: Int,
        val samples: Int,
        val byteLen: Int,
    )

    data class ParsedSwf(
        val sig: String,
        val version: Int,
        val fps: Float,
        val mainFrameCount: Int,
        val stageRectTwips: IntArray,
        val shapes: Map<Int, ParsedShape>,
        val morphs: Map<Int, ParsedMorph>,
        val sprites: Map<Int, ParsedSprite>,
        val bitmaps: Map<Int, ParsedBitmap>,
        val jpegTables: ByteArray?,
        val symbols: Map<Int, String>,
        val sounds: List<SoundMeta>,
        val mainFrames: List<SpriteFrameInfo>,
        val filterPlaceHits: Int,
        val abcBlocks: List<ByteArray>,
    )

    data class SeqMeta(
        val name: String,
        val rawLabel: String,
        val label: String,
        val cid: Int,
        val rawCid: Int,
        val frameCount: Int,
        val symbolName: String,
        val anchorFrame: Int,
        val hitFrames: List<Int>,
    )

    data class SwfInspectResult(
        val filename: String,
        val defaultName: String,
        val sig: String,
        val version: Int,
        val fps: Float,
        val stageWidthPx: Float,
        val stageHeightPx: Float,
        val mainFrameCount: Int,
        val totalFrames: Int,
        val shapeCount: Int,
        val morphCount: Int,
        val bitmapCount: Int,
        val filterCount: Int,
        val soundCount: Int,
        val isBitmapHeavy: Boolean,
        val isVectorFriendly: Boolean,
        val remasterHint: String,
        val sequences: List<SeqMeta>,
        val stopCids: Set<Int>,
        val hitMap: Map<String, List<Int>>,
        val swf: ParsedSwf,
    )

    // ------------------------------------------------------------------
    // Bit & Byte Readers
    // ------------------------------------------------------------------
    class SwfBitReader(private val data: ByteArray, var pos: Int = 0) {
        private var bitBuf = 0
        private var bitCnt = 0

        fun align() {
            bitBuf = 0
            bitCnt = 0
        }

        fun readUb(n: Int): Int {
            var k = n
            while (bitCnt < k) {
                if (pos >= data.size) return 0
                bitBuf = (bitBuf shl 8) or (data[pos].toInt() and 0xFF)
                pos++
                bitCnt += 8
            }
            bitCnt -= k
            val mask = if (k >= 32) -1 else ((1 shl k) - 1)
            return (bitBuf ushr bitCnt) and mask
        }

        fun readSb(n: Int): Int {
            if (n <= 0) return 0
            val v = readUb(n)
            val signBit = 1 shl (n - 1)
            return if ((v and signBit) != 0) v - (1 shl n) else v
        }

        fun readU8(): Int {
            align()
            return if (pos < data.size) (data[pos++].toInt() and 0xFF) else 0
        }

        fun readU16(): Int {
            align()
            if (pos + 2 > data.size) {
                pos = data.size
                return 0
            }
            val v = (data[pos].toInt() and 0xFF) or ((data[pos + 1].toInt() and 0xFF) shl 8)
            pos += 2
            return v
        }

        fun readS16(): Int {
            val u = readU16()
            return if ((u and 0x8000) != 0) u - 65536 else u
        }

        fun readU32(): Long {
            align()
            if (pos + 4 > data.size) {
                pos = data.size
                return 0L
            }
            val v = (data[pos].toLong() and 0xFF) or
                ((data[pos + 1].toLong() and 0xFF) shl 8) or
                ((data[pos + 2].toLong() and 0xFF) shl 16) or
                ((data[pos + 3].toLong() and 0xFF) shl 24)
            pos += 4
            return v
        }

        fun readRgb(): Int {
            val r = readU8()
            val g = readU8()
            val b = readU8()
            return (0xFF shl 24) or (r shl 16) or (g shl 8) or b
        }

        fun readRgba(): Int {
            val r = readU8()
            val g = readU8()
            val b = readU8()
            val a = readU8()
            return (a shl 24) or (r shl 16) or (g shl 8) or b
        }

        fun readRectTwips(): IntArray {
            align()
            val nb = readUb(5)
            val xmin = readSb(nb)
            val xmax = readSb(nb)
            val ymin = readSb(nb)
            val ymax = readSb(nb)
            align()
            return intArrayOf(xmin, xmax, ymin, ymax)
        }

        fun readMatrix(txyInTwips: Boolean = false): SwfMatrix {
            align()
            var a = 1f
            var d = 1f
            var b = 0f
            var c = 0f
            if (readUb(1) != 0) {
                val nb = readUb(5)
                a = readSb(nb) / 65536f
                d = readSb(nb) / 65536f
            }
            if (readUb(1) != 0) {
                val nb = readUb(5)
                b = readSb(nb) / 65536f
                c = readSb(nb) / 65536f
            }
            val nb = readUb(5)
            val txRaw = readSb(nb).toFloat()
            val tyRaw = readSb(nb).toFloat()
            align()
            return if (txyInTwips) {
                SwfMatrix(a, b, c, d, txRaw, tyRaw)
            } else {
                SwfMatrix(a, b, c, d, txRaw / 20f, tyRaw / 20f)
            }
        }

        fun readCxformAlpha(): SwfCxform {
            align()
            val hasAdd = readUb(1) != 0
            val hasMul = readUb(1) != 0
            val nb = readUb(4)
            var mr = 1f
            var mg = 1f
            var mb = 1f
            var ma = 1f
            var ar = 0
            var ag = 0
            var ab = 0
            var aa = 0
            if (hasMul) {
                mr = readSb(nb) / 256f
                mg = readSb(nb) / 256f
                mb = readSb(nb) / 256f
                ma = readSb(nb) / 256f
            }
            if (hasAdd) {
                ar = readSb(nb)
                ag = readSb(nb)
                ab = readSb(nb)
                aa = readSb(nb)
            }
            align()
            return SwfCxform(mr, mg, mb, ma, ar, ag, ab, aa)
        }
    }

    // ------------------------------------------------------------------
    // Top-level SWF parser
    // ------------------------------------------------------------------
    private data class RawTag(val tid: Int, val data: ByteArray)

    private fun inflateZlib(
        src: ByteArray,
        offset: Int = 0,
        len: Int = src.size - offset,
        expectedSize: Int = 0,
    ): ByteArray {
        val inf = Inflater()
        inf.setInput(src, offset, len)
        try {
            if (expectedSize in 16..(256 * 1024 * 1024)) {
                val direct = ByteArray(expectedSize)
                var pos = 0
                while (!inf.finished() && pos < expectedSize) {
                    val n = inf.inflate(direct, pos, expectedSize - pos)
                    if (n > 0) pos += n
                    else if (inf.needsInput() || inf.needsDictionary()) break
                }
                if (inf.finished()) {
                    return if (pos == expectedSize) direct else direct.copyOf(pos)
                }
                // Rare SWF where declared fileLength was slightly smaller than actual decompressed stream
                val out = ByteArrayOutputStream(expectedSize + 65536)
                out.write(direct, 0, pos)
                val buf = ByteArray(16384)
                while (!inf.finished()) {
                    val n = inf.inflate(buf)
                    if (n > 0) out.write(buf, 0, n)
                    else if (inf.needsInput() || inf.needsDictionary()) break
                }
                return out.toByteArray()
            }
            val out = ByteArrayOutputStream(max(1024, len * 2))
            val buf = ByteArray(16384)
            while (!inf.finished()) {
                val n = inf.inflate(buf)
                if (n > 0) {
                    out.write(buf, 0, n)
                } else {
                    if (inf.needsInput() || inf.needsDictionary()) break
                }
            }
            return out.toByteArray()
        } finally {
            inf.end()
        }
    }

    private inline fun forEachTag(
        buf: ByteArray,
        startPos: Int,
        endPos: Int = buf.size,
        block: (tid: Int, td: ByteArray) -> Unit,
    ) {
        var pos = startPos
        while (pos + 2 <= endPos) {
            val t = (buf[pos].toInt() and 0xFF) or ((buf[pos + 1].toInt() and 0xFF) shl 8)
            pos += 2
            val tid = t ushr 6
            var tlen = t and 0x3F
            if (tlen == 0x3F) {
                if (pos + 4 > endPos) break
                tlen = (buf[pos].toInt() and 0xFF) or
                    ((buf[pos + 1].toInt() and 0xFF) shl 8) or
                    ((buf[pos + 2].toInt() and 0xFF) shl 16) or
                    ((buf[pos + 3].toInt() and 0xFF) shl 24)
                pos += 4
            }
            if (tlen < 0 || pos + tlen > endPos) break
            val td = buf.copyOfRange(pos, pos + tlen)
            pos += tlen
            block(tid, td)
            if (tid == 0) break
        }
    }

    private fun readTagStream(buf: ByteArray, startPos: Int, endPos: Int = buf.size): List<RawTag> {
        val out = ArrayList<RawTag>()
        var pos = startPos
        while (pos + 2 <= endPos) {
            val t = (buf[pos].toInt() and 0xFF) or ((buf[pos + 1].toInt() and 0xFF) shl 8)
            pos += 2
            val tid = t ushr 6
            var tlen = t and 0x3F
            if (tlen == 0x3F) {
                if (pos + 4 > endPos) break
                tlen = (buf[pos].toInt() and 0xFF) or
                    ((buf[pos + 1].toInt() and 0xFF) shl 8) or
                    ((buf[pos + 2].toInt() and 0xFF) shl 16) or
                    ((buf[pos + 3].toInt() and 0xFF) shl 24)
                pos += 4
            }
            if (tlen < 0 || pos + tlen > endPos) break
            val td = buf.copyOfRange(pos, pos + tlen)
            pos += tlen
            out.add(RawTag(tid, td))
            if (tid == 0) break
        }
        return out
    }

    fun parseSwf(raw: ByteArray): ParsedSwf {
        require(raw.size >= 12) { "文件过小，不是有效的 SWF 文件" }
        val sig = String(raw, 0, 3, Charsets.US_ASCII)
        val ver = raw[3].toInt() and 0xFF
        val declaredFileLen = ((raw[4].toInt() and 0xFF) or
            ((raw[5].toInt() and 0xFF) shl 8) or
            ((raw[6].toInt() and 0xFF) shl 16) or
            ((raw[7].toInt() and 0xFF) shl 24))
        val expectedBodyLen = (declaredFileLen - 8).coerceAtLeast(0)
        val body: ByteArray = when (sig) {
            "FWS" -> raw.copyOfRange(8, raw.size)
            "CWS" -> inflateZlib(raw, 8, raw.size - 8, expectedSize = expectedBodyLen)
            "ZWS" -> throw IllegalArgumentException("暂不支持 LZMA 压缩 ZWS，请先用电脑版另存或转换")
            else -> throw IllegalArgumentException("不支持的 SWF 文件头：$sig")
        }

        val br = SwfBitReader(body, 0)
        val stageRect = br.readRectTwips()
        val fpsFixed = br.readU16()
        val fps = if (fpsFixed > 0) (fpsFixed / 256f) else 24f
        val mainFc = br.readU16()

        val shapes = LinkedHashMap<Int, ParsedShape>()
        val morphs = LinkedHashMap<Int, ParsedMorph>()
        val sprites = LinkedHashMap<Int, ParsedSprite>()
        val bitmaps = LinkedHashMap<Int, ParsedBitmap>()
        val symbols = LinkedHashMap<Int, String>()
        val sounds = ArrayList<SoundMeta>()
        val abcBlocks = ArrayList<ByteArray>()
        var jpegTables: ByteArray? = null

        val mainFrames = ArrayList<SpriteFrameInfo>()
        var curLabels = ArrayList<String>()
        var curPlaces = ArrayList<PlaceCmd>()
        var curSounds = ArrayList<Int>()
        var filterHits = 0

        forEachTag(body, br.pos) { tid, td ->
            when (tid) {
                8 -> { // JPEGTables
                    jpegTables = td
                }
                6 -> { // DefineBits
                    if (td.size >= 2) {
                        val cid = u16LE(td, 0)
                        bitmaps[cid] = ParsedBitmap.Jpeg(
                            cid = cid,
                            jpegBytes = td.copyOfRange(2, td.size),
                            jpegTables = jpegTables,
                        )
                    }
                }
                21 -> { // DefineBitsJPEG2
                    if (td.size >= 2) {
                        val cid = u16LE(td, 0)
                        bitmaps[cid] = ParsedBitmap.Jpeg(
                            cid = cid,
                            jpegBytes = td.copyOfRange(2, td.size),
                        )
                    }
                }
                35, 90 -> { // DefineBitsJPEG3 / DefineBitsJPEG4
                    if (td.size >= 6) {
                        val cid = u16LE(td, 0)
                        val alphaOff = u32LE(td, 2).toInt()
                        val headerSkip = if (tid == 90) 8 else 6
                        val endJpeg = min(td.size, headerSkip + alphaOff)
                        if (endJpeg > headerSkip) {
                            val jpegB = td.copyOfRange(headerSkip, endJpeg)
                            val alphaB = if (endJpeg < td.size) td.copyOfRange(endJpeg, td.size) else null
                            bitmaps[cid] = ParsedBitmap.Jpeg(cid, jpegB, alphaB)
                        }
                    }
                }
                20, 36 -> { // DefineBitsLossless / DefineBitsLossless2
                    if (td.size >= 7) {
                        val cid = u16LE(td, 0)
                        val fmt = td[2].toInt() and 0xFF
                        val w = u16LE(td, 3)
                        val h = u16LE(td, 5)
                        val (ctSz, zStart) = if (fmt == 3 && td.size >= 8) {
                            (td[7].toInt() and 0xFF) to 8
                        } else {
                            0 to 7
                        }
                        if (zStart < td.size) {
                            bitmaps[cid] = ParsedBitmap.Lossless(
                                cid = cid,
                                format = fmt,
                                width = w,
                                height = h,
                                colorTableSizeMinus1 = ctSz,
                                zlibData = td.copyOfRange(zStart, td.size),
                                hasAlpha = tid == 36,
                            )
                        }
                    }
                }
                2, 22, 32, 83 -> {
                    val sh = parseDefineShape(tid, td)
                    if (sh != null) shapes[sh.cid] = sh
                }
                46, 84 -> {
                    val mp = parseDefineMorphShape(tid, td)
                    if (mp != null) morphs[mp.cid] = mp
                }
                39 -> { // DefineSprite
                    if (td.size >= 4) {
                        val cid = u16LE(td, 0)
                        val fc = u16LE(td, 2)
                        val (sFrames, sFilterHits) = parseTimelineTags(td, 4)
                        filterHits += sFilterHits
                        sprites[cid] = ParsedSprite(cid, fc, sFrames)
                    }
                }
                76 -> { // SymbolClass
                    if (td.size >= 2) {
                        val cnt = u16LE(td, 0)
                        var p = 2
                        for (i in 0 until cnt) {
                            if (p + 2 > td.size) break
                            val cid = u16LE(td, p); p += 2
                            val nul = indexOfZero(td, p)
                            val nm = if (nul >= 0) String(td, p, nul - p, Charsets.UTF_8).trim() else ""
                            p = if (nul >= 0) nul + 1 else td.size
                            if (nm.isNotEmpty()) symbols[cid] = nm
                        }
                    }
                }
                82 -> { // DoABC
                    abcBlocks.add(td)
                }
                14 -> { // DefineSound
                    if (td.size >= 7) {
                        val sid = u16LE(td, 0)
                        val fmtId = (td[2].toInt() ushr 4) and 0x0F
                        val sampleCnt = u32LE(td, 3).toInt()
                        sounds.add(SoundMeta(sid, fmtId, sampleCnt, td.size))
                    }
                }
                43 -> { // FrameLabel
                    val lbl = readCStr(td, 0).trim()
                    if (lbl.isNotEmpty()) curLabels.add(lbl)
                }
                26, 70 -> {
                    val cmd = parsePlaceObject(tid, td)
                    if (cmd != null) {
                        if (cmd.filters != null) filterHits++
                        curPlaces.add(cmd)
                    }
                }
                28 -> {
                    if (td.size >= 2) curPlaces.add(PlaceCmd(isRemove = true, depth = u16LE(td, 0)))
                }
                5 -> {
                    if (td.size >= 4) curPlaces.add(PlaceCmd(isRemove = true, depth = u16LE(td, 2)))
                }
                15 -> {
                    if (td.size >= 2) curSounds.add(u16LE(td, 0))
                }
                1 -> {
                    mainFrames.add(SpriteFrameInfo(curLabels, curPlaces, curSounds))
                    curLabels = ArrayList()
                    curPlaces = ArrayList()
                    curSounds = ArrayList()
                }
            }
        }
        if (curLabels.isNotEmpty() || curPlaces.isNotEmpty()) {
            mainFrames.add(SpriteFrameInfo(curLabels, curPlaces, curSounds))
        }

        // Back-link JPEG tables to DefineBits entries if JPEGTables appeared after them
        if (jpegTables != null && jpegTables!!.isNotEmpty()) {
            for ((cid, bmp) in bitmaps.entries.toList()) {
                if (bmp is ParsedBitmap.Jpeg && bmp.jpegTables == null && bmp.alphaZlib == null) {
                    // Only tag 6 uses JPEGTables; harmless check for missing SOI if needed
                    if (bmp.jpegBytes.size >= 2 && (bmp.jpegBytes[0] == 0xFF.toByte() && bmp.jpegBytes[1] == 0xD8.toByte())) {
                        bitmaps[cid] = bmp.copy(jpegTables = jpegTables)
                    }
                }
            }
        }

        return ParsedSwf(
            sig = sig,
            version = ver,
            fps = fps,
            mainFrameCount = mainFc,
            stageRectTwips = stageRect,
            shapes = shapes,
            morphs = morphs,
            sprites = sprites,
            bitmaps = bitmaps,
            jpegTables = jpegTables,
            symbols = symbols,
            sounds = sounds,
            mainFrames = mainFrames,
            filterPlaceHits = filterHits,
            abcBlocks = abcBlocks,
        )
    }

    private fun parseTimelineTags(buf: ByteArray, startPos: Int): Pair<List<SpriteFrameInfo>, Int> {
        val frames = ArrayList<SpriteFrameInfo>()
        var curLabels = ArrayList<String>()
        var curPlaces = ArrayList<PlaceCmd>()
        var curSounds = ArrayList<Int>()
        var filterHits = 0
        for (t in readTagStream(buf, startPos)) {
            val td = t.data
            when (t.tid) {
                43 -> {
                    val lbl = readCStr(td, 0).trim()
                    if (lbl.isNotEmpty()) curLabels.add(lbl)
                }
                26, 70 -> {
                    val cmd = parsePlaceObject(t.tid, td)
                    if (cmd != null) {
                        if (cmd.filters != null) filterHits++
                        curPlaces.add(cmd)
                    }
                }
                28 -> if (td.size >= 2) curPlaces.add(PlaceCmd(isRemove = true, depth = u16LE(td, 0)))
                5 -> if (td.size >= 4) curPlaces.add(PlaceCmd(isRemove = true, depth = u16LE(td, 2)))
                15 -> if (td.size >= 2) curSounds.add(u16LE(td, 0))
                1 -> {
                    frames.add(SpriteFrameInfo(curLabels, curPlaces, curSounds))
                    curLabels = ArrayList()
                    curPlaces = ArrayList()
                    curSounds = ArrayList()
                }
                0 -> break
            }
        }
        return frames to filterHits
    }

    private fun parseFilters(td: ByteArray, startPos: Int): Pair<List<SwfFilter>, Int> {
        if (startPos >= td.size) return emptyList<SwfFilter>() to startPos
        var p = startPos
        val nf = td[p++].toInt() and 0xFF
        val out = ArrayList<SwfFilter>(nf)
        for (i in 0 until nf) {
            if (p >= td.size) break
            val fid = td[p++].toInt() and 0xFF
            when {
                fid == 0 && p + 23 <= td.size -> { // DropShadow
                    val argb = rgbaBytes(td, p)
                    val bx = u32LE(td, p + 4) / 65536f
                    val by = u32LE(td, p + 8) / 65536f
                    val ang = u32LE(td, p + 12) / 65536f
                    val dist = u32LE(td, p + 16) / 65536f
                    val strength = u16LE(td, p + 20) / 256f
                    val flags = td[p + 22].toInt() and 0xFF
                    p += 23
                    out.add(
                        SwfFilter.DropShadow(
                            argb = argb,
                            blurX = bx,
                            blurY = by,
                            angle = ang,
                            distance = dist,
                            strength = strength,
                            inner = (flags and 0x80) != 0,
                            knockout = (flags and 0x40) != 0,
                        )
                    )
                }
                fid == 1 && p + 9 <= td.size -> { // Blur
                    val bx = u32LE(td, p) / 65536f
                    val by = u32LE(td, p + 4) / 65536f
                    p += 9
                    out.add(SwfFilter.Blur(bx, by))
                }
                fid == 2 && p + 15 <= td.size -> { // Glow
                    val argb = rgbaBytes(td, p)
                    val bx = u32LE(td, p + 4) / 65536f
                    val by = u32LE(td, p + 8) / 65536f
                    val strength = u16LE(td, p + 12) / 256f
                    val flags = td[p + 14].toInt() and 0xFF
                    p += 15
                    out.add(
                        SwfFilter.Glow(
                            argb = argb,
                            blurX = bx,
                            blurY = by,
                            strength = strength,
                            inner = (flags and 0x80) != 0,
                            knockout = (flags and 0x40) != 0,
                        )
                    )
                }
                fid == 3 && p + 27 <= td.size -> p += 27 // Bevel
                (fid == 4 || fid == 7) && p < td.size -> {
                    val nc = td[p].toInt() and 0xFF
                    p += 1 + nc * 5 + 19
                }
                fid == 5 && p + 2 <= td.size -> {
                    val mx = td[p].toInt() and 0xFF
                    val my = td[p + 1].toInt() and 0xFF
                    p += 2 + 8 + mx * my * 4 + 5
                }
                fid == 6 && p + 80 <= td.size -> { // ColorMatrix
                    val bb = ByteBuffer.wrap(td, p, 80).order(ByteOrder.LITTLE_ENDIAN)
                    val mat = FloatArray(20) { bb.float }
                    p += 80
                    out.add(SwfFilter.ColorMatrix(mat))
                }
                else -> break
            }
        }
        return out to p
    }

    private fun parsePlaceObject(tid: Int, td: ByteArray): PlaceCmd? {
        if (td.isEmpty()) return null
        val f1: Int
        val f2: Int
        var p: Int
        if (tid == 26) {
            f1 = td[0].toInt() and 0xFF
            f2 = 0
            p = 1
        } else {
            if (td.size < 2) return null
            f1 = td[0].toInt() and 0xFF
            f2 = td[1].toInt() and 0xFF
            p = 2
        }
        if (p + 2 > td.size) return null
        val depth = u16LE(td, p); p += 2

        if (tid == 70 && ((f2 and 0x08) != 0 || ((f2 and 0x10) != 0 && (f1 and 0x02) != 0))) {
            val nul = indexOfZero(td, p)
            p = if (nul >= 0) nul + 1 else td.size
        }

        val hasMove = (f1 and 0x01) != 0
        val hasChar = (f1 and 0x02) != 0
        var charId: Int? = null
        if (hasChar && p + 2 <= td.size) {
            charId = u16LE(td, p)
            p += 2
        }

        val br = SwfBitReader(td, p)
        val matrix = if ((f1 and 0x04) != 0) br.readMatrix() else null
        val cxform = if ((f1 and 0x08) != 0) br.readCxformAlpha() else null
        p = br.pos

        var ratio: Int? = null
        if ((f1 and 0x10) != 0 && p + 2 <= td.size) {
            ratio = u16LE(td, p); p += 2
        }

        var instName = ""
        if ((f1 and 0x20) != 0) {
            val nul = indexOfZero(td, p)
            if (nul >= 0) {
                instName = String(td, p, nul - p, Charsets.UTF_8)
                p = nul + 1
            } else {
                p = td.size
            }
        }

        var clipDepth: Int? = null
        if ((f1 and 0x40) != 0 && p + 2 <= td.size) {
            clipDepth = u16LE(td, p); p += 2
        }

        var filters: List<SwfFilter>? = null
        var blend: String? = null
        if (tid == 70) {
            if ((f2 and 0x01) != 0) {
                val (fl, np) = parseFilters(td, p)
                filters = fl
                p = np
            }
            if ((f2 and 0x02) != 0 && p < td.size) {
                blend = BLEND_MAP[td[p++].toInt() and 0xFF] ?: "normal"
            }
            if ((f2 and 0x04) != 0 && p < td.size) p++
        }

        return PlaceCmd(
            isRemove = false,
            depth = depth,
            hasMove = hasMove,
            hasChar = hasChar,
            charId = charId,
            name = instName,
            matrix = matrix,
            cxform = cxform,
            ratio = ratio,
            clipDepth = clipDepth,
            filters = filters,
            blendMode = blend,
        )
    }

    // ------------------------------------------------------------------
    // DefineShape 1/2/3/4 & DefineMorphShape 1/2 parser
    // ------------------------------------------------------------------
    private fun readFillStyle(br: SwfBitReader, hasAlpha: Boolean, shapeVer: Int): FillStyle {
        val type = br.readU8()
        return when (type) {
            0x00 -> FillStyle.Solid(if (hasAlpha) br.readRgba() else br.readRgb())
            0x10, 0x12, 0x13 -> {
                val gradMat = br.readMatrix(txyInTwips = true)
                br.align()
                val header = br.readU8()
                val spread = (header ushr 6) and 0x03
                val count = header and 0x0F
                val stops = ArrayList<GradStop>(count)
                for (i in 0 until count) {
                    val ratio = br.readU8()
                    val col = if (hasAlpha) br.readRgba() else br.readRgb()
                    stops.add(GradStop(ratio, col))
                }
                val focal = if (type == 0x13) (br.readS16() / 256f).coerceIn(-0.98f, 0.98f) else 0f
                FillStyle.Gradient(
                    isRadial = (type == 0x12 || type == 0x13),
                    matrixTwips = gradMat,
                    spreadMode = spread,
                    stops = stops,
                    focalPoint = focal,
                )
            }
            0x40, 0x41, 0x42, 0x43 -> {
                val bmpId = br.readU16()
                val bmpMat = br.readMatrix(txyInTwips = true)
                FillStyle.BitmapFill(
                    bitmapId = bmpId,
                    matrixTwips = bmpMat,
                    repeat = (type == 0x40 || type == 0x42),
                    smooth = (type == 0x40 || type == 0x41),
                )
            }
            else -> {
                // Unknown fill style fallback
                FillStyle.Solid(0)
            }
        }
    }

    private fun readFillStyleArray(br: SwfBitReader, allowExtended: Boolean, hasAlpha: Boolean, shapeVer: Int): List<FillStyle> {
        var count = br.readU8()
        if (allowExtended && count == 0xFF) count = br.readU16()
        val out = ArrayList<FillStyle>(count)
        for (i in 0 until count) {
            out.add(readFillStyle(br, hasAlpha, shapeVer))
        }
        return out
    }

    private fun readLineStyleArray(br: SwfBitReader, allowExtended: Boolean, hasAlpha: Boolean, shapeVer: Int): List<LineStyle> {
        var count = br.readU8()
        if (allowExtended && count == 0xFF) count = br.readU16()
        val out = ArrayList<LineStyle>(count)
        for (i in 0 until count) {
            if (shapeVer >= 4) {
                val w = br.readU16()
                val startCap = br.readUb(2)
                val join = br.readUb(2)
                val hasFill = br.readUb(1) != 0
                val noHScale = br.readUb(1) != 0
                val noVScale = br.readUb(1) != 0
                val pixelHint = br.readUb(1) != 0
                br.readUb(5) // reserved
                val noClose = br.readUb(1) != 0
                val endCap = br.readUb(2)
                br.align()
                val miter = if (join == 2) (br.readU16() / 256f) else 3f
                val col: Int
                val fs: FillStyle?
                if (!hasFill) {
                    col = br.readRgba()
                    fs = null
                } else {
                    col = 0
                    fs = readFillStyle(br, hasAlpha = true, shapeVer = shapeVer)
                }
                val _unused = pixelHint || noClose
                out.add(
                    LineStyle(
                        widthTwips = w,
                        argb = col,
                        capStyle = startCap,
                        joinStyle = join,
                        miterLimit = miter,
                        noHScale = noHScale,
                        noVScale = noVScale,
                        fillStyle = fs,
                    )
                )
            } else {
                val w = br.readU16()
                val col = if (hasAlpha) br.readRgba() else br.readRgb()
                out.add(LineStyle(widthTwips = w, argb = col))
            }
        }
        return out
    }

    private fun parseShapeRecords(
        br: SwfBitReader,
        initFills: List<FillStyle>,
        initLines: List<LineStyle>,
        allowExtended: Boolean,
        hasAlpha: Boolean,
        shapeVer: Int,
        allowNewStyles: Boolean,
    ): List<ShapeLayer> {
        val layers = ArrayList<ShapeLayer>()
        var curFills = initFills
        var curLines = initLines
        var curEdges = ArrayList<ShapeEdge>()

        br.align()
        var numFillBits = br.readUb(4)
        var numLineBits = br.readUb(4)
        var penX = 0
        var penY = 0
        var f0 = 0
        var f1 = 0
        var ls = 0

        while (true) {
            val isEdge = br.readUb(1) != 0
            if (!isEdge) {
                val stateNewStyles = br.readUb(1) != 0
                val stateLineStyle = br.readUb(1) != 0
                val stateFillStyle1 = br.readUb(1) != 0
                val stateFillStyle0 = br.readUb(1) != 0
                val stateMoveTo = br.readUb(1) != 0
                if (!stateNewStyles && !stateLineStyle && !stateFillStyle1 && !stateFillStyle0 && !stateMoveTo) {
                    break // EndShapeRecord
                }
                if (stateMoveTo) {
                    val mvBits = br.readUb(5)
                    penX = br.readSb(mvBits)
                    penY = br.readSb(mvBits)
                }
                if (stateFillStyle0) f0 = br.readUb(numFillBits)
                if (stateFillStyle1) f1 = br.readUb(numFillBits)
                if (stateLineStyle) ls = br.readUb(numLineBits)
                if (stateNewStyles && allowNewStyles) {
                    if (curEdges.isNotEmpty()) {
                        layers.add(ShapeLayer(curFills, curLines, curEdges))
                        curEdges = ArrayList()
                    }
                    br.align()
                    curFills = readFillStyleArray(br, allowExtended, hasAlpha, shapeVer)
                    curLines = readLineStyleArray(br, allowExtended, hasAlpha, shapeVer)
                    numFillBits = br.readUb(4)
                    numLineBits = br.readUb(4)
                    // SWF Spec: FillStyle0/1 & LineStyle reset per new style table only if changed in record, keep 0 base if needed
                }
            } else {
                val straight = br.readUb(1) != 0
                val numBits = br.readUb(4) + 2
                if (straight) {
                    val general = br.readUb(1) != 0
                    val dx: Int
                    val dy: Int
                    if (general) {
                        dx = br.readSb(numBits)
                        dy = br.readSb(numBits)
                    } else {
                        val vertical = br.readUb(1) != 0
                        if (vertical) {
                            dx = 0
                            dy = br.readSb(numBits)
                        } else {
                            dx = br.readSb(numBits)
                            dy = 0
                        }
                    }
                    val nx = penX + dx
                    val ny = penY + dy
                    curEdges.add(ShapeEdge(penX, penY, nx, ny, 0, 0, false, f0, f1, ls))
                    penX = nx
                    penY = ny
                } else {
                    val cdx = br.readSb(numBits)
                    val cdy = br.readSb(numBits)
                    val adx = br.readSb(numBits)
                    val ady = br.readSb(numBits)
                    val cx = penX + cdx
                    val cy = penY + cdy
                    val nx = cx + adx
                    val ny = cy + ady
                    curEdges.add(ShapeEdge(penX, penY, nx, ny, cx, cy, true, f0, f1, ls))
                    penX = nx
                    penY = ny
                }
            }
        }
        if (curEdges.isNotEmpty() || layers.isEmpty()) {
            layers.add(ShapeLayer(curFills, curLines, curEdges))
        }
        return layers
    }

    private fun parseDefineShape(tid: Int, td: ByteArray): ParsedShape? {
        if (td.size < 6) return null
        val shapeVer = when (tid) {
            2 -> 1
            22 -> 2
            32 -> 3
            else -> 4
        }
        val cid = u16LE(td, 0)
        val br = SwfBitReader(td, 2)
        val bounds = br.readRectTwips()
        if (shapeVer >= 4) {
            br.readRectTwips() // EdgeBounds
            br.readU8() // flags
        }
        val hasAlpha = shapeVer >= 3
        val allowExt = shapeVer >= 2
        val fills = readFillStyleArray(br, allowExt, hasAlpha, shapeVer)
        val lines = readLineStyleArray(br, allowExt, hasAlpha, shapeVer)
        val layers = parseShapeRecords(br, fills, lines, allowExt, hasAlpha, shapeVer, allowNewStyles = true)
        return ParsedShape(
            cid = cid,
            xminTwips = bounds[0],
            xmaxTwips = bounds[1],
            yminTwips = bounds[2],
            ymaxTwips = bounds[3],
            layers = layers,
        )
    }

    private fun parseMorphFillStyle(br: SwfBitReader): MorphFillPair {
        val type = br.readU8()
        return when (type) {
            0x00 -> {
                val sc = br.readRgba()
                val ec = br.readRgba()
                MorphFillPair(FillStyle.Solid(sc), FillStyle.Solid(ec))
            }
            0x10, 0x12, 0x13 -> {
                val sm = br.readMatrix(txyInTwips = true)
                val em = br.readMatrix(txyInTwips = true)
                val count = br.readU8() // SWF spec: NumGradients u8
                val sStops = ArrayList<GradStop>(count)
                val eStops = ArrayList<GradStop>(count)
                for (i in 0 until count) {
                    val sr = br.readU8()
                    val sc = br.readRgba()
                    val er = br.readU8()
                    val ec = br.readRgba()
                    sStops.add(GradStop(sr, sc))
                    eStops.add(GradStop(er, ec))
                }
                val isRad = (type == 0x12 || type == 0x13)
                val sFocal = if (type == 0x13) (br.readS16() / 256f).coerceIn(-0.98f, 0.98f) else 0f
                val eFocal = if (type == 0x13) (br.readS16() / 256f).coerceIn(-0.98f, 0.98f) else 0f
                MorphFillPair(
                    FillStyle.Gradient(isRad, sm, 0, sStops, sFocal),
                    FillStyle.Gradient(isRad, em, 0, eStops, eFocal),
                )
            }
            0x40, 0x41, 0x42, 0x43 -> {
                val bmpId = br.readU16()
                val sm = br.readMatrix(txyInTwips = true)
                val em = br.readMatrix(txyInTwips = true)
                val rep = (type == 0x40 || type == 0x42)
                val smooth = (type == 0x40 || type == 0x41)
                MorphFillPair(
                    FillStyle.BitmapFill(bmpId, sm, rep, smooth),
                    FillStyle.BitmapFill(bmpId, em, rep, smooth),
                )
            }
            else -> MorphFillPair(FillStyle.Solid(0), FillStyle.Solid(0))
        }
    }

    private fun parseDefineMorphShape(tid: Int, td: ByteArray): ParsedMorph? {
        if (td.size < 10) return null
        val isV2 = tid == 84
        val cid = u16LE(td, 0)
        val br = SwfBitReader(td, 2)
        val sb = br.readRectTwips()
        val eb = br.readRectTwips()
        if (isV2) {
            br.readRectTwips() // StartEdgeBounds
            br.readRectTwips() // EndEdgeBounds
            br.readU8() // flags
        }
        val offsetFromAfter = br.readU32().toInt()
        val endEdgesPos = br.pos + offsetFromAfter

        var fCnt = br.readU8()
        if (fCnt == 0xFF) fCnt = br.readU16()
        val fillPairs = ArrayList<MorphFillPair>(fCnt)
        for (i in 0 until fCnt) fillPairs.add(parseMorphFillStyle(br))

        var lCnt = br.readU8()
        if (lCnt == 0xFF) lCnt = br.readU16()
        val linePairs = ArrayList<MorphLinePair>(lCnt)
        for (i in 0 until lCnt) {
            val sw = br.readU16()
            val ew = br.readU16()
            if (isV2) {
                val sc = br.readUb(2)
                val j = br.readUb(2)
                val hasFill = br.readUb(1) != 0
                val nh = br.readUb(1) != 0
                val nv = br.readUb(1) != 0
                br.readUb(6)
                br.readUb(3)
                br.align()
                val miter = if (j == 2) (br.readU16() / 256f) else 3f
                if (!hasFill) {
                    val scol = br.readRgba()
                    val ecol = br.readRgba()
                    linePairs.add(
                        MorphLinePair(
                            LineStyle(sw, scol, sc, j, miter, nh, nv),
                            LineStyle(ew, ecol, sc, j, miter, nh, nv),
                        )
                    )
                } else {
                    val fp = parseMorphFillStyle(br)
                    linePairs.add(
                        MorphLinePair(
                            LineStyle(sw, 0, sc, j, miter, nh, nv, fp.start),
                            LineStyle(ew, 0, sc, j, miter, nh, nv, fp.end),
                        )
                    )
                }
            } else {
                val scol = br.readRgba()
                val ecol = br.readRgba()
                linePairs.add(MorphLinePair(LineStyle(sw, scol), LineStyle(ew, ecol)))
            }
        }

        val startLayers = parseShapeRecords(
            br, fillPairs.map { it.start }, linePairs.map { it.start },
            allowExtended = true, hasAlpha = true, shapeVer = if (isV2) 4 else 3, allowNewStyles = false,
        )
        val endEdges: List<ShapeEdge> = if (endEdgesPos in 0 until td.size) {
            val ebr = SwfBitReader(td, endEdgesPos)
            parseShapeRecords(
                ebr, fillPairs.map { it.end }, linePairs.map { it.end },
                allowExtended = true, hasAlpha = true, shapeVer = if (isV2) 4 else 3, allowNewStyles = false,
            ).firstOrNull()?.edges.orEmpty()
        } else {
            emptyList()
        }

        return ParsedMorph(
            cid = cid,
            startBounds = sb,
            endBounds = eb,
            fillPairs = fillPairs,
            linePairs = linePairs,
            startEdges = startLayers.firstOrNull()?.edges.orEmpty(),
            endEdges = endEdges,
        )
    }

    fun interpolateMorphShape(morph: ParsedMorph, ratio: Int): ParsedShape {
        val t = (ratio.coerceIn(0, 65535)) / 65535f
        val omt = 1f - t
        fun lerpI(a: Int, b: Int) = (a * omt + b * t).roundToInt()
        fun lerpF(a: Float, b: Float) = a * omt + b * t
        fun lerpArgb(c0: Int, c1: Int): Int {
            val a = lerpI((c0 ushr 24) and 0xFF, (c1 ushr 24) and 0xFF).coerceIn(0, 255)
            val r = lerpI((c0 ushr 16) and 0xFF, (c1 ushr 16) and 0xFF).coerceIn(0, 255)
            val g = lerpI((c0 ushr 8) and 0xFF, (c1 ushr 8) and 0xFF).coerceIn(0, 255)
            val b = lerpI(c0 and 0xFF, c1 and 0xFF).coerceIn(0, 255)
            return (a shl 24) or (r shl 16) or (g shl 8) or b
        }
        fun lerpMat(m0: SwfMatrix, m1: SwfMatrix) = SwfMatrix(
            lerpF(m0.a, m1.a), lerpF(m0.b, m1.b), lerpF(m0.c, m1.c),
            lerpF(m0.d, m1.d), lerpF(m0.tx, m1.tx), lerpF(m0.ty, m1.ty),
        )
        fun lerpFill(a: FillStyle, b: FillStyle): FillStyle = when {
            a is FillStyle.Solid && b is FillStyle.Solid -> FillStyle.Solid(lerpArgb(a.argb, b.argb))
            a is FillStyle.Gradient && b is FillStyle.Gradient -> {
                val n = min(a.stops.size, b.stops.size)
                val stops = (0 until n).map { idx ->
                    GradStop(
                        lerpI(a.stops[idx].ratio, b.stops[idx].ratio).coerceIn(0, 255),
                        lerpArgb(a.stops[idx].argb, b.stops[idx].argb),
                    )
                }
                FillStyle.Gradient(a.isRadial, lerpMat(a.matrixTwips, b.matrixTwips), a.spreadMode, stops, lerpF(a.focalPoint, b.focalPoint))
            }
            a is FillStyle.BitmapFill && b is FillStyle.BitmapFill ->
                FillStyle.BitmapFill(a.bitmapId, lerpMat(a.matrixTwips, b.matrixTwips), a.repeat, a.smooth)
            else -> a
        }

        val fills = morph.fillPairs.map { lerpFill(it.start, it.end) }
        val lines = morph.linePairs.map { (s, e) ->
            LineStyle(
                widthTwips = lerpI(s.widthTwips, e.widthTwips),
                argb = lerpArgb(s.argb, e.argb),
                capStyle = s.capStyle,
                joinStyle = s.joinStyle,
                miterLimit = s.miterLimit,
                noHScale = s.noHScale,
                noVScale = s.noVScale,
                fillStyle = if (s.fillStyle != null && e.fillStyle != null) lerpFill(s.fillStyle, e.fillStyle) else s.fillStyle,
            )
        }

        val sEdges = morph.startEdges
        val eEdges = morph.endEdges
        val outEdges = ArrayList<ShapeEdge>(sEdges.size)
        for (i in sEdges.indices) {
            val se = sEdges[i]
            val ee = eEdges.getOrNull(i)
            if (ee == null) {
                outEdges.add(se)
            } else {
                val isCurv = se.isCurve || ee.isCurve
                val scx = if (se.isCurve) se.cx else (se.x0 + se.x1) / 2
                val scy = if (se.isCurve) se.cy else (se.y0 + se.y1) / 2
                val ecx = if (ee.isCurve) ee.cx else (ee.x0 + ee.x1) / 2
                val ecy = if (ee.isCurve) ee.cy else (ee.y0 + ee.y1) / 2
                outEdges.add(
                    ShapeEdge(
                        x0 = lerpI(se.x0, ee.x0),
                        y0 = lerpI(se.y0, ee.y0),
                        x1 = lerpI(se.x1, ee.x1),
                        y1 = lerpI(se.y1, ee.y1),
                        cx = lerpI(scx, ecx),
                        cy = lerpI(scy, ecy),
                        isCurve = isCurv,
                        fill0 = se.fill0,
                        fill1 = se.fill1,
                        line = se.line,
                    )
                )
            }
        }

        return ParsedShape(
            cid = morph.cid,
            xminTwips = min(morph.startBounds[0], morph.endBounds[0]) - 80,
            xmaxTwips = max(morph.startBounds[1], morph.endBounds[1]) + 80,
            yminTwips = min(morph.startBounds[2], morph.endBounds[2]) - 80,
            ymaxTwips = max(morph.startBounds[3], morph.endBounds[3]) + 80,
            layers = listOf(ShapeLayer(fills, lines, outEdges)),
        )
    }

    // ------------------------------------------------------------------
    // Binary AVM2 DoABC Analyzer (no external FFDec needed!)
    // ------------------------------------------------------------------
    private class AbcReader(private val buf: ByteArray, var pos: Int = 0) {
        fun u8(): Int = if (pos < buf.size) (buf[pos++].toInt() and 0xFF) else 0
        fun u16(): Int {
            val b0 = u8(); val b1 = u8()
            return b0 or (b1 shl 8)
        }
        fun s24(): Int {
            val b0 = u8(); val b1 = u8(); val b2 = u8()
            val v = b0 or (b1 shl 8) or (b2 shl 16)
            return if ((v and 0x800000) != 0) v - 0x1000000 else v
        }
        fun u30(): Int {
            var res = 0
            var shift = 0
            for (i in 0 until 5) {
                val b = u8()
                res = res or ((b and 0x7F) shl shift)
                if ((b and 0x80) == 0) break
                shift += 7
            }
            return res
        }
        fun s32(): Int = u30()
        fun strBytes(len: Int): String {
            val safe = min(len, max(0, buf.size - pos))
            val s = String(buf, pos, safe, Charsets.UTF_8)
            pos += safe
            return s
        }
    }

    fun analyzeDoAbcMetadata(
        swf: ParsedSwf,
        sequences: List<SeqMeta>,
    ): Pair<Map<String, List<Int>>, Set<Int>> {
        val hitMap = LinkedHashMap<String, List<Int>>()
        val stopCids = LinkedHashSet<Int>()

        val cidToSeq = LinkedHashMap<Int, SeqMeta>()
        val symToSeq = LinkedHashMap<String, SeqMeta>()
        for (s in sequences) {
            if (s.cid > 0) cidToSeq[s.cid] = s
            if (s.rawCid > 0) cidToSeq[s.rawCid] = s
            if (s.symbolName.isNotEmpty()) {
                symToSeq[s.symbolName] = s
                symToSeq[s.symbolName.substringAfterLast('.')] = s
            }
        }
        val symToCid = LinkedHashMap<String, Int>()
        for ((cid, sn) in swf.symbols) {
            if (sn.isNotEmpty()) {
                symToCid[sn] = cid
                symToCid[sn.substringAfterLast('.')] = cid
            }
        }

        val unmatchedHits = ArrayList<Pair<Int, List<Int>>>() // (scriptMaxFrame, hitFrames)

        for (tagData in swf.abcBlocks) {
            try {
                var p = 4 // skip DoABC2 flags (UI32)
                while (p < tagData.size && tagData[p] != 0.toByte()) p++
                p++ // NUL of name
                if (p + 4 > tagData.size) continue
                val r = AbcReader(tagData, p + 4) // skip minor + major

                // Ints
                val intCnt = r.u30()
                val ints = IntArray(max(1, intCnt))
                for (i in 1 until intCnt) ints[i] = r.s32()

                // Uints
                val uintCnt = r.u30()
                for (i in 1 until uintCnt) r.u30()

                // Doubles
                val dblCnt = r.u30()
                r.pos += max(0, dblCnt - 1) * 8

                // Strings
                val strCnt = r.u30()
                val strings = ArrayList<String>(max(1, strCnt)).apply { add("") }
                for (i in 1 until strCnt) {
                    val slen = r.u30()
                    strings.add(r.strBytes(slen))
                }

                // Namespaces
                val nsCnt = r.u30()
                val nsNames = ArrayList<String>(max(1, nsCnt)).apply { add("") }
                for (i in 1 until nsCnt) {
                    r.u8() // kind
                    val ni = r.u30()
                    nsNames.add(strings.getOrElse(ni) { "" })
                }

                // NS sets
                val nssCnt = r.u30()
                for (i in 1 until nssCnt) {
                    val c = r.u30()
                    repeat(c) { r.u30() }
                }

                // Multinames
                val mnCnt = r.u30()
                val multinames = ArrayList<String>(max(1, mnCnt)).apply { add("") }
                for (i in 1 until mnCnt) {
                    val kind = r.u8()
                    when (kind) {
                        0x07, 0x0D -> {
                            val nsi = r.u30()
                            val nmi = r.u30()
                            val ns = nsNames.getOrElse(nsi) { "" }
                            val nm = strings.getOrElse(nmi) { "" }
                            multinames.add(if (ns.isNotEmpty()) "$ns.$nm" else nm)
                        }
                        0x0F, 0x10 -> {
                            val nmi = r.u30()
                            multinames.add(strings.getOrElse(nmi) { "" })
                        }
                        0x11, 0x12 -> multinames.add("")
                        0x09, 0x0E -> {
                            val nmi = r.u30()
                            r.u30()
                            multinames.add(strings.getOrElse(nmi) { "" })
                        }
                        0x1B, 0x1C -> {
                            r.u30()
                            multinames.add("")
                        }
                        0x1D -> {
                            r.u30()
                            val pc = r.u30()
                            repeat(pc) { r.u30() }
                            multinames.add("")
                        }
                        else -> multinames.add("")
                    }
                }

                // Methods
                val methodCnt = r.u30()
                for (i in 0 until methodCnt) {
                    val paramCnt = r.u30()
                    r.u30() // return_type
                    repeat(paramCnt) { r.u30() }
                    r.u30() // name
                    val flags = r.u8()
                    if ((flags and 0x08) != 0) {
                        val optCnt = r.u30()
                        repeat(optCnt) {
                            r.u30()
                            r.u8()
                        }
                    }
                    if ((flags and 0x80) != 0) {
                        repeat(paramCnt) { r.u30() }
                    }
                }

                // Metadata
                val mdCnt = r.u30()
                for (i in 0 until mdCnt) {
                    r.u30()
                    val ic = r.u30()
                    repeat(ic) {
                        r.u30(); r.u30()
                    }
                }

                fun skipAndReadMethodTraits(): List<Pair<String, Int>> {
                    val tc = r.u30()
                    val res = ArrayList<Pair<String, Int>>()
                    for (t in 0 until tc) {
                        val ni = r.u30()
                        val kind = r.u8()
                        val tk = kind and 0x0F
                        val nm = multinames.getOrElse(ni) { "" }
                        when (tk) {
                            0, 6 -> {
                                r.u30(); r.u30()
                                val vi = r.u30()
                                if (vi != 0) r.u8()
                            }
                            1, 2, 3 -> {
                                r.u30()
                                val mi = r.u30()
                                res.add(nm to mi)
                            }
                            4, 5 -> {
                                r.u30(); r.u30()
                            }
                        }
                        if ((kind and 0x40) != 0) {
                            val mc = r.u30()
                            repeat(mc) { r.u30() }
                        }
                    }
                    return res
                }

                // Classes
                val clsCnt = r.u30()
                data class AbcClass(val name: String, val iinit: Int, val traits: List<Pair<String, Int>>)
                val classes = ArrayList<AbcClass>(clsCnt)
                for (i in 0 until clsCnt) {
                    val ni = r.u30()
                    r.u30() // super
                    val fl = r.u8()
                    if ((fl and 0x08) != 0) r.u30()
                    val ic = r.u30()
                    repeat(ic) { r.u30() }
                    val iinit = r.u30()
                    val traits = skipAndReadMethodTraits()
                    classes.add(AbcClass(multinames.getOrElse(ni) { "" }, iinit, traits))
                }
                for (i in 0 until clsCnt) {
                    r.u30()
                    skipAndReadMethodTraits()
                }
                val scrCnt = r.u30()
                for (i in 0 until scrCnt) {
                    r.u30()
                    skipAndReadMethodTraits()
                }

                // Method bodies
                val bodyCnt = r.u30()
                val bodies = HashMap<Int, ByteArray>(bodyCnt)
                for (i in 0 until bodyCnt) {
                    val mi = r.u30()
                    r.u30(); r.u30(); r.u30(); r.u30()
                    val clen = r.u30()
                    val code = if (clen > 0 && r.pos + clen <= tagData.size) {
                        tagData.copyOfRange(r.pos, r.pos + clen).also { r.pos += clen }
                    } else {
                        r.pos = min(tagData.size, r.pos + max(0, clen))
                        ByteArray(0)
                    }
                    val ec = r.u30()
                    repeat(ec) { repeat(5) { r.u30() } }
                    skipAndReadMethodTraits()
                    bodies[mi] = code
                }

                val hitMnIdx = HashSet<Int>()
                val stopMnIdx = HashSet<Int>()
                for (i in multinames.indices) {
                    val m = multinames[i]
                    val short = m.substringAfterLast('.')
                    if (short == "hit" || short == "action_hit") hitMnIdx.add(i)
                    if (short == "stop") stopMnIdx.add(i)
                }

                for (cls in classes) {
                    val shortCls = cls.name.substringAfterLast('.')
                    val symCid = symToCid[cls.name] ?: symToCid[shortCls]

                    var hasStop = false
                    var maxFrameNum = 0
                    val hitFrames = ArrayList<Int>()
                    val afsMap = HashMap<String, MutableList<Int>>() // fnName -> 0-based frame indices
                    var maxAfsFrame = 0

                    // Parse addFrameScript(...) calls inside constructor (iinit) if available
                    val initCode = bodies[cls.iinit]
                    if (initCode != null && initCode.isNotEmpty()) {
                        scanAddFrameScript(initCode, ints, multinames, afsMap)
                        for (list in afsMap.values) {
                            for (fi in list) {
                                if (fi + 1 > maxAfsFrame) maxAfsFrame = fi + 1
                            }
                        }
                    }

                    for ((tnm, mi) in cls.traits) {
                        val code = bodies[mi] ?: continue
                        val shortFn = tnm.substringAfterLast('.')
                        val res = scanFrameMethodOpcodes(code, hitMnIdx, stopMnIdx)
                        if (res.second) hasStop = true

                        val fnNum = shortFn.removePrefix("frame").toIntOrNull()
                        if (fnNum != null && fnNum > maxFrameNum) maxFrameNum = fnNum

                        if (res.first) {
                            val mapped = afsMap[shortFn]
                            if (mapped != null && mapped.isNotEmpty()) {
                                for (fi in mapped) if (fi >= 0 && fi !in hitFrames) hitFrames.add(fi)
                            } else if (fnNum != null && fnNum >= 1) {
                                val fi = fnNum - 1
                                if (fi !in hitFrames) hitFrames.add(fi)
                            }
                        }
                    }

                    if (hasStop && symCid != null) {
                        stopCids.add(symCid)
                    }

                    if (hitFrames.isNotEmpty()) {
                        val matched = (if (symCid != null) cidToSeq[symCid] else null)
                            ?: symToSeq[cls.name]
                            ?: symToSeq[shortCls]
                        if (matched != null) {
                            val valid = hitFrames.filter { it in 0 until matched.frameCount }.sorted()
                            if (valid.isNotEmpty()) hitMap[matched.name] = valid
                        } else {
                            val scriptMax = max(maxFrameNum, maxAfsFrame)
                            if (scriptMax > 0) unmatchedHits.add(scriptMax to hitFrames.sorted())
                        }
                    }
                }
            } catch (_: Throwable) {
                // Resilient to non-standard DoABC blocks
            }
        }

        // Pass 2: match anonymous `_pid_fla.Timeline_N` classes uniquely by frameCount
        if (unmatchedHits.isNotEmpty()) {
            for (tol in 0..1) {
                for ((scriptMaxF, rawHits) in unmatchedHits) {
                    val cands = sequences.filter {
                        it.name != "standby" &&
                            it.name !in hitMap &&
                            abs(it.frameCount - scriptMaxF) <= tol
                    }
                    if (cands.size == 1) {
                        val s = cands[0]
                        val valid = rawHits.filter { it in 0 until s.frameCount }.sorted()
                        if (valid.isNotEmpty()) hitMap[s.name] = valid
                    }
                }
            }
        }

        return hitMap to stopCids
    }

    private fun scanFrameMethodOpcodes(
        code: ByteArray,
        hitMnIdx: Set<Int>,
        stopMnIdx: Set<Int>,
    ): Pair<Boolean, Boolean> {
        var hasHit = false
        var hasStop = false
        val r = AbcReader(code, 0)
        while (r.pos < code.size) {
            val op = r.u8()
            when (op) {
                // 0-operand opcodes
                0x01, 0x02, 0x03, 0x08, 0x20, 0x21, 0x22, 0x23, 0x26, 0x27, 0x28, 0x29, 0x2A, 0x2B,
                0x30, 0x47, 0x48, 0x5A, 0x64, 0x65, 0x70, 0x71, 0x72, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78,
                0x80, 0x82, 0x85, 0x87, 0x8F, 0x90, 0x91, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97,
                0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7, 0xA8, 0xA9, 0xAA, 0xAB, 0xAC, 0xAD, 0xAE, 0xAF,
                0xB0, 0xB1, 0xB2, 0xB3, 0xB4,
                0xC0, 0xC1, 0xC2, 0xC3, 0xC4, 0xC5, 0xC6, 0xC7,
                0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xF1 -> Unit
                // 1 u8 operand
                0x04, 0x1D, 0x24 -> r.u8()
                // 1 s24 branch
                0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A -> {
                    r.s24()
                }
                // lookupswitch
                0x1B -> {
                    r.s24()
                    val n = r.u30()
                    repeat(n + 1) { r.s24() }
                }
                // 1 u30 operand
                0x05, 0x06, 0x09, 0x25, 0x2C, 0x2D, 0x2E, 0x2F, 0x31, 0x40, 0x41, 0x42,
                0x53, 0x55, 0x56, 0x57, 0x58, 0x5B, 0x5C, 0x5D, 0x5E, 0x5F,
                0x60, 0x62, 0x66, 0x67, 0x6A, 0x6B, 0x6C, 0x6D, 0x6E, 0x6F,
                0x7A, 0x81, 0x83, 0x86, 0x88, 0x89, 0xB5, 0xB6, 0xF0, 0xF2 -> {
                    val idx = r.u30()
                    if (op == 0x5E && idx in hitMnIdx) hasHit = true // setproperty/find
                    if (op == 0x5D && idx in stopMnIdx) hasStop = true
                }
                // setproperty / setlex / initproperty (u30 multiname)
                0x61, 0x63, 0x68, 0x69 -> {
                    val idx = r.u30()
                    if (idx in hitMnIdx) hasHit = true
                }
                // 2 u30 operands
                0x43, 0x44, 0x45, 0x46, 0x49, 0x4A, 0x4B, 0x4C, 0x4E, 0x4F,
                0x50, 0x51, 0x52, 0x54, 0x59 -> {
                    val idx = r.u30()
                    r.u30()
                    if ((op == 0x4F || op == 0x46) && idx in stopMnIdx) hasStop = true
                }
                // debug
                0xEF -> {
                    r.u8(); r.u30(); r.u8(); r.u30()
                }
                else -> break
            }
        }
        return hasHit to hasStop
    }

    private fun scanAddFrameScript(
        code: ByteArray,
        ints: IntArray,
        multinames: List<String>,
        outMap: MutableMap<String, MutableList<Int>>,
    ) {
        val stack = ArrayList<Any?>()
        val r = AbcReader(code, 0)
        while (r.pos < code.size) {
            val op = r.u8()
            when (op) {
                0x24 -> stack.add(r.u8()) // pushbyte
                0x25 -> stack.add(r.u30()) // pushshort
                0x2D -> stack.add(ints.getOrElse(r.u30()) { 0 }) // pushint
                0x66, 0x60, 0x5E, 0x5D -> {
                    val idx = r.u30()
                    val mn = multinames.getOrElse(idx) { "" }
                    if (op == 0x66 || op == 0x60) {
                        stack.add(mn.substringAfterLast('.'))
                    }
                }
                0x4F, 0x46 -> {
                    val idx = r.u30()
                    val argc = r.u30()
                    val mn = multinames.getOrElse(idx) { "" }.substringAfterLast('.')
                    if (mn == "addFrameScript" && argc >= 2 && stack.size >= argc) {
                        val base = stack.size - argc
                        var i = 0
                        while (i + 1 < argc) {
                            val fr = (stack[base + i] as? Number)?.toInt()
                            val fn = stack[base + i + 1] as? String
                            if (fr != null && fn != null && fr >= 0) {
                                outMap.getOrPut(fn) { ArrayList() }.add(fr)
                            }
                            i += 2
                        }
                    }
                    repeat(min(argc, stack.size)) { stack.removeAt(stack.size - 1) }
                }
                0x30, 0xD0 -> Unit
                0x49, 0x47 -> break
                else -> {
                    // Best-effort skip unknown opcodes in iinit safely
                    when (op) {
                        0x01, 0x02, 0x03, 0x08, 0x20, 0x21, 0x22, 0x23, 0x26, 0x27, 0x28, 0x29, 0x2A, 0x2B,
                        0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7 -> Unit
                        0x04, 0x1D -> r.u8()
                        0x0C, 0x0D, 0x0E, 0x0F, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A -> r.s24()
                        0x05, 0x06, 0x09, 0x2C, 0x2E, 0x2F, 0x31, 0x40, 0x41, 0x42, 0x55, 0x56, 0x57, 0x58,
                        0x5B, 0x5C, 0x5F, 0x61, 0x62, 0x63, 0x67, 0x68, 0x69, 0x6A, 0x6B, 0x6C, 0x6D, 0x6E, 0x6F,
                        0x80, 0x81, 0x83, 0x86, 0x88 -> r.u30()
                        0x43, 0x44, 0x45, 0x4A, 0x4B, 0x4C, 0x4E, 0x50, 0x51, 0x52, 0x54, 0x59 -> { r.u30(); r.u30() }
                        else -> break
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------------
    // Sequence discovery & DisplayList timeline expansion
    // ------------------------------------------------------------------
    private fun unwrapSeqSprite(cid: Int, sprites: Map<Int, ParsedSprite>): Int {
        val seen = HashSet<Int>()
        var cur = cid
        while (cur in sprites && seen.add(cur)) {
            val sp = sprites[cur] ?: break
            if (sp.frameCount == 1 && sp.frames.size == 1) {
                val childSprites = sp.frames[0].places
                    .mapNotNull { it.charId }
                    .filter { it in sprites }
                if (childSprites.size == 1) {
                    cur = childSprites[0]
                    continue
                }
            }
            break
        }
        return cur
    }

    private fun countPlacedSpriteOccurrences(
        frames: List<SpriteFrameInfo>,
        sprites: Map<Int, ParsedSprite>,
        targetCid: Int,
    ): List<Int> {
        val hits = ArrayList<Int>()
        for (fi in frames.indices) {
            for (p in frames[fi].places) {
                val pcid = p.charId ?: continue
                if (pcid == targetCid) {
                    hits.add(fi); break
                }
                val sub = sprites[pcid]
                if (sub != null && sub.frames.take(2).any { sfr -> sfr.places.any { it.charId == targetCid } }) {
                    hits.add(fi); break
                }
            }
        }
        return hits
    }

    fun inspectSwf(
        rawBytes: ByteArray,
        filename: String,
        sourceMode: String = "local",
    ): SwfInspectResult {
        val swf = parseSwf(rawBytes)
        var petCid: Int? = null
        for ((cid, nm) in swf.symbols) {
            val low = nm.lowercase()
            if (cid in swf.sprites && (low == "pet" || low.endsWith(".pet"))) {
                petCid = cid
                break
            }
        }

        var ctrlFrames: List<SpriteFrameInfo> = emptyList()
        if (petCid != null) {
            ctrlFrames = swf.sprites[petCid]?.frames.orEmpty()
        } else {
            var bestScore = 0
            for ((cid, sp) in swf.sprites) {
                val matched = HashSet<String>()
                for (fr in sp.frames) {
                    for (lb in fr.labels) {
                        val c = canonSeqName(lb)
                        if (c in SEQ_LABELS) matched.add(c)
                    }
                }
                if (matched.size > bestScore) {
                    bestScore = matched.size
                    petCid = cid
                    ctrlFrames = sp.frames
                }
            }
            if (petCid == null || bestScore < 2) {
                ctrlFrames = swf.mainFrames
            }
        }

        data class RawSeq(
            val name: String,
            val rawLabel: String,
            val cid: Int,
            val rawCid: Int,
            val frameCount: Int,
            val symbolName: String,
        )

        val rawSeqMap = LinkedHashMap<String, RawSeq>()
        for (fr in ctrlFrames) {
            if (fr.labels.isEmpty()) continue
            val spPlaces = fr.places.mapNotNull { it.charId }.filter { it in swf.sprites }
            if (spPlaces.isEmpty()) continue
            val rawLbl = fr.labels[0]
            val seqName = canonSeqName(rawLbl)
            val rawCid = spPlaces[0]
            val targetCid = unwrapSeqSprite(rawCid, swf.sprites)
            val sp = swf.sprites[targetCid] ?: continue
            if (seqName !in rawSeqMap) {
                rawSeqMap[seqName] = RawSeq(
                    name = seqName,
                    rawLabel = rawLbl,
                    cid = targetCid,
                    rawCid = rawCid,
                    frameCount = max(sp.frameCount, sp.frames.size),
                    symbolName = swf.symbols[targetCid] ?: swf.symbols[rawCid] ?: "",
                )
            }
        }

        if (rawSeqMap.isEmpty()) {
            for ((cid, nm) in swf.symbols) {
                val sp = swf.sprites[cid] ?: continue
                if (sp.frameCount > 1) {
                    val canon = canonSeqName(nm.substringAfterLast('.'))
                    if (canon !in rawSeqMap) {
                        rawSeqMap[canon] = RawSeq(
                            name = canon,
                            rawLabel = nm,
                            cid = cid,
                            rawCid = cid,
                            frameCount = max(sp.frameCount, sp.frames.size),
                            symbolName = nm,
                        )
                    }
                }
            }
        }

        require(rawSeqMap.isNotEmpty()) { "未在 SWF 中识别到任何可导出的动作时间轴 Sprite" }

        var standbyCid: Int? = rawSeqMap["standby"]?.cid
        if (standbyCid == null) {
            val freq = HashMap<Int, Int>()
            for (rs in rawSeqMap.values) {
                val frs = swf.sprites[rs.cid]?.frames ?: continue
                if (frs.isEmpty()) continue
                val cands = if (rs.name == "appear") listOf(frs.last(), frs.first()) else listOf(frs.first())
                for (cfr in cands) {
                    for (pl in cfr.places) {
                        val pcid = pl.charId ?: continue
                        if (pcid in swf.sprites) freq[pcid] = (freq[pcid] ?: 0) + 1
                    }
                }
            }
            if (freq.isNotEmpty()) {
                standbyCid = freq.entries.maxWithOrNull(compareBy({ it.value }, { swf.sprites[it.key]?.frameCount ?: 0 }))?.key
                if (standbyCid != null) {
                    val sp = swf.sprites[standbyCid]!!
                    rawSeqMap["standby"] = RawSeq(
                        name = "standby",
                        rawLabel = "standby(auto)",
                        cid = standbyCid,
                        rawCid = standbyCid,
                        frameCount = max(sp.frameCount, sp.frames.size),
                        symbolName = swf.symbols[standbyCid] ?: "",
                    )
                }
            }
        }

        val prelimSeqs = rawSeqMap.values.map { rs ->
            val frs = swf.sprites[rs.cid]?.frames.orEmpty()
            var anchor = 0
            if (standbyCid != null && rs.cid != standbyCid && frs.isNotEmpty()) {
                val sbFrames = countPlacedSpriteOccurrences(frs, swf.sprites, standbyCid)
                if (sbFrames.isNotEmpty()) {
                    anchor = if (rs.name == "appear" && sbFrames.last() == frs.size - 1) -1 else sbFrames.first()
                }
            }
            SeqMeta(
                name = rs.name,
                rawLabel = rs.rawLabel,
                label = SEQ_LABELS[rs.name] ?: rs.rawLabel,
                cid = rs.cid,
                rawCid = rs.rawCid,
                frameCount = rs.frameCount,
                symbolName = rs.symbolName,
                anchorFrame = anchor,
                hitFrames = emptyList(),
            )
        }.sortedWith(compareBy({ if (it.name == "standby") 0 else 1 }, { seqSortKey(it.name).first }, { it.name }))

        val (asHits, stopCids) = analyzeDoAbcMetadata(swf, prelimSeqs)
        val hitMap = LinkedHashMap<String, List<Int>>()
        val finalSeqs = prelimSeqs.map { s ->
            val hits = when {
                s.name in asHits -> asHits[s.name]!!
                s.name in setOf("attack", "sa", "cp") && s.frameCount >= 4 -> listOf((s.frameCount * 0.55).roundToInt())
                else -> emptyList()
            }
            hitMap[s.name] = hits
            s.copy(hitFrames = hits)
        }

        val bmpCount = swf.bitmaps.size
        val shpCount = swf.shapes.size
        val morphCount = swf.morphs.size
        val isBitmapHeavy = bmpCount >= 20 && rawBytes.size >= 4 * 1024 * 1024 && bmpCount >= max(8, shpCount / 4)
        val isVectorFriendly = (shpCount + morphCount) > 0 && !isBitmapHeavy
        val remasterHint = when {
            isBitmapHeavy && sourceMode == "official" ->
                "检测到内含 $bmpCount 张位图且体积 ${(rawBytes.size / (1024f * 1024f)).let { "%.1f".format(it) }} MB，属于后期位图反压 SWF（非纯矢量），建议直接使用 Unity 原生包。"
            swf.filterPlaceHits > 0 ->
                "检测到 ${swf.filterPlaceHits} 处 Flash 发光/模糊滤镜，手机端 Skia 矢量引擎将自动局部烘焙缓存并按小件倍率提倍。"
            (shpCount + morphCount) > 0 ->
                "纯正 Flash 矢量部件（$shpCount 个矢量件" + (if (morphCount > 0) " + $morphCount 个变形" else "") + "），支持最高 8K 超清无损导出。"
            else -> "已识别动作时间轴。"
        }

        val defaultName = filename.substringBeforeLast('.').trim().ifEmpty { "swf_custom" }
        val stW = (swf.stageRectTwips[1] - swf.stageRectTwips[0]) / 20f
        val stH = (swf.stageRectTwips[3] - swf.stageRectTwips[2]) / 20f

        return SwfInspectResult(
            filename = filename,
            defaultName = defaultName,
            sig = swf.sig,
            version = swf.version,
            fps = swf.fps,
            stageWidthPx = stW,
            stageHeightPx = stH,
            mainFrameCount = swf.mainFrameCount,
            totalFrames = finalSeqs.sumOf { it.frameCount },
            shapeCount = shpCount,
            morphCount = morphCount,
            bitmapCount = bmpCount,
            filterCount = swf.filterPlaceHits,
            soundCount = swf.sounds.size,
            isBitmapHeavy = isBitmapHeavy,
            isVectorFriendly = isVectorFriendly,
            remasterHint = remasterHint,
            sequences = finalSeqs,
            stopCids = stopCids,
            hitMap = hitMap,
            swf = swf,
        )
    }

    // ------------------------------------------------------------------
    // DisplayList simulation & recursive timeline expansion
    // ------------------------------------------------------------------
    private class DisplayInst(var cid: Int) {
        var matrix: SwfMatrix = SwfMatrix.IDENTITY
        var cxform: SwfCxform = SwfCxform.IDENTITY
        var ratio: Int = 0
        var clipDepth: Int = 0
        var filters: List<SwfFilter> = emptyList()
        var blendMode: String? = null
        var age: Int = 0
    }

    private fun stepSpriteDisplayList(
        spriteCid: Int,
        sprites: Map<Int, ParsedSprite>,
    ): List<List<Pair<Int, DisplayInst>>> {
        val sp = sprites[spriteCid] ?: return emptyList()
        val dl = LinkedHashMap<Int, DisplayInst>()
        val snapshots = ArrayList<List<Pair<Int, DisplayInst>>>(sp.frames.size)

        for (fi in sp.frames.indices) {
            if (fi > 0) {
                for (inst in dl.values) inst.age++
            }
            for (cmd in sp.frames[fi].places) {
                val depth = cmd.depth
                if (cmd.isRemove) {
                    dl.remove(depth)
                    continue
                }
                val existing = dl[depth]
                val inst: DisplayInst
                if (!cmd.hasMove && cmd.hasChar && cmd.charId != null) {
                    inst = DisplayInst(cmd.charId)
                    dl[depth] = inst
                } else if (cmd.hasMove && existing != null) {
                    inst = existing
                    if (cmd.hasChar && cmd.charId != null && cmd.charId != inst.cid) {
                        inst.cid = cmd.charId
                        inst.age = 0
                        inst.ratio = 0
                    }
                } else if (cmd.hasChar && cmd.charId != null) {
                    inst = DisplayInst(cmd.charId)
                    dl[depth] = inst
                } else {
                    continue
                }
                if (cmd.matrix != null) inst.matrix = cmd.matrix
                if (cmd.cxform != null) inst.cxform = cmd.cxform
                if (cmd.ratio != null) inst.ratio = cmd.ratio
                if (cmd.clipDepth != null) inst.clipDepth = cmd.clipDepth
                if (cmd.filters != null) inst.filters = cmd.filters
                if (cmd.blendMode != null) inst.blendMode = cmd.blendMode
            }

            val snap = dl.keys.sorted().map { d ->
                val s = dl[d]!!
                val cp = DisplayInst(s.cid).apply {
                    matrix = s.matrix
                    cxform = s.cxform
                    ratio = s.ratio
                    clipDepth = s.clipDepth
                    filters = s.filters
                    blendMode = s.blendMode
                    age = s.age
                }
                d to cp
            }
            snapshots.add(snap)
        }
        return snapshots
    }

    fun quantizeRatio(ratio: Int): Int {
        val step = (ratio.coerceIn(0, 65535) / 16384.0).roundToInt()
        return min(65535, step * 16384)
    }

    sealed class DrawCmd {
        abstract val matrix: SwfMatrix
        abstract val cxform: SwfCxform
        abstract val blend: String
        abstract val maskDepth: Int

        data class Leaf(
            val isMorph: Boolean,
            val cid: Int,
            val ratio: Int,
            override val matrix: SwfMatrix,
            override val cxform: SwfCxform,
            override val blend: String,
            override val maskDepth: Int,
        ) : DrawCmd()

        data class Filtered(
            val key: String,
            val leaves: List<DrawCmd>,
            val filters: List<SwfFilter>,
            override val matrix: SwfMatrix,
            override val cxform: SwfCxform,
            override val blend: String,
            override val maskDepth: Int,
        ) : DrawCmd()

        data class MaskPush(
            val leaves: List<Leaf>,
        ) : DrawCmd() {
            override val matrix: SwfMatrix = SwfMatrix.IDENTITY
            override val cxform: SwfCxform = SwfCxform.IDENTITY
            override val blend: String = "mask_push"
            override val maskDepth: Int = 0
        }

        object MaskPop : DrawCmd() {
            override val matrix: SwfMatrix = SwfMatrix.IDENTITY
            override val cxform: SwfCxform = SwfCxform.IDENTITY
            override val blend: String = "mask_pop"
            override val maskDepth: Int = 0
        }
    }

    data class ExpandedTimelines(
        val seqFrames: Map<String, List<List<DrawCmd>>>,
        val usedShapes: Set<Int>,
        val usedMorphs: Set<Pair<Int, Int>>,
        val shapeMaxScale: Map<Int, Float>,
        val filterMaxScale: Map<String, Float>,
        val totalFrames: Int,
    )

    private fun findChildWorldMatrix(
        spriteCid: Int,
        frameIdx: Int,
        targetCid: Int,
        swf: ParsedSwf,
        stopCids: Set<Int>,
        snapsCache: MutableMap<Int, List<List<Pair<Int, DisplayInst>>>>,
        parentMat: SwfMatrix = SwfMatrix.IDENTITY,
        guard: Int = 0,
    ): SwfMatrix? {
        if (guard > 32) return null
        if (spriteCid == targetCid) return parentMat
        val snaps = snapsCache.getOrPut(spriteCid) { stepSpriteDisplayList(spriteCid, swf.sprites) }
        if (snaps.isEmpty()) return null
        val idx = if (spriteCid in stopCids) min(frameIdx, snaps.size - 1) else (frameIdx % snaps.size)
        for ((_, inst) in snaps[idx]) {
            val m = parentMat.mul(inst.matrix)
            if (inst.cid == targetCid) return m
            if (inst.cid in swf.sprites) {
                val sub = findChildWorldMatrix(inst.cid, inst.age, targetCid, swf, stopCids, snapsCache, m, guard + 1)
                if (sub != null) return sub
            }
        }
        return null
    }

    fun expandTimelines(
        inspect: SwfInspectResult,
        selectedSeqs: List<SeqMeta>,
    ): ExpandedTimelines {
        val swf = inspect.swf
        val stopCids = inspect.stopCids
        val snapsCache = HashMap<Int, List<List<Pair<Int, DisplayInst>>>>()
        val usedShapes = LinkedHashSet<Int>()
        val usedMorphs = LinkedHashSet<Pair<Int, Int>>()
        val seqFrames = LinkedHashMap<String, List<List<DrawCmd>>>()
        val sbCid = selectedSeqs.first().cid
        var totalFrames = 0

        for (seq in selectedSeqs) {
            var shiftTx = 0f
            var shiftTy = 0f
            if (seq.cid != sbCid) {
                val ancIdx = (if (seq.anchorFrame >= 0) seq.anchorFrame else max(0, seq.frameCount + seq.anchorFrame))
                    .coerceIn(0, max(0, seq.frameCount - 1))
                val mSb = findChildWorldMatrix(seq.cid, ancIdx, sbCid, swf, stopCids, snapsCache)
                if (mSb != null) {
                    shiftTx = -mSb.tx
                    shiftTy = -mSb.ty
                }
            }
            val rootMat = SwfMatrix(1f, 0f, 0f, 1f, shiftTx, shiftTy)
            val frs = ArrayList<List<DrawCmd>>(seq.frameCount)
            for (fi in 0 until seq.frameCount) {
                totalFrames++
                val cmds = ArrayList<DrawCmd>()
                collectFrameDraws(
                    spriteCid = seq.cid,
                    frameIdx = fi,
                    swf = swf,
                    stopCids = stopCids,
                    snapsCache = snapsCache,
                    parentMat = rootMat,
                    parentCx = SwfCxform.IDENTITY,
                    parentBlend = "normal",
                    maskDepth = 0,
                    outCmds = cmds,
                    usedShapes = usedShapes,
                    usedMorphs = usedMorphs,
                    insideFilter = false,
                    depthGuard = 0,
                )
                frs.add(cmds)
            }
            seqFrames[seq.name] = frs
        }

        val shapeMaxScale = HashMap<Int, Float>()
        val filterMaxScale = HashMap<String, Float>()
        for (frs in seqFrames.values) {
            for (cmds in frs) {
                for (cmd in cmds) {
                    val pSc = cmd.matrix.axisMaxScale()
                    when (cmd) {
                        is DrawCmd.Leaf -> if (!cmd.isMorph) {
                            val prev = shapeMaxScale[cmd.cid] ?: 0f
                            if (pSc > prev) shapeMaxScale[cmd.cid] = pSc
                        }
                        is DrawCmd.Filtered -> {
                            val prevF = filterMaxScale[cmd.key] ?: 0f
                            if (pSc > prevF) filterMaxScale[cmd.key] = pSc
                            for (lf in cmd.leaves) {
                                when (lf) {
                                    is DrawCmd.Leaf -> if (!lf.isMorph) {
                                        val tot = pSc * lf.matrix.axisMaxScale()
                                        val prev = shapeMaxScale[lf.cid] ?: 0f
                                        if (tot > prev) shapeMaxScale[lf.cid] = tot
                                    }
                                    is DrawCmd.MaskPush -> for (ml in lf.leaves) {
                                        if (!ml.isMorph) {
                                            val tot = pSc * ml.matrix.axisMaxScale()
                                            val prev = shapeMaxScale[ml.cid] ?: 0f
                                            if (tot > prev) shapeMaxScale[ml.cid] = tot
                                        }
                                    }
                                    else -> {}
                                }
                            }
                        }
                        else -> {}
                    }
                }
            }
        }

        return ExpandedTimelines(seqFrames, usedShapes, usedMorphs, shapeMaxScale, filterMaxScale, totalFrames)
    }

    private fun collectFrameDraws(
        spriteCid: Int,
        frameIdx: Int,
        swf: ParsedSwf,
        stopCids: Set<Int>,
        snapsCache: MutableMap<Int, List<List<Pair<Int, DisplayInst>>>>,
        parentMat: SwfMatrix,
        parentCx: SwfCxform,
        parentBlend: String,
        maskDepth: Int,
        outCmds: MutableList<DrawCmd>,
        usedShapes: MutableSet<Int>,
        usedMorphs: MutableSet<Pair<Int, Int>>,
        insideFilter: Boolean,
        depthGuard: Int,
    ) {
        if (depthGuard > 32) return
        val snaps = snapsCache.getOrPut(spriteCid) { stepSpriteDisplayList(spriteCid, swf.sprites) }
        if (snaps.isEmpty()) return
        val idx = if (spriteCid in stopCids) min(frameIdx, snaps.size - 1) else (frameIdx % snaps.size)
        val snap = snaps[idx]

        val activeClips = ArrayList<Pair<Int, List<DrawCmd>>>()
        fun closeClipsUpTo(nextDepth: Int) {
            while (activeClips.isNotEmpty() && nextDepth > activeClips.last().first) {
                val (_, decr) = activeClips.removeAt(activeClips.size - 1)
                outCmds.addAll(decr)
            }
        }

        for ((depth, inst) in snap) {
            closeClipsUpTo(depth)

            val effMat = parentMat.mul(inst.matrix)
            val effCx = parentCx.mul(inst.cxform)
            val effBlend = if (!inst.blendMode.isNullOrEmpty() && inst.blendMode != "normal") inst.blendMode!! else parentBlend
            val curMask = maskDepth + activeClips.size
            val isClipSetter = inst.clipDepth > 0

            if (!isClipSetter) {
                if (effCx.ma <= 0.004f && effCx.aa <= 0) continue
                if (effMat.det() < 1e-8f) continue
            }

            if (isClipSetter && (inst.cid in swf.shapes || inst.cid in swf.sprites || inst.cid in swf.morphs)) {
                val incrCmds = ArrayList<DrawCmd>()
                collectNodeLeaves(
                    inst, swf, stopCids, snapsCache,
                    effMat, SwfCxform.IDENTITY, "mask_incr", curMask.coerceAtMost(2),
                    incrCmds, usedShapes, usedMorphs, insideFilter = true, depthGuard + 1,
                )
                if (incrCmds.isNotEmpty()) {
                    if (insideFilter) {
                        val maskLeaves = incrCmds.filterIsInstance<DrawCmd.Leaf>()
                        if (maskLeaves.isNotEmpty()) {
                            outCmds.add(DrawCmd.MaskPush(maskLeaves))
                            activeClips.add(inst.clipDepth to listOf(DrawCmd.MaskPop))
                        }
                    } else {
                        outCmds.addAll(incrCmds)
                        val decrCmds = incrCmds.reversed().mapNotNull { cmd ->
                            when (cmd) {
                                is DrawCmd.Leaf -> cmd.copy(blend = "mask_decr")
                                is DrawCmd.Filtered -> cmd.copy(blend = "mask_decr")
                                else -> null
                            }
                        }
                        activeClips.add(inst.clipDepth to decrCmds)
                    }
                }
                continue
            }

            if (!insideFilter && inst.filters.isNotEmpty()) {
                val subOut = ArrayList<DrawCmd>()
                collectNodeLeaves(
                    inst, swf, stopCids, snapsCache,
                    SwfMatrix.IDENTITY, SwfCxform.IDENTITY, "normal", 0,
                    subOut, usedShapes, usedMorphs, insideFilter = true, depthGuard + 1,
                )
                val leaves = subOut.filter { it is DrawCmd.Leaf || it is DrawCmd.MaskPush || it is DrawCmd.MaskPop }
                if (leaves.none { it is DrawCmd.Leaf }) continue
                val key = buildFilterKey(leaves, inst.filters)
                outCmds.add(
                    DrawCmd.Filtered(
                        key = key,
                        leaves = leaves,
                        filters = inst.filters,
                        matrix = effMat,
                        cxform = effCx,
                        blend = effBlend,
                        maskDepth = curMask.coerceAtMost(2),
                    )
                )
                continue
            }

            collectNodeLeaves(
                inst, swf, stopCids, snapsCache,
                effMat, effCx, effBlend, curMask.coerceAtMost(2),
                outCmds, usedShapes, usedMorphs, insideFilter = insideFilter, depthGuard + 1,
            )
        }
        closeClipsUpTo(Int.MAX_VALUE)
    }

    private fun collectNodeLeaves(
        inst: DisplayInst,
        swf: ParsedSwf,
        stopCids: Set<Int>,
        snapsCache: MutableMap<Int, List<List<Pair<Int, DisplayInst>>>>,
        effMat: SwfMatrix,
        effCx: SwfCxform,
        effBlend: String,
        maskDepth: Int,
        outCmds: MutableList<DrawCmd>,
        usedShapes: MutableSet<Int>,
        usedMorphs: MutableSet<Pair<Int, Int>>,
        insideFilter: Boolean,
        depthGuard: Int,
    ) {
        val cid = inst.cid
        when {
            cid in swf.shapes -> {
                usedShapes.add(cid)
                outCmds.add(DrawCmd.Leaf(false, cid, 0, effMat, effCx, effBlend, maskDepth))
            }
            cid in swf.morphs -> {
                val qr = quantizeRatio(inst.ratio)
                usedMorphs.add(cid to qr)
                outCmds.add(DrawCmd.Leaf(true, cid, qr, effMat, effCx, effBlend, maskDepth))
            }
            cid in swf.sprites -> {
                collectFrameDraws(
                    cid, inst.age, swf, stopCids, snapsCache,
                    effMat, effCx, effBlend, maskDepth,
                    outCmds, usedShapes, usedMorphs, insideFilter, depthGuard + 1,
                )
            }
        }
    }

    private fun buildFilterKey(leaves: List<DrawCmd>, filters: List<SwfFilter>): String {
        val sb = StringBuilder(128)
        fun appendLeaf(lf: DrawCmd.Leaf) {
            sb.append(if (lf.isMorph) 'M' else 'S').append(lf.cid).append(':').append(lf.ratio).append('[')
            sb.append((lf.matrix.a * 1000).roundToInt()).append(',').append((lf.matrix.b * 1000).roundToInt()).append(',')
            sb.append((lf.matrix.c * 1000).roundToInt()).append(',').append((lf.matrix.d * 1000).roundToInt()).append(',')
            sb.append((lf.matrix.tx * 100).roundToInt()).append(',').append((lf.matrix.ty * 100).roundToInt()).append(']')
            sb.append(lf.blend).append('|')
            if (!lf.cxform.isIdentity) {
                sb.append((lf.cxform.mr * 100).roundToInt()).append(',').append((lf.cxform.mg * 100).roundToInt()).append(',')
                sb.append((lf.cxform.mb * 100).roundToInt()).append(',').append((lf.cxform.ma * 100).roundToInt()).append(',')
                sb.append(lf.cxform.ar).append(',').append(lf.cxform.ag).append(',').append(lf.cxform.ab).append(',').append(lf.cxform.aa).append(';')
            }
        }
        for (cmd in leaves) {
            when (cmd) {
                is DrawCmd.Leaf -> appendLeaf(cmd)
                is DrawCmd.MaskPush -> {
                    sb.append("MP(")
                    for (ml in cmd.leaves) appendLeaf(ml)
                    sb.append(")")
                }
                is DrawCmd.MaskPop -> sb.append("ME|")
                else -> {}
            }
        }
        sb.append('#')
        for (f in filters) {
            when (f) {
                is SwfFilter.Blur -> sb.append("bl(").append((f.blurX * 10).roundToInt()).append(',').append((f.blurY * 10).roundToInt()).append(')')
                is SwfFilter.Glow -> sb.append("gl(").append(f.argb).append(',').append((f.blurX * 10).roundToInt()).append(',').append((f.strength * 10).roundToInt()).append(',').append(f.inner).append(',').append(f.knockout).append(')')
                is SwfFilter.DropShadow -> sb.append("ds(").append(f.argb).append(',').append((f.blurX * 10).roundToInt()).append(',').append((f.distance * 10).roundToInt()).append(',').append((f.angle * 100).roundToInt()).append(',').append((f.strength * 10).roundToInt()).append(',').append(f.inner).append(',').append(f.knockout).append(')')
                is SwfFilter.ColorMatrix -> {
                    sb.append("cm(")
                    for (v in f.matrix20) sb.append((v * 100).roundToInt()).append(',')
                    sb.append(')')
                }
            }
        }
        return sb.toString()
    }

    // ------------------------------------------------------------------
    // Binary helpers
    // ------------------------------------------------------------------
    private fun u16LE(b: ByteArray, o: Int): Int =
        (b[o].toInt() and 0xFF) or ((b[o + 1].toInt() and 0xFF) shl 8)

    private fun u32LE(b: ByteArray, o: Int): Long =
        (b[o].toLong() and 0xFF) or
            ((b[o + 1].toLong() and 0xFF) shl 8) or
            ((b[o + 2].toLong() and 0xFF) shl 16) or
            ((b[o + 3].toLong() and 0xFF) shl 24)

    private fun indexOfZero(b: ByteArray, start: Int): Int {
        for (i in start until b.size) if (b[i] == 0.toByte()) return i
        return -1
    }

    private fun readCStr(b: ByteArray, start: Int): String {
        val nul = indexOfZero(b, start)
        val end = if (nul >= 0) nul else b.size
        return if (end > start) String(b, start, end - start, Charsets.UTF_8) else ""
    }

    private fun rgbaBytes(b: ByteArray, o: Int): Int {
        val r = b[o].toInt() and 0xFF
        val g = b[o + 1].toInt() and 0xFF
        val bl = b[o + 2].toInt() and 0xFF
        val a = b[o + 3].toInt() and 0xFF
        return (a shl 24) or (r shl 16) or (bl) or (g shl 8)
    }
}
