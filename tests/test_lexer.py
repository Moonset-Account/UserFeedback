"""Lexer tests: quoted strings, escapes, comments, error positions."""

import unittest

from desensitizer.lexer import LexError, tokenize


class TestLexer(unittest.TestCase):
    def test_keywords_and_symbols(self):
        kinds = [t.kind for t in tokenize("let x = 1 in fun y -> x + y")]
        self.assertEqual(
            kinds,
            ["LET", "IDENT", "EQ", "NUMBER", "IN", "FUN", "IDENT", "ARROW",
             "IDENT", "PLUS", "IDENT", "EOF"],
        )

    def test_escaped_quotes_preserve_raw_content(self):
        toks = tokenize(r'"a\"b\\c\n"')
        string_tok = toks[0]
        self.assertEqual(string_tok.kind, "STRING")
        self.assertEqual(string_tok.raw, 'a"b\\c\n')
        # Original spelling (including backslashes) is retained in text.
        self.assertEqual(string_tok.text, r'"a\"b\\c\n"')

    def test_escaped_quote_does_not_terminate_string(self):
        toks = tokenize(r'let x = "he said \"hi\"" in x')
        self.assertEqual(toks[3].kind, "STRING")
        self.assertEqual(toks[3].raw, 'he said "hi"')
        self.assertEqual(toks[4].kind, "IN")

    def test_comments_are_skipped(self):
        toks = tokenize("x + ; a comment\n 1")
        self.assertEqual([t.kind for t in toks],
                         ["IDENT", "PLUS", "NUMBER", "EOF"])

    def test_unterminated_string(self):
        with self.assertRaises(LexError):
            tokenize('"abc')

    def test_invalid_escape(self):
        with self.assertRaises(LexError):
            tokenize(r'"\x"')

    def test_unexpected_character(self):
        with self.assertRaises(LexError):
            tokenize("let x = @ in x")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
