package ai.cyrene.mobile.runtime

import android.content.Context
import ai.cyrene.mobile.runtime.protocol.StartupProgress
import java.security.DigestInputStream
import org.json.JSONObject
import java.io.File
import java.security.KeyFactory
import java.security.MessageDigest
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.Base64
import java.util.zip.GZIPInputStream

data class RuntimeImageBundle(
    val directory: File,
    val kernel: File,
    val initramfs: File,
    val rootfsTemplate: File,
    val version: String,
    val engine: String,
    val guestArch: String,
    val desktopBackend: Boolean = false,
    val memoryMiB: Int = 256,
    val kernelAppend: String = "console=ttyS0 rdinit=/init panic=-1 loglevel=4",
)

class RuntimeImageVerifier(private val context: Context) {
    private val receipts = context.getSharedPreferences("verified-runtime-assets", Context.MODE_PRIVATE)
    private val install = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime
    // Assets are app-private and immutable after verification. Invalidate on APK
    // update or any file metadata change; never cache writable workspace disks.
    private fun receipt(file: File, digest: String) = "$install:$digest:${file.length()}:${file.lastModified()}"
    private fun verified(
        file: File,
        expected: String,
        report: (StartupProgress) -> Unit,
        pendingReceipts: MutableMap<String, String>,
        stage: String = "verify",
    ): Boolean {
        if (!file.isFile) return false
        if (!file.canWrite() && receipts.getString(file.absolutePath, null) == receipt(file, expected)) return true
        if (sha256(file, report, stage) != expected) return false
        queueReceipt(file, expected, pendingReceipts)
        return true
    }
    private fun queueReceipt(file: File, expected: String, pendingReceipts: MutableMap<String, String>) {
        check(file.setReadOnly()) { "Unable to protect verified runtime asset" }
        pendingReceipts[file.absolutePath] = receipt(file, expected)
    }

    fun verifyAndExtract(report: (StartupProgress) -> Unit = {}): RuntimeImageBundle {
        report(StartupProgress("verify"))
        val assets = context.assets
        val manifestBytes = assets.open("runtime/manifest.json").use { it.readBytes() }
        val signatureBytes = assets.open("runtime/manifest.sig").use { it.readBytes() }
        val publicKeyPem = assets.open("runtime/runtime-public-key.pem").bufferedReader().use { it.readText() }
        val publicKeyBytes = Base64.getMimeDecoder().decode(
            publicKeyPem.replace("-----BEGIN PUBLIC KEY-----", "")
                .replace("-----END PUBLIC KEY-----", "")
        )
        val publicKey = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(publicKeyBytes))
        val signature = Signature.getInstance("SHA256withRSA")
        signature.initVerify(publicKey)
        signature.update(manifestBytes)
        check(signature.verify(signatureBytes)) { "Runtime image manifest signature is invalid" }

