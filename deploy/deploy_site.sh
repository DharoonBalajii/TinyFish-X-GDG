#!/bin/sh
# Build the landing page ("landing page/") and publish it to dhelix.site (nginx serves /srv/dhelix/site).
# Run from the repo root on the Mac:  sh deploy/deploy_site.sh
set -eu
cd "$(dirname "$0")/../landing page"
NUMBER="${VITE_WHATSAPP_NUMBER:-916385233509}"   # the DealMate bot's WhatsApp number (public: customers message it)
npm ci --ignore-scripts --no-audit --no-fund >/dev/null
VITE_WHATSAPP_NUMBER="$NUMBER" npm run build >/dev/null 2>&1
COPYFILE_DISABLE=1 tar --no-xattrs -czf - -C dist . | ssh vps 'set -e; NEW=/srv/dhelix/site.new; rm -rf $NEW; mkdir -p $NEW
  tar xzf - --no-same-owner -C $NEW; chmod -R a+rX $NEW
  [ -d /srv/dhelix/site ] && rm -rf /srv/dhelix/site.old && mv /srv/dhelix/site /srv/dhelix/site.old
  mv $NEW /srv/dhelix/site; echo "published $(find /srv/dhelix/site -type f | wc -l) files"'
