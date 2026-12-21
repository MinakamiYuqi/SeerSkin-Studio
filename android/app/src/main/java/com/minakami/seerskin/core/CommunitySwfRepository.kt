package com.minakami.seerskin.core

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/**
 * Cloud on-demand player-made Flash .swf showcase & downloader (backed by Git repository).
 * Only catalog.json + 23 lightweight JPEG previews (~324 KB) live inside APK assets;
 * raw 41 MB .swf files are downloaded on demand with SHA-256 verification.
 */
object CommunitySwfRepository {

    const val DEFAULT_REPO = "MinakamiYuqi/SeerSkin-Studio"
    const val DEFAULT_BRANCH = "main"

    private val RAW_BASES: List<Pair<String, String>> = listOf(
        "github_raw" to "https://raw.githubusercontent.com/{repo}/{branch}/community_swf/{rel}",
        "jsdelivr_cdn" to "https://cdn.jsdelivr.net/gh/{repo}@{branch}/community_swf/{rel}",
        "fastly_jsdelivr" to "https://fastly.jsdelivr.net/gh/{repo}@{branch}/community_swf/{rel}",
        "gh_proxy" to "https://gh-proxy.com/https://raw.githubusercontent.com/{repo}/{branch}/community_swf/{rel}",
    )

    data class CategoryTab(
        val id: String,
        val label: String,
    )

    data class CommunitySwfItem(
        val id: String,
        val title: String,
        val filename: String,
        val category: String,
        val categoryLabel: String,
        val tags: List<String>,
        val targetPid: String,
        val targetName: String,
        val author: String,
        val summary: String,
        val sizeBytes: Long,
        val sha256: String,
        val fps: Double,
        val frameCount: Int,
        val actionCount: Int,
        val shapeCount: Int,
        val morphCount: Int,
        val bitmapCount: Int,
        val filterCount: Int,
        val isBitmapHeavy: Boolean,
        val recommendedZoom: Double,
        val hasTransform: Boolean,
        val groupId: String,
        val groupTitle: String,
        val formLabel: String,
        val formOrder: Int,
        val downloaded: Boolean,
        val localSwfPath: String,
        val compiledBundle: String,
    )

    data class CommunityDisplayCard(
        val key: String,
        val isGroup: Boolean,
        val title: String,
        val forms: List<CommunitySwfItem>,
        val primary: CommunitySwfItem,
    )

    data class CatalogSnapshot(
        val version: Int,
        val repo: String,
        val branch: String,
        val updatedAt: String,
        val categories: List<CategoryTab>,
        val items: List<CommunitySwfItem>,
        val counts: Map<String, Int>,
        val downloadedBytes: Long,
        val totalBytes: Long,
        val remoteStatus: String,
        val remoteError: String,
    )

    fun cacheDir(context: Context): File =
        File(context.filesDir, "swf_community_cache").apply { mkdirs() }

    private fun remoteCatalogFile(context: Context): File =
        File(cacheDir(context), "catalog.remote.json")

    fun sha256Hex(bytes: ByteArray): String {
        val md = MessageDigest.getInstance("SHA-256")
        return md.digest(bytes).joinToString("") { "%02x".format(it) }
    }

    private fun readBaseCatalogJson(context: Context): JSONObject {
        val assetRaw = try {
            context.assets.open("community_swf/catalog.json").bufferedReader().use { it.readText() }
        } catch (_: Throwable) {
            "{}"
        }
        val base = try {
            JSONObject(assetRaw)
        } catch (_: Throwable) {
            JSONObject()
        }
        val rf = remoteCatalogFile(context)
        if (rf.isFile) {
            try {
                val rem = JSONObject(rf.readText())
                val remItems = rem.optJSONArray("items")
                val baseItems = base.optJSONArray("items")
                if (remItems != null && remItems.length() > 0 &&
                    rem.optInt("version", 1) >= base.optInt("version", 1) &&
                    remItems.length() >= (baseItems?.length() ?: 0)
                ) {
                    return rem
                }
            } catch (_: Throwable) {
            }
        }
        return base
    }

