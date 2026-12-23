package com.minakami.seerskin.core

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

class AndroidV161UpdaterAndSkillTest {

    @Test
    fun semverCompareAndVersionJsonMirrorOrder() {
        assertEquals(Triple(1, 6, 1), AppUpdater.parseSemver("v1.6.1"))
        assertTrue(AppUpdater.isNewerVersion("1.6.1", "1.5.0"))
        assertTrue(AppUpdater.isNewerVersion("2.0.0", "1.9.9"))
        assertFalse(AppUpdater.isNewerVersion("1.6.1", "1.6.1"))
        assertFalse(AppUpdater.isNewerVersion("1.5.0", "1.6.1"))

        val payload = JSONObject().apply {
            put("pc_version", "1.6.1")
            put("android_version", "1.6.1")
            put("tag", "v1.6.1")
            put("released_at", "2026-12-24")
            put("android_apk_name", "SeerSkinStudio-Android-v1.6.1.apk")
            put("android_apk_size", 18_500_000L)
            put("android_apk_sha256", "a".repeat(64))
            put("android_highlights", JSONArray().put("新增在线检测与国内免梯直连下载"))
        }
        val resOld = AppUpdater.parseVersionJsonPayload(payload, "1.5.0", "gh_proxy", "国内直连 (gh-proxy)")
        assertTrue(resOld.ok)
        assertTrue(resOld.hasUpdate)
        assertEquals("1.6.1", resOld.latestVersion)
        assertEquals("SeerSkinStudio-Android-v1.6.1.apk", resOld.apkName)
        assertTrue(resOld.downloadMirrors.first().url.startsWith("https://gh-proxy.com/"))

        val resSame = AppUpdater.parseVersionJsonPayload(payload, "1.6.1", "gh_proxy", "国内直连 (gh-proxy)")
        assertFalse(resSame.hasUpdate)
    }

    @Test
    fun parseHideMovesAndPetSkinBinaryLayout() {
        // Synthetic hide_moves: flag1=1, flag2=1, cnt=2, (mid=32669, pid=3740), (mid=37808, pid=3740)
        val hm = ByteArrayOutputStream()
        val tmp4 = ByteArray(4)
        val bb = ByteBuffer.wrap(tmp4).order(ByteOrder.LITTLE_ENDIAN)
        hm.write(1); hm.write(1)
        bb.putInt(0, 2); hm.write(tmp4)
        for (mid in listOf(32669, 37808)) {
            bb.putInt(0, mid); hm.write(tmp4)
            hm.write(0); hm.write(0) // str1 empty
            hm.write(0); hm.write(0) // str2 empty
            bb.putInt(0, 3740); hm.write(tmp4)
        }
        val hmMap = ConfigTables.parseHideMovesScript(hm.toByteArray())
        val sortedDesc = hmMap[3740].orEmpty().sortedDescending()
        assertEquals(listOf(37808, 32669), sortedDesc)

        // Synthetic pet_skin: u16 prefix, u32 cnt=1, s1="", s2="", sid=588, item=0, monId=3673, name="天蛇一梦", 1+28 bytes tail
        val ps = ByteArrayOutputStream()
        ps.write(0); ps.write(0)
        bb.putInt(0, 1); ps.write(tmp4)
        ps.write(0); ps.write(0)
        ps.write(0); ps.write(0)
        bb.putInt(0, 588); ps.write(tmp4)
        bb.putInt(0, 0); ps.write(tmp4)
        bb.putInt(0, 3673); ps.write(tmp4)
        val nm = "天蛇一梦".toByteArray(Charsets.UTF_8)
        ps.write(nm.size and 0xFF); ps.write((nm.size ushr 8) and 0xFF)
        ps.write(nm)
        ps.write(ByteArray(29))
        val (s2m, snm) = ConfigTables.parsePetSkinScript(ps.toByteArray())
        assertEquals(3673, s2m[1400588])
        assertEquals("天蛇一梦", snm[1400588])
    }
}
