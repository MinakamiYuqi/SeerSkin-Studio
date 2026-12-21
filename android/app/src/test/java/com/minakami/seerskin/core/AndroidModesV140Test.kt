package com.minakami.seerskin.core

import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Pure-JVM unit tests for Android v1.4.0 (Somua, AutoCard, LittleHero & Transparent GIF Encoder).
 */
class AndroidModesV140Test {

    @Before
    fun setupPureKotlinLz4() {
        UnityFsBundle.lz4DecompressFn = { src, uncompSize -> decompressLz4Block(src, uncompSize) }
        UnityFsBundle.lz4CompressFn = { src -> compressLz4LiteralsOnly(src) }
    }

    @Test
    fun test1_configTablesBinaryRoundTrip() {
        // 1) SomuaModelConfig
        val smRows = listOf(
            ModesTables.SomuaModelRow("a", "b", 1, 2, "desc", intArrayOf(1, 1, 1, 0, 1, 0, 1, 0, 0, 1), "<color=#fff>萌系</color>", "小团子", "s3", 1001, "s4"),
            ModesTables.SomuaModelRow("", "", 0, 0, "", intArrayOf(2, 0, 1, 1, 1, 1, 1, 1, 1, 1), "传说", "混元团子", "", 3788, ""),
        )
        val smBytes = ModesTables.serializeSomuaModelFullBytes(smRows)
        val smParsed = ModesTables.parseSomuaModelFullBytes(smBytes)
        assertEquals(2, smParsed.size)
        assertEquals("萌系", smParsed[0].tag)
        assertEquals(3788, smParsed[1].petId)
        assertArrayEquals(smBytes, ModesTables.serializeSomuaModelFullBytes(smParsed))

        // 2) dangoAction & dangoStory
        val actRows = listOf(
            ModesTables.DangoActionRow(101, 0, 1, 1, emptyList(), "happy", "贴贴！", 30),
            ModesTables.DangoActionRow(102, 5, 2, 2, listOf(1, 2, 3), "power", "发现小伙伴啦~", 50),
        )
        val actBytes = ModesTables.serializeDangoActionBytes(actRows)
        val actParsed = ModesTables.parseDangoActionBytes(actBytes)
        assertEquals(2, actParsed.size)
        assertEquals(listOf(1, 2, 3), actParsed[1].condParams)
        assertArrayEquals(actBytes, ModesTables.serializeDangoActionBytes(actParsed))

        val stoRows = listOf(ModesTables.DangoStoryRow(1, 0, 0, "今天出门捡到了小星星"))
        val stoBytes = ModesTables.serializeDangoStoryBytes(stoRows)
        assertArrayEquals(stoBytes, ModesTables.serializeDangoStoryBytes(ModesTables.parseDangoStoryBytes(stoBytes)))

        // 3) autocardPlayer & autoCardVideo
        val plRows = listOf(
            ModesTables.AutoCardPlayerRow(0, "0,0", "sp1", "sp2", "sp3", "1,2,3", "atk", "atk_sp", "描述", "获取", 4, 100, 0, "称号", 0, "diduo", "蒂朵", 0, "rarity_传说")
        )
        val plBytes = ModesTables.serializeAutocardPlayerBytes(plRows)
        val plParsed = ModesTables.parseAutocardPlayerBytes(plBytes)
        assertEquals("传说", plParsed[0].rarity)
        assertArrayEquals(plBytes, ModesTables.serializeAutocardPlayerBytes(plParsed))

        val vidRows = listOf(ModesTables.AutoCardVideoRow(1, 4, "voice_startMatch_1", "开始对局！", "匹配成功"))
        val vidBytes = ModesTables.serializeAutocardVideoBytes(vidRows)
        assertArrayEquals(vidBytes, ModesTables.serializeAutocardVideoBytes(ModesTables.parseAutocardVideoBytes(vidBytes)))
    }

