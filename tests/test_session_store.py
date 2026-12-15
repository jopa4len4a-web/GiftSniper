import base64
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from telethon.crypto import AuthKey
from telethon.sessions import StringSession

from app import session_store

HEX_KEY = "11" * 32
OTHER_KEY = "22" * 32


def make_session() -> StringSession:
    session = StringSession()
    session.set_dc(2, "149.154.167.51", 443)
    session.auth_key = AuthKey(bytes(range(256)))
    return session


class SessionStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("TG_SESSION_STRING", None)

    def patch_config(self, key):
        fake = SimpleNamespace(
            tg_session_encryption_key=key,
            tg_session_path=str(Path(self.tmp.name) / "sess"),
        )
        patcher = mock.patch.object(session_store, "config", fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_roundtrip_hex_key(self):
        self.patch_config(HEX_KEY)
        original = make_session()
        session_store.save_session(original)
        self.assertEqual(session_store.load_session().save(), original.save())

    def test_roundtrip_base64_key(self):
        self.patch_config(base64.b64encode(bytes(range(32))).decode())
        original = make_session()
        session_store.save_session(original)
        self.assertEqual(session_store.load_session().save(), original.save())

    def test_file_does_not_contain_plaintext(self):
        self.patch_config(HEX_KEY)
        original = make_session()
        path = session_store.save_session(original)
        self.assertNotIn(original.save().encode(), path.read_bytes())

    def test_wrong_key_fails(self):
        self.patch_config(HEX_KEY)
        session_store.save_session(make_session())
        self.patch_config(OTHER_KEY)
        with self.assertRaises(RuntimeError):
            session_store.load_session()

    def test_tampered_file_fails(self):
        self.patch_config(HEX_KEY)
        path = session_store.save_session(make_session())
        data = bytearray(path.read_bytes())
        data[-1] ^= 0x01
        path.write_bytes(bytes(data))
        with self.assertRaises(RuntimeError):
            session_store.load_session()

    def test_missing_or_short_key_is_rejected(self):
        self.patch_config("")
        with self.assertRaises(RuntimeError):
            session_store.ensure_key()
        self.patch_config("abcd")
        with self.assertRaises(RuntimeError):
            session_store.ensure_key()

    def test_delete_session(self):
        self.patch_config(HEX_KEY)
        session_store.save_session(make_session())
        self.assertTrue(session_store.session_exists())
        self.assertTrue(session_store.delete_session())
        self.assertFalse(session_store.session_exists())
        with self.assertRaises(RuntimeError):
            session_store.load_session()


if __name__ == "__main__":
    unittest.main()
