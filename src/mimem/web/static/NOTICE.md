# Vendored files

`htmx.min.js` is htmx 2.0.11, copied unmodified from `package/dist/htmx.min.js` in the npm tarball
https://registry.npmjs.org/htmx.org/-/htmx.org-2.0.11.tgz (tarball integrity
`sha512-Thx/WtpeOQqSrqBCw/A1cwGJGg4UrVa3+sW0GmrM3p4gJgO89ecH4qtbnyzDDWFvBTqjnIMCgELTNt636dtamA==`,
file SHA-256 `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717`).

It is licensed under the Zero-Clause BSD licence; the text is in `htmx.LICENSE.txt`.

Vendored rather than loaded from a CDN so the app works with no network once installed, and so
there is no JavaScript build step. To upgrade, fetch the new tarball from the npm registry,
replace the file, and update the version and hashes above.
