package com.minakami.seerskin.core

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File

/**
 * Pure-JVM byte-exact verification suite for SeerSkin Studio Android v1.7.0 Style & Scene Studio.
 * STRICTLY READ-ONLY against local game samples (never modifies game files on disk).
 */
class AndroidV170StyleEngineTest {

    private val gameRoot = File(
        System.getProperty("seerskin.gameRoot")
            ?: System.getenv("SEERSKIN_GAME_ROOT")
            ?: "G:/SeerLauncher/Games/NewSeer"
    )
    private val origBackupRoot = File("G:/Gemini/换肤软件/seer_skin_studio/userdata/backup/original_bundles/DefaultPackage")

    @Before
    fun installPureKotlinLz4AndRgbaEncoder() {
        UnityFsBundle.lz4DecompressFn = { src, uncompSize -> lz4BlockDecompress(src, uncompSize) }
        UnityFsBundle.lz4CompressFn = { src -> lz4StoreBlock(src) }
        UnityFsBundle.encodeRgbaToTexFn = { rgba, w, h, _, _ ->
            // Pure-JVM RGBA32 vertical flip fallback for unit tests
            val out = ByteArray(w * h * 4)
            val row = w * 4
            for (y in 0 until h) {
                System.arraycopy(rgba, (h - 1 - y) * row, out, y * row, row)
            }
            out
        }
    }

    private fun readManifest(pkg: String): YooManifest.ParsedManifest {
        val mdir = File(gameRoot, "Seer_Data/yoo/$pkg/ManifestFiles")
        val ver = File(mdir, "PackageManifest_$pkg.version").readText(Charsets.UTF_8).trim()
        val raw = File(mdir, "PackageManifest_${pkg}_$ver.bytes").readBytes()
        return YooManifest.parse(raw)
    }

    private fun readBundleBytes(pkg: String, m: YooManifest.ParsedManifest, name: String): ByteArray {
        val b = m.bundleByName[name] ?: error("Bundle not found: $pkg/$name")
        val f = File(gameRoot, "Seer_Data/yoo/$pkg/CacheBundleFiles/${b.fhash.take(2)}/${b.fhash}/__data")
        assertTrue("Bundle cache missing: ${f.absolutePath}", f.isFile)
        return f.readBytes()
    }

    @Test
    fun test1_mintmarkAndProfilePhotoByteExactRoundTripAndPatch() {
        assumeTrue(gameRoot.isDirectory)
        val cfgM = readManifest("ConfigPackage")
        val cfgRaw = readBundleBytes("ConfigPackage", cfgM, cfgM.bundles.first().name)
        val tables = UnityFsBundle.readAllTextAssets(
            UnityFsBundle.unpack(cfgRaw),
            setOf("mintmark", "profilephoto"),
        )

        // 1) Mintmark 3,848+ entries + 4-byte in-place rarity patch
        val mmRaw = tables.entries.first { it.key.equals("mintmark", ignoreCase = true) }.value
        val mmRows = StyleTables.parseMintmarkBytes(mmRaw)
        assertTrue("Expected >3500 mintmarks, got ${mmRows.size}", mmRows.size > 3500)
        val sample = mmRows.first { it.rarity != 6 }
        val patchedMm = StyleTables.patchMintmarkRarities(mmRaw, mapOf(sample.id to 6))
        assertEquals("In-place mintmark patch must keep exact byte size", mmRaw.size, patchedMm.size)
        val reparsedMm = StyleTables.parseMintmarkBytes(patchedMm)
        assertEquals(6, reparsedMm.first { it.id == sample.id }.rarity)

        // 2) ProfilePhoto 340+ entries + 100% byte-exact roundtrip + static -> dynamic Spine upgrade
        val ppRaw = tables.entries.first { it.key.equals("profilephoto", ignoreCase = true) }.value
        val parsedPp = StyleTables.parseProfilePhotoBytes(ppRaw)
        assertTrue("Expected >=300 profilephoto records, got ${parsedPp.records.size}", parsedPp.records.size >= 300)
        val rebuiltPp = StyleTables.buildProfilePhotoBytes(parsedPp)
        assertArrayEquals("profilephoto.bytes roundtrip must be 100% byte-exact!", ppRaw, rebuiltPp)

        // Verify WeiErShi (虹辉颂歌) & KingSkinDouble (双生烈阳) exist
        assertTrue(parsedPp.records.any { it.s3 == "kingSkinDouble" && it.category == "namecard" })
        assertTrue(parsedPp.records.any { it.s3 == "weiSkinCard" && it.category == "namecard" })

        val patchedPp = StyleTables.patchProfilePhotoDynamicBindings(
            ppRaw,
            mapOf("namecard:1" to "kingSkinDouble", "avatar_head:1" to "weiSkinAvatar"),
        )
        val afterPp = StyleTables.parseProfilePhotoBytes(patchedPp)
        assertEquals("kingSkinDouble", afterPp.records.first { it.category == "namecard" && it.icon == 1 }.s3)
        assertEquals("weiSkinAvatar", afterPp.records.first { it.category == "avatar_head" && it.icon == 1 }.s3)
    }