    @Test
    fun test2_transparentGifEncoder89aAndImageIoVerify() {
        val w = 64
        val h = 64
        val frames = List(6) { fi ->
            IntArray(w * h) { idx ->
                val x = idx % w
                val y = idx / w
                val cx = 20 + fi * 4
                val cy = 32
                val dx = x - cx
                val dy = y - cy
                if (dx * dx + dy * dy <= 16 * 16) {
                    val r = ((x * 4) and 0xFF)
                    val g = ((y * 4) and 0xFF)
                    val b = ((fi * 40 + 40) and 0xFF)
                    (0xFF shl 24) or (r shl 16) or (g shl 8) or b
                } else {
                    0x00000000 // fully transparent background
                }
            }
        }

        val gifBytes = TransparentGifEncoder.encodeTransparentGifFromArgb(w, h, frames, fps = 12)
        assertTrue("GIF too small", gifBytes.size > 200)
        assertEquals("GIF89a", String(gifBytes, 0, 6, Charsets.US_ASCII))
        assertEquals(0x3B.toByte(), gifBytes.last())

        // Verify NETSCAPE2.0 loop extension exists
        val asStr = String(gifBytes, Charsets.ISO_8859_1)
        assertTrue("Missing NETSCAPE2.0 loop block", asStr.contains("NETSCAPE2.0"))

        // Count GCE disposal=2 + transparent=1 markers (0x21 0xF9 0x04 0x09)
        var gceCount = 0
        for (i in 0 until gifBytes.size - 4) {
            if (gifBytes[i] == 0x21.toByte() && gifBytes[i + 1] == 0xF9.toByte() &&
                gifBytes[i + 2] == 0x04.toByte() && gifBytes[i + 3] == 0x09.toByte()
            ) {
                gceCount++
            }
        }
        assertEquals("Should have 6 transparent GCE frames", 6, gceCount)

        // Decode via JDK ImageIO reflectively (JVM has java.desktop even when android.jar hides javax.imageio at compile time)
        val imageIoCls = Class.forName("javax.imageio.ImageIO")
        val readM = imageIoCls.getMethod("read", java.io.InputStream::class.java)
        val decoded = readM.invoke(null, ByteArrayInputStream(gifBytes))
        assertNotNull("ImageIO failed to decode generated GIF", decoded)
        val wDec = decoded.javaClass.getMethod("getWidth").invoke(decoded) as Int
        val hDec = decoded.javaClass.getMethod("getHeight").invoke(decoded) as Int
        val getRgb = decoded.javaClass.getMethod("getRGB", Int::class.javaPrimitiveType, Int::class.javaPrimitiveType)
        assertEquals(w, wDec)
        assertEquals(h, hDec)
        // Corner pixel (0,0) must be transparent (alpha == 0)
        val cornerAlpha = ((getRgb.invoke(decoded, 0, 0) as Int) ushr 24) and 0xFF
        assertEquals("Corner should stay transparent", 0, cornerAlpha)
        // Circle center (20,32) must be opaque
        val centerAlpha = ((getRgb.invoke(decoded, 20, 32) as Int) ushr 24) and 0xFF
        assertEquals("Character pixel should be opaque", 255, centerAlpha)
    }

