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
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.webkit.WebViewAssetLoader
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
import java.io.FileInputStream
import java.io.IOException
import kotlin.concurrent.thread

/**
 * 聊天式主界面：
 * - 顶栏：标题 + 右上角「设置」（后端地址/用户ID/清缓存都在设置页）
 * - 中间：聊天气泡（我的在右绿气泡；Eva 在左，语音条 + 文字稿）
 * - 底部：输入行（打字/发送/麦克风开关）+ 大号通话按钮
 * 聊天记录本地保存（ChatStore），重开 App 还在。
 */
class MainActivity : Activity() {

    private lateinit var statusView: TextView
    private lateinit var chatBox: LinearLayout
    private lateinit var chatScroll: ScrollView
    private lateinit var msgInput: EditText
    private lateinit var callBtn: Button
    private lateinit var hangBtn: Button
    private var avatarView: WebView? = null
    private lateinit var avatarBox: FrameLayout
    private var avatarReady = false
    private var avatarBroken = false
    private var inCall = false
    private var micOn = true

    private var player: MediaPlayer? = null
    private var playingPath: String? = null
    private var playingBar: TextView? = null
    private var pendingTyped: String? = null

    private companion object {
        const val MENU_SETTINGS = 1
        // 占位 3D 模型（three-vrm 官方 VRM1 示例）：只为跑通形象管线，
        // Eva 的专属模型做好后把设置里的 model_url 换掉即可。
        const val MODEL_DEFAULT_URL =
            "https://raw.githubusercontent.com/pixiv/three-vrm/dev/packages/three-vrm/examples/models/VRM1_Constraint_Twist_Sample.vrm"
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val ver = try {
            packageManager.getPackageInfo(packageName, 0).versionName ?: "?"
        } catch (e: Exception) { "?" }

        statusView = TextView(this).apply {
            text = "未通话"
            textSize = 15f
            setTextColor(UiTheme.label2(this@MainActivity))
        }

        // ---------- 聊天区 ----------
        chatBox = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        chatScroll = ScrollView(this).apply {
            setBackgroundColor(UiTheme.bgGrouped(this@MainActivity))
            addView(chatBox)
        }
        // 恢复本地保存的聊天记录
        for (m in ChatStore.load(this)) {
            when {
                m.role == "user" -> addUserBubble(m.text)
                m.kind == "voice" && File(m.wavPath).exists() ->
                    addEvaVoiceBubble(m.text, m.wavPath, m.seconds)
                m.text.isNotBlank() -> addEvaTextBubble(m.text)
            }
        }

        // ---------- 底部输入行 ----------
        msgInput = EditText(this).apply {
            hint = "打字跟 Eva 说话…"
            textSize = 17f
            setTextColor(UiTheme.label(this@MainActivity))
            setHintTextColor(UiTheme.placeholder(this@MainActivity))
            background = UiTheme.rounded(this@MainActivity,
                UiTheme.fill2(this@MainActivity), 22)
            setPadding(dp(16), dp(10), dp(16), dp(10))
            minHeight = dp(44)
        }
        val sendBtn = Button(this).apply {
            text = "发送"
            textSize = 17f
            typeface = android.graphics.Typeface.DEFAULT_BOLD
            setTextColor(UiTheme.accent(this@MainActivity))
            background = null
            minWidth = 0
            minimumWidth = 0
            setPadding(dp(12), 0, dp(4), 0)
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
            ChatStore.append(this, ChatMsg("user", "text", text))
            msgInput.text.clear()
        }
        val micBtn = Button(this).apply {
            text = "🎤 开"
            textSize = 15f
            setTextColor(UiTheme.label(this@MainActivity))
            background = UiTheme.rounded(this@MainActivity,
                UiTheme.fill2(this@MainActivity), 22)
            minWidth = 0
            minimumWidth = 0
            minHeight = dp(44)
            setPadding(dp(14), 0, dp(14), 0)
        }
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
        val inputRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(8), 0, 0)
            addView(msgInput, LinearLayout.LayoutParams(0,
                LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(sendBtn)
            addView(micBtn)
        }

        // ---------- 通话按钮（底部大按钮） ----------
        callBtn = Button(this).apply {
            text = "开始通话"
            textSize = 17f
            typeface = android.graphics.Typeface.DEFAULT_BOLD
            setTextColor(Color.WHITE)
            background = roundBg(UiTheme.accentFill(this@MainActivity))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(56)).apply {
                setMargins(0, dp(12), 0, dp(4))
            }
        }
        callBtn.setOnClickListener {
            if (inCall) endCall() else ensurePermissions { fetchTokenAndStart() }
        }

