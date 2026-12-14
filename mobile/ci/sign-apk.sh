#!/usr/bin/env bash
# The only material pinned in source is the public signing certificate digest.
set -euo pipefail
umask 077
signer="${ANDROID_HOME:?}/build-tools/35.0.0/apksigner"
expected=7df425c0bddf501cea1824fd0385e00ee9949c67e546d71f3862a67c67f7ecad

case "$1" in
  sign)
    : "${ANDROID_KEYSTORE_BASE64:?Missing Android signing key}"
    : "${ANDROID_KEYSTORE_PASSWORD:?Missing Android signing password}"
    key="$(mktemp "${RUNNER_TEMP:?}/cyrene-signing.XXXXXXXX")"
    trap 'rm -- "$key"' EXIT
    printf '%s' "$ANDROID_KEYSTORE_BASE64" | openssl base64 -d -A > "$key"
    unset ANDROID_KEYSTORE_BASE64
    apk="$3"
    "$signer" sign --ks "$key" --ks-type PKCS12 --ks-key-alias cyrene-release \
      --ks-pass env:ANDROID_KEYSTORE_PASSWORD --key-pass env:ANDROID_KEYSTORE_PASSWORD \
      --v4-signing-enabled false --out "$apk" "$2"
    unset ANDROID_KEYSTORE_PASSWORD
    ;;
  verify)
    apk="$2"
    ;;
  *) exit 64 ;;
esac

certs="$("$signer" verify --print-certs "$apk")"
actual="$(printf '%s\n' "$certs" | awk '/^Signer #[0-9]+ certificate SHA-256 digest:/ {print $NF}')"
if [[ "$actual" != "$expected" ]]; then
    echo "Unexpected Android signing certificate. Refusing to publish." >&2
    exit 1
fi
echo "Verified Cyrene Android release signer $actual"
