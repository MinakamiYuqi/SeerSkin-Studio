package com.minakami.seerskin.core

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Cloud on-demand SeerPlan (赛尔计划) 99 HD ultimate MP4 theater repository for Android.
 * Only lightweight catalog.json + 99 JPEG previews (~1 MB) live inside APK assets;
 * individual 2–6 MB MP4 clips are downloaded on demand from MinakamiYuqi/SeerSkin-Assets
 * via China-direct mirrors with SHA-256 verification.
 */
object SeerPlanRepository {

    const val DEFAULT_REPO = "MinakamiYuqi/SeerSkin-Assets"
    const val DEFAULT_BRANCH = "main"

    private val RAW_BASES: List<Pair<String, String>> = listOf(
        "gh-proxy" to "https://gh-proxy.com/https://raw.githubusercontent.com/{repo}/{branch}/seerplan_videos/{rel}",
        "gcore CDN" to "https://gcore.jsdelivr.net/gh/{repo}@{branch}/seerplan_videos/{rel}",
        "testingcf CDN" to "https://testingcf.jsdelivr.net/gh/{repo}@{branch}/seerplan_videos/{rel}",
        "ghfast" to "https://ghfast.top/https://raw.githubusercontent.com/{repo}/{branch}/seerplan_videos/{rel}",
        "GitHub Raw" to "https://raw.githubusercontent.com/{repo}/{branch}/seerplan_videos/{rel}",
    )

    @Volatile
    private var lastFastSourceId: String? = null

    data class SeerPlanItem(
        val id: String,
        val title: String,
        val filename: String,
        val previewAssetPath: String,
        val targetPid: String,
        val targetName: String,
        val sizeBytes: Long,
        val sha256: String,
        val duration: Double,
        val width: Int,
        val height: Int,
        val hasAudio: Boolean,
        val sourceNote: String,
        val downloaded: Boolean,
        val localFilePath: String,
    )

    data class DownloadProgress(
        val itemId: String,
        val title: String,
        val nodeLabel: String,
        val downloadedBytes: Long,
        val totalBytes: Long,
        val speedBytesPerSec: Long,
    )

    fun cacheDir(context: Context): File =
        File(context.filesDir, "seerplan_video_cache").apply { mkdirs() }

    private fun readCatalogJson(context: Context): JSONObject {
        val raw = try {
            context.assets.open("seerplan_videos/catalog.json").bufferedReader().use { it.readText() }
        } catch (_: Throwable) {
            "{}"
        }
        return try {
            JSONObject(raw)
        } catch (_: Throwable) {
            JSONObject()
        }
    }

