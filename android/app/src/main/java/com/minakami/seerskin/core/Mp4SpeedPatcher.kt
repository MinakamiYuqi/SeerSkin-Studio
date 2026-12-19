package com.minakami.seerskin.core

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.roundToLong

/**
 * Pure-Kotlin lossless in-place MP4 container playback speed patcher.
 * Exact 1:1 port of seer_skin_studio/core/skin_engine.py::patch_mp4_playback_speed.
 *
 * - Zero re-encoding, strictly identical byte length.
 * - Scales mvhd.duration / speed
 * - For video track: scales tkhd.duration / speed, elst.segment_duration / speed,
 *   and mdhd.timescale * speed (keeps sample tables intact).
 * - For audio track (when speed != 1.0): renames box type 'trak' -> 'free' in-place
 *   to avoid mismatched audio sample rates or trailing wait.
 */
object Mp4SpeedPatcher {

    data class Mp4Box(
        val type: String,
        val offset: Int,
        val size: Long,
        val headerSize: Int,
    )

    data class Mp4PatchResult(
        val bytes: ByteArray,
        val audioMuted: Boolean,
    )

    fun iterBoxes(buf: ByteArray, start: Int, end: Int): List<Mp4Box> {
        val out = ArrayList<Mp4Box>()
        val bb = ByteBuffer.wrap(buf).order(ByteOrder.BIG_ENDIAN)
        var p = start
        while (p + 8 <= end) {
            var sz = bb.getInt(p).toLong() and 0xFFFFFFFFL
            val type = String(buf, p + 4, 4, Charsets.ISO_8859_1)
            var hdr = 8
            if (sz == 1L) {
                if (p + 16 > end) break
                sz = bb.getLong(p + 8)
                hdr = 16
            } else if (sz == 0L) {
                sz = (end - p).toLong()
            }
            if (sz < hdr || p.toLong() + sz > end.toLong()) break
            out.add(Mp4Box(type, p, sz, hdr))
            p += sz.toInt()
        }
        return out
    }

