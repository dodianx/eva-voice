package com.example.eva

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.media.MediaPlayer
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.View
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
import java.io.File
import java.io.IOException

/**
 * 聊天式界面（仿微信/Muse 聊天）：
 * - 我的消息：右侧绿色气泡（打字直接上屏；说话的由 ASR 定稿上屏）
 * - Eva 的回复：左侧语音条气泡（点按重播），下方小字附文字稿
 * 通话中语音照常实时外放，语音条是同一段回复的录音副本，供回放。
 */
class MainActivity : Activity() {

    private lateinit var urlInput: EditText
    private lateinit var userInput: EditText
    private lateinit var statusView: TextView
    private lateinit var chatBox: LinearLayout
    private lateinit var chatScroll: ScrollView
    private lateinit var msgInput: EditText
    private var inCall = false

    private var player: MediaPlayer? = null
    private var playingPath: String? = null
    private var playingBar: TextView? = null
    private var pendingTyped: String? = null  // 刚打字发出的内容，抑制后端回显的重复气泡

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // 地址与用户ID自动记忆：首次默认本机后端，改过之后按上次的带出来
        val prefs = getSharedPreferences("eva_prefs", MODE_PRIVATE)
        urlInput = EditText(this).apply {
            hint = "后端地址，如 ws://127.0.0.1:8000"
            setText(prefs.getString("base_url", "ws://127.0.0.1:8000"))
        }
        userInput = EditText(this).apply {
            hint = "用户ID"
            setText(prefs.getString("user_id", "u1"))
        }
        statusView = TextView(this).apply {
            val ver = try {
                packageManager.getPackageInfo(packageName, 0).versionName ?: "?"
            } catch (e: Exception) { "?" }
            text = "Eva v$ver · 未通话"
        }
        val callBtn = Button(this).apply { text = "开始通话" }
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

        chatBox = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 24, 24, 24)
        }
        chatScroll = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#EDEDED"))
            addView(chatBox)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
        }

        msgInput = EditText(this).apply { hint = "打字跟 Eva 说话…" }
        val sendBtn = Button(this).apply { text = "发送" }
        var micOn = true
        val micBtn = Button(this).apply { text = "🎤 开" }
        micBtn.setOnClickListener {
            if (!inCall) {
                Toast.makeText(this, "先开始通话", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            micOn = !micOn
            if (VoiceService.setMicEnabled(micOn)) {
                micBtn.text = if (micOn) "🎤 开" else "🔇 关"
                statusView.text = if (micOn) "通话中 · 麦克风开" else "通话中 · 麦克风已关（只能打字）"
            }
        }
        sendBtn.setOnClickListener {
            val text = msgInput.text.toString().trim()
            if (text.isEmpty()) return@setOnClickListener
            if (!inCall || !VoiceService.sendTextInput(text)) {
                Toast.makeText(this, "先开始通话再发消息", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            pendingTyped = text
            addUserBubble(text)
            msgInput.text.clear()
        }

        // 我说话的内容（ASR 定稿）上屏；打字发出的已即时上屏，跳过回显
        VoiceService.transcriptListener = { role, text, final ->
            if (role == "user" && final) {
                runOnUiThread {
                    if (text == pendingTyped) pendingTyped = null
                    else addUserBubble(text)
                }
            }
        }
        // Eva 的整段回复（语音条 + 文字稿）
        VoiceService.chatListener = { text, wavPath, seconds ->
            runOnUiThread { addEvaVoiceBubble(text, wavPath, seconds) }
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
                addView(micBtn)
            })
        })
    }

    override fun onDestroy() {
        player?.release()
        player = null
        super.onDestroy()
    }

    // ---------- 气泡 ----------

    private fun bubbleBg(color: Int): GradientDrawable = GradientDrawable().apply {
        setColor(color)
        cornerRadius = 28f
    }

    private fun row(gravity: Int): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        this.gravity = gravity
        setPadding(0, 10, 0, 10)
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
    }

    private fun addUserBubble(text: String) {
        val tv = TextView(this).apply {
            this.text = text
            textSize = 16f
            setTextColor(Color.BLACK)
            background = bubbleBg(Color.parseColor("#95EC69"))
            setPadding(30, 20, 30, 20)
            maxWidth = (resources.displayMetrics.widthPixels * 0.72).toInt()
        }
        chatBox.addView(row(Gravity.END).apply { addView(tv) })
        scrollToBottom()
    }

    private fun addEvaVoiceBubble(text: String, wavPath: String, seconds: Double) {
        val dur = maxOf(1, Math.round(seconds).toInt())
        val bar = TextView(this).apply {
            this.text = "▶  $dur″"
            textSize = 16f
            setTextColor(Color.BLACK)
            background = bubbleBg(Color.WHITE)
            setPadding(30, 20, 30, 20)
            minWidth = (110 + dur * 14).coerceAtMost(560)
            setOnClickListener { togglePlay(wavPath, this) }
        }
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(bar)
            if (text.isNotBlank()) {
                addView(TextView(this@MainActivity).apply {
                    this.text = text
                    textSize = 12f
                    setTextColor(Color.parseColor("#888888"))
                    setPadding(12, 8, 12, 0)
                    maxWidth = (resources.displayMetrics.widthPixels * 0.72).toInt()
                })
            }
        }
        chatBox.addView(row(Gravity.START).apply { addView(col) })
        scrollToBottom()
    }

    private fun scrollToBottom() {
        chatScroll.post { chatScroll.fullScroll(View.FOCUS_DOWN) }
    }

    // ---------- 语音条播放 ----------

    private fun togglePlay(path: String, bar: TextView) {
        if (playingPath == path) {
            stopPlay()
            return
        }
        stopPlay()
        val mp = MediaPlayer()
        try {
            mp.setDataSource(File(path).absolutePath)
            mp.prepare()
        } catch (e: Exception) {
            Toast.makeText(this, "这条语音放不了", Toast.LENGTH_SHORT).show()
            return
        }
        player = mp
        playingPath = path
        playingBar = bar
        val label = bar.text.toString().replace("▶", "⏸")
        bar.text = label
        mp.setOnCompletionListener { stopPlay() }
        mp.start()
    }

    private fun stopPlay() {
        playingBar?.let { it.text = it.text.toString().replace("⏸", "▶") }
        playingBar = null
        playingPath = null
        player?.let { runCatching { it.stop() }; it.release() }
        player = null
    }

    // ---------- 权限与开票 ----------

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
        getSharedPreferences("eva_prefs", MODE_PRIVATE).edit()
            .putString("base_url", base)
            .putString("user_id", userInput.text.toString().trim())
            .apply()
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
                    statusView.text = "通话中"
                }
            }
        })
    }
}
