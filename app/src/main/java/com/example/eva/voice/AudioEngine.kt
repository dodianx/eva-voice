package com.example.eva.voice

import android.annotation.SuppressLint
import android.media.*
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.util.Log
import java.util.concurrent.ConcurrentLinkedQueue
import kotlin.concurrent.thread

/**
 * 音频引擎：麦克风采集（16kHz 上行）+ 语音播放（24kHz 下行）。
 * - 采集用 VOICE_COMMUNICATION 音源并开系统 AEC/降噪，外放时也能收音不啸叫
 * - 播放用独立线程从队列取 PCM 写 AudioTrack；收到 interrupt 立刻清队列停播
 */
class AudioEngine(
    private val onMicFrame: (ByteArray) -> Unit,
) {
    companion object {
        private const val TAG = "AudioEngine"
        const val UP_RATE = 16000
        const val DOWN_RATE = 24000
        private const val FRAME_MS = 40
    }

    private var recorder: AudioRecord? = null
    private var player: AudioTrack? = null
    @Volatile private var running = false
    private val playQueue = ConcurrentLinkedQueue<ByteArray>()

    @SuppressLint("MissingPermission") // 调用方负责申请 RECORD_AUDIO
    fun start() {
        if (running) return
        running = true

        // ---------- 上行：麦克风 ----------
        val recBuf = AudioRecord.getMinBufferSize(
            UP_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = AudioRecord(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            UP_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
            maxOf(recBuf, UP_RATE * 2 / 5))
        if (AcousticEchoCanceler.isAvailable()) {
            AcousticEchoCanceler.create(rec.audioSessionId)?.enabled = true
        }
        if (NoiseSuppressor.isAvailable()) {
            NoiseSuppressor.create(rec.audioSessionId)?.enabled = true
        }
        recorder = rec
        rec.startRecording()
        thread(name = "eva-mic") {
            val frame = ByteArray(UP_RATE * 2 * FRAME_MS / 1000)
            while (running) {
                val n = rec.read(frame, 0, frame.size)
                if (n > 0) onMicFrame(frame.copyOf(n))  // 持续发送，含静音帧（后端 VAD 需要）
            }
        }

        // ---------- 下行：播放 ----------
        val playBuf = AudioTrack.getMinBufferSize(
            DOWN_RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val track = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)  // 走扬声器外放；用 VOICE_COMMUNICATION 会被路由到听筒，拿远了听不见（2026-12-09 实测教训）
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build())
            .setAudioFormat(
                AudioFormat.Builder()
                    .setSampleRate(DOWN_RATE)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .build())
            .setBufferSizeInBytes(maxOf(playBuf, DOWN_RATE * 2 / 2))
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()
        player = track
        track.play()
        thread(name = "eva-play") {
            while (running) {
                val chunk = playQueue.poll()
                if (chunk != null) track.write(chunk, 0, chunk.size)
                else Thread.sleep(10)
            }
        }
        Log.i(TAG, "started")
    }

    /** 后端下行的语音帧（24kHz PCM） */
    fun enqueuePlayback(pcm24k: ByteArray) {
        playQueue.add(pcm24k)
    }

    /** 用户开口打断：立刻丢弃未播完的语音 */
    fun interruptPlayback() {
        playQueue.clear()
        player?.flush()
    }

    fun stop() {
        running = false
        try { recorder?.stop(); recorder?.release() } catch (_: Exception) {}
        try { player?.stop(); player?.release() } catch (_: Exception) {}
        recorder = null; player = null
        playQueue.clear()
    }
}
