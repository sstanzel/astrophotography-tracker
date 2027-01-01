# Vendored libraries

Built into `tracker_dashboard.html` by `internal/export_html.py`, so the dashboard
needs no internet connection (decided 2027-01-01).

| File | What | Where it came from | Checked |
|---|---|---|---|
| `chart.umd.js` | Chart.js 4.4.1, the charting library (MIT, `chart.js-LICENSE.md`) | `dist/chart.umd.js` in the npm package `https://registry.npmjs.org/chart.js/-/chart.js-4.4.1.tgz` | The tarball matched the npm registry's published sha1 and sha512 on 2027-01-01. File sha256 `74401d738dd3e03ee5dfb3b6841210fe2c4ead8a960c4011ca4ba0b78a9fd8f3` |

To upgrade: download the new tarball, check it against `dist.shasum` and `dist.integrity` in
`https://registry.npmjs.org/chart.js/VERSION`, copy `package/dist/chart.umd.js` here, update
this table, then run `python3 refresh.py --no-scan` and look at every tab's charts.
Check a file against this table with `shasum -a 256 internal/vendor/chart.umd.js`.
