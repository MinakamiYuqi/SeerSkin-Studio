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
import android.util.Log
import androidx.annotation.RequiresApi
import androidx.core.app.NotificationCompat
import androidx.core.app.RemoteInput
import com.minakami.seerskin.MainActivity
import com.minakami.seerskin.R
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

/**
 * Shizuku-style notification-bar wireless ADB pairing & auto-reconnect helper.
 *
 * v1.4.1 reliability overhaul:
 * - True liveness check on startup (never tricked by stale half-dead `isConnected==true`);
 * - Dual-engine auto-connect: immediate active probe (`lastPort` + `autoConnectLocal`) PLUS
 *   conflict-free NSD discovery (Android 14+ `registerServiceInfoCallback`; Android 11–13
 *   strictly serialized `resolveService` with `CountDownLatch` & `FAILURE_ALREADY_ACTIVE` backoff);
 * - Never rejects local ports due to IPv6/VPN `NetworkInterface` mismatch (always connects loopback `127.0.0.1`);
 * - Per-port 3s cooldown instead of permanent port blacklist + periodic 5s re-probe;
 * - Notification reply box accepts 5-digit direct connect port, 6-digit pairing code, or `port code`,
 *   plus a one-tap `🔄 重试连接` button.
 */
class WirelessPairingService : Service() {

    private var nsdManager: NsdManager? = null
    private var discoveryListener: NsdManager.DiscoveryListener? = null
    private var connectDiscoveryListener: NsdManager.DiscoveryListener? = null
    private val activeInfoCallbacks = ConcurrentHashMap<String, Any>()

    private val discoveredPort = AtomicInteger(0)
    private val discoveredConnectPort = AtomicInteger(0)
    private val portAttemptTimeMs = ConcurrentHashMap<Int, Long>()
    private val candidateConnectPorts = ConcurrentHashMap.newKeySet<Int>()

    private val autoConnectBusy = AtomicBoolean(false)
    private val serviceFinished = AtomicBoolean(false)
    private val connectEpoch = AtomicInteger(0)