    fun loadCatalog(context: Context): Pair<String, List<SeerPlanItem>> {
        val obj = readCatalogJson(context)
        val repo = obj.optString("repo", DEFAULT_REPO).ifBlank { DEFAULT_REPO }
        val cdir = cacheDir(context)
        val arr = obj.optJSONArray("items") ?: return repo to emptyList()
        val out = ArrayList<SeerPlanItem>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val id = o.optString("id", "").trim()
            val fn = o.optString("filename", "").trim()
            if (id.isEmpty() || fn.isEmpty()) continue
            val prev = o.optString("preview", "").trim()
            val localFile = File(cdir, fn)
            val isDl = localFile.isFile && localFile.length() > 1024L
            out.add(
                SeerPlanItem(
                    id = id,
                    title = o.optString("title", fn),
                    filename = fn,
                    previewAssetPath = if (prev.isNotEmpty()) "seerplan_videos/previews/$prev" else "",
                    targetPid = o.optString("target_pid", "").trim(),
                    targetName = o.optString("target_name", "").trim(),
                    sizeBytes = o.optLong("size_bytes", 0L),
                    sha256 = o.optString("sha256", "").trim().lowercase(),
                    duration = o.optDouble("duration", 0.0),
                    width = o.optInt("width", 1792),
                    height = o.optInt("height", 828),
                    hasAudio = o.optBoolean("has_audio", false),
                    sourceNote = o.optString("source_note", "").trim(),
                    downloaded = isDl,
                    localFilePath = if (isDl) localFile.absolutePath else "",
                )
            )
        }
        return repo to out
    }

    fun deleteCachedVideo(context: Context, item: SeerPlanItem): Boolean {
        val f = File(cacheDir(context), item.filename)
        return if (f.isFile) f.delete() else false
    }

    fun downloadVideo(
        context: Context,
        item: SeerPlanItem,
        cancelFlag: AtomicBoolean,
        onProgress: (DownloadProgress) -> Unit,
    ): Pair<File, String> {
        val obj = readCatalogJson(context)
        val repo = obj.optString("repo", DEFAULT_REPO).ifBlank { DEFAULT_REPO }
        val branch = obj.optString("branch", DEFAULT_BRANCH).ifBlank { DEFAULT_BRANCH }
        val dst = File(cacheDir(context), item.filename)
        if (dst.isFile && dst.length() > 1024L) {
            if (item.sha256.isEmpty() || CommunitySwfRepository.sha256Hex(dst.readBytes()) == item.sha256) {
                return dst to "本地已缓存"
            }
        }

        val part = File(dst.parentFile, "${dst.name}.part")
        val pref = lastFastSourceId
        val ordered = if (pref != null) RAW_BASES.sortedBy { if (it.first == pref) 0 else 1 } else RAW_BASES
        var lastErr: Throwable? = null

        for ((srcLabel, tmpl) in ordered) {
            if (cancelFlag.get()) throw IllegalStateException("已取消下载")
            val url = tmpl
                .replace("{repo}", repo)
                .replace("{branch}", branch)
                .replace("{rel}", "files/${item.filename}")
            onProgress(DownloadProgress(item.id, item.title, srcLabel, 0L, item.sizeBytes, 0L))
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 7_000
                readTimeout = 20_000
                instanceFollowRedirects = true
                setRequestProperty("User-Agent", "SeerSkinStudio-Android/1.6.2")
                setRequestProperty("Connection", "close")
            }
            try {
                val code = conn.responseCode
                if (code !in 200..299) throw IllegalStateException("HTTP $code")
                val total = conn.contentLengthLong.let { if (it > 0L) it else item.sizeBytes }
                val md = MessageDigest.getInstance("SHA-256")
                val buf = ByteArray(64 * 1024)
                var dl = 0L
                val t0 = System.nanoTime()
                var lastEmit = 0L

                FileOutputStream(part).use { fos ->
                    conn.inputStream.use { ins ->
                        while (true) {
                            if (cancelFlag.get()) throw IllegalStateException("已取消下载")
                            val n = ins.read(buf)
                            if (n <= 0) break
                            if (dl == 0L) {
                                val isFtyp = n >= 8 &&
                                    buf[4] == 'f'.code.toByte() &&
                                    buf[5] == 't'.code.toByte() &&
                                    buf[6] == 'y'.code.toByte() &&
                                    buf[7] == 'p'.code.toByte()
                                if (!isFtyp) throw IllegalStateException("节点返回非有效 MP4 文件")
                            }
                            fos.write(buf, 0, n)
                            md.update(buf, 0, n)
                            dl += n
                            val now = System.nanoTime()
                            if (now - lastEmit >= 200_000_000L) {
                                lastEmit = now
                                val sec = ((now - t0) / 1_000_000_000.0).coerceAtLeast(0.05)
                                onProgress(DownloadProgress(item.id, item.title, srcLabel, dl, total, (dl / sec).toLong()))
                            }
                        }
                    }
                }
                if (dl < 4096L) throw IllegalStateException("文件不完整 ($dl B)")
                if (item.sha256.isNotEmpty()) {
                    val got = md.digest().joinToString("") { "%02x".format(it) }
                    if (got != item.sha256) throw IllegalStateException("SHA-256 校验不一致")
                }
                if (dst.exists()) dst.delete()
                if (!part.renameTo(dst)) {
                    part.copyTo(dst, overwrite = true)
                    part.delete()
                }
                lastFastSourceId = srcLabel
                return dst to srcLabel
            } catch (t: Throwable) {
                part.delete()
                if (cancelFlag.get()) throw IllegalStateException("已取消下载")
                lastErr = t
            } finally {
                conn.disconnect()
            }
        }
        throw IllegalStateException("云端拉取 ${item.title} 失败：${lastErr?.message ?: "网络异常"}")
    }
}
