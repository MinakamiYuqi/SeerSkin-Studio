package com.minakami.seerskin.ui

import android.app.Activity
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat

enum class ThemeMode(val key: String, val label: String) {
    DARK("dark", "🌙 深色模式"),
    LIGHT("light", "☀️ 浅色模式"),
    SYSTEM("system", "📱 跟随系统"),
    ;

    companion object {
        fun fromKey(raw: String?): ThemeMode =
            entries.firstOrNull { it.key == raw } ?: DARK
    }
}

/**
 * Reactive palette backing all top-level semantic colors across the app so toggling
 * Dark / Light / Follow-System recomposes every screen and dialog cleanly in 1 frame.
 */
object AppThemeState {
    var isDark by mutableStateOf(true)
}

val BgDeep: Color get() = if (AppThemeState.isDark) Color(0xFF0C111B) else Color(0xFFF3F6FC)
val BgCard: Color get() = if (AppThemeState.isDark) Color(0xFF172135) else Color(0xFFFFFFFF)
val BgElev: Color get() = if (AppThemeState.isDark) Color(0xFF131B2B) else Color(0xFFEAF0FA)
val BorderBlue: Color get() = if (AppThemeState.isDark) Color(0xFF263552) else Color(0xFFCBD5E1)
val AccentBlue: Color get() = if (AppThemeState.isDark) Color(0xFF3B82F6) else Color(0xFF2563EB)
val AccentTeal: Color get() = if (AppThemeState.isDark) Color(0xFF14B8A6) else Color(0xFF0D9488)
val AccentEmerald: Color get() = if (AppThemeState.isDark) Color(0xFF10B981) else Color(0xFF059669)
val AccentAmber: Color get() = if (AppThemeState.isDark) Color(0xFFF59E0B) else Color(0xFFD97706)
val AccentDanger: Color get() = if (AppThemeState.isDark) Color(0xFFEF4444) else Color(0xFFDC2626)
val AccentRose: Color get() = if (AppThemeState.isDark) Color(0xFFF87171) else Color(0xFFE11D48)
val AccentPurple: Color get() = if (AppThemeState.isDark) Color(0xFFA78BFA) else Color(0xFF7C3AED)
val TextPrimary: Color get() = if (AppThemeState.isDark) Color(0xFFEEF3FF) else Color(0xFF0F172A)
val TextSec: Color get() = if (AppThemeState.isDark) Color(0xFF94A3C4) else Color(0xFF475569)
val BgWarnBanner: Color get() = if (AppThemeState.isDark) Color(0xFF2B2112) else Color(0xFFFEF3C7)
val TextWarnBanner: Color get() = if (AppThemeState.isDark) Color(0xFFFDE68A) else Color(0xFF92400E)
val BgAccentPill: Color get() = if (AppThemeState.isDark) Color(0xFF1E3A5F) else Color(0xFFDBEAFE)
val TextAccentPill: Color get() = if (AppThemeState.isDark) Color(0xFF93C5FD) else Color(0xFF1D4ED8)
val TextSkyHighlight: Color get() = if (AppThemeState.isDark) Color(0xFF7DD3FC) else Color(0xFF0369A1)
val TextPinkHighlight: Color get() = if (AppThemeState.isDark) Color(0xFFF9A8D4) else Color(0xFFBE185D)

private val SeerDarkScheme = darkColorScheme(
    primary = Color(0xFF3B82F6),
    secondary = Color(0xFF14B8A6),
    tertiary = Color(0xFFC4B5FD),
    background = Color(0xFF0C111B),
    surface = Color(0xFF172135),
    surfaceVariant = Color(0xFF131B2B),
    onPrimary = Color.White,
    onSecondary = Color.White,
    onBackground = Color(0xFFEEF3FF),
    onSurface = Color(0xFFEEF3FF),
    onSurfaceVariant = Color(0xFF94A3C4),
    outline = Color(0xFF263552),
    error = Color(0xFFEF4444),
)

private val SeerLightScheme = lightColorScheme(
    primary = Color(0xFF2563EB),
    secondary = Color(0xFF0D9488),
    tertiary = Color(0xFF7C3AED),
    background = Color(0xFFF3F6FC),
    surface = Color(0xFFFFFFFF),
    surfaceVariant = Color(0xFFEAF0FA),
    onPrimary = Color.White,
    onSecondary = Color.White,
    onBackground = Color(0xFF0F172A),
    onSurface = Color(0xFF0F172A),
    onSurfaceVariant = Color(0xFF475569),
    outline = Color(0xFFCBD5E1),
    error = Color(0xFFDC2626),
)

@Composable
fun SeerSkinTheme(
    themeMode: ThemeMode = ThemeMode.DARK,
    content: @Composable () -> Unit,
) {
    val sysDark = isSystemInDarkTheme()
    val useDark = when (themeMode) {
        ThemeMode.DARK -> true
        ThemeMode.LIGHT -> false
        ThemeMode.SYSTEM -> sysDark
    }
    AppThemeState.isDark = useDark

    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val act = view.context as? Activity
            val win = act?.window
            if (win != null) {
                val barColor = if (useDark) Color(0xFF131B2B) else Color(0xFFEAF0FA)
                @Suppress("DEPRECATION")
                win.statusBarColor = barColor.toArgb()
                @Suppress("DEPRECATION")
                win.navigationBarColor = barColor.toArgb()
                val ctrl = WindowCompat.getInsetsController(win, view)
                ctrl.isAppearanceLightStatusBars = !useDark
                ctrl.isAppearanceLightNavigationBars = !useDark
            }
        }
    }

    MaterialTheme(
        colorScheme = if (useDark) SeerDarkScheme else SeerLightScheme,
        content = content,
    )
}
