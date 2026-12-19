package com.minakami.seerskin.storage

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.RemoteInput
import com.minakami.seerskin.MainActivity
import com.minakami.seerskin.R
import java.net.InetAddress
import java.net.NetworkInterface
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

/**
 * Shizuku-style notification-bar wireless ADB pairing helper.
 *
 * Keeps an mDNS listener for `_adb-tls-pairing._tcp.` alive in a lightweight foreground service
 * so users NEVER need split-screen: they simply stay on Android's "Pair device with pairing code"
 * dialog, pull down the notification shade, type the 6-digit code directly into the notification
 * reply box, and SeerSkin Studio pairs & auto-connects immediately.
 */
class WirelessPairingService : Service() {

    private var nsdManager: NsdManager? = null
    private var discoveryListener: NsdManager.DiscoveryListener? = null
    private var connectDiscoveryListener: NsdManager.DiscoveryListener? = null
    private val discoveredPort = AtomicInteger(0)
    private val discoveredConnectPort = AtomicInteger(0)
    private val lastTriedConnectPort = AtomicInteger(0)
    private val autoConnectBusy = AtomicBoolean(false)
    private val serviceFinished = AtomicBoolean(false)
    private val executor = Executors.newSingleThreadExecutor()
    private val resolveExecutor = Executors.newSingleThreadExecutor()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        ensureChannel()
        when (intent?.action) {
            ACTION_STOP -> {
                stopDiscovery()
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_REPLY -> {
                val rawInput = RemoteInput.getResultsFromIntent(intent)
                    ?.getCharSequence(KEY_PAIRING_INPUT)
                    ?.toString()
                    ?.trim()
                    .orEmpty()
                handlePairingReply(rawInput)
                return START_STICKY
            }
            else -> {
                discoveredPort.set(0)
                discoveredConnectPort.set(0)
                lastTriedConnectPort.set(0)
                autoConnectBusy.set(false)
                serviceFinished.set(false)
                val adb = LocalAdbManager.getInstance(applicationContext)
                if (adb.isConnected) {
                    val msg = "无线调试已处于连接状态，点此返回 SeerSkin Studio 即可使用。"
                    val notif = buildResultNotification(true, "🎉 无线调试已连接！", msg)
                    startAsForeground(notif)
                    finishWithSuccess(msg, "🎉 无线调试已连接！")
                    return START_NOT_STICKY
                }
                val hasPaired = adb.hasPairedRecord()
                val notif = if (hasPaired) {
                    buildSearchingNotification(
                        title = "无线调试助手：检测到已配对记录，自动搜索端口...",
                        body = "直接打开「无线调试」开关即可自动获取端口并连接（无需输码）；如需重新配对也可点「使用配对码配对设备」。",
                    )
                } else {
                    buildSearchingNotification(
                        title = "无线调试配对中：等待配对码窗口...",
                        body = "请开启「无线调试」并点「使用配对码配对设备」，发现端口后下拉通知栏直接输入 6 位码（无需分屏）",
                    )
                }
                startAsForeground(notif)
                startDiscovery()
                return START_STICKY
            }
        }
    }

    override fun onDestroy() {
        stopDiscovery()
        executor.shutdownNow()
        resolveExecutor.shutdownNow()
        super.onDestroy()
    }

