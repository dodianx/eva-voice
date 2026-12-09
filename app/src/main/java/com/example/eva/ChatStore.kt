package com.example.eva

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** 一条本地聊天记录。kind: "text"（我的消息）/ "voice"（Eva 的语音条）。 */
data class ChatMsg(
    val role: String,        // "user" / "eva"
    val kind: String,        // "text" / "voice"
    val text: String,
    val wavPath: String = "",
    val seconds: Double = 0.0,
)

/** 聊天记录本地保存：filesDir/chat_history.json，关掉 App 再打开还在。 */
object ChatStore {
    private const val FILE = "chat_history.json"
    private const val MAX = 500

    private fun file(ctx: Context) = File(ctx.filesDir, FILE)

    fun voicesDir(ctx: Context): File = File(ctx.filesDir, "voices").apply { mkdirs() }

    fun load(ctx: Context): MutableList<ChatMsg> {
        val f = file(ctx)
        if (!f.exists()) return mutableListOf()
        return try {
            val arr = JSONArray(f.readText())
            MutableList(arr.length()) { i ->
                val o = arr.getJSONObject(i)
                ChatMsg(o.optString("role"), o.optString("kind"), o.optString("text"),
                        o.optString("wav"), o.optDouble("sec", 0.0))
            }
        } catch (e: Exception) {
            mutableListOf()
        }
    }

    fun append(ctx: Context, msg: ChatMsg) {
        val list = load(ctx)
        list.add(msg)
        save(ctx, list.takeLast(MAX))
    }

    private fun save(ctx: Context, list: List<ChatMsg>) {
        val arr = JSONArray()
        for (m in list) {
            arr.put(JSONObject()
                .put("role", m.role).put("kind", m.kind).put("text", m.text)
                .put("wav", m.wavPath).put("sec", m.seconds))
        }
        try { file(ctx).writeText(arr.toString()) } catch (_: Exception) {}
    }

    /** 清除本地缓存：聊天记录 + 全部语音条文件。 */
    fun clear(ctx: Context) {
        try { file(ctx).delete() } catch (_: Exception) {}
        try { voicesDir(ctx).listFiles()?.forEach { it.delete() } } catch (_: Exception) {}
    }
}
