# Security Policy

## Threat Model

- **Untrusted Skills & Vault Content:** Indexed `SKILL.md` files and external documentation are treated as untrusted data. CapWiki enforces path confinement (`is_relative_to`) on `read_skill` and `read_skill_resource`, blocks binary/oversized reads (`>100 KB`), and never auto-executes discovered scripts or hooks.
- **Localhost Dashboard (`capwiki ui`):** Binds strictly to `127.0.0.1`, requires a per-session random `X-CapWiki-Token` header on all `/api/*` endpoints, and confines `/api/wiki/{slug}` reads to the instance wiki directory.
- **Remote Semantic Providers:** Disabled by default (`remote_consent_granted = false`); API keys are read from environment variables and never persisted in config files.

## Reporting a Vulnerability

Open a private security advisory on GitHub or contact the maintainers directly with reproduction details. Do not disclose vulnerabilities publicly until a fix is released.