    @Test
    fun test2_expressionSpritesAndLobbyBgSwapAndWallpaper() {
        assumeTrue(gameRoot.isDirectory)
        val dm = readManifest("DefaultPackage")

        // 1) SpriteAtlas inspection on art_ui_expression (81 static emojis)
        val exprBytes = readBundleBytes("DefaultPackage", dm, StyleTables.EXPRESSION_BUNDLE)
        val exprSprites = StyleBundlePatcher.listSpritesInBundle(exprBytes)
        assertTrue("Expected >=80 emoji sprites, got ${exprSprites.size}", exprSprites.size >= 80)
        assertTrue(exprSprites.any { it.name == "1_1" })

        // 2) Lobby dynamic background BG1 -> BG2 official swap + BG1 custom 1724x798 wallpaper
        val lobbyBytes = readBundleBytes("DefaultPackage", dm, StyleTables.LOBBY_SPINE_BUNDLE)
        val swapped = StyleBundlePatcher.swapLobbyBgOfficialInBundle(lobbyBytes, lobbyBytes, "BG1", "BG2")
        assertTrue("Swapped lobby bundle must unpack cleanly", UnityFsBundle.unpack(swapped).nodes.isNotEmpty())

        val fakeWall = StyleBundlePatcher.RgbaImage(ByteArray(64 * 36 * 4) { 0x7F.toByte() }, 64, 36)
        val wallPatched = StyleBundlePatcher.patchLobbyBgWallpaperInBundle(lobbyBytes, "BG1", "bg1", fakeWall)
        val wallAssets = UnityFsBundle.readAllTextAssets(UnityFsBundle.unpack(wallPatched), setOf("bg1", "bg1.atlas"))
        val atlasTxt = String(wallAssets.entries.first { it.key.equals("BG1.atlas", ignoreCase = true) }.value, Charsets.UTF_8)
        assertTrue("BG1.atlas should contain 1724,798", atlasTxt.contains("1724,798"))
    }