    private val connectExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "SeerSkinPairConn").apply { isDaemon = true }
    }
    private val resolveExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "SeerSkinNsdResolve").apply { isDaemon = true }
    }
    private val retryScheduler = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "SeerSkinPairRetry").apply { isDaemon = true }
    }
    @Volatile
    private var periodicProbeTask: ScheduledFuture<*>? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        ensureChannel()
        when (intent?.action) {
            ACTION_STOP -> {
                serviceFinished.set(true)
                stopPeriodicProbe()
                stopDiscovery()
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_RETRY -> {
                portAttemptTimeMs.clear()
                val epoch = connectEpoch.get()
                updateNotification(
                    buildSearchingNotification(
                        title = "无线调试助手：正在重新扫描端口并尝试连接...",
                        body = "正在主动扫描本机无线调试端口（如开关已是开启状态，可尝试关一次再开以立刻广播新端口；也可点「输入端口/码」直接回 5 位端口号）。",
                    )
                )
                startDiscovery()
                kickActiveProbe(epoch)
                return START_STICKY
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
                val epoch = connectEpoch.incrementAndGet()
                discoveredPort.set(0)
                discoveredConnectPort.set(0)
                portAttemptTimeMs.clear()
                candidateConnectPorts.clear()
                autoConnectBusy.set(false)
                serviceFinished.set(false)

                val adb = LocalAdbManager.getInstance(applicationContext)
                val hasPaired = adb.hasPairedRecord()
                val initNotif = if (hasPaired) {
                    buildSearchingNotification(
                        title = "无线调试助手：检测到已配对记录，自动搜索端口...",
                        body = "正在自动探测本机无线调试端口（直接开启「无线调试」开关即可秒连；如本来已开启却未触发，可关一次再开，或点下方「输入端口/码」直接填 5 位端口号）。",
                    )
                } else {
                    buildSearchingNotification(
                        title = "无线调试配对中：等待配对码窗口...",
                        body = "请开启「无线调试」并点「使用配对码配对设备」，发现端口后下拉通知栏直接输入 6 位码（无需分屏）。",
                    )
                }
                startAsForeground(initNotif)

                // Run true liveness probe & immediate active auto-connect off the main thread
                connectExecutor.execute {
                    if (serviceFinished.get() || connectEpoch.get() != epoch) return@execute
                    if (adb.isActuallyAlive(2_000L)) {
                        val p = adb.getLastPort()
                        val pTxt = if (p in 1..65535) "（端口 $p）" else ""
                        val msg = "无线调试已处于正常连接状态$pTxt，点此返回 SeerSkin Studio 即可使用。"
                        finishWithSuccess(msg, "🎉 无线调试已连接$pTxt！")
                        return@execute
                    }
                    // Connection is dead or not established: start mDNS discovery AND active probe
                    startDiscovery()
                    startPeriodicProbe(epoch)
                    if (hasPaired) {
                        kickActiveProbe(epoch)
                    }
                }
                return START_STICKY
            }
        }
    }

    override fun onDestroy() {
        serviceFinished.set(true)
        stopPeriodicProbe()
        stopDiscovery()
        connectExecutor.shutdownNow()
        resolveExecutor.shutdownNow()
        retryScheduler.shutdownNow()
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
                    description = "用于免分屏直接在通知栏输入无线调试 6 位配对码或 5 位连接端口"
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
        replyLabel: String = "输入 5 位连接端口 / 6 位配对码 / 端口 配对码",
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
            "输入端口/码",
            replyPending,
        )
            .addRemoteInput(remoteInput)
            .setAllowGeneratedReplies(false)
            .build()

        val retryIntent = Intent(this, WirelessPairingService::class.java).apply {
            action = ACTION_RETRY
        }
        val retryPending = PendingIntent.getService(
            this,
            105,
            retryIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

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
            .addAction(android.R.drawable.ic_popup_sync, "重试连接", retryPending)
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

        if (!success) {
            return buildSearchingNotification(title, body)
        }
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setOngoing(false)
            .setContentIntent(openPending)
            .build()
    }

    private fun finishWithSuccess(msg: String, title: String) {
        if (!serviceFinished.compareAndSet(false, true)) return
        stopPeriodicProbe()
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

    /**
     * Immediately try persisted lastPort + libadb autoConnect (covers the common case where
     * Wireless Debugging is ALREADY enabled before the user opens Developer Options).
     */
    private fun kickActiveProbe(epoch: Int) {
        if (serviceFinished.get() || connectEpoch.get() != epoch) return
        if (!autoConnectBusy.compareAndSet(false, true)) return
        connectExecutor.execute {
            try {
                if (serviceFinished.get() || connectEpoch.get() != epoch) return@execute
                val adb = LocalAdbManager.getInstance(applicationContext)
                // 1) Try saved lastPort first (~50ms)
                val saved = adb.getLastPort()
                if (saved in 1..65535 && saved != 5555) {
                    if (adb.connectDirect(saved) && !serviceFinished.get()) {
                        val msg = "检测到已配对记录，已自动恢复无线调试连接（端口 $saved）！点此返回 SeerSkin Studio 即可使用。"
                        finishWithSuccess(msg, "🎉 无线调试已自动连接（端口 $saved）！")
                        return@execute
                    }
                }
                // 2) Try any candidate ports already discovered via NSD
                for (p in candidateConnectPorts.toList()) {
                    if (serviceFinished.get() || connectEpoch.get() != epoch) return@execute
                    if (adb.connectDirect(p) && !serviceFinished.get()) {
                        val msg = "检测到已配对记录，已自动捕获端口 $p 并连接成功！点此返回 SeerSkin Studio 即可使用。"
                        finishWithSuccess(msg, "🎉 无线调试已自动连接（端口 $p）！")
                        return@execute
                    }
                }
                // 3) Try libadb built-in mDNS autoConnect (3.5s)
                if (adb.autoConnectLocal(applicationContext, timeoutSec = 4) && !serviceFinished.get()) {
                    val rp = adb.getLastPort()
                    val pTxt = if (rp in 1..65535) "（端口 $rp）" else ""
                    val msg = "检测到已配对记录，已自动发现无线调试并连接成功$pTxt！点此返回 SeerSkin Studio 即可使用。"
                    finishWithSuccess(msg, "🎉 无线调试已自动连接$pTxt！")
                }
            } catch (e: Throwable) {
                Log.w("SeerSkinPair", "kickActiveProbe error: ${e.message}")
            } finally {
                autoConnectBusy.set(false)
            }
        }
    }

    private fun startPeriodicProbe(epoch: Int) {
        stopPeriodicProbe()
        var ticks = 0
        periodicProbeTask = retryScheduler.scheduleWithFixedDelay({
            try {
                if (serviceFinished.get() || connectEpoch.get() != epoch) {
                    stopPeriodicProbe()
                    return@scheduleWithFixedDelay
                }
                ticks++
                val adb = LocalAdbManager.getInstance(applicationContext)
                if (!adb.hasPairedRecord()) return@scheduleWithFixedDelay

                // Re-try any known candidate ports whose 3s cooldown has expired
                val now = System.currentTimeMillis()
                val candidates = candidateConnectPorts.toList()
                for (p in candidates) {
                    val last = portAttemptTimeMs[p] ?: 0L
                    if (now - last >= PORT_RETRY_COOLDOWN_MS) {
                        tryAutoConnectDiscoveredPort(p)
                        return@scheduleWithFixedDelay
                    }
                }
                // Every 10s (2 ticks), gently re-kick NSD + active probe in case Wi-Fi/mDNS lagged
                if (ticks % 2 == 0 && !autoConnectBusy.get()) {
                    startDiscovery()
                    kickActiveProbe(epoch)
                }
            } catch (_: Throwable) {
            }
        }, 5L, 5L, TimeUnit.SECONDS)
    }

    private fun stopPeriodicProbe() {
        try {
            periodicProbeTask?.cancel(false)
        } catch (_: Throwable) {
        }
        periodicProbeTask = null
    }

    private fun tryAutoConnectDiscoveredPort(port: Int) {
        if (serviceFinished.get() || port !in 1..65535) return
        discoveredConnectPort.set(port)
        candidateConnectPorts.add(port)

        val now = System.currentTimeMillis()
        val prev = portAttemptTimeMs[port] ?: 0L
        if (now - prev < PORT_RETRY_COOLDOWN_MS) return
        if (!autoConnectBusy.compareAndSet(false, true)) return
        portAttemptTimeMs[port] = now

        val adb = LocalAdbManager.getInstance(applicationContext)
        val hasPaired = adb.hasPairedRecord()
        connectExecutor.execute {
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
                // Connect ONLY to 127.0.0.1 loopback (if another LAN phone broadcast this port,
                // loopback connect fails in <5ms with ECONNREFUSED safely!)
                val connected = adb.connectDirect(port)
                if (connected && !serviceFinished.get()) {
                    val msg = "检测到已配对记录，已自动获取端口 $port 并连接成功！点此返回 SeerSkin Studio 即可使用。"
                    finishWithSuccess(msg, "🎉 无线调试已自动连接（端口 $port）！")
                } else if (hasPaired && !serviceFinished.get()) {
                    updateNotification(
                        buildSearchingNotification(
                            title = "正在等待本机端口就绪（已扫到 $port）",
                            body = "将自动重试；如果「无线调试」原本已是开启状态，请尝试关闭再重新开启一次，或点「输入端口/码」直接回复主界面 5 位端口号（如需重新配对也可直接输 6 位配对码）。",
                        )
                    )
                }
            } catch (_: Throwable) {
            } finally {
                autoConnectBusy.set(false)
            }
        }
    }

    /**
     * Serialized NSD service resolution:
     * - API 34+: uses modern `registerServiceInfoCallback` (streaming, never hits FAILURE_ALREADY_ACTIVE);
     * - API 30-33: blocks `resolveExecutor` with `CountDownLatch` so only ONE `resolveService()`
     *   runs at a time, retrying on `FAILURE_ALREADY_ACTIVE (3)`.
     */
    private fun resolveServiceSerialized(
        mgr: NsdManager,
        serviceInfo: NsdServiceInfo,
        isConnectService: Boolean,
    ) {
        if (Build.VERSION.SDK_INT >= 34) {
            registerInfoCallbackApi34(mgr, serviceInfo, isConnectService)
            return
        }
        resolveExecutor.execute {
            if (serviceFinished.get()) return@execute
            for (attempt in 0..2) {
                if (serviceFinished.get()) return@execute
                val latch = CountDownLatch(1)
                var retryNeeded = false
                try {
                    @Suppress("DEPRECATION")
                    mgr.resolveService(
                        serviceInfo,
                        object : NsdManager.ResolveListener {
                            override fun onResolveFailed(si: NsdServiceInfo, errorCode: Int) {
                                Log.w("SeerSkinPair", "resolveService failed (code=$errorCode, connect=$isConnectService)")
                                if (errorCode == NsdManager.FAILURE_ALREADY_ACTIVE) {
                                    retryNeeded = true
                                }
                                latch.countDown()
                            }

                            override fun onServiceResolved(si: NsdServiceInfo) {
                                handleResolvedPort(si.port, isConnectService)
                                latch.countDown()
                            }
                        },
                    )
                    latch.await(2_500L, TimeUnit.MILLISECONDS)
                } catch (e: Throwable) {
                    Log.w("SeerSkinPair", "resolveService exception: ${e.message}")
                    latch.countDown()
                }
                if (!retryNeeded) break
                try {
                    Thread.sleep(250L * (attempt + 1))
                } catch (_: InterruptedException) {
                    break
                }
            }
        }
    }

    @RequiresApi(34)
    private fun registerInfoCallbackApi34(
        mgr: NsdManager,
        serviceInfo: NsdServiceInfo,
        isConnectService: Boolean,
    ) {
        val key = "${if (isConnectService) "C" else "P"}:${serviceInfo.serviceName}"
        if (activeInfoCallbacks.containsKey(key)) return
        val cb = object : NsdManager.ServiceInfoCallback {
            override fun onServiceInfoCallbackRegistrationFailed(errorCode: Int) {
                activeInfoCallbacks.remove(key)
            }

            override fun onServiceUpdated(updated: NsdServiceInfo) {
                handleResolvedPort(updated.port, isConnectService)
            }

            override fun onServiceLost() {
                activeInfoCallbacks.remove(key)
                try {
                    mgr.unregisterServiceInfoCallback(this)
                } catch (_: Throwable) {
                }
            }

            override fun onServiceInfoCallbackUnregistered() {
                activeInfoCallbacks.remove(key)
            }
        }
        activeInfoCallbacks[key] = cb
        try {
            mgr.registerServiceInfoCallback(serviceInfo, resolveExecutor, cb)
        } catch (e: Throwable) {
            activeInfoCallbacks.remove(key)
            Log.w("SeerSkinPair", "registerServiceInfoCallback error: ${e.message}")
        }
    }

    private fun handleResolvedPort(port: Int, isConnectService: Boolean) {
        if (port !in 1..65535 || serviceFinished.get()) return
        if (isConnectService) {
            tryAutoConnectDiscoveredPort(port)
        } else {
            discoveredPort.set(port)
            updateNotification(
                buildSearchingNotification(
                    title = "✅ 已发现配对端口 $port — 直接输 6 位码",
                    body = "无需分屏！点下方「输入端口/码」直接填写屏幕上的 6 位配对码发送即可。",
                    replyLabel = "输入 6 位配对码（端口 $port 已自动锁定）",
                )
            )
        }
    }

    private fun startDiscovery() {
        stopDiscovery()
        if (serviceFinished.get()) return
        try {
            val mgr = getSystemService(Context.NSD_SERVICE) as NsdManager
            nsdManager = mgr

            val connectListener = object : NsdManager.DiscoveryListener {
                override fun onDiscoveryStarted(regType: String) {}
                override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                    resolveServiceSerialized(mgr, serviceInfo, isConnectService = true)
                }
                override fun onServiceLost(serviceInfo: NsdServiceInfo) {}
                override fun onDiscoveryStopped(serviceType: String) {}
                override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                    Log.w("SeerSkinPair", "connect discovery start failed: $errorCode")
                }
                override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
            }
            connectDiscoveryListener = connectListener
            mgr.discoverServices(CONNECT_SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, connectListener)

            val pairListener = object : NsdManager.DiscoveryListener {
                override fun onDiscoveryStarted(regType: String) {}
                override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                    resolveServiceSerialized(mgr, serviceInfo, isConnectService = false)
                }
                override fun onServiceLost(serviceInfo: NsdServiceInfo) {}
                override fun onDiscoveryStopped(serviceType: String) {}
                override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                    Log.w("SeerSkinPair", "pairing discovery start failed: $errorCode")
                }
                override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
            }
            discoveryListener = pairListener
            mgr.discoverServices(PAIRING_SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, pairListener)
        } catch (e: Throwable) {
            Log.w("SeerSkinPair", "startDiscovery error: ${e.message}")
        }
    }

    private fun stopDiscovery() {
        val mgr = nsdManager
        val listener = discoveryListener
        val connListener = connectDiscoveryListener
        discoveryListener = null
        connectDiscoveryListener = null
        if (mgr != null) {
            if (Build.VERSION.SDK_INT >= 34) {
                for ((_, cb) in activeInfoCallbacks) {
                    try {
                        mgr.unregisterServiceInfoCallback(cb as NsdManager.ServiceInfoCallback)
                    } catch (_: Throwable) {
                    }
                }
            }
            activeInfoCallbacks.clear()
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

        // Shortcut: if user typed a single 4~5 digit port (e.g. 38451) and we didn't lock a pairing port,
        // treat it as a direct connect port for an already-paired device!
        if (tokens.size == 1 && tokens[0].all { it.isDigit() }) {
            val singleNum = tokens[0].toIntOrNull()
            val pairPortLocked = discoveredPort.get() in 1..65535
            if (singleNum != null && tokens[0].length in 4..5 && singleNum in 1024..65535 && !pairPortLocked) {
                updateNotification(
                    buildSearchingNotification(
                        title = "正在直连本机端口 $singleNum...",
                        body = "正在使用你输入的 5 位连接端口建立无线调试连接，请稍候...",
                    )
                )
                connectExecutor.execute {
                    try {
                        val adb = LocalAdbManager.getInstance(applicationContext)
                        if (adb.connectDirect(singleNum)) {
                            finishWithSuccess(
                                msg = "已通过端口 $singleNum 直连无线调试成功！点此返回 SeerSkin Studio 即可使用。",
                                title = "🎉 无线调试已直连（端口 $singleNum）！",
                            )
                        } else {
                            updateNotification(
                                buildSearchingNotification(
                                    title = "❌ 端口 $singleNum 连接失败",
                                    body = "请确认填的是无线调试主界面「IP 地址和端口」冒号后的 5 位数字；如果是首次配对请回复「配对端口 6位配对码」。",
                                )
                            )
                        }
                    } catch (e: Throwable) {
                        updateNotification(
                            buildSearchingNotification(
                                title = "❌ 直连出错：${e.message ?: e.javaClass.simpleName}",
                                body = "请检查无线调试是否开启，或点「使用配对码配对设备」重新配对。",
                            )
                        )
                    }
                }
                return
            }
        }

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
                        "已锁定配对端口 $port，请直接回复 6 位数字配对码（例如 123456）。"
                    } else {
                        "已配对可直接回复 5 位连接端口（如 38451）；首次配对请回复「配对端口 6位码」（如 37123 123456）。"
                    },
                )
            )
            return
        }

        if (port !in 1..65535) {
            updateNotification(
                buildSearchingNotification(
                    title = "未自动发现配对端口，请带端口号回复",
                    body = "首次配对请回复「配对端口 6位配对码」（空格隔开，例如 37123 $code）；已配对直接回复主界面 5 位端口号即可。",
                    replyLabel = "例如：37123 $code 或直接 5 位端口",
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

        connectExecutor.execute {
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

                // Auto-connect wireless ADB after successful pairing
                val cPort = discoveredConnectPort.get()
                val connected = (cPort in 1..65535 && adb.connectDirect(cPort)) ||
                    adb.autoConnectWithSavedPort(applicationContext, timeoutSec = 6)
                val msg = if (connected) {
                    "无线调试配对并连接成功！点此返回 SeerSkin Studio 即可开始换肤。"
                } else {
                    "无线调试已配对成功！请返回 SeerSkin Studio 点「直接/自动连接」（或填无线调试主界面的 5 位端口号）。"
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
        const val ACTION_RETRY = "com.minakami.seerskin.action.RETRY_PAIRING"
        const val ACTION_STOP = "com.minakami.seerskin.action.STOP_PAIRING"
        const val KEY_PAIRING_INPUT = "key_pairing_input"
        private const val PAIRING_SERVICE_TYPE = "_adb-tls-pairing._tcp."
        private const val CONNECT_SERVICE_TYPE = "_adb-tls-connect._tcp."
        private const val PORT_RETRY_COOLDOWN_MS = 3_000L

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
