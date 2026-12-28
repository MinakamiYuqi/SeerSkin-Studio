package com.minakami.seerskin.core

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import kotlin.math.roundToInt

/**
 * Pure-Kotlin Unity 2022.3 AudioSource/AudioClip & Signboard/Skill Voice Bundle Builder (JVM-testable!):
 *  1. Main-Screen Lobby Signboard Voice (`buildVirtualPetSpeakerBundle`):
 *     Clones official `game_audios_cv_petspeaker` AudioClip template, embeds PCM16 FSB5, and targets
 *     `Assets/Game/Audios/CV/petSpeaker/<voiceId>.wav`.
 *  2. Native AudioSource + AudioClip Injector (`injectAudioSourceIntoBundle`):
 *     Extracts raw SerializedType blobs + template objects for AudioSource (82) & AudioClip (83) from
 *     existing official game bundles (`audioSourceTemplateBundle` + `audioClipTemplateBundle`), cleanly
 *     appends missing SerializedTypes & new objects into any Prefab SerializedFile v22, attaches the
 *     PlayOnAwake AudioSource to root GameObject (with optional 3D spatial battle-only gate so bag/skin
 *     previews stay silent!), and appends PCM16 FSB5 `.resource`.
 *  3. Virtual Transparent `.skill.prefab` Skill Voice Bundle (`buildVirtualSkillVoiceBundle`):
 *     Builds a tiny transparent SwfClip lasting `durSec * speedGuard` (25fps) + embedded 2D AudioSource
 *     so binding via `PetFightSkinSkillReplace.bytes` plays custom voice for any of a pet's skills!
 */
object VoiceStudioPatcher {

    private const val CLASS_GAME_OBJECT = 1
    private const val CLASS_TEXTURE2D = 28
    private const val CLASS_AUDIO_SOURCE = 82
    private const val CLASS_AUDIO_CLIP = 83
    private const val CLASS_MONO_BEHAVIOUR = 114
    private const val CLASS_ASSET_BUNDLE = 142

    data class RawSerializedTypeBlob(
        val classId: Int,
        val rawBytes: ByteArray,
        val rootNode: UnityTypeTree.Node,
    )

    data class SerializedFileRegions(
        val prefixBeforeTypes: ByteArray, // header + unityVer + platform + enableTypeTree
        val typeBlobs: List<ByteArray>,
        val typeClassIds: List<Int>,
        val objectsStartOff: Int,
        val suffixAfterObjects: ByteArray, // scriptTypes + externals + refTypes + userInfo
    )

    private fun md5Hex(s: String): String =
        MessageDigest.getInstance("MD5").digest(s.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }

    /**
     * Exact SerializedFile v22 section splitter so we can safely append new SerializedTypes & Objects
     * without touching any unrelated sections (ScriptTypes, Externals, RefTypes, UserInfo).
     */
    fun splitSerializedFileRegions(raw: ByteArray): SerializedFileRegions {
        val hdrBe = ByteBuffer.wrap(raw).order(ByteOrder.BIG_ENDIAN)
        val ver = hdrBe.getInt(8)
        require(ver >= 22) { "仅支持 Unity SerializedFile v22+，当前=$ver" }
        val le = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)

        var pos = 48
        while (pos < raw.size && raw[pos] != 0.toByte()) pos++
        pos++ // unityVersion null
        pos += 4 // targetPlatform
        val enableTypeTree = raw[pos].toInt() != 0
        pos += 1
        val prefixBeforeTypes = raw.copyOfRange(0, pos)

        val typeCount = le.getInt(pos)
        pos += 4
        val typeBlobs = ArrayList<ByteArray>(typeCount)
        val typeClassIds = ArrayList<Int>(typeCount)

