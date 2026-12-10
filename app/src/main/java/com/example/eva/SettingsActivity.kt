package com.example.eva

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast

/**
 * 设置页：后端地址、用户 ID（与主页共用同一份 SharedPreferences），
 * 以及清除本地缓存（聊天记录 + 语音条文件）。
 * 样式按 Apple HIG 分组列表：grouped 背景 + 白色圆角单元格 + 大标题。
 */
class SettingsActivity : Activity() {

    private lateinit var urlInput: EditText
    private lateinit var userInput: EditText
    private lateinit var inviteInput: EditText

    private fun dp(v: Int): Int = UiTheme.dp(this, v)

    private fun fieldLabel(text: String): TextView = TextView(this).apply {
        this.text = text
        textSize = 13f
        setTextColor(UiTheme.label2(this@SettingsActivity))
        setPadding(dp(16), 0, dp(16), dp(6))
    }

    private fun field(input: EditText): EditText = input.apply {
        textSize = 17f
        setTextColor(UiTheme.label(this@SettingsActivity))
        setHintTextColor(UiTheme.placeholder(this@SettingsActivity))
        background = UiTheme.rounded(this@SettingsActivity,
            UiTheme.surface(this@SettingsActivity), 14)
        setPadding(dp(16), dp(13), dp(16), dp(13))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = getSharedPreferences("eva_prefs", MODE_PRIVATE)

        urlInput = field(EditText(this).apply {
            hint = "后端地址"
            setText(prefs.getString("base_url", "ws://127.0.0.1:8000"))
        })
        userInput = field(EditText(this).apply {
            hint = "用户ID"
            setText(prefs.getString("user_id", "u1"))
        })
        inviteInput = field(EditText(this).apply {
            hint = "邀请码（别人分享给你的才需要填）"
            setText(prefs.getString("invite_code", ""))
        })
        val saveBtn = Button(this).apply {
            text = "保存"
            textSize = 17f
            typeface = Typeface.DEFAULT_BOLD
            setTextColor(Color.WHITE)
            background = UiTheme.rounded(this@SettingsActivity,
                UiTheme.accentFill(this@SettingsActivity), 14)
        }
        saveBtn.setOnClickListener { save(); finish() }

        val clearBtn = Button(this).apply {
            text = "清除本地缓存"
            textSize = 17f
            setTextColor(UiTheme.destructive(this@SettingsActivity))
            background = UiTheme.rounded(this@SettingsActivity,
                UiTheme.surface(this@SettingsActivity), 14)
        }
        clearBtn.setOnClickListener {
            ChatStore.clear(this)
            getSharedPreferences("eva_prefs", MODE_PRIVATE).edit()
                .putBoolean("history_cleared", true).apply()
            Toast.makeText(this, "本地缓存已清除", Toast.LENGTH_SHORT).show()
        }

        val ver = try {
            packageManager.getPackageInfo(packageName, 0).versionName ?: "?"
        } catch (e: Exception) { "?" }

        fun gap(h: Int) = TextView(this).apply { text = ""; setPadding(0, dp(h), 0, 0) }
        fun full(h: Int) = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, h)

        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(UiTheme.bgGrouped(this@SettingsActivity))
            setPadding(dp(16), dp(20), dp(16), dp(20))
            addView(TextView(this@SettingsActivity).apply {
                text = "设置"
                textSize = 28f
                typeface = Typeface.DEFAULT_BOLD
                setTextColor(UiTheme.label(this@SettingsActivity))
                setPadding(dp(4), 0, 0, dp(16))
            })
            addView(fieldLabel("后端地址"))
            addView(urlInput, full(LinearLayout.LayoutParams.WRAP_CONTENT))
            addView(gap(16))
            addView(fieldLabel("用户 ID"))
            addView(userInput, full(LinearLayout.LayoutParams.WRAP_CONTENT))
            addView(gap(16))
            addView(fieldLabel("邀请码"))
            addView(inviteInput, full(LinearLayout.LayoutParams.WRAP_CONTENT))
            addView(gap(24))
            addView(saveBtn, full(dp(52)))
            addView(gap(20))
            addView(clearBtn, full(dp(52)))
            addView(TextView(this@SettingsActivity).apply {
                text = "Eva v$ver"
                textSize = 13f
                gravity = android.view.Gravity.CENTER
                setTextColor(UiTheme.label2(this@SettingsActivity))
                setPadding(0, dp(28), 0, 0)
            })
        })
    }

    private fun save() {
        persist()
        Toast.makeText(this, "已保存", Toast.LENGTH_SHORT).show()
    }

    override fun onPause() {
        super.onPause()
        // 顺手保存，避免改了地址忘了点保存
        persist()
    }

    private fun persist() {
        getSharedPreferences("eva_prefs", MODE_PRIVATE).edit()
            .putString("base_url", urlInput.text.toString().trim())
            .putString("user_id", userInput.text.toString().trim())
            .putString("invite_code", inviteInput.text.toString().trim())
            .apply()
    }
}