    fun patchMp4PlaybackSpeed(mp4Bytes: ByteArray, speed: Double): Mp4PatchResult {
        require(speed > 0.0) { "非法的视频倍速: $speed" }
        val buf = mp4Bytes.copyOf()
        val bb = ByteBuffer.wrap(buf).order(ByteOrder.BIG_ENDIAN)
        val topBoxes = iterBoxes(buf, 0, buf.size)
        val moov = topBoxes.firstOrNull { it.type == "moov" }
            ?: throw IllegalArgumentException("MP4 文件缺少 moov 元数据盒，无法无损变速")

        val mStart = moov.offset + moov.headerSize
        val mEnd = (moov.offset + moov.size).toInt()
        var audioMuted = false

        fun scaleDur(v: Long): Long = if (v <= 0L) v else max(1L, (v.toDouble() / speed).roundToLong())
        fun scaleTs(v: Long): Long = if (v <= 0L) v else max(1L, (v.toDouble() * speed).roundToLong())

        for (box in iterBoxes(buf, mStart, mEnd)) {
            val body = box.offset + box.headerSize
            val boxEnd = (box.offset + box.size).toInt()
            if (box.type == "mvhd") {
                val ver = buf[body].toInt() and 0xFF
                if (ver == 0 && body + 20 <= boxEnd) {
                    val dur = bb.getInt(body + 16).toLong() and 0xFFFFFFFFL
                    bb.putInt(body + 16, minOf(0xFFFFFFFFL, scaleDur(dur)).toInt())
                } else if (ver == 1 && body + 32 <= boxEnd) {
                    val dur = bb.getLong(body + 24)
                    bb.putLong(body + 24, scaleDur(dur))
                }
            } else if (box.type == "trak") {
                val tChildren = iterBoxes(buf, body, boxEnd)
                val mdia = tChildren.firstOrNull { it.type == "mdia" } ?: continue
                val mChildren = iterBoxes(buf, mdia.offset + mdia.headerSize, (mdia.offset + mdia.size).toInt())
                val hdlr = mChildren.firstOrNull { it.type == "hdlr" }
                val hType = if (hdlr != null && hdlr.offset + hdlr.headerSize + 12 <= (hdlr.offset + hdlr.size).toInt()) {
                    String(buf, hdlr.offset + hdlr.headerSize + 8, 4, Charsets.ISO_8859_1)
                } else {
                    ""
                }
                if (hType == "vide") {
                    for (c in tChildren) {
                        val cBody = c.offset + c.headerSize
                        val cEnd = (c.offset + c.size).toInt()
                        if (c.type == "tkhd") {
                            val ver = buf[cBody].toInt() and 0xFF
                            if (ver == 0 && cBody + 24 <= cEnd) {
                                val dur = bb.getInt(cBody + 20).toLong() and 0xFFFFFFFFL
                                bb.putInt(cBody + 20, minOf(0xFFFFFFFFL, scaleDur(dur)).toInt())
                            } else if (ver == 1 && cBody + 36 <= cEnd) {
                                val dur = bb.getLong(cBody + 28)
                                bb.putLong(cBody + 28, scaleDur(dur))
                            }
                        } else if (c.type == "edts") {
                            for (e in iterBoxes(buf, cBody, cEnd)) {
                                if (e.type == "elst") {
                                    val eb = e.offset + e.headerSize
                                    val eEnd = (e.offset + e.size).toInt()
                                    val ver = buf[eb].toInt() and 0xFF
                                    val cnt = bb.getInt(eb + 4)
                                    var cur = eb + 8
                                    for (i in 0 until cnt) {
                                        if (ver == 0 && cur + 12 <= eEnd) {
                                            val segDur = bb.getInt(cur).toLong() and 0xFFFFFFFFL
                                            if (segDur > 0L) {
                                                bb.putInt(cur, minOf(0xFFFFFFFFL, scaleDur(segDur)).toInt())
                                            }
                                            cur += 12
                                        } else if (ver == 1 && cur + 20 <= eEnd) {
                                            val segDur = bb.getLong(cur)
                                            if (segDur > 0L) {
                                                bb.putLong(cur, scaleDur(segDur))
                                            }
                                            cur += 20
                                        }
                                    }
                                }
                            }
                        }
                    }
                    val mdhd = mChildren.firstOrNull { it.type == "mdhd" }
                    if (mdhd != null) {
                        val mb = mdhd.offset + mdhd.headerSize
                        val mBoxEnd = (mdhd.offset + mdhd.size).toInt()
                        val ver = buf[mb].toInt() and 0xFF
                        if (ver == 0 && mb + 20 <= mBoxEnd) {
                            val ts = bb.getInt(mb + 12).toLong() and 0xFFFFFFFFL
                            bb.putInt(mb + 12, minOf(0xFFFFFFFFL, scaleTs(ts)).toInt())
                        } else if (ver == 1 && mb + 32 <= mBoxEnd) {
                            val ts = bb.getInt(mb + 20).toLong() and 0xFFFFFFFFL
                            bb.putInt(mb + 20, minOf(0xFFFFFFFFL, scaleTs(ts)).toInt())
                        }
                    }
                } else if (hType == "soun" && abs(speed - 1.0) > 1e-3) {
                    buf[box.offset + 4] = 'f'.code.toByte()
                    buf[box.offset + 5] = 'r'.code.toByte()
                    buf[box.offset + 6] = 'e'.code.toByte()
                    buf[box.offset + 7] = 'e'.code.toByte()
                    audioMuted = true
                }
            }
        }
        return Mp4PatchResult(buf, audioMuted)
    }

    fun hasActiveAudioTrack(mp4Bytes: ByteArray): Boolean {
        val topBoxes = iterBoxes(mp4Bytes, 0, mp4Bytes.size)
        val moov = topBoxes.firstOrNull { it.type == "moov" } ?: return false
        for (box in iterBoxes(mp4Bytes, moov.offset + moov.headerSize, (moov.offset + moov.size).toInt())) {
            if (box.type != "trak") continue
            val tKids = iterBoxes(mp4Bytes, box.offset + box.headerSize, (box.offset + box.size).toInt())
            val mdia = tKids.firstOrNull { it.type == "mdia" } ?: continue
            val mKids = iterBoxes(mp4Bytes, mdia.offset + mdia.headerSize, (mdia.offset + mdia.size).toInt())
            val hdlr = mKids.firstOrNull { it.type == "hdlr" } ?: continue
            val hOff = hdlr.offset + hdlr.headerSize + 8
            if (hOff + 4 <= (hdlr.offset + hdlr.size).toInt()) {
                if (String(mp4Bytes, hOff, 4, Charsets.ISO_8859_1) == "soun") return true
            }
        }
        return false
    }

