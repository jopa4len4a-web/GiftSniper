import unittest

from app.text import split_message


class SplitMessageTests(unittest.TestCase):
    def test_short_text_is_unchanged(self):
        self.assertEqual(split_message("one\ntwo"), ["one\ntwo"])

    def test_long_line_is_split_without_loss(self):
        value = "x" * 8500
        chunks = split_message(value, limit=3900)
        self.assertEqual("".join(chunks), value)
        self.assertTrue(all(len(chunk) <= 3900 for chunk in chunks))

    def test_long_words_are_split(self):
        value = "a" * 100 + "\nend"
        chunks = split_message(value, limit=32)
        self.assertEqual("".join(chunk.replace("\n", "") for chunk in chunks), value.replace("\n", ""))
        self.assertTrue(all(len(chunk) <= 32 for chunk in chunks))

    def test_empty_text(self):
        self.assertEqual(split_message(""), [])


if __name__ == "__main__":
    unittest.main()
