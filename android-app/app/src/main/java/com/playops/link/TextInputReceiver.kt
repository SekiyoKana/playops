package com.playops.link

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Base64
import java.util.concurrent.atomic.AtomicBoolean

/** Fixed UTF-8 input endpoint restricted to the platform DUMP permission. */
class TextInputReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != "com.playops.link.INPUT_TEXT") return
        val service = LinkAccessibilityService.instance
        if (service == null || !busy.compareAndSet(false, true)) {
            resultData = "PLAYOPS_INPUT_UNAVAILABLE"
            return
        }
        val pending = goAsync()
        Thread({
            var started = false
            try {
                val kind = intent.getStringExtra("input_kind").orEmpty()
                require(kind in setOf("real_name", "identity_number"))
                val encoded = intent.getStringExtra("text_base64").orEmpty()
                require(encoded.length in 1..512)
                val text = String(Base64.decode(encoded, Base64.NO_WRAP), Charsets.UTF_8)
                require(TextInputSpec.valid(text, kind))
                started = true
                pending.setResultData(when (service.inputText(text, kind)) {
                    TextInputResult.APPLIED -> "PLAYOPS_INPUT_OK"
                    TextInputResult.NOT_APPLIED -> "PLAYOPS_INPUT_NOT_APPLIED"
                    TextInputResult.UNCERTAIN -> "PLAYOPS_INPUT_UNCERTAIN"
                })
            } catch (_: Throwable) {
                pending.setResultData(if (started) "PLAYOPS_INPUT_UNCERTAIN" else "PLAYOPS_INPUT_NOT_APPLIED")
            } finally {
                busy.set(false)
                pending.finish()
            }
        }, "adb-text-input").start()
    }

    companion object {
        private val busy = AtomicBoolean(false)
    }
}
