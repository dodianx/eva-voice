package com.example.eva.voice

import android.annotation.SuppressLint
import android.media.*
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.util.Log
import java.util.concurrent.ConcurrentLinkedQueue
import kotlin.concurrent.thread
import kotlin.math.sqrt

/**
 * 音频引擎：麦克风采集（16kHz 上行）+ 语音播放（24kHz 下行）。
 * - 采集用 VOICE_COMMUNICATION 音源并开系统 AEC/降噪，外放时也能收音不啸叫
 * - 播放用独立线程从队列取 PCM 写 AudioTrack；收到 interrupt 立刻清队列停播
 * - 麦克风可随时开关：关时真正停掉并释放录音器（系统录音指示消失），
 *   上行改发本地生成的静音帧保活后端识别连接，不采集任何真实声音。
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

    @Volatile private var recorder: AudioRecord? = null
    private var player: AudioTrack? = null

    /** 播放音量回调（0..1，约每 120ms 一次）：供 3D 形象层做口型。 */
    @Volatile var onAmplitude: ((Float) -> Unit)? = null
    @Volatile private var running = false
    @Volatile var micEnabled: Boolean = true
        private set
    private val playQueue = ConcurrentLinkedQueue<ByteArray>()

    @SuppressLint("MissingPermission") // 调用方负责申请 RECORD_AUDIO
    fun start() {
        if (running) return
        running = true
        micEnabled = true
        recorder = newRecorder()
        recorder?.startRecording()

        // ---------- 上行：麦克风开时发真实帧，关时发静音帧 ----------
        thread(name = "eva-mic") {
            val frame = ByteArray(UP_RATE * 2 * FRAME_MS / 1000)
            val silence = ByteArray(frame.size)
            while (running) {
                val rec = recorder
                if (micEnabled && rec != null) {
                    val n = try { rec.read(frame, 0, frame.size) } catch (_: Exception) { -1 }
                    if (n > 0) onMicFrame(frame.copyOf(n))
                    else Thread.sleep(10)
                } else {
                    onMicFrame(silence)  // 保活帧：后端 VAD/ASR 需要持续有帧
                    Thread.sleep(FRAME_MS.toLong())
                }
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
                if (chunk != null) {
                    // 分片写：每 ~120ms 算一次播放音量，推给形象层做口型
                    var off = 0
                    while (off < chunk.size) {
                        val n = minOf(5760, chunk.size - off)
                        track.write(chunk, off, n)
                        onAmplitude?.let { cb ->
                            var sum = 0.0
                            var i = off
                            while (i + 1 < off + n) {
                                val s = (chunk[i].toInt() and 0xff) or
                                    ((chunk[i + 1].toInt() and 0xff) shl 8)
                                val v = s.toShort().toDouble()
                                sum += v * v
                                i += 2
                            }
                            val rms = sqrt(sum / (n / 2)) / 32768.0
                            cb((rms * 3.0).coerceIn(0.0, 1.0).toFloat())
                        }
                        off += n
                    }
                }
                else Thread.sleep(10)
            }
        }
        Log.i(TAG, "started")
    }

    @SuppressLint("MissingPermission")
    private fun newRecorder(): AudioRecord {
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
        return rec
    }

    /** 开/关麦克风。关：停掉并释放录音器（真关）；开：重建录音器继续采集。播放不受影响。 */
    @SuppressLint("MissingPermission")
    fun setMicEnabled(on: Boolean) {
        if (!running || on == micEnabled) return
        micEnabled = on
        if (on) {
            val rec = newRecorder()
            recorder = rec
            try { rec.startRecording() } catch (_: Exception) {}
        } else {
            val rec = recorder
            recorder = null
            try { rec?.stop(); rec?.release() } catch (_: Exception) {}
        }
        Log.i(TAG, "mic enabled=$on")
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
