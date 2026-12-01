package com.playops.link

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Rect
import android.graphics.drawable.Icon
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.Base64
import android.util.Log
import android.view.WindowManager
import androidx.core.content.FileProvider
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Foreground service that keeps an outbound WebSocket to the PLAYOPS workbench.
 * All commands are executed against [LinkAccessibilityService]; no shell or arbitrary code.
 */
class LinkService : Service() {

    private val handler = Handler(Looper.getMainLooper())
    private val commandExecutor = Executors.newSingleThreadExecutor()

    private lateinit var prefs: SharedPreferences
    private lateinit var client: OkHttpClient

    @Volatile
    private var started = false

    /** Set when this session must send `pair` instead of `auth` (first pairing or re-pairing). */
    @Volatile
    private var forcePair = false

    /** Set after an auth/pairing rejection; suppresses reconnect spam until the user acts. */
    @Volatile
    private var authBlocked = false

    private var reconnectAttempt = 0
    private var host = ""
    private var port = DEFAULT_PORT
    private var pairingCode = ""

    @Volatile
    private var webSocket: WebSocket? = null

    private var projection: ScreenProjection? = null
    private var projectionResultCode = Int.MIN_VALUE
    private var projectionData: Intent? = null

    private val reconnectRunnable = Runnable {
        if (started && !authBlocked) connect()
    }

