package com.minakami.seerskin.core

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File

/**
 * Pure-JVM verification suite for Android v1.3.0 native SWF parser, DoABC hit detection,
 * community SWF catalog & dual-form grouping, catalog migration flags, and SwfClipAsset write round-trip.
 * STRICTLY READ-ONLY against workspace and sandbox assets.
 */
class AndroidSwfCompilerTest {

    private fun resolveStudioRoot(): File {
        System.getProperty("seerskin.studioRoot")?.takeIf { it.isNotEmpty() }?.let {
            val f = File(it)
            if (f.isDirectory) return f
        }
        System.getenv("SEERSKIN_STUDIO_ROOT")?.takeIf { it.isNotEmpty() }?.let {
            val f = File(it)
            if (f.isDirectory) return f
        }
        for (start in listOf(File(".").canonicalFile, File(".").absoluteFile)) {
            var cur: File? = start
            while (cur != null) {
                if (File(cur, "community_swf/catalog.json").isFile) return cur
                if (File(cur, "seer_skin_studio/community_swf/catalog.json").isFile) {
                    return File(cur, "seer_skin_studio")
                }
                cur = cur.parentFile
            }
        }
        return File("..")
    }

    private fun resolveCatalogJsonFile(): File {
        val local = File("src/main/assets/community_swf/catalog.json")
        if (local.isFile) return local
        return File(resolveStudioRoot(), "android/app/src/main/assets/community_swf/catalog.json")
    }

    private fun resolveSandboxGameRoot(): File {
        for (cand in listOfNotNull(
            System.getProperty("seerskin.gameRoot")?.takeIf { it.isNotEmpty() }?.let { File(it) },
            System.getenv("SEERSKIN_GAME_ROOT")?.takeIf { it.isNotEmpty() }?.let { File(it) },
            File(resolveStudioRoot().parentFile, "game_copy"),
        )) {
            if (cand.isDirectory) return cand
        }
        return File("")
    }

    @Before
    fun setupCodecHooks() {
        UnityFsBundle.lz4DecompressFn = { src, uncompSize -> lz4BlockDecompress(src, uncompSize) }
        UnityFsBundle.lz4CompressFn = { src -> lz4StoreBlock(src) }
        UnityFsBundle.encodeRgbaToTexFn = { rgba, w, h, _, _ ->
            // Deterministic fixed-size byte stub in pure JVM tests (size matches block/rgba len)
            rgba.copyOf(w * h)
        }
    }

    @Test
    fun test1_parseAll23CommunitySwfsAndDoAbcHits() {
        val root = resolveStudioRoot()
        val filesDir = File(root, "community_swf/files")
        assertTrue("Missing community_swf/files dir: ${filesDir.absolutePath}", filesDir.isDirectory)

        val swfs = filesDir.listFiles { f -> f.isFile && f.extension.equals("swf", ignoreCase = true) }
            ?.sortedBy { it.name }
            .orEmpty()
        assertEquals("Expected 23 valid player-made SWFs", 23, swfs.size)

        var morphChecked = 0
        for (sf in swfs) {
            val bytes = sf.readBytes()
            val inspect = SwfParser.inspectSwf(bytes, sf.name, sourceMode = "community")
            assertTrue("${sf.name} has no sequences", inspect.sequences.isNotEmpty())
            assertTrue("${sf.name} totalFrames <= 0", inspect.totalFrames > 0)

            val exp = SwfParser.expandTimelines(inspect, inspect.sequences)
            assertTrue(
                "${sf.name} produced zero drawable shapes or morphs",
                exp.usedShapes.isNotEmpty() || exp.usedMorphs.isNotEmpty(),
            )

            // Morph interpolation sanity check
            for ((mcid, qr) in exp.usedMorphs.take(3)) {
                val mp = inspect.swf.morphs[mcid]
                assertNotNull("${sf.name} missing morph $mcid", mp)
                val interp = SwfParser.interpolateMorphShape(mp!!, qr.coerceAtLeast(32768))
                assertTrue("${sf.name} interpolated morph empty", interp.layers.isNotEmpty())
                morphChecked++
            }
        }
        assertTrue("Expected morph shapes across community SWFs", morphChecked > 0)

        // Specific regression check: 天启弟君.swf `出场 -> appear (30 frames)`
        val tqBytes = File(filesDir, "tianqi_dijun.swf").readBytes()
        val tqInspect = SwfParser.inspectSwf(tqBytes, "tianqi_dijun.swf", sourceMode = "community")
        val tqAppear = tqInspect.sequences.firstOrNull { it.name == "appear" }
        assertNotNull("tianqi_dijun.swf must recognize 出场 as appear", tqAppear)
        assertEquals(30, tqAppear!!.frameCount)

        // DoABC pure-binary hit & stop() check on chongsheng_ziyi.swf and hunyuan_ronghe.swf
        for (name in listOf("chongsheng_ziyi.swf", "hunyuan_ronghe.swf")) {
            val b = File(filesDir, name).readBytes()
            val ins = SwfParser.inspectSwf(b, name, sourceMode = "community")
            assertTrue("$name stopCids should be non-empty from DoABC", ins.stopCids.isNotEmpty())
            val (abcHits, _) = SwfParser.analyzeDoAbcMetadata(ins.swf, ins.sequences)
            assertTrue(
                "$name DoABC must detect attack/sa/cp hits, got=$abcHits",
                !abcHits["attack"].isNullOrEmpty() && !abcHits["sa"].isNullOrEmpty(),
            )
        }
    }

