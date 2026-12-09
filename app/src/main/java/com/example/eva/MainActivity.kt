package com.example.eva

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import com.example.eva.voice.VoiceService
import okhttp3.Call
import okhttp3.Callback
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONObject
import java.io.IOException

/**
 * 极简测试界面：填后端地址 -> 点开始通话 -> 先向 /auth/token 换 JWT -> 启动前台语音服务。
 * 后端地址示例（局域网联调）: ws://192.168.1.10:8000
 */
class MainActivity : Activity() {

    private lateinit var urlInput: EditText
    private lateinit var userInput: EditText
    private lateinit var statusView: TextView
    private lateinit var chatView: TextView
    private lateinit var chatScroll: ScrollView
    private lateinit var msgInput: EditText
    private var inCall = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        urlInput = EditText(this).apply { hint = "后端地址，如 ws://192.168.1.10:8000" }
        userInput = EditText(this).apply { hint = "用户ID"; setText("u1") }
        statusView = TextView(this).apply { text = "未通话" }
        val callBtn = Button(this).apply { text = "开始通话" }

        chatView = TextView(this).apply { text = "" }
        chatScroll = ScrollView(this).apply {
            addView(chatView)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
        }
        msgInput = EditText(this).apply { hint = "打字跟 Eva 说话…" }
        val sendBtn = Button(this).apply { text = "发送" }
        sendBtn.setOnClickListener {
            val text = msgInput.text.toString().trim()
            if (text.isEmpty()) return@setOnClickListener
            if (!inCall || !VoiceService.sendTextInput(text)) {
                Toast.makeText(this, "先开始通话再发消息", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            msgInput.text.clear()
        }

        // 字幕上屏：我的话（定稿）与 Eva 的每句回复
        VoiceService.transcriptListener = { role, text, final ->
            runOnUiThread {
                if (role == "user" && final) appendChat("我：$text")
                else if (role == "assistant") appendChat("Eva：$text")
            }
        }

        callBtn.setOnClickListener {
            if (inCall) {
                stopService(Intent(this, VoiceService::class.java))
                inCall = false
                callBtn.text = "开始通话"
                statusView.text = "已挂断"
            } else {
                ensurePermissions { fetchTokenAndStart(callBtn) }
            }
        }

        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
            addView(urlInput)
            addView(userInput)
            addView(callBtn)
            addView(statusView)
            addView(chatScroll)
            addView(LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.HORIZONTAL
                addView(msgInput, LinearLayout.LayoutParams(0,
                    LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
                addView(sendBtn)
            })
        })
    }

    private fun appendChat(line: String) {
        chatView.append(if (chatView.text.isEmpty()) line else "\n$line")
        chatScroll.post { chatScroll.fullScroll(ScrollView.FOCUS_DOWN) }
    }

    private fun ensurePermissions(next: () -> Unit) {
        val need = mutableListOf(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= 33) need.add(Manifest.permission.POST_NOTIFICATIONS)
        val missing = need.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isEmpty()) next()
        else {
            pendingAction = next
            requestPermissions(missing.toTypedArray(), 1)
        }
    }

    private var pendingAction: (() -> Unit)? = null

    override fun onRequestPermissionsResult(rc: Int, p: Array<out String>, r: IntArray) {
        if (r.all { it == PackageManager.PERMISSION_GRANTED }) pendingAction?.invoke()
        else Toast.makeText(this, "需要麦克风权限才能通话", Toast.LENGTH_SHORT).show()
        pendingAction = null
    }

    private fun fetchTokenAndStart(callBtn: Button) {
        val base = urlInput.text.toString().trim().trimEnd('/')
        if (!base.startsWith("ws://") && !base.startsWith("wss://")) {
            Toast.makeText(this, "先填后端地址（ws:// 开头）", Toast.LENGTH_SHORT).show()
            return
        }
        statusView.text = "正在换取令牌…"
        val httpBase = base.replaceFirst("ws://", "http://").replaceFirst("wss://", "https://")
        val body = JSONObject().put("user_id", userInput.text.toString().trim())
            .toString().toRequestBody("application/json".toMediaType())
        val req = Request.Builder().url("$httpBase/auth/token").post(body).build()
        OkHttpClient().newCall(req).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                runOnUiThread {
                    statusView.text = "换票失败：${e.message}（确认后端已启动、地址可达）"
                }
            }

            override fun onResponse(call: Call, response: Response) {
                val token = JSONObject(response.body?.string().orEmpty()).optString("token")
                runOnUiThread {
                    if (token.isEmpty()) {
                        statusView.text = "换票失败：后端没返回 token"
                        return@runOnUiThread
                    }
                    val intent = Intent(this@MainActivity, VoiceService::class.java).apply {
                        putExtra(VoiceService.EXTRA_TOKEN, token)
                        putExtra(VoiceService.EXTRA_BASE_URL, base)
                    }
                    if (Build.VERSION.SDK_INT >= 26) startForegroundService(intent)
                    else startService(intent)
                    inCall = true
                    callBtn.text = "挂断"
                    statusView.text = "通话中（若无声音，检查后端日志与 GLM 余额）"
                }
            }
        })
    }
}
