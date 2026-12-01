package com.playops.link

import android.Manifest
import android.accessibilityservice.AccessibilityServiceInfo
import android.app.Activity
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.accessibility.AccessibilityManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import com.google.zxing.integration.android.IntentIntegrator
import android.widget.TextView
import android.widget.Toast
import java.util.Locale
import kotlin.math.roundToInt

/**
 * Single screen: configure the workbench address, pair with a 6-digit code, and watch status.
 * All UI text is Chinese; no XML layouts are used.
 */
class MainActivity : Activity() {

    private lateinit var prefs: SharedPreferences
    private lateinit var hostInput: EditText
    private lateinit var portInput: EditText
    private lateinit var codeInput: EditText
    private lateinit var statusView: TextView
    private lateinit var accessibilityButton: Button

    private val handler = Handler(Looper.getMainLooper())
    private val refreshRunnable = object : Runnable {
        override fun run() {
            renderStatus()
            handler.postDelayed(this, 1_000L)
        }
    }

    private var pendingStart = false
    private var pendingScan = false
    private var pendingHost = ""
    private var pendingPort = DEFAULT_PORT
    private var pendingCode = ""

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = getSharedPreferences(LinkService.PREFS_NAME, MODE_PRIVATE)
        setContentView(buildUi())

        hostInput.setText(prefs.getString(LinkService.KEY_HOST, "").orEmpty())
        portInput.setText(String.format(Locale.ROOT, "%d", prefs.getInt(LinkService.KEY_PORT, DEFAULT_PORT)))
        renderStatus()
    }

    override fun onResume() {
        super.onResume()
        handler.removeCallbacks(refreshRunnable)
        handler.post(refreshRunnable)
    }

    override fun onPause() {
        super.onPause()
        handler.removeCallbacks(refreshRunnable)
    }

    override fun onDestroy() {
        handler.removeCallbacksAndMessages(null)
        super.onDestroy()
    }

    // ---------------------------------------------------------------- UI construction

    private fun buildUi(): View {
        val scroll = ScrollView(this).apply { setBackgroundColor(BG) }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(26), dp(22), dp(32))
        }
        scroll.addView(
            root,
            ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        )

        // Android 15 (targetSdk 35) forces edge-to-edge; keep content clear of system bars.
        val baseLeft = dp(22)
        val baseTop = dp(26)
        val baseRight = dp(22)
        val baseBottom = dp(32)
        if (Build.VERSION.SDK_INT >= 30) {
            Api30Insets.apply(root, baseLeft, baseTop, baseRight, baseBottom)
        } else {
            @Suppress("DEPRECATION")
            root.setOnApplyWindowInsetsListener { view, insets ->
                view.setPadding(
                    baseLeft, baseTop + insets.systemWindowInsetTop,
                    baseRight, baseBottom + insets.systemWindowInsetBottom
                )
                insets
            }
        }

        root.addView(label("PLAYOPS Link", 28f, INK, bold = true))
        root.addView(
            label("Android 局域网控制端", 14f, MUTED),
            linearParams(top = 4, bottom = 0)
        )

        val statusCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(16), dp(18), dp(18))
            background = rounded(INK, 16)
        }
        statusCard.addView(
            label("连接状态", 11f, Color.parseColor("#93C5FD"), bold = true).apply {
                letterSpacing = 0.12f
            }
        )
        statusView = TextView(this).apply {
            typeface = Typeface.MONOSPACE
            textSize = 12.5f
            setTextColor(Color.parseColor("#E2E8F0"))
            setLineSpacing(dp(4).toFloat(), 1f)
        }
        statusCard.addView(
            statusView,
            linearParams(top = 12, bottom = 0)
        )
        root.addView(statusCard, linearParams(top = 22, bottom = 4))

        root.addView(
            label("工作台连接", 15f, INK, bold = true),
            linearParams(top = 20, bottom = 0)
        )

        val hostRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        hostInput = input(
            hint = "工作台 IP，例如 192.168.1.10",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        )
        portInput = input(
            hint = "端口",
            inputType = InputType.TYPE_CLASS_NUMBER,
            maxLength = 5
        )
        hostRow.addView(
            hostInput,
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        )
        hostRow.addView(
            portInput,
            LinearLayout.LayoutParams(dp(104), ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                leftMargin = dp(10)
            }
        )
        root.addView(hostRow, linearParams(top = 9, bottom = 0))

        codeInput = input(
            hint = "6 位配对码（首次配对或重新配对）",
            inputType = InputType.TYPE_CLASS_NUMBER,
            maxLength = 6
        ).apply {
            imeOptions = EditorInfo.IME_ACTION_DONE
            setOnEditorActionListener { _, actionId, _ ->
                if (actionId == EditorInfo.IME_ACTION_DONE) {
                    onConnectClicked()
                    true
                } else {
                    false
                }
            }
        }
        root.addView(codeInput, linearParams(top = 10, bottom = 0))

        val buttonRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val connectButton = button("连接 / 配对", primary = true)
        val stopButton = button("停止", primary = false)
        buttonRow.addView(
            connectButton,
            LinearLayout.LayoutParams(0, dp(52), 1f)
        )
        buttonRow.addView(
            stopButton,
            LinearLayout.LayoutParams(dp(96), dp(52)).apply { leftMargin = dp(10) }
        )
        root.addView(buttonRow, linearParams(top = 18, bottom = 0))

        val scanButton = button("扫码连接工作台", primary = false).apply {
            setOnClickListener { onScanClicked() }
        }
        root.addView(
            scanButton,
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(46)).apply {
                topMargin = dp(10)
            }
        )
        root.addView(
            label("用电脑工作台“通过 App 连接”里的二维码扫码，地址、端口和配对码会自动填入。", 12f, MUTED)
                .apply { setLineSpacing(dp(2).toFloat(), 1f) },
            linearParams(top = 7, bottom = 0)
        )

        val accessibilityCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(16), dp(18), dp(16))
            background = rounded(Color.WHITE, 16, BORDER, 1)
        }
        accessibilityCard.addView(label("无障碍服务", 16f, INK, bold = true))
        accessibilityCard.addView(
            label(
                "用于截图、点击、滑动和读取前台应用。首次使用需要在系统设置中开启 PLAYOPS Link。",
                13f,
                MUTED
            ).apply { setLineSpacing(dp(3).toFloat(), 1f) },
            linearParams(top = 6, bottom = 0)
        )
        accessibilityButton = button("开启无障碍服务", primary = false).apply {
            setTextColor(ACCENT)
            backgroundTintList = android.content.res.ColorStateList.valueOf(
                Color.parseColor("#DBEAFE")
            )
            setOnClickListener { openAccessibilitySettings() }
        }
        accessibilityCard.addView(
            accessibilityButton,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(46)
            ).apply { topMargin = dp(14) }
        )
        root.addView(accessibilityCard, linearParams(top = 22, bottom = 0))
        if (Build.VERSION.SDK_INT < 30) {
            root.addView(
                label("Android 10 及以下：连接时会请求一次“屏幕采集”权限，用于回传画面；请允许系统弹窗。", 12f, MUTED)
                    .apply { setLineSpacing(dp(3).toFloat(), 1f) },
                linearParams(top = 10, bottom = 0)
            )
        }

        root.addView(
            label(
                "令牌保存在本机应用私有存储中，不会上传。本应用不提供 Shell、静默安装或锁屏解锁能力。",
                12f,
                MUTED
            ).apply { setLineSpacing(dp(3).toFloat(), 1f) },
            linearParams(top = 18, bottom = 8)
        )

        connectButton.setOnClickListener { onConnectClicked() }
        stopButton.setOnClickListener { onStopClicked() }
        accessibilityButton.setOnClickListener { openAccessibilitySettings() }

        return scroll
    }

    private fun input(hint: String, inputType: Int, maxLength: Int? = null): EditText {
        return EditText(this).apply {
            this.hint = hint
            this.inputType = inputType
            textSize = 15f
            setTextColor(INK)
            setHintTextColor(HINT)
            setSingleLine(true)
            background = rounded(Color.WHITE, 12, BORDER, 1)
            setPadding(dp(14), dp(13), dp(14), dp(13))
            if (maxLength != null) {
                filters = arrayOf(InputFilter.LengthFilter(maxLength))
            }
        }
    }

    private fun button(label: String, primary: Boolean): Button {
        return Button(this).apply {
            text = label
            isAllCaps = false
            textSize = 15f
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setTextColor(if (primary) Color.WHITE else INK)
            backgroundTintList = android.content.res.ColorStateList.valueOf(
                if (primary) ACCENT else Color.parseColor("#E8EDF4")
            )
            stateListAnimator = null
            minHeight = 0
            minimumHeight = 0
            setPadding(dp(16), 0, dp(16), 0)
        }
    }

    private fun label(text: String, size: Float, color: Int, bold: Boolean = false): TextView {
        return TextView(this).apply {
            this.text = text
            textSize = size
            setTextColor(color)
            typeface = Typeface.create(
                if (bold) "sans-serif-medium" else "sans-serif",
                Typeface.NORMAL
            )
        }
    }

    private fun rounded(fill: Int, radiusDp: Int, strokeColor: Int? = null, strokeDp: Int = 0): GradientDrawable {
        return GradientDrawable().apply {
            setColor(fill)
            cornerRadius = dp(radiusDp).toFloat()
            if (strokeColor != null && strokeDp > 0) {
                setStroke(dp(strokeDp), strokeColor)
            }
        }
    }

    private fun linearParams(
        top: Int = 0,
        bottom: Int = 0,
        height: Int = ViewGroup.LayoutParams.WRAP_CONTENT
    ): LinearLayout.LayoutParams {
        return LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            height
        ).apply {
            topMargin = dp(top)
            bottomMargin = dp(bottom)
        }
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).roundToInt()

    // ---------------------------------------------------------------- Actions

    private fun onConnectClicked() {
        val host = normalizeHost(hostInput.text.toString())
        val port = portInput.text.toString().trim().let {
            if (it.isEmpty()) DEFAULT_PORT else it.toIntOrNull() ?: -1
        }
        val code = codeInput.text.toString().trim()
        val token = prefs.getString(LinkService.KEY_TOKEN, "").orEmpty()
        val tokenInvalid = prefs.getBoolean(LinkService.KEY_TOKEN_INVALID, false)

        if (host.isEmpty()) {
            toast("请输入工作台主机地址")
            return
        }
        if (port !in 1..65_535) {
            toast("端口必须在 1-65535 之间")
            return
        }
        if (code.isNotEmpty() && (code.length != 6 || code.any { !it.isDigit() })) {
            toast("配对码必须是 6 位数字")
            return
        }
        if (code.isEmpty() && (token.isEmpty() || tokenInvalid)) {
            toast(if (tokenInvalid) "令牌已失效，请输入 6 位配对码重新配对" else "请输入工作台显示的 6 位配对码")
            return
        }

        hostInput.setText(host)
        prefs.edit()
            .putString(LinkService.KEY_HOST, host)
            .putInt(LinkService.KEY_PORT, port)
            .apply()
        hideKeyboard()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            pendingStart = true
            pendingHost = host
            pendingPort = port
            pendingCode = code
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQUEST_NOTIFICATIONS)
            return
        }

        startLink(host, port, code)
    }

    private fun onScanClicked() {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            pendingScan = true
            requestPermissions(arrayOf(Manifest.permission.CAMERA), REQUEST_CAMERA)
            return
        }
        launchScanner()
    }

    private fun launchScanner() {
        IntentIntegrator(this)
            .setCaptureActivity(PortraitCaptureActivity::class.java)
            .setDesiredBarcodeFormats(IntentIntegrator.QR_CODE)
            .setPrompt("扫描工作台“通过 App 连接”二维码")
            .setBeepEnabled(false)
            .setOrientationLocked(true)
            .initiateScan()
    }

    private fun handlePairingQr(contents: String) {
        val uri = runCatching { Uri.parse(contents) }.getOrNull()
        if (uri == null || uri.scheme != "playops" || uri.host != "pair") {
            toast("这不是 PLAYOPS 工作台的配对二维码")
            return
        }
        val host = uri.getQueryParameter("host")?.trim().orEmpty()
        val port = uri.getQueryParameter("port")?.toIntOrNull() ?: 0
        val code = uri.getQueryParameter("code")?.trim().orEmpty()
        if (host.isEmpty() || port !in 1..65_535 || code.length != 6 || code.any { !it.isDigit() }) {
            toast("二维码内容不完整，请在工作台重新生成")
            return
        }
        hostInput.setText(host)
        portInput.setText(port.toString())
        codeInput.setText(code)
        onConnectClicked()
    }

    private fun startLink(host: String, port: Int, code: String) {
        if (Build.VERSION.SDK_INT < 30) {
            pendingStart = true
            pendingHost = host
            pendingPort = port
            pendingCode = code
            try {
                val manager = getSystemService(MediaProjectionManager::class.java)
                startActivityForResult(manager.createScreenCaptureIntent(), REQUEST_PROJECTION)
            } catch (t: Throwable) {
                pendingStart = false
                toast("无法请求屏幕采集权限：${t.message ?: "未知错误"}")
            }
            return
        }
        startLinkService(host, port, code)
    }

    private fun startLinkService(host: String, port: Int, code: String, resultCode: Int? = null, data: Intent? = null) {
        val intent = Intent(this, LinkService::class.java)
            .setAction(LinkService.ACTION_START)
            .putExtra(LinkService.EXTRA_HOST, host)
            .putExtra(LinkService.EXTRA_PORT, port)
            .putExtra(LinkService.EXTRA_CODE, code)
        if (resultCode != null && data != null) {
            intent.putExtra(LinkService.EXTRA_RESULT_CODE, resultCode)
            intent.putExtra(LinkService.EXTRA_RESULT_DATA, data)
        }
        startForegroundService(intent)
        renderStatus()
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        val scan = IntentIntegrator.parseActivityResult(requestCode, resultCode, data)
        if (scan != null) {
            val contents = scan.contents
            if (contents.isNullOrBlank()) toast("未读取到二维码") else handlePairingQr(contents)
            return
        }
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQUEST_PROJECTION) return
        if (resultCode == RESULT_OK && data != null) {
            startLinkService(pendingHost, pendingPort, pendingCode, resultCode, data)
        } else {
            LinkState.lastError = "屏幕采集未授权，无法截图；可再次点击连接重试"
            LinkState.statusText = "屏幕采集未授权"
            renderStatus()
        }
        pendingStart = false
    }

    private fun onStopClicked() {
        if (!LinkState.running) {
            LinkState.statusText = "已停止"
            renderStatus()
            toast("连接未在运行")
            return
        }
        startService(Intent(this, LinkService::class.java).setAction(LinkService.ACTION_STOP))
        toast("正在停止连接")
    }

    private fun openAccessibilitySettings() {
        startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        toast("请在无障碍列表中找到「PLAYOPS Link」并开启")
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQUEST_CAMERA) {
            pendingScan = false
            if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
                launchScanner()
            } else {
                toast("需要相机权限才能扫码")
            }
            return
        }
        if (requestCode != REQUEST_NOTIFICATIONS) return

        if (pendingStart) {
            pendingStart = false
            if (grantResults.firstOrNull() != PackageManager.PERMISSION_GRANTED) {
                toast("未授予通知权限，前台服务通知可能不可见")
            }
            startLink(pendingHost, pendingPort, pendingCode)
        }
    }

    // ---------------------------------------------------------------- Status

    private fun renderStatus() {
        if (!::statusView.isInitialized) return
        val accessibilityEnabled = isAccessibilityEnabled()
        if (::accessibilityButton.isInitialized) {
            if (accessibilityEnabled) {
                accessibilityButton.text = "已开启"
                accessibilityButton.isEnabled = false
                accessibilityButton.isClickable = false
                accessibilityButton.alpha = 1f
                accessibilityButton.setTextColor(Color.parseColor("#166534"))
                accessibilityButton.backgroundTintList = android.content.res.ColorStateList.valueOf(
                    Color.parseColor("#DCFCE7")
                )
            } else {
                accessibilityButton.text = "开启无障碍服务"
                accessibilityButton.isEnabled = true
                accessibilityButton.isClickable = true
                accessibilityButton.alpha = 1f
                accessibilityButton.setTextColor(ACCENT)
                accessibilityButton.backgroundTintList = android.content.res.ColorStateList.valueOf(
                    Color.parseColor("#DBEAFE")
                )
            }
        }
        val token = prefs.getString(LinkService.KEY_TOKEN, "").orEmpty()
        val tokenInvalid = prefs.getBoolean(LinkService.KEY_TOKEN_INVALID, false)

        val text = buildString {
            appendLine("服务      ${if (LinkState.running) "运行中" else "已停止"}")
            appendLine("连接      ${LinkState.statusText}")
            appendLine("配对      ${if (LinkState.paired) "已配对" else "未配对"}")
            appendLine("无障碍    ${if (accessibilityEnabled) "已开启" else "未开启"}")
            appendLine(
                "令牌      ${
                    when {
                        token.isEmpty() -> "未保存"
                        tokenInvalid -> "已保存（已失效）"
                        else -> "已保存"
                    }
                }"
            )
            appendLine("设备 ID   ${shortDeviceId()}")
            append("最后错误  ${LinkState.lastError ?: "无"}")
        }
        statusView.text = text
    }

    private fun isAccessibilityEnabled(): Boolean {
        val manager = getSystemService(AccessibilityManager::class.java) ?: return false
        return manager
            .getEnabledAccessibilityServiceList(AccessibilityServiceInfo.FEEDBACK_ALL_MASK)
            .any { it.resolveInfo.serviceInfo.packageName == packageName }
    }

    private fun shortDeviceId(): String {
        val id = prefs.getString(LinkService.KEY_DEVICE_ID, null)
        return when {
            id.isNullOrEmpty() -> "尚未生成"
            id.length > 12 -> id.take(8) + "…"
            else -> id
        }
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

    private fun hideKeyboard() {
        getSystemService(InputMethodManager::class.java)
            ?.hideSoftInputFromWindow(hostInput.windowToken, 0)
    }

    private fun toast(message: String) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
    }

    companion object {
        private const val DEFAULT_PORT = 8766
        private const val REQUEST_NOTIFICATIONS = 1001
        private const val REQUEST_PROJECTION = 1002
        private const val REQUEST_CAMERA = 1003

        private val BG = Color.parseColor("#F7F8FA")
        private val INK = Color.parseColor("#0F172A")
        private val MUTED = Color.parseColor("#64748B")
        private val HINT = Color.parseColor("#94A3B8")
        private val BORDER = Color.parseColor("#E2E8F0")
        private val ACCENT = Color.parseColor("#2563EB")
    }
}
