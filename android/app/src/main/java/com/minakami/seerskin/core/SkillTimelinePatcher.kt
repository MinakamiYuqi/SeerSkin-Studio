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

    private const val CLASS_VIDEO_PLAYER = 328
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

    // ------------------------------------------------------------------
    // Battle Video Direct Audio (DefaultPackage/game_ui_battle VideoPlayer)
    // ------------------------------------------------------------------
    @Suppress("UNCHECKED_CAST")
    fun readBattleVideoDirectAudioEnabled(bundleBytes: ByteArray): Boolean {
        val bundle = UnityFsBundle.unpack(bundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val modes = ArrayList<Int>()
        for (obj in sf.objects) {
            if (obj.classId != CLASS_VIDEO_PLAYER) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            modes.add((tt["m_AudioOutputMode"] as? Number)?.toInt() ?: 0)
        }
        return modes.isNotEmpty() && modes.all { it == 2 }
    }

    @Suppress("UNCHECKED_CAST")
    fun patchBattleVideoDirectAudio(bundleBytes: ByteArray, enable: Boolean): Pair<ByteArray, Int> {
        val bundle = UnityFsBundle.unpack(bundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val replacements = LinkedHashMap<Long, ByteArray>()
        var patched = 0
        for (obj in sf.objects) {
            if (obj.classId != CLASS_VIDEO_PLAYER) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            tt["m_AudioOutputMode"] = writeNumLike(tt["m_AudioOutputMode"], if (enable) 2.0 else 0.0)
            if (enable) {
                val curCnt = (tt["m_ControlledAudioTrackCount"] as? Number)?.toInt() ?: 0
                tt["m_ControlledAudioTrackCount"] = writeNumLike(tt["m_ControlledAudioTrackCount"], max(1, curCnt).toDouble())
                tt["m_EnabledAudioTracks"] = mutableListOf(true)
                tt["m_DirectAudioVolumes"] = mutableListOf(1.0f)
                tt["m_DirectAudioMutes"] = mutableListOf(false)
            }
            replacements[obj.pathId] = UnityTypeTree.writeObject(root, tt)
            patched++
        }
        if (patched == 0) throw IllegalStateException("game_ui_battle 中未找到 VideoPlayer 组件")
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, replacements)
        return UnityFsBundle.pack(bundle) to patched
    }

    // ------------------------------------------------------------------
    // Arbitrary-Pet HD MP4 Skill Ultimate Virtual Bundle & Sequence Injection
    // ------------------------------------------------------------------
    private fun inspectMp4QuickStats(mp4Bytes: ByteArray): Triple<Double, Int, Pair<List<Int>, List<Int>>> {
        var fps = 30.0
        var frameCnt = 90
        val audCh = ArrayList<Int>()
        val audSr = ArrayList<Int>()
        try {
            val dur = Mp4SpeedPatcher.readMvhdDurationSec(mp4Bytes) ?: 0.0
            if (dur > 0.05) {
                frameCnt = max(1, (dur * fps).toInt())
            }
            // Quick scan for 'soun' + 'mp4a' audio track metadata
            val str = String(mp4Bytes, 0, minOf(mp4Bytes.size, 512 * 1024), Charsets.ISO_8859_1)
            val tailStart = max(0, mp4Bytes.size - 512 * 1024)
            val tailStr = if (tailStart > 0) String(mp4Bytes, tailStart, mp4Bytes.size - tailStart, Charsets.ISO_8859_1) else ""
            val hasSoun = str.contains("soun") || tailStr.contains("soun")
            if (hasSoun) {
                audCh.add(2)
                audSr.add(48000)
            }
        } catch (_: Throwable) {
        }
        return Triple(fps, frameCnt, audCh to audSr)
    }

    data class VirtualVideoBundleResult(
        val bundleBytes: ByteArray,
        val bundleName: String,
        val primaryAssetPath: String,
        val allAssetPaths: List<String>,
    )

    /**
     * Package any MP4 into a standalone UnityFS VideoClip bundle matching official pgame_videos_* layout,
     * renaming internal CAB-* & .resource to avoid Unity duplicate-CAB collisions.
     * Registers all unique `Assets/Game/Videos/<pid>/<videoName>.mp4` aliases in m_Container (zero extra bytes).
     */
    @Suppress("UNCHECKED_CAST")
    fun buildVirtualVideoClipBundle(
        templateBundleBytes: ByteArray,
        petId: String,
        videoName: String,
        mp4Bytes: ByteArray,
        extraAliasPids: List<String> = emptyList(),
    ): VirtualVideoBundleResult {
        require(Mp4SpeedPatcher.isValidMp4(mp4Bytes)) { "所选文件不是有效的 MP4 视频（缺少 ftyp 头）" }
        val bundle = UnityFsBundle.unpack(templateBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val resNode = bundle.findNodeBySuffix(".resource")
            ?: throw IllegalStateException("模板视频包缺少 .resource 流文件")

        val aliasPids = (listOf(petId) + extraAliasPids)
            .map { it.trim() }
            .filter { it.isNotEmpty() && it.all { ch -> ch.isDigit() } && it != "0" }
            .distinct()
        val allAssetPaths = aliasPids.map { "Assets/Game/Videos/$it/$videoName.mp4" }
        val assetPath = allAssetPaths.first()
        val bundleName = "seerskin_vid_${petId}_${videoName}".lowercase()
        val newCab = "CAB-" + YooManifest.computeMd5("${bundleName}_${mp4Bytes.size}".toByteArray(Charsets.UTF_8))
        val newResName = "$newCab.resource"

        val (fps, frameCnt, audPair) = inspectMp4QuickStats(mp4Bytes)
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val replacements = LinkedHashMap<Long, ByteArray>()
        var patchedClip = false

        for (obj in sf.objects) {
            if (obj.classId != CLASS_VIDEO_CLIP) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            tt["m_Name"] = videoName
            if (tt.containsKey("m_OriginalPath")) tt["m_OriginalPath"] = assetPath
            tt["m_FrameRate"] = fps
            tt["m_FrameCount"] = writeNumLike(tt["m_FrameCount"], frameCnt.toDouble())
            if (audPair.first.isNotEmpty()) {
                tt["m_AudioChannelCount"] = audPair.first.map { it.toShort() }.toMutableList()
                tt["m_AudioSampleRate"] = audPair.second.map { it.toLong() }.toMutableList()
                tt["m_AudioLanguage"] = mutableListOf("")
            } else {
                clearArrayField(tt, "m_AudioChannelCount")
                clearArrayField(tt, "m_AudioSampleRate")
                clearArrayField(tt, "m_AudioLanguage")
            }
            val er = (tt["m_ExternalResources"] as? MutableMap<String, Any?>) ?: LinkedHashMap()
            er["m_Source"] = "archive:/$newCab/$newResName"
            er["m_Offset"] = 0L
            er["m_Size"] = mp4Bytes.size.toLong()
            tt["m_ExternalResources"] = er
            replacements[obj.pathId] = UnityTypeTree.writeObject(root, tt)
            patchedClip = true
            break
        }
        require(patchedClip) { "模板视频包中未找到 VideoClip 对象" }

        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, replacements)
        mainNode.name = newCab
        resNode.name = newResName
        resNode.data = mp4Bytes
        UnityFsBundle.rewriteAssetBundleContainerPaths(bundle, allAssetPaths.map { it.lowercase() }, bundleName)
        return VirtualVideoBundleResult(UnityFsBundle.pack(bundle), bundleName, assetPath, allAssetPaths)
    }

    @Suppress("UNCHECKED_CAST")
    private fun deepCopyTree(v: Any?): Any? = when (v) {
        is Map<*, *> -> {
            val out = LinkedHashMap<String, Any?>(v.size)
            for ((k, vv) in v) out[k.toString()] = deepCopyTree(vv)
            out
        }
        is List<*> -> v.mapTo(ArrayList<Any?>(v.size)) { deepCopyTree(it) }
        is IntArray -> v.copyOf()
        is ByteArray -> v.copyOf()
        is FloatArray -> v.copyOf()
        else -> v
    }

    /**
     * Inject or replace `moves_<skillId>` inside a pet's SwfClipAsset with `event_video_<videoName>`.
     * Supports `sourceSeqMode`:
     *   - "__hit_tail__:auto" (recommended: skips long windup, keeps short hit & recovery tail)
     *   - "__instant__" (8-frame instant damage trigger after video finishes)
     *   - "attack" / "sa" / "cp" (full sequence playback after video)
     */
    @Suppress("UNCHECKED_CAST")
    fun injectSkillVideoSequence(
        petBundleBytes: ByteArray,
        skillId: Int,
        videoName: String,
        sourceSeqMode: String = "__hit_tail__:auto",
        skillCategory: Int = 2,
        triggerFrame: Int = 0,
    ): Pair<ByteArray, String> {
        val bundle = UnityFsBundle.unpack(petBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val targetSeqName = "moves_$skillId"
        val eventLabel = "event_video_$videoName"
        val replacements = LinkedHashMap<Long, ByteArray>()
        var chosenBaseName = ""

        for (obj in sf.objects) {
            if (obj.classId != CLASS_MONO_BEHAVIOUR) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            if (!root.children.any { it.name == "Sequences" }) continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val seqs = (tt["Sequences"] as? MutableList<Any?>) ?: continue

            val byName = LinkedHashMap<String, Map<String, Any?>>()
            for (sqAny in seqs) {
                val sq = sqAny as? Map<String, Any?> ?: continue
                val nm = sq["Name"] as? String ?: continue
                byName[nm] = sq
            }

            val catPref = when (skillCategory) {
                1 -> "attack"
                2 -> "sa"
                4 -> "cp"
                else -> "sa"
            }
            val isInstant = sourceSeqMode == "__instant__"
            val isHitTail = sourceSeqMode.startsWith("__hit_tail__")
            val explicitBase = if (isHitTail) sourceSeqMode.substringAfter(":", "auto") else sourceSeqMode

            val baseSeq = when {
                isInstant -> byName["standby"] ?: byName[catPref] ?: byName.values.firstOrNull()
                explicitBase != "auto" && byName.containsKey(explicitBase) -> byName[explicitBase]
                byName.containsKey(targetSeqName) -> byName[targetSeqName]
                byName.containsKey(catPref) -> byName[catPref]
                else -> listOf("attack", "sa", "cp", "standby").firstNotNullOfOrNull { byName[it] } ?: byName.values.firstOrNull()
            } ?: throw IllegalStateException("精灵模型包中未找到可用动作序列")

            chosenBaseName = baseSeq["Name"] as? String ?: catPref
            val cloned = deepCopyTree(baseSeq) as MutableMap<String, Any?>
            cloned["Name"] = targetSeqName
            val origFrames = (cloned["Frames"] as? MutableList<Any?>) ?: ArrayList()
            require(origFrames.isNotEmpty()) { "动作序列 $chosenBaseName 帧列表为空" }

            // Clean any stale event_video_ labels from cloned frames
            for (frAny in origFrames) {
                val fr = frAny as? MutableMap<String, Any?> ?: continue
                val lbs = (fr["Labels"] as? MutableList<Any?>) ?: continue
                lbs.removeAll { it.toString().startsWith("event_video_") }
            }

            val finalFrames: MutableList<Any?> = when {
                isInstant -> {
                    val f0 = deepCopyTree(origFrames[0]) as MutableMap<String, Any?>
                    val out = ArrayList<Any?>(8)
                    for (i in 0 until 8) {
                        val fi = deepCopyTree(f0) as MutableMap<String, Any?>
                        val lbs = ArrayList<Any?>()
                        if (i == 0) lbs.add(eventLabel)
                        if (i == 3) lbs.add("action_hit")
                        if (i == 7) lbs.add("action_end")
                        fi["Labels"] = lbs
                        out.add(fi)
                    }
                    out
                }
                isHitTail -> {
                    var hitIdx = -1
                    for (i in origFrames.indices) {
                        val lbs = ((origFrames[i] as? Map<*, *>)?.get("Labels") as? List<*>) ?: continue
                        if (lbs.any { it.toString() == "action_hit" }) {
                            hitIdx = i
                            break
                        }
                    }
                    val startIdx = if (hitIdx > 8) max(0, hitIdx - 6) else 0
                    val sliced = ArrayList<Any?>(origFrames.subList(startIdx, origFrames.size))
                    if (sliced.isEmpty()) sliced.add(origFrames.last())
                    val f0 = sliced[0] as MutableMap<String, Any?>
                    val lbs0 = (f0["Labels"] as? MutableList<Any?>) ?: ArrayList<Any?>().also { f0["Labels"] = it }
                    if (lbs0.none { it.toString() == eventLabel }) lbs0.add(0, eventLabel)
                    val lastF = sliced.last() as MutableMap<String, Any?>
                    val lbsLast = (lastF["Labels"] as? MutableList<Any?>) ?: ArrayList<Any?>().also { lastF["Labels"] = it }
                    if (lbsLast.none { it.toString() == "action_end" }) lbsLast.add("action_end")
                    sliced
                }
                else -> {
                    val tf = triggerFrame.coerceIn(0, origFrames.lastIndex)
                    val ft = origFrames[tf] as MutableMap<String, Any?>
                    val lbt = (ft["Labels"] as? MutableList<Any?>) ?: ArrayList<Any?>().also { ft["Labels"] = it }
                    if (lbt.none { it.toString() == eventLabel }) lbt.add(0, eventLabel)
                    origFrames
                }
            }

            cloned["Frames"] = finalFrames
            val existIdx = seqs.indexOfFirst { (it as? Map<*, *>)?.get("Name") == targetSeqName }
            if (existIdx >= 0) seqs[existIdx] = cloned else seqs.add(cloned)
            tt["Sequences"] = seqs
            replacements[obj.pathId] = UnityTypeTree.writeObject(root, tt)
            break
        }
        require(replacements.isNotEmpty()) { "精灵模型包中未找到 SwfClipAsset.Sequences，暂不支持绑定该模型" }
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, replacements)
        return UnityFsBundle.pack(bundle) to chosenBaseName
    }

    /**
     * Clone any existing `moves_*` / `sa5` exclusive ultimate sequence inside a skin/SWF bundle
     * onto `moves_<targetFifthSkillId>` at install time (mirrors PC `rewrite_pet_bundle_inherit_moves`).
     */
    @Suppress("UNCHECKED_CAST")
    fun rewritePetBundleInheritMoves(
        petBundleBytes: ByteArray,
        targetFifthSkillId: Int,
    ): Pair<ByteArray, List<String>> {
        if (targetFifthSkillId <= 0) return petBundleBytes to emptyList()
        val bundle = UnityFsBundle.unpack(petBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val targetName = "moves_$targetFifthSkillId"
        val movesPat = Regex("^moves_\\d+(_\\d+)?$")
        val added = ArrayList<String>()
        val replacements = LinkedHashMap<Long, ByteArray>()

        for (obj in sf.objects) {
            if (obj.classId != CLASS_MONO_BEHAVIOUR) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            if (!root.children.any { it.name == "Sequences" }) continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val seqs = (tt["Sequences"] as? MutableList<Any?>) ?: continue
            val existingNames = seqs.mapNotNull { (it as? Map<*, *>)?.get("Name")?.toString() }.toHashSet()
            if (targetName in existingNames) break
            var srcMoves = seqs.mapNotNull { it as? Map<String, Any?> }.filter {
                movesPat.matches(it["Name"]?.toString().orEmpty())
            }
            if (srcMoves.isEmpty()) {
                srcMoves = seqs.mapNotNull { it as? Map<String, Any?> }.filter {
                    it["Name"]?.toString() == "sa5"
                }
            }
            if (srcMoves.isEmpty()) break
            if (srcMoves.size == 1) {
                val cloned = deepCopyTree(srcMoves[0]) as MutableMap<String, Any?>
                val srcNm = srcMoves[0]["Name"]?.toString().orEmpty()
                cloned["Name"] = targetName
                seqs.add(cloned)
                added.add("$srcNm -> $targetName")
            } else {
                for ((idx, sm) in srcMoves.withIndex()) {
                    val nm = if (idx == 0) targetName else "${targetName}_$idx"
                    if (nm in existingNames) continue
                    val cloned = deepCopyTree(sm) as MutableMap<String, Any?>
                    val srcNm = sm["Name"]?.toString().orEmpty()
                    cloned["Name"] = nm
                    seqs.add(cloned)
                    added.add("$srcNm -> $nm")
                }
            }
            if (added.isNotEmpty()) {
                tt["Sequences"] = seqs
                replacements[obj.pathId] = UnityTypeTree.writeObject(root, tt)
            }
            break
        }
        if (replacements.isEmpty()) return petBundleBytes to emptyList()
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, replacements)
        return UnityFsBundle.pack(bundle) to added
    }

    /**
     * Surgically remove injected `moves_<skillId>` sequence(s) from a shared `ppets_*` bundle
     * (used when reverting a single reused-skin video while another active record shares the same model bundle).
     */
    @Suppress("UNCHECKED_CAST")
    fun removeSkillVideoSequences(
        petBundleBytes: ByteArray,
        skillIds: Set<Int>,
    ): ByteArray? {
        if (skillIds.isEmpty()) return null
        val bundle = UnityFsBundle.unpack(petBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val targetNames = skillIds.map { "moves_$it" }.toSet()
        val replacements = LinkedHashMap<Long, ByteArray>()

        for (obj in sf.objects) {
            if (obj.classId != CLASS_MONO_BEHAVIOUR) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            if (!root.children.any { it.name == "Sequences" }) continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val seqs = (tt["Sequences"] as? MutableList<Any?>) ?: continue
            val removed = seqs.removeAll { (it as? Map<*, *>)?.get("Name")?.toString() in targetNames }
            if (removed) {
                tt["Sequences"] = seqs
                replacements[obj.pathId] = UnityTypeTree.writeObject(root, tt)
            }
            break
        }
        if (replacements.isEmpty()) return null
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, replacements)
        return UnityFsBundle.pack(bundle)
    }
}
