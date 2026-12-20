package com.minakami.seerskin.core

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs

/**
 * Pure-JVM byte-exact verification suite for SeerSkin Studio Android v1.1.0 core engines.
 * STRICTLY READ-ONLY against local game samples (never writes outside memory).
 */
class AndroidV110EngineTest {

    private val gameRoot = File(
        System.getProperty("seerskin.gameRoot")
            ?: System.getenv("SEERSKIN_GAME_ROOT")
            ?: ""
    )

    @Before
    fun installPureKotlinLz4() {
        // Pure-Kotlin LZ4 block decompressor + literal-only LZ4 compressor for JNI-free JVM tests
        UnityFsBundle.lz4DecompressFn = { src, uncompSize -> lz4BlockDecompress(src, uncompSize) }
        UnityFsBundle.lz4CompressFn = { src -> lz4StoreBlock(src) }
    }

    private fun readManifest(pkg: String): Pair<ByteArray, YooManifest.ParsedManifest> {
        val mdir = File(gameRoot, "Seer_Data/yoo/$pkg/ManifestFiles")
        val ver = File(mdir, "PackageManifest_$pkg.version").readText(Charsets.UTF_8).trim()
        val raw = File(mdir, "PackageManifest_${pkg}_$ver.bytes").readBytes()
        return raw to YooManifest.parse(raw)
    }

    private fun readBundleBytes(pkg: String, m: YooManifest.ParsedManifest, name: String): ByteArray {
        val b = m.bundleByName[name] ?: error("Bundle not found: $pkg/$name")
        val f = File(gameRoot, "Seer_Data/yoo/$pkg/CacheBundleFiles/${b.fhash.take(2)}/${b.fhash}/__data")
        assertTrue("Bundle cache missing: ${f.absolutePath}", f.isFile)
        return f.readBytes()
    }

    @Test
    fun test1_yooManifestRebuildRoundTripAndVirtualAliases() {
        assumeTrue(gameRoot.isDirectory)
        val (defRaw, defM) = readManifest("DefaultPackage")
        val rebuilt = YooManifest.rebuildManifestBytes(defM)
        assertArrayEquals("DefaultPackage rebuild must be byte-exact!", defRaw, rebuilt)

        // Add 5 virtual effect aliases for an unused test ID (99999) then remove them -> byte-exact back to defRaw
        val srcB = defM.bundleByName["skilltimeline_effects_1400871"]!!
        val srcPrefix = "assets/skilltimeline/effects/1400871/"
        val aliases = defM.assetRecords
            .filter { it.bundleId == srcB.index && it.assetPath.lowercase().startsWith(srcPrefix) }
            .map { ar ->
                YooManifest.AssetRecord(
                    address = "",
                    assetPath = "Assets/SkillTimeline/Effects/99999/${ar.assetPath.substringAfterLast('/')}",
                    assetGuid = "",
                    bundleId = srcB.index,
                    dependIds = ar.dependIds.copyOf(),
                )
            }
        assertEquals(5, aliases.size)
        val withAliasesBytes = YooManifest.rebuildManifestBytes(defM, extraAssets = aliases)
        val withAliases = YooManifest.parse(withAliasesBytes)
        for (a in aliases) {
            val found = withAliases.findAssetRecord(a.assetPath)
            assertNotNull("Alias missing: ${a.assetPath}", found)
            assertEquals(srcB.index, found!!.bundleId)
            assertArrayEquals(a.dependIds, found.dependIds)
        }

        val restoredBytes = YooManifest.rebuildManifestBytes(
            withAliases,
            removeAssetPathsLower = aliases.map { it.assetPath.lowercase() }.toSet(),
        )
        assertArrayEquals("Removing aliases must restore exact manifest bytes!", defRaw, restoredBytes)
    }

    @Test
    fun test2_configTablesMonstersAndPolyRoundTrip() {
        assumeTrue(gameRoot.isDirectory)
        val (_, cfgM) = readManifest("ConfigPackage")
        val cfgBytes = readBundleBytes("ConfigPackage", cfgM, "pgame_configs_bytes")
        val bundle = UnityFsBundle.unpack(cfgBytes)
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)

