package ai.cyrene.mobile.desktop

import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayOutputStream

class ProxyRequestTest {
    @Test fun framingPreservesBufferedBodyAndNextRequest() {
        val input = ("POST /api/test HTTP/1.1\r\nContent-Length: 5\r\n\r\nhello" +
            "GET /next HTTP/1.1\r\n\r\n").byteInputStream().buffered()
        val out = ByteArrayOutputStream()
        readRequest(input)!!.copyBody(input, out)
        assertEquals("hello", out.toString())
        assertEquals("GET /next HTTP/1.1", readRequest(input)!!.line)
    }

    @Test fun chunkedUploadPreservesTrailersAndNextRequest() {
        val body = "5;ext=1\r\nhello\r\n0\r\nX-Checksum: yes\r\n\r\n"
        val input = ("POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n" + body +
            "GET /next HTTP/1.1\r\n\r\n").byteInputStream().buffered()
        val out = ByteArrayOutputStream()
        readRequest(input)!!.copyBody(input, out)
        assertEquals(body, out.toString())
        assertEquals("GET /next HTTP/1.1", readRequest(input)!!.line)
    }

    @Test fun rejectsAmbiguousFraming() {
        for (headers in listOf("Content-Length: 1\r\nContent-Length: 2", "Transfer-Encoding: chunked\r\nContent-Length: 1")) {
            assertThrows(IllegalArgumentException::class.java) {
                readRequest(("POST / HTTP/1.1\r\n$headers\r\n\r\n").byteInputStream())
            }
        }
    }

    @Test fun localAssetsRequireExactVersionAndSafePath() {
        val assets = WorkbenchAssets { path ->
            when(path) {
                "workbench/version.txt" -> "build-hash".byteInputStream()
                "workbench/app/compiled/app.js" -> "original bytes".byteInputStream()
                "workbench/app/compiled/chunks/chunk-ABC12345.js" -> "chunk bytes".byteInputStream()
                else -> error("missing")
            }
        }
        fun get(path: String) = assets.response(ProxyRequest("GET $path HTTP/1.1", emptyList()))
        val appResponse = get("/static/app/compiled/app.js?v=build-hash")!!.toString(Charsets.UTF_8)
        assertTrue(appResponse.contains("Cache-Control: public, max-age=31536000, immutable"))
        assertTrue(appResponse.endsWith("original bytes"))
        val chunkResponse = get("/static/app/compiled/chunks/chunk-ABC12345.js")!!.toString(Charsets.UTF_8)
        assertTrue(chunkResponse.contains("Cache-Control: public, max-age=31536000, immutable"))
        assertTrue(chunkResponse.endsWith("chunk bytes"))
        for (path in listOf("/api/health?v=build-hash", "/static/app/compiled/app.js?v=other",
            "/static/app/compiled/app.js", "/static/app/compiled/chunks/../secret.js", "/static/app/../secret?v=build-hash")) assertNull(get(path))
    }

    @Test fun pinnedVendorAssetsRequireExactBuildMatchFirst() {
        val assets = WorkbenchAssets { path ->
            when (path) {
                "workbench/version.txt" -> "build-hash".byteInputStream()
                "workbench/app/fonts.css" -> "font css".byteInputStream()
                "workbench/app/katex/katex.min.css" -> "katex css".byteInputStream()
                "workbench/app/katex/fonts/KaTeX_Main-Regular.woff2" -> "woff2".byteInputStream()
                "workbench/app/marked.min.js" -> "marked js".byteInputStream()
                "workbench/app/compiled/app.js" -> "app js".byteInputStream()
                else -> error("missing")
            }
        }
        // Before the guest HTML proves its build revision matches the APK,
        // unversioned vendor files must still fall back to the backend.
        assertNull(assets.openAsset("GET", "/static/app/katex/katex.min.css"))
        assertNull(assets.openAsset("GET", "/static/app/marked.min.js"))

        // Once an exact-version asset is requested, pinned vendors are served locally.
        val fonts = assets.openAsset("GET", "/static/app/fonts.css?v=build-hash")
        assertNotNull(fonts)
        assertEquals("font css", fonts!!.stream.bufferedReader().readText())

        val katex = assets.openAsset("GET", "/static/app/katex/katex.min.css")
        assertNotNull(katex)
        assertEquals("text/css", katex!!.mime)
        assertEquals("katex css", katex.stream.bufferedReader().readText())

        val woff = assets.openAsset("GET", "/static/app/katex/fonts/KaTeX_Main-Regular.woff2")
        assertNotNull(woff)
        assertEquals("font/woff2", woff!!.mime)

        // App bundles without ?v= still never bypass version matching.
        assertNull(assets.openAsset("GET", "/static/app/compiled/app.js"))
        assertNull(assets.openAsset("GET", "/static/app/katex/katex.min.css", hasRange = true))
    }
}
