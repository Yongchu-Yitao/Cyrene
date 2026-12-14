package ai.cyrene.mobile.desktop

import ai.cyrene.mobile.R
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.core.content.FileProvider
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/** Process-owned transfer. The host RPC may fetch and inspect releases but cannot install them. */
internal object ApkUpdates {
    private class SignerMismatch : SecurityException("Different APK signing key")

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private data class Transfer(val release: ApkRelease) {
        @Volatile var downloaded = 0L
        @Volatile var verified = false
        @Volatile var failure: String? = null
    }
    private var current: Transfer? = null

    // Called on the main thread by the authorized Workbench host.
    fun request(context: Context, method: String, args: JSONObject): JSONObject {
        val release = ApkRelease(args.getString("version"), args.getLong("size"), args.getString("sha256"))
        val previous = current
        val transfer = when {
            previous != null && previous.release == release &&
                (method == "apkProgress" || previous.failure == null) -> previous
            method == "apkDownload" && (previous == null || previous.failure != null || previous.verified) ->
                Transfer(release).also {
                    current = it
                    scope.launch { download(context, it) }
                }
            else -> return JSONObject().put("ok", false).put("error", context.getString(R.string.apk_invalid))
        }
        transfer.failure?.let { return JSONObject().put("ok", false).put("error", it) }
        val done = transfer.verified
        return JSONObject().put("ok", true).put("done", done).put("downloaded", transfer.downloaded)
            .put("sha256", if (done) release.sha256 else "")
    }

    fun ready(context: Context, digest: String): ApkRelease? {
        current?.let { return it.takeIf { it.verified && it.release.sha256 == digest }?.release }
        // Android can reclaim the UI process while the guest service stays alive.
        // installIntent still checks the entire file and installed signer.
        if (!Regex("[a-f0-9]{64}").matches(digest)) return null
        val suffix = "-$digest.apk"
        val cached = File(context.filesDir, "apk-update").listFiles()
            ?.singleOrNull { it.name.endsWith(suffix) } ?: return null
        return runCatching { ApkRelease(cached.name.removeSuffix(suffix), cached.length(), digest) }.getOrNull()
    }

    fun removeInstalled(context: Context) {
        val version = context.packageManager.getPackageInfo(context.packageName, 0).versionName ?: return
        File(context.filesDir, "apk-update").listFiles()?.filter {
            it.name.matches(Regex(Regex.escape(version) + "-[a-f0-9]{64}\\.apk"))
        }?.forEach { it.delete() }
    }

    private fun file(context: Context, release: ApkRelease) =
        File(context.filesDir, "apk-update/${release.version}-${release.sha256}.apk")

    @Synchronized private fun download(context: Context, transfer: Transfer) {
        val release = transfer.release
        val target = file(context, release)
        val preferences = context.getSharedPreferences("apk-updates", Context.MODE_PRIVATE)
        try {
            // A new app install or a replacement release asset gets a fresh check.
            val installedAt = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime
            val rejected = "$installedAt:${release.sha256}"
            if (preferences.getString("signer-mismatch", null) == rejected) {
                transfer.failure = context.getString(R.string.apk_signer)
                return
            }
            release.fetch(target) { transfer.downloaded = it }
            try {
                verifyPackage(context, target, release)
            } catch (mismatch: SignerMismatch) {
                preferences.edit().putString("signer-mismatch", rejected).apply()
                throw mismatch
            }
            transfer.downloaded = release.size
            transfer.verified = true
        } catch (error: Exception) {
            target.delete()
            transfer.failure = when (error) {
                is SignerMismatch -> context.getString(R.string.apk_signer)
                is java.io.IOException -> context.getString(R.string.apk_download_failed)
                else -> context.getString(R.string.apk_invalid)
            }
        }
    }

    private fun verifyPackage(context: Context, file: File, release: ApkRelease) {
        val manager = context.packageManager
        val flags = PackageManager.GET_SIGNING_CERTIFICATES
        val installed = manager.getPackageInfo(context.packageName, flags)
        val candidate = checkNotNull(manager.getPackageArchiveInfo(file.path, flags))
        check(candidate.packageName == installed.packageName && candidate.versionName == release.version &&
            candidate.longVersionCode > installed.longVersionCode)
        if (!sameSigners(checkNotNull(installed.signingInfo).apkContentsSigners.toSet(),
                checkNotNull(candidate.signingInfo).apkContentsSigners.toSet())) {
            throw SignerMismatch()
        }
    }

    internal fun <T> sameSigners(installed: Set<T>, candidate: Set<T>) =
        candidate.isNotEmpty() && installed == candidate

    suspend fun installIntent(context: Context, release: ApkRelease): Intent = withContext(Dispatchers.IO) {
        val target = file(context, release)
        check(release.matches(target))
        verifyPackage(context, target, release)
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.updates", target)
        Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            .putExtra(Intent.EXTRA_RETURN_RESULT, true)
    }
}
