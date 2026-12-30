package com.minakami.seerskin.core

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.zip.GZIPInputStream
import java.util.zip.GZIPOutputStream

/**
 * Pure-Kotlin Weekly Update Radar (周更透视镜) for SeerSkin Studio Android v1.9.0.
 * 100% read-only against the game directory:
 *  - Auto-captures compact GZIP JSON manifest snapshots for PetAnimPackage / DefaultPackage / ConfigPackage.
 *  - Diffs any two versions into categorized new pets, skins, UIs, battle FX, audio, etc.
 *  - Provides instant "Latest Additions" highlights even on the very first run!
 */
class UpdateRadarEngine(
    private val context: Context,
    private val skinEngine: AndroidSkinEngine,
) {
    companion object {
        val RADAR_PKGS = listOf("PetAnimPackage", "DefaultPackage", "ConfigPackage")

        private val CATEGORY_RULES: List<Triple<String, String, List<String>>> = listOf(
            Triple("pet_model", "🧬 精灵战斗模型", listOf("assets/pets/", "skilltimeline/spines/", "skilltimeline/videos/")),
            Triple("pet_art", "🖼️ 精灵头像与立绘", listOf("/pet/head/", "/pet/half/", "/pet/body/", "pve/entry/monster")),
            Triple("battle_fx", "⚔️ 战斗印记/头像框/特效", listOf("/battleeffect/", "/effecticon/", "game/ui/battle")),
            Triple("profile", "🃏 名片/头像/头像框/称号", listOf("/namecard/", "/avatar/", "/achieve/")),
            Triple("story_cg", "🎬 剧情 CG 与视频", listOf("/mainstoryline/", "/npc/", "game/videos/")),
            Triple("cloth_nono", "👕 装扮/苏摩/NoNo", listOf("/cloth/", "/doodle/", "/nono/", "/tuanzi/", "/dango", "/somua")),
            Triple("audio", "🎵 BGM 与语音音效", listOf("game/audios/", "/audio/", ".mp3", ".wav", ".ogg")),
            Triple("activity_ui", "🎪 活动界面与背景", listOf("game/ui/", "game/bg/", "/background/", "/maps/")),
        )

        fun formatVerLabel(ver: String): String {
            val s = ver.trim()
            return if (s.length >= 14 && s.substring(0, 14).all { it.isDigit() }) {
                "${s.substring(0, 4)}-${s.substring(4, 6)}-${s.substring(6, 8)} ${s.substring(8, 10)}:${s.substring(10, 12)}"
            } else s
        }
    }

    data class SnapshotMeta(
        val pkg: String,
        val version: String,
        val label: String,
        val bundleCount: Int,
        val assetCount: Int,
        val isLive: Boolean,
        val filePath: String,
    )

    data class NewPetEntry(
        val pid: String,
        val name: String,
        val bundle: String,
        val sizeBytes: Long,
        val isSpine: Boolean,
    )

    data class DiffCategory(
        val id: String,
        val label: String,
        val items: List<String>,
    )

    data class RadarDiffResult(
        val pkg: String,
        val oldVer: String,
        val newVer: String,
        val addedBundleCount: Int,
        val changedBundleCount: Int,
        val removedBundleCount: Int,
        val addedAssetCount: Int,
        val newPets: List<NewPetEntry>,
        val categories: List<DiffCategory>,
    )

    data class LatestHighlight(
        val petVersion: String,
        val defVersion: String,
        val cfgVersion: String,
        val newestPets: List<Pair<String, String>>, // pid -> name
        val newestNamecardIds: List<String>,
        val snapshotsByPkg: Map<String, List<SnapshotMeta>>,
    )

    private val radarDir: File
        get() = File(context.filesDir, "manifest_radar").apply { mkdirs() }

    private fun gzipWrite(file: File, text: String) {
        val baos = ByteArrayOutputStream()
        GZIPOutputStream(baos).use { it.write(text.toByteArray(Charsets.UTF_8)) }
        val tmp = File(file.parentFile, "${file.name}.tmp")
        tmp.writeBytes(baos.toByteArray())
        if (!tmp.renameTo(file)) {
            tmp.copyTo(file, overwrite = true)
            tmp.delete()
        }
    }

    private fun gzipReadJson(file: File): JSONObject {
        val raw = GZIPInputStream(file.inputStream()).use { it.readBytes() }
        return JSONObject(String(raw, Charsets.UTF_8))
    }

    fun captureCurrentSnapshots(force: Boolean = false): Int {
        var captured = 0
        val now = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())
        for (pkg in RADAR_PKGS) {
            try {
                val lm = skinEngine.loadManifest(pkg)
                val outFile = File(radarDir, "${pkg}_${lm.version}.json.gz")
                if (outFile.isFile && !force) continue
                val bundlesObj = JSONObject()
                for (b in lm.parsed.bundles) {
                    bundlesObj.put(b.name, JSONArray().put(b.fhash).put(b.fsize))
                }
                val assetsArr = JSONArray()
                for ((ap, _) in lm.parsed.assets) {
                    if (!ap.endsWith(".meta", ignoreCase = true)) {
                        assetsArr.put(ap)
                    }
                }
                val root = JSONObject().apply {
                    put("pkg", pkg)
                    put("version", lm.version)
                    put("captured_at", now)
                    put("bundles", bundlesObj)
                    put("assets", assetsArr)
                }
                gzipWrite(outFile, root.toString())
                captured++
            } catch (_: Throwable) {
            }
        }
        return captured
    }

    fun loadOverview(): LatestHighlight {
        captureCurrentSnapshots(force = false)
        val liveVers = HashMap<String, String>()
        for (pkg in RADAR_PKGS) {
            try {
                liveVers[pkg] = skinEngine.loadManifest(pkg).version
            } catch (_: Throwable) {
            }
        }

        val byPkg = LinkedHashMap<String, List<SnapshotMeta>>()
        val files = radarDir.listFiles { f -> f.isFile && f.name.endsWith(".json.gz") }.orEmpty()
        for (pkg in RADAR_PKGS) {
            val prefix = "${pkg}_"
            val list = files.filter { it.name.startsWith(prefix) }
                .mapNotNull { f ->
                    val ver = f.name.removePrefix(prefix).removeSuffix(".json.gz")
                    val isLive = ver == liveVers[pkg]
                    var bCnt = 0
                    var aCnt = 0
                    try {
                        val jo = gzipReadJson(f)
                        bCnt = jo.optJSONObject("bundles")?.length() ?: 0
                        aCnt = jo.optJSONArray("assets")?.length() ?: 0
                    } catch (_: Throwable) {
                    }
                    SnapshotMeta(
                        pkg = pkg,
                        version = ver,
                        label = formatVerLabel(ver) + if (isLive) "（当前）" else "",
                        bundleCount = bCnt,
                        assetCount = aCnt,
                        isLive = isLive,
                        filePath = f.absolutePath,
                    )
                }
                .sortedByDescending { it.version }
            byPkg[pkg] = list
        }

        // Newest pets from live PetAnimPackage (top 20 highest regular/skin IDs)
        val newestPets = ArrayList<Pair<String, String>>()
        try {
            val petLm = skinEngine.loadManifest(AndroidSkinEngine.PET_PKG)
            val rx = Regex("^(?:ppets_|pskilltimeline_spines_)(\\d+)$", RegexOption.IGNORE_CASE)
            val pids = petLm.parsed.bundles.mapNotNull { b ->
                rx.matchEntire(b.name)?.groupValues?.get(1)
            }.distinct()
            val normalTop = pids.filter { (it.toLongOrNull() ?: 0L) in 1000L..9999L }
                .sortedByDescending { it.toLongOrNull() ?: 0L }.take(10)
            val skinTop = pids.filter { (it.toLongOrNull() ?: 0L) >= 1_400_000L }
                .sortedByDescending { it.toLongOrNull() ?: 0L }.take(10)
            for (pid in (normalTop + skinTop)) {
                val nm = skinEngine.getPetName(pid)
                newestPets.add(pid to nm)
            }
        } catch (_: Throwable) {
        }

        val newestNamecards = ArrayList<String>()
        try {
            val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed
            val ncRx = Regex("^art_ui_namecard_cardbg_(\\d+)$", RegexOption.IGNORE_CASE)
            val ncs = dm.bundles.mapNotNull { ncRx.matchEntire(it.name)?.groupValues?.get(1) }
                .sortedByDescending { it.toIntOrNull() ?: 0 }
                .take(12)
            newestNamecards.addAll(ncs)
        } catch (_: Throwable) {
        }

        return LatestHighlight(
            petVersion = liveVers["PetAnimPackage"].orEmpty(),
            defVersion = liveVers["DefaultPackage"].orEmpty(),
            cfgVersion = liveVers["ConfigPackage"].orEmpty(),
            newestPets = newestPets,
            newestNamecardIds = newestNamecards,
            snapshotsByPkg = byPkg,
        )
    }

    fun diffVersions(pkg: String, oldVer: String, newVer: String): RadarDiffResult {
        val f1 = File(radarDir, "${pkg}_${oldVer}.json.gz")
        val f2 = File(radarDir, "${pkg}_${newVer}.json.gz")
        require(f1.isFile && f2.isFile) { "未找到所选版本快照（$oldVer / $newVer）" }
        val j1 = gzipReadJson(f1)
        val j2 = gzipReadJson(f2)

        val b1 = j1.optJSONObject("bundles") ?: JSONObject()
        val b2 = j2.optJSONObject("bundles") ?: JSONObject()
        val keys1 = HashSet<String>().apply { b1.keys().forEachRemaining { add(it) } }
        val keys2 = HashSet<String>().apply { b2.keys().forEachRemaining { add(it) } }

        val addedB = (keys2 - keys1).sorted()
        val removedB = (keys1 - keys2).sorted()
        val changedB = (keys1 intersect keys2).filter { k ->
            b1.optJSONArray(k)?.optString(0) != b2.optJSONArray(k)?.optString(0)
        }

        val a1 = HashSet<String>()
        j1.optJSONArray("assets")?.let { arr -> for (i in 0 until arr.length()) a1.add(arr.optString(i)) }
        val addedAssets = ArrayList<String>()
        j2.optJSONArray("assets")?.let { arr ->
            for (i in 0 until arr.length()) {
                val ap = arr.optString(i)
                if (ap !in a1) addedAssets.add(ap)
            }
        }

        val newPets = ArrayList<NewPetEntry>()
        if (pkg == "PetAnimPackage") {
            val rx = Regex("^(?:ppets_|pskilltimeline_spines_)(\\d+)$", RegexOption.IGNORE_CASE)
            for (bn in addedB) {
                val m = rx.matchEntire(bn) ?: continue
                val pid = m.groupValues[1]
                val sz = b2.optJSONArray(bn)?.optLong(1, 0L) ?: 0L
                newPets.add(
                    NewPetEntry(
                        pid = pid,
                        name = skinEngine.getPetName(pid),
                        bundle = bn,
                        sizeBytes = sz,
                        isSpine = bn.startsWith("pskilltimeline_", ignoreCase = true),
                    )
                )
            }
        }

        val catMap = LinkedHashMap<String, Pair<String, MutableList<String>>>()
        for (ap in addedAssets) {
            val low = ap.lowercase()
            var cid = "other"
            var clbl = "📦 其他资源"
            for ((rid, rlbl, needles) in CATEGORY_RULES) {
                if (needles.any { it in low }) {
                    cid = rid
                    clbl = rlbl
                    break
                }
            }
            val entry = catMap.getOrPut(cid) { clbl to ArrayList() }
            if (entry.second.size < 60) {
                entry.second.add(ap.substringAfterLast('/'))
            }
        }

        val cats = catMap.entries.map { DiffCategory(it.key, it.value.first, it.value.second) }
            .sortedByDescending { it.items.size }

        return RadarDiffResult(
            pkg = pkg,
            oldVer = oldVer,
            newVer = newVer,
            addedBundleCount = addedB.size,
            changedBundleCount = changedB.size,
            removedBundleCount = removedB.size,
            addedAssetCount = addedAssets.size,
            newPets = newPets,
            categories = cats,
        )
    }
}
