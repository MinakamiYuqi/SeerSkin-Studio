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

    @Test
    fun test9_v121SpecialCatalogEmptyShellAndResourceLabels() {
        assumeTrue(gameRoot.isDirectory)
        val (_, cfgM) = readManifest("ConfigPackage")
        val (_, petM) = readManifest("PetAnimPackage")
        val (_, defM) = readManifest("DefaultPackage")

        val cfgBytes = readBundleBytes("ConfigPackage", cfgM, "pgame_configs_bytes")
        val cfgSf = UnityFsBundle.parseSerializedFile(UnityFsBundle.unpack(cfgBytes).mainSerializedNode().data)
        val (_, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters")!!
        val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)

        fun collectHashes(pkg: String): Set<String> {
            val dir = File(gameRoot, "Seer_Data/yoo/$pkg/CacheBundleFiles")
            val set = HashSet<String>()
            dir.listFiles()?.forEach { sub ->
                sub.listFiles()?.forEach { hdir ->
                    if (File(hdir, "__data").isFile) set.add(hdir.name)
                }
            }
            return set
        }

        val items = AndroidSkinEngine.buildCatalogItems(
            monsters = monsters,
            petManifest = petM,
            cachedPetHashes = collectHashes("PetAnimPackage"),
            headManifest = defM,
            cachedHeadHashes = collectHashes("DefaultPackage"),
        )
        val byId = items.associateBy { it.id }

        // Empty-shell detection (including uncached/cached special shells)
        for (eid in listOf("5003", "5001", "7001")) {
            val it = byId[eid]!!
            assertFalse("$eid should have hasAnim=false", it.hasAnim)
            assertTrue("$eid should have isEmptyShell=true", it.isEmptyShell)
            assertEquals("no_anim", it.avatarKind)
        }

        // Special models (including 15823 Ophelia & 13311 SP): NEVER borrow head/*.png, always model_thumb when cached
        for (spId in listOf("5357", "5819", "5830", "5068", "15003", "15823", "13311")) {
            val it = byId[spId]!!
            assertTrue("$spId should have hasAnim=true", it.hasAnim)
            assertTrue("$spId should be isSpecialModel=true", it.isSpecialModel)
            assertEquals("special", it.kindTag)
            assertEquals("model_thumb", it.avatarKind)
            assertEquals(spId, it.avatarPid)
        }

        // Real-id conflict warnings on 15xxx event BOSS with own ppets
        for (cid in listOf("15818", "15795", "15823")) {
            val it = byId[cid]!!
            assertTrue("$cid must flag hasRealIdConflict=true", it.hasRealIdConflict)
            assertTrue("$cid must have realId > 0", it.realId > 0)
        }

        // Normal skins & reused boss slots
        val skin612 = byId["1400612"]!!
        assertEquals("skin", skin612.kindTag)
        assertEquals("head", skin612.avatarKind)
        val boss15357 = byId["15357"]!!
        assertEquals("boss", boss15357.kindTag)
        assertEquals("real_id", boss15357.modelKind)
        assertEquals("head_real", boss15357.avatarKind)
        assertEquals("3406", boss15357.avatarPid)

        // Filter & sort check
        val (noAnimItems, counts) = AndroidSkinEngine.filterAndSortCatalog(items, "", "special", "noanim", true)
        assertEquals(43, counts.noanim)
        assertEquals(43, noAnimItems.size)
        assertTrue(noAnimItems.all { !it.hasAnim })

        val (allSpItems, _) = AndroidSkinEngine.filterAndSortCatalog(items, "", "special", "all", true)
        assertEquals(counts.all, allSpItems.size)
        assertTrue(allSpItems.all { it.hasAnim })

        val (descList, _) = AndroidSkinEngine.filterAndSortCatalog(items, "", "all", "all", true)
        val (ascList, _) = AndroidSkinEngine.filterAndSortCatalog(items, "", "all", "all", false)
        assertTrue((descList.first().id.toLong()) > (ascList.first().id.toLong()))
    }

    @Test
    fun test10_v121SwfClipFrame0ExtractorAndSharedAtlas() {
        assumeTrue(gameRoot.isDirectory)
        val (_, petM) = readManifest("PetAnimPackage")

        // Normal FTRuntime special/conflict models + split-atlas #13291
        for (pid in listOf("5357", "5819", "15003", "15823", "13291")) {
            val bytes = readBundleBytes("PetAnimPackage", petM, "ppets_$pid")
            val b = UnityFsBundle.unpack(bytes)
            val f0 = PetThumbnailRenderer.extractStandbyFrame0(b)
            assertNotNull("extractStandbyFrame0 returned null for ppets_$pid", f0)
            assertTrue("Expected quads > 0 for ppets_$pid", f0!!.quads.isNotEmpty())
            assertTrue("Expected valid bounds for ppets_$pid", f0.maxX > f0.minX && f0.maxY > f0.minY)
        }

        // Empty shell ppets_5003 must return null cleanly
        val emptyBytes = readBundleBytes("PetAnimPackage", petM, "ppets_5003")
        val emptyFrame = PetThumbnailRenderer.extractStandbyFrame0(UnityFsBundle.unpack(emptyBytes))
        assertNull("Empty shell ppets_5003 must return null", emptyFrame)
    }

    @Test
    fun test11_premultiplyRgbaZeroesTransparentBleed() {
        val rgba = byteArrayOf(
            // px0: A=0 with bright yellow ASTC bleed (255, 220, 40, 0) -> must zero RGB!
            0xFF.toByte(), 0xDC.toByte(), 0x28.toByte(), 0x00.toByte(),
            // px1: semi-transparent white (200, 100, 50, 128) -> (~100, 50, 25, 128)
            0xC8.toByte(), 0x64.toByte(), 0x32.toByte(), 0x80.toByte(),
            // px2: opaque (12, 34, 56, 255) -> unchanged
            0x0C.toByte(), 0x22.toByte(), 0x38.toByte(), 0xFF.toByte(),
        )
        UnityFsBundle.premultiplyRgbaInPlace(rgba)
        assertEquals(0, rgba[0].toInt() and 0xFF)
        assertEquals(0, rgba[1].toInt() and 0xFF)
        assertEquals(0, rgba[2].toInt() and 0xFF)
        assertEquals(0, rgba[3].toInt() and 0xFF)

        assertEquals((200 * 128 + 127) / 255, rgba[4].toInt() and 0xFF)
        assertEquals((100 * 128 + 127) / 255, rgba[5].toInt() and 0xFF)
        assertEquals((50 * 128 + 127) / 255, rgba[6].toInt() and 0xFF)
        assertEquals(128, rgba[7].toInt() and 0xFF)

        assertEquals(12, rgba[8].toInt() and 0xFF)
        assertEquals(34, rgba[9].toInt() and 0xFF)
        assertEquals(56, rgba[10].toInt() and 0xFF)
        assertEquals(255, rgba[11].toInt() and 0xFF)
    }

    @Test
    fun test12_v122Transform290004950FallbackAndHead() {
        assumeTrue(gameRoot.isDirectory)
        val (_, cfgM) = readManifest("ConfigPackage")
        val cfgBytes = readBundleBytes("ConfigPackage", cfgM, cfgM.findAsset("Assets/Game/Configs/bytes/monsters.bytes")!!.second.name)
        val cfgSf = UnityFsBundle.parseSerializedFile(UnityFsBundle.unpack(cfgBytes).mainSerializedNode().data)
        val (_, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters")!!
        val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)

        val (_, petM) = readManifest("PetAnimPackage")
        val (_, headM) = readManifest("DefaultPackage")
        val petCached = petM.bundles.map { it.fhash }.toSet()
        val headCached = headM.bundles.map { it.fhash }.toSet()

        val items = AndroidSkinEngine.buildCatalogItems(
            monsters = monsters,
            petManifest = petM,
            cachedPetHashes = petCached,
            headManifest = headM,
            cachedHeadHashes = headCached,
        )
        val byId = items.associateBy { it.id }

        // #290004950 must resolve via rule-based transform fallback from #4950 even when
        // 4950's Transform points to 2900871 and neither is cached!
        val t4950 = byId["290004950"]!!
        assertEquals("帝皇之戎（变形后）", t4950.name)
        assertEquals("4950", t4950.baseFormId)
        assertFalse(t4950.isSpecialModel)
        assertEquals("transform", t4950.kindTag)
        assertEquals("head", t4950.avatarKind)

        // #2900500 must NOT falsely match #1400500 (whose transform is 0)
        val m2900500 = byId["2900500"]!!
        assertEquals("特殊模型 #2900500", m2900500.name)
        assertTrue(m2900500.isSpecialModel)

        // Verify parentEnt head_real fallback when only base form head is cached (3788 is in head_12, 290003788 in head_20)
        val only3788Head = headM.findAsset("assets/art/ui/assets/pet/head/3788.png")!!.second.fhash
        val itemsPartial = AndroidSkinEngine.buildCatalogItems(
            monsters = monsters,
            petManifest = petM,
            cachedPetHashes = emptySet(),
            headManifest = headM,
            cachedHeadHashes = setOf(only3788Head),
        ).associateBy { it.id }
        val p3788 = itemsPartial["290003788"]!!
        assertEquals("混元天尊（变形后）", p3788.name)
        assertEquals("head_real", p3788.avatarKind)
        assertEquals("3788", p3788.avatarPid)
    }

    @Test
    fun test13_v122ExtractFullFTRuntimeSequences() {
        assumeTrue(gameRoot.isDirectory)
        val (_, petM) = readManifest("PetAnimPackage")
        val bytes = readBundleBytes("PetAnimPackage", petM, "ppets_5357")
        val b = UnityFsBundle.unpack(bytes)
        val clip = PetAnimationEngine.extractFullFTRuntime(b)
        assertNotNull("Expected non-null FTRuntimeClipData for ppets_5357", clip)
        assertTrue("Expected sequences >= 1", clip!!.sequences.isNotEmpty())
        assertTrue("Expected at least one standby sequence with frames", clip.sequences.any { it.frames.isNotEmpty() })
        assertEquals("特攻", PetAnimationEngine.mapSequenceLabel("sa"))
        assertEquals("物攻", PetAnimationEngine.mapSequenceLabel("attack"))
        assertEquals("待机", PetAnimationEngine.mapSequenceLabel("standby"))
    }

    @Test
    fun test14_v122SwapSourceBackupRuleForBuiltinVsSwap() {
        assertTrue(AndroidSkinEngine.shouldUseCleanBackupForSwapSource("swap"))
        assertFalse(AndroidSkinEngine.shouldUseCleanBackupForSwapSource("builtin"))
        assertFalse(AndroidSkinEngine.shouldUseCleanBackupForSwapSource("recolor"))
        assertFalse(AndroidSkinEngine.shouldUseCleanBackupForSwapSource("custom_head"))
        assertFalse(AndroidSkinEngine.shouldUseCleanBackupForSwapSource(null))
    }

    @Test
    fun test15_v122ExtractVideoMp4ForPreview() {
        assumeTrue(gameRoot.isDirectory)
        val (_, petM) = readManifest("PetAnimPackage")
        val vidBytes = readBundleBytes("PetAnimPackage", petM, "pskilltimeline_videos_1400871")
        val bundle = UnityFsBundle.unpack(vidBytes)
        val extracted = SkillTimelinePatcher.extractFirstVideoMp4(bundle)
        assertNotNull("extractFirstVideoMp4 must succeed on pskilltimeline_videos_1400871", extracted)
        val (meta, mp4) = extracted!!
        assertTrue("Extracted bytes must be valid MP4", Mp4SpeedPatcher.isValidMp4(mp4))
        assertTrue("Width/Height must be positive", meta.width > 0 && meta.height > 0)
        assertTrue("Duration must be positive", meta.durationSec > 0.0)

        val pages = PetAnimationEngine.parseSpineAtlasPageNames("1400837.png\r\nsize:2048,2048\r\nfoo\r\n\r\n1400837_2.png\r\nsize:2048,2048\r\nbar\r\n")
        assertEquals(listOf("1400837.png", "1400837_2.png"), pages)
    }

    @Test
    fun test16_v122SpecialNotesSearchAndNaming() {
        assumeTrue(gameRoot.isDirectory)
        val (_, cfgM) = readManifest("ConfigPackage")
        val cfgBytes = readBundleBytes("ConfigPackage", cfgM, cfgM.findAsset("Assets/Game/Configs/bytes/monsters.bytes")!!.second.name)
        val cfgSf = UnityFsBundle.parseSerializedFile(UnityFsBundle.unpack(cfgBytes).mainSerializedNode().data)
        val (_, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters")!!
        val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)

        val (_, petM) = readManifest("PetAnimPackage")
        val (_, headM) = readManifest("DefaultPackage")
        val items = AndroidSkinEngine.buildCatalogItems(
            monsters = monsters,
            petManifest = petM,
            cachedPetHashes = petM.bundles.map { it.fhash }.toSet(),
            headManifest = headM,
            cachedHeadHashes = headM.bundles.map { it.fhash }.toSet(),
        )
        val byId = items.associateBy { it.id }

        // Naming: "特殊形态" must be replaced by "特殊建模" across all item names
        assertTrue("No catalog item name may contain '特殊形态'", items.none { "特殊形态" in it.name })

        // Verify required notes exist
        assertTrue("2900500 note missing", "混元天尊废案" in byId["2900500"]!!.specialNote)
        assertTrue("15823 note missing", "奥菲利娅剧情立绘" in byId["15823"]!!.specialNote)
        assertTrue("5357 note missing", "雷伊废案" in byId["5357"]!!.specialNote)
        assertTrue("5525 note missing", "卡修斯废案" in byId["5525"]!!.specialNote)
        assertTrue("5528 note missing", "布莱克废案" in byId["5528"]!!.specialNote)
        assertTrue("15821 note missing", "王之查尔顿" in byId["15821"]!!.specialNote)
        assertTrue("15795 note missing", "1400390" in byId["15795"]!!.specialNote)
        assertTrue("15818 note missing", "1400612" in byId["15818"]!!.specialNote)
        assertTrue("15767 note missing", "黑猫惊魂" in byId["15767"]!!.specialNote)

        // Keyword search hits specialNote cleanly
        fun searchIds(q: String): Set<String> =
            AndroidSkinEngine.filterAndSortCatalog(items, q, "all", "all", true).first.map { it.id }.toSet()

        assertTrue("Searching 雷伊 must hit #5357", "5357" in searchIds("雷伊"))
        assertTrue("Searching 奥菲 must hit #15823", "15823" in searchIds("奥菲"))
        assertTrue("Searching 查尔顿 must hit #15821", "15821" in searchIds("查尔顿"))
        assertTrue("Searching 混元 must hit #2900500", "2900500" in searchIds("混元"))
        assertTrue("Searching 布莱克 must hit #5528", "5528" in searchIds("布莱克"))
        assertTrue("Searching 卡修斯 must hit #5525", "5525" in searchIds("卡修斯"))
        assertTrue("Searching 黑猫惊魂 must hit #15767", "15767" in searchIds("黑猫惊魂"))
        assertTrue("Searching 佩特菲德 must hit #15767", "15767" in searchIds("佩特菲德"))

        // Full 12-category filter coverage check
        fun filterIds(mode: String): Set<String> =
            AndroidSkinEngine.filterAndSortCatalog(items, "", mode, "all", true).first.map { it.id }.toSet()

        val cfgIds = filterIds("config_only")
        assertTrue("config_only must contain #15041", "15041" in cfgIds)
        assertTrue("config_only must contain head-only #15076", "15076" in cfgIds)
        assertEquals(57, cfgIds.size)

        val flyIds = filterIds("ui_flypet")
        assertTrue("ui_flypet must contain #1300174", "1300174" in flyIds)
        assertEquals(36, flyIds.size)

        val bossIds = filterIds("boss")
        assertTrue("boss must contain #15357", "15357" in bossIds)

        val realIdIds = filterIds("real_id")
        assertTrue("real_id must contain #15357", "15357" in realIdIds)

        val noAnimIds = filterIds("noanim")
        assertEquals(43, noAnimIds.size)

        val trIds = filterIds("transform")
        assertTrue("transform must include base #4950", "4950" in trIds)
        assertTrue("transform must include transformed #290004950", "290004950" in trIds)

        val spineIds = filterIds("spine")
        assertTrue("spine must include #1400871", "1400871" in spineIds)

        val uncachedIds = filterIds("uncached")
        assertEquals(0, uncachedIds.size)
    }

    @Test
    fun test17_unpremultiplyAndStampRgbaPatchLossless() {
        // 1. premultiply <-> unpremultiply preserves opaque, semi-transparent, and clears A=0 bleed
        val px = byteArrayOf(
            200.toByte(), 100.toByte(), 50.toByte(), 255.toByte(),  // opaque
            200.toByte(), 100.toByte(), 50.toByte(), 128.toByte(),  // semi-transparent
            240.toByte(), 180.toByte(), 90.toByte(), 0.toByte(),    // transparent with bleed
        )
        UnityFsBundle.premultiplyRgbaInPlace(px)
        assertEquals(0, px[8].toInt() and 0xFF)
        assertEquals(0, px[9].toInt() and 0xFF)
        assertEquals(0, px[10].toInt() and 0xFF)

        UnityFsBundle.unpremultiplyRgbaInPlace(px)
        assertEquals(200, px[0].toInt() and 0xFF)
        assertEquals(100, px[1].toInt() and 0xFF)
        assertEquals(50, px[2].toInt() and 0xFF)
        assertEquals(255, px[3].toInt() and 0xFF)
        assertTrue(kotlin.math.abs((px[4].toInt() and 0xFF) - 200) <= 2)
        assertTrue(kotlin.math.abs((px[5].toInt() and 0xFF) - 100) <= 2)
        assertTrue(kotlin.math.abs((px[6].toInt() and 0xFF) - 50) <= 2)
        assertEquals(128, px[7].toInt() and 0xFF)

        // 2. stampRgbaPatchInPlace cleanly erases target box (including A=0) & keeps outside intact
        val atlas = ByteArray(4 * 4 * 4) { 0x7F.toByte() }
        val patch = byteArrayOf(
            10, 20, 30, 255.toByte(),   0, 0, 0, 0,
            40, 50, 60, 128.toByte(),   9, 8, 7, 255.toByte(),
        )
        UnityFsBundle.stampRgbaPatchInPlace(atlas, 4, 4, patch, 2, 2, dstX = 1, dstY = 1)
        // Top-left (0,0) untouched
        assertEquals(0x7F, atlas[0].toInt() and 0xFF)
        assertEquals(0x7F, atlas[3].toInt() and 0xFF)
        // (1,1) overwritten with opaque patch[0]
        val o11 = (1 * 4 + 1) * 4
        assertEquals(10, atlas[o11].toInt() and 0xFF)
        assertEquals(255, atlas[o11 + 3].toInt() and 0xFF)
        // (2,1) overwritten with transparent patch[1], clearing old 0x7F alpha cleanly
        val o21 = (1 * 4 + 2) * 4
        assertEquals(0, atlas[o21].toInt() and 0xFF)
        assertEquals(0, atlas[o21 + 3].toInt() and 0xFF)
        // (2,2) overwritten with semi-transparent patch[3]
        val o22 = (2 * 4 + 2) * 4
        assertEquals(9, atlas[o22].toInt() and 0xFF)
        assertEquals(255, atlas[o22 + 3].toInt() and 0xFF)

        // Out-of-bounds clamping does not throw
        UnityFsBundle.stampRgbaPatchInPlace(atlas, 4, 4, patch, 2, 2, dstX = 3, dstY = 3)
        val o33 = (3 * 4 + 3) * 4
        assertEquals(10, atlas[o33].toInt() and 0xFF)
        assertEquals(0x7F, atlas[(3 * 4 + 2) * 4].toInt() and 0xFF)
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
