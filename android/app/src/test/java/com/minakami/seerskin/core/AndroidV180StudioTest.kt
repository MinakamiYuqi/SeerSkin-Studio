package com.minakami.seerskin.core

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class AndroidV180StudioTest {

    private val realGameDir = File("G:\\SeerLauncher\\Games\\NewSeer")
    private val presetsDir = File("G:\\Gemini\\换肤软件\\seer_skin_studio\\web\\static\\presets")

    @Before
    fun setupPureKotlinHooks() {
        UnityFsBundle.lz4DecompressFn = { src, uncompSize -> lz4BlockDecompress(src, uncompSize) }
        UnityFsBundle.lz4CompressFn = { src -> lz4StoreBlock(src) }
        UnityFsBundle.encodeRgbaToTexFn = { rgba, w, h, _, _ ->
            val out = ByteArray(w * h * 4)
            val row = w * 4
            for (y in 0 until h) {
                System.arraycopy(rgba, (h - 1 - y) * row, out, y * row, row)
            }
            out
        }
    }

    private fun lz4BlockDecompress(src: ByteArray, uncompressedSize: Int): ByteArray {
        val dst = ByteArray(uncompressedSize)
        var sp = 0
        var dp = 0
        while (sp < src.size && dp < uncompressedSize) {
            val token = src[sp++].toInt() and 0xFF
            var litLen = token ushr 4
            if (litLen == 15) {
                while (sp < src.size) {
                    val b = src[sp++].toInt() and 0xFF
                    litLen += b
                    if (b != 255) break
                }
            }
            System.arraycopy(src, sp, dst, dp, litLen)
            sp += litLen
            dp += litLen
            if (sp >= src.size || dp >= uncompressedSize) break
            val offset = (src[sp].toInt() and 0xFF) or ((src[sp + 1].toInt() and 0xFF) shl 8)
            sp += 2
            var matchLen = (token and 0x0F) + 4
            if ((token and 0x0F) == 15) {
                while (sp < src.size) {
                    val b = src[sp++].toInt() and 0xFF
                    matchLen += b
                    if (b != 255) break
                }
            }
            var mp = dp - offset
            for (i in 0 until matchLen) {
                dst[dp++] = dst[mp++]
            }
        }
        return dst
    }

    private fun lz4StoreBlock(src: ByteArray): ByteArray {
        val out = ByteArrayOutputStream(src.size + src.size / 255 + 16)
        val n = src.size
        if (n < 15) {
            out.write(n shl 4)
        } else {
            out.write(0xF0)
            var rem = n - 15
            while (rem >= 255) {
                out.write(255)
                rem -= 255
            }
            out.write(rem)
        }
        out.write(src)
        return out.toByteArray()
    }

    private fun findLatestManifest(pkg: String): File {
        val dir = File(realGameDir, "Seer_Data\\yoo\\$pkg\\ManifestFiles")
        return dir.listFiles { f -> f.name.startsWith("PackageManifest_${pkg}_") && f.name.endsWith(".bytes") }
            ?.maxByOrNull { it.lastModified() }
            ?: error("Manifest not found for $pkg")
    }

    private fun readBundle(pkg: String, bundleName: String): ByteArray {
        val mf = YooManifest.parse(findLatestManifest(pkg).readBytes())
        val b = mf.bundleByName[bundleName] ?: error("Bundle $bundleName not in $pkg")
        val f = File(realGameDir, "Seer_Data\\yoo\\$pkg\\CacheBundleFiles\\${b.fhash.substring(0, 2)}\\${b.fhash}\\__data")
        return f.readBytes()
    }

    @Test
    fun test1_configTablesRoundtrip_signboard_skillReplace_signIcon_effectIcon() {
        assumeTrue("Real game dir missing", realGameDir.isDirectory)
        val cfgMf = YooManifest.parse(findLatestManifest("ConfigPackage").readBytes())
        val cb = cfgMf.bundles.first()
        val cfgBytes = File(realGameDir, "Seer_Data\\yoo\\ConfigPackage\\CacheBundleFiles\\${cb.fhash.substring(0, 2)}\\${cb.fhash}\\__data").readBytes()
        val tbls = UnityFsBundle.readAllTextAssets(
            UnityFsBundle.unpack(cfgBytes),
            setOf("signboard", "petfightskinskillreplace", "signicon_fight", "effecticon"),
        )

        val sbRaw = tbls.entries.first { it.key.equals("Signboard", ignoreCase = true) }.value
        val sbRows = StyleTables.parseSignboardBytes(sbRaw)
        assertTrue("Signboard rows > 20", sbRows.size > 20)
        assertArrayEquals("Signboard 100% byte-exact roundtrip", sbRaw, StyleTables.buildSignboardBytes(sbRows))

        val srRaw = tbls.entries.first { it.key.equals("PetFightSkinSkillReplace", ignoreCase = true) }.value
        val srRows = StyleTables.parseSkillReplaceBytes(srRaw)
        assertArrayEquals("SkillReplace 100% byte-exact roundtrip", srRaw, StyleTables.buildSkillReplaceBytes(srRows))

        val siRaw = tbls.entries.first { it.key.equals("signIcon_fight", ignoreCase = true) }.value
        val siMap = StyleTables.parseSignIconFightBytes(siRaw)
        assertTrue("signIcon_fight > 200", siMap.size > 200)

        val eiRaw = tbls.entries.first { it.key.equals("effectIcon", ignoreCase = true) }.value
        val eiList = StyleTables.parseEffectIconBytes(eiRaw)
        assertTrue("effectIcon with pets > 200", eiList.size > 200)
    }

    @Test
    fun test2_battleResultPatcher_slotsAnimAndZipImport() {
        assumeTrue("Real game dir missing", realGameDir.isDirectory)
        val p5rPng = File(presetsDir, "p5r_6panel_frame.png")
        assumeTrue("Preset PNG missing", p5rPng.isFile)

        val preset = BattleResultPatcher.builtinPresets().first { it.id == "p5r_6panel" }
        val pngBytes = p5rPng.readBytes()

        // 1) ZIP export -> parseTemplateZip roundtrip
        val zOut = ByteArrayOutputStream()
        ZipOutputStream(zOut).use { zos ->
            zos.putNextEntry(ZipEntry("layout.json"))
            zos.write(preset.toJson().toString().toByteArray(Charsets.UTF_8))
            zos.closeEntry()
            zos.putNextEntry(ZipEntry("overlay.png"))
            zos.write(pngBytes)
            zos.closeEntry()
        }
        val imported = BattleResultPatcher.parseTemplateZip(zOut.toByteArray())
        assertEquals("p5r_6panel", imported.layout.id)
        assertEquals(6, imported.layout.slots.size)
        assertNotNull(imported.overlayPngBytes)

        // 2) Patch real game_ui_battleresultpanel (6 slots + Openwin.anim + hide Lv.100 subtree)
        val origBundle = readBundle("DefaultPackage", BattleResultPatcher.RESULT_BUNDLE)
        val patchedNoOv = BattleResultPatcher.patchBattleResultBundle(origBundle, imported.layout, overlayRgba = null)
        val reSf = UnityFsBundle.parseSerializedFile(UnityFsBundle.unpack(patchedNoOv).mainSerializedNode().data)
        assertTrue("Repacked BattleResultPVE valid", reSf.objects.size > 50)
    }

    @Test
    fun test3_voiceStudioPatcher_signboard_entrance_and_skillPrefab() {
        assumeTrue("Real game dir missing", realGameDir.isDirectory)
        val defMf = YooManifest.parse(findLatestManifest("DefaultPackage").readBytes())
        val petMf = YooManifest.parse(findLatestManifest("PetAnimPackage").readBytes())

        // 1) Virtual PetSpeaker bundle
        val speakerTpl = readBundle("DefaultPackage", StyleTables.PETSPEAKER_TEMPLATE_BUNDLE)
        val pcm = ByteArray(48000 * 2) // 1 sec mono 48kHz PCM16 silence
        val builtSpeaker = VoiceStudioPatcher.buildVirtualPetSpeakerBundle(speakerTpl, "seerskin_test_4422", pcm, 48000, 1)
        assertTrue(builtSpeaker.bundleBytes.size > 40000)
        val spUnpacked = UnityFsBundle.unpack(builtSpeaker.bundleBytes)
        val spSf = UnityFsBundle.parseSerializedFile(spUnpacked.mainSerializedNode().data)
        assertEquals(1, spSf.objects.count { it.classId == 83 })

        // 2) Extract AudioSource(82) & AudioClip(83) templates from real game bundles
        val acTpl = VoiceStudioPatcher.extractTemplateFromBundle(speakerTpl, 83)
        var asTpl: Pair<VoiceStudioPatcher.RawSerializedTypeBlob, MutableMap<String, Any?>>? = null
        val mapCandidates = listOf("game_scenes_map_2168") + defMf.bundles
            .filter { it.name.startsWith("game_scenes_map_") }
            .take(15)
            .map { it.name }
        for (cand in mapCandidates.distinct()) {
            val b = defMf.bundleByName[cand] ?: continue
            val f = File(realGameDir, "Seer_Data\\yoo\\DefaultPackage\\CacheBundleFiles\\${b.fhash.substring(0, 2)}\\${b.fhash}\\__data")
            if (!f.isFile) continue
            asTpl = runCatching { VoiceStudioPatcher.extractTemplateFromBundle(f.readBytes(), 82) }.getOrNull()
            if (asTpl != null) break
        }
        assertNotNull("Expected AudioSource template from game_scenes_map_2168", asTpl)

        // 3) Inject entrance voice into a real ppets_* bundle & build virtual .skill.prefab
        val samplePet = petMf.bundles.firstOrNull { it.name.startsWith("ppets_") && it.fsize in 50_000L..1_500_000L }
        assumeTrue("No cached ppets bundle", samplePet != null)
        val petBytes = readBundle("PetAnimPackage", samplePet!!.name)

        val injectedPet = VoiceStudioPatcher.injectAudioSourceIntoBundle(
            targetBundleBytes = petBytes,
            asTemplate = asTpl!!,
            acTemplate = acTpl,
            pcmBytes = pcm,
            sampleRate = 48000,
            channels = 1,
            clipName = "seerskin_appear_voice",
            battleOnlyGate = true,
        )
        val injSf = UnityFsBundle.parseSerializedFile(UnityFsBundle.unpack(injectedPet).mainSerializedNode().data)
        assertTrue("Injected AudioSource present", injSf.objects.any { it.classId == 82 })
        assertTrue("Injected AudioClip present", injSf.objects.any { it.classId == 83 })

        val builtSkill = VoiceStudioPatcher.buildVirtualSkillVoiceBundle(
            ppetsSkeletonBundleBytes = petBytes,
            asTemplate = asTpl,
            acTemplate = acTpl,
            virtualSkillId = 88123456,
            pcmBytes = pcm,
            sampleRate = 48000,
            channels = 1,
            speedGuard = 2.0f,
        )
        val skSf = UnityFsBundle.parseSerializedFile(UnityFsBundle.unpack(builtSkill.bundleBytes).mainSerializedNode().data)
        assertTrue("Skill voice prefab has AudioSource", skSf.objects.any { it.classId == 82 })
        assertTrue("Skill voice prefab has AudioClip", skSf.objects.any { it.classId == 83 })
    }

    @Test
    fun test4_spriteAtlasRenderDataMap_distinctCoordsForEmojisHeadFramesSignBuffs() {
        assumeTrue("Real game dir missing", realGameDir.isDirectory)
        for (bn in listOf(
            StyleTables.EXPRESSION_BUNDLE,
            StyleTables.BATTLE_HEADFRAME_BUNDLE,
            StyleTables.BATTLE_SIGNBUFF_BUNDLE,
        )) {
            val bytes = readBundle("DefaultPackage", bn)
            val sprites = StyleBundlePatcher.listSpritesInBundle(bytes)
            assertTrue("$bn should have > 20 sprites, got ${sprites.size}", sprites.size > 20)
            val uniqueCoords = sprites.map { Triple(it.texPathId, it.rectX, it.rectY) }.toSet()
            assertTrue(
                "$bn sprites must map to distinct SpriteAtlas coords (got only ${uniqueCoords.size} unique out of ${sprites.size})",
                uniqueCoords.size > 20,
            )
            assertTrue("$bn must resolve real non-zero atlas texPathId", sprites.any { it.texPathId != 0L })
        }
    }

    @Test
    fun test5_v181_skillTypes_pettypeAtlas_and_spineTransformCatalog() {
        assumeTrue("Real game dir missing", realGameDir.isDirectory)
        // 1) Parse real ConfigPackage/skillTypes.bytes & verify art_ui_pettype sprites
        val cfgMf = YooManifest.parse(findLatestManifest("ConfigPackage").readBytes())
        val cb = cfgMf.bundles.first()
        val cfgBytes = File(realGameDir, "Seer_Data\\yoo\\ConfigPackage\\CacheBundleFiles\\${cb.fhash.substring(0, 2)}\\${cb.fhash}\\__data").readBytes()
        val tbls = UnityFsBundle.readAllTextAssets(UnityFsBundle.unpack(cfgBytes), setOf("skilltypes", "monsters"))
        val stRaw = tbls.entries.first { it.key.equals("skillTypes", ignoreCase = true) }.value
        val typeMap = StyleTables.parseSkillTypesBytes(stRaw)
        assertTrue("skillTypes parsed > 130 entries, got ${typeMap.size}", typeMap.size > 130)
        assertEquals("草", typeMap["1"]?.cnName)
        assertEquals("属性技能", typeMap["prop"]?.cnName)

        val petTypeBytes = readBundle("DefaultPackage", StyleTables.PET_TYPE_BUNDLE)
        val ptSprites = StyleBundlePatcher.listSpritesInBundle(petTypeBytes)
        assertTrue("art_ui_pettype should have > 130 sprites, got ${ptSprites.size}", ptSprites.size > 130)

        // 2) Verify buildCatalogItems includes 1400871 & transformed 2900871 as cached SkillTimeline Spine models
        val cfgUnpacked = UnityFsBundle.unpack(cfgBytes)
        val cfgSf = UnityFsBundle.parseSerializedFile(cfgUnpacked.mainSerializedNode().data)
        val (_, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters")!!
        val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)
        val petMf = YooManifest.parse(findLatestManifest("PetAnimPackage").readBytes())
        val cachedHashes = petMf.bundles.map { it.fhash }.toSet()
        val items = AndroidSkinEngine.buildCatalogItems(monsters, petMf, cachedHashes)
        val byId = items.associateBy { it.id }
        val base1400871 = byId["1400871"]
        val tf2900871 = byId["2900871"]
        assertNotNull("1400871 must be in catalog", base1400871)
        assertNotNull("2900871 transformed Spine must be in catalog", tf2900871)
        assertTrue("1400871 cached must be true", base1400871!!.cached)
        assertEquals("skilltimeline", base1400871.modelKind)
        assertTrue("1400871 bundleFsize > 0", base1400871.bundleFsize > 0L)
        assertTrue("2900871 cached must be true", tf2900871!!.cached)
        assertEquals("skilltimeline", tf2900871.modelKind)
        assertEquals("1400871", tf2900871.baseFormId)
        assertTrue("2900871 display name includes 变形后", tf2900871.name.contains("变形后"))
        assertTrue("2900871 bundleFsize > 0", tf2900871.bundleFsize > 0L)
    }
}
