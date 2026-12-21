package com.minakami.seerskin.core

import java.io.ByteArrayOutputStream
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.round

/**
 * Pure-Kotlin VideoClip & SkillTimeline speed / MP4 patcher.
 * Exact 1:1 port of PC SeerSkin Studio v1.4.2:
 *  - VideoClip metadata reader & lossless MP4 speed/replacement patcher
 *  - Full SkillTimeline acceleration (m_Clips, blends/eases, m_Markers,
 *    AnimationTrack.m_InfiniteClip incl. m_StreamedClip cubic curves & m_DenseClip,
 *    legacy curves, m_Events, and TimelineAsset.m_DurationMode=1 FixedLength).
 */
object SkillTimelinePatcher {

    private const val CLASS_VIDEO_CLIP = 329
    private const val CLASS_ANIMATION_CLIP = 74
    private const val CLASS_MONO_BEHAVIOUR = 114

    data class VideoClipMeta(
        val clipName: String,
        val width: Int,
        val height: Int,
        val fps: Double,
        val frames: Int,
        val durationSec: Double,
        val sizeBytes: Long,
        val offset: Long,
    )

    data class VideoSpeedResult(
        val bundleBytes: ByteArray,
        val clipName: String,
        val durationSec: Double,
        val audioMuted: Boolean,
    )

    data class VideoReplaceResult(
        val bundleBytes: ByteArray,
        val clipName: String,
    )

    data class PreEncodedVideo(
        val mp4Bytes: ByteArray,
        val width: Int,
        val height: Int,
        val fps: Double,
        val frameCount: Int,
        val durationSec: Double,
    )

    @Suppress("UNCHECKED_CAST")
    fun readFirstVideoClipMeta(bundle: UnityFsBundle.Bundle): VideoClipMeta? {
        val sfRaw = bundle.mainSerializedNode().data
        val sf = UnityFsBundle.parseSerializedFile(sfRaw)
        val types = UnityTypeTree.parseTypesFromSerializedFile(sfRaw)
        for (obj in sf.objects) {
            if (obj.classId != CLASS_VIDEO_CLIP) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val er = (tt["m_ExternalResources"] as? Map<String, Any?>) ?: emptyMap()
            val fps = ((tt["m_FrameRate"] as? Number)?.toDouble() ?: 29.97).let { if (it > 0) it else 29.97 }
            val frames = (tt["m_FrameCount"] as? Number)?.toInt() ?: 0
            val w = ((tt["Width"] as? Number)?.toInt() ?: (tt["m_ProxyWidth"] as? Number)?.toInt() ?: 1920)
            val h = ((tt["Height"] as? Number)?.toInt() ?: (tt["m_ProxyHeight"] as? Number)?.toInt() ?: 1080)
            val dur = if (frames > 0 && fps > 0) round((frames / fps) * 100.0) / 100.0 else 0.0
            return VideoClipMeta(
                clipName = tt["m_Name"] as? String ?: "",
                width = w,
                height = h,
                fps = round(fps * 100.0) / 100.0,
                frames = frames,
                durationSec = dur,
                sizeBytes = (er["m_Size"] as? Number)?.toLong() ?: 0L,
                offset = (er["m_Offset"] as? Number)?.toLong() ?: 0L,
            )
        }
        return null
    }

