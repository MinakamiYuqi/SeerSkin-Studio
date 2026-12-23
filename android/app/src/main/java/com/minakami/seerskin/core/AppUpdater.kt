package com.minakami.seerskin.core

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Non-intrusive online update checker & China-direct high-speed APK downloader for SeerSkin Studio Android.
 * Prioritizes China-direct mirrors (gh-proxy.com / gcore.jsdelivr.net / testingcf.jsdelivr.net / ghfast.top)
 * with GitHub Releases API fallback and SHA-256 verification.
 */
object AppUpdater {

    const val DEFAULT_REPO = "MinakamiYuqi/SeerSkin-Studio"
    const val DEFAULT_BRANCH = "main"

    private val VERSION_JSON_MIRRORS: List<Triple<String, String, String>> = listOf(
        Triple("gh_proxy", "国内直连 (gh-proxy)", "https://gh-proxy.com/https://raw.githubusercontent.com/{repo}/{branch}/version.json"),
        Triple("gcore_jsdelivr", "国内直连 (gcore CDN)", "https://gcore.jsdelivr.net/gh/{repo}@{branch}/version.json"),
        Triple("testingcf_jsdelivr", "国内直连 (testingcf CDN)", "https://testingcf.jsdelivr.net/gh/{repo}@{branch}/version.json"),
        Triple("ghfast", "国内直连 (ghfast)", "https://ghfast.top/https://raw.githubusercontent.com/{repo}/{branch}/version.json"),
        Triple("github_raw", "GitHub Raw", "https://raw.githubusercontent.com/{repo}/{branch}/version.json"),
    )

    private val APK_DOWNLOAD_MIRRORS: List<Triple<String, String, String>> = listOf(
        Triple("gh_proxy", "国内高速直连 (gh-proxy)", "https://gh-proxy.com/{gh_url}"),
        Triple("ghfast", "国内高速直连 (ghfast)", "https://ghfast.top/{gh_url}"),
        Triple("ghproxy_net", "国内直连备用 (ghproxy.net)", "https://ghproxy.net/{gh_url}"),
        Triple("github_direct", "GitHub 官方直连", "{gh_url}"),
    )

    data class DownloadMirror(
        val id: String,
        val label: String,
        val url: String,
    )

    data class UpdateCheckResult(
        val ok: Boolean,
        val currentVersion: String,
        val latestVersion: String,
        val hasUpdate: Boolean,
        val tag: String,
        val releasedAt: String,
        val highlights: List<String>,
        val apkName: String,
        val apkSize: Long,
        val apkSha256: String,
        val releaseUrl: String,
        val downloadMirrors: List<DownloadMirror>,
        val sourceNode: String,
        val sourceLabel: String,
        val checkedAt: String,
        val error: String = "",
    )

    data class DownloadProgress(
        val state: String, // idle | downloading | done | cancelled | error
        val version: String = "",
        val nodeLabel: String = "",
        val downloadedBytes: Long = 0L,
        val totalBytes: Long = 0L,
        val speedBytesPerSec: Long = 0L,
        val savedPath: String = "",
        val sha256Verified: Boolean = false,
        val error: String = "",
    )

    fun parseSemver(ver: String): Triple<Int, Int, Int> {
        val clean = ver.trim().removePrefix("v").removePrefix("V")
        val nums = Regex("\\d+").findAll(clean).map { it.value.toIntOrNull() ?: 0 }.take(3).toList()
        return Triple(
            nums.getOrElse(0) { 0 },
            nums.getOrElse(1) { 0 },
            nums.getOrElse(2) { 0 },
        )
    }

    fun isNewerVersion(remoteVer: String, localVer: String): Boolean {
        val r = parseSemver(remoteVer)
        val l = parseSemver(localVer)
        if (r.first != l.first) return r.first > l.first
        if (r.second != l.second) return r.second > l.second
        return r.third > l.third
    }