        for (i in 0 until typeCount) {
            val tStart = pos
            val classId = le.getInt(pos)
            pos += 4
            pos += 1 // isStrippedType
            val scriptTypeIndex = le.getShort(pos).toInt()
            pos += 2
            pos += if (classId == 114 || scriptTypeIndex >= 0) 32 else 16
            if (enableTypeTree) {
                val nodeCount = le.getInt(pos)
                val strBufSize = le.getInt(pos + 4)
                pos += 8 + nodeCount * 32 + strBufSize
                val depCount = le.getInt(pos)
                pos += 4 + depCount * 4
            }
            typeBlobs.add(raw.copyOfRange(tStart, pos))
            typeClassIds.add(classId)
        }

        val objectsStartOff = pos
        val objCount = le.getInt(pos)
        pos += 4
        pos = (pos + 3) and 3.inv()
        val objectsEndOff = pos + objCount * 24

        val sf = UnityFsBundle.parseSerializedFile(raw)
        val suffixAfterObjects = raw.copyOfRange(objectsEndOff, sf.metadataEndOff)
        return SerializedFileRegions(
            prefixBeforeTypes = prefixBeforeTypes,
            typeBlobs = typeBlobs,
            typeClassIds = typeClassIds,
            objectsStartOff = objectsStartOff,
            suffixAfterObjects = suffixAfterObjects,
        )
    }

    /**
     * Extract a raw SerializedType blob + sample parsed TypeTree dict for a given Unity ClassID.
     */
    fun extractTemplateFromBundle(
        templateBundleBytes: ByteArray,
        targetClassId: Int,
    ): Pair<RawSerializedTypeBlob, MutableMap<String, Any?>> {
        val bundle = UnityFsBundle.unpack(templateBundleBytes)
        for (node in bundle.nodes) {
            if (node.name.endsWith(".resS") || node.name.endsWith(".resource")) continue
            val sf = try { UnityFsBundle.parseSerializedFile(node.data) } catch (_: Throwable) { continue }
            val obj = sf.objects.firstOrNull { it.classId == targetClassId } ?: continue
            val types = UnityTypeTree.parseTypesFromSerializedFile(node.data)
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val regions = splitSerializedFileRegions(node.data)
            val rawTypeBlob = regions.typeBlobs.getOrNull(obj.typeId) ?: continue
            val sampleDict = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            return RawSerializedTypeBlob(targetClassId, rawTypeBlob, root) to sampleDict
        }
        throw IllegalArgumentException("模板包中未找到 ClassID=$targetClassId 对象")
    }

    /**
     * Rebuild SerializedFile v22 replacing/removing existing objects AND appending new Types & Objects.
     */
    fun rebuildSerializedFileExtended(
        raw: ByteArray,
        replacements: Map<Long, ByteArray> = emptyMap(),
        removePathIds: Set<Long> = emptySet(),
        extraTypes: List<ByteArray> = emptyList(),
        extraObjects: List<Triple<Long, Int, ByteArray>> = emptyList(), // (pathId, typeId, payload)
    ): ByteArray {
        val sf = UnityFsBundle.parseSerializedFile(raw)
        val regions = splitSerializedFileRegions(raw)

        val keptObjs = sf.objects.filter { it.pathId !in removePathIds }
        val totalTypes = regions.typeBlobs.size + extraTypes.size
        val totalObjs = keptObjs.size + extraObjects.size

        // 1) Build new metadata section (header placeholder + prefix + types + objects + suffix)
        val metaOut = ByteArrayOutputStream(sf.metadataEndOff + 4096)
        metaOut.write(regions.prefixBeforeTypes)
        writeIntLE(metaOut, totalTypes)
        for (tb in regions.typeBlobs) metaOut.write(tb)
        for (et in extraTypes) metaOut.write(et)

        writeIntLE(metaOut, totalObjs)
        val objPad = (-metaOut.size()) and 3
        if (objPad > 0) metaOut.write(ByteArray(objPad))
        val objTableStart = metaOut.size()
        metaOut.write(ByteArray(totalObjs * 24)) // placeholder for object entries
        metaOut.write(regions.suffixAfterObjects)

        val newMetaSize = metaOut.size() - 48
        val paddedDataOffset = maxOf(
            if (sf.dataOffset >= 4096L) 4096 else 0,
            (metaOut.size() + 15) and 15.inv(),
        )
        if (paddedDataOffset > metaOut.size()) {
            metaOut.write(ByteArray(paddedDataOffset - metaOut.size()))
        }
        val headerAndMeta = metaOut.toByteArray()

        // 2) Build 8-byte aligned data section
        val dataOut = ByteArrayOutputStream()
        val entries = ArrayList<Triple<Long, Int, Pair<Long, Int>>>(totalObjs) // (pathId, typeId, (start, size))

        for (obj in keptObjs) {
            val pad = (-dataOut.size()) and 7
            if (pad > 0) dataOut.write(ByteArray(pad))
            val start = dataOut.size().toLong()
            val payload = replacements[obj.pathId] ?: sf.objectBytes(obj)
            dataOut.write(payload)
            entries.add(Triple(obj.pathId, obj.typeId, start to payload.size))
        }
        for ((pid, tid, payload) in extraObjects) {
            val pad = (-dataOut.size()) and 7
            if (pad > 0) dataOut.write(ByteArray(pad))
            val start = dataOut.size().toLong()
            dataOut.write(payload)
            entries.add(Triple(pid, tid, start to payload.size))
        }
        val dataBytes = dataOut.toByteArray()
        val totalFileSize = (headerAndMeta.size + dataBytes.size).toLong()

        // 3) Fill object table (little-endian) + header fields (big-endian)
        val le = ByteBuffer.wrap(headerAndMeta).order(ByteOrder.LITTLE_ENDIAN)
        for (i in entries.indices) {
            val (pid, tid, span) = entries[i]
            val eOff = objTableStart + i * 24
            le.putLong(eOff, pid)
            le.putLong(eOff + 8, span.first)
            le.putInt(eOff + 16, span.second)
            le.putInt(eOff + 20, tid)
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

    private fun writeIntLE(out: ByteArrayOutputStream, v: Int) {
        out.write(v and 0xFF)
        out.write((v ushr 8) and 0xFF)
        out.write((v ushr 16) and 0xFF)
        out.write((v ushr 24) and 0xFF)
    }

    @Suppress("UNCHECKED_CAST")
    private fun makeCurveKf(t: Float, v: Float): MutableMap<String, Any?> = linkedMapOf(
        "time" to t,
        "value" to v,
        "inSlope" to 0f,
        "outSlope" to 0f,
        "tangentMode" to 0,
        "weightedMode" to 0,
        "inWeight" to 0.33333334f,
        "outWeight" to 0.33333334f,
    )

    @Suppress("UNCHECKED_CAST")
    private fun applySpatialGate(asDict: MutableMap<String, Any?>, battleOnly: Boolean) {
        // 3D spatial rolloff gate: battle camera is close (dist < 15), whereas bag/skin UI camera is far away!
        if (battleOnly) {
            asDict["panLevelCustomCurve"] = linkedMapOf(
                "m_Curve" to mutableListOf(makeCurveKf(0f, 1f)),
                "m_PreInfinity" to 2,
                "m_PostInfinity" to 2,
                "m_RotationOrder" to 4,
            )
            asDict["rolloffMode"] = 2 // CustomRolloff
            asDict["MinDistance"] = 1f
            asDict["MaxDistance"] = 120f
            asDict["rolloffCustomCurve"] = linkedMapOf(
                "m_Curve" to mutableListOf(
                    makeCurveKf(0f, 1f),
                    makeCurveKf(0.25f, 1f),
                    makeCurveKf(0.30f, 0f),
                    makeCurveKf(1f, 0f),
                ),
                "m_PreInfinity" to 2,
                "m_PostInfinity" to 2,
                "m_RotationOrder" to 4,
            )
        } else {
            asDict["panLevelCustomCurve"] = linkedMapOf(
                "m_Curve" to mutableListOf(makeCurveKf(0f, 0f)),
                "m_PreInfinity" to 2,
                "m_PostInfinity" to 2,
                "m_RotationOrder" to 4,
            )
        }
    }

    // ------------------------------------------------------------------
    // 1. Virtual Main-Screen Lobby PetSpeaker Voice Bundle
    // ------------------------------------------------------------------
    data class BuiltVoiceBundle(
        val bundleBytes: ByteArray,
        val bundleName: String,
        val assetPath: String,
    )

    @Suppress("UNCHECKED_CAST")
    fun buildVirtualPetSpeakerBundle(
        templateBundleBytes: ByteArray,
        voiceId: String,
        pcmBytes: ByteArray,
        sampleRate: Int,
        channels: Int,
    ): BuiltVoiceBundle {
        val bundle = UnityFsBundle.unpack(templateBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)

        val safeVid = voiceId.replace(Regex("[^A-Za-z0-9_\\-]"), "_").trim('_').ifBlank { "custom" }
        val bundleName = "seerskin_petspeaker_$safeVid".lowercase()
        val assetPath = "Assets/Game/Audios/CV/petSpeaker/$safeVid.wav"
        val newCab = "CAB-${md5Hex("${bundleName}_${pcmBytes.size}")}"
        val newRes = "$newCab.resS"

        val fsbBytes = UnityFsBundle.buildPcm16Fsb5(pcmBytes, sampleRate, channels)
        val nSamples = pcmBytes.size / (2 * channels.coerceAtLeast(1))
        val durSec = if (sampleRate > 0) nSamples.toFloat() / sampleRate.toFloat() else 0f

        val acObjs = sf.objects.filter { it.classId == CLASS_AUDIO_CLIP }
        require(acObjs.isNotEmpty()) { "看板语音模板包中缺少 AudioClip" }
        val keepAc = acObjs.first()
        val removePids = acObjs.drop(1).map { it.pathId }.toSet()

        val acRoot = types[keepAc.typeId].rootNode!!
        val acTr = UnityTypeTree.readObject(acRoot, sf.objectBytes(keepAc))
        acTr["m_Name"] = safeVid
        acTr["m_LoadType"] = 0
        acTr["m_Channels"] = channels
        acTr["m_Frequency"] = sampleRate
        acTr["m_BitsPerSample"] = 16
        acTr["m_Length"] = durSec
        acTr["m_CompressionFormat"] = 0
        acTr["m_PreloadAudioData"] = true
        acTr["m_Resource"] = linkedMapOf(
            "m_Source" to "archive:/$newCab/$newRes",
            "m_Offset" to 0L,
            "m_Size" to fsbBytes.size.toLong(),
        )
        val reps = LinkedHashMap<Long, ByteArray>()
        reps[keepAc.pathId] = UnityTypeTree.writeObject(acRoot, acTr)

        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
            ?: throw IllegalStateException("模板包中缺少 AssetBundle")
        val abRoot = types[abObj.typeId].rootNode!!
        val abTr = UnityTypeTree.readObject(abRoot, sf.objectBytes(abObj))
        abTr["m_Name"] = bundleName
        abTr["m_AssetBundleName"] = bundleName
        abTr["m_PreloadTable"] = mutableListOf(
            linkedMapOf("m_FileID" to 0, "m_PathID" to keepAc.pathId)
        )
        abTr["m_Container"] = mutableListOf(
            mutableListOf(
                assetPath.lowercase(),
                linkedMapOf(
                    "preloadIndex" to 0,
                    "preloadSize" to 1,
                    "asset" to linkedMapOf("m_FileID" to 0, "m_PathID" to keepAc.pathId),
                ),
            )
        )
        reps[abObj.pathId] = UnityTypeTree.writeObject(abRoot, abTr)

        mainNode.name = newCab
        mainNode.data = rebuildSerializedFileExtended(mainNode.data, replacements = reps, removePathIds = removePids)
        bundle.nodes.removeAll { it.name.endsWith(".resS") || it.name.endsWith(".resource") }
        bundle.nodes.add(UnityFsBundle.DirNode(newRes, 0, fsbBytes))
        return BuiltVoiceBundle(UnityFsBundle.pack(bundle), bundleName, assetPath)
    }

    // ------------------------------------------------------------------
    // 2. Native AudioSource + AudioClip Injector (Pet Entrance & Skill Prefab)
    // ------------------------------------------------------------------
    @Suppress("UNCHECKED_CAST")
    fun injectAudioSourceIntoBundle(
        targetBundleBytes: ByteArray,
        asTemplate: Pair<RawSerializedTypeBlob, MutableMap<String, Any?>>,
        acTemplate: Pair<RawSerializedTypeBlob, MutableMap<String, Any?>>,
        pcmBytes: ByteArray,
        sampleRate: Int,
        channels: Int,
        clipName: String = "seerskin_voice",
        volume: Float = 1.0f,
        battleOnlyGate: Boolean = false,
    ): ByteArray {
        val bundle = UnityFsBundle.unpack(targetBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val cabName = mainNode.name
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val regions = splitSerializedFileRegions(mainNode.data)
        val byPid = sf.objects.associateBy { it.pathId }

        val abObj = sf.objects.firstOrNull { it.classId == CLASS_ASSET_BUNDLE }
        var rootGoObj: UnityFsBundle.SfObject? = null
        if (abObj != null) {
            val abRoot = types[abObj.typeId].rootNode
            if (abRoot != null) {
                val abTr = UnityTypeTree.readObject(abRoot, sf.objectBytes(abObj))
                val cont = abTr["m_Container"] as? List<Any?> ?: emptyList()
                for (ent in cont) {
                    val pair = ent as? List<Any?> ?: continue
                    val info = pair.getOrNull(1) as? Map<String, Any?> ?: continue
                    val pid = ((info["asset"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
                    val cand = byPid[pid]
                    if (cand != null && cand.classId == CLASS_GAME_OBJECT) {
                        rootGoObj = cand
                        break
                    }
                }
            }
        }
        if (rootGoObj == null) {
            rootGoObj = sf.objects.firstOrNull { it.classId == CLASS_GAME_OBJECT }
        }
        require(rootGoObj != null) { "目标 Prefab 包中未找到根 GameObject" }

        val fsbBytes = UnityFsBundle.buildPcm16Fsb5(pcmBytes, sampleRate, channels)
        val nSamples = pcmBytes.size / (2 * channels.coerceAtLeast(1))
        val durSec = if (sampleRate > 0) nSamples.toFloat() / sampleRate.toFloat() else 0f
        val resName = "${cabName}_seerskin_voice.resource"

        val extraTypes = ArrayList<ByteArray>()
        fun ensureType(tpl: RawSerializedTypeBlob): Pair<Int, UnityTypeTree.Node> {
            for (i in regions.typeClassIds.indices) {
                if (regions.typeClassIds[i] == tpl.classId && types.getOrNull(i)?.rootNode != null) {
                    return i to types[i].rootNode!!
                }
            }
            val newIdx = regions.typeClassIds.size + extraTypes.size
            extraTypes.add(tpl.rawBytes)
            return newIdx to tpl.rootNode
        }

        val (acTypeIdx, acRoot) = ensureType(acTemplate.first)
        val (asTypeIdx, asRoot) = ensureType(asTemplate.first)

        // Deep copy template maps via re-serialize roundtrip
        fun cloneMap(root: UnityTypeTree.Node, src: MutableMap<String, Any?>): MutableMap<String, Any?> =
            UnityTypeTree.readObject(root, UnityTypeTree.writeObject(root, src))

        val acDict = cloneMap(acTemplate.first.rootNode, acTemplate.second)
        acDict["m_Name"] = clipName
        acDict["m_LoadType"] = 0
        acDict["m_Channels"] = channels
        acDict["m_Frequency"] = sampleRate
        acDict["m_BitsPerSample"] = 16
        acDict["m_Length"] = durSec
        acDict["m_IsTrackerFormat"] = false
        acDict["m_Ambisonic"] = false
        acDict["m_SubsoundIndex"] = 0
        acDict["m_PreloadAudioData"] = true
        acDict["m_LoadInBackground"] = false
        acDict["m_Legacy3D"] = false
        acDict["m_CompressionFormat"] = 0
        acDict["m_Resource"] = linkedMapOf(
            "m_Source" to "archive:/$cabName/$resName",
            "m_Offset" to 0L,
            "m_Size" to fsbBytes.size.toLong(),
        )

        val existingAc = sf.objects.firstOrNull { o ->
            o.classId == CLASS_AUDIO_CLIP && try {
                val r = types[o.typeId].rootNode
                r != null && UnityTypeTree.readObject(r, sf.objectBytes(o))["m_Name"] == clipName
            } catch (_: Throwable) { false }
        }
        val existingAs = existingAc?.let { ac ->
            sf.objects.firstOrNull { o ->
                o.classId == CLASS_AUDIO_SOURCE && try {
                    val r = types[o.typeId].rootNode
                    val tr = r?.let { UnityTypeTree.readObject(it, sf.objectBytes(o)) }
                    ((tr?.get("m_audioClip") as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() == ac.pathId
                } catch (_: Throwable) { false }
            }
        }

        val reps = LinkedHashMap<Long, ByteArray>()
        val extraObjs = ArrayList<Triple<Long, Int, ByteArray>>()
        val usedPids = sf.objects.map { it.pathId }.toHashSet()

        val acPid = if (existingAc != null) {
            reps[existingAc.pathId] = UnityTypeTree.writeObject(acRoot, acDict)
            existingAc.pathId
        } else {
            var p = 7770001001L
            while (p in usedPids) p++
            usedPids.add(p)
            extraObjs.add(Triple(p, acTypeIdx, UnityTypeTree.writeObject(acRoot, acDict)))
            p
        }

        val asDict = cloneMap(asTemplate.first.rootNode, asTemplate.second)
        asDict["m_GameObject"] = linkedMapOf("m_FileID" to 0, "m_PathID" to rootGoObj.pathId)
        asDict["m_Enabled"] = 1
        asDict["OutputAudioMixerGroup"] = linkedMapOf("m_FileID" to 0, "m_PathID" to 0L)
        asDict["m_audioClip"] = linkedMapOf("m_FileID" to 0, "m_PathID" to acPid)
        asDict["m_PlayOnAwake"] = true
        asDict["m_Volume"] = volume.coerceIn(0f, 1f)
        asDict["m_Pitch"] = 1.0f
        asDict["Loop"] = false
        asDict["Mute"] = false
        asDict["Spatialize"] = false
        asDict["SpatializePostEffects"] = false
        applySpatialGate(asDict, battleOnlyGate)

        val asPid = if (existingAs != null) {
            reps[existingAs.pathId] = UnityTypeTree.writeObject(asRoot, asDict)
            existingAs.pathId
        } else {
            var p = acPid + 1L
            while (p in usedPids) p++
            usedPids.add(p)
            extraObjs.add(Triple(p, asTypeIdx, UnityTypeTree.writeObject(asRoot, asDict)))

            // Attach AudioSource component to root GameObject
            val goRoot = types[rootGoObj.typeId].rootNode!!
            val goTr = UnityTypeTree.readObject(goRoot, sf.objectBytes(rootGoObj))
            val comps = (goTr["m_Component"] as? MutableList<Any?>) ?: mutableListOf<Any?>().also {
                goTr["m_Component"] = it
            }
            comps.add(linkedMapOf("component" to linkedMapOf("m_FileID" to 0, "m_PathID" to p)))
            reps[rootGoObj.pathId] = UnityTypeTree.writeObject(goRoot, goTr)

            // Register new AudioClip & AudioSource in AssetBundle.m_PreloadTable
            if (abObj != null) {
                val abRoot = types[abObj.typeId].rootNode
                if (abRoot != null) {
                    val abTr = UnityTypeTree.readObject(abRoot, sf.objectBytes(abObj))
                    val pt = (abTr["m_PreloadTable"] as? MutableList<Any?>) ?: mutableListOf<Any?>().also {
                        abTr["m_PreloadTable"] = it
                    }
                    pt.add(linkedMapOf("m_FileID" to 0, "m_PathID" to acPid))
                    pt.add(linkedMapOf("m_FileID" to 0, "m_PathID" to p))
                    val cont = abTr["m_Container"] as? List<Any?> ?: emptyList()
                    for (ent in cont) {
                        val info = (ent as? List<Any?>)?.getOrNull(1) as? MutableMap<String, Any?> ?: continue
                        if (((info["preloadIndex"] as? Number)?.toInt() ?: 0) == 0) {
                            info["preloadSize"] = pt.size
                        }
                    }
                    reps[abObj.pathId] = UnityTypeTree.writeObject(abRoot, abTr)
                }
            }
            p
        }
        // Keep variable referenced cleanly
        require(asPid > 0L)

        mainNode.data = rebuildSerializedFileExtended(
            mainNode.data,
            replacements = reps,
            extraTypes = extraTypes,
            extraObjects = extraObjs,
        )
        bundle.nodes.removeAll { it.name == resName }
        bundle.nodes.add(UnityFsBundle.DirNode(resName, 0, fsbBytes))
        return UnityFsBundle.pack(bundle)
    }

    // ------------------------------------------------------------------
    // 3. Virtual Transparent `.skill.prefab` Skill Voice Bundle
    // ------------------------------------------------------------------
    @Suppress("UNCHECKED_CAST")
    fun buildVirtualSkillVoiceBundle(
        ppetsSkeletonBundleBytes: ByteArray,
        asTemplate: Pair<RawSerializedTypeBlob, MutableMap<String, Any?>>,
        acTemplate: Pair<RawSerializedTypeBlob, MutableMap<String, Any?>>,
        virtualSkillId: Int,
        pcmBytes: ByteArray,
        sampleRate: Int,
        channels: Int,
        speedGuard: Float = 2.0f,
    ): BuiltVoiceBundle {
        val bundle = UnityFsBundle.unpack(ppetsSkeletonBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)

        val safeTag = virtualSkillId.toString()
        val bundleName = "seerskin_skillvoice_$safeTag"
        val assetPath = "Assets/Game/Prefabs/Swf/skill/$safeTag/$safeTag.skill.prefab"
        val newCab = "CAB-${md5Hex("${bundleName}_${pcmBytes.size}_$speedGuard")}"

        val nSamples = pcmBytes.size / (2 * channels.coerceAtLeast(1))
        val durSec = if (sampleRate > 0) nSamples.toFloat() / sampleRate.toFloat() else 1.0f
        val guard = speedGuard.coerceIn(0.5f, 10.0f)
        val fps = 25.0f
        val holdFrames = (durSec * fps * guard).roundToInt().coerceIn(6, 600)

        val reps = LinkedHashMap<Long, ByteArray>()
        val tinyRgba = ByteArray(4 * 4 * 4) // 4x4 transparent RGBA32

        for (obj in sf.objects) {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            when (obj.classId) {
                CLASS_TEXTURE2D -> {
                    val tr = UnityTypeTree.readObject(root, sf.objectBytes(obj))
                    tr["m_Width"] = 4
                    tr["m_Height"] = 4
                    tr["m_CompleteImageSize"] = tinyRgba.size
                    tr["m_TextureFormat"] = 4 // RGBA32
                    tr["m_MipCount"] = 1
                    tr["image data"] = tinyRgba
                    tr["m_StreamData"] = linkedMapOf("offset" to 0L, "size" to 0, "path" to "")
                    reps[obj.pathId] = UnityTypeTree.writeObject(root, tr)
                }
                CLASS_GAME_OBJECT -> {
                    val tr = UnityTypeTree.readObject(root, sf.objectBytes(obj))
                    tr["m_Name"] = "$safeTag.skill"
                    reps[obj.pathId] = UnityTypeTree.writeObject(root, tr)
                }
                CLASS_ASSET_BUNDLE -> {
                    val tr = UnityTypeTree.readObject(root, sf.objectBytes(obj))
                    tr["m_Name"] = bundleName
                    tr["m_AssetBundleName"] = bundleName
                    val cont = tr["m_Container"] as? List<Any?>
                    val firstInfo = (cont?.firstOrNull() as? List<Any?>)?.getOrNull(1)
                    if (firstInfo != null) {
                        tr["m_Container"] = mutableListOf(mutableListOf(assetPath.lowercase(), firstInfo))
                    }
                    reps[obj.pathId] = UnityTypeTree.writeObject(root, tr)
                }
                CLASS_MONO_BEHAVIOUR -> {
                    val tr = try { UnityTypeTree.readObject(root, sf.objectBytes(obj)) } catch (_: Throwable) { continue }
                    if (tr.containsKey("Sequences")) {
                        val frames = ArrayList<MutableMap<String, Any?>>(holdFrames)
                        for (fi in 0 until holdFrames) {
                            val lbls = ArrayList<String>(2)
                            if (fi == 0) lbls.add("action_hit")
                            if (fi == holdFrames - 1) lbls.add("action_end")
                            frames.add(
                                linkedMapOf(
                                    "Labels" to lbls,
                                    "MeshData" to linkedMapOf(
                                        "SubMeshes" to mutableListOf<Any?>(),
                                        "Vertices" to mutableListOf<Any?>(),
                                        "UVs" to mutableListOf<Any?>(),
                                        "AddColors" to mutableListOf<Any?>(),
                                        "MulColors" to mutableListOf<Any?>(),
                                    ),
                                    "Materials" to mutableListOf<Any?>(),
                                )
                            )
                        }
                        tr["m_Name"] = "$safeTag.skill"
                        tr["FrameRate"] = fps
                        tr["Sequences"] = mutableListOf(
                            linkedMapOf("Name" to "Default", "Frames" to frames)
                        )
                        reps[obj.pathId] = UnityTypeTree.writeObject(root, tr)
                    } else if (tr.containsKey("_sequence") && tr.containsKey("_clip")) {
                        tr["_sequence"] = "Default"
                        tr["_currentFrame"] = 0
                        reps[obj.pathId] = UnityTypeTree.writeObject(root, tr)
                    } else if (tr.containsKey("sequence") && tr.containsKey("clip")) {
                        tr["sequence"] = "Default"
                        reps[obj.pathId] = UnityTypeTree.writeObject(root, tr)
                    }
                }
            }
        }

        mainNode.name = newCab
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, reps)
        bundle.nodes.removeAll { it.name.endsWith(".resS") || it.name.endsWith(".resource") }
        val baseBytes = UnityFsBundle.pack(bundle)

        val voicedBytes = injectAudioSourceIntoBundle(
            targetBundleBytes = baseBytes,
            asTemplate = asTemplate,
            acTemplate = acTemplate,
            pcmBytes = pcmBytes,
            sampleRate = sampleRate,
            channels = channels,
            clipName = "skill_voice_$safeTag",
            volume = 1.0f,
            battleOnlyGate = false,
        )
        return BuiltVoiceBundle(voicedBytes, bundleName, assetPath)
    }
}
