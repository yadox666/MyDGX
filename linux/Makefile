UUID := mydgx-tray@yadox666.github.io
EXT := $(UUID)
MO := $(EXT)/locale/en/LC_MESSAGES/mydgx-tray.mo
JS := $(shell find $(EXT) -name '*.js')

.PHONY: all po check test prefs-test live-test live-recovery-test install uninstall pack release clean

all: $(MO)

po:
	python3 scripts/build-po.py

$(MO): po/en.po
	mkdir -p $(dir $@)
	msgfmt --check -o $@ $<

po/en.po: $(JS) po/en-extra.json scripts/build-po.py
	python3 scripts/build-po.py

check: po
	@for f in $(JS); do node --check "$$f" || exit 1; done
	python3 -c "import json; json.load(open('$(EXT)/metadata.json'))"
	@echo "OK"

# A throwaway HOME keeps the real ~/.MyDGX and keyring out of the tests.
test:
	@tmp=$$(mktemp -d -t mydgx-test.XXXXXX) && \
	HOME=$$tmp DBUS_SESSION_BUS_ADDRESS=disabled: gjs -m tests/run.js; \
	status=$$?; rm -rf "$$tmp"; exit $$status

# Builds the preferences window with GTK4/libadwaita outside GNOME Shell.
prefs-test:
	@tmp=$$(mktemp -d -t mydgx-test.XXXXXX) && cp -R $(EXT) "$$tmp/ext" && \
	printf 'export class ExtensionPreferences {\n  constructor(metadata) { this.metadata = metadata; }\n  gettext(text) { return text; }\n}\n' > "$$tmp/ext/stub-prefs.js" && \
	sed -i.bak "s#resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js#./stub-prefs.js#" "$$tmp/ext/prefs.js" && \
	HOME=$$tmp DBUS_SESSION_BUS_ADDRESS=disabled: MYDGX_PREFS_COPY="$$tmp/ext" gjs -m tests/prefs-smoke.js; \
	status=$$?; rm -rf "$$tmp"; exit $$status

# Needs MYDGX_LIVE_HOST, MYDGX_LIVE_USER and MYDGX_LIVE_IDENTITY (absolute path); optional
# MYDGX_LIVE_PORT, MYDGX_LIVE_PUBLIC_HOST, MYDGX_LIVE_PUBLIC_PORT, MYDGX_LIVE_KNOWN_HOSTS.
# /tmp keeps the ControlMaster socket path under the 104-byte limit on macOS.
live-test:
	@tmp=$$(mktemp -d /tmp/mydgx-test.XXXXXX) && mkdir -p -m 700 "$$tmp/.MyDGX" && \
	if [ -n "$$MYDGX_LIVE_KNOWN_HOSTS" ]; then cp "$$MYDGX_LIVE_KNOWN_HOSTS" "$$tmp/.MyDGX/known_hosts"; fi; \
	HOME=$$tmp DBUS_SESSION_BUS_ADDRESS=disabled: gjs -m tests/live.js; \
	status=$$?; rm -rf "$$tmp"; exit $$status

# Same variables plus MYDGX_LIVE_HOSTNAME and MYDGX_LIVE_KNOWN_HOSTS (required): moved Spark,
# changed host key and busy local port, against a real DGX.
live-recovery-test:
	@tmp=$$(mktemp -d /tmp/mydgx-test.XXXXXX) && mkdir -p -m 700 "$$tmp/.MyDGX" && \
	cp "$$MYDGX_LIVE_KNOWN_HOSTS" "$$tmp/.MyDGX/known_hosts" && \
	HOME=$$tmp DBUS_SESSION_BUS_ADDRESS=disabled: gjs -m tests/live-recovery.js; \
	status=$$?; rm -rf "$$tmp"; exit $$status

install: $(MO)
	./install.sh

uninstall:
	./install.sh --uninstall

pack: $(MO)
	mkdir -p dist
	./scripts/stage-assets.sh $(EXT) --source
	rm -f dist/$(UUID).shell-extension.zip
	cd $(EXT) && zip -qr ../dist/$(UUID).shell-extension.zip . -x '*.DS_Store'
	@echo "dist/$(UUID).shell-extension.zip"

# MyDGXTray-<version>-gnome.zip + .sha256 for the tray-v<version> GitHub Release (used by the updater).
release:
	./scripts/package-release.sh

clean:
	rm -rf dist
