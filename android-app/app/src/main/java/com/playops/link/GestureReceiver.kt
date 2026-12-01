package com.playops.link

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.DisplayMetrics
import android.view.WindowManager
import java.util.concurrent.atomic.AtomicBoolean

/** Fixed ADB gesture endpoint, restricted to callers holding the platform DUMP permission. */
class GestureReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != "com.playops.link.ACCELERATED_SWIPE") return
        val service = LinkAccessibilityService.instance
        if (service == null || !busy.compareAndSet(false, true)) {
            resultData = "PLAYOPS_GESTURE_UNAVAILABLE"
            return
        }
        val pending = goAsync()
        Thread({
            var started = false
            try {
                val x1 = intent.getIntExtra("x1", -1)
                val y1 = intent.getIntExtra("y1", -1)
                val x2 = intent.getIntExtra("x2", -1)
                val y2 = intent.getIntExtra("y2", -1)
                val duration = intent.getIntExtra("duration", 350)
                val acceleration = intent.getFloatExtra("acceleration", Float.NaN)
                val metrics = DisplayMetrics()
                @Suppress("DEPRECATION")
                context.getSystemService(WindowManager::class.java).defaultDisplay.getRealMetrics(metrics)
                require(x1 in 0 until metrics.widthPixels && x2 in 0 until metrics.widthPixels)
                require(y1 in 0 until metrics.heightPixels && y2 in 0 until metrics.heightPixels)
                require(duration in 50..5000 && acceleration.isFinite() && acceleration in -1f..1f)
                started = true
                val success = service.swipe(x1.toFloat(), y1.toFloat(), x2.toFloat(), y2.toFloat(), duration.toLong(), acceleration)
                pending.setResultData(if (success) "PLAYOPS_GESTURE_OK" else "PLAYOPS_GESTURE_FAILED")
            } catch (t: Throwable) {
                pending.setResultData(if (started) "PLAYOPS_GESTURE_FAILED" else "PLAYOPS_GESTURE_UNAVAILABLE")
            } finally {
                busy.set(false)
                pending.finish()
            }
        }, "adb-gesture").start()
    }

    companion object {
        private val busy = AtomicBoolean(false)
    }
}