        val (_, monRaw) = UnityFsBundle.findTextAsset(sf, "monsters")!!
        val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)
        assertTrue(monsters.size > 6500)
        assertNotNull(monsters[4950])
        assertNotNull(monsters[1400871])

        val patchedMon = ConfigTables.patchMonstersTextAssetRaw(monRaw, mapOf(4950 to (1400871 to 2900871)))
        val reParsedMon = ConfigTables.parseMonstersTextAssetRaw(patchedMon)
        assertEquals(1400871, reParsedMon[4950]!!.realId)
        assertEquals(2900871, reParsedMon[4950]!!.transform)

        val (_, polyRaw) = UnityFsBundle.findTextAsset(sf, "pet_skin_poly")!!
        val polyOrig = ConfigTables.parsePolyTextAssetRaw(polyRaw)
        assertTrue(polyOrig.entries.isNotEmpty())
        val polyPatched = ConfigTables.patchPolyTextAssetRaw(polyRaw, mapOf(1 to "2900871"))
        val polyAfter = ConfigTables.parsePolyTextAssetRaw(polyPatched)
        assertEquals("2900871", polyAfter.entries.first { it.idx == 1 }.replaceId)
    }

    @Test
    fun test3_unityTypeTreeByteExactRoundTrip() {
        assumeTrue(gameRoot.isDirectory)
        val (_, defM) = readManifest("DefaultPackage")
        val (_, petM) = readManifest("PetAnimPackage")

        val targets = listOf(
            Triple("DefaultPackage", defM, "skilltimeline_timelines_4000"),
            Triple("DefaultPackage", defM, "skilltimeline_timelines_1400871"),
            Triple("DefaultPackage", defM, "skilltimeline_timelines_2900871"),
            Triple("PetAnimPackage", petM, "pskilltimeline_videos_1400871"),
            Triple("PetAnimPackage", petM, "pgame_videos_4853"),
        )
        var totalObjs = 0
        for ((pkg, m, bname) in targets) {
            val b = UnityFsBundle.unpack(readBundleBytes(pkg, m, bname))
            val sfRaw = b.mainSerializedNode().data
            val sf = UnityFsBundle.parseSerializedFile(sfRaw)
            val types = UnityTypeTree.parseTypesFromSerializedFile(sfRaw)
            for (obj in sf.objects) {
                val root = types[obj.typeId].rootNode ?: continue
                val orig = sf.objectBytes(obj)
                val map = UnityTypeTree.readObject(root, orig)
                val rewritten = UnityTypeTree.writeObject(root, map)
                assertArrayEquals("TypeTree round-trip mismatch: $bname obj=${obj.pathId} type=${root.type}", orig, rewritten)
                totalObjs++
            }
        }
        assertTrue("Expected >100 objects verified, got $totalObjs", totalObjs > 100)
    }

    @Suppress("UNCHECKED_CAST")
    private fun inspectVideoTimeline(bundleBytes: ByteArray, tlName: String): Triple<Int, Double, Map<Long, Double>> {
        val b = UnityFsBundle.unpack(bundleBytes)
        val sfRaw = b.mainSerializedNode().data
        val sf = UnityFsBundle.parseSerializedFile(sfRaw)
        val types = UnityTypeTree.parseTypesFromSerializedFile(sfRaw)
        val byPid = sf.objects.associateBy { it.pathId }
        fun rd(pid: Long): Map<String, Any?>? {
            val o = byPid[pid] ?: return null
            val r = types[o.typeId].rootNode ?: return null
            return UnityTypeTree.readObject(r, sf.objectBytes(o))
        }
        for (o in sf.objects) {
            if (o.classId != 114) continue
            val tt = rd(o.pathId) ?: continue
            if (!tt.containsKey("m_Tracks") || tt["m_Name"] != tlName) continue
            val durMode = (tt["m_DurationMode"] as? Number)?.toInt() ?: -1
            val fixedDur = (tt["m_FixedDuration"] as? Number)?.toDouble() ?: 0.0
            val infStops = LinkedHashMap<Long, Double>()
            val seen = HashSet<Long>()
            fun walk(tpid: Long) {
                if (tpid == 0L || !seen.add(tpid)) return
                val tr = rd(tpid) ?: return
                for (rk in listOf("m_InfiniteClip", "m_AnimClip")) {
                    val apid = ((tr[rk] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
                    if (apid != 0L && byPid[apid]?.classId == 74) {
                        val att = rd(apid) ?: continue
                        val mc = att["m_MuscleClip"] as? Map<String, Any?>
                        infStops[apid] = (mc?.get("m_StopTime") as? Number)?.toDouble() ?: 0.0
                    }
                }
                val chs = tr["m_Children"] as? List<*> ?: return
                for (c in chs) {
                    walk(((c as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L)
                }
            }
            for (trRef in tt["m_Tracks"] as? List<*> ?: emptyList<Any>()) {
                walk(((trRef as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L)
            }
            return Triple(durMode, fixedDur, infStops)
        }
        error("Timeline '$tlName' not found")
    }

    @Test
    fun test4_mp4AndSkillTimelineSpeedPatcher() {
        assumeTrue(gameRoot.isDirectory)
        val (_, defM) = readManifest("DefaultPackage")
        val (_, petM) = readManifest("PetAnimPackage")

        // A. Video bundles: exact size + mvhd 1/3 + 4853 audio track muted
        for ((bname, checkAudio) in listOf("pskilltimeline_videos_1400871" to false, "pgame_videos_4853" to true)) {
            val origBytes = readBundleBytes("PetAnimPackage", petM, bname)
            val origB = UnityFsBundle.unpack(origBytes)
            val origMeta = SkillTimelinePatcher.readFirstVideoClipMeta(origB)!!
            val origRes = origB.findNodeBySuffix(".resource")!!.data
            val origMp4 = origRes.copyOfRange(origMeta.offset.toInt(), (origMeta.offset + origMeta.sizeBytes).toInt())
            val origMvhd = Mp4SpeedPatcher.readMvhdDurationSec(origMp4)!!

            val res = SkillTimelinePatcher.patchVideoBundleSpeed(origBytes, 3.0)
            val newB = UnityFsBundle.unpack(res.bundleBytes)
            val newMeta = SkillTimelinePatcher.readFirstVideoClipMeta(newB)!!
            val newRes = newB.findNodeBySuffix(".resource")!!.data
            val newMp4 = newRes.copyOfRange(newMeta.offset.toInt(), (newMeta.offset + newMeta.sizeBytes).toInt())
            val newMvhd = Mp4SpeedPatcher.readMvhdDurationSec(newMp4)!!

            assertEquals("MP4 byte length must stay identical", origMp4.size, newMp4.size)
            assertTrue("mvhd dur mismatch: $newMvhd vs ${origMvhd / 3.0}", abs(newMvhd - (origMvhd / 3.0)) < 0.1)
            if (checkAudio) {
                assertFalse("4853 must have no active 'soun' trak after speed patch", Mp4SpeedPatcher.hasActiveAudioTrack(newMp4))
            }
        }

        // B. SkillTimelines: FixedLength + all InfiniteClips scaled to 1/3
        for ((bname, tlName) in listOf(
            "skilltimeline_timelines_4000" to "hidemove",
            "skilltimeline_timelines_1400871" to "attack",
            "skilltimeline_timelines_2900871" to "sa",
        )) {
            val origBytes = readBundleBytes("DefaultPackage", defM, bname)
            val (_, _, baseStops) = inspectVideoTimeline(origBytes, tlName)
            assertTrue("Expected infinite clips in $bname/$tlName", baseStops.isNotEmpty())
            val (patchedBytes, patchedCnt) = SkillTimelinePatcher.patchSkillTimelineSpeed(origBytes, 3.0)
            assertEquals(1, patchedCnt)
            val (durMode, fixedDur, newStops) = inspectVideoTimeline(patchedBytes, tlName)
            assertEquals("$bname/$tlName must be FixedLength (1)", 1, durMode)
            assertTrue("$bname/$tlName fixedDur must be positive", fixedDur > 0.0)
            for ((apid, bStop) in baseStops) {
                val nStop = newStops[apid]!!
                assertTrue(
                    "$bname/$tlName clip $apid stop mismatch: $nStop vs ${bStop / 3.0}",
                    abs(nStop - (bStop / 3.0)) < 0.05,
                )
            }
        }
    }

    @Test
    fun test5_skillTimelineEffectAliasesIdempotent() {
        assumeTrue(gameRoot.isDirectory)
        val (_, defM) = readManifest("DefaultPackage")
        val effBytes = readBundleBytes("DefaultPackage", defM, "skilltimeline_effects_1400871")
        val bundle = UnityFsBundle.unpack(effBytes)
        val added1 = UnityFsBundle.addSkillTimelineEffectAliases(bundle, "1400871", "99999")
        assertEquals("Should add exactly 5 effect aliases", 5, added1)
        val added2 = UnityFsBundle.addSkillTimelineEffectAliases(bundle, "1400871", "99999")
        assertEquals("Second call must be idempotent", 0, added2)

        // Verify repack -> unpack preserves all entries in AssetBundle.m_Container
        val repacked = UnityFsBundle.pack(bundle)
        val unpacked = UnityFsBundle.unpack(repacked)
        val sf = UnityFsBundle.parseSerializedFile(unpacked.mainSerializedNode().data)
        val abObj = sf.objects.first { it.classId == 142 }
        val ob = sf.objectBytes(abObj)
        val le = ByteBuffer.wrap(ob).order(ByteOrder.LITTLE_ENDIAN)
        val nameLen = le.getInt(0)
        var pos = (4 + nameLen + 3) and 3.inv()
        val preloadCnt = le.getInt(pos); pos += 4 + preloadCnt * 12
        val contCnt = le.getInt(pos); pos += 4
        val keys = HashSet<String>()
        repeat(contCnt) {
            val kl = le.getInt(pos)
            val k = String(ob, pos + 4, kl, Charsets.UTF_8).lowercase()
            keys.add(k)
            pos = ((pos + 4 + kl + 3) and 3.inv()) + 20
        }
        for (mode in listOf("appear", "attack", "cp", "sa", "transform")) {
            assertTrue("Missing 1400871/$mode", "assets/skilltimeline/effects/1400871/$mode.prefab" in keys)
            assertTrue("Missing 99999/$mode", "assets/skilltimeline/effects/99999/$mode.prefab" in keys)
        }
    }

    @Test
    fun testDefaultPackageShareSkillTimelineVideoSpeedPatch() {
        assumeTrue(gameRoot.isDirectory)
        val (_, defM) = readManifest("DefaultPackage")
        val bname = "defaultpackage_share_assets_skilltimeline_videos_1400837.bundle"
        assumeTrue(defM.bundleByName.containsKey(bname))
        val origBytes = readBundleBytes("DefaultPackage", defM, bname)
        val origB = UnityFsBundle.unpack(origBytes)
        val origMeta = SkillTimelinePatcher.readFirstVideoClipMeta(origB)
        assertNotNull("Expected VideoClip meta in $bname", origMeta)
        val origRes = origB.findNodeBySuffix(".resource")!!.data
        val origMp4 = origRes.copyOfRange(origMeta!!.offset.toInt(), (origMeta.offset + origMeta.sizeBytes).toInt())
        val origMvhd = Mp4SpeedPatcher.readMvhdDurationSec(origMp4)!!

        val res = SkillTimelinePatcher.patchVideoBundleSpeed(origBytes, 3.0)
        assertTrue("Output must start with UnityFS", String(res.bundleBytes, 0, 7, Charsets.US_ASCII) == "UnityFS")
        val newB = UnityFsBundle.unpack(res.bundleBytes)
        val newMeta = SkillTimelinePatcher.readFirstVideoClipMeta(newB)!!
        val newRes = newB.findNodeBySuffix(".resource")!!.data
        val newMp4 = newRes.copyOfRange(newMeta.offset.toInt(), (newMeta.offset + newMeta.sizeBytes).toInt())
        val newMvhd = Mp4SpeedPatcher.readMvhdDurationSec(newMp4)!!

        assertEquals("Share MP4 byte length must stay identical", origMp4.size, newMp4.size)
        assertTrue("mvhd dur mismatch: $newMvhd vs ${origMvhd / 3.0}", abs(newMvhd - (origMvhd / 3.0)) < 0.1)
    }

    @Suppress("UNCHECKED_CAST")
    @Test
    fun test7_fastStartMp4AndPreEncodedVideoAndPreloadTime() {
        // 1. Minimal synthetic MP4 with ftyp + mdat + trailing moov/stco
        fun box(type: String, body: ByteArray): ByteArray {
            val bb = ByteBuffer.allocate(8 + body.size).order(ByteOrder.BIG_ENDIAN)
            bb.putInt(8 + body.size)
            bb.put(type.toByteArray(Charsets.ISO_8859_1))
            bb.put(body)
            return bb.array()
        }
        val ftyp = box("ftyp", "isom\u0000\u0000\u0002\u0000isom".toByteArray(Charsets.ISO_8859_1))
        val mdat = box("mdat", ByteArray(20))
        val stcoBody = ByteBuffer.allocate(12).order(ByteOrder.BIG_ENDIAN).apply {
            putInt(0) // version + flags
            putInt(1) // entry_count
            putInt(ftyp.size + 8) // original offset pointing to mdat payload
        }.array()
        val moov = box("moov", box("trak", box("mdia", box("minf", box("stbl", box("stco", stcoBody))))))
        val trailingMp4 = ftyp + mdat + moov
        val fastMp4 = Mp4SpeedPatcher.fastStartMp4(trailingMp4)
        val boxes = Mp4SpeedPatcher.iterBoxes(fastMp4, 0, fastMp4.size)
        assertEquals("ftyp", boxes[0].type)
        assertEquals("moov", boxes[1].type)
        assertEquals("mdat", boxes[2].type)
        // Verify stco offset bumped by moov.size
        val stcoOff = fastMp4.indexOfSequence("stco".toByteArray(Charsets.ISO_8859_1))
        val patchedChunkOff = ByteBuffer.wrap(fastMp4).order(ByteOrder.BIG_ENDIAN).getInt(stcoOff + 12)
        assertEquals(ftyp.size + 8 + moov.size, patchedChunkOff)

        // 2. Simulated preEncodedProvider on real read-only pskilltimeline_videos_4000
        assumeTrue(gameRoot.isDirectory)
        val (_, petM) = readManifest("PetAnimPackage")
        val (_, defM) = readManifest("DefaultPackage")
        val v4000 = readBundleBytes("PetAnimPackage", petM, "pskilltimeline_videos_4000")
        val fakeMp4 = fastMp4.copyOf()
        val vRes = SkillTimelinePatcher.patchVideoBundleSpeed(v4000, 2.0) { _, _ ->
            SkillTimelinePatcher.PreEncodedVideo(
                mp4Bytes = fakeMp4,
                width = 1280,
                height = 720,
                fps = 30.0,
                frameCount = 90,
                durationSec = 3.0,
            )
        }
        val outMeta = SkillTimelinePatcher.readFirstVideoClipMeta(UnityFsBundle.unpack(vRes.bundleBytes))!!
        assertEquals(1280, outMeta.width)
        assertEquals(720, outMeta.height)
        assertEquals(30.0, outMeta.fps, 0.01)
        assertEquals(90, outMeta.frames)
        assertEquals(fakeMp4.size.toLong(), outMeta.sizeBytes)

        // 3. Real read-only skilltimeline_timelines_4000 preloadTime bump from 0.3s to min(cStart, 2.0) ≈ 0.64s at 2x
        val tl4000 = readBundleBytes("DefaultPackage", defM, "skilltimeline_timelines_4000")
        val (patchedTlBytes, cnt) = SkillTimelinePatcher.patchSkillTimelineSpeed(tl4000, 2.0)
        assertEquals(1, cnt)
        val tlBundle = UnityFsBundle.unpack(patchedTlBytes)
        val sfRaw = tlBundle.mainSerializedNode().data
        val sf = UnityFsBundle.parseSerializedFile(sfRaw)
        val types = UnityTypeTree.parseTypesFromSerializedFile(sfRaw)
        var checkedPreload = -1.0
        for (o in sf.objects) {
            if (o.classId != 114) continue
            val root = types.getOrNull(o.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(o))
            if (tt.containsKey("preloadTime") && tt.containsKey("videoClip")) {
                checkedPreload = (tt["preloadTime"] as Number).toDouble()
            }
        }
        assertTrue("Expected preloadTime bumped from 0.3s to min(cStart, 2.0) (~0.64s), got $checkedPreload", checkedPreload >= 0.6 && checkedPreload <= 0.7)
    }

    @Test
    fun test8_parsePetIdListAndDeduplication() {
        val parsed = AndroidSkinEngine.parsePetIdList("15003, 15357，4946; 15003\n4000 / 1400871")
        assertEquals(listOf("15003", "15357", "4946", "4000", "1400871"), parsed)
        assertTrue(AndroidSkinEngine.parsePetIdList("   ").isEmpty())
        var threw = false
        try {
            AndroidSkinEngine.parsePetIdList("15003, abc")
        } catch (_: IllegalArgumentException) {
            threw = true
        }
        assertTrue("Invalid non-numeric pet id should throw IllegalArgumentException", threw)
    }

    private fun ByteArray.indexOfSequence(seq: ByteArray): Int {
        outer@ for (i in 0..(size - seq.size)) {
            for (j in seq.indices) {
                if (this[i + j] != seq[j]) continue@outer
            }
            return i
        }
        return -1
    }

    // ------------------------------------------------------------------
    // Pure-Kotlin LZ4 block codec (used ONLY by JNI-free JVM unit tests)
    // ------------------------------------------------------------------
    private fun lz4BlockDecompress(src: ByteArray, destSize: Int): ByteArray {
        val dst = ByteArray(destSize)
        var sp = 0
        var dp = 0
        while (sp < src.size && dp < destSize) {
            val token = src[sp++].toInt() and 0xFF
            var litLen = token ushr 4
            if (litLen == 15) {
                var b: Int
                do {
                    b = src[sp++].toInt() and 0xFF
                    litLen += b
                } while (b == 255)
            }
            System.arraycopy(src, sp, dst, dp, litLen)
            sp += litLen
            dp += litLen
            if (dp >= destSize || sp >= src.size) break
            val offLo = src[sp++].toInt() and 0xFF
            val offHi = src[sp++].toInt() and 0xFF
            val offset = offLo or (offHi shl 8)
            var matchLen = (token and 0x0F) + 4
            if ((token and 0x0F) == 15) {
                var b: Int
                do {
                    b = src[sp++].toInt() and 0xFF
                    matchLen += b
                } while (b == 255)
            }
            var mp = dp - offset
            for (i in 0 until matchLen) {
                dst[dp++] = dst[mp++]
            }
        }
        return dst
    }

    private fun lz4StoreBlock(src: ByteArray): ByteArray {
        // Valid literal-only LZ4 block (slightly larger than src, so UnityFsBundle.pack stores raw block 0x0000)
        val out = java.io.ByteArrayOutputStream(src.size + (src.size / 255) + 16)
        val len = src.size
        if (len < 15) {
            out.write(len shl 4)
        } else {
            out.write(0xF0)
            var rem = len - 15
            while (rem >= 255) {
                out.write(255)
                rem -= 255
            }
            out.write(rem)
        }
        out.write(src)
        return out.toByteArray()
    }
}