    @Test
    fun test2_communityCatalogAndDualFormGrouping() {
        val assetCatalog = resolveCatalogJsonFile()
        assertTrue("Missing synced APK catalog: ${assetCatalog.absolutePath}", assetCatalog.isFile)
        val rawText = assetCatalog.readText(Charsets.UTF_8)
        assertFalse("Must NEVER use 套装 wording", "套装" in rawText)

        val snap = CommunitySwfRepository.parseCatalogObject(
            catObj = JSONObject(rawText),
            cDir = null,
            compiledBundles = emptyList(),
        )
        assertEquals(23, snap.items.size)
        assertEquals(15, snap.items.count { it.author == "B站UP主 索子黄金葱" })
        assertTrue("Every item must have positive frameCount & actionCount", snap.items.all { it.frameCount > 0 && it.actionCount > 0 })

        val cards = CommunitySwfRepository.buildDisplayCards(snap.items, category = "all", query = "")
        assertEquals(22, cards.size)

        val hyCard = cards.firstOrNull { it.key == "group:hunyuan_huangshen" }
        assertNotNull("Dual-form card group:hunyuan_huangshen missing", hyCard)
        assertTrue(hyCard!!.isGroup)
        assertEquals("混圆天尊（荒神双形态）", hyCard.title)
        assertEquals(2, hyCard.forms.size)
        assertEquals("3788", hyCard.forms[0].targetPid)
        assertEquals("290003788", hyCard.forms[1].targetPid)

        // Creator search hits all 15 credited items (grouped into 14 cards since hunyuan is paired)
        val suozhiCards = CommunitySwfRepository.buildDisplayCards(snap.items, category = "all", query = "索子黄金葱")
        assertEquals(14, suozhiCards.size)
        assertEquals(15, suozhiCards.sumOf { it.forms.size })
    }

    @Test
    fun test3_catalogMigrationAndReviveFlags() {
        fun bundleRec(idx: Int, name: String, fhash: String, fsize: Long) = YooManifest.BundleRecord(
            index = idx,
            name = name,
            unityCrc = 0,
            fhash = fhash,
            fcrc = "00000000",
            fsize = fsize,
            isRaw = false,
            loadMethod = 0,
            tags = emptyList(),
            refIds = IntArray(0),
            off = 0,
            fhashOff = 0,
            fcrcOff = 0,
            fsizeOff = 0,
        )

        val bundles = listOf(
            bundleRec(0, "ppets_5012", "hash5012", 1200L), // 1200B empty shell, no 15012 -> canFlashRevive
            bundleRec(1, "ppets_5026", "hash5026", 1200L), // 1200B empty shell, 15026 exists -> migratedTo=15026
            bundleRec(2, "ppets_15026", "hash15026", 3_000_000L),
            bundleRec(3, "ppets_5357", "hash5357", 1_400_000L), // < 2.5MB -> canFlashRemaster + remasterRecommended
            bundleRec(4, "ppets_4422", "hash4422", 6_000_000L), // >= 2.5MB -> canFlashRemaster, not recommended
        )
        val assets = listOf(
            "assets/pets/5012.prefab" to 0,
            "assets/pets/5026.prefab" to 1,
            "assets/pets/15026.prefab" to 2,
            "assets/pets/5357.prefab" to 3,
            "assets/pets/4422.prefab" to 4,
        )
        val petM = YooManifest.ParsedManifest(
            fileVersion = "1.5.2",
            enableAddressable = false,
            locationToLower = true,
            includeAssetGuid = false,
            outputNameStyle = 0,
            packageName = "PetAnimPackage",
            packageVersion = "1",
            assets = assets,
            bundles = bundles,
        )
        val monsters = mapOf(
            5012 to ConfigTables.MonsterEntry(5012, "绝版旧星", 0, 0, 0, 0, 0, 0),
            5026 to ConfigTables.MonsterEntry(5026, "迁移空壳", 0, 0, 0, 0, 0, 0),
            15026 to ConfigTables.MonsterEntry(15026, "迁移空壳", 0, 0, 0, 0, 0, 0),
            5357 to ConfigTables.MonsterEntry(5357, "旧圣雷", 0, 0, 0, 0, 0, 0),
            4422 to ConfigTables.MonsterEntry(4422, "天奔流·东辉", 0, 0, 0, 0, 0, 0),
        )
        val items = AndroidSkinEngine.buildCatalogItems(
            monsters = monsters,
            petManifest = petM,
            cachedPetHashes = setOf("hash5357", "hash4422", "hash15026"),
        ).associateBy { it.id }

        assertTrue(items["5012"]!!.canFlashRevive)
        assertEquals("", items["5012"]!!.migratedTo)

        assertFalse(items["5026"]!!.canFlashRevive)
        assertEquals("15026", items["5026"]!!.migratedTo)

        assertTrue(items["5357"]!!.canFlashRemaster)
        assertTrue(items["5357"]!!.remasterRecommended)

        assertTrue(items["4422"]!!.canFlashRemaster)
        assertFalse(items["4422"]!!.remasterRecommended)
    }

