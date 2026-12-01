package com.playops.link

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Handler
import android.os.HandlerThread
import android.util.Base64
import android.util.DisplayMetrics
import android.view.Display
import android.view.WindowManager
import java.io.ByteArrayOutputStream
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * MediaProjection screenshot fallback for Android 8–10, where
 * AccessibilityService.takeScreenshot (API 30) is unavailable.
 *
 * The virtual display is rebuilt when the physical display rotates; otherwise a phone that
 * starts in portrait and then opens a landscape game keeps returning a portrait, letterboxed
 * frame and the model's tap coordinates no longer match the game.
 */
class ScreenProjection(context: Context, resultCode: Int, data: Intent) {

    private val appContext = context.applicationContext
    private val projection: MediaProjection = appContext
        .getSystemService(MediaProjectionManager::class.java)
        .getMediaProjection(resultCode, data)
        ?: throw IllegalStateException("无法获取屏幕采集会话")

    private val thread = HandlerThread("playops-projection").apply { start() }
    private val handler = Handler(thread.looper)
    private val lock = Any()
    private val displayManager = appContext.getSystemService(DisplayManager::class.java)
    private var reader: ImageReader? = null
    private var display: VirtualDisplay? = null
    private var latest: Bitmap? = null
    private var stopped = false
    private var width = 0
    private var height = 0

    private val callback = object : MediaProjection.Callback() {
        override fun onStop() {
            release()
        }
    }

    private val displayListener = object : DisplayManager.DisplayListener {
        override fun onDisplayAdded(displayId: Int) = Unit
        override fun onDisplayRemoved(displayId: Int) = Unit
        override fun onDisplayChanged(displayId: Int) {
            if (displayId == Display.DEFAULT_DISPLAY) {
                // A rotation changes the real display size; rebuild before the next frame.
                runCatching { rebuildIfNeeded() }
            }
        }
    }

    init {
        projection.registerCallback(callback, handler)
        displayManager.registerDisplayListener(displayListener, handler)
        rebuildIfNeeded(force = true)
    }

    @Synchronized
    private fun currentSize(): Pair<Int, Int> {
        val wm = appContext.getSystemService(WindowManager::class.java)
        val metrics = DisplayMetrics()
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealMetrics(metrics)
        return metrics.widthPixels to metrics.heightPixels
    }

    private fun rebuildIfNeeded(force: Boolean = false) {
        if (stopped) return
        val (newWidth, newHeight) = currentSize()
        if (newWidth < 1 || newHeight < 1) return
        synchronized(lock) {
            if (stopped) return
            if (!force && newWidth == width && newHeight == height && reader != null) return
            val oldDisplay = display
            val oldReader = reader
            width = newWidth
            height = newHeight
            val newReader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
            newReader.setOnImageAvailableListener({ source -> consume(source) }, handler)
            val newDisplay = try {
                projection.createVirtualDisplay(
                    "playops-link", width, height,
                    appContext.resources.displayMetrics.densityDpi,
                    DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                    newReader.surface, null, handler
                )
            } catch (t: Throwable) {
                newReader.close()
                throw t
            }
            display = newDisplay
            reader = newReader
            latest?.recycle()
            latest = null
            oldDisplay?.release()
            oldReader?.close()
        }
    }

    fun capture(): LinkAccessibilityService.Screenshot {
        val deadline = System.currentTimeMillis() + 2_500
        var frame: Bitmap? = null
        while (frame == null) {
            synchronized(lock) { frame = latest?.copy(Bitmap.Config.ARGB_8888, false) }
            if (frame != null) break
            if (System.currentTimeMillis() > deadline) {
                throw IllegalStateException("屏幕采集暂时没有画面，请确认手机未锁屏后重试")
            }
            Thread.sleep(50)
        }
        val nativeWidth: Int
        val nativeHeight: Int
        synchronized(lock) {
            nativeWidth = width
            nativeHeight = height
        }
        val bitmap = frame ?: throw IllegalStateException("屏幕采集返回为空")
        val scaled = scaleDown(bitmap)
        if (scaled !== bitmap) bitmap.recycle()
        val bytes = ByteArrayOutputStream()
        try {
            if (!scaled.compress(Bitmap.CompressFormat.PNG, 100, bytes)) {
                throw IllegalStateException("PNG 编码失败")
            }
        } finally {
            scaled.recycle()
        }
        return LinkAccessibilityService.Screenshot(
            pngBase64 = Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP),
            width = nativeWidth,
            height = nativeHeight
        )
    }

    private fun consume(source: ImageReader) {
        if (stopped || source !== reader) return
        val image = try {
            source.acquireLatestImage()
        } catch (t: Throwable) {
            null
        } ?: return
        try {
            val plane = image.planes[0]
            val pixelStride = plane.pixelStride
            val rowStride = plane.rowStride
            val rowPadding = rowStride - pixelStride * width
            val padded = Bitmap.createBitmap(
                width + rowPadding / pixelStride, height, Bitmap.Config.ARGB_8888
            )
            padded.copyPixelsFromBuffer(plane.buffer)
            val cropped = Bitmap.createBitmap(padded, 0, 0, width, height)
            if (cropped !== padded) padded.recycle()
            synchronized(lock) {
                latest?.recycle()
                latest = cropped
            }
        } catch (t: Throwable) {
            // A dropped frame is fine; the next onImageAvailable retries.
        } finally {
            image.close()
        }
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

    fun release() {
        if (stopped) return
        stopped = true
        try { displayManager.unregisterDisplayListener(displayListener) } catch (_: Throwable) {}
        synchronized(lock) {
            try { display?.release() } catch (_: Throwable) {}
            display = null
            try { reader?.close() } catch (_: Throwable) {}
            reader = null
            latest?.recycle()
            latest = null
        }
        try { projection.unregisterCallback(callback) } catch (_: Throwable) {}
        try { projection.stop() } catch (_: Throwable) {}
        thread.quitSafely()
    }

    companion object {
        private const val MAX_EDGE = 1280
    }
}