    @Test
    fun test3_yooManifestVirtualBundleAndDependUpdates() {
        val gameCopy = resolveSandboxGameRoot() ?: return
        val defDir = File(gameCopy, "DefaultPackage/ManifestFiles")
        val bytesFile = defDir.listFiles()?.firstOrNull { it.name.endsWith(".bytes") } ?: return
        val raw = bytesFile.readBytes()
        val parsed = YooManifest.parse(raw)
        val origBundleCount = parsed.bundles.size
        val origAssetCount = parsed.assetRecords.size

        val virtBid = origBundleCount
        val virtBundle = YooManifest.BundleRecord(
            index = virtBid,
            name = "art_autocard_audio_cv_littlehero_1",
            unityCrc = 0,
            fhash = "0123456789abcdef0123456789abcdef",
            fcrc = "deadbeef",
            fsize = 12345L,
            isRaw = false,
            loadMethod = 0,
            tags = emptyList(),
            refIds = IntArray(0),
            off = 0, fhashOff = 0, fcrcOff = 0, fsizeOff = 0,
        )
        val virtAsset = YooManifest.AssetRecord(
            address = "",
            assetPath = "assets/art/autocard/audio/cv/littlehero/1/voice_test.wav",
            assetGuid = "",
            bundleId = virtBid,
            dependIds = IntArray(0),
        )
        val firstAsset = parsed.assetRecords.first()
        val rebuilt = YooManifest.rebuildManifestBytes(
            manifest = parsed,
            extraAssets = listOf(virtAsset),
            assetDependUpdates = mapOf(firstAsset.assetPath to intArrayOf(0, 1)),
            extraBundles = listOf(virtBundle),
        )
        val reparsed = YooManifest.parse(rebuilt)
        assertEquals(origBundleCount + 1, reparsed.bundles.size)
        assertEquals(origAssetCount + 1, reparsed.assetRecords.size)
        assertNotNull(reparsed.bundleByName["art_autocard_audio_cv_littlehero_1"])
        assertArrayEquals(intArrayOf(0, 1), reparsed.findAssetRecord(firstAsset.assetPath)!!.dependIds)

        // Remove virtual bundle & asset -> restores original counts cleanly
        val restored = YooManifest.rebuildManifestBytes(
            manifest = reparsed,
            removeAssetPathsLower = setOf(virtAsset.assetPath.lowercase()),
            assetDependUpdates = mapOf(firstAsset.assetPath to firstAsset.dependIds),
            removeBundleNames = setOf(virtBundle.name),
        )
        val reparsedRestored = YooManifest.parse(restored)
        assertEquals(origBundleCount, reparsedRestored.bundles.size)
        assertEquals(origAssetCount, reparsedRestored.assetRecords.size)
        assertNull(reparsedRestored.bundleByName["art_autocard_audio_cv_littlehero_1"])
    }

    @Test
    fun test4_pcm16Fsb5HeaderAndRealSpineAtlasParser() {
        val pcm = ByteArray(48000 * 2) // 1 second mono 48kHz PCM16
        val fsb = UnityFsBundle.buildPcm16Fsb5(pcm, sampleRate = 48000, channels = 1)
        assertEquals("FSB5", String(fsb, 0, 4, Charsets.US_ASCII))
        val bb = ByteBuffer.wrap(fsb).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals(1, bb.getInt(4)) // version
        assertEquals(1, bb.getInt(8)) // numSamples
        assertEquals(8, bb.getInt(12)) // sampleHeadersSize
        assertEquals(2, bb.getInt(24)) // FMOD_SOUND_FORMAT_PCM16
        assertEquals(68 + pcm.size, fsb.size)

        val atlasSample = """
            somua.png
            size: 1024,512
            pma: true
            1001/body
              bounds: 10, 20, 100, 80
              rotate: 90
              offsets: 2, 3, 104, 86
            
            somua2.png
            size: 2048,2048
            pma: true
            3788/hair
              xy: 4, 8
              size: 64, 64
              rotate: false
        """.trimIndent()
        val (pages, regions) = ModesTables.parseSpineAtlasRegions(atlasSample)
        assertEquals(2, pages.size)
        assertEquals(true, pages[0].pma)
        assertEquals(2, regions.size)
        assertEquals(90, regions[0].rotate)
        assertEquals("somua2.png", regions[1].page)
    }

