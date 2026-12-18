package com.minakami.seerskin.storage

import androidx.annotation.Keep
import java.io.BufferedReader
import java.io.InputStreamReader
import kotlin.system.exitProcess

/**
 * Shizuku UserService executing privileged shell (UID 2000 / UID 0) commands cleanly.
 */
@Keep
class ShizukuShellService : IShellBridge.Stub() {
    override fun exec(command: String): String {
        val proc = ProcessBuilder("sh", "-c", command)
            .redirectErrorStream(true)
            .start()
        val sb = StringBuilder()
        BufferedReader(InputStreamReader(proc.inputStream)).use { br ->
            var line: String?
            while (br.readLine().also { line = it } != null) {
                if (sb.isNotEmpty()) sb.append('\n')
                sb.append(line)
            }
        }
        val rc = proc.waitFor()
        return "$rc\n$sb"
    }

    override fun destroy() {
        exitProcess(0)
    }
}