    fun fetchRemoteBytes(
        relPath: String,
        repo: String,
        branch: String,
        timeoutMs: Int = 25_000,
    ): Pair<ByteArray, String> {
        var lastErr: Throwable? = null
        val cleanRel = relPath.trimStart('/')
        for ((srcId, tmpl) in RAW_BASES) {
            val url = tmpl
                .replace("{repo}", repo)
                .replace("{branch}", branch)
                .replace("{rel}", cleanRel)
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 15_000
                readTimeout = timeoutMs
                instanceFollowRedirects = true
                setRequestProperty("User-Agent", "Mozilla/5.0 SeerSkinStudio-Android")
                setRequestProperty("Connection", "close")
            }
            try {
                val code = conn.responseCode
                if (code == HttpURLConnection.HTTP_OK) {
                    val out = ByteArrayOutputStream()
                    val buf = ByteArray(32 * 1024)
                    conn.inputStream.use { ins ->
                        while (true) {
                            val n = ins.read(buf)
                            if (n <= 0) break
                            out.write(buf, 0, n)
                        }
                    }
                    return out.toByteArray() to srcId
                } else {
                    lastErr = IllegalStateException("$srcId HTTP $code")
                }
            } catch (t: Throwable) {
                lastErr = t
            } finally {
                conn.disconnect()
            }
        }
        throw IllegalStateException("云端拉取 $relPath 失败：${lastErr?.message ?: "网络不可达"}")
    }

    fun parseCatalogObject(
        catObj: JSONObject,
        cDir: File?,
        compiledBundles: List<SwfBundleCompiler.CompiledBundleItem>,
        remoteStatus: String = "offline",
        remoteError: String = "",
    ): CatalogSnapshot {
        val repo = catObj.optString("repo", DEFAULT_REPO).ifEmpty { DEFAULT_REPO }
        val branch = catObj.optString("branch", DEFAULT_BRANCH).ifEmpty { DEFAULT_BRANCH }

        val byCommId = HashMap<String, String>()
        val byTitle = HashMap<String, String>()
        val byStem = HashMap<String, String>()
        for (cb in compiledBundles) {
            if (cb.sourceCommunityId.isNotEmpty() && cb.sourceCommunityId !in byCommId) {
                byCommId[cb.sourceCommunityId] = cb.bundleFilename
            }
            if (cb.name.isNotEmpty() && cb.name !in byTitle) {
                byTitle[cb.name] = cb.bundleFilename
            }
            val swfStem = cb.sourceSwf.substringBeforeLast('.')
            if (swfStem.isNotEmpty() && swfStem !in byStem) {
                byStem[swfStem] = cb.bundleFilename
            }
        }

        val catArr = catObj.optJSONArray("categories") ?: JSONArray()
        val categories = ArrayList<CategoryTab>(catArr.length())
        for (i in 0 until catArr.length()) {
            val o = catArr.optJSONObject(i) ?: continue
            categories.add(CategoryTab(o.optString("id"), o.optString("label")))
        }

        val rawItems = catObj.optJSONArray("items") ?: JSONArray()
        val items = ArrayList<CommunitySwfItem>(rawItems.length())
        val counts = LinkedHashMap<String, Int>()
        counts["all"] = 0
        counts["downloaded"] = 0
        var totalBytes = 0L
        var dlBytes = 0L

        for (i in 0 until rawItems.length()) {
            val o = rawItems.optJSONObject(i) ?: continue
            val sid = o.optString("id").trim()
            if (sid.isEmpty()) continue
            val fn = File(o.optString("filename", "$sid.swf")).name
            val sz = o.optLong("size_bytes", 0L)
            val catId = o.optString("category", "other")
            val tagsArr = o.optJSONArray("tags") ?: JSONArray()
            val tags = ArrayList<String>(tagsArr.length())
            for (j in 0 until tagsArr.length()) {
                val t = tagsArr.optString(j)
                if (t.isNotEmpty()) tags.add(t)
            }

            val localFile = if (cDir != null) File(cDir, fn) else null
            val isDl = localFile != null && localFile.isFile && (sz <= 0L || localFile.length() == sz)
            val title = o.optString("title", sid)
            val compiledBn = byCommId[sid] ?: byTitle[title] ?: byStem[sid] ?: ""

            val seqArr = o.optJSONArray("sequences")
            val seqLen = seqArr?.length() ?: 0
            var seqHasTransform = false
            if (seqArr != null) {
                for (si in 0 until seqArr.length()) {
                    val sn = seqArr.optJSONObject(si)?.optString("name", "")?.lowercase() ?: ""
                    if (sn.startsWith("transform")) {
                        seqHasTransform = true
                        break
                    }
                }
            }
            val totalFr = o.optInt("total_frames", o.optInt("frame_count", 0))
            val actCnt = if (seqLen > 0) seqLen else o.optInt("action_count", 0)
            val fltCnt = o.optInt("filter_hits", o.optInt("filter_count", 0))
            val hasTf = o.optBoolean("has_transform", seqHasTransform || ("含变形" in tags))

            items.add(
                CommunitySwfItem(
                    id = sid,
                    title = title,
                    filename = fn,
                    category = catId,
                    categoryLabel = o.optString("category_label", catId),
                    tags = tags,
                    targetPid = o.optString("target_pid", ""),
                    targetName = o.optString("target_name", ""),
                    author = o.optString("author", ""),
                    summary = o.optString("summary", ""),
                    sizeBytes = sz,
                    sha256 = o.optString("sha256", ""),
                    fps = o.optDouble("fps", 24.0),
                    frameCount = totalFr,
                    actionCount = actCnt,
                    shapeCount = o.optInt("shape_count", 0),
                    morphCount = o.optInt("morph_count", 0),
                    bitmapCount = o.optInt("bitmap_count", 0),
                    filterCount = fltCnt,
                    isBitmapHeavy = o.optBoolean("is_bitmap_heavy", false),
                    recommendedZoom = o.optDouble("recommended_zoom", 1.5),
                    hasTransform = hasTf,
                    groupId = o.optString("group_id", ""),
                    groupTitle = o.optString("group_title", ""),
                    formLabel = o.optString("form_label", ""),
                    formOrder = o.optInt("form_order", 0),
                    downloaded = isDl,
                    localSwfPath = if (isDl) localFile!!.absolutePath else "",
                    compiledBundle = compiledBn,
                )
            )

            counts["all"] = (counts["all"] ?: 0) + 1
            counts[catId] = (counts[catId] ?: 0) + 1
            totalBytes += sz
            if (isDl) {
                counts["downloaded"] = (counts["downloaded"] ?: 0) + 1
                dlBytes += sz
            }
        }

        return CatalogSnapshot(
            version = catObj.optInt("version", 1),
            repo = repo,
            branch = branch,
            updatedAt = catObj.optString("updated_at", ""),
            categories = categories,
            items = items,
            counts = counts,
            downloadedBytes = dlBytes,
            totalBytes = totalBytes,
            remoteStatus = remoteStatus,
            remoteError = remoteError,
        )
    }

    fun loadCatalog(
        context: Context,
        refreshRemote: Boolean = false,
        log: (String) -> Unit = {},
    ): CatalogSnapshot {
        var catObj = readBaseCatalogJson(context)
        var repo = catObj.optString("repo", DEFAULT_REPO).ifEmpty { DEFAULT_REPO }
        var branch = catObj.optString("branch", DEFAULT_BRANCH).ifEmpty { DEFAULT_BRANCH }
        var remoteStatus = "offline"
        var remoteError = ""

        if (refreshRemote) {
            try {
                val (raw, srcId) = fetchRemoteBytes("catalog.json", repo, branch, timeoutMs = 15_000)
                val rem = JSONObject(String(raw, Charsets.UTF_8))
                val arr = rem.optJSONArray("items")
                if (arr != null && arr.length() > 0) {
                    remoteCatalogFile(context).writeText(rem.toString(2))
                    catObj = rem
                    repo = rem.optString("repo", repo).ifEmpty { repo }
                    branch = rem.optString("branch", branch).ifEmpty { branch }
                    remoteStatus = "updated:$srcId"
                    log("[玩家自制SWF] 已从 $srcId 同步最新云端目录（${arr.length()} 款）")
                }
            } catch (e: Throwable) {
                remoteStatus = "error"
                remoteError = e.message ?: e.javaClass.simpleName
                log("[玩家自制SWF] 云端目录刷新失败，继续使用本地收录基线：$remoteError")
            }
        }

        val compiled = SwfBundleCompiler.listCompiledBundles(context)
        return parseCatalogObject(catObj, cacheDir(context), compiled, remoteStatus, remoteError)
    }

    fun buildDisplayCards(
        items: List<CommunitySwfItem>,
        category: String = "all",
        query: String = "",
    ): List<CommunityDisplayCard> {
        val q = query.trim().lowercase()
        val rawCards = ArrayList<CommunityDisplayCard>()
        val groupMap = LinkedHashMap<String, MutableList<CommunitySwfItem>>()

        for (it in items) {
            if (it.groupId.isNotEmpty()) {
                val list = groupMap[it.groupId]
                if (list == null) {
                    val newList = ArrayList<CommunitySwfItem>().apply { add(it) }
                    groupMap[it.groupId] = newList
                    rawCards.add(
                        CommunityDisplayCard(
                            key = "group:${it.groupId}",
                            isGroup = true,
                            title = it.groupTitle.ifEmpty { it.title },
                            forms = newList,
                            primary = it,
                        )
                    )
                } else {
                    list.add(it)
                }
            } else {
                rawCards.add(
                    CommunityDisplayCard(
                        key = it.id,
                        isGroup = false,
                        title = it.title,
                        forms = listOf(it),
                        primary = it,
                    )
                )
            }
        }

        val out = ArrayList<CommunityDisplayCard>()
        for (c in rawCards) {
            val formsSorted = c.forms.sortedBy { it.formOrder }
            val normCard = c.copy(forms = formsSorted, primary = formsSorted.first())
            val matchCat = when (category) {
                "all" -> true
                "downloaded" -> normCard.forms.any { it.downloaded }
                else -> normCard.forms.any { it.category == category }
            }
            if (!matchCat) continue
            if (q.isNotEmpty()) {
                val hay = buildString {
                    append(normCard.title).append(' ')
                    for (f in normCard.forms) {
                        append(f.id).append(' ').append(f.title).append(' ')
                        append(f.targetPid).append(' ').append(f.targetName).append(' ')
                        append(f.author).append(' ').append(f.summary).append(' ')
                        append(f.formLabel).append(' ')
                        append(f.tags.joinToString(" ")).append(' ')
                    }
                }.lowercase()
                if (q !in hay) continue
            }
            out.add(normCard)
        }
        return out
    }

    fun downloadItemSwf(
        context: Context,
        itemId: String,
        force: Boolean = false,
        log: (String) -> Unit = {},
    ): Pair<CommunitySwfItem, String> {
        val snap = loadCatalog(context, refreshRemote = false)
        val item = snap.items.firstOrNull { it.id == itemId }
            ?: throw IllegalArgumentException("云端目录中未找到玩家自制皮肤：$itemId")
        val cDir = cacheDir(context)
        val dstFile = File(cDir, item.filename)

        if (!force && dstFile.isFile && (item.sizeBytes <= 0L || dstFile.length() == item.sizeBytes)) {
            val b = dstFile.readBytes()
            if (item.sha256.isEmpty() || sha256Hex(b).equals(item.sha256, ignoreCase = true)) {
                return item.copy(downloaded = true, localSwfPath = dstFile.absolutePath) to "local_cache"
            }
        }

        val (raw, srcId) = fetchRemoteBytes("files/${item.filename}", snap.repo, snap.branch, timeoutMs = 45_000)
        if (raw.size < 12) throw IllegalStateException("下载文件损坏：${item.filename}")
        val sig = String(raw, 0, 3, Charsets.US_ASCII)
        if (sig !in setOf("FWS", "CWS", "ZWS")) {
            throw IllegalStateException("下载内容非有效 SWF 文件头：$sig")
        }
        if (item.sha256.isNotEmpty() && !sha256Hex(raw).equals(item.sha256, ignoreCase = true)) {
            throw IllegalStateException("SHA-256 校验失败：${item.filename}")
        }
        val tmp = File(cDir, "${item.filename}.tmp")
        tmp.writeBytes(raw)
        if (!tmp.renameTo(dstFile)) {
            dstFile.writeBytes(raw)
            tmp.delete()
        }
        log("[玩家自制SWF] 已从 $srcId 缓存「${item.title}」(${raw.size / 1024} KB)")
        return item.copy(downloaded = true, localSwfPath = dstFile.absolutePath) to srcId
    }

    fun deleteItemCache(context: Context, itemId: String): Boolean {
        val snap = loadCatalog(context, refreshRemote = false)
        val item = snap.items.firstOrNull { it.id == itemId } ?: return false
        val f = File(cacheDir(context), item.filename)
        return f.isFile && f.delete()
    }
}
