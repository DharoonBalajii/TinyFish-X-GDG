# DealMate landing page

The website at **[dhelix.site](https://dhelix.site)**. It's a Vite + React + Tailwind page that introduces DealMate and sends visitors to the WhatsApp bot.

<p align="center">
  <img src="public/assets/qr.svg" width="200" alt="QR code that opens a WhatsApp chat with DealMate"><br>
  Scan to chat with DealMate on WhatsApp: <a href="https://wa.me/916385233509">wa.me/916385233509</a>
</p>

## Links

| What | Link |
| --- | --- |
| Landing page | [dhelix.site](https://dhelix.site) |
| Chat with DealMate on WhatsApp | [wa.me/916385233509](https://wa.me/916385233509?text=hi) (+91 63852 33509) |
| Live dashboard (read-only, anonymised) | [dhelix.site/admin/](https://dhelix.site/admin/) |
| Sample results page (a real check from 14 Dec 2026, 2:50 PM IST) | [dhelix.site/r/48b86d03…](https://dhelix.site/r/48b86d0336904ba9926e3cda20628e10) |
| Terms and Conditions | [dhelix.site/terms.html](https://dhelix.site/terms.html) |
| Privacy Policy | [dhelix.site/privacy.html](https://dhelix.site/privacy.html) |
| Source code | [github.com/DharoonBalajii/TinyFish-X-GDG](https://github.com/DharoonBalajii/TinyFish-X-GDG) |

## Files

- `index.html`, `src/main.tsx`, `src/style.css`: the landing page.
- `terms.html`, `privacy.html`, `src/legal.css`: the legal pages.
- `public/assets/`: the logo, product photos and `qr.svg`, the WhatsApp QR code.
- `src/config/assets.ts`: which picture goes in which slot.
- `ASSET_CHECKLIST.md`: what each picture slot needs.

The WhatsApp buttons read the bot's number from `VITE_WHATSAPP_NUMBER` at build time. If the number changes, replace `public/assets/qr.svg` too.

## Run it locally

```sh
cd "landing page"
npm ci
npm run dev                     # http://localhost:5173
```

## Publish to dhelix.site

From the repo root:

```sh
sh deploy/deploy_site.sh
```

The script:
1. builds the page with the bot's number;
2. copies `dist/` to the server, where nginx serves it from `/srv/dhelix/site`;
3. swaps the new copy in at once, keeping the previous copy as `site.old`.

The results pages (`/r/…`), the dashboard (`/admin/`) and the price-alert webhooks (`/hooks/`) on the same domain come from the Python price service, not from this folder (see the main [README](../README.md)).
