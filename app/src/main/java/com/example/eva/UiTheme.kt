package com.example.eva

import android.content.Context
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.drawable.GradientDrawable

/**
 * Apple HIG 风格的设计令牌（依据 apple-design-skill 的 tokens 表换算到 Android）：
 * 语义色（浅色/深色两套，跟随系统外观）、字阶、间距与圆角。
 * - 背景 grouped #F2F2F7 / #000000；表面 #FFFFFF / #1C1C1E（color.md 语义色）
 * - 主按钮填充 #0071EC / #0974DF（skill 计算值，保证白字对比 ≥4.5:1）
 * - 次级文字 rgba(60,60,67,0.73) / rgba(235,235,245,0.6)（对比达标值）
 * - 填充 fill2 rgba(120,120,128,0.12/0.24)；破坏色 systemRed #FF3B30 / #FF453A
 * - 圆角 10/14/22（skill 建议值）；间距阶 4/8/12/16/20/24/32
 */
object UiTheme {

    fun isNight(ctx: Context): Boolean =
        (ctx.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) ==
            Configuration.UI_MODE_NIGHT_YES

    fun dp(ctx: Context, v: Int): Int = (v * ctx.resources.displayMetrics.density).toInt()
    fun dpF(ctx: Context, v: Int): Float = v * ctx.resources.displayMetrics.density

    fun bgGrouped(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#000000" else "#F2F2F7")

    fun surface(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#1C1C1E" else "#FFFFFF")

    fun label(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#FFFFFF" else "#000000")

    fun label2(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#99EBEBF5" else "#BA3C3C43")

    fun placeholder(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#99EBEBF5" else "#C23C3C43")

    fun accent(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#0A84FF" else "#007AFF")

    fun accentFill(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#0974DF" else "#0071EC")

    fun fill2(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#3D787880" else "#1F787880")

    fun destructive(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#FF453A" else "#FF3B30")

    /** Eva 气泡的描边（极淡的分隔色，只在浅色面上有意义，深色也无害）。 */
    fun hairline(ctx: Context): Int =
        Color.parseColor(if (isNight(ctx)) "#29EBEBF5" else "#293C3C43")

    fun rounded(ctx: Context, color: Int, radiusDp: Int): GradientDrawable =
        GradientDrawable().apply {
            setColor(color)
            cornerRadius = dpF(ctx, radiusDp)
        }

    fun roundedStroke(ctx: Context, color: Int, radiusDp: Int, strokeColor: Int): GradientDrawable =
        GradientDrawable().apply {
            setColor(color)
            cornerRadius = dpF(ctx, radiusDp)
            setStroke(dp(ctx, 1), strokeColor)
        }
}
