package com.example.eva

import android.app.Activity
import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast

/**
 * 设置页：后端地址、用户 ID（与主页共用同一份 SharedPreferences），
 * 以及清除本地缓存（聊天记录 + 语音条文件）。
 */
class SettingsActivity : Activity() {

    private lateinit var urlInput: EditText
    private lateinit var userInput: EditText
    private lateinit var inviteInput: EditText

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = getSharedPreferences("eva_prefs", MODE_PRIVATE)

        urlInput = EditText(this).apply {
            hint = "后端地址"
            setText(prefs.getString("base_url", "ws://127.0.0.1:8000"))
        }
        userInput = EditText(this).apply {
            hint = "用户ID"
            setText(prefs.getString("user_id", "u1"))
        }
        inviteInput = EditText(this).apply {
            hint = "邀请码（别人分享给你的才需要填）"
            setText(prefs.getString("invite_code", ""))
        }
        val saveBtn = Button(this).apply { text = "保存" }
        saveBtn.setOnClickListener { save(); finish() }

        val clearBtn = Button(this).apply { text = "清除本地缓存（聊天记录和语音条）" }
        clearBtn.setOnClickListener {
            ChatStore.clear(this)
            getSharedPreferences("eva_prefs", MODE_PRIVATE).edit()
                .putBoolean("history_cleared", true).apply()
            Toast.makeText(this, "本地缓存已清除", Toast.LENGTH_SHORT).show()
        }

        val ver = try {
            packageManager.getPackageInfo(packageName, 0).versionName ?: "?"
        } catch (e: Exception) { "?" }

        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
            addView(TextView(this@SettingsActivity).apply {
                text = "设置"; textSize = 22f
                setPadding(0, 0, 0, 24)
            })
            addView(TextView(this@SettingsActivity).apply { text = "后端地址" })
            addView(urlInput)
            addView(TextView(this@SettingsActivity).apply { text = "用户 ID" })
            addView(userInput)
            addView(TextView(this@SettingsActivity).apply { text = "邀请码" })
            addView(inviteInput)
            addView(saveBtn)
            addView(TextView(this@SettingsActivity).apply {
                text = ""; setPadding(0, 32, 0, 0)
            })
            addView(clearBtn)
            addView(TextView(this@SettingsActivity).apply {
                text = "Eva v$ver"
                setTextColor(0xFF888888.toInt())
                setPadding(0, 48, 0, 0)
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