    @Test
    @Suppress("UNCHECKED_CAST")
    fun test3_battleScenePve2DWallpaperAndMaterialPatch() {
        assumeTrue(gameRoot.isDirectory)
        val dm = readManifest("DefaultPackage")

        // Use pristine originals if present in local backup, else live bundles
        val matOrig = File(origBackupRoot, "36/365a6e5feca66f8a0b1232090a9805aa/__data")
            .takeIf { it.isFile }?.readBytes()
            ?: readBundleBytes("DefaultPackage", dm, StyleTables.BATTLE_ENV_MAT_BUNDLE)
        val scnOrig = File(origBackupRoot, "0c/0cdfb1b905757a2ad9bf924c02a2507e/__data")
            .takeIf { it.isFile }?.readBytes()
            ?: readBundleBytes("DefaultPackage", dm, StyleTables.BATTLE_SCENE_BUNDLE)

        val patchedMat = StyleBundlePatcher.patchBattleEnvMaterialToUnlit2D(matOrig)
        val matSf = UnityFsBundle.parseSerializedFile(UnityFsBundle.unpack(patchedMat).mainSerializedNode().data)
        val matTypes = UnityTypeTree.parseTypesFromSerializedFile(UnityFsBundle.unpack(patchedMat).mainSerializedNode().data)
        var verifiedSky = false
        for (o in matSf.objects) {
            if (o.classId != 21) continue
            val tt = UnityTypeTree.readObject(matTypes[o.typeId].rootNode!!, matSf.objectBytes(o))
            if (tt["m_Name"] == "SC_Default_Sky_1") {
                val kws = tt["m_ValidKeywords"] as List<String>
                assertTrue(kws.contains("_EMISSION"))
                verifiedSky = true
            }
        }
        assertTrue("SC_Default_Sky_1 material must be patched", verifiedSky)

        val patchedScn = StyleBundlePatcher.patchBattleScenePveTo2DWallpaper(scnOrig)
        val scnUnpacked = UnityFsBundle.unpack(patchedScn)
        val scnMain = scnUnpacked.nodes.first { n ->
            !n.name.endsWith(".resS") && !n.name.endsWith(".resource") &&
                runCatching { UnityFsBundle.parseSerializedFile(n.data).objects.any { it.classId == 104 } }.getOrDefault(false)
        }.data
        val scnSf = UnityFsBundle.parseSerializedFile(scnMain)
        val scnTypes = UnityTypeTree.parseTypesFromSerializedFile(scnMain)
        var fogOff = false
        var quadActive = false
        var modelHidden = false
        for (o in scnSf.objects) {
            val root = scnTypes.getOrNull(o.typeId)?.rootNode ?: continue
            if (o.classId == 104) {
                val tt = UnityTypeTree.readObject(root, scnSf.objectBytes(o))
                fogOff = (tt["m_Fog"] == false)
            } else if (o.classId == 1) {
                val tt = UnityTypeTree.readObject(root, scnSf.objectBytes(o))
                if (tt["m_Name"] == "Quad") quadActive = (tt["m_IsActive"] == true)
                if (tt["m_Name"] == "Model") modelHidden = (tt["m_IsActive"] == false)
            }
        }
        assertTrue("RenderSettings.m_Fog must be false", fogOff)
        assertTrue("Quad must be active", quadActive)
        assertTrue("Model (3D pillars) must be hidden", modelHidden)
    }

    // Minimal pure-Kotlin LZ4 block codec for JNI-free JVM tests
    private fun lz4BlockDecompress(src: ByteArray, uncompSize: Int): ByteArray {
        val out = ByteArray(uncompSize)
        var sp = 0; var dp = 0
        while (sp < src.size) {
            val token = src[sp++].toInt() and 0xFF
            var litLen = token ushr 4
            if (litLen == 15) {
                var b: Int
                do { b = src[sp++].toInt() and 0xFF; litLen += b } while (b == 255)
            }
            System.arraycopy(src, sp, out, dp, litLen)
            sp += litLen; dp += litLen
            if (sp >= src.size) break
            val offset = (src[sp].toInt() and 0xFF) or ((src[sp + 1].toInt() and 0xFF) shl 8)
            sp += 2
            var matchLen = (token and 0x0F) + 4
            if (matchLen == 19) {
                var b: Int
                do { b = src[sp++].toInt() and 0xFF; matchLen += b } while (b == 255)
            }
            var mp = dp - offset
            repeat(matchLen) { out[dp++] = out[mp++] }
        }
        return out
    }

    private fun lz4StoreBlock(src: ByteArray): ByteArray {
        val out = ByteArrayOutputStream(src.size + 16)
        if (src.size < 15) {
            out.write(src.size shl 4)
        } else {
            out.write(0xF0)
            var rem = src.size - 15
            while (rem >= 255) { out.write(255); rem -= 255 }
            out.write(rem)
        }
        out.write(src)
        return out.toByteArray()
    }
}