    @Suppress("UNCHECKED_CAST")
    fun extractFirstVideoMp4(bundle: UnityFsBundle.Bundle): Pair<VideoClipMeta, ByteArray>? {
        val resNode = bundle.findNodeBySuffix(".resource") ?: return null
        val resData = resNode.data
        val sfRaw = bundle.mainSerializedNode().data
        val sf = UnityFsBundle.parseSerializedFile(sfRaw)
        val types = UnityTypeTree.parseTypesFromSerializedFile(sfRaw)
        for (obj in sf.objects) {
            if (obj.classId != CLASS_VIDEO_CLIP) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val er = (tt["m_ExternalResources"] as? Map<String, Any?>) ?: continue
            val off = ((er["m_Offset"] as? Number)?.toLong() ?: 0L).toInt()
            val sz = ((er["m_Size"] as? Number)?.toLong() ?: 0L).toInt()
            if (sz <= 0 || off < 0 || off + sz > resData.size) continue
            val chunk = resData.copyOfRange(off, off + sz)
            if (!Mp4SpeedPatcher.isValidMp4(chunk)) continue
            val fps = ((tt["m_FrameRate"] as? Number)?.toDouble() ?: 29.97).let { if (it > 0) it else 29.97 }
            val frames = (tt["m_FrameCount"] as? Number)?.toInt() ?: 0
            val w = ((tt["Width"] as? Number)?.toInt() ?: (tt["m_ProxyWidth"] as? Number)?.toInt() ?: 1920)
            val h = ((tt["Height"] as? Number)?.toInt() ?: (tt["m_ProxyHeight"] as? Number)?.toInt() ?: 1080)
            val dur = if (frames > 0 && fps > 0) round((frames / fps) * 100.0) / 100.0 else 0.0
            val meta = VideoClipMeta(
                clipName = tt["m_Name"] as? String ?: "",
                width = w,
                height = h,
                fps = round(fps * 100.0) / 100.0,
                frames = frames,
                durationSec = dur,
                sizeBytes = sz.toLong(),
                offset = off.toLong(),
            )
            return meta to chunk
        }
        return null
    }

