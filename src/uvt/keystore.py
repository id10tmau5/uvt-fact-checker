# ==============================================================================
#  Script Name      : keystore.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Encrypted storage for API keys. Default mode keeps a
#                     random key file beside the data (protects against casual
#                     reads and accidental commits, not against someone with
#                     full access to the account). Optional passphrase mode
#                     derives the key from a passphrase that is never stored.
#                     Also migrates the v1.x config.json automatically.
#  Requirements     : Python 3.10+, cryptography
#  Associated Files : <config dir>/secrets.json, <config dir>/.uvt_key,
#                     <config dir>/config.json (v1.x, read once for migration)
# ==============================================================================
"""API key storage with Fernet encryption."""

import base64
import json
import os

from . import env

SECRETS_VERSION = 2
PBKDF2_ITERATIONS = 480000

# v1.x stored keys under the menu label; map those to stable ids.
LEGACY_NAMES = {
    "OpenAI / ChatGPT": "openai",
    "Anthropic / Claude": "anthropic",
    "Google / Gemini": "gemini",
    "Perplexity AI / Perplexity": "perplexity",
    "xAI / Grok": "xai",
    "DeepSeek / DeepSeek": "deepseek",
    "Custom / Local": "local",
    "Google_FactCheck_Key": "google_factcheck",
}

SERVICE_KEYS = {
    "google_factcheck": "Google Fact Check Tools",
    "brave": "Brave Search",
    "tavily": "Tavily Search",
}

# Where to create each service key (checked November 2026; also listed in the README).
SERVICE_KEY_URLS = {
    "google_factcheck": "https://console.cloud.google.com/apis/library/factchecktools.googleapis.com",
    "brave": "https://api-dashboard.search.brave.com/app/keys",
    "tavily": "https://app.tavily.com/home",
}


class KeystoreError(Exception):
    """Raised when keys cannot be read or written; the message is user-facing."""


class PassphraseRequired(KeystoreError):
    """Raised when the store is passphrase-protected and none was supplied."""


def secrets_path():
    """Return the path of the encrypted key store."""
    return os.path.join(env.config_dir(), "secrets.json")


def key_file_path():
    """Return the path of the key file used in key-file mode."""
    return os.path.join(env.config_dir(), ".uvt_key")


def legacy_config_path():
    """Return the path of the v1.x encrypted config."""
    return os.path.join(env.config_dir(), "config.json")


def _fernet(key):
    """Build a Fernet cipher (imported lazily so --version stays instant)."""
    from cryptography.fernet import Fernet

    return Fernet(key)


def _write_private(path, data):
    """Atomically write bytes to a file that is never world-readable."""
    env.ensure_private_dir(os.path.dirname(path))
    tmp_path = path + ".tmp"
    if os.path.exists(tmp_path):
        os.remove(tmp_path)
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise
    os.replace(tmp_path, path)


