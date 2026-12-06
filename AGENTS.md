# jrjimenez.edu.ar

Static copy of the WordPress site https://juanramonjimenez-pulgarin.com/, published with GitHub Pages
from the `gh-pages` branch under the domain `jrjimenez.edu.ar` (`CNAME`). Every page must look and read
exactly like the original, except that the domain is `jrjimenez.edu.ar` and the email is
`info@jrjimenez.edu.ar`.

## Syncing with the original site

Never edit the mirrored files (pages, `wp-content/`, `wp-includes/`) by hand: change
`scripts/mirror_site.py` and run it again.

1. Run `python scripts/mirror_site.py` (Python 3 and `curl`). It deletes the previous mirror (everything
   but the files listed in `KEEP`), downloads every page and asset of the live site again, and rewrites
   links to root-relative paths, the domain to `jrjimenez.edu.ar` and the email to
   `info@jrjimenez.edu.ar`. It takes about two minutes.
2. Check its `FAIL` lines. Two are expected, because the original fails the same way: `/deportes/`, a
   broken link on Pilares, and the `logocole-1-raeqjce...` site icons under `uploads/2025/07/elementor/thumbs/`.
3. Serve the folder (`python -m http.server 8765`) and compare every page in a browser with the original,
   on desktop and mobile: same text, same page height, no failed requests (a 404 usually means an asset
   loaded by JavaScript that the script does not detect yet).
4. Commit and push `gh-pages`.

A new file that must survive the sync (like this one) goes into `KEEP` in `scripts/mirror_site.py`.

WordPress backend URLs (`/wp-admin/admin-ajax.php`, `/wp-json/`) keep pointing at the live site on
purpose: a static host cannot process the contact forms, so they submit to WordPress.