    @Suppress("UNCHECKED_CAST")
    fun patchVideoBundleSpeed(
        origBundleBytes: ByteArray,
        speed: Double,
        preEncodedProvider: ((ByteArray, Double) -> PreEncodedVideo?)? = null,
    ): VideoSpeedResult {
        require(speed > 0.0) { "非法的视频倍速: $speed" }
        val bundle = UnityFsBundle.unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val resNode = bundle.findNodeBySuffix(".resource")
            ?: throw IllegalStateException("视频包缺少 .resource 流文件")
        val oldRes = resNode.data
        val newRes = ByteArrayOutputStream(oldRes.size)
        val replacements = LinkedHashMap<Long, ByteArray>()

        var clipName = ""
        var newDur = 0.0
        var audioMutedAny = false

        for (obj in sf.objects) {
            if (obj.classId != CLASS_VIDEO_CLIP) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val nm = tt["m_Name"] as? String ?: ""
            val er = (tt["m_ExternalResources"] as? MutableMap<String, Any?>) ?: continue
            val off = ((er["m_Offset"] as? Number)?.toLong() ?: 0L).toInt()
            val sz = ((er["m_Size"] as? Number)?.toLong() ?: 0L).toInt()
            val chunk = if (sz > 0 && off >= 0 && off + sz <= oldRes.size) {
                oldRes.copyOfRange(off, off + sz)
            } else {
                ByteArray(0)
            }
            val newOff = newRes.size().toLong()
            if (Mp4SpeedPatcher.isValidMp4(chunk)) {
                val tv = preEncodedProvider?.invoke(chunk, speed)
                if (tv != null) {
                    newRes.write(tv.mp4Bytes)
                    er["m_Offset"] = newOff
                    er["m_Size"] = tv.mp4Bytes.size.toLong()
                    tt["Width"] = writeNumLike(tt["Width"], tv.width.toDouble())
                    tt["Height"] = writeNumLike(tt["Height"], tv.height.toDouble())
                    tt["m_ProxyWidth"] = writeNumLike(tt["m_ProxyWidth"], tv.width.toDouble())
                    tt["m_ProxyHeight"] = writeNumLike(tt["m_ProxyHeight"], tv.height.toDouble())
                    tt["m_FrameRate"] = tv.fps
                    tt["m_FrameCount"] = writeNumLike(tt["m_FrameCount"], tv.frameCount.toDouble())
                    clearArrayField(tt, "m_AudioChannelCount")
                    clearArrayField(tt, "m_AudioSampleRate")
                    clearArrayField(tt, "m_AudioLanguage")
                    audioMutedAny = true
                    newDur = tv.durationSec
                } else {
                    val res = Mp4SpeedPatcher.patchMp4PlaybackSpeed(chunk, speed)
                    newRes.write(res.bytes)
                    er["m_Offset"] = newOff
                    er["m_Size"] = res.bytes.size.toLong()
                    val origFps = ((tt["m_FrameRate"] as? Number)?.toDouble() ?: 30.0).let { if (it > 0) it else 30.0 }
                    val newFps = origFps * speed
                    tt["m_FrameRate"] = newFps
                    val frames = (tt["m_FrameCount"] as? Number)?.toInt() ?: 0
                    if (frames > 0 && newFps > 0.0) {
                        newDur = round((frames / newFps) * 100.0) / 100.0
                    }
                    if (res.audioMuted) {
                        clearArrayField(tt, "m_AudioChannelCount")
                        clearArrayField(tt, "m_AudioSampleRate")
                        clearArrayField(tt, "m_AudioLanguage")
                        audioMutedAny = true
                    }
                }
                if (clipName.isEmpty()) clipName = nm
            } else {
                newRes.write(chunk)
                er["m_Offset"] = newOff
                er["m_Size"] = chunk.size.toLong()
            }
            replacements[obj.pathId] = UnityTypeTree.writeObject(root, tt)
        }

        resNode.data = newRes.toByteArray()
        if (replacements.isNotEmpty()) {
            mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, replacements)
        }
        return VideoSpeedResult(
            bundleBytes = UnityFsBundle.pack(bundle),
            clipName = clipName,
            durationSec = newDur,
            audioMuted = audioMutedAny,
        )
    }

    @Suppress("UNCHECKED_CAST")
    fun replaceVideoBundleMp4(origBundleBytes: ByteArray, newMp4Bytes: ByteArray): VideoReplaceResult {
        require(Mp4SpeedPatcher.isValidMp4(newMp4Bytes)) { "所选文件不是有效的 MP4 视频（缺少 ftyp 头）" }
        val bundle = UnityFsBundle.unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val resNode = bundle.findNodeBySuffix(".resource")
            ?: throw IllegalStateException("视频包缺少 .resource 流文件")
        val oldRes = resNode.data
        val newRes = ByteArrayOutputStream(max(oldRes.size, newMp4Bytes.size))
        val replacements = LinkedHashMap<Long, ByteArray>()

        var replacedName = ""
        for (obj in sf.objects) {
            if (obj.classId != CLASS_VIDEO_CLIP) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val nm = tt["m_Name"] as? String ?: ""
            val er = (tt["m_ExternalResources"] as? MutableMap<String, Any?>) ?: continue
            val newOff = newRes.size().toLong()
            if (replacedName.isEmpty()) {
                newRes.write(newMp4Bytes)
                er["m_Offset"] = newOff
                er["m_Size"] = newMp4Bytes.size.toLong()
                clearArrayField(tt, "m_AudioChannelCount")
                clearArrayField(tt, "m_AudioSampleRate")
                clearArrayField(tt, "m_AudioLanguage")
                val mp4Dur = Mp4SpeedPatcher.readMvhdDurationSec(newMp4Bytes)
                val fps = ((tt["m_FrameRate"] as? Number)?.toDouble() ?: 30.0).let { if (it > 0) it else 30.0 }
                if (mp4Dur != null && mp4Dur > 0) {
                    tt["m_FrameCount"] = max(1, (mp4Dur * fps).toLong()).toInt().toLong()
                }
                replacedName = nm
            } else {
                val off = ((er["m_Offset"] as? Number)?.toLong() ?: 0L).toInt()
                val sz = ((er["m_Size"] as? Number)?.toLong() ?: 0L).toInt()
                val chunk = if (sz > 0 && off >= 0 && off + sz <= oldRes.size) oldRes.copyOfRange(off, off + sz) else ByteArray(0)
                newRes.write(chunk)
                er["m_Offset"] = newOff
                er["m_Size"] = chunk.size.toLong()
            }
            replacements[obj.pathId] = UnityTypeTree.writeObject(root, tt)
        }
        require(replacedName.isNotEmpty()) { "视频包中未找到 VideoClip 对象" }
        resNode.data = newRes.toByteArray()
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, replacements)
        return VideoReplaceResult(UnityFsBundle.pack(bundle), replacedName)
    }

    private fun clearArrayField(tt: MutableMap<String, Any?>, key: String) {
        when (tt[key]) {
            is IntArray -> tt[key] = IntArray(0)
            is LongArray -> tt[key] = LongArray(0)
            is FloatArray -> tt[key] = FloatArray(0)
            is DoubleArray -> tt[key] = DoubleArray(0)
            is ShortArray -> tt[key] = ShortArray(0)
            is ByteArray -> tt[key] = ByteArray(0)
            is BooleanArray -> tt[key] = BooleanArray(0)
            is MutableList<*> -> tt[key] = ArrayList<Any?>()
            is List<*> -> tt[key] = ArrayList<Any?>()
        }
    }

    private fun writeNumLike(oldVal: Any?, newVal: Double): Any = when (oldVal) {
        is Float -> newVal.toFloat()
        is Double -> newVal
        is Int -> newVal.toInt()
        is Long -> newVal.toLong()
        else -> newVal
    }

    @Suppress("UNCHECKED_CAST")
    private fun scaleAnimationClipSpeed(clipTt: MutableMap<String, Any?>, spd: Double): Double {
        val inv = 1.0 / spd
        val spd2 = spd * spd
        val spd3 = spd2 * spd

        if (clipTt.containsKey("m_SampleRate")) {
            val sr = (clipTt["m_SampleRate"] as? Number)?.toDouble() ?: 0.0
            if (sr > 0.0) clipTt["m_SampleRate"] = writeNumLike(clipTt["m_SampleRate"], sr * spd)
        }

        val mc = clipTt["m_MuscleClip"] as? MutableMap<String, Any?>
        if (mc != null) {
            if (mc.containsKey("m_StartTime")) {
                val st = (mc["m_StartTime"] as? Number)?.toDouble() ?: 0.0
                mc["m_StartTime"] = writeNumLike(mc["m_StartTime"], st * inv)
            }
            if (mc.containsKey("m_StopTime")) {
                val st = (mc["m_StopTime"] as? Number)?.toDouble() ?: 0.0
                mc["m_StopTime"] = writeNumLike(mc["m_StopTime"], st * inv)
            }
            val clipWrap = mc["m_Clip"] as? Map<String, Any?>
            val clipData = clipWrap?.get("data") as? MutableMap<String, Any?>
            if (clipData != null) {
                val dc = clipData["m_DenseClip"] as? MutableMap<String, Any?>
                if (dc != null) {
                    if (dc.containsKey("m_BeginTime")) {
                        val bt = (dc["m_BeginTime"] as? Number)?.toDouble() ?: 0.0
                        dc["m_BeginTime"] = writeNumLike(dc["m_BeginTime"], bt * inv)
                    }
                    val dsr = (dc["m_SampleRate"] as? Number)?.toDouble() ?: 0.0
                    if (dsr > 0.0) dc["m_SampleRate"] = writeNumLike(dc["m_SampleRate"], dsr * spd)
                }
                val sc = clipData["m_StreamedClip"] as? MutableMap<String, Any?>
                val rawData = sc?.get("data")
                if (rawData is IntArray && rawData.isNotEmpty()) {
                    val out = rawData.copyOf()
                    var i = 0
                    val n = out.size
                    while (i + 2 <= n) {
                        val tVal = Float.fromBits(out[i])
                        val cnt = out[i + 1]
                        if (cnt < 0 || i + 2 + cnt * 5 > n) break
                        if (tVal.isFinite() && abs(tVal.toDouble()) < 1e30) {
                            val nt = (tVal.toDouble() * inv).toFloat()
                            if (nt.isFinite()) out[i] = nt.toRawBits()
                        }
                        val base = i + 2
                        for (k in 0 until cnt) {
                            val p = base + k * 5
                            val c0 = Float.fromBits(out[p + 1]).toDouble()
                            val c1 = Float.fromBits(out[p + 2]).toDouble()
                            val c2 = Float.fromBits(out[p + 3]).toDouble()
                            val nc0 = (c0 * spd3).toFloat()
                            val nc1 = (c1 * spd2).toFloat()
                            val nc2 = (c2 * spd).toFloat()
                            if (nc0.isFinite() && nc1.isFinite() && nc2.isFinite()) {
                                out[p + 1] = nc0.toRawBits()
                                out[p + 2] = nc1.toRawBits()
                                out[p + 3] = nc2.toRawBits()
                            }
                        }
                        i += 2 + cnt * 5
                    }
                    sc["data"] = out
                }
            }
        }

        // Legacy keyframe curves
        val curveKeys = listOf(
            "m_RotationCurves",
            "m_EulerCurves",
            "m_PositionCurves",
            "m_ScaleCurves",
            "m_FloatCurves",
            "m_PPtrCurves",
        )
        for (ck in curveKeys) {
            val list = clipTt[ck] as? List<*> ?: continue
            for (entry in list) {
                val em = entry as? Map<String, Any?> ?: continue
                val curveObj = em["curve"] as? Map<String, Any?> ?: continue
                val kfs = curveObj["m_Curve"] as? List<*> ?: continue
                for (kfAny in kfs) {
                    val kf = kfAny as? MutableMap<String, Any?> ?: continue
                    if (kf.containsKey("time")) {
                        val tv = (kf["time"] as? Number)?.toDouble() ?: 0.0
                        kf["time"] = writeNumLike(kf["time"], tv * inv)
                    }
                    for (sk in listOf("inSlope", "outSlope")) {
                        if (kf.containsKey(sk)) {
                            val sv = (kf[sk] as? Number)?.toDouble() ?: 0.0
                            if (sv.isFinite() && abs(sv) < 1e20) {
                                kf[sk] = writeNumLike(kf[sk], sv * spd)
                            }
                        }
                    }
                }
            }
        }

        val evs = clipTt["m_Events"] as? List<*>
        if (evs != null) {
            for (evAny in evs) {
                val ev = evAny as? MutableMap<String, Any?> ?: continue
                if (ev.containsKey("time")) {
                    val tv = (ev["time"] as? Number)?.toDouble() ?: 0.0
                    ev["time"] = writeNumLike(ev["time"], tv * inv)
                }
            }
        }

        return (mc?.get("m_StopTime") as? Number)?.toDouble() ?: 0.0
    }

    /**
     * Scale all clips, blends/eases, markers, AnimationTrack infinite/recorded AnimationClips
     * and lock TimelineAsset.m_DurationMode=1 (FixedLength) inside SkillTimelineAsset(s) containing a Video Track.
     */
    @Suppress("UNCHECKED_CAST")
    fun patchSkillTimelineSpeed(origBundleBytes: ByteArray, speed: Double): Pair<ByteArray, Int> {
        require(speed > 0.0) { "非法的倍速: $speed" }
        val bundle = UnityFsBundle.unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val objsByPid = sf.objects.associateBy { it.pathId }

        // Lazily parse & cache TypeTree dicts so shared edits (markers, clips, tracks) never overwrite each other
        val parsedCache = HashMap<Long, MutableMap<String, Any?>>()
        val dirtyPids = LinkedHashSet<Long>()

        fun readObj(pid: Long): MutableMap<String, Any?>? {
            parsedCache[pid]?.let { return it }
            val obj = objsByPid[pid] ?: return null
            val root = types.getOrNull(obj.typeId)?.rootNode ?: return null
            val map = try {
                UnityTypeTree.readObject(root, sf.objectBytes(obj))
            } catch (_: Throwable) {
                return null
            }
            parsedCache[pid] = map
            return map
        }

        var patchedAssets = 0

        for (obj in sf.objects) {
            if (obj.classId != CLASS_MONO_BEHAVIOUR) continue
            val tt = readObj(obj.pathId) ?: continue
            if (!tt.containsKey("m_Tracks")) continue

            val flatTracks = ArrayList<Triple<Long, String, String>>()
            val visitedT = HashSet<Long>()

            fun walk(pidVal: Long, parentName: String) {
                if (pidVal == 0L || !visitedT.add(pidVal)) return
                val trObj = objsByPid[pidVal] ?: return
                if (trObj.classId != CLASS_MONO_BEHAVIOUR) return
                val trTt = readObj(pidVal) ?: return
                val nm = trTt["m_Name"] as? String ?: ""
                flatTracks.add(Triple(pidVal, nm, parentName))
                val children = trTt["m_Children"] as? List<*> ?: return
                for (chAny in children) {
                    val chPid = ((chAny as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
                    walk(chPid, nm)
                }
            }

            val rootTracks = tt["m_Tracks"] as? List<*> ?: emptyList<Any>()
            for (trAny in rootTracks) {
                val trPid = ((trAny as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
                walk(trPid, "")
            }
            val mtPid = ((tt["m_MarkerTrack"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
            if (mtPid != 0L) walk(mtPid, "")

            // Check whether this TimelineAsset drives a Video Track
            var hasVideo = false
            for ((pidVal, nm, pnm) in flatTracks) {
                if (nm.equals("video track", ignoreCase = true) ||
                    (pnm.equals("videos", ignoreCase = true) && !nm.equals("signals", ignoreCase = true))
                ) {
                    val trTt = readObj(pidVal) ?: continue
                    val clips = trTt["m_Clips"] as? List<*>
                    if (!clips.isNullOrEmpty()) {
                        hasVideo = true
                        break
                    }
                }
            }
            if (!hasVideo) continue

            patchedAssets++
            val seenAnimClips = HashSet<Long>()
            val animClipStops = HashMap<Long, Double>()
            var maxEnd = 0.0

            val blendKeys = listOf("m_BlendInDuration", "m_BlendOutDuration", "m_EaseInDuration", "m_EaseOutDuration")

            for ((pidVal, nm, pnm) in flatTracks) {
                val trTt = readObj(pidVal) ?: continue
                val isVidTrack = nm.equals("video track", ignoreCase = true) ||
                    (pnm.equals("videos", ignoreCase = true) && !nm.equals("signals", ignoreCase = true))
                var changed = false

                val clips = trTt["m_Clips"] as? List<*>
                if (clips != null) {
                    for (cAny in clips) {
                        val c = cAny as? MutableMap<String, Any?> ?: continue
                        var cStart = (c["m_Start"] as? Number)?.toDouble() ?: 0.0
                        var cDur = (c["m_Duration"] as? Number)?.toDouble() ?: 0.0
                        if (c.containsKey("m_Start")) {
                            cStart /= speed
                            c["m_Start"] = writeNumLike(c["m_Start"], cStart)
                            changed = true
                        }
                        if (c.containsKey("m_Duration")) {
                            cDur /= speed
                            c["m_Duration"] = writeNumLike(c["m_Duration"], cDur)
                            changed = true
                        }
                        for (dk in blendKeys) {
                            if (c.containsKey(dk)) {
                                val dv = (c[dk] as? Number)?.toDouble() ?: 0.0
                                if (dv > 0.0 && dv < 1e20) {
                                    c[dk] = writeNumLike(c[dk], dv / speed)
                                    changed = true
                                }
                            }
                        }
                        if (cStart + cDur > maxEnd) maxEnd = cStart + cDur

                        if (isVidTrack) {
                            c["m_TimeScale"] = writeNumLike(c["m_TimeScale"], 1.0)
                            val apPid = ((c["m_Asset"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
                            if (apPid != 0L && objsByPid[apPid]?.classId == CLASS_MONO_BEHAVIOUR) {
                                val att = readObj(apPid)
                                if (att != null) {
                                    if (att.containsKey("loop")) {
                                        val lv = (att["loop"] as? Number)?.toInt() ?: 0
                                        if (lv != 0) {
                                            att["loop"] = writeNumLike(att["loop"], 0.0)
                                            dirtyPids.add(apPid)
                                        }
                                    }
                                    if (att.containsKey("preloadTime")) {
                                        val curPre = (att["preloadTime"] as? Number)?.toDouble() ?: 0.3
                                        val targetPre = max(curPre, minOf(cStart, 2.0))
                                        if (targetPre > curPre + 1e-4) {
                                            att["preloadTime"] = writeNumLike(att["preloadTime"], targetPre)
                                            dirtyPids.add(apPid)
                                        }
                                    }
                                }
                            }
                        } else if (c.containsKey("m_TimeScale")) {
                            val curTs = ((c["m_TimeScale"] as? Number)?.toDouble() ?: 1.0).let { if (it == 0.0) 1.0 else it }
                            c["m_TimeScale"] = writeNumLike(c["m_TimeScale"], curTs * speed)
                            changed = true
                        }
                    }
                }

                // Scale infinite / recorded AnimationClips
                var icOffset = (trTt["m_InfiniteClipTimeOffset"] as? Number)?.toDouble() ?: 0.0
                if (icOffset != 0.0) {
                    icOffset /= speed
                    trTt["m_InfiniteClipTimeOffset"] = writeNumLike(trTt["m_InfiniteClipTimeOffset"], icOffset)
                    changed = true
                }
                for (refKey in listOf("m_InfiniteClip", "m_AnimClip")) {
                    val refMap = trTt[refKey] as? Map<String, Any?> ?: continue
                    val acPid = (refMap["m_PathID"] as? Number)?.toLong() ?: 0L
                    if (acPid == 0L) continue
                    val acObj = objsByPid[acPid] ?: continue
                    if (acObj.classId != CLASS_ANIMATION_CLIP) continue
                    if (seenAnimClips.add(acPid)) {
                        val acTt = readObj(acPid)
                        if (acTt != null) {
                            val newStop = scaleAnimationClipSpeed(acTt, speed)
                            dirtyPids.add(acPid)
                            animClipStops[acPid] = newStop
                        }
                    }
                    val stopT = animClipStops[acPid] ?: 0.0
                    if (stopT + max(0.0, icOffset) > maxEnd) maxEnd = stopT + max(0.0, icOffset)
                }

                // Shift signal / damage markers
                val markersWrap = trTt["m_Markers"] as? Map<String, Any?>
                val markers = markersWrap?.get("m_Objects") as? List<*>
                if (markers != null) {
                    for (mrAny in markers) {
                        val mPid = ((mrAny as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
                        if (mPid == 0L || objsByPid[mPid]?.classId != CLASS_MONO_BEHAVIOUR) continue
                        val mTt = readObj(mPid) ?: continue
                        if (mTt.containsKey("m_Time")) {
                            val mt = ((mTt["m_Time"] as? Number)?.toDouble() ?: 0.0) / speed
                            mTt["m_Time"] = writeNumLike(mTt["m_Time"], mt)
                            dirtyPids.add(mPid)
                            if (mt > maxEnd) maxEnd = mt
                        }
                    }
                }

                if (changed) dirtyPids.add(pidVal)
            }

            if (maxEnd > 0.0) {
                tt["m_DurationMode"] = writeNumLike(tt["m_DurationMode"], 1.0) // FixedLength
                val fixedRounded = round(maxEnd * 1_000_000.0) / 1_000_000.0
                tt["m_FixedDuration"] = writeNumLike(tt["m_FixedDuration"], fixedRounded)
                dirtyPids.add(obj.pathId)
            }
        }

        if (dirtyPids.isEmpty()) {
            return origBundleBytes to patchedAssets
        }

        val replacements = LinkedHashMap<Long, ByteArray>(dirtyPids.size)
        for (pid in dirtyPids) {
            val obj = objsByPid[pid] ?: continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val map = parsedCache[pid] ?: continue
            replacements[pid] = UnityTypeTree.writeObject(root, map)
        }
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, replacements)
        return UnityFsBundle.pack(bundle) to patchedAssets
    }
}
