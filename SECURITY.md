<!--
  ==============================================================================
   Script Name      : SECURITY.md
   Author           : Rocky Cooper (id10tmau5)
   Version          : 2.0.0
   Description      : Supported versions, how to report a vulnerability, and the
                      security design in brief.
   Requirements     : none (documentation)
   Associated Files : PRIVACY.md, .github/workflows/codeql.yml,
                      .github/workflows/osv-scanner.yml
  ==============================================================================
-->
# Security policy

## Supported versions

Only the latest release gets security fixes. Update from the web interface
(**System** tab -> **Update UVT**) or by pulling the repository and running the
installer again.

## Reporting a vulnerability

Please **do not open a public issue.** Use GitHub's private reporting instead:
**Security** tab -> **Report a vulnerability** on
<https://github.com/id10tmau5/uvt-fact-checker/security/advisories/new>.

Include the version (`uvt --version`), your platform, and steps to reproduce.
Expect a first reply within a week. Once it is fixed, you will be credited in
the changelog unless you would rather not be.

## Design in brief

- **Keys** are encrypted at rest (Fernet; the key comes from a device-bound key
  file or your passphrase via PBKDF2-HMAC-SHA256) and never written to logs, reports or
  diagnostics. `UVT_KEY_<NAME>` environment variables are read, never saved.
- **Web interface:** binds to `127.0.0.1` by default; every API call needs a
  random per-session token; Host and Origin checks block DNS rebinding and
  cross-site requests; a strict Content Security Policy with a per-page nonce;
  report Markdown is escaped before display; uploads have size and free-space
  limits and safe file names.
- **Custom providers** must use HTTPS unless they point at this device or a
  private network address.
- **Uninstall** only deletes folders it recognises as a UVT install.
- **Supply chain:** dependencies have minimum versions (`requirements.txt`);
  CodeQL and OSV-Scanner run on every push; GitHub Actions use pinned major
  versions and the least permissions they need.

Exposing the web interface beyond your own device (`--host 0.0.0.0`,
`UVT_ALLOWED_HOSTS`) is at your own risk: anyone holding the link with its
token can use your keys.
