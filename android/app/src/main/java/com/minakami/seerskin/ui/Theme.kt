package com.minakami.seerskin.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val BgDeep = Color(0xFF0C111B)
val BgCard = Color(0xFF172135)
val BgElev = Color(0xFF131B2B)
val BorderBlue = Color(0xFF263552)
val AccentBlue = Color(0xFF3B82F6)
val AccentTeal = Color(0xFF14B8A6)
val AccentEmerald = Color(0xFF10B981)
val AccentAmber = Color(0xFFF59E0B)
val AccentDanger = Color(0xFFEF4444)
val AccentRose = Color(0xFFF87171)
val AccentPurple = Color(0xFFA78BFA)
val TextPrimary = Color(0xFFEEF3FF)
val TextSec = Color(0xFF94A3C4)

private val SeerDarkScheme = darkColorScheme(
    primary = AccentBlue,
    secondary = AccentTeal,
    tertiary = Color(0xFFC4B5FD),
    background = BgDeep,
    surface = BgCard,
    surfaceVariant = BgElev,
    onPrimary = Color.White,
    onSecondary = Color.White,
    onBackground = TextPrimary,
    onSurface = TextPrimary,
    onSurfaceVariant = TextSec,
    outline = BorderBlue,
    error = AccentDanger,
)

@Composable
fun SeerSkinTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = SeerDarkScheme,
        content = content,
    )
}