    fun buildApkMirrors(
        tag: String,
        apkName: String,
        repo: String = DEFAULT_REPO,
    ): List<DownloadMirror> {
        val cleanTag = tag.trim().let {
            if (it.isNotEmpty() && !it.startsWith("v", ignoreCase = true)) "v$it" else it
        }
        if (cleanTag.isEmpty() || apkName.isBlank()) return emptyList()
        val ghUrl = "https://github.com/$repo/releases/download/$cleanTag/$apkName"
        return APK_DOWNLOAD_MIRRORS.map { (id, label, tmpl) ->
            DownloadMirror(id = id, label = label, url = tmpl.replace("{gh_url}", ghUrl))
        }
    }

    private fun httpGetBytes(urlStr: String, timeoutMs: Int = 7_000): ByteArray {
        val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 5_500
            readTimeout = timeoutMs
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "SeerSkinStudio-Android")
            setRequestProperty("Accept", "application/json, */*")
            setRequestProperty("Cache-Control", "no-cache")
            setRequestProperty("Connection", "close")
        }
        try {
            val code = conn.responseCode
            if (code !in 200..299) throw IllegalStateException("HTTP $code")
            val out = ByteArrayOutputStream()
            val buf = ByteArray(16 * 1024)
            conn.inputStream.use { ins ->
                while (true) {
                    val n = ins.read(buf)
                    if (n <= 0) break
                    out.write(buf, 0, n)
                }
            }
            return out.toByteArray()
        } finally {
            conn.disconnect()
        }
    }

    private fun nowTimeStr(): String =
        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())

    internal fun parseVersionJsonPayload(
        obj: JSONObject,
        currentVersion: String,
        sourceNode: String,
        sourceLabel: String,
        repo: String = DEFAULT_REPO,
    ): UpdateCheckResult {
        val latest = (obj.optString("android_version", "").ifBlank {
            obj.optString("version", "")
        }).trim().removePrefix("v").removePrefix("V")
        val tag = obj.optString("tag", "").trim().ifBlank {
            if (latest.isNotEmpty()) "v$latest" else ""
        }
        val apkName = obj.optString("android_apk_name", "").trim().ifBlank {
            if (latest.isNotEmpty()) "SeerSkinStudio-Android-v$latest.apk" else "SeerSkinStudio-Android.apk"
        }
        val apkSize = obj.optLong("android_apk_size", 0L)
        val apkSha = obj.optString("android_apk_sha256", "").trim().lowercase(Locale.ROOT)
        val releasedAt = obj.optString("released_at", "").trim()
        val releaseUrl = obj.optString("release_url", "").trim().ifBlank {
            "https://github.com/$repo/releases/tag/$tag"
        }
        val hlArr = obj.optJSONArray("android_highlights") ?: obj.optJSONArray("highlights")
        val highlights = ArrayList<String>()
        if (hlArr != null) {
            for (i in 0 until hlArr.length()) {
                val s = hlArr.optString(i, "").trim()
                if (s.isNotEmpty()) highlights.add(s)
            }
        }
        val hasUpd = latest.isNotEmpty() && isNewerVersion(latest, currentVersion)
        return UpdateCheckResult(
            ok = true,
            currentVersion = currentVersion,
            latestVersion = latest.ifBlank { currentVersion },
            hasUpdate = hasUpd,
            tag = tag,
            releasedAt = releasedAt,
            highlights = highlights,
            apkName = apkName,
            apkSize = apkSize,
            apkSha256 = apkSha,
            releaseUrl = releaseUrl,
            downloadMirrors = buildApkMirrors(tag, apkName, repo),
            sourceNode = sourceNode,
            sourceLabel = sourceLabel,
            checkedAt = nowTimeStr(),
        )
    }

    private fun checkViaGitHubReleasesApi(
        currentVersion: String,
        repo: String = DEFAULT_REPO,
    ): UpdateCheckResult {
        val raw = httpGetBytes("https://api.github.com/repos/$repo/releases/latest", timeoutMs = 9_000)
        val obj = JSONObject(String(raw, Charsets.UTF_8))
        val tag = obj.optString("tag_name", "").trim()
        val assets = obj.optJSONArray("assets")
        var apkName = ""
        var apkSize = 0L
        var apkSha = ""
        var apkVerFromName = ""
        if (assets != null) {
            for (i in 0 until assets.length()) {
                val a = assets.optJSONObject(i) ?: continue
                val nm = a.optString("name", "")
                if (nm.endsWith(".apk", ignoreCase = true)) {
                    apkName = nm
                    apkSize = a.optLong("size", 0L)
                    val digest = a.optString("digest", "")
                    if (digest.startsWith("sha256:")) {
                        apkSha = digest.substringAfter("sha256:").lowercase(Locale.ROOT)
                    }
                    val m = Regex("v(\\d+\\.\\d+\\.\\d+)").find(nm)
                    if (m != null) apkVerFromName = m.groupValues[1]
                    break
                }
            }
        }
        val ver = apkVerFromName.ifBlank { tag.removePrefix("v").removePrefix("V") }
        val bodyLines = obj.optString("body", "")
            .lineSequence()
            .map { it.trim() }
            .filter { it.startsWith("-") || it.startsWith("*") || it.startsWith("•") }
            .map { it.trimStart('-', '*', '•', ' ') }
            .filter { it.isNotEmpty() }
            .take(5)
            .toList()
        val synthetic = JSONObject().apply {
            put("android_version", ver)
            put("tag", tag)
            put("released_at", obj.optString("published_at", "").take(10))
            put("android_apk_name", apkName.ifBlank { "SeerSkinStudio-Android-v$ver.apk" })
            put("android_apk_size", apkSize)
            put("android_apk_sha256", apkSha)
            put("release_url", obj.optString("html_url", "https://github.com/$repo/releases/tag/$tag"))
            put("android_highlights", bodyLines)
        }
        return parseVersionJsonPayload(
            obj = synthetic,
            currentVersion = currentVersion,
            sourceNode = "github_api",
            sourceLabel = "GitHub Release API",
            repo = repo,
        )
    }

    fun checkForUpdate(
        currentVersion: String,
        repo: String = DEFAULT_REPO,
        branch: String = DEFAULT_BRANCH,
    ): UpdateCheckResult {
        var lastErr: Throwable? = null
        for ((nid, label, tmpl) in VERSION_JSON_MIRRORS) {
            val url = tmpl.replace("{repo}", repo).replace("{branch}", branch)
            try {
                val bytes = httpGetBytes(url, timeoutMs = 6_500)
                val obj = JSONObject(String(bytes, Charsets.UTF_8))
                if (obj.has("android_version") || obj.has("pc_version") || obj.has("version")) {
                    return parseVersionJsonPayload(obj, currentVersion, nid, label, repo)
                }
            } catch (t: Throwable) {
                lastErr = t
            }
        }
        return try {
            checkViaGitHubReleasesApi(currentVersion, repo)
        } catch (t: Throwable) {
            UpdateCheckResult(
                ok = false,
                currentVersion = currentVersion,
                latestVersion = currentVersion,
                hasUpdate = false,
                tag = "",
                releasedAt = "",
                highlights = emptyList(),
                apkName = "",
                apkSize = 0L,
                apkSha256 = "",
                releaseUrl = "https://github.com/$repo/releases",
                downloadMirrors = emptyList(),
                sourceNode = "",
                sourceLabel = "",
                checkedAt = nowTimeStr(),
                error = "检查更新失败：${lastErr?.message ?: t.message ?: "网络不可达"}",
            )
        }
    }

    fun updatesDir(context: Context): File =
        File(context.cacheDir, "updates").apply { mkdirs() }

    fun downloadApk(
        context: Context,
        info: UpdateCheckResult,
        cancelFlag: AtomicBoolean,
        onProgress: (DownloadProgress) -> Unit,
    ): Pair<File, Boolean> {
        val mirrors = info.downloadMirrors
        require(mirrors.isNotEmpty()) { "缺少可用的 APK 下载地址，请先检查更新" }
        val safeVer = info.latestVersion.replace(Regex("[^A-Za-z0-9._-]"), "_").ifBlank { "latest" }
        val dstFile = File(updatesDir(context), "SeerSkinStudio-Android-v$safeVer.apk")
        val partFile = File(dstFile.parentFile, "${dstFile.name}.part")
        var lastErr: Throwable? = null

        for (m in mirrors) {
            if (cancelFlag.get()) throw IllegalStateException("已取消下载")
            onProgress(
                DownloadProgress(
                    state = "downloading",
                    version = info.latestVersion,
                    nodeLabel = m.label,
                    downloadedBytes = 0L,
                    totalBytes = info.apkSize,
                )
            )
            val conn = (URL(m.url).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 8_000
                readTimeout = 25_000
                instanceFollowRedirects = true
                setRequestProperty("User-Agent", "SeerSkinStudio-Android")
                setRequestProperty("Connection", "close")
            }
            try {
                val code = conn.responseCode
                if (code !in 200..299) throw IllegalStateException("HTTP $code")
                val total = conn.contentLengthLong.let { if (it > 0L) it else info.apkSize }
                val md = MessageDigest.getInstance("SHA-256")
                val buf = ByteArray(64 * 1024)
                var dl = 0L
                var headerOk = false
                val startNs = System.nanoTime()
                var lastEmitNs = 0L

                FileOutputStream(partFile).use { fos ->
                    conn.inputStream.use { ins ->
                        while (true) {
                            if (cancelFlag.get()) throw IllegalStateException("已取消下载")
                            val n = ins.read(buf)
                            if (n <= 0) break
                            if (dl == 0L) {
                                headerOk = n >= 4 && buf[0] == 0x50.toByte() && buf[1] == 0x4B.toByte()
                                if (!headerOk) {
                                    throw IllegalStateException("镜像返回内容不是有效 APK 文件")
                                }
                            }
                            fos.write(buf, 0, n)
                            md.update(buf, 0, n)
                            dl += n
                            val nowNs = System.nanoTime()
                            if (nowNs - lastEmitNs >= 250_000_000L) {
                                lastEmitNs = nowNs
                                val sec = ((nowNs - startNs) / 1_000_000_000.0).coerceAtLeast(0.05)
                                onProgress(
                                    DownloadProgress(
                                        state = "downloading",
                                        version = info.latestVersion,
                                        nodeLabel = m.label,
                                        downloadedBytes = dl,
                                        totalBytes = total,
                                        speedBytesPerSec = (dl / sec).toLong(),
                                    )
                                )
                            }
                        }
                    }
                }
                if (dl < 2 * 1024 * 1024L || !headerOk) {
                    throw IllegalStateException("APK 文件不完整 (${dl / 1024} KB)")
                }
                val gotSha = md.digest().joinToString("") { "%02x".format(it) }
                val shaOk = if (info.apkSha256.isNotEmpty()) {
                    if (gotSha != info.apkSha256) {
                        throw IllegalStateException("APK SHA-256 校验不一致，自动切换下一节点")
                    }
                    true
                } else {
                    false
                }
                if (dstFile.exists()) dstFile.delete()
                if (!partFile.renameTo(dstFile)) {
                    partFile.copyTo(dstFile, overwrite = true)
                    partFile.delete()
                }
                onProgress(
                    DownloadProgress(
                        state = "done",
                        version = info.latestVersion,
                        nodeLabel = m.label,
                        downloadedBytes = dl,
                        totalBytes = dl,
                        savedPath = dstFile.absolutePath,
                        sha256Verified = shaOk,
                    )
                )
                return dstFile to shaOk
            } catch (t: Throwable) {
                partFile.delete()
                if (cancelFlag.get()) throw IllegalStateException("已取消下载")
                lastErr = t
            } finally {
                conn.disconnect()
            }
        }
        throw IllegalStateException("所有国内与官方节点均下载失败：${lastErr?.message ?: "网络异常"}")
    }

    fun buildInstallIntent(context: Context, apkFile: File): Intent {
        val uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.fileprovider",
            apkFile,
        )
        return Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    }
}
