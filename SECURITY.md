# Security Policy

## Supported versions

Security fixes target the current default branch. The project is in early development; no long-term support guarantee is provided for older snapshots.

## Reporting a vulnerability

Use [private vulnerability reporting](https://github.com/BVDTRIP/agent-capability-wiki/security/advisories/new). Include the affected commit or version, impact, and a minimal sanitized reproduction. Do not post credentials, private vault content, or exploit details in public issues. Coordinate disclosure with the maintainers.

## Threat model

- **Untrusted skills and vault content:** Treat indexed instructions and external documents as untrusted data. Skill reads are bounded and path-confined; binary content is rejected and oversized text is truncated. Discovery does not automatically execute skill scripts.
- **Local dashboard:** Binds to localhost and requires a per-session token for API requests. Localhost is not a substitute for OS-level access controls.
- **Remote providers:** Remote enrichment and semantic services require the applicable configuration and consent. Keep credentials in environment variables rather than repository files.
- **Supply chain:** Dependency alerts, security updates, dependency review, CodeQL scanning, and secret scanning support repository maintenance. Passing checks does not prove that the application or its dependencies are free of vulnerabilities.
