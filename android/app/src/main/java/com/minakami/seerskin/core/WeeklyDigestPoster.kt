package com.minakami.seerskin.core

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.text.TextPaint
import android.text.TextUtils
import androidx.core.content.FileProvider
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.ceil
import kotlin.math.min
import kotlin.random.Random

/**
 * 1080px Dark-Nebula Esports Magazine-Style "Weekly Update Digest" Long-Poster PNG Generator
 * (1080px 暗夜星云杂志风「周更图鉴日报」长图 PNG 生成器).
 *
 * Pure offline Android Canvas renderer with real pet avatar Bitmaps, version metadata,
 * optional RadarDiffResult delta stats, and joint creator watermark.
 */
class WeeklyDigestPoster(
    private val context: Context,
    private val skinEngine: AndroidSkinEngine,
) {
    companion object {
        const val POSTER_WIDTH = 1080

        /**
         * Share a generated poster PNG via Android system chooser (QQ / WeChat / Gallery).
         * Safely mirrors the PNG into FileProvider-authorized `cacheDir/shared_stickers/` when needed.
         */
        fun sharePoster(context: Context, file: File): Boolean {
            if (!file.isFile) return false
            val authority = "${context.packageName}.fileprovider"
            val uri = try {
                FileProvider.getUriForFile(context, authority, file)
            } catch (_: Throwable) {
                val mirrorDir = File(context.cacheDir, "shared_stickers").apply { mkdirs() }
                val mirror = File(mirrorDir, file.name)
                file.copyTo(mirror, overwrite = true)
                FileProvider.getUriForFile(context, authority, mirror)
            }
            val sendIntent = Intent(Intent.ACTION_SEND).apply {
                type = "image/png"
                putExtra(Intent.EXTRA_STREAM, uri)
                putExtra(Intent.EXTRA_SUBJECT, "赛尔号周更图鉴日报 · SeerSkin Studio")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            val chooser = Intent.createChooser(sendIntent, "分享周更图鉴日报长图")
            if (context !is Activity) {
                chooser.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(chooser)
            return true
        }
    }

    private data class PosterPetCard(
        val pid: String,
        val name: String,
        val badgeText: String,
        val badgeColor: Int,
        val bitmap: Bitmap?,
    )

    /**
     * Convenience overload that automatically pulls the latest live overview from [UpdateRadarEngine].
     */
    fun generatePoster(
        diff: UpdateRadarEngine.RadarDiffResult? = null,
        maxPets: Int = 12,
        onProgress: (String) -> Unit = {},
    ): File {
        onProgress("正在读取本地最新周更雷达快照...")
        val overview = UpdateRadarEngine(context, skinEngine).loadOverview()
        return generatePoster(overview = overview, diff = diff, maxPets = maxPets, onProgress = onProgress)
    }

    /**
     * Render a 1080px-wide magazine-style weekly digest poster and save it to
     * `filesDir/exports/weekly_digest_<ver>.png`.
     */
    fun generatePoster(
        overview: UpdateRadarEngine.LatestHighlight,
        diff: UpdateRadarEngine.RadarDiffResult? = null,
        maxPets: Int = 12,
        onProgress: (String) -> Unit = {},
    ): File {
        val cap = maxPets.coerceIn(3, 12)
        onProgress("正在汇总最新实装精灵与头像纹理...")

        // 1. Collect up to 12 featured pets (diff.newPets first, topped up with overview.newestPets)
        val rawPets = LinkedHashMap<String, Pair<String, Boolean>>() // pid -> (name, isFromDiff)
        if (diff != null) {
            for (np in diff.newPets) {
                if (rawPets.size >= cap) break
                rawPets[np.pid] = np.name to true
            }
        }
        for ((pid, name) in overview.newestPets) {
            if (rawPets.size >= cap) break
            if (!rawPets.containsKey(pid)) {
                rawPets[pid] = name to false
            }
        }

        val cards = ArrayList<PosterPetCard>(rawPets.size)
        var idx = 0
        for ((pid, pair) in rawPets) {
            idx++
            val (name, fromDiff) = pair
            onProgress("正在提取精灵头像 ($idx/${rawPets.size}) #$pid $name...")
            val bmp = runCatching {
                skinEngine.getAvatarBitmapByPid(pid)
                    ?: skinEngine.getHeadBitmap(pid)
                    ?: skinEngine.getPetThumbBitmap(pid)
            }.getOrNull()?.takeIf { !it.isRecycled }

            val pidNum = pid.toLongOrNull() ?: 0L
            val (badgeText, badgeColor) = when {
                fromDiff -> "NEW" to Color.parseColor("#14B8A6")
                pidNum >= 1_400_000L -> "SKIN" to Color.parseColor("#A78BFA")
                else -> "HOT" to Color.parseColor("#3B82F6")
            }
            cards.add(
                PosterPetCard(
                    pid = pid,
                    name = name.ifBlank { "精灵 #$pid" },
                    badgeText = badgeText,
                    badgeColor = badgeColor,
                    bitmap = bmp,
                )
            )
        }

        // 2. Dynamic height layout calculation
        val cols = 3
        val rows = if (cards.isEmpty()) 1 else ceil(cards.size / cols.toDouble()).toInt()
        val headerHeight = 365
        val statsSectionHeight = if (diff != null) {
            if (diff.categories.isNotEmpty()) 305 else 210
        } else {
            195
        }
        val sectionTitleHeight = 84
        val cardH = 358
        val cardGapY = 22
        val gridHeight = rows * cardH + (rows - 1).coerceAtLeast(0) * cardGapY
        val footerHeight = 165
        val totalHeight = headerHeight + statsSectionHeight + sectionTitleHeight + gridHeight + footerHeight + 44

        onProgress("正在合成 ${POSTER_WIDTH}×${totalHeight} 暗夜星云杂志长图...")
        val poster = Bitmap.createBitmap(POSTER_WIDTH, totalHeight, Bitmap.Config.ARGB_8888)
        try {
            val canvas = Canvas(poster)
            drawNebulaBackground(canvas, POSTER_WIDTH, totalHeight)

            var curY = drawHeader(canvas, overview, diff)
            curY = drawStatsSection(canvas, curY, overview, diff)
            curY = drawPetGridSection(canvas, curY, cards, diff != null && diff.newPets.isNotEmpty())
            drawFooter(canvas, totalHeight)

            val rawVer = diff?.newVer?.takeIf { it.isNotBlank() }
                ?: overview.petVersion.takeIf { it.isNotBlank() }
                ?: SimpleDateFormat("yyyyMMdd_HHmm", Locale.CHINA).format(Date())
            val safeVer = rawVer.replace(Regex("[^A-Za-z0-9_-]"), "").ifEmpty { "latest" }
            val outDir = File(context.filesDir, "exports").apply { mkdirs() }
            val outFile = File(outDir, "weekly_digest_${safeVer}.png")
            FileOutputStream(outFile).use { fos ->
                poster.compress(Bitmap.CompressFormat.PNG, 100, fos)
            }
            onProgress("日报长图已生成：${outFile.name}")
            return outFile
        } finally {
            if (!poster.isRecycled) poster.recycle()
        }
    }

    private fun drawNebulaBackground(canvas: Canvas, w: Int, h: Int) {
        val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                0f, 0f, w.toFloat() * 0.25f, h.toFloat(),
                intArrayOf(
                    Color.parseColor("#070B16"),
                    Color.parseColor("#0D1528"),
                    Color.parseColor("#101A33"),
                    Color.parseColor("#090F1E"),
                ),
                floatArrayOf(0f, 0.35f, 0.72f, 1f),
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawRect(0f, 0f, w.toFloat(), h.toFloat(), bgPaint)

        // Subtle nebula aurora glows
        val glow1 = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                w * 0.86f, 170f, 520f,
                intArrayOf(Color.parseColor("#443B82F6"), Color.parseColor("#14A78BFA"), Color.TRANSPARENT),
                floatArrayOf(0f, 0.55f, 1f),
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawCircle(w * 0.86f, 170f, 520f, glow1)

        val glow2 = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                w * 0.14f, h * 0.42f, 460f,
                intArrayOf(Color.parseColor("#3014B8A6"), Color.TRANSPARENT),
                floatArrayOf(0f, 1f),
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawCircle(w * 0.14f, h * 0.42f, 460f, glow2)

        val glow3 = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                w * 0.84f, h * 0.82f, 480f,
                intArrayOf(Color.parseColor("#2E8B5CF6"), Color.TRANSPARENT),
                floatArrayOf(0f, 1f),
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawCircle(w * 0.84f, h * 0.82f, 480f, glow3)

        // Subtle tactical grid lines
        val gridPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#1238BDF8")
            strokeWidth = 1f
        }
        var gx = 0f
        while (gx <= w) {
            canvas.drawLine(gx, 0f, gx, h.toFloat(), gridPaint)
            gx += 72f
        }
        var gy = 0f
        while (gy <= h) {
            canvas.drawLine(0f, gy, w.toFloat(), gy, gridPaint)
            gy += 72f
        }

        // Deterministic starfield speckles
        val rng = Random(20260417)
        val starPaint = Paint(Paint.ANTI_ALIAS_FLAG)
        repeat(95) {
            val sx = rng.nextFloat() * w
            val sy = rng.nextFloat() * h
            val sr = 1.0f + rng.nextFloat() * 2.2f
            val alpha = 45 + rng.nextInt(135)
            starPaint.color = Color.argb(alpha, 219, 234, 254)
            canvas.drawCircle(sx, sy, sr, starPaint)
        }
    }

    private fun drawHeader(
        canvas: Canvas,
        overview: UpdateRadarEngine.LatestHighlight,
        diff: UpdateRadarEngine.RadarDiffResult?,
    ): Float {
        // Top neon accent strip
        val topStripPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                0f, 0f, POSTER_WIDTH.toFloat(), 0f,
                intArrayOf(
                    Color.parseColor("#3B82F6"),
                    Color.parseColor("#14B8A6"),
                    Color.parseColor("#A78BFA"),
                ),
                null,
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawRect(0f, 0f, POSTER_WIDTH.toFloat(), 12f, topStripPaint)

        // Header glass panel
        val headerRect = RectF(44f, 42f, POSTER_WIDTH - 44f, 345f)
        val panelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                headerRect.left, headerRect.top, headerRect.right, headerRect.bottom,
                intArrayOf(Color.parseColor("#D9141F36"), Color.parseColor("#CC1B2746")),
                null,
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawRoundRect(headerRect, 28f, 28f, panelPaint)

        val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 2f
            shader = LinearGradient(
                headerRect.left, headerRect.top, headerRect.right, headerRect.bottom,
                intArrayOf(Color.parseColor("#883B82F6"), Color.parseColor("#6614B8A6"), Color.parseColor("#66A78BFA")),
                null,
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawRoundRect(headerRect, 28f, 28f, borderPaint)

        // Issue pill & date
        val today = SimpleDateFormat("yyyy.MM.dd", Locale.CHINA).format(Date())
        val pillRect = RectF(76f, 70f, 450f, 112f)
        val pillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#2A3B82F6")
        }
        canvas.drawRoundRect(pillRect, 21f, 21f, pillPaint)
        val pillBorder = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 1.5f
            color = Color.parseColor("#6638BDF8")
        }
        canvas.drawRoundRect(pillRect, 21f, 21f, pillBorder)

        val pillText = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#7DD3FC")
            textSize = 21f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
        }
        canvas.drawText("SEERSKIN WEEKLY · $today", 96f, 99f, pillText)

        // Right magazine issue tag
        val rightTag = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#94A3C4")
            textSize = 21f
            textAlign = Paint.Align.RIGHT
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val modeTag = if (diff != null) "DIFF SNAPSHOT" else "LIVE CATALOG"
        canvas.drawText(modeTag, POSTER_WIDTH - 76f, 99f, rightTag)

        // Main Title with subtle glow
        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 62f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            shader = LinearGradient(
                76f, 130f, 780f, 210f,
                intArrayOf(Color.WHITE, Color.parseColor("#DBEAFE"), Color.parseColor("#99F6E4")),
                null,
                Shader.TileMode.CLAMP,
            )
            setShadowLayer(18f, 0f, 4f, Color.parseColor("#5538BDF8"))
        }
        canvas.drawText("赛尔号周更图鉴日报", 74f, 194f, titlePaint)

        // Subtitle
        val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#94A3C4")
            textSize = 24f
        }
        val subtitle = if (diff != null) {
            "本地清单增量对比：${diff.pkg} (${shortVer(diff.oldVer)} → ${shortVer(diff.newVer)})"
        } else {
            "本地实机清单直读 · 最新实装精灵模型与图鉴情报速览"
        }
        canvas.drawText(subtitle, 76f, 238f, subPaint)

        // Version chips row (PetAnim / Default / Config)
        val verChips = listOf(
            "PetAnim" to shortVer(overview.petVersion),
            "Default" to shortVer(overview.defVersion),
            "Config" to shortVer(overview.cfgVersion),
        )
        var chipX = 76f
        val chipY = 266f
        val chipH = 48f
        val chipBg = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#1E293B") }
        val chipStroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 1.5f
            color = Color.parseColor("#334155")
        }
        val chipKeyPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#38BDF8")
            textSize = 20f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val chipValPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#E2E8F0")
            textSize = 20f
            typeface = Typeface.MONOSPACE
        }
        for ((k, v) in verChips) {
            val kw = chipKeyPaint.measureText(k)
            val vw = chipValPaint.measureText(v)
            val cw = kw + vw + 44f
            if (chipX + cw > POSTER_WIDTH - 64f) break
            val r = RectF(chipX, chipY, chipX + cw, chipY + chipH)
            canvas.drawRoundRect(r, 12f, 12f, chipBg)
            canvas.drawRoundRect(r, 12f, 12f, chipStroke)
            canvas.drawText(k, chipX + 16f, chipY + 31f, chipKeyPaint)
            canvas.drawText(v, chipX + 26f + kw, chipY + 31f, chipValPaint)
            chipX += cw + 14f
        }

        return headerRect.bottom + 24f
    }

    private fun drawStatsSection(
        canvas: Canvas,
        startY: Float,
        overview: UpdateRadarEngine.LatestHighlight,
        diff: UpdateRadarEngine.RadarDiffResult?,
    ): Float {
        val left = 44f
        val right = POSTER_WIDTH - 44f
        val totalW = right - left

        if (diff != null) {
            val artCount = diff.categories.firstOrNull { it.id == "pet_art" }?.items?.size ?: 0
            val cards = listOf(
                Triple("+${diff.addedBundleCount}", "新增资源包", Color.parseColor("#3B82F6")),
                Triple("+${diff.newPets.size}", "新精灵模型", Color.parseColor("#14B8A6")),
                Triple("+${if (artCount > 0) artCount else diff.addedAssetCount}", if (artCount > 0) "新立绘/头像" else "新增资源项", Color.parseColor("#A78BFA")),
                Triple("${diff.changedBundleCount}", "内容变更包", Color.parseColor("#F59E0B")),
            )
            val gap = 18f
            val cardW = (totalW - gap * (cards.size - 1)) / cards.size
            val cardH = 152f
            for (i in cards.indices) {
                val cx = left + i * (cardW + gap)
                val rect = RectF(cx, startY, cx + cardW, startY + cardH)
                drawStatCard(canvas, rect, cards[i].first, cards[i].second, cards[i].third)
            }

            var nextY = startY + cardH + 22f
            if (diff.categories.isNotEmpty()) {
                // Highlight top 4 diff categories strip
                val stripRect = RectF(left, nextY, right, nextY + 92f)
                val sBg = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#B8141E33") }
                val sBrd = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                    style = Paint.Style.STROKE
                    strokeWidth = 1.5f
                    color = Color.parseColor("#263552")
                }
                canvas.drawRoundRect(stripRect, 18f, 18f, sBg)
                canvas.drawRoundRect(stripRect, 18f, 18f, sBrd)

                val lblPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                    color = Color.parseColor("#94A3C4")
                    textSize = 21f
                    typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                }
                canvas.drawText("本版增量分类", left + 22f, nextY + 34f, lblPaint)

                var tx = left + 22f
                val ty = nextY + 72f
                val tagPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                    color = Color.parseColor("#E2E8F0")
                    textSize = 22f
                }
                for (cat in diff.categories.take(4)) {
                    val clean = "${cat.label} +${cat.items.size}"
                    val tw = tagPaint.measureText(clean)
                    if (tx + tw > right - 20f) break
                    canvas.drawText(clean, tx, ty, tagPaint)
                    tx += tw + 26f
                }
                nextY += 116f
            }
            return nextY
        } else {
            val snapTotal = overview.snapshotsByPkg.values.sumOf { it.size }
            val cards = listOf(
                Triple("${overview.newestPets.size}", "精选最新实装", Color.parseColor("#14B8A6")),
                Triple("${overview.newestNamecardIds.size}", "最新名片图鉴", Color.parseColor("#A78BFA")),
                Triple("$snapTotal", "已归档快照数", Color.parseColor("#3B82F6")),
            )
            val gap = 20f
            val cardW = (totalW - gap * (cards.size - 1)) / cards.size
            val cardH = 152f
            for (i in cards.indices) {
                val cx = left + i * (cardW + gap)
                val rect = RectF(cx, startY, cx + cardW, startY + cardH)
                drawStatCard(canvas, rect, cards[i].first, cards[i].second, cards[i].third)
            }
            return startY + cardH + 28f
        }
    }

    private fun drawStatCard(
        canvas: Canvas,
        rect: RectF,
        valueText: String,
        labelText: String,
        accentColor: Int,
    ) {
        val bg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                rect.left, rect.top, rect.left, rect.bottom,
                intArrayOf(Color.parseColor("#CC162138"), Color.parseColor("#CC10182B")),
                null,
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawRoundRect(rect, 20f, 20f, bg)

        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 1.8f
            color = Color.argb(120, Color.red(accentColor), Color.green(accentColor), Color.blue(accentColor))
        }
        canvas.drawRoundRect(rect, 20f, 20f, border)

        // Left vertical accent bar
        val bar = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = accentColor }
        canvas.drawRoundRect(RectF(rect.left + 16f, rect.top + 26f, rect.left + 23f, rect.bottom - 26f), 4f, 4f, bar)

        val valPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 46f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText(valueText, rect.left + 40f, rect.top + 82f, valPaint)

        val lblPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#94A3C4")
            textSize = 22f
        }
        canvas.drawText(labelText, rect.left + 40f, rect.top + 124f, lblPaint)
    }

    private fun drawPetGridSection(
        canvas: Canvas,
        startY: Float,
        cards: List<PosterPetCard>,
        hasDiffPets: Boolean,
    ): Float {
        val left = 44f
        val right = POSTER_WIDTH - 44f

        // Section heading
        val dotPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#14B8A6") }
        canvas.drawRoundRect(RectF(left, startY + 8f, left + 10f, startY + 46f), 5f, 5f, dotPaint)

        val headingPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 34f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val heading = if (hasDiffPets) "本期新增 & 最新实装精灵图鉴" else "最新实装精灵图鉴精选"
        canvas.drawText(heading, left + 24f, startY + 40f, headingPaint)

        val countPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#7DD3FC")
            textSize = 22f
            textAlign = Paint.Align.RIGHT
        }
        canvas.drawText("TOP ${cards.size} SHOWCASE", right, startY + 38f, countPaint)

        val gridTop = startY + 74f
        if (cards.isEmpty()) {
            val emptyRect = RectF(left, gridTop, right, gridTop + 300f)
            val emptyBg = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#AA141E33") }
            canvas.drawRoundRect(emptyRect, 22f, 22f, emptyBg)
            val ep = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.parseColor("#94A3C4")
                textSize = 28f
                textAlign = Paint.Align.CENTER
            }
            canvas.drawText("当前本地尚未读取到精灵图鉴数据", POSTER_WIDTH / 2f, gridTop + 160f, ep)
            return emptyRect.bottom + 24f
        }

        val cols = 3
        val gapX = 22f
        val gapY = 22f
        val cardW = (right - left - gapX * (cols - 1)) / cols
        val cardH = 358f

        for (i in cards.indices) {
            val row = i / cols
            val col = i % cols
            val cx = left + col * (cardW + gapX)
            val cy = gridTop + row * (cardH + gapY)
            drawPetCard(canvas, RectF(cx, cy, cx + cardW, cy + cardH), cards[i])
        }

        val rows = ceil(cards.size / cols.toDouble()).toInt()
        return gridTop + rows * cardH + (rows - 1).coerceAtLeast(0) * gapY + 24f
    }

    private fun drawPetCard(canvas: Canvas, rect: RectF, card: PosterPetCard) {
        val radius = 24f
        val cardBg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                rect.left, rect.top, rect.right, rect.bottom,
                intArrayOf(Color.parseColor("#E016223A"), Color.parseColor("#E60F172A")),
                null,
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawRoundRect(rect, radius, radius, cardBg)

        val cardBorder = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 2f
            color = Color.parseColor("#2A3B5E")
        }
        canvas.drawRoundRect(rect, radius, radius, cardBorder)

        // Avatar showcase area
        val stageRect = RectF(rect.left + 16f, rect.top + 16f, rect.right - 16f, rect.top + 252f)
        val stageBg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                stageRect.centerX(), stageRect.centerY(), stageRect.width() * 0.65f,
                intArrayOf(
                    Color.argb(56, Color.red(card.badgeColor), Color.green(card.badgeColor), Color.blue(card.badgeColor)),
                    Color.parseColor("#FF0B1222"),
                ),
                floatArrayOf(0f, 1f),
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawRoundRect(stageRect, 18f, 18f, stageBg)

        val bmp = card.bitmap
        if (bmp != null && !bmp.isRecycled && bmp.width > 0 && bmp.height > 0) {
            canvas.save()
            val clipPath = Path().apply {
                addRoundRect(stageRect, 18f, 18f, Path.Direction.CW)
            }
            canvas.clipPath(clipPath)

            val pad = 12f
            val availW = stageRect.width() - pad * 2f
            val availH = stageRect.height() - pad * 2f
            val scale = min(availW / bmp.width.toFloat(), availH / bmp.height.toFloat())
            val dw = bmp.width * scale
            val dh = bmp.height * scale
            val dl = stageRect.centerX() - dw / 2f
            val dt = stageRect.centerY() - dh / 2f
            val bmpPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
            canvas.drawBitmap(
                bmp,
                Rect(0, 0, bmp.width, bmp.height),
                RectF(dl, dt, dl + dw, dt + dh),
                bmpPaint,
            )
            canvas.restore()
        } else {
            val phPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.parseColor("#475569")
                textSize = 30f
                textAlign = Paint.Align.CENTER
                typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            }
            canvas.drawText("#${card.pid}", stageRect.centerX(), stageRect.centerY() + 10f, phPaint)
        }

        // Top-left badge pill (NEW / SKIN / HOT)
        val badgeW = 72f
        val badgeH = 30f
        val badgeRect = RectF(stageRect.left + 10f, stageRect.top + 10f, stageRect.left + 10f + badgeW, stageRect.top + 10f + badgeH)
        val badgeBg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(225, Color.red(card.badgeColor), Color.green(card.badgeColor), Color.blue(card.badgeColor))
        }
        canvas.drawRoundRect(badgeRect, 15f, 15f, badgeBg)
        val badgeTextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 16.5f
            textAlign = Paint.Align.CENTER
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText(card.badgeText, badgeRect.centerX(), badgeRect.top + 21f, badgeTextPaint)

        // Pet ID pill
        val idPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#7DD3FC")
            textSize = 21f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
        }
        canvas.drawText("#${card.pid}", rect.left + 20f, rect.top + 292f, idPaint)

        // Pet Chinese Name (ellipsized cleanly to fit card width)
        val namePaint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#F1F5F9")
            textSize = 26f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val ellipsized = TextUtils.ellipsize(
            card.name,
            namePaint,
            rect.width() - 40f,
            TextUtils.TruncateAt.END,
        ).toString()
        canvas.drawText(ellipsized, rect.left + 20f, rect.top + 332f, namePaint)
    }

    private fun drawFooter(canvas: Canvas, totalHeight: Int) {
        val lineY = totalHeight - 134f
        val linePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            strokeWidth = 2f
            shader = LinearGradient(
                44f, lineY, POSTER_WIDTH - 44f, lineY,
                intArrayOf(
                    Color.TRANSPARENT,
                    Color.parseColor("#663B82F6"),
                    Color.parseColor("#8814B8A6"),
                    Color.TRANSPARENT,
                ),
                null,
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawLine(44f, lineY, POSTER_WIDTH - 44f, lineY, linePaint)

        val wmPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#E2E8F0")
            textSize = 24f
            textAlign = Paint.Align.CENTER
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText(
            "SeerSkin Studio Android v2.0.0 · by Minakami佑栖 & 哈基米 (Gemini)",
            POSTER_WIDTH / 2f,
            lineY + 52f,
            wmPaint,
        )

        val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#64748B")
            textSize = 19f
            textAlign = Paint.Align.CENTER
        }
        canvas.drawText(
            "本地纯离线清单解析与渲染 · 仅供玩家图鉴速览与同好分享",
            POSTER_WIDTH / 2f,
            lineY + 90f,
            subPaint,
        )
    }

    private fun shortVer(ver: String): String {
        val s = ver.trim()
        if (s.isEmpty()) return "--"
        return if (s.length >= 14 && s.substring(0, 14).all { it.isDigit() }) {
            "${s.substring(0, 4)}-${s.substring(4, 6)}-${s.substring(6, 8)} ${s.substring(8, 10)}:${s.substring(10, 12)}"
        } else {
            s.take(18)
        }
    }
}
