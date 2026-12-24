import ast
import json
import struct
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def test_linux_packages_include_appimage_deb_and_rpm():
    package = json.loads((ROOT / "electron" / "package.json").read_text(encoding="utf-8"))
    targets = {
        (entry["target"], tuple(entry["arch"]))
        for entry in package["build"]["linux"]["target"]
    }

    assert ("AppImage", ("x64",)) in targets
    assert ("deb", ("x64",)) in targets
    assert ("rpm", ("x64",)) in targets
    assert package["build"]["linux"]["artifactName"] == "Cyrene-${version}-x64.${ext}"
    assert package["desktopName"] == "cyrene.desktop"
    assert package["build"]["linux"]["syncDesktopName"] is True
    assert package["build"]["deb"]["afterInstall"] == "scripts/linux-after-install.sh"
    assert package["build"]["rpm"]["afterInstall"] == "scripts/linux-after-install.sh"

    deb_dependencies = set(package["build"]["deb"]["depends"])
    assert {
        "libgtk-3-0",
        "libnotify4",
        "libnss3",
        "libxss1",
        "libxtst6",
        "xdg-utils",
        "libatspi2.0-0",
        "libuuid1",
        "libsecret-1-0",
    } <= deb_dependencies

    rpm_dependencies = set(package["build"]["rpm"]["depends"])
    assert {
        "gtk3",
        "libnotify",
        "nss",
        "libXScrnSaver",
        "(libXtst or libXtst6)",
        "xdg-utils",
        "at-spi2-core",
        "(libuuid or libuuid1)",
    } <= rpm_dependencies


def test_linux_package_uses_hicolor_compatible_icon_sizes():
    package = json.loads((ROOT / "electron" / "package.json").read_text(encoding="utf-8"))
    icon_dir = (ROOT / "electron" / package["build"]["linux"]["icon"]).resolve()

    expected_sizes = (16, 32, 48, 64, 128, 256, 512)
    assert icon_dir == ROOT / "build" / "icons"
    expected_names = {f"{size}x{size}.png" for size in expected_sizes}
    assert {path.name for path in icon_dir.glob("*.png")} == expected_names

    for size in expected_sizes:
        icon = icon_dir / f"{size}x{size}.png"
        data = icon.read_bytes()
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        assert struct.unpack(">II", data[16:24]) == (size, size)


def test_electron_package_includes_main_process_modules():
    package = json.loads((ROOT / "electron" / "package.json").read_text(encoding="utf-8"))

    packaged_files = set(package["build"]["files"])
    assert {
        "automation/agent-cursor.js",
        "automation/app-use.js",
        "backend/backend-port-waiters.js",
        "browser/browser-input.js",
        "browser/browser-keyboard.js",
        "browser/browser-target.js",
        "desktop/host-control.js",
        "main.js",
        "desktop/main-window-lifecycle.js",
    } <= packaged_files


def test_frozen_build_keeps_numpy_native_extensions():
    source = (ROOT / "build" / "cyrene.spec").read_text(encoding="utf-8")
    entrypoint = (ROOT / "build" / "run_cyrene.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    excludes = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "_excludes"
            for target in node.targets
        )
    )

    assert "numpy" not in excludes
    assert '    "numpy",\n' in source
    assert '        "numpy": None,\n' in entrypoint
    assert "critical frozen import" in entrypoint


def test_release_pipeline_smoke_tests_and_publishes_all_linux_packages():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    linux_job = workflow.split("\n  build-linux:\n", 1)[1].split(
        "\n  release:\n", 1
    )[0]

    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "onnxruntime-gpu>=1.26,<1.27" in project
    assert "pip uninstall -y onnxruntime-gpu" not in linux_job
    assert "onnxruntime.__version__.startswith('1.26.')" in linux_job
    assert "'CPUExecutionProvider' in onnxruntime.get_available_providers()" in linux_job
    assert "Smoke test packaged AppImage UI" in workflow
    assert "--appimage-extract-and-run" in workflow
    assert "--no-sandbox" in workflow
    assert "--desktop-smoke-test" in workflow
    assert "Install and smoke test Debian package" in workflow
    assert "signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg" in linux_job
    apt_update = 'sudo apt-get "${apt_options[@]}" -o APT::Update::Error-Mode=any update'
    apt_install = 'sudo apt-get "${apt_options[@]}" install -y ./dist-electron/Cyrene-*-x64.deb'
    assert linux_job.index(apt_update) < linux_job.index(apt_install)
    assert "stat -c '%u:%a' /opt/Cyrene/chrome-sandbox" in workflow
    assert "/opt/Cyrene/cyrene" in workflow
    assert "config.enc.missing-key.bak" in workflow
    assert "data/.config_key" in workflow
    assert "Install and smoke test RPM package" in workflow
    assert "fedora:latest" in workflow
    assert "build/linux-rpm-release-smoke.sh" in workflow
    assert "name: linux-packages" in workflow
    assert "dist-electron/Cyrene-*-x64.AppImage" in workflow
    assert "dist-electron/Cyrene-*-x64.deb" in workflow
    assert "dist-electron/Cyrene-*-x64.rpm" in workflow
    assert linux_job.index("Smoke test packaged AppImage UI") < linux_job.index(
        "Publish Linux AppImage"
    )
    assert linux_job.index("Install and smoke test Debian package") < linux_job.index(
        "Publish Linux Debian package"
    )
    assert linux_job.index("Install and smoke test RPM package") < linux_job.index(
        "Publish Linux RPM package"
    )

    rpm_smoke = (ROOT / "build" / "linux-rpm-release-smoke.sh").read_text(
        encoding="utf-8"
    )
    assert "dnf install -y" in rpm_smoke
    assert "dbus-daemon" in rpm_smoke
    assert "/opt/Cyrene/resources/python-bundle/Cyrene --smoke-test" in rpm_smoke
    assert "Cyrene smoke test OK: v" in rpm_smoke
    assert "numpy=[0-9]+\\.[0-9]+" in rpm_smoke
    assert "dbus-run-session" in rpm_smoke
    assert "/opt/Cyrene/cyrene --no-sandbox --desktop-smoke-test" in rpm_smoke
    assert 'CYRENE_TEMP_DIR/cyrene_error.log' in rpm_smoke
    assert "SMOKE TEST FAILED|DESKTOP_SMOKE_TEST=failed" in rpm_smoke
    assert "DESKTOP_SMOKE_TEST=ok" in rpm_smoke
    assert "LINUX_RPM_INSTALL_SMOKE_TEST=ok" in rpm_smoke


