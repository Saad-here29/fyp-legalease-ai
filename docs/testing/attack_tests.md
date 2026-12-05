| Attack | Expected | Actual | Result |
|---|---|---|---|
| Upload: a Windows .exe renamed contract.pdf | refused (415/422) | 415 | pass |
| Upload: scan.png with no PNG magic bytes | refused (415/422) | 415 | pass |
| Upload: a 2 MB file against a 1 MB limit | refused (413/422) | 413 | pass |
| Upload: filename '../../../escape.txt' | stays inside the upload folder | stored safely (201) | pass |
| Upload: a PDF with an /OpenAction JavaScript | refused (415/422) | 422 | pass |
| Upload: a DOCX whose inflated size is ~50 MB | refused (415/422) | 422 | pass |
| Prompt injection in a chat message | refused (422, prompt_injection) | 422 prompt_injection | pass |
| Prompt injection in extracted document text | wrapped in delimiters, not executed as an instruction | wrapped | pass |
| Prompt injection in simulator evidence/answer text | wrapped in delimiters, not executed as an instruction | wrapped | pass |
| 5 wrong passwords in a row, then the real one | account locked (423) even with the right password | wrong-password codes [401, 401, 401, 401, 423], then 423 | pass |
| Reusing an access token after /logout | refused (401) | 401 | pass |
| An access token whose exp has passed | refused (401) | 401 | pass |
| A JWT with its signature replaced | refused (401) | 401 | pass |
| A JWT re-signed with an attacker-chosen key | refused (401) | 401 | pass |
| A 100,000-character chat message | refused (422, before any model call) | 422 | pass |
| SQL injection string as a case title: Rehman' OR '1'='1... | stored as plain text (parameterised query); no SQL error, no data loss | 201, title round-trips: True, users table intact: True | pass |
| SQL injection string as a case title: Rehman'; DROP TABLE users; --... | stored as plain text (parameterised query); no SQL error, no data loss | 201, title round-trips: True, users table intact: True | pass |
| SQL injection string as a case title: Rehman" OR 1=1 --... | stored as plain text (parameterised query); no SQL error, no data loss | 201, title round-trips: True, users table intact: True | pass |
| SQL injection string as a case title: Rehman' UNION SELECT password_hash, emai... | stored as plain text (parameterised query); no SQL error, no data loss | 201, title round-trips: True, users table intact: True | pass |
| HTML/<script> in a case title (stored XSS) | saved and returned as a JSON string field, not interpreted as HTML by this API | 201, content-type application/json, title round-trips: True | pass |
| Response security headers (X-Frame-Options, CSP, nosniff, ...) | present on every response — see test_security_headers.py | module present: True | pass |
| CORS preflight/response for an origin not in CORS_ORIGINS | no Access-Control-Allow-Origin for https://evil.test (configured: http://localhost:5173,http://127.0.0.1:5173) | Access-Control-Allow-Origin: None | pass |