    @Test
    fun test4_unityTypeTreeSwfClipAndTexture2DFullWriteRoundTrip() {
        val gRoot = resolveSandboxGameRoot()
        val tplFile = File(gRoot, "Seer_Data/yoo/PetAnimPackage/CacheBundleFiles/21/214fccbe7863c533b823f810b2607a1c/__data")
        val fallbackFile = if (tplFile.isFile) tplFile else {
            File(gRoot, "Seer_Data/yoo/PetAnimPackage/CacheBundleFiles")
                .walkTopDown()
                .firstOrNull { it.isFile && it.name == "__data" && it.length() in 100_000L..6_000_000L }
        }
        assumeTrue(fallbackFile != null && fallbackFile.isFile)

        val bundle = UnityFsBundle.unpack(fallbackFile!!.readBytes())
        // Verify we pick a real FTRuntime bundle (has Sequences)
        val origClip = PetAnimationEngine.extractFullFTRuntime(bundle)
        assumeTrue(origClip != null)

        val newDim = 512
        val fakeRgba = ByteArray(newDim * newDim * 4) { (it and 0xFF).toByte() }
        UnityFsBundle.replaceTexture2DFull(
            bundle = bundle,
            newName = "swf_test_jvm._Atlas_",
            width = newDim,
            height = newDim,
            straightRgba = fakeRgba,
            targetTexFormat = 49,
        )

        val q = SwfBundleCompiler.QuadOut(
            tileIdx = 0,
            vx = floatArrayOf(-1f, 1f, 1f, -1f),
            vy = floatArrayOf(1f, 1f, -1f, -1f),
            mul0 = 0x02000200,
            mul1 = 0x02000200,
            add0 = 0,
            add1 = 0,
            blend = "normal",
            maskDepth = 0,
        )
        val seqsMeta = listOf(
            SwfParser.SeqMeta("standby", "standby", "待机", 1, 1, 2, "", 0, emptyList()),
            SwfParser.SeqMeta("attack", "attack", "物攻", 2, 2, 3, "", 0, listOf(1)),
        )
        val resolved = mapOf(
            "standby" to listOf(listOf(q), listOf(q)),
            "attack" to listOf(listOf(q), listOf(q), listOf(q)),
        )
        val (seqTree, maxQuads) = SwfBundleCompiler.buildSwfClipSequencesTree(
            seqs = seqsMeta,
            resolvedSeqs = resolved,
            hitMap = mapOf("standby" to emptyList(), "attack" to listOf(1)),
            uvBoxes = listOf(intArrayOf(10, 10, 100, 100)),
            solidSwatchFlags = booleanArrayOf(false),
            chosenAtlas = newDim,
        )
        assertEquals(1, maxQuads)

        UnityFsBundle.rewriteFTRuntimeClipObjects(
            bundle = bundle,
            stem = "test_jvm",
            atlasSize = newDim,
            fps = 25f,
            sequences = seqTree,
            initialSequenceName = "standby",
        )

        val packed = UnityFsBundle.pack(bundle)
        val reparsed = UnityFsBundle.unpack(packed)
        val texInfo = UnityFsBundle.listTexture2Ds(UnityFsBundle.parseSerializedFile(reparsed.mainSerializedNode().data)).first()
        assertEquals("swf_test_jvm._Atlas_", texInfo.name)
        assertEquals(newDim, texInfo.width)
        assertEquals(newDim, texInfo.height)
        assertEquals(49, texInfo.textureFormat)

        val clipOut = PetAnimationEngine.extractFullFTRuntime(reparsed)
        assertNotNull(clipOut)
        assertEquals(newDim, clipOut!!.texWidth)
        assertEquals(newDim, clipOut.texHeight)
        assertEquals(2, clipOut.sequences.size)
        assertEquals("standby", clipOut.sequences[0].name)
        assertEquals(2, clipOut.sequences[0].frames.size)
        assertEquals("attack", clipOut.sequences[1].name)
        assertEquals(3, clipOut.sequences[1].frames.size)
    }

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
        val out = ByteArrayOutputStream(src.size + (src.size / 255) + 16)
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
