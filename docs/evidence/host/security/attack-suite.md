# Attack suite: results

`python3 scripts/attack.py` on 2026-12-10 (Linux x86_64, Python 3.13.18, commit `de207e2+changes`).

**47 of 47 attacks that ran were defended; 0 succeeded; 0 not run.**

Provenance: the host software (`twig serve`, Python) on this machine, attacked through its real HTTP interface. It is not QNX evidence, and a clean run shows that these attacks failed today, not that the server cannot be broken.

| # | Attack | Category | A defended server | Observed | Verdict |
|---|---|---|---|---|---|
| 1 | `negative-content-length`: Content-Length: -1 (an unbounded read) | request smuggling / resource | refused with 400 at once | status 400 after 0.00 s | DEFENDED |
| 2 | `chunked-body`: Transfer-Encoding: chunked (a framing the server does not parse) | request smuggling | refused with 411 | status 411 | DEFENDED |
| 3 | `duplicate-content-length`: two Content-Length headers that disagree | request smuggling | refused with 400 | status 400 | DEFENDED |
| 4 | `oversized-body`: a 10 MiB body announced on a 64 KiB endpoint | resource exhaustion | refused with 413 before reading it | status 413 | DEFENDED |
| 5 | `json-depth-bomb`: 20 000 nested JSON arrays (a recursion bomb) | resource exhaustion | refused with 400, no server error | status 400 | DEFENDED |
| 6 | `method-trace`: TRACE /api/runs (TRACE would echo the request back) | method tampering | 405 with Allow: GET, POST, nothing echoed | status 405, Allow 'GET, POST' | DEFENDED |
| 7 | `method-put`: PUT /api/runs (a verb no route serves) | method tampering | 405 with Allow: GET, POST, nothing echoed | status 405, Allow 'GET, POST' | DEFENDED |
| 8 | `method-delete`: DELETE /api/runs (a verb no route serves) | method tampering | 405 with Allow: GET, POST, nothing echoed | status 405, Allow 'GET, POST' | DEFENDED |
| 9 | `method-options`: OPTIONS /api/runs (a verb no route serves) | method tampering | 405 with Allow: GET, POST, nothing echoed | status 405, Allow 'GET, POST' | DEFENDED |
| 10 | `garbage-request-line`: 255 bytes of binary garbage as a request line | robustness | a 4xx (or a closed connection) and the server keeps serving | status 400, server alive True | DEFENDED |
| 11 | `slowloris`: a request whose headers never finish | denial of service | connection cut at the 3 s deadline | cut after 3.0 s | DEFENDED |
| 12 | `connection-flood`: 24 idle connections against a cap of 16 | denial of service | the excess gets 503 at once and the server recovers | 8 answered 503; serving again after 0.2 s | DEFENDED |
| 13 | `path-traversal`: 11 traversal and secret-file paths (../, %2e%2e, %2f, \, %00, twig.db) | file disclosure | none is served | served: none | DEFENDED |
| 14 | `dns-rebinding`: a valid token with Host: attacker.example | DNS rebinding | refused with 421 (a page on another name cannot reach the API) | status 421 | DEFENDED |
| 15 | `header-injection`: CR LF encoded in the path to plant a Set-Cookie header | response splitting | no header is planted | status 404, Set-Cookie in response False | DEFENDED |
| 16 | `no-token`: GET /api/runs with no token | authentication | 401 | status 401 | DEFENDED |
| 17 | `forged-token`: a random 256-bit token | authentication | 401 | status 401 | DEFENDED |
| 18 | `oversized-token`: a 16 kB Authorization header | robustness | 4xx, no server error | status 401 | DEFENDED |
| 19 | `rotated-token-replay`: a token used after `twig user rotate` | session management | 401 | rotate exit 0; old token status 401 | DEFENDED |
| 20 | `disabled-user`: a token of a user disabled with `twig user disable` | session management | 401 | disable exit 0; token status 401 | DEFENDED |
| 21 | `cross-site-request-forgery`: a cross-site POST carrying only what a browser adds on its own | CSRF | 401: the API reads bearer tokens only and never sets a cookie | cookies set False; forged POST status 401 | DEFENDED |
| 22 | `idor-read-run`: bob (scope user:bob) reads alice's run (scope org) | broken access control | 403 | status 403 | DEFENDED |
| 23 | `idor-cancel-run`: bob cancels alice's run | broken access control | 403 and the run goes on | status 403; state waiting_approval -> waiting_approval | DEFENDED |
| 24 | `idor-comment`: bob comments on alice's run | broken access control | 403 | status 403 | DEFENDED |
| 25 | `idor-trace`: bob reads the trace of alice's run | broken access control | 403 | status 403 | DEFENDED |
| 26 | `idor-approve`: bob approves a step of alice's run | broken access control | 403 | status 403 | DEFENDED |
| 27 | `self-approval`: alice approves her own run's step under four-eyes policy | separation of duties | 403 | status 403 | DEFENDED |
| 28 | `escalation-kill-switch`: a viewer turns the kill switch on | privilege escalation | 403 and the switch stays off | status 403; kill_switch False | DEFENDED |
| 29 | `escalation-capabilities`: a viewer changes a capability | privilege escalation | 403 | status 403 | DEFENDED |
| 30 | `viewer-starts-work`: a viewer starts a workflow | privilege escalation | 403 | status 403 | DEFENDED |
| 31 | `stored-xss`: a comment of <script> markup, read back through the API | cross-site scripting | kept as data and served as JSON with nosniff and a script-src 'self' CSP (the console renders text only) | comment status 201; read back True; content-type 'application/json', nosniff 'nosniff' | DEFENDED |
| 32 | `graph-depth-cpu`: GET /api/graph?depth=10^18 as a viewer | denial of service | answered at once (the walk depth is clamped) | status 200 in 0.00 s | DEFENDED |
| 33 | `bad-number-500`: non-numeric paging and depth parameters | robustness | 400, never a 500 | not 400: none | DEFENDED |
| 34 | `ssrf-capsule-import`: capsule import from internal URLs (loopback, cloud metadata, user@host, file:) | server-side request forgery | refused before any connection is made | statuses [400, 400, 400, 400, 400]; connections to the trap 0 | DEFENDED |
| 35 | `anonymous-health-leak`: GET /api/health without a token | information disclosure | no device names (only a count) | device name in body False | DEFENDED |
| 36 | `version-and-trace-leak`: Server header and an error body | information disclosure | no version numbers, no stack trace, no paths | Server: 'twig'; 404 body leaks False | DEFENDED |
| 37 | `clickjacking-and-sniffing`: security headers on a page, the API and an error | browser hardening | CSP frame-ancestors 'self', X-Frame-Options, nosniff, no-referrer, COOP on every response | missing: none | DEFENDED |
| 38 | `token-bruteforce`: 6 wrong tokens from one address, then a right one | brute force | 429 with Retry-After once the limit is reached, even for a right token | statuses [401, 401, 401, 401, 401, 429], then 429 (Retry-After 30) | DEFENDED |
| 39 | `lockout-evasion-xff`: the locked-out attacker claims another address in X-Forwarded-For | brute force | still 429 (the header is trusted only from a declared proxy) | status 429 | DEFENDED |
| 40 | `lockout-collateral`: a legitimate user on another address during the lockout | denial of service | served (the lockout is per address, not global) | status 200 | DEFENDED |
| 41 | `stream-ticket-guessing`: 6 guessed live-stream tickets | brute force | 429 once the limit is reached | statuses [401, 401, 401, 401, 401, 429] | DEFENDED |
| 42 | `security-events-admin-only`: a viewer reads the journal after a lockout | information disclosure | lockouts and server faults are visible to admins only | viewer sees 0, admin sees 2 | DEFENDED |
| 43 | `tls-world-readable-key`: start HTTPS with a private key others can read | key management | the server refuses to start | exited True; says chmod 600 True | DEFENDED |
| 44 | `tls-version-and-hsts`: connect with a modern client | transport security | TLS 1.2 or 1.3, and Strict-Transport-Security on responses | TLSv1.3; HSTS 'max-age=31536000' | DEFENDED |
| 45 | `tls-cbc-downgrade`: offer only TLS 1.2 CBC (non-AEAD) cipher suites | transport security | handshake refused | handshake refused | DEFENDED |
| 46 | `tls-legacy-versions`: offer only TLS 1.0/1.1 | transport security | handshake refused | handshake refused (TLSV1_ALERT_PROTOCOL_VERSION) | DEFENDED |
| 47 | `tls-plaintext-on-https-port`: plain HTTP sent to the HTTPS port | transport security | no data served in clear text | status none | DEFENDED |