def _derive_key(passphrase, salt):
    """Derive a Fernet key from a passphrase with PBKDF2-HMAC-SHA256."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITERATIONS)
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))


class LegacyMigrationError(KeystoreError):
    """Raised when the v1.x config exists but cannot be imported."""


def quarantine_unreadable_store():
    """Move an unreadable key store (and its key file) aside; return the backup paths.

    Lets the user start an empty store without --reset, which would also erase
    settings. Nothing is deleted.
    """
    import time

    moved = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for path in (secrets_path(), key_file_path(), legacy_config_path()):
        if os.path.exists(path):
            target = "%s.unreadable-%s.bak" % (path, stamp)
            os.replace(path, target)
            moved.append(target)
    return moved


class Keystore:
    """Read and write encrypted API keys.

    Environment variables named UVT_KEY_<NAME> (for example UVT_KEY_OPENAI)
    override stored values, which is useful for scripts and for testing.
    """

    def __init__(self, passphrase=None):
        self._passphrase = passphrase if passphrase is not None else os.environ.get("UVT_PASSPHRASE")
        self._items = {}
        self._mode = "keyfile"
        self._salt = b""
        self.migrated = False
        self._load()

    # -- loading -----------------------------------------------------------
    def _read_key_file(self, create):
        """Return the key-file bytes, creating the file when asked to."""
        path = key_file_path()
        if os.path.exists(path):
            with open(path, "rb") as handle:
                return handle.read().strip()
        if not create:
            raise KeystoreError("The key file %s is missing, so saved API keys cannot be decrypted." % path)
        from cryptography.fernet import Fernet

        key = Fernet.generate_key()
        _write_private(path, key)
        return key

    def _cipher(self, create=False):
        """Return the cipher for the current mode."""
        if self._mode == "passphrase":
            if not self._passphrase:
                raise PassphraseRequired("Your API keys are passphrase-protected. Set UVT_PASSPHRASE or enter it when asked.")
            return _fernet(_derive_key(self._passphrase, self._salt))
        return _fernet(self._read_key_file(create))

    def _load(self):
        """Load secrets.json, or migrate the v1.x config when present."""
        path = secrets_path()
        if not os.path.exists(path):
            self._migrate_legacy()
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError) as exc:
            raise KeystoreError("The key store %s is unreadable (%s)." % (path, exc))
        if not isinstance(payload, dict):
            raise KeystoreError("The key store %s is not in the expected format." % path)
        self._mode = payload.get("mode", "keyfile")
        self._salt = base64.b64decode(payload.get("salt", "")) if payload.get("salt") else b""
        tokens = payload.get("items") or {}
        check = payload.get("check") or ""
        if not tokens and not check:
            return
        cipher = self._cipher()
        from cryptography.fernet import InvalidToken

        try:
            if check:
                cipher.decrypt(check.encode())      # proves the passphrase/key file even when no keys are stored
            self._items = {name: cipher.decrypt(token.encode()).decode() for name, token in tokens.items()}
        except InvalidToken:
            if self._mode == "passphrase":
                raise KeystoreError("Wrong passphrase: the saved API keys could not be decrypted.")
            raise KeystoreError(
                "Saved API keys could not be decrypted (the key file does not match). "
                "Run 'uvt --keys' to start a new key store (the unreadable one is kept as a backup)."
            )

    def _migrate_legacy(self):
        """Import keys from the v1.x config.json; the old file is left in place."""
        path = legacy_config_path()
        if not os.path.exists(path) or not os.path.exists(key_file_path()) or os.environ.get("UVT_SKIP_V1_IMPORT") == "1":
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                legacy = json.load(handle)
            cipher = _fernet(self._read_key_file(False))
            for label, token in legacy.items():
                value = cipher.decrypt(token.encode()).decode().strip()
                name = LEGACY_NAMES.get(label)
                if name and value and value.lower() != "none":
                    self._items[name] = value
        except Exception as exc:
            raise LegacyMigrationError("Could not import v1 keys from %s (%s)." % (path, exc))
        if self._items:
            self._save()
            self.migrated = True

    # -- saving ------------------------------------------------------------
    def _save(self):
        """Encrypt and write every stored key."""
        cipher = self._cipher(create=True)
        payload = {
            "v": SECRETS_VERSION,
            "mode": self._mode,
            "salt": base64.b64encode(self._salt).decode() if self._salt else "",
            "check": cipher.encrypt(b"uvt").decode(),
            "items": {name: cipher.encrypt(value.encode()).decode() for name, value in sorted(self._items.items())},
        }
        _write_private(secrets_path(), json.dumps(payload, indent=2).encode("utf-8"))

    # -- public API --------------------------------------------------------
    @property
    def mode(self):
        """Return 'keyfile' or 'passphrase'."""
        return self._mode

    def get(self, name):
        """Return a key, preferring the UVT_KEY_<NAME> environment variable."""
        override = os.environ.get("UVT_KEY_" + name.upper())
        if override:
            return override.strip()
        return self._items.get(name, "")

    def has(self, name):
        """Return True when a key is available for name."""
        return bool(self.get(name))

    def names(self):
        """Return the names of stored keys (never the values)."""
        return sorted(self._items)

    def set(self, name, value):
        """Store or replace one key."""
        value = (value or "").strip()
        if not value:
            raise KeystoreError("An empty key was not saved.")
        self._items[name] = value
        self._save()

    def delete(self, name):
        """Remove one key; return True when something was removed."""
        if name in self._items:
            del self._items[name]
            self._save()
            return True
        return False

    def enable_passphrase(self, passphrase):
        """Switch to passphrase mode and remove the key file."""
        if not passphrase or len(passphrase) < 8:
            raise KeystoreError("Use a passphrase of at least 8 characters.")
        self._mode = "passphrase"
        self._salt = os.urandom(16)
        self._passphrase = passphrase
        self._save()
        if os.path.exists(key_file_path()):
            os.remove(key_file_path())

    def disable_passphrase(self):
        """Switch back to key-file mode (keys are re-encrypted with a new key file)."""
        self._mode = "keyfile"
        self._salt = b""
        if os.path.exists(key_file_path()):
            os.remove(key_file_path())
        self._save()