    private fun startAsForeground(notification: Notification) {
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIF_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIF_ID, notification)
        }
    }

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java)
            if (nm.getNotificationChannel(CHANNEL_ID) == null) {
                val ch = NotificationChannel(
                    CHANNEL_ID,
                    "无线调试配对助手",
                    NotificationManager.IMPORTANCE_HIGH,
                ).apply {
                    description = "用于免分屏直接在通知栏输入无线调试 6 位配对码"
                }
                nm.createNotificationChannel(ch)
            }
        }
    }

    private fun updateNotification(notification: Notification) {
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTIF_ID, notification)
    }

    private fun buildSearchingNotification(
        title: String,
        body: String,
        replyLabel: String = "输入 6 位配对码（或 端口 配对码）",
    ): Notification {
        val replyIntent = Intent(this, WirelessPairingService::class.java).apply {
            action = ACTION_REPLY
        }
        val piFlags = PendingIntent.FLAG_UPDATE_CURRENT or
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0
        val replyPending = PendingIntent.getService(this, 101, replyIntent, piFlags)

        val remoteInput = RemoteInput.Builder(KEY_PAIRING_INPUT)
            .setLabel(replyLabel)
            .build()

        val replyAction = NotificationCompat.Action.Builder(
            android.R.drawable.ic_menu_send,
            "输入配对码",
            replyPending,
        )
            .addRemoteInput(remoteInput)
            .setAllowGeneratedReplies(false)
            .build()

        val stopIntent = Intent(this, WirelessPairingService::class.java).apply {
            action = ACTION_STOP
        }
        val stopPending = PendingIntent.getService(
            this,
            102,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val openAppIntent = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        }
        val openPending = PendingIntent.getActivity(
            this,
            103,
            openAppIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openPending)
            .addAction(replyAction)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "取消", stopPending)
            .build()
    }

    private fun buildResultNotification(success: Boolean, title: String, body: String): Notification {
        val openAppIntent = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        }
        val openPending = PendingIntent.getActivity(
            this,
            104,
            openAppIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val builder = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setOngoing(!success)
            .setContentIntent(openPending)

        if (!success) {
            return buildSearchingNotification(title, body)
        }
        return builder.build()
    }

    private fun isLocalDeviceAddress(addr: InetAddress?): Boolean {
        if (addr == null) return true
        if (addr.isLoopbackAddress) return true
        return try {
            val ifaces = NetworkInterface.getNetworkInterfaces() ?: return false
            while (ifaces.hasMoreElements()) {
                val addrs = ifaces.nextElement().inetAddresses
                while (addrs.hasMoreElements()) {
                    if (addrs.nextElement() == addr) return true
                }
            }
            false
        } catch (_: Throwable) {
            false
        }
    }

    private fun finishWithSuccess(msg: String, title: String) {
        serviceFinished.set(true)
        stopDiscovery()
        val doneNotif = buildResultNotification(
            success = true,
            title = title,
            body = msg,
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            stopForeground(STOP_FOREGROUND_DETACH)
        } else {
            @Suppress("DEPRECATION")
            stopForeground(false)
        }
        updateNotification(doneNotif)
        onPairingEvent?.invoke(true, msg)
        stopSelf()
    }

    private fun tryAutoConnectDiscoveredPort(port: Int) {
        if (serviceFinished.get()) return
        discoveredConnectPort.set(port)
        if (lastTriedConnectPort.getAndSet(port) == port) return
        if (!autoConnectBusy.compareAndSet(false, true)) return

        val adb = LocalAdbManager.getInstance(applicationContext)
        val hasPaired = adb.hasPairedRecord()
        executor.execute {
            try {
                if (serviceFinished.get()) return@execute
                if (hasPaired) {
                    updateNotification(
                        buildSearchingNotification(
                            title = "正在自动连接无线调试（端口 $port）...",
                            body = "检测到已配对记录，正在使用自动捕获的端口建立连接，请稍候...",
                        )
                    )
                }
                val connected = adb.connectDirect(port)
                if (connected && !serviceFinished.get()) {
                    val msg = "检测到已配对记录，已自动获取端口 $port 并连接成功！点此返回 SeerSkin Studio 即可使用。"
                    finishWithSuccess(msg, "🎉 无线调试已自动连接（端口 $port）！")
                } else if (hasPaired && !serviceFinished.get()) {
                    updateNotification(
                        buildSearchingNotification(
                            title = "检测到端口 $port 但连接未通过",
                            body = "可能之前取消了配对。请点击「使用配对码配对设备」，再下拉通知栏输入 6 位配对码重新配对。",
                        )
                    )
                }
            } catch (_: Throwable) {
            } finally {
                autoConnectBusy.set(false)
            }
        }
    }

    private fun startDiscovery() {
        stopDiscovery()
        try {
            val mgr = getSystemService(Context.NSD_SERVICE) as NsdManager
            nsdManager = mgr

            val connectListener = object : NsdManager.DiscoveryListener {
                override fun onDiscoveryStarted(regType: String) {}
                override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                    resolveExecutor.execute {
                        try {
                            @Suppress("DEPRECATION")
                            mgr.resolveService(
                                serviceInfo,
                                object : NsdManager.ResolveListener {
                                    override fun onResolveFailed(si: NsdServiceInfo, errorCode: Int) {}
                                    override fun onServiceResolved(si: NsdServiceInfo) {
                                        val port = si.port
                                        @Suppress("DEPRECATION")
                                        val host = si.host
                                        if (port in 1..65535 && isLocalDeviceAddress(host)) {
                                            tryAutoConnectDiscoveredPort(port)
                                        }
                                    }
                                },
                            )
                        } catch (_: Throwable) {
                        }
                    }
                }

                override fun onServiceLost(serviceInfo: NsdServiceInfo) {}
                override fun onDiscoveryStopped(serviceType: String) {}
                override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {}
                override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
            }
            connectDiscoveryListener = connectListener
            mgr.discoverServices(CONNECT_SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, connectListener)

            val listener = object : NsdManager.DiscoveryListener {
                override fun onDiscoveryStarted(regType: String) {}
                override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                    resolveExecutor.execute {
                        try {
                            @Suppress("DEPRECATION")
                            mgr.resolveService(
                                serviceInfo,
                                object : NsdManager.ResolveListener {
                                    override fun onResolveFailed(si: NsdServiceInfo, errorCode: Int) {}
                                    override fun onServiceResolved(si: NsdServiceInfo) {
                                        val port = si.port
                                        @Suppress("DEPRECATION")
                                        val host = si.host
                                        if (port in 1..65535 && isLocalDeviceAddress(host) && !serviceFinished.get()) {
                                            discoveredPort.set(port)
                                            updateNotification(
                                                buildSearchingNotification(
                                                    title = "✅ 已发现配对端口 $port — 直接输 6 位码",
                                                    body = "无需分屏！点下方「输入配对码」直接填写屏幕上的 6 位配对码发送即可。",
                                                    replyLabel = "输入 6 位配对码（端口 $port 已自动锁定）",
                                                )
                                            )
                                        }
                                    }
                                },
                            )
                        } catch (_: Throwable) {
                        }
                    }
                }

                override fun onServiceLost(serviceInfo: NsdServiceInfo) {}
                override fun onDiscoveryStopped(serviceType: String) {}
                override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {}
                override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
            }
            discoveryListener = listener
            mgr.discoverServices(PAIRING_SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, listener)
        } catch (_: Throwable) {
        }
    }

    private fun stopDiscovery() {
        val mgr = nsdManager
        val listener = discoveryListener
        val connListener = connectDiscoveryListener
        discoveryListener = null
        connectDiscoveryListener = null
        if (mgr != null) {
            if (listener != null) {
                try { mgr.stopServiceDiscovery(listener) } catch (_: Throwable) {}
            }
            if (connListener != null) {
                try { mgr.stopServiceDiscovery(connListener) } catch (_: Throwable) {}
            }
        }
    }

    private fun handlePairingReply(rawInput: String) {
        val tokens = rawInput.split(Regex("[\\s,:/-]+")).filter { it.isNotBlank() }
        var port = discoveredPort.get()
        var code = ""

        when {
            tokens.size >= 2 -> {
                val p = tokens[0].toIntOrNull()
                val c = tokens[1]
                if (p != null && p in 1..65535 && c.length >= 4) {
                    port = p
                    code = c
                }
            }
            tokens.size == 1 -> {
                code = tokens[0]
            }
        }

        if (code.length < 4 || !code.all { it.isDigit() }) {
            updateNotification(
                buildSearchingNotification(
                    title = "格式不正确，请重新输入",
                    body = if (port > 0) {
                        "已锁定端口 $port，请直接回复 6 位数字配对码（例如 123456）。"
                    } else {
                        "未自动扫到端口，请回复「端口 配对码」（例如 37123 123456）。"
                    },
                )
            )
            return
        }

        if (port !in 1..65535) {
            updateNotification(
                buildSearchingNotification(
                    title = "未自动发现端口，请带端口号回复",
                    body = "请直接回复「端口 配对码」（用空格隔开，例如 37123 $code）。",
                    replyLabel = "例如：37123 $code",
                )
            )
            return
        }

        updateNotification(
            buildSearchingNotification(
                title = "正在配对本机端口 $port...",
                body = "请稍候 2~3 秒，配对完成后将自动连接无线调试...",
            )
        )

        executor.execute {
            try {
                val adb = LocalAdbManager.getInstance(applicationContext)
                val paired = adb.pairWireless(port, code)
                if (!paired) {
                    updateNotification(
                        buildSearchingNotification(
                            title = "❌ 配对失败（端口 $port）",
                            body = "配对码可能已过期或填错。请重新点击「使用配对码配对设备」后再在通知栏回复新配对码。",
                        )
                    )
                    onPairingEvent?.invoke(false, "无线调试配对失败（端口 $port），请检查配对码")
                    return@execute
                }

                // Auto-connect wireless ADB after successful pairing (prefer already-discovered connect port)
                val cPort = discoveredConnectPort.get()
                val connected = (cPort in 1..65535 && adb.connectDirect(cPort)) ||
                    adb.autoConnectLocal(applicationContext, timeoutSec = 6)
                val msg = if (connected) {
                    "无线调试配对并连接成功！点此返回 SeerSkin Studio 即可开始换肤。"
                } else {
                    "无线调试已配对成功！请返回 SeerSkin Studio 点「直接/自动连接」（或填无线调试主界面的端口号）。"
                }
                finishWithSuccess(
                    msg = msg,
                    title = if (connected) "🎉 无线调试配对并连接成功！" else "✅ 无线调试配对成功！",
                )
            } catch (e: Throwable) {
                val err = e.message ?: e.javaClass.simpleName
                updateNotification(
                    buildSearchingNotification(
                        title = "❌ 配对出错：$err",
                        body = "请确认手机仍停留在「使用配对码配对设备」弹窗，然后重新在通知栏输入配对码。",
                    )
                )
                onPairingEvent?.invoke(false, "配对出错：$err")
            }
        }
    }

    companion object {
        const val CHANNEL_ID = "seerskin_wireless_pairing"
        const val NOTIF_ID = 1001
        const val ACTION_START = "com.minakami.seerskin.action.START_PAIRING"
        const val ACTION_REPLY = "com.minakami.seerskin.action.REPLY_PAIRING"
        const val ACTION_STOP = "com.minakami.seerskin.action.STOP_PAIRING"
        const val KEY_PAIRING_INPUT = "key_pairing_input"
        private const val PAIRING_SERVICE_TYPE = "_adb-tls-pairing._tcp."
        private const val CONNECT_SERVICE_TYPE = "_adb-tls-connect._tcp."

        @Volatile
        var onPairingEvent: ((success: Boolean, message: String) -> Unit)? = null

        fun start(context: Context) {
            val intent = Intent(context, WirelessPairingService::class.java).apply {
                action = ACTION_START
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }
    }
}