    fun readMvhdDurationSec(mp4Bytes: ByteArray): Double? {
        val bb = ByteBuffer.wrap(mp4Bytes).order(ByteOrder.BIG_ENDIAN)
        val moov = iterBoxes(mp4Bytes, 0, mp4Bytes.size).firstOrNull { it.type == "moov" } ?: return null
        val mvhd = iterBoxes(mp4Bytes, moov.offset + moov.headerSize, (moov.offset + moov.size).toInt())
            .firstOrNull { it.type == "mvhd" } ?: return null
        val body = mvhd.offset + mvhd.headerSize
        val ver = mp4Bytes[body].toInt() and 0xFF
        return if (ver == 0 && body + 20 <= (mvhd.offset + mvhd.size).toInt()) {
            val ts = (bb.getInt(body + 12).toLong() and 0xFFFFFFFFL).toDouble()
            val dur = (bb.getInt(body + 16).toLong() and 0xFFFFFFFFL).toDouble()
            if (ts > 0) dur / ts else null
        } else if (ver == 1 && body + 32 <= (mvhd.offset + mvhd.size).toInt()) {
            val ts = (bb.getInt(body + 20).toLong() and 0xFFFFFFFFL).toDouble()
            val dur = bb.getLong(body + 24).toDouble()
            if (ts > 0) dur / ts else null
        } else {
            null
        }
    }

    fun isValidMp4(bytes: ByteArray): Boolean {
        if (bytes.size < 32) return false
        val limit = minOf(32, bytes.size - 4)
        for (i in 0..limit) {
            if (bytes[i] == 'f'.code.toByte() &&
                bytes[i + 1] == 't'.code.toByte() &&
                bytes[i + 2] == 'y'.code.toByte() &&
                bytes[i + 3] == 'p'.code.toByte()
            ) {
                return true
            }
        }
        return false
    }

    /**
     * Move trailing `moov` box immediately after `ftyp` (before `mdat`) and patch every
     * `stco` / `co64` chunk offset inside `moov` so Android MediaExtractor starts instantly.
     */
    fun fastStartMp4(mp4Bytes: ByteArray): ByteArray {
        val top = iterBoxes(mp4Bytes, 0, mp4Bytes.size)
        val moov = top.firstOrNull { it.type == "moov" } ?: return mp4Bytes
        val firstMdat = top.firstOrNull { it.type == "mdat" } ?: return mp4Bytes
        if (moov.offset < firstMdat.offset) return mp4Bytes

        val moovBytes = mp4Bytes.copyOfRange(moov.offset, (moov.offset + moov.size).toInt())
        val delta = moovBytes.size.toLong()
        val bb = ByteBuffer.wrap(moovBytes).order(ByteOrder.BIG_ENDIAN)

        fun patchChunkOffsets(start: Int, end: Int) {
            for (b in iterBoxes(moovBytes, start, end)) {
                val body = b.offset + b.headerSize
                val bEnd = (b.offset + b.size).toInt()
                when (b.type) {
                    "trak", "mdia", "minf", "stbl", "edts", "dinf" -> patchChunkOffsets(body, bEnd)
                    "stco" -> {
                        if (body + 8 <= bEnd) {
                            val cnt = bb.getInt(body + 4)
                            var cur = body + 8
                            for (i in 0 until cnt) {
                                if (cur + 4 > bEnd) break
                                val oldOff = bb.getInt(cur).toLong() and 0xFFFFFFFFL
                                bb.putInt(cur, minOf(0xFFFFFFFFL, oldOff + delta).toInt())
                                cur += 4
                            }
                        }
                    }
                    "co64" -> {
                        if (body + 8 <= bEnd) {
                            val cnt = bb.getInt(body + 4)
                            var cur = body + 8
                            for (i in 0 until cnt) {
                                if (cur + 8 > bEnd) break
                                val oldOff = bb.getLong(cur)
                                bb.putLong(cur, oldOff + delta)
                                cur += 8
                            }
                        }
                    }
                }
            }
        }
        patchChunkOffsets(moov.headerSize, moovBytes.size)

        val out = java.io.ByteArrayOutputStream(mp4Bytes.size)
        val insertPos = top.firstOrNull { it.type == "ftyp" }?.let { (it.offset + it.size).toInt() } ?: 0
        if (insertPos > 0) out.write(mp4Bytes, 0, insertPos)
        out.write(moovBytes)
        for (b in top) {
            if (b.offset < insertPos || b === moov) continue
            out.write(mp4Bytes, b.offset, b.size.toInt())
        }
        return out.toByteArray()
    }
}
