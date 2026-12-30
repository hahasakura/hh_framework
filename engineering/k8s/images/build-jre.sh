#!/usr/bin/env bash
# K04 辅助：在具备 Linux JDK 21 的主机上生成最小 JRE 运行时归档。
# 用法：build-jre.sh /path/to/jdk21 /path/to/output/hh-jre.tar.gz
set -euo pipefail
JDK="${1:?usage: build-jre.sh JDK_DIR OUTPUT_TAR}"
OUT="${2:?usage: build-jre.sh JDK_DIR OUTPUT_TAR}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
"$JDK/bin/jlink" \
  --add-modules java.se,jdk.unsupported,jdk.crypto.ec,jdk.zipfs,jdk.httpserver \
  --strip-debug --no-man-pages --no-header-files --compress=2 \
  --output "$TMP/hh-jre"
"$TMP/hh-jre/bin/java" -version
tar -C "$TMP" -czf "$OUT" hh-jre
sha256sum "$OUT"