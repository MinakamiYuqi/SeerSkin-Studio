package com.minakami.seerskin.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.Rect
import com.minakami.seerskin.storage.StorageBridge
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.zip.ZipFile

/**
 * Full-featured Android skin engine:
 *  - Local live catalog from ConfigPackage/monsters.bytes (6,500+ pets + Transform auto-detection)
 *  - Free pet swap + dual-form linked swap + 200x200 ASTC_6x6 head sync
 *  - Built-in author-made Nailong delta-patch synthesis (4K/8K ASTC_5x5 + head)
 *  - Custom gallery PNG head injection & custom atlas PNG import/export
 *  - Automatic pristine original bundle backup & byte-exact restore
 */
class AndroidSkinEngine(
    private val context: Context,
    val bridge: StorageBridge,
) {
    companion object {
        const val PET_PKG = "PetAnimPackage"
        const val HEAD_PKG = "DefaultPackage"
        const val CONFIG_PKG = "ConfigPackage"
        private const val PET_PREFAB_FMT = "assets/pets/%s.prefab"
        private const val HEAD_ASSET_FMT = "assets/art/ui/assets/pet/head/%s.png"
    }

    data class PetCatalogItem(
        val id: String,
        val name: String,
        val transform: Int,
        val isSkinRange: Boolean,
        val cached: Boolean,
    )

    data class BuiltinSkinItem(
        val id: String,
        val pid: String,
        val title: String,
        val petName: String,
        val author: String,
        val tags: List<String>,
        val desc: String,
        val texName: String,
        val patchCount: Int,
        val cached: Boolean,
    )

    data class ActiveSwapRecord(
        val pkg: String,
        val targetPid: String,
        val skinLabel: String,
        val kind: String,
        val bundleName: String,
        val origFhash: String,
        val origFcrc: String,
        val origFsize: Long,
        val newFhash: String,
        val backupPath: String,
        val time: String,
    )

    private val dataRoot: File by lazy { File(context.filesDir, "userdata").apply { mkdirs() } }
    private val backupDir: File by lazy { File(dataRoot, "backup/original_bundles").apply { mkdirs() } }
    private val headCacheDir: File by lazy { File(dataRoot, "head_cache").apply { mkdirs() } }
    private val activeSwapsFile: File by lazy { File(dataRoot, "active_swaps.json") }
    private val lock = Any()

    private var cachedCatalog: List<PetCatalogItem> = emptyList()
    private var cachedNameMap: Map<String, String> = emptyMap()

    private fun nowStr(): String =
        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())

    private fun cleanPid(pid: String): String {
        val s = pid.trim()
        require(s.isNotEmpty() && s.all { it.isDigit() }) { "无效的精灵序号：$pid" }
        return s
    }

    // ------------------------------------------------------------------
    // Manifest & Backup Helpers
    // ------------------------------------------------------------------
    data class LoadedManifest(
        val version: String,
        val bytesPath: String,
        val hashPath: String,
        val raw: ByteArray,
        val parsed: YooManifest.ParsedManifest,
    )

    fun loadManifest(pkg: String): LoadedManifest {
        val mdir = "${StorageBridge.YOO_ROOT}/$pkg/ManifestFiles"
        val verPath = "$mdir/PackageManifest_$pkg.version"
        val ver = String(bridge.readBytes(verPath), Charsets.UTF_8).trim()
        val bytesPath = "$mdir/PackageManifest_${pkg}_$ver.bytes"
        val hashPath = "$mdir/PackageManifest_${pkg}_$ver.hash"
        val raw = bridge.readBytes(bytesPath)
        val parsed = YooManifest.parse(raw)
        return LoadedManifest(ver, bytesPath, hashPath, raw, parsed)
    }

    private fun remoteBundleDataPath(pkg: String, fhash: String): String =
        "${StorageBridge.YOO_ROOT}/$pkg/CacheBundleFiles/${fhash.take(2)}/$fhash/__data"

    private fun remoteBundleInfoPath(pkg: String, fhash: String): String =
        "${StorageBridge.YOO_ROOT}/$pkg/CacheBundleFiles/${fhash.take(2)}/$fhash/__info"

    private fun findGameApkPath(): String? = try {
        context.packageManager.getApplicationInfo(StorageBridge.GAME_PKG, 0).sourceDir
    } catch (_: Throwable) {
        null
    }

    /**
     * Read official bundle bytes from sdcard YooAsset CacheBundleFiles first, falling back to
     * built-in `assets/yoo/<pkg>/<fhash>` inside the game's base.apk when not yet cached externally.
     */
    private fun readBundleBytesOrApk(pkg: String, fhash: String): ByteArray? {
        val remote = remoteBundleDataPath(pkg, fhash)
        if (bridge.exists(remote)) {
            return bridge.readBytes(remote)
        }
        val apkPath = findGameApkPath() ?: return null
        return try {
            ZipFile(apkPath).use { zf ->
                val entry = zf.getEntry("assets/yoo/$pkg/$fhash")
                    ?: zf.getEntry("assets/yoo/$pkg/$fhash.bundle")
                    ?: return@use null
                zf.getInputStream(entry).use { it.readBytes() }
            }
        } catch (_: Throwable) {
            null
        }
    }

    private fun preserveOriginalBundle(pkg: String, origFhash: String, remoteDataPath: String): File {
        val dst = File(backupDir, "$pkg/${origFhash.take(2)}/$origFhash/__data")
        if (!dst.isFile) {
            if (bridge.exists(remoteDataPath)) {
                bridge.copyToLocalFile(remoteDataPath, dst)
            } else {
                val apkBytes = readBundleBytesOrApk(pkg, origFhash)
                if (apkBytes != null) {
                    dst.parentFile?.mkdirs()
                    dst.writeBytes(apkBytes)
                }
            }
        }
        return dst
    }

    private fun writePatchedCacheBundle(pkg: String, dataBytes: ByteArray): Triple<String, String, Long> {
        val newHash = YooManifest.computeMd5(dataBytes)
        val newCrc = YooManifest.computeYooCrc(dataBytes)
        val newSize = dataBytes.size.toLong()
        val infoBytes = YooManifest.buildCacheInfoBytes(newCrc, newSize)
        bridge.writeBytes(remoteBundleDataPath(pkg, newHash), dataBytes)
        bridge.writeBytes(remoteBundleInfoPath(pkg, newHash), infoBytes)
        return Triple(newHash, newCrc, newSize)
    }

    private fun commitManifestUpdates(lm: LoadedManifest, updates: List<YooManifest.PatchUpdate>) {
        if (updates.isEmpty()) return
        val newRaw = YooManifest.patchManifestBytes(lm.raw, updates)
        val newMd5 = YooManifest.computeMd5(newRaw).toByteArray(Charsets.US_ASCII)
        bridge.writeBytes(lm.bytesPath, newRaw)
        bridge.writeBytes(lm.hashPath, newMd5)
    }

    // ------------------------------------------------------------------
    // Active Swaps Persistence
    // ------------------------------------------------------------------
    fun loadActiveSwaps(): MutableList<ActiveSwapRecord> {
        if (!activeSwapsFile.isFile) return mutableListOf()
        return try {
            val arr = JSONArray(activeSwapsFile.readText(Charsets.UTF_8))
            val list = ArrayList<ActiveSwapRecord>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                list.add(
                    ActiveSwapRecord(
                        pkg = o.getString("pkg"),
                        targetPid = o.getString("targetPid"),
                        skinLabel = o.getString("skinLabel"),
                        kind = o.getString("kind"),
                        bundleName = o.getString("bundleName"),
                        origFhash = o.getString("origFhash"),
                        origFcrc = o.getString("origFcrc"),
                        origFsize = o.getLong("origFsize"),
                        newFhash = o.getString("newFhash"),
                        backupPath = o.getString("backupPath"),
                        time = o.optString("time", ""),
                    )
                )
            }
            list
        } catch (_: Throwable) {
            mutableListOf()
        }
    }

    private fun saveActiveSwaps(list: List<ActiveSwapRecord>) {
        val arr = JSONArray()
        for (r in list) {
            arr.put(
                JSONObject().apply {
                    put("pkg", r.pkg)
                    put("targetPid", r.targetPid)
                    put("skinLabel", r.skinLabel)
                    put("kind", r.kind)
                    put("bundleName", r.bundleName)
                    put("origFhash", r.origFhash)
                    put("origFcrc", r.origFcrc)
                    put("origFsize", r.origFsize)
                    put("newFhash", r.newFhash)
                    put("backupPath", r.backupPath)
                    put("time", r.time)
                }
            )
        }
        val tmp = File(activeSwapsFile.parentFile, ".tmp_swaps.json")
        tmp.writeText(arr.toString(2), Charsets.UTF_8)
        tmp.renameTo(activeSwapsFile)
    }

    private fun upsertRecord(
        records: MutableList<ActiveSwapRecord>,
        pkg: String,
        targetPid: String,
        skinLabel: String,
        kind: String,
        bundle: YooManifest.BundleRecord,
        newFhash: String,
        backupFile: File,
    ) {
        // Preserve original official hash/crc/size if this bundle was already modded earlier
        val prevForBundle = records.firstOrNull { it.pkg == pkg && it.bundleName == bundle.name }
        val origFhash = prevForBundle?.origFhash ?: bundle.fhash
        val origFcrc = prevForBundle?.origFcrc ?: bundle.fcrc
        val origFsize = prevForBundle?.origFsize ?: bundle.fsize
        val origBak = prevForBundle?.backupPath ?: backupFile.absolutePath

        records.removeAll { it.pkg == pkg && it.targetPid == targetPid }
        records.add(
            ActiveSwapRecord(
                pkg = pkg,
                targetPid = targetPid,
                skinLabel = skinLabel,
                kind = kind,
                bundleName = bundle.name,
                origFhash = origFhash,
                origFcrc = origFcrc,
                origFsize = origFsize,
                newFhash = newFhash,
                backupPath = origBak,
                time = nowStr(),
            )
        )
    }

    // ------------------------------------------------------------------
    // 1. Live Local Catalog & Head Extraction
    // ------------------------------------------------------------------
    fun loadCatalog(forceRefresh: Boolean = false, log: (String) -> Unit = {}): List<PetCatalogItem> {
        if (!forceRefresh && cachedCatalog.isNotEmpty()) return cachedCatalog

        val petLm = loadManifest(PET_PKG)
        val cachedHashes = bridge.listCachedBundleHashes(PET_PKG)
        val cfgLm = loadManifest(CONFIG_PKG)

        val monHit = cfgLm.parsed.findAsset("assets/game/configs/bytes/monsters.bytes")
            ?: cfgLm.parsed.assets.firstOrNull { it.first.lowercase().endsWith("/monsters.bytes") }
                ?.let { it.first to cfgLm.parsed.bundles[it.second] }
            ?: throw IllegalStateException("未在 ConfigPackage 清单中找到 monsters.bytes")

        val cfgBytes = bridge.readBytes(remoteBundleDataPath(CONFIG_PKG, monHit.second.fhash))
        val cfgBundle = UnityFsBundle.unpack(cfgBytes)
        val cfgSf = UnityFsBundle.parseSerializedFile(cfgBundle.mainSerializedNode().data)
        val (_, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters")
            ?: throw IllegalStateException("ConfigPackage 中未找到 monsters TextAsset")
        val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)

        // Build map of petId -> cached boolean
        val cachedPids = HashSet<String>()
        for ((apath, bid) in petLm.parsed.assets) {
            val b = petLm.parsed.bundles[bid]
            if (b.fhash in cachedHashes && apath.lowercase().startsWith("assets/pets/")) {
                val pid = apath.substringAfterLast('/').substringBefore('.')
                cachedPids.add(pid)
            }
        }

        val items = ArrayList<PetCatalogItem>(monsters.size)
        val names = HashMap<String, String>(monsters.size)
        for (m in monsters.values) {
            val pidStr = m.petId.toString()
            names[pidStr] = m.name
            items.add(
                PetCatalogItem(
                    id = pidStr,
                    name = m.name,
                    transform = m.transform,
                    isSkinRange = m.petId > 6000,
                    cached = pidStr in cachedPids,
                )
            )
        }
        // Also include any skin/special assets present in PetAnimPackage manifest not in monsters.bytes
        for ((apath, bid) in petLm.parsed.assets) {
            if (!apath.lowercase().startsWith("assets/pets/")) continue
            val pid = apath.substringAfterLast('/').substringBefore('.')
            if (pid.all { it.isDigit() } && pid !in names) {
                val b = petLm.parsed.bundles[bid]
                val nm = "精灵 #$pid"
                names[pid] = nm
                items.add(
                    PetCatalogItem(
                        id = pid,
                        name = nm,
                        transform = 0,
                        isSkinRange = (pid.toIntOrNull() ?: 0) > 6000,
                        cached = b.fhash in cachedHashes,
                    )
                )
            }
        }

        items.sortBy { it.id.toLongOrNull() ?: Long.MAX_VALUE }
        cachedCatalog = items
        cachedNameMap = names
        log("[图鉴] 已解析本地安卓图鉴 ${items.size} 只精灵（已缓存模型 ${cachedPids.size} 个）")
        return items
    }

    fun getPetName(pid: String): String = cachedNameMap[pid] ?: "#$pid"

    fun getHeadBitmap(pid: String): Bitmap? {
        val pidS = pid.trim()
        if (!pidS.all { it.isDigit() }) return null
        val cacheFile = File(headCacheDir, "$pidS.png")
        if (cacheFile.isFile) {
            return BitmapFactory.decodeFile(cacheFile.absolutePath)
        }
        return try {
            val headLm = loadManifest(HEAD_PKG)
            val hit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(pidS)) ?: return null
            val dp = remoteBundleDataPath(HEAD_PKG, hit.second.fhash)
            if (!bridge.exists(dp)) return null
            val bundle = UnityFsBundle.unpack(bridge.readBytes(dp))
            val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
            val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.name == pidS } ?: return null
            val bmp = UnityFsBundle.decodeTexture2D(bundle, tex)
            FileOutputStream(cacheFile).use { bmp.compress(Bitmap.CompressFormat.PNG, 95, it) }
            bmp
        } catch (_: Throwable) {
            null
        }
    }

    // ------------------------------------------------------------------
    // 2. Free Swap & Dual-Form Swap (+ Head Sync)
    // ------------------------------------------------------------------
    fun swapPets(
        pairs: List<Pair<String, String>>,
        syncHead: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        // Always ensure NewSeer is stopped before updating manifests so it reloads fresh bundles & heads
        try {
            bridge.forceStopGame()
            Thread.sleep(300)
        } catch (_: Throwable) {
        }

        val petLm = loadManifest(PET_PKG)
        val headLm = if (syncHead) loadManifest(HEAD_PKG) else null
        val petUpdates = LinkedHashMap<Int, YooManifest.PatchUpdate>()
        val headBundleCache = LinkedHashMap<String, Pair<YooManifest.BundleRecord, UnityFsBundle.Bundle>>()
        val headModifiedTargets = ArrayList<Triple<String, String, YooManifest.BundleRecord>>()
        val headSkippedReasons = ArrayList<String>()
        val records = loadActiveSwaps()

        for ((rawTarget, rawSkin) in pairs) {
            val tPid = cleanPid(rawTarget)
            val sPid = cleanPid(rawSkin)
            val tPath = PET_PREFAB_FMT.format(tPid)
            val sPath = PET_PREFAB_FMT.format(sPid)

            val tHit = petLm.parsed.findAsset(tPath)
                ?: throw IllegalArgumentException("清单中未找到目标精灵 #$tPid")
            val sHit = petLm.parsed.findAsset(sPath)
                ?: throw IllegalArgumentException("清单中未找到皮肤精灵 #$sPid")
            val tBundle = tHit.second
            val sBundle = sHit.second

            val tRemote = remoteBundleDataPath(PET_PKG, tBundle.fhash)
            val sRemote = remoteBundleDataPath(PET_PKG, sBundle.fhash)
            if (!bridge.exists(tRemote) && readBundleBytesOrApk(PET_PKG, tBundle.fhash) == null) {
                throw IllegalStateException("本地未缓存目标精灵 #$tPid，请先在游戏图鉴查看一次该精灵")
            }

            // Preserve pristine original target bundle before modifying
            val origBak = preserveOriginalBundle(PET_PKG, tBundle.fhash, tRemote)

            // Read source skin bundle (prefer clean backup if source itself was previously modded)
            val cleanSkinSrc = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == sBundle.name }
                ?.backupPath?.let { File(it) }?.takeIf { it.isFile }
            val skinBytes = cleanSkinSrc?.readBytes()
                ?: readBundleBytesOrApk(PET_PKG, sBundle.fhash)
                ?: throw IllegalStateException("本地未缓存皮肤精灵 #$sPid，请先在游戏图鉴查看一次该精灵")

            val bundle = UnityFsBundle.unpack(skinBytes)
            UnityFsBundle.rewriteAssetBundleContainerPath(
                bundle = bundle,
                newAssetPathLower = tPath,
                newBundleName = tBundle.name,
            )
            val newBytes = UnityFsBundle.pack(bundle)
            val (newHash, newCrc, newSize) = writePatchedCacheBundle(PET_PKG, newBytes)
            petUpdates[tBundle.index] = YooManifest.PatchUpdate(tBundle, newHash, newCrc, newSize)
            upsertRecord(records, PET_PKG, tPid, getPetName(sPid), "swap", tBundle, newHash, origBak)
            log("[模型] #$tPid (${getPetName(tPid)}) ← #$sPid (${getPetName(sPid)}) (${newSize / 1024} KB，已重写独立 CAB 标识)")

            // Optional head sync (with base.apk fallback + transformed skin ID fallback + explicit logging)
            if (syncHead && headLm != null) {
                try {
                    val thHit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(tPid))
                    // For transformed skin IDs like 11400xxx, also fall back to base skin head 1400xxx
                    val shPidResolved = when {
                        headLm.parsed.findAsset(HEAD_ASSET_FMT.format(sPid)) != null -> sPid
                        sPid.length == 8 && sPid.startsWith("1140") &&
                            headLm.parsed.findAsset(HEAD_ASSET_FMT.format(sPid.drop(1))) != null -> sPid.drop(1)
                        else -> null
                    }
                    val shHit = shPidResolved?.let { headLm.parsed.findAsset(HEAD_ASSET_FMT.format(it)) }

                    when {
                        thHit == null -> {
                            val r = "清单中无目标 #$tPid 头像"
                            headSkippedReasons.add(r)
                            log("[头像] 跳过 #$tPid：$r")
                        }
                        shHit == null || shPidResolved == null -> {
                            val r = "清单中无皮肤 #$sPid 独立头像"
                            headSkippedReasons.add(r)
                            log("[头像] 跳过 #$tPid：$r")
                        }
                        else -> {
                            val thB = thHit.second
                            val shB = shHit.second
                            val thRemote = remoteBundleDataPath(HEAD_PKG, thB.fhash)

                            val srcHeadBytes = readBundleBytesOrApk(HEAD_PKG, shB.fhash)
                            val tgtHeadBytes = if (thB.name in headBundleCache) null else readBundleBytesOrApk(HEAD_PKG, thB.fhash)

                            if (srcHeadBytes == null) {
                                val r = "缺少皮肤头像包 ${shB.name}（请先在游戏皮肤/图鉴页查看一次 #$sPid）"
                                headSkippedReasons.add(r)
                                log("[头像] 跳过 #$tPid：$r")
                            } else if (thB.name !in headBundleCache && tgtHeadBytes == null) {
                                val r = "缺少目标头像包 ${thB.name}（请先在游戏背包查看一次 #$tPid）"
                                headSkippedReasons.add(r)
                                log("[头像] 跳过 #$tPid：$r")
                            } else {
                                preserveOriginalBundle(HEAD_PKG, thB.fhash, thRemote)
                                val srcHeadBundle = UnityFsBundle.unpack(srcHeadBytes)
                                val srcSf = UnityFsBundle.parseSerializedFile(srcHeadBundle.mainSerializedNode().data)
                                val srcTex = UnityFsBundle.listTexture2Ds(srcSf).firstOrNull { it.name == shPidResolved }
                                if (srcTex == null) {
                                    val r = "皮肤头像包中未找到纹理 $shPidResolved"
                                    headSkippedReasons.add(r)
                                    log("[头像] 跳过 #$tPid：$r")
                                } else {
                                    val srcBmp = UnityFsBundle.decodeTexture2D(srcHeadBundle, srcTex)
                                    val entry = headBundleCache.getOrPut(thB.name) {
                                        thB to UnityFsBundle.unpack(tgtHeadBytes!!)
                                    }
                                    UnityFsBundle.patchTexture2D(entry.second, tPid, srcBmp, astcQuality = 20.0f)
                                    srcBmp.recycle()
                                    headModifiedTargets.add(Triple(tPid, getPetName(sPid), thB))
                                    File(headCacheDir, "$tPid.png").delete()
                                    log("[头像] #$tPid 头像已同步 ← #$shPidResolved (${shB.name} -> ${thB.name})")
                                }
                            }
                        }
                    }
                } catch (e: Throwable) {
                    val r = e.message ?: e.javaClass.simpleName
                    headSkippedReasons.add(r)
                    log("[头像] 跳过 #$tPid 头像同步：$r")
                }
            }
        }

        commitManifestUpdates(petLm, petUpdates.values.toList())
        log("[清单] PetAnimPackage 清单已更新")

        if (headLm != null && headBundleCache.isNotEmpty()) {
            val headUpdates = ArrayList<YooManifest.PatchUpdate>()
            val newHashByBundle = HashMap<String, String>()
            for ((bname, pair) in headBundleCache) {
                val (hb, uBundle) = pair
                val packed = UnityFsBundle.pack(uBundle)
                val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, packed)
                headUpdates.add(YooManifest.PatchUpdate(hb, nh, nc, ns))
                newHashByBundle[bname] = nh
            }
            for ((tPid, skinLbl, hb) in headModifiedTargets) {
                val bakFile = File(backupDir, "$HEAD_PKG/${hb.fhash.take(2)}/${hb.fhash}/__data")
                upsertRecord(records, HEAD_PKG, tPid, skinLbl, "swap", hb, newHashByBundle[hb.name]!!, bakFile)
            }
            commitManifestUpdates(headLm, headUpdates)
            log("[清单] DefaultPackage 头像清单已更新（共 ${headModifiedTargets.size} 个头像）")
        }

        saveActiveSwaps(records)
        if (!syncHead) {
            "换肤完成（共 ${pairs.size} 项，仅替换模型），重新打开赛尔号即可生效！"
        } else if (headModifiedTargets.isNotEmpty() && headSkippedReasons.isEmpty()) {
            "换肤完成（模型 + 头像均已同步），重新打开赛尔号即可生效！"
        } else if (headModifiedTargets.isNotEmpty()) {
            "换肤完成（已同步 ${headModifiedTargets.size} 个头像，部分跳过见日志），重开游戏生效！"
        } else {
            val reason = headSkippedReasons.firstOrNull() ?: "头像包未就绪"
            "模型已生效！但头像未同步：$reason"
        }
    }

    // ------------------------------------------------------------------
    // 3. Built-in Author-Made Skins (East-Hui, Gaia, Yingzheng Nailong!)
    // ------------------------------------------------------------------
    fun listBuiltinSkins(): List<BuiltinSkinItem> {
        val raw = context.assets.open("builtin_skins/catalog.json").bufferedReader().use { it.readText() }
        val arr = JSONArray(raw)
        val cachedPids = HashSet<String>()
        if (bridge.mode != StorageBridge.Mode.NONE && bridge.isGameInstalledAndValid()) {
            try {
                val petLm = loadManifest(PET_PKG)
                val hashes = bridge.listCachedBundleHashes(PET_PKG)
                for ((ap, bid) in petLm.parsed.assets) {
                    if (petLm.parsed.bundles[bid].fhash in hashes && ap.lowercase().startsWith("assets/pets/")) {
                        cachedPids.add(ap.substringAfterLast('/').substringBefore('.'))
                    }
                }
            } catch (_: Throwable) {
            }
        }
        val list = ArrayList<BuiltinSkinItem>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val tagsArr = o.optJSONArray("tags")
            val tags = mutableListOf<String>()
            if (tagsArr != null) {
                for (j in 0 until tagsArr.length()) tags.add(tagsArr.getString(j))
            }
            val pid = o.getString("pid")
            list.add(
                BuiltinSkinItem(
                    id = o.getString("id"),
                    pid = pid,
                    title = o.getString("title"),
                    petName = o.getString("pet_name"),
                    author = o.optString("author", "作者自制"),
                    tags = tags,
                    desc = o.optString("desc", ""),
                    texName = o.getString("tex_name"),
                    patchCount = o.optInt("patch_count", 0),
                    cached = pid in cachedPids,
                )
            )
        }
        return list
    }

    fun applyBuiltinSkin(
        skinId: String,
        syncHead: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(500)
        }

        val manifestRaw = context.assets.open("builtin_skins/$skinId/manifest.json")
            .bufferedReader().use { it.readText() }
        val manifest = JSONObject(manifestRaw)
        val pid = manifest.getString("pid")
        val title = manifest.getString("title")
        val texName = manifest.getString("tex_name")
        val patches = manifest.getJSONArray("patches")

        val petLm = loadManifest(PET_PKG)
        val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(pid))
            ?: throw IllegalArgumentException("清单中未找到精灵 #$pid")
        val tBundle = hit.second
        val tRemote = remoteBundleDataPath(PET_PKG, tBundle.fhash)
        if (!bridge.exists(tRemote)) {
            throw IllegalStateException("本地未缓存精灵 #$pid，请先在赛尔号图鉴里点开查看一次该精灵后再应用！")
        }

        val records = loadActiveSwaps()
        val origBak = preserveOriginalBundle(PET_PKG, tBundle.fhash, tRemote)
        // Always stamp delta patches onto pristine official backup so repeated applies stay 100% lossless!
        val pristineFile = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == tBundle.name }
            ?.backupPath?.let { File(it) }?.takeIf { it.isFile } ?: origBak

        log("[作者自制] 正在解包 #$pid 官方原包并解码 ASTC 贴图...")
        val bundle = UnityFsBundle.unpack(pristineFile.readBytes())
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.name == texName }
            ?: UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            ?: throw IllegalStateException("未在模型包中找到 Texture2D 贴图")

        val atlasBmp = UnityFsBundle.decodeTexture2D(bundle, tex)
        val mutableAtlas = atlasBmp.copy(Bitmap.Config.ARGB_8888, true)
        atlasBmp.recycle()

        log("[作者自制] 正在无损合成 ${patches.length()} 个奶龙部件至 ${tex.width}×${tex.height} 图集...")
        val canvas = Canvas(mutableAtlas)
        val clearPaint = android.graphics.Paint().apply {
            xfermode = PorterDuffXfermode(PorterDuff.Mode.CLEAR)
        }
        val opts = BitmapFactory.Options().apply { inPremultiplied = true }

        for (i in 0 until patches.length()) {
            val po = patches.getJSONObject(i)
            val pFile = po.getString("file")
            val rectArr = po.getJSONArray("rect")
            val x0 = rectArr.getInt(0)
            val y0 = rectArr.getInt(1)
            val x1 = rectArr.getInt(2)
            val y1 = rectArr.getInt(3)
            val dstRect = Rect(x0, y0, x1, y1)

            // Clear target UV box first so transparent pixels erase original artwork cleanly
            canvas.drawRect(dstRect, clearPaint)

            context.assets.open("builtin_skins/$skinId/patches/$pFile").use { ins ->
                val partBmp = BitmapFactory.decodeStream(ins, null, opts)
                    ?: throw IllegalStateException("无法读取内置部件: $pFile")
                canvas.drawBitmap(partBmp, null, dstRect, null)
                partBmp.recycle()
            }
        }

        log("[作者自制] 正在多核回编 ASTC_5x5 高清纹理并封装 UnityFS...")
        UnityFsBundle.patchTexture2D(bundle, tex.name, mutableAtlas, astcQuality = 10.0f)
        mutableAtlas.recycle()

        val packed = UnityFsBundle.pack(bundle)
        val (newHash, newCrc, newSize) = writePatchedCacheBundle(PET_PKG, packed)
        commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(tBundle, newHash, newCrc, newSize)))
        upsertRecord(records, PET_PKG, pid, title, "builtin", tBundle, newHash, origBak)
        log("[模型] 「$title」(#$pid) 已写入 (${newSize / 1024} KB)")

        var headDone = false
        if (syncHead) {
            try {
                context.assets.open("builtin_skins/$skinId/head.png").use { ins ->
                    val headBmp = BitmapFactory.decodeStream(ins)
                    if (headBmp != null) {
                        injectHeadInternal(pid, headBmp, title, "builtin", records, log)
                        headBmp.recycle()
                        headDone = true
                    }
                }
            } catch (e: Throwable) {
                log("[头像] 跳过专属头像写入：${e.message}")
            }
        }

        saveActiveSwaps(records)
        "「$title」已一键生效（${if (headDone) "模型 + 专属头像" else "仅模型"}），打开赛尔号即可查看！"
    }

    // ------------------------------------------------------------------
    // 4. Custom Head Injection & Custom Atlas Recolor Import
    // ------------------------------------------------------------------
    fun injectCustomHead(targetPid: String, bitmap: Bitmap, log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val pid = cleanPid(targetPid)
        val records = loadActiveSwaps()
        injectHeadInternal(pid, bitmap, "自定义头像", "custom_head", records, log)
        saveActiveSwaps(records)
        "精灵 #$pid 自定义 200×200 头像已写入，重启游戏生效！"
    }

    private fun injectHeadInternal(
        pid: String,
        bitmap: Bitmap,
        label: String,
        kind: String,
        records: MutableList<ActiveSwapRecord>,
        log: (String) -> Unit,
    ) {
        val headLm = loadManifest(HEAD_PKG)
        val hit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(pid))
            ?: throw IllegalArgumentException("未在 DefaultPackage 中找到精灵 #$pid 的头像资源")
        val hb = hit.second
        val hRemote = remoteBundleDataPath(HEAD_PKG, hb.fhash)
        val rawHeadBytes = readBundleBytesOrApk(HEAD_PKG, hb.fhash)
            ?: throw IllegalStateException("本地未缓存精灵 #$pid 所在头像包，请先在游戏图鉴中浏览一次")
        val bak = preserveOriginalBundle(HEAD_PKG, hb.fhash, hRemote)
        val bundle = UnityFsBundle.unpack(rawHeadBytes)
        UnityFsBundle.patchTexture2D(bundle, pid, bitmap, astcQuality = 20.0f)
        val packed = UnityFsBundle.pack(bundle)
        val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, packed)
        commitManifestUpdates(headLm, listOf(YooManifest.PatchUpdate(hb, nh, nc, ns)))
        upsertRecord(records, HEAD_PKG, pid, label, kind, hb, nh, bak)
        File(headCacheDir, "$pid.png").delete()
        log("[头像] #$pid 专属头像已写入 DefaultPackage (${ns / 1024} KB)")
    }

    fun applyCustomAtlas(targetPid: String, bitmap: Bitmap, log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val pid = cleanPid(targetPid)
        val petLm = loadManifest(PET_PKG)
        val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(pid))
            ?: throw IllegalArgumentException("清单中未找到精灵 #$pid")
        val tb = hit.second
        val tRemote = remoteBundleDataPath(PET_PKG, tb.fhash)
        if (!bridge.exists(tRemote)) {
            throw IllegalStateException("本地未缓存精灵 #$pid，请先在游戏图鉴查看一次")
        }
        val records = loadActiveSwaps()
        val origBak = preserveOriginalBundle(PET_PKG, tb.fhash, tRemote)
        val pristine = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == tb.name }
            ?.backupPath?.let { File(it) }?.takeIf { it.isFile } ?: origBak

        val bundle = UnityFsBundle.unpack(pristine.readBytes())
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            ?: throw IllegalStateException("模型包中未找到 Texture2D 贴图")

        log("[自制图集] 正在将图片编码为 ${tex.width}×${tex.height} ASTC 并回填 #$pid...")
        UnityFsBundle.patchTexture2D(bundle, tex.name, bitmap, astcQuality = 10.0f)
        val packed = UnityFsBundle.pack(bundle)
        val (nh, nc, ns) = writePatchedCacheBundle(PET_PKG, packed)
        commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(tb, nh, nc, ns)))
        upsertRecord(records, PET_PKG, pid, "自定义图集", "recolor", tb, nh, origBak)
        saveActiveSwaps(records)
        log("[自制图集] #$pid 回填完成 (${ns / 1024} KB)")
        "精灵 #$pid 自定义图集已回填进游戏，重启游戏生效！"
    }

    // ------------------------------------------------------------------
    // 5. Byte-Exact Restore (Single or All)
    // ------------------------------------------------------------------
    fun restore(onlyPid: String? = null, log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 正在安全关闭赛尔号...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val records = loadActiveSwaps()
        val targets = if (onlyPid != null) records.filter { it.targetPid == onlyPid } else records.toList()
        if (targets.isEmpty()) return "当前没有需要还原的记录。"

        val byPkg = targets.groupBy { it.pkg }
        var restoredBundles = 0

        for ((pkg, list) in byPkg) {
            val lm = loadManifest(pkg)
            val updates = ArrayList<YooManifest.PatchUpdate>()
            val seenBundles = HashSet<String>()
            for (rec in list) {
                if (!seenBundles.add(rec.bundleName)) continue
                val b = lm.parsed.bundleByName[rec.bundleName] ?: continue
                val bakFile = File(rec.backupPath)
                if (bakFile.isFile) {
                    val origBytes = bakFile.readBytes()
                    bridge.writeBytes(remoteBundleDataPath(pkg, rec.origFhash), origBytes)
                    bridge.writeBytes(
                        remoteBundleInfoPath(pkg, rec.origFhash),
                        YooManifest.buildCacheInfoBytes(rec.origFcrc, rec.origFsize),
                    )
                }
                updates.add(YooManifest.PatchUpdate(b, rec.origFhash, rec.origFcrc, rec.origFsize))
                restoredBundles++
                log("[还原] $pkg / ${rec.bundleName} -> 官方原版 (${rec.origFhash.take(10)}...)")
            }
            commitManifestUpdates(lm, updates)
        }

        if (onlyPid != null) {
            records.removeAll { it.targetPid == onlyPid }
        } else {
            records.clear()
        }
        saveActiveSwaps(records)
        "已逐字节还原 $restoredBundles 个官方资源包！"
    }
}