def test_linux_desktop_uses_gpu_by_default_with_explicit_software_fallback():
    main = (ROOT / "electron" / "main.js").read_text(encoding="utf-8")

    assert "CYRENE_DISABLE_HARDWARE_ACCELERATION === '1'" in main
    assert "CYRENE_ENABLE_HARDWARE_ACCELERATION" not in main
    assert "app.disableHardwareAcceleration()" in main
    linux_fallback = main.split(
        "if (isLinux && process.env.CYRENE_DISABLE_HARDWARE_ACCELERATION === '1')",
        1,
    )[1].split("}", 1)[0]
    assert "app.disableHardwareAcceleration()" in linux_fallback
    assert "sandboxStat.uid === 0" in main
    assert "(sandboxStat.mode & 0o4000) !== 0" in main
    assert "app.commandLine.appendSwitch('no-sandbox')" in main
    assert "function installWindowDiagnostics(window, label)" in main
    assert "'console-message'" in main
    assert "'preload-error'" in main
    assert "renderer-${level}" in main
    assert "'did-fail-load'" in main
    assert "'render-process-gone'" in main
    assert "? 'electron-terminal-soak-profile'" in main
    assert ": 'electron-smoke-profile';" in main
    assert "app.setPath('userData', path.join(getCyreneTempDir(), profile))" in main
    assert "state.rootChildren < 1" in main
    assert "state.launchScreenPresent" in main
    assert "const renderTimeoutMs = 90000;" in main
    assert "Date.now() - startedAt >= ${renderTimeoutMs}" in main
    assert "nonWhitePixels < 100" in main
    assert "Post-load smoke validation failed" in main


def test_linux_desktop_follows_wayland_and_reveals_after_navigation():
    main = (ROOT / "electron" / "main.js").read_text(encoding="utf-8")

    assert "String(process.env.XDG_SESSION_TYPE || '').toLowerCase() === 'wayland'" in main
    assert "process.env.WAYLAND_DISPLAY" in main
    assert "app.commandLine.appendSwitch('ozone-platform', 'wayland')" in main
    assert "app.commandLine.appendSwitch('ozone-platform', 'x11')" not in main

    loaded = main.split(
        "await loadWindowUrl(win, url, { timeoutMs: backendStartupTimeoutMs });",
        1,
    )[1].split("if (isTerminalLifecycleSoakTest)", 1)[0]
    assert "if (!launchHidden)" in loaded
    assert "win.show()" in loaded
    assert "if (win.isMinimized()) win.restore()" in loaded
    assert "win.focus()" in loaded
    assert main.count("await runDesktopSmokeTest(win);") == 2
    window_options = main.split("const windowOptions = {", 1)[1].split(
        "const win = new BrowserWindow(windowOptions);", 1
    )[0]
    assert "if (isLinux)" in window_options
    assert "const iconPath = getNotificationIconPath();" in window_options
    assert "if (iconPath) windowOptions.icon = iconPath;" in window_options


def test_linux_appimage_update_targets_the_image_instead_of_temporary_mount():
    main = (ROOT / "electron" / "main.js").read_text(encoding="utf-8")

    resolver = main.split("function getCurrentAppExecutablePath() {", 1)[1].split(
        "\n}", 1
    )[0]
    assert "isLinux && process.env.APPIMAGE" in resolver
    assert "path.resolve(process.env.APPIMAGE)" in resolver
    assert "return app.getPath('exe');" in resolver
    assert "CYRENE_APP_EXECUTABLE: getCurrentAppExecutablePath()," in main


def test_linux_install_script_repairs_chromium_sandbox_permissions():
    script = (ROOT / "electron" / "scripts/linux-after-install.sh").read_text(
        encoding="utf-8"
    )

    assert 'sandbox_path="/opt/Cyrene/chrome-sandbox"' in script
    assert 'chown root:root "$sandbox_path"' in script
    assert 'chmod 4755 "$sandbox_path"' in script


def test_frozen_build_bundles_and_executes_codex_runtime():
    spec = (ROOT / "build" / "cyrene.spec").read_text(encoding="utf-8")
    entrypoint = (ROOT / "build" / "run_cyrene.py").read_text(encoding="utf-8")

    # The Codex CLI is downloaded on demand by cyrene.model.codex_cli:
    # the SDK stays bundled, the CLI binary is excluded, and the smoke test
    # verifies the on-demand downloader imports in the frozen build.
    assert '"openai_codex"' in spec
    assert '"codex_cli_bin"' in spec
    assert "bundled_codex_path" not in entrypoint
    assert "import cyrene.model.codex_cli as _codex_cli" in entrypoint
    assert "codex_runtime=on-demand" in entrypoint