        // ---------- 挂断键（通话中悬浮在屏幕右侧中部，避免底部大按钮误触） ----------
        hangBtn = Button(this).apply {
            text = "挂断"
            textSize = 15f
            typeface = android.graphics.Typeface.DEFAULT_BOLD
            setTextColor(Color.WHITE)
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(UiTheme.destructive(this@MainActivity))
            }
            elevation = 14f
            visibility = View.GONE
        }
        hangBtn.setOnClickListener { endCall() }

        // ---------- 回调 ----------
        VoiceService.transcriptListener = { role, text, final ->
            if (role == "user" && final) {
                runOnUiThread {
                    if (text == pendingTyped) {
                        pendingTyped = null  // 打字发的已即时上屏，跳过回显且不重复存
                    } else {
                        addUserBubble(text)
                        ChatStore.append(this, ChatMsg("user", "text", text))
                    }
                }
            }
        }
        VoiceService.chatListener = { text, wavPath, seconds ->
            runOnUiThread {
                addEvaVoiceBubble(text, wavPath, seconds)
                ChatStore.append(this, ChatMsg("eva", "voice", text, wavPath, seconds))
            }
        }

        // ---------- 3D 形象层 ----------
        // 启动时只放一个空容器：WebView 等真正开始通话时才懒加载创建，
        // 且创建失败只禁用形象、绝不连累 App 本体（v2.0 启动闪退的教训）。
        avatarBox = FrameLayout(this).apply {
            visibility = View.GONE
            background = UiTheme.rounded(this@MainActivity,
                UiTheme.surface(this@MainActivity), 22)
            clipToOutline = true
        }
        VoiceService.emotionListener = { e ->
            runOnUiThread {
                if (avatarReady) avatarView?.evaluateJavascript(
                    "window.setEmotion&&setEmotion('$e')", null)
            }
        }
        VoiceService.amplitudeListener = { a ->
            runOnUiThread {
                if (avatarReady) avatarView?.evaluateJavascript(
                    "window.setAmplitude&&setAmplitude($a)", null)
            }
        }

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(UiTheme.bgGrouped(this@MainActivity))
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        // 页眉：大标题 Eva + 状态副行（HIG 的 Title 1 + Subhead 层级）
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(4), dp(4), dp(4), dp(8))
            addView(TextView(this@MainActivity).apply {
                text = "Eva"
                textSize = 28f
                typeface = android.graphics.Typeface.DEFAULT_BOLD
                setTextColor(UiTheme.label(this@MainActivity))
            })
            addView(statusView)
        }
        root.addView(header)
        root.addView(avatarBox, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            (resources.displayMetrics.heightPixels * 0.42).toInt()).apply {
            setMargins(0, 0, 0, dp(12))
        })
        // 权重参数必须在 addView 时传，否则聊天区高度算错、把底部挤出屏幕
        root.addView(chatScroll, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        root.addView(inputRow)
        root.addView(callBtn)
        // 挂断键悬浮在屏幕右侧中部，盖在聊天区之上
        val frame = FrameLayout(this)
        frame.addView(root)
        frame.addView(hangBtn, FrameLayout.LayoutParams(dp(60), dp(60)).apply {
            gravity = Gravity.END or Gravity.CENTER_VERTICAL
            rightMargin = dp(12)
        })
        setContentView(frame)
    }

    override fun onCreateOptionsMenu(menu: android.view.Menu): Boolean {
        menu.add(0, MENU_SETTINGS, 0, "设置")
        return true
    }

    override fun onOptionsItemSelected(item: android.view.MenuItem): Boolean {
        if (item.itemId == MENU_SETTINGS) {
            startActivity(Intent(this, SettingsActivity::class.java))
            return true
        }
        return super.onOptionsItemSelected(item)
    }

    override fun onResume() {
        super.onResume()
        // 设置页清了缓存：回来把界面上的气泡也清掉
        val prefs = getSharedPreferences("eva_prefs", MODE_PRIVATE)
        if (prefs.getBoolean("history_cleared", false)) {
            chatBox.removeAllViews()
            prefs.edit().putBoolean("history_cleared", false).apply()
        }
    }

    override fun onDestroy() {
        player?.release()
        player = null
        super.onDestroy()
    }

    // ---------- 气泡 ----------

    private fun dp(v: Int): Int = UiTheme.dp(this, v)

    /** 主按钮背景：accent 填充 + 14dp 圆角。 */
    private fun roundBg(color: Int): GradientDrawable =
        UiTheme.rounded(this, color, 14)

    /** 气泡背景：22dp 大圆角（iMessage 式）。 */
    private fun bubbleBg(color: Int): GradientDrawable =
        UiTheme.rounded(this, color, 22)

    private fun row(gravity: Int): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        this.gravity = gravity
        setPadding(0, dp(4), 0, dp(4))
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
    }

    private fun addUserBubble(text: String) {
        val tv = TextView(this).apply {
            this.text = text
            textSize = 17f
            setTextColor(Color.WHITE)
            background = bubbleBg(UiTheme.accentFill(this@MainActivity))
            setPadding(dp(16), dp(10), dp(16), dp(10))
            maxWidth = (resources.displayMetrics.widthPixels * 0.75).toInt()
        }
        chatBox.addView(row(Gravity.END).apply { addView(tv) })
        scrollToBottom()
    }

    private fun addEvaTextBubble(text: String) {
        val tv = TextView(this).apply {
            this.text = text
            textSize = 17f
            setTextColor(UiTheme.label(this@MainActivity))
            background = UiTheme.roundedStroke(this@MainActivity,
                UiTheme.surface(this@MainActivity), 22,
                UiTheme.hairline(this@MainActivity))
            setPadding(dp(16), dp(10), dp(16), dp(10))
            maxWidth = (resources.displayMetrics.widthPixels * 0.75).toInt()
        }
        chatBox.addView(row(Gravity.START).apply { addView(tv) })
        scrollToBottom()
    }

    private fun addEvaVoiceBubble(text: String, wavPath: String, seconds: Double) {
        val dur = maxOf(1, Math.round(seconds).toInt())
        val bar = TextView(this).apply {
            this.text = "▶  $dur″"
            textSize = 17f
            setTextColor(UiTheme.label(this@MainActivity))
            background = UiTheme.roundedStroke(this@MainActivity,
                UiTheme.surface(this@MainActivity), 22,
                UiTheme.hairline(this@MainActivity))
            setPadding(dp(16), dp(10), dp(16), dp(10))
            minWidth = (dp(70) + dp(dur * 8)).coerceAtMost(dp(300))
            setOnClickListener { togglePlay(wavPath, this) }
        }
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(bar)
            if (text.isNotBlank()) {
                addView(TextView(this@MainActivity).apply {
                    this.text = text
                    textSize = 13f
                    setTextColor(UiTheme.label2(this@MainActivity))
                    setPadding(dp(16), dp(6), dp(8), 0)
                    maxWidth = (resources.displayMetrics.widthPixels * 0.75).toInt()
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
        bar.text = bar.text.toString().replace("▶", "⏸")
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

    private fun endCall() {
        stopService(Intent(this, VoiceService::class.java))
        inCall = false
        avatarBox.visibility = View.GONE
        hangBtn.visibility = View.GONE
        callBtn.visibility = View.VISIBLE
        callBtn.text = "开始通话"
        callBtn.background = roundBg(UiTheme.accentFill(this))
        statusView.text = "已挂断"
    }

    private fun fetchTokenAndStart() {
        val prefs = getSharedPreferences("eva_prefs", MODE_PRIVATE)
        val base = (prefs.getString("base_url", "ws://127.0.0.1:8000") ?: "")
            .trim().trimEnd('/')
        val userId = (prefs.getString("user_id", "u1") ?: "u1").trim()
        if (!base.startsWith("ws://") && !base.startsWith("wss://")) {
            Toast.makeText(this, "后端地址不对，去右上角设置里改", Toast.LENGTH_SHORT).show()
            return
        }
        statusView.text = "正在换取令牌…"
        val httpBase = base.replaceFirst("ws://", "http://").replaceFirst("wss://", "https://")
        val invite = (prefs.getString("invite_code", "") ?: "").trim()
        val bodyJson = JSONObject().put("user_id", userId)
        if (invite.isNotEmpty()) bodyJson.put("invite_code", invite)
        val body = bodyJson
            .toString().toRequestBody("application/json".toMediaType())
        val req = Request.Builder().url("$httpBase/auth/token").post(body).build()
        OkHttpClient().newCall(req).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                runOnUiThread {
                    statusView.text = "换票失败：${e.message}（确认后端已启动、地址可达）"
                }
            }

            override fun onResponse(call: Call, response: Response) {
                val respJson = JSONObject(response.body?.string().orEmpty())
                val token = respJson.optString("token")
                val detail = respJson.optString("detail")
                runOnUiThread {
                    if (token.isEmpty()) {
                        statusView.text = if (detail.isNotEmpty()) "换票失败：$detail"
                            else "换票失败：后端没返回 token"
                        return@runOnUiThread
                    }
                    val intent = Intent(this@MainActivity, VoiceService::class.java).apply {
                        putExtra(VoiceService.EXTRA_TOKEN, token)
                        putExtra(VoiceService.EXTRA_BASE_URL, base)
                    }
                    if (Build.VERSION.SDK_INT >= 26) startForegroundService(intent)
                    else startService(intent)
                    inCall = true
                    micOn = true
                    callBtn.visibility = View.GONE
                    hangBtn.visibility = View.VISIBLE
                    showAvatar()
                    statusView.text = "通话中 · 麦克风开"
                }
            }
        })
    }

    /** JS 形象层加载完模型后回调，之后才往里推表情/音量。 */
    inner class AvatarBridge {
        @JavascriptInterface
        fun onModelReady() {
            runOnUiThread { avatarReady = true }
        }
    }

    /** 模型文件不打包进 APK（太大）：从本地缓存目录供数，没下好先回 404。 */
    inner class ModelPathHandler : WebViewAssetLoader.PathHandler {
        override fun handle(path: String): WebResourceResponse? {
            val f = File(filesDir, "avatar/model.vrm")
            if (!f.exists()) return WebResourceResponse(
                "text/plain", null, 404, "Not Found", null, null)
            return WebResourceResponse("model/gltf-binary", null, FileInputStream(f))
        }
    }

    /**
     * 通话开始时显示形象层：WebView 到这时才创建（懒加载），
     * 任何异常都只禁用形象、通话照常，绝不让形象层把 App 带崩。
     */
    private fun showAvatar() {
        if (avatarBroken) return
        if (avatarView == null) {
            try {
                val assetLoader = WebViewAssetLoader.Builder()
                    .addPathHandler("/assets/avatar/model.vrm", ModelPathHandler())
                    .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(this))
                    .build()
                val wv = WebView(this).apply {
                    settings.javaScriptEnabled = true
                    setBackgroundColor(Color.TRANSPARENT)
                    webViewClient = object : WebViewClient() {
                        override fun shouldInterceptRequest(
                            view: WebView, request: WebResourceRequest
                        ): WebResourceResponse? =
                            assetLoader.shouldInterceptRequest(request.url)
                    }
                    addJavascriptInterface(AvatarBridge(), "AndroidBridge")
                    loadUrl("https://appassets.androidplatform.net/assets/avatar/index.html")
                }
                avatarView = wv
                avatarBox.addView(wv, FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT,
                    FrameLayout.LayoutParams.MATCH_PARENT))
            } catch (t: Throwable) {
                avatarBroken = true
                avatarBox.visibility = View.GONE
                return
            }
        }
        avatarBox.visibility = View.VISIBLE
        ensureModel()
    }

    /** 模型没缓存时后台下载（设置里的 model_url 可换成 Eva 的专属模型）。 */
    private fun ensureModel() {
        val dir = File(filesDir, "avatar").apply { mkdirs() }
        val target = File(dir, "model.vrm")
        if (target.exists() && target.length() > 1_000_000) return
        val url = (getSharedPreferences("eva_prefs", MODE_PRIVATE)
            .getString("model_url", "") ?: "").trim().ifEmpty { MODEL_DEFAULT_URL }
        thread(name = "eva-model-dl") {
            try {
                val req = Request.Builder().url(url).build()
                OkHttpClient().newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) return@use
                    val tmp = File(dir, "model.vrm.tmp")
                    resp.body?.byteStream()?.use { input ->
                        tmp.outputStream().use { out -> input.copyTo(out) }
                    }
                    if (tmp.length() > 1_000_000 && tmp.renameTo(target)) {
                        runOnUiThread { avatarView?.let { v -> runCatching { v.reload() } } }
                    } else tmp.delete()
                }
            } catch (e: Exception) {
                // 下载失败不影响通话；形象页会自己重试并给出提示
            }
        }
    }
}