    @Test
    fun test5_littleHeroLegendaryTierU0U3AndCvRowCloning() {
        val bubu = ModesTables.AutoCardPlayerRow(
            0, "-15,-15", "", "", "", "", "attack", "", "desc1", "gain1",
            1, 510001, 3, "布布种子", 1, "bubuzhongzi", "布布种子", -1214218479, "2_经典",
        )
        val diduo = ModesTables.AutoCardPlayerRow(
            2, "-15,-15", "spact_1", "spact_2", "spact_3", "spact_1,spact_2,spact_3,upgrade",
            "attack", "attack_sp", "desc4", "gain4",
            4, 510001, 3, "蒂朵", 3, "diduo", "蒂朵", -1214218476, "3_传说",
        )
        // Simulate DIY syncing legendary tier u0/u3 + actions from shell #4 -> target #1
        bubu.u0 = diduo.u0
        bubu.u3 = diduo.u3
        bubu.acts = diduo.acts
        bubu.atkSp = diduo.atkSp
        val roundTrip = ModesTables.parseAutocardPlayerBytes(ModesTables.serializeAutocardPlayerBytes(listOf(bubu, diduo)))
        assertEquals(2, roundTrip.size)
        assertEquals(2, roundTrip[0].u0)
        assertEquals(3, roundTrip[0].u3)
        assertEquals("attack_sp", roundTrip[0].atkSp)
        assertEquals("bubuzhongzi", roundTrip[0].res)

        // Simulate cloning autoCardVideo rows from #4 -> #1
        val cvSrc = listOf(
            ModesTables.AutoCardVideoRow(10, 4, "voice_startMatch_1", "匹配成功！", "匹配"),
            ModesTables.AutoCardVideoRow(11, 4, "voice_finalWin", "我们赢啦！", "胜利"),
        )
        val merged = cvSrc.toMutableList()
        var maxId = merged.maxOf { it.id }
        for (sr in cvSrc) {
            maxId++
            merged.add(sr.copy(id = maxId, playerId = 1))
        }
        val cvParsed = ModesTables.parseAutocardVideoBytes(ModesTables.serializeAutocardVideoBytes(merged))
        assertEquals(4, cvParsed.size)
        assertEquals(2, cvParsed.count { it.playerId == 1 })
        assertEquals("voice_finalWin", cvParsed.last().voiceKey)
    }

    private fun resolveSandboxGameRoot(): File? {
        val cands = listOfNotNull(
            System.getenv("SEERSKIN_STUDIO_ROOT")?.let { File(it).parentFile?.let { p -> File(p, "game_copy") } },
            File(".").canonicalFile.parentFile?.parentFile?.parentFile?.let { File(it, "game_copy") },
        )
        return cands.firstOrNull { it.isDirectory && File(it, "DefaultPackage/ManifestFiles").isDirectory }
    }

    private fun decompressLz4Block(src: ByteArray, uncompressedSize: Int): ByteArray {
        val dst = ByteArray(uncompressedSize)
        var s = 0
        var d = 0
        while (s < src.size && d < uncompressedSize) {
            val token = src[s++].toInt() and 0xFF
            var litLen = token ushr 4
            if (litLen == 15) {
                while (s < src.size) {
                    val b = src[s++].toInt() and 0xFF
                    litLen += b
                    if (b != 255) break
                }
            }
            System.arraycopy(src, s, dst, d, litLen)
            s += litLen
            d += litLen
            if (s >= src.size || d >= uncompressedSize) break
            val offset = (src[s++].toInt() and 0xFF) or ((src[s++].toInt() and 0xFF) shl 8)
            var matchLen = (token and 0x0F) + 4
            if ((token and 0x0F) == 15) {
                while (s < src.size) {
                    val b = src[s++].toInt() and 0xFF
                    matchLen += b
                    if (b != 255) break
                }
            }
            var ref = d - offset
            repeat(matchLen) { dst[d++] = dst[ref++] }
        }
        return dst
    }

    private fun compressLz4LiteralsOnly(src: ByteArray): ByteArray {
        val out = ByteArrayOutputStream(src.size + src.size / 255 + 16)
        val n = src.size
        if (n < 15) {
            out.write(n shl 4)
        } else {
            out.write(0xF0)
            var rem = n - 15
            while (rem >= 255) { out.write(255); rem -= 255 }
            out.write(rem)
        }
        out.write(src)
        return out.toByteArray()
    }
}