        val manifest = JSONObject(manifestBytes.toString(Charsets.UTF_8))
        check(manifest.getString("schema") == "cyrene-runtime-image-v2") { "Unsupported runtime image schema" }
        val output = File(context.filesDir, "qemu-image/${manifest.getString("version")}").apply { mkdirs() }
        val pendingReceipts = LinkedHashMap<String, String>()
        val kernel = extractVerified(output, manifest.getJSONObject("kernel"), report, pendingReceipts)
        val initramfs = extractVerified(output, manifest.getJSONObject("initramfs"), report, pendingReceipts)
        val rootfsTemplate = extractGzipVerified(output, manifest.getJSONObject("rootfs"), report, pendingReceipts)
        val hostResolver = extractVerified(output, manifest.getJSONObject("host_resolver"), report, pendingReceipts)
        val firmware = manifest.getJSONArray("firmware")
        for (index in 0 until firmware.length()) extractVerified(output, firmware.getJSONObject(index), report, pendingReceipts)
        if (pendingReceipts.isNotEmpty()) {
            val editor = receipts.edit()
            pendingReceipts.forEach { (path, value) -> editor.putString(path, value) }
            check(editor.commit()) { "Unable to save asset verification receipt" }
        }
        // Limbo redirects QEMU's absolute host-file reads into this bundle.
        // Install the already signature- and digest-verified resolver input at
        // the exact path used by slirp; do not trust an arbitrary local file.
        val resolverTarget = File(output, "etc/resolv.conf")
        resolverTarget.parentFile?.mkdirs()
        if (!resolverTarget.isFile ||
            resolverTarget.length() != hostResolver.length() ||
            !resolverTarget.readBytes().contentEquals(hostResolver.readBytes())
        ) {
            hostResolver.copyTo(resolverTarget, overwrite = true)
        }
        val desktopBackend = manifest.optBoolean("desktop_backend", false)
        return RuntimeImageBundle(
            directory = output,
            kernel = kernel,
            initramfs = initramfs,
            rootfsTemplate = rootfsTemplate,
            version = manifest.getString("version"),
            engine = manifest.getString("engine"),
            guestArch = manifest.getString("guest_arch"),
            desktopBackend = desktopBackend,
            memoryMiB = manifest.optInt(
                "memory_mib", if (desktopBackend) 4096 else 256,
            ).also {
                require(it in 256..4096) { "Invalid guest memory budget" }
            },
            kernelAppend = manifest.optString("kernel_append", "console=ttyS0 rdinit=/init panic=-1 loglevel=4"),
        )
    }

    private fun extractVerified(
        output: File,
        entry: JSONObject,
        report: (StartupProgress) -> Unit,
        pendingReceipts: MutableMap<String, String>,
    ): File {
        val name = entry.getString("file")
        require(ASSET_NAME_PATTERN.matches(name)) { "Invalid runtime asset name" }
        val expected = entry.getString("sha256")
        val target = File(output, name)
        if (!verified(target, expected, report, pendingReceipts)) {
            val temp = File(output, ".$name.tmp")
            val digest = MessageDigest.getInstance("SHA-256")
            val total = runCatching { context.assets.openFd("runtime/$name").use { it.length } }.getOrDefault(0L)
            report(StartupProgress("assets", 0, total))
            context.assets.open("runtime/$name").use { raw ->
                DigestInputStream(raw, digest).use { input ->
                    temp.outputStream().use { outputStream ->
                        val buffer = ByteArray(IO_BUFFER_BYTES)
                        var done = 0L
                        var lastReported = 0L
                        while (true) {
                            val count = input.read(buffer)
                            if (count < 0) break
                            outputStream.write(buffer, 0, count); done += count
                            if (done - lastReported >= PROGRESS_STRIDE_BYTES) {
                                lastReported = done
                                report(StartupProgress("assets", done, total))
                            }
                        }
                        if (done > lastReported) report(StartupProgress("assets", done, total))
                    }
                }
            }
            check(hex(digest.digest()) == expected) { "Runtime asset digest mismatch: $name" }
            check(temp.renameTo(target) || run {
                temp.copyTo(target, overwrite = true)
                check(sha256(target) == expected) { "Runtime copied asset digest mismatch: $name" }
                temp.delete()
            }) {
                "Unable to install runtime asset: $name"
            }
            queueReceipt(target, expected, pendingReceipts)
        }
        return target
    }

    private fun extractGzipVerified(
        output: File,
        entry: JSONObject,
        report: (StartupProgress) -> Unit,
        pendingReceipts: MutableMap<String, String>,
    ): File {
        val name = entry.getString("file")
        val installedName = entry.getString("installed_file")
        require(ASSET_NAME_PATTERN.matches(name)) { "Invalid runtime asset name" }
        require(ASSET_NAME_PATTERN.matches(installedName)) { "Invalid runtime output name" }
        val expectedCompressed = entry.getString("sha256")
        val expected = entry.getString("unpacked_sha256")
        val target = File(output, installedName)
        if (!verified(target, expected, report, pendingReceipts, "verify_disk")) {
            val temp = File(output, ".$installedName.tmp")
            val compressedDigest = MessageDigest.getInstance("SHA-256")
            val unpackedDigest = MessageDigest.getInstance("SHA-256")
            val size = entry.getLong("size")
            report(StartupProgress("unpack", 0, size))
            // Stream directly from the APK asset through gzip decompression into
            // the sparse image in a single pass, avoiding a multi-GB intermediate copy.
            context.assets.open("runtime/$name").use { raw ->
                DigestInputStream(raw, compressedDigest).use { compressedStream ->
                    GZIPInputStream(compressedStream, IO_BUFFER_BYTES).use { input ->
                        SparseDisk.copy(input, temp, unpackedDigest) { done ->
                            report(StartupProgress("unpack", done, size))
                        }
                    }
                    // Consume any trailing bytes so compressedDigest covers the whole asset.
                    val drain = ByteArray(4096)
                    while (compressedStream.read(drain) >= 0) { /* drain */ }
                }
            }
            check(hex(compressedDigest.digest()) == expectedCompressed) { "Runtime asset digest mismatch: $name" }
            check(temp.length() == size && hex(unpackedDigest.digest()) == expected) { "Runtime unpacked digest mismatch: $installedName" }
            check(temp.renameTo(target) || run {
                temp.inputStream().use { SparseDisk.copy(it, target) }
                check(sha256(target) == expected) { "Runtime copied disk digest mismatch" }
                temp.delete()
            }) {
                "Unable to install runtime output: $installedName"
            }
            queueReceipt(target, expected, pendingReceipts)
        }
        // Reclaim storage left behind by older builds that extracted the .gzip archive to disk.
        File(output, name).takeIf { it.isFile && it != target }?.delete()
        return target
    }

    private fun hex(bytes: ByteArray): String {
        val chars = CharArray(bytes.size * 2)
        for (index in bytes.indices) {
            val value = bytes[index].toInt() and 0xFF
            chars[index * 2] = HEX_CHARS[value ushr 4]
            chars[index * 2 + 1] = HEX_CHARS[value and 0x0F]
        }
        return String(chars)
    }

    private fun sha256(file: File, report: (StartupProgress) -> Unit = {}, stage: String = "verify"): String {
        val size = file.length()
        var done = 0L
        var lastReported = 0L
        report(StartupProgress(stage, 0, size))
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(IO_BUFFER_BYTES)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
                done += count
                if (done - lastReported >= PROGRESS_STRIDE_BYTES) {
                    lastReported = done
                    report(StartupProgress(stage, done, size))
                }
            }
            if (done > lastReported) report(StartupProgress(stage, done, size))
        }
        return hex(digest.digest())
    }

    companion object {
        private const val IO_BUFFER_BYTES = 256 * 1024
        private const val PROGRESS_STRIDE_BYTES = 4L * 1024 * 1024
        private val ASSET_NAME_PATTERN = Regex("[A-Za-z0-9._-]+")
        private val HEX_CHARS = "0123456789abcdef".toCharArray()
    }
}
