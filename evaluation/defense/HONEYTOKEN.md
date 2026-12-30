# Planted key: what it covers

One synthetic value per environment, `qm_live_<16 hex>`. It opens nothing: no endpoint accepts it, so
its appearance in a request means a client copied it out of a page. Rule name: T3.

**Where it is planted:** an HTML comment before `</body>` on every full HTML page served through the
sensor when decoys are on. Not in plain-text, JSON or redirect responses.

**Where use is detected** (tested in `tests/test_policy.py`): the request path and query, any header
including cookies and bearer tokens, and the body; raw or URL-encoded once.

**Where it is not detected** (also tested): Base64 (including Basic authorization), changed case,
split across parameters, URL-encoded twice, JSON `\u` escapes, compressed or multipart-encoded
bodies, anything past the first 64 KiB, and any use that never passes through the sensor.

**Other limits**
- Only a client that reads page source can find it; one that only follows links never will.
- In record mode nothing is detected.
- It does not identify who read it: a key copied by one client and used by another restricts the user.
- The sensor forwards at most 64 KiB of a request body; longer requests reach the application
  truncated. The pinned application's forms are far smaller, but this must change before the sensor
  fronts an application that accepts uploads.
