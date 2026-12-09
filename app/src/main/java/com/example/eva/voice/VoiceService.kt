package com.example.eva.voice

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder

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

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(NOTIF_ID, buildNotification())
        val token = intent?.getStringExtra(EXTRA_TOKEN).orEmpty()
        val baseUrl = intent?.getStringExtra(EXTRA_BASE_URL).orEmpty()

        val eng = AudioEngine(onMicFrame = { frame -> client?.sendAudio(frame) })
        engine = eng
        client = VoiceRelayClient(baseUrl, { token }, object : VoiceRelayClient.Listener {
            override fun onReady() { eng.start() }
            override fun onAudio(pcm24k: ByteArray) { eng.enqueuePlayback(pcm24k) }
            override fun onInterrupt() { eng.interruptPlayback() }
            override fun onEmotion(emotion: String) { /* TODO: 转发给 UI/数字人形象层 */ }
            override fun onState(state: String) { /* TODO: 更新 UI 状态（listening/thinking/speaking） */ }
            override fun onTranscript(role: String, text: String, final: Boolean) {
                transcriptListener?.invoke(role, text, final)
            }
            override fun onClosed(permanent: Boolean) { if (permanent) stopSelf() }
        }).also { it.start() }
        activeClient = client
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        activeClient = null
        client?.stop()
        engine?.stop()
        super.onDestroy()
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