    override fun onCreate() {
        super.onCreate()
        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
        client = OkHttpClient.Builder()
            .pingInterval(PING_SECONDS, TimeUnit.SECONDS)
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.MILLISECONDS)
            .build()
        createNotificationChannel()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            shutdown()
            return START_NOT_STICKY
        }

        if (intent?.action == ACTION_START) {
            started = true
            prefs.edit().putBoolean(KEY_WANT_RUNNING, true).apply()

            host = normalizeHost(intent.getStringExtra(EXTRA_HOST).orEmpty())
            port = intent.getIntExtra(EXTRA_PORT, prefs.getInt(KEY_PORT, DEFAULT_PORT))
            pairingCode = intent.getStringExtra(EXTRA_CODE).orEmpty().trim()
            projectionResultCode = intent.getIntExtra(EXTRA_RESULT_CODE, Int.MIN_VALUE)
            projectionData = intent.getParcelableExtra(EXTRA_RESULT_DATA)

            prefs.edit().putString(KEY_HOST, host).putInt(KEY_PORT, port).apply()

            val savedToken = prefs.getString(KEY_TOKEN, "").orEmpty()
            val tokenInvalid = prefs.getBoolean(KEY_TOKEN_INVALID, false)
            if (pairingCode.length == 6) {
                // An explicit code means the user wants to pair (or re-pair).
                // Keep the invalid-token flag until the server confirms a fresh token.
                forcePair = savedToken.isEmpty() || tokenInvalid
                authBlocked = false
            } else {
                forcePair = false
                authBlocked = tokenInvalid
            }
        } else {
            // START_STICKY restart with a null intent: recover from persisted settings.
            started = prefs.getBoolean(KEY_WANT_RUNNING, false)
            if (!started) {
                stopSelf()
                return START_NOT_STICKY
            }
            host = prefs.getString(KEY_HOST, "").orEmpty()
            port = prefs.getInt(KEY_PORT, DEFAULT_PORT)
            pairingCode = ""
            forcePair = false
            authBlocked = prefs.getBoolean(KEY_TOKEN_INVALID, false)
        }

        val notification = buildNotification("正在连接 $host:$port")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            var types = ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            if (projectionData != null) {
                types = types or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
            }
            startForeground(NOTIFICATION_ID, notification, types)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
        if (projectionData != null && projectionResultCode != Int.MIN_VALUE) {
            startProjection(projectionResultCode, projectionData!!)
        }
        LinkState.running = true
        LinkState.connected = false
        LinkState.paired = false
        LinkState.statusText = "正在连接 $host:$port"
        LinkState.lastError = null
        LinkState.tokenInvalid = prefs.getBoolean(KEY_TOKEN_INVALID, false)

        if (host.isEmpty()) {
            failAndStop("未配置工作台地址")
            return START_NOT_STICKY
        }
        if (authBlocked) {
            LinkState.statusText = "令牌已失效，需要重新配对"
            LinkState.lastError = "令牌已失效，请输入 6 位配对码重新配对"
            updateNotification()
            return START_STICKY
        }
        if (prefs.getString(KEY_TOKEN, "").orEmpty().isEmpty() && pairingCode.length != 6 && !forcePair) {
            LinkState.statusText = "缺少配对码"
            LinkState.lastError = "请先在应用中输入 6 位配对码"
            updateNotification()
            return START_STICKY
        }

        connect()
        return START_STICKY
    }

    /** Android 15+ limits dataSync foreground services; stop cleanly instead of being killed. */
    override fun onTimeout(startId: Int, fgsType: Int) {
        shutdown()
        LinkState.statusText = "已停止：系统前台服务时限"
        LinkState.lastError = "Android 15 数据同步前台服务已超时，请重新打开应用"
    }

    override fun onDestroy() {
        started = false
        handler.removeCallbacksAndMessages(null)
        webSocket?.close(1000, "service destroyed")
        webSocket = null
        projection?.release()
        projection = null
        commandExecutor.shutdownNow()
        LinkState.running = false
        LinkState.connected = false
        LinkState.paired = false
        LinkState.statusText = "已停止"
        super.onDestroy()
    }

    private fun shutdown() {
        started = false
        prefs.edit().putBoolean(KEY_WANT_RUNNING, false).apply()
        handler.removeCallbacksAndMessages(null)
        webSocket?.close(1000, "stopped by user")
        webSocket = null
        projection?.release()
        projection = null
        LinkState.running = false
        LinkState.connected = false
        LinkState.paired = false
        LinkState.statusText = "已停止"
        getSystemService(NotificationManager::class.java).cancel(NOTIFICATION_ID)
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun failAndStop(message: String) {
        LinkState.lastError = message
        LinkState.statusText = message
        LinkState.running = false
        started = false
        prefs.edit().putBoolean(KEY_WANT_RUNNING, false).apply()
        handler.removeCallbacksAndMessages(null)
        webSocket?.close(1000, "configuration error")
        webSocket = null
        updateNotification()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun connect() {
        if (!started || authBlocked) return
        handler.removeCallbacks(reconnectRunnable)
        // Detach the old socket first so its late callbacks cannot schedule a duplicate reconnect.
        val previous = webSocket
        webSocket = null
        previous?.cancel()

        LinkState.statusText = "连接中 $host:$port"
        LinkState.connected = false
        updateNotification()

        val request = try {
            Request.Builder().url(webSocketUrl()).build()
        } catch (t: Throwable) {
            handleDisconnect("地址无效：${t.message}")
            return
        }

        try {
            webSocket = client.newWebSocket(request, socketListener)
        } catch (t: Throwable) {
            handleDisconnect(t.message ?: "无法建立连接")
        }
    }

    private fun webSocketUrl(): String {
        val normalized = if (host.contains(':') && !host.startsWith("[")) "[$host]" else host
        return "ws://$normalized:$port/link"
    }

    private val socketListener = object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            if (webSocket !== this@LinkService.webSocket) {
                webSocket.close(1000, "stale socket")
                return
            }
            reconnectAttempt = 0
            LinkState.connected = true
            LinkState.lastError = null

            val token = prefs.getString(KEY_TOKEN, "").orEmpty()
            val tokenInvalid = prefs.getBoolean(KEY_TOKEN_INVALID, false)
            val usePair = forcePair || token.isEmpty() || tokenInvalid

            if (usePair) {
                if (pairingCode.length == 6) {
                    LinkState.statusText = "已连接，正在配对…"
                    updateNotification()
                    sendPair()
                } else {
                    authBlocked = true
                    LinkState.statusText = "缺少配对码"
                    LinkState.lastError = "请输入 6 位配对码后重新连接"
                    updateNotification()
                    webSocket.close(1000, "pairing code required")
                }
            } else {
                LinkState.statusText = "已连接，正在认证…"
                updateNotification()
                sendJson(JSONObject().put("type", "auth").put("token", token).put("device", deviceInfo()))
            }
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            if (webSocket !== this@LinkService.webSocket) return
            try {
                handleMessage(text)
            } catch (t: Throwable) {
                Log.w(TAG, "无法处理服务器消息", t)
                LinkState.lastError = "无法解析服务器消息"
                updateNotification()
            }
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(1000, null)
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            if (webSocket !== this@LinkService.webSocket) return
            handleDisconnect("连接已关闭（$code）")
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            if (webSocket !== this@LinkService.webSocket) return
            Log.w(TAG, "WebSocket 失败：${t.message}")
            handleDisconnect(t.message ?: "连接失败")
        }
    }

    private fun handleMessage(text: String) {
        val message = JSONObject(text)
        when (message.optString("type")) {
            "paired" -> {
                val token = message.optString("token")
                if (token.isNotEmpty()) {
                    prefs.edit()
                        .putString(KEY_TOKEN, token)
                        .putBoolean(KEY_TOKEN_INVALID, false)
                        .apply()
                }
                forcePair = false
                authBlocked = false
                LinkState.paired = true
                LinkState.connected = true
                LinkState.tokenInvalid = false
                LinkState.lastError = null
                val deviceId = message.optString("device_id")
                LinkState.statusText =
                    if (deviceId.isNotEmpty()) "已配对：$deviceId" else "已配对"
                updateNotification()
            }

            "welcome" -> {
                authBlocked = false
                LinkState.paired = true
                LinkState.connected = true
                LinkState.tokenInvalid = false
                LinkState.lastError = null
                LinkState.statusText = "已连接（已认证）"
                updateNotification()
            }

            "error" -> {
                val error = message.optString("error").ifEmpty { "服务器返回错误" }
                LinkState.lastError = error
                val hasToken = prefs.getString(KEY_TOKEN, "").orEmpty().isNotEmpty()
                if (looksLikeAuthError(error) && hasToken && !forcePair) {
                    prefs.edit().putBoolean(KEY_TOKEN_INVALID, true).apply()
                    LinkState.tokenInvalid = true
                    authBlocked = true
                    LinkState.paired = false
                    LinkState.statusText = "令牌已失效，需要重新配对"
                    handler.removeCallbacks(reconnectRunnable)
                } else if (!hasToken || forcePair) {
                    authBlocked = true
                    LinkState.paired = false
                    LinkState.statusText = "配对失败：$error"
                    handler.removeCallbacks(reconnectRunnable)
                } else {
                    LinkState.statusText = "服务器错误：$error"
                }
                updateNotification()
            }

            "command" -> handleCommand(message)

            else -> Log.w(TAG, "未知消息类型：${message.optString("type")}")
        }
    }

    private fun deviceInfo(): JSONObject {
        val metrics = android.util.DisplayMetrics()
        @Suppress("DEPRECATION")
        getSystemService(WindowManager::class.java).defaultDisplay.getRealMetrics(metrics)
        val bounds = Rect(0, 0, metrics.widthPixels, metrics.heightPixels)
        val capabilities = JSONArray()
            .put("screenshot")
            .put("gesture")
            .put("input_text")
            .put("identity_input")
            .put("swipe_acceleration")
            .put("back")
            .put("home")
            .put("launch")
            .put("apps")
            .put("foreground")
            .put("update")
        val packageInfo = packageManager.getPackageInfo(packageName, 0)
        val versionCode = if (Build.VERSION.SDK_INT >= 28) packageInfo.longVersionCode.toInt() else packageInfo.versionCode

        return JSONObject()
            .put("id", deviceId())
            .put("name", "${Build.MANUFACTURER} ${Build.MODEL}".trim())
            .put("model", Build.MODEL)
            .put("android", Build.VERSION.RELEASE)
            .put("width", bounds.width())
            .put("height", bounds.height())
            .put("versionCode", versionCode)
            .put("versionName", packageInfo.versionName ?: "")
            .put("capabilities", capabilities)

    }

    private fun sendPair() {
        sendJson(JSONObject().put("type", "pair").put("code", pairingCode).put("device", deviceInfo()))
    }

    private fun installUpdate(id: Long, command: JSONObject) {
        try {
            val version = command.optInt("versionCode", 0)
            val info = packageManager.getPackageInfo(packageName, 0)
            val current = if (Build.VERSION.SDK_INT >= 28) info.longVersionCode.toInt() else info.versionCode
            if (version <= current) {
                sendResult(id, true) { put("message", "已是最新版本") }
                return
            }
            val encoded = command.optString("apk")
            if (encoded.isBlank()) {
                sendResult(id, false, "更新包为空")
                return
            }
            val file = File(cacheDir, "playops-update-$version.apk")
            file.writeBytes(Base64.decode(encoded, Base64.DEFAULT))
            val uri: Uri = FileProvider.getUriForFile(
                this@LinkService, "$packageName.fileprovider", file
            )
            val intent = Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            startActivity(intent)
            sendResult(id, true) {
                put("message", "已打开安装程序，请在手机上确认安装")
                put("versionCode", version)
            }
        } catch (t: Throwable) {
            Log.w(TAG, "应用更新失败", t)
            sendResult(id, false, t.message ?: "应用更新失败")
        }
    }

    private fun handleCommand(command: JSONObject) {
        val id = command.optLong("id", -1L)
        val action = command.optString("action")
        if (id < 0L) {
            Log.w(TAG, "命令缺少有效 id")
            return
        }

        // Updating must work even when accessibility is temporarily off.
        if (action == "update") {
            commandExecutor.execute { installUpdate(id, command) }
            return
        }

        val accessibility = LinkAccessibilityService.instance
        if (accessibility == null) {
            sendResult(id, false, "无障碍服务未开启，请先在系统设置中启用 PLAYOPS Link")
            return
        }

        commandExecutor.execute {
            try {
                when (action) {
                    "screenshot" -> {
                        val shot = if (Build.VERSION.SDK_INT >= 30) {
                            try {
                                accessibility.captureScreenshot()
                            } catch (t: Throwable) {
                                projection?.capture() ?: throw t
                            }
                        } else {
                            projection?.capture() ?: throw IllegalStateException(
                                "Android 10 及以下需要允许屏幕采集：请重新连接并在系统弹窗中允许"
                            )
                        }
                        val foreground = runCatching {
                            accessibility.currentForegroundPackage()
                        }.getOrDefault("")
                        sendResult(id, true) {
                            put("png", shot.pngBase64)
                            put("width", shot.width)
                            put("height", shot.height)
                            put("foreground", foreground)
                        }
                    }

                    "tap" -> {
                        val x = requiredFloat(command, "x")
                        val y = requiredFloat(command, "y")
                        if (accessibility.tap(x, y)) {
                            sendResult(id, true)
                        } else {
                            sendResult(id, false, "点击未完成")
                        }
                    }

                    "input_text" -> {
                        val text = command.optString("text", "")
                        val kind = command.optString("input_kind", "")
                        when (accessibility.inputText(text, kind)) {
                            TextInputResult.APPLIED -> sendResult(id, true)
                            TextInputResult.NOT_APPLIED -> sendResult(id, false, "文本未填写，请先聚焦非密码输入框")
                            TextInputResult.UNCERTAIN -> sendResult(id, false, "文本输入结果未确认，请在设备中核实后继续")
                        }
                    }

                    "swipe" -> {
                        val x1 = requiredFloat(command, "x1")
                        val y1 = requiredFloat(command, "y1")
                        val x2 = requiredFloat(command, "x2")
                        val y2 = requiredFloat(command, "y2")
                        val duration = command.optLong("duration", 300L)
                        val acceleration = if (command.has("acceleration")) requiredFloat(command, "acceleration") else 0f
                        require(acceleration in -1f..1f) { "滑动加速度必须在 -1 到 1 之间" }
                        if (accessibility.swipe(x1, y1, x2, y2, duration, acceleration)) {
                            sendResult(id, true)
                        } else {
                            sendResult(id, false, "滑动未完成")
                        }
                    }

                    "back" -> {
                        if (accessibility.back()) {
                            sendResult(id, true)
                        } else {
                            sendResult(id, false, "返回操作失败")
                        }
                    }

                    "home" -> {
                        if (accessibility.home()) {
                            sendResult(id, true)
                        } else {
                            sendResult(id, false, "回到桌面失败")
                        }
                    }

                    "launch" -> {
                        val pkg = command.optString("package").trim()
                        if (pkg.isEmpty()) throw IllegalArgumentException("缺少 package")
                        launchPackage(pkg)
                        sendResult(id, true)
                    }

                    "apps" -> {
                        val packages = thirdPartyPackages()
                        sendResult(id, true) { put("packages", packages) }
                    }

                    "foreground" -> {
                        val pkg = accessibility.currentForegroundPackage()
                        sendResult(id, true) { put("package", pkg) }
                    }

                    "nodes" -> {
                        sendResult(id, true) { put("nodes", accessibility.clickableNodes(80)) }
                    }

                    else -> sendResult(id, false, "未知命令：$action")
                }
            } catch (t: Throwable) {
                Log.w(TAG, "命令执行失败：$action", t)
                sendResult(id, false, t.message ?: "命令执行失败")
            }
        }
    }

    private fun startProjection(resultCode: Int, data: Intent) {
        try {
            projection?.release()
            projection = ScreenProjection(this, resultCode, data)
            LinkState.lastError = null
        } catch (t: Throwable) {
            LinkState.lastError = "屏幕采集启动失败：${t.message ?: "未知错误"}"
            updateNotification()
        }
    }

    private fun launchPackage(pkg: String) {
        val intent = packageManager.getLaunchIntentForPackage(pkg)
            ?: throw IllegalArgumentException("应用没有启动入口：$pkg")
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivity(intent)
    }

    private fun thirdPartyPackages(): JSONArray {
        val apps = packageManager.getInstalledApplications(PackageManager.GET_META_DATA)
        val result = JSONArray()
        apps.asSequence()
            .filter { it.flags and ApplicationInfo.FLAG_SYSTEM == 0 }
            .map { it.packageName }
            .sorted()
            .forEach { result.put(it) }
        return result
    }

    private fun requiredFloat(command: JSONObject, key: String): Float {
        val value = command.optDouble(key, Double.NaN)
        if (!value.isFinite()) throw IllegalArgumentException("缺少或无效的 $key")
        return value.toFloat()
    }

    private fun sendResult(id: Long, ok: Boolean, error: String? = null, fill: JSONObject.() -> Unit = {}) {
        val result = JSONObject().put("type", "result").put("id", id).put("ok", ok)
        if (ok) {
            result.fill()
        } else {
            result.put("error", error ?: "未知错误")
        }
        sendJson(result)
    }

    private fun sendJson(json: JSONObject): Boolean {
        val socket = webSocket ?: return false
        val sent = socket.send(json.toString())
        if (!sent) Log.w(TAG, "消息发送失败：${json.optString("type")}")
        return sent
    }

    private fun handleDisconnect(reason: String) {
        LinkState.connected = false
        LinkState.paired = false
        if (!started) return
        if (authBlocked) {
            updateNotification()
            return
        }
        if (handler.hasCallbacks(reconnectRunnable)) return

        val delayMs = reconnectDelayMs(reconnectAttempt)
        reconnectAttempt = (reconnectAttempt + 1).coerceAtMost(8)
        val seconds = delayMs / 1000
        LinkState.statusText = "连接断开，$seconds 秒后重连"
        LinkState.lastError = reason
        Log.w(TAG, "断开：$reason，${delayMs}ms 后重连")
        updateNotification()
        handler.postDelayed(reconnectRunnable, delayMs)
    }

    private fun reconnectDelayMs(attempt: Int): Long = when (attempt) {
        0 -> 3_000L
        1 -> 5_000L
        2 -> 7_000L
        else -> 10_000L
    }

    private fun deviceId(): String {
        val existing = prefs.getString(KEY_DEVICE_ID, null)
        if (!existing.isNullOrEmpty()) return existing
        val generated = UUID.randomUUID().toString()
        prefs.edit().putString(KEY_DEVICE_ID, generated).apply()
        return generated
    }

    private fun looksLikeAuthError(message: String): Boolean {
        val text = message.lowercase()
        return text.contains("token") ||
            text.contains("auth") ||
            text.contains("unauthorized") ||
            text.contains("expired") ||
            text.contains("令牌") ||
            text.contains("未授权")
    }

    private fun normalizeHost(raw: String): String {
        var value = raw.trim()
        for (prefix in listOf("ws://", "wss://", "http://", "https://")) {
            if (value.startsWith(prefix, ignoreCase = true)) {
                value = value.substring(prefix.length)
                break
            }
        }
        return value.trimEnd('/').substringBefore('/')
    }

    private fun createNotificationChannel() {
        val manager = getSystemService(NotificationManager::class.java)
        val channel = NotificationChannel(
            CHANNEL_ID,
            "PLAYOPS 连接",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "保持与工作台的局域网 WebSocket 连接"
            setShowBadge(false)
        }
        manager.createNotificationChannel(channel)
    }

    private fun buildNotification(text: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, LinkService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_link)
            .setContentTitle("PLAYOPS Link")
            .setContentText(text)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_SERVICE)
            .addAction(
                Notification.Action.Builder(
                    Icon.createWithResource(this, R.drawable.ic_link),
                    "停止",
                    stopIntent
                ).build()
            )
            .build()
    }

    private fun updateNotification() {
        if (!started) return
        runCatching {
            getSystemService(NotificationManager::class.java)
                .notify(NOTIFICATION_ID, buildNotification(LinkState.statusText))
        }
    }

    companion object {
        private const val TAG = "PlayOpsLink"
        private const val CHANNEL_ID = "playops_link"
        private const val NOTIFICATION_ID = 1001
        private const val PING_SECONDS = 20L
        private const val DEFAULT_PORT = 8766

        const val PREFS_NAME = "playops_link"
        const val KEY_HOST = "host"
        const val KEY_PORT = "port"
        const val KEY_TOKEN = "token"
        const val KEY_TOKEN_INVALID = "token_invalid"
        const val KEY_DEVICE_ID = "device_id"
        const val KEY_WANT_RUNNING = "want_running"

        const val ACTION_START = "com.playops.link.action.START"
        const val ACTION_STOP = "com.playops.link.action.STOP"
        const val EXTRA_HOST = "host"
        const val EXTRA_PORT = "port"
        const val EXTRA_CODE = "code"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_RESULT_DATA = "result_data"
    }
}
