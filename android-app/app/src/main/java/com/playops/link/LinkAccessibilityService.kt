package com.playops.link

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.PathMeasure
import android.graphics.Rect
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.Bundle
import android.util.Base64
import android.view.Display
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * Single accessibility service that exposes screenshot and gesture primitives to [LinkService].
 * The system owns its lifecycle; [instance] is non-null only while the user has enabled it.
 */
class LinkAccessibilityService : AccessibilityService() {

    /**
     * [width]/[height] are always the native display pixel size (the coordinate space used by
     * tap/swipe). The PNG itself may be downscaled to 1280 px for transport.
     */
    data class Screenshot(val pngBase64: String, val width: Int, val height: Int)

    private val mainHandler = Handler(Looper.getMainLooper())
    internal val screenshotExecutor: ExecutorService = Executors.newSingleThreadExecutor()

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Window state changes are requested only to keep the active window fresh; no processing needed.
    }

    override fun onInterrupt() {
        // Nothing to interrupt: gestures are short-lived.
    }

    override fun onUnbind(intent: Intent?): Boolean {
        if (instance === this) instance = null
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        screenshotExecutor.shutdownNow()
        super.onDestroy()
    }

    /**
     * Android 11+ screenshot via AccessibilityService.takeScreenshot. The API 30-only
     * implementation lives in Api30Screenshot so this class still loads on Android 8–10.
     */
    fun captureScreenshot(): Screenshot {
        if (Build.VERSION.SDK_INT < 30) {
            throw IllegalStateException("Android 10 及以下需要允许屏幕采集")
        }
        return try {
            val method = Class.forName("com.playops.link.Api30Screenshot")
                .getMethod("capture", LinkAccessibilityService::class.java)
            method.invoke(null, this) as Screenshot
        } catch (t: Throwable) {
            val cause = t.cause ?: t
            throw IllegalStateException("截图失败：${cause.message ?: "未知错误"}", cause)
        }
    }

    /** Taps at the given screen coordinates. Returns true only when the gesture completed. */
    @Synchronized
    fun tap(x: Float, y: Float): Boolean {
        val path = Path().apply {
            moveTo(x, y)
            lineTo(x, y)
        }
        return dispatch(path, TAP_DURATION_MS)
    }

    @Synchronized
    fun inputText(text: String, inputKind: String = ""): TextInputResult {
        require(TextInputSpec.valid(text, inputKind)) { "文本输入格式无效" }
        return performOnMain(TextInputResult.UNCERTAIN) {
            val root = rootInActiveWindow ?: return@performOnMain TextInputResult.NOT_APPLIED
            val input = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            try {
                if (input == null || !input.isEditable || input.isPassword) return@performOnMain TextInputResult.NOT_APPLIED
                fun matches() = if (inputKind.isEmpty())
                    input.text?.toString()?.replace(Regex("[()\\s-]"), "") == text
                    else input.text?.toString() == text
                if (matches()) return@performOnMain TextInputResult.APPLIED
                val arguments = Bundle().apply {
                    putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
                }
                input.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, arguments)
                // Read only after sending once; never repeat text entry after a lost acknowledgement.
                repeat(3) {
                    if (input.refresh() && matches()) return@performOnMain TextInputResult.APPLIED
                }
                TextInputResult.UNCERTAIN
            } finally {
                input?.recycle()
                root.recycle()
            }
        }
    }

    /** Continued strokes retain one pointer while varying the distance per time interval. */
    @Synchronized
    fun swipe(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long, acceleration: Float = 0f): Boolean {
        require(acceleration.isFinite() && acceleration in -1f..1f) { "滑动加速度无效" }
        val duration = durationMs.coerceIn(MIN_SWIPE_MS, MAX_SWIPE_MS)
        if (acceleration != 0f) {
            val segments = SwipeProfile.segments(x1, y1, x2, y2, duration, acceleration)
            var previous: GestureDescription.StrokeDescription? = null
            val strokes = segments.mapIndexed { index, segment ->
                val path = Path().apply {
                    moveTo(segment.x1, segment.y1)
                    lineTo(segment.x2, segment.y2)
                }
                val willContinue = index < segments.lastIndex
                val stroke = previous?.continueStroke(path, 0, segment.durationMs, willContinue)
                    ?: GestureDescription.StrokeDescription(path, 0, segment.durationMs, willContinue)
                previous = stroke
                stroke
            }
            return dispatch(strokes)
        }
        val path = Path().apply {
            moveTo(x1, y1)
            lineTo(x2, y2)
        }
        return dispatch(path, duration)
    }

    fun back(): Boolean = performOnMain { performGlobalAction(GLOBAL_ACTION_BACK) }

    fun home(): Boolean = performOnMain {
        if (performGlobalAction(GLOBAL_ACTION_HOME)) {
            true
        } else {
            // Some OEM launchers reject the global action; fall back to the launcher intent.
            try {
                startActivity(Intent(Intent.ACTION_MAIN).apply {
                    addCategory(Intent.CATEGORY_HOME)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                })
                true
            } catch (t: Throwable) {
                false
            }
        }
    }

    fun clickableNodes(limit: Int = 80): JSONArray {
        val result = JSONArray()
        val collect = {
            val root = rootInActiveWindow
            fun visit(node: AccessibilityNodeInfo?, depth: Int) {
            if (node == null || depth > 32 || result.length() >= limit) return
            if (node.isClickable || node.isEditable) {
                val bounds = Rect()
                node.getBoundsInScreen(bounds)
                if (bounds.width() > 0 && bounds.height() > 0) {
                    result.put(JSONObject()
                        .put("text", if (node.isPassword) "[受保护输入框]" else (node.text ?: node.contentDescription ?: "").toString().take(120))
                        .put("class_name", node.className?.toString()?.take(120) ?: "")
                        .put("resource_id", node.viewIdResourceName?.take(160) ?: "")
                        .put("bounds", JSONArray().put(bounds.left).put(bounds.top).put(bounds.right).put(bounds.bottom))
                        .put("clickable", true)
                        .put("editable", node.isEditable)
                        .put("focused", node.isFocused)
                        .put("password", node.isPassword))
                }
            }
            for (index in 0 until node.childCount) {
                if (result.length() >= limit) break
                val child = node.getChild(index) ?: continue
                visit(child, depth + 1)
                child.recycle()
            }
            }
            if (root != null) {
                visit(root, 0)
                root.recycle()
            }
        }
        if (Looper.myLooper() == Looper.getMainLooper()) collect()
        else {
            val latch = CountDownLatch(1)
            mainHandler.post { try { collect() } finally { latch.countDown() } }
            latch.await(2, TimeUnit.SECONDS)
        }
        return result
    }

    /** Package of the window currently in front, or "" when unavailable. */
    fun currentForegroundPackage(): String {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            return rootInActiveWindow?.packageName?.toString().orEmpty()
        }
        var pkg = ""
        val latch = CountDownLatch(1)
        mainHandler.post {
            pkg = rootInActiveWindow?.packageName?.toString().orEmpty()
            latch.countDown()
        }
        latch.await(2, TimeUnit.SECONDS)
        return pkg
    }

    private fun dispatch(path: Path, durationMs: Long): Boolean {
        return dispatch(listOf(GestureDescription.StrokeDescription(path, 0, durationMs)))
    }

    private fun dispatch(strokes: List<GestureDescription.StrokeDescription>): Boolean {
        val latch = CountDownLatch(1)
        val completed = AtomicBoolean(false)
        val aborted = AtomicBoolean(false)
        fun dispatchStroke(index: Int) {
            if (aborted.get()) return
            val stroke = strokes[index]
            val callback = object : AccessibilityService.GestureResultCallback() {
                override fun onCompleted(gestureDescription: GestureDescription?) {
                    if (aborted.get()) {
                        if (index < strokes.lastIndex) {
                            // Release a continued pointer if the command timed out.
                            val measure = PathMeasure(stroke.path, false)
                            val point = FloatArray(2)
                            if (measure.getPosTan(measure.length, point, null)) {
                                val release = Path().apply { moveTo(point[0], point[1]) }
                                runCatching { dispatchGesture(GestureDescription.Builder()
                                    .addStroke(stroke.continueStroke(release, 0, 1, false)).build(), null, null) }
                            }
                        }
                        return
                    }
                    if (index < strokes.lastIndex) dispatchStroke(index+1)
                    else {
                        completed.set(true)
                        latch.countDown()
                    }
                }

                override fun onCancelled(gestureDescription: GestureDescription?) {
                    latch.countDown()
                }
            }
            val gesture = GestureDescription.Builder().addStroke(stroke).build()
            val dispatched = try {
                dispatchGesture(gesture, callback, null)
            } catch (t: Throwable) {
                false
            }
            if (!dispatched) latch.countDown()
        }
        mainHandler.post { dispatchStroke(0) }
        val success = latch.await(GESTURE_TIMEOUT_MS, TimeUnit.MILLISECONDS) && completed.get()
        aborted.set(true)
        return success
    }

    private fun performOnMain(action: () -> Boolean): Boolean {
        return performOnMain(false, action)
    }

    private fun <T> performOnMain(fallback: T, action: () -> T): T {
        if (Looper.myLooper() == Looper.getMainLooper()) return action()
        var result = fallback
        val latch = CountDownLatch(1)
        mainHandler.post {
            result = try {
                action()
            } catch (t: Throwable) {
                fallback
            }
            latch.countDown()
        }
        return if (latch.await(2, TimeUnit.SECONDS)) result else fallback
    }

    companion object {
        private const val MAX_EDGE = 1280
        private const val TAP_DURATION_MS = 50L
        private const val MIN_SWIPE_MS = 50L
        private const val MAX_SWIPE_MS = 5000L
        private const val GESTURE_TIMEOUT_MS = 8000L

        @Volatile
        var instance: LinkAccessibilityService? = null
            internal set
    }
}
