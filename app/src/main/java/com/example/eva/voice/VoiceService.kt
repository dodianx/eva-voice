package com.example.eva.voice

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream

/**
 * 通话前台服务：承载一通完整的语音通话，保证切后台/锁屏不中断。
 * 在这里把 VoiceRelayClient 与 AudioEngine 接起来：
 *   麦克风帧 -> client.sendAudio；client 音频 -> engine.enqueuePlayback；
 *   client 的 interrupt -> engine.interruptPlayback；emotion/state 转发给 UI 层。
 * 启动前需已申请 RECORD_AUDIO 权限；AndroidManifest 需声明
 * FOREGROUND_SERVICE + FOREGROUND_SERVICE_MICROPHONE 权限与本 service（foregroundServiceType="microphone"）。
 */
class VoiceService : Service() {

    private var engine: AudioEngine? = null
    private var client: VoiceRelayClient? = null

    // 当前这段回复的录音缓冲（PCM 24kHz）与文字稿，供 UI 生成语音条
    private val replyAudio = ByteArrayOutputStream()
    private val replyText = StringBuilder()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(NOTIF_ID, buildNotification())
        val token = intent?.getStringExtra(EXTRA_TOKEN).orEmpty()
        val baseUrl = intent?.getStringExtra(EXTRA_BASE_URL).orEmpty()

        val eng = AudioEngine(onMicFrame = { frame -> client?.sendAudio(frame) })
        eng.onAmplitude = { a -> amplitudeListener?.invoke(a) }
        engine = eng
        activeEngine = eng
        client = VoiceRelayClient(baseUrl, { token }, object : VoiceRelayClient.Listener {
            override fun onReady() { eng.start() }
            override fun onAudio(pcm24k: ByteArray) {
                eng.enqueuePlayback(pcm24k)
                synchronized(replyAudio) { replyAudio.write(pcm24k) }
            }
            override fun onInterrupt() {
                eng.interruptPlayback()
                finalizeReply()
            }
            override fun onEmotion(emotion: String) {
                emotionListener?.invoke(emotion)
            }
            override fun onState(state: String) {
                // 回复结束（回到 listening）或新回复开始（thinking）时结算语音条
                if (state == "listening" || state == "thinking") finalizeReply()
            }
            override fun onTranscript(role: String, text: String, final: Boolean) {
                if (role == "assistant") synchronized(replyText) { replyText.append(text) }
                transcriptListener?.invoke(role, text, final)
            }
            override fun onClosed(permanent: Boolean) {
                finalizeReply()
                if (permanent) stopSelf()
            }
        }).also { it.start() }
        activeClient = client
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        activeClient = null
        activeEngine = null
        client?.stop()
        engine?.stop()
        super.onDestroy()
    }

    /** 把缓冲中的一段回复写成 WAV 并通知 UI 生成语音条；缓冲为空则只清空。 */
    private fun finalizeReply() {
        val pcm: ByteArray
        val text: String
        synchronized(replyAudio) { pcm = replyAudio.toByteArray(); replyAudio.reset() }
        synchronized(replyText) { text = replyText.toString(); replyText.setLength(0) }
        if (pcm.size < 4800) return  // 不足 0.1 秒，不成条
        try {
            val dir = File(filesDir, "voices").apply { mkdirs() }
            val f = File(dir, "eva_reply_${System.currentTimeMillis()}.wav")
            FileOutputStream(f).use { it.write(wavBytes(pcm, 24000)) }
            chatListener?.invoke(text, f.absolutePath, pcm.size / 48000.0)
        } catch (e: Exception) {
            // 写文件失败不影响通话本体
        }
    }

    /** PCM16 单声道 -> 带 44 字节头的 WAV。 */
    private fun wavBytes(pcm: ByteArray, sampleRate: Int): ByteArray {
        val total = 44 + pcm.size
        val out = ByteArray(total)
        fun putStr(off: Int, v: String) { v.toByteArray(Charsets.US_ASCII).copyInto(out, off) }
        fun putInt(off: Int, v: Int) {
            out[off] = (v and 0xff).toByte(); out[off + 1] = ((v shr 8) and 0xff).toByte()
            out[off + 2] = ((v shr 16) and 0xff).toByte(); out[off + 3] = ((v shr 24) and 0xff).toByte()
        }
        fun putShort(off: Int, v: Int) {
            out[off] = (v and 0xff).toByte(); out[off + 1] = ((v shr 8) and 0xff).toByte()
        }
        putStr(0, "RIFF"); putInt(4, total - 8); putStr(8, "WAVE")
        putStr(12, "fmt "); putInt(16, 16); putShort(20, 1); putShort(22, 1)
        putInt(24, sampleRate); putInt(28, sampleRate * 2); putShort(32, 2); putShort(34, 16)
        putStr(36, "data"); putInt(40, pcm.size)
        pcm.copyInto(out, 44)
        return out
    }

    private fun buildNotification(): Notification {
        val channelId = "eva_voice_call"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(
                NotificationChannel(channelId, "语音通话", NotificationManager.IMPORTANCE_LOW))
        }
        return Notification.Builder(this, channelId)
            .setContentTitle("Eva 正在通话中")
            .setContentText("点击返回应用")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .build()
    }

    companion object {
        /** 当前通话的客户端（供 UI 层打字发送用），无通话时为 null。 */
        @Volatile var activeClient: VoiceRelayClient? = null

        /** 字幕回调：(role, text, final) -> UI 层上屏。 */
        @Volatile var transcriptListener: ((String, String, Boolean) -> Unit)? = null

        /** 整段回复回调：(文字稿, WAV 文件路径, 时长秒) -> UI 层生成语音条。 */
        @Volatile var chatListener: ((String, String, Double) -> Unit)? = null

        /** 情绪回调：后端 emotion 事件 -> 3D 形象层切换表情。 */
        @Volatile var emotionListener: ((String) -> Unit)? = null

        /** 播放音量回调：(0..1) -> 3D 形象层做口型。 */
        @Volatile var amplitudeListener: ((Float) -> Unit)? = null

        /** 当前通话的音频引擎（供 UI 开关麦克风）。 */
        @Volatile var activeEngine: AudioEngine? = null

        /** 开/关麦克风；未在通话中返回 false。 */
        fun setMicEnabled(on: Boolean): Boolean {
            val e = activeEngine ?: return false
            e.setMicEnabled(on)
            return true
        }

        /** 打字发送一条消息；未在通话中返回 false。 */
        fun sendTextInput(text: String): Boolean {
            val c = activeClient ?: return false
            c.sendTextInput(text)
            return true
        }

        private const val NOTIF_ID = 42
        const val EXTRA_TOKEN = "extra_token"
        const val EXTRA_BASE_URL = "extra_base_url"
    }
}
