package com.example.eva.voice

import android.util.Log
import okhttp3.*
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.util.concurrent.TimeUnit
import kotlin.math.min
import kotlin.math.pow

/**
 * 后端语音中转 WebSocket 客户端（OkHttp）。
 * 协议与 backend/voice/app/session.py 对应：
 *  - 连接: wss://host/ws/call?token=<JWT>
 *  - 上行: 先发 {"type":"start",...}，之后持续发 PCM 16kHz 二进制帧（含静音帧不能停）
 *  - 下行: 二进制 = PCM 24kHz 语音；文本 = ready/state/interrupt/emotion/transcript/error
 * 断线自动重连（指数退避 1s→30s），重连后自动重发 start；GLM 侧是新会话，
 * 上下文靠后端记忆摘要注入衔接，所以重连对用户基本无感。
 */
class VoiceRelayClient(
    private val baseUrl: String,          // 如 "wss://api.example.com"
    private val tokenProvider: () -> String,  // 每次连接时取最新 JWT
    private val listener: Listener,
) {
    interface Listener {
        fun onReady()
        fun onAudio(pcm24k: ByteArray)
        fun onInterrupt()
        fun onEmotion(emotion: String)
        fun onState(state: String)
        fun onTranscript(role: String, text: String, final: Boolean)
        fun onClosed(permanent: Boolean)
    }

    private val client = OkHttpClient.Builder()
        .pingInterval(20, TimeUnit.SECONDS)
        .build()

    @Volatile private var ws: WebSocket? = null
    @Volatile private var stopped = false
    private var retryCount = 0

    fun start() {
        stopped = false
        connect()
    }

    fun stop() {
        stopped = true
        ws?.close(1000, "user hangup")
        ws = null
    }

    private fun connect() {
        val req = Request.Builder()
            .url("$baseUrl/ws/call?token=${tokenProvider()}")
            .build()
        ws = client.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                retryCount = 0
                webSocket.send("""{"type":"start","character_id":"eva"}""")
                Log.i(TAG, "connected")
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                listener.onAudio(bytes.toByteArray())
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                val j = JSONObject(text)
                when (j.optString("type")) {
                    "ready" -> listener.onReady()
                    "interrupt" -> listener.onInterrupt()
                    "emotion" -> listener.onEmotion(j.optString("emotion"))
                    "state" -> listener.onState(j.optString("state"))
                    "transcript" -> listener.onTranscript(
                        j.optString("role"), j.optString("text"), j.optBoolean("final"))
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                Log.w(TAG, "ws failure: ${t.message}")
                scheduleReconnect()
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                // 4401=鉴权失败（不重连，去刷新 token/重新登录）；4429=已有通话
                if (code == 4401 || code == 4429) {
                    listener.onClosed(permanent = true)
                } else if (!stopped) {
                    scheduleReconnect()
                }
            }
        })
    }

    private fun scheduleReconnect() {
        if (stopped) return
        val delayMs = min(30_000L, (1000L * 2.0.pow(retryCount)).toLong())
        retryCount++
        Log.i(TAG, "reconnect in ${delayMs}ms (attempt $retryCount)")
        Thread {
            Thread.sleep(delayMs)
            if (!stopped) connect()
        }.start()
    }

    /** 上行一帧麦克风 PCM（16kHz/16bit/单声道）。由 AudioEngine 的录音线程调用。 */
    fun sendAudio(pcm: ByteArray) {
        ws?.send(pcm.toByteString())
    }

    fun sendInterrupt() {
        ws?.send("""{"type":"interrupt"}""")
    }

    /** 打字聊天：发一条文本消息，后端跳过 ASR 直接回复（语音照常播）。 */
    fun sendTextInput(text: String) {
        val j = JSONObject().put("type", "text_input").put("text", text)
        ws?.send(j.toString())
    }

    companion object { private const val TAG = "VoiceRelay" }
}
