#!/usr/bin/env bash
# Unit checks for the tray's non-UI logic. Works with the Command Line Tools alone (no XCTest):
# compiles the app sources, with @main removed, together with Tests/MyDGXTrayTests/main.swift.
set -euo pipefail
cd "$(dirname "$0")/.."
out=".build/mydgx-tray-tests"
mkdir -p .build
sources=()
for file in Sources/MyDGXTray/*.swift; do
  [[ "$(basename "$file")" == "MyDGXTrayApp.swift" ]] || sources+=("$file")
done
sed 's/^@main$//' Sources/MyDGXTray/MyDGXTrayApp.swift >.build/MyDGXTrayApp-tests.swift
swiftc -swift-version 5 -suppress-warnings -o "$out" "${sources[@]}" .build/MyDGXTrayApp-tests.swift \
  Tests/MyDGXTrayTests/main.swift
"$out"
