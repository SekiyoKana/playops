package com.playops.link

import android.accessibilityservice.AccessibilityService
import android.graphics.Bitmap
import android.util.Base64
import android.view.Display
import java.io.ByteArrayOutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.max
import kotlin.math.roundToInt

/** Loaded only on Android 11+; keeps API 30 classes out of the API 26 class path. */
object Api30Screenshot {
    fun capture(service: LinkAccessibilityService): LinkAccessibilityService.Screenshot {
        val latch = CountDownLatch(1)
        var shot: LinkAccessibilityService.Screenshot? = null
        var failure: Throwable? = null

        val callback = object : AccessibilityService.TakeScreenshotCallback {
            override fun onSuccess(result: AccessibilityService.ScreenshotResult) {
                val buffer = result.hardwareBuffer
                try {
                    val hardware = Bitmap.wrapHardwareBuffer(buffer, result.colorSpace)
                        ?: throw IllegalStateException("无法读取截图缓冲区")
                    val software = hardware.copy(Bitmap.Config.ARGB_8888, false)
                        ?: throw IllegalStateException("无法转换截图位图")
                    hardware.recycle()
                    val nativeWidth = software.width
                    val nativeHeight = software.height
                    val scaled = scaleDown(software)
                    if (scaled !== software) software.recycle()
                    val bytes = ByteArrayOutputStream()
                    try {
                        if (!scaled.compress(Bitmap.CompressFormat.PNG, 100, bytes)) {
                            throw IllegalStateException("PNG 编码失败")
                        }
                    } finally {
                        scaled.recycle()
                    }
                    shot = LinkAccessibilityService.Screenshot(
                        pngBase64 = Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP),
                        width = nativeWidth,
                        height = nativeHeight
                    )
                } catch (t: Throwable) {
                    failure = t
                } finally {
                    buffer.close()
                    latch.countDown()
                }
            }

            override fun onFailure(errorCode: Int) {
                failure = IllegalStateException("截图失败（错误码 $errorCode）")
                latch.countDown()
            }
        }

        try {
            service.takeScreenshot(Display.DEFAULT_DISPLAY, service.screenshotExecutor, callback)
        } catch (t: Throwable) {
            throw IllegalStateException("无法发起截图：${t.message}", t)
        }
        if (!latch.await(10, TimeUnit.SECONDS)) {
            throw IllegalStateException("截图超时")
        }
        failure?.let { throw it }
        return shot ?: throw IllegalStateException("截图返回为空")
    }

    private fun scaleDown(source: Bitmap): Bitmap {
        val longest = max(source.width, source.height)
        if (longest <= MAX_EDGE) return source
        val ratio = MAX_EDGE.toFloat() / longest
        return Bitmap.createScaledBitmap(
            source,
            max(1, (source.width * ratio).roundToInt()),
            max(1, (source.height * ratio).roundToInt()),
            true
        )
    }

    private const val MAX_EDGE = 1280
}
