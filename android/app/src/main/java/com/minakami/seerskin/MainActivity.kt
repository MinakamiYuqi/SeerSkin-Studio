package com.minakami.seerskin

import android.content.pm.PackageManager
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import com.minakami.seerskin.ui.SeerSkinTheme
import com.minakami.seerskin.ui.StudioMainScreen
import com.minakami.seerskin.ui.StudioViewModel
import org.conscrypt.Conscrypt
import rikka.shizuku.Shizuku
import java.security.Security

class MainActivity : ComponentActivity() {

    private val vm: StudioViewModel by viewModels()

    private val shizukuPermListener = Shizuku.OnRequestPermissionResultListener { _, grantResult ->
        if (grantResult == PackageManager.PERMISSION_GRANTED) {
            vm.refreshEnvironment(forceReloadCatalog = true)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Ensure Conscrypt TLSv1.3 provider is available for Android 11+ Wireless Debugging ADB
        try {
            if (Security.getProvider("Conscrypt") == null) {
                Security.insertProviderAt(Conscrypt.newProvider(), 1)
            }
        } catch (_: Throwable) {
        }
        try {
            Shizuku.addRequestPermissionResultListener(shizukuPermListener)
        } catch (_: Throwable) {
        }

        setContent {
            SeerSkinTheme(themeMode = vm.themeMode) {
                StudioMainScreen(vm)
            }
        }
    }

    override fun onResume() {
        super.onResume()
        vm.onAppResumed()
    }

    override fun onDestroy() {
        try {
            Shizuku.removeRequestPermissionResultListener(shizukuPermListener)
        } catch (_: Throwable) {
        }
        super.onDestroy()
    }
}
