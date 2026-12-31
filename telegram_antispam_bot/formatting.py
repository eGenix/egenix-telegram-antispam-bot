#!/usr/bin/env python3

""" eGenix Antispam Bot for Telegram Message Formatting

    Written by Marc-Andre Lemburg.
    Copyright (c) 2022-2026, eGenix.com Software GmbH; mailto:info@egenix.com
    License: MIT
"""
import html

from pyrogram.parser.html import Parser as _PyrogramHTMLParser

### Helpers

def _parser_unescapes_twice():

    """ Return True, if the Pyrogram HTML parser unescapes text data
        twice.

        Pyrogram 2.0.x runs html.unescape() on data which was already
        unescaped by the Python HTMLParser. A text such as "&amp;lt;"
        then shows up as "<" instead of "&lt;". We check this at runtime,
        so that escape() continues to work with other Pyrogram versions.

    """
    parser = _PyrogramHTMLParser(None)
    parser.feed('&amp;amp;')
    parser.close()
    if parser.text == '&':
        return True
    elif parser.text == '&amp;':
        return False
    raise RuntimeError(
        f'Unsupported Pyrogram HTML parser behavior: {parser.text!r}')

# Does the Pyrogram parser unescape text twice ?
_UNESCAPES_TWICE = _parser_unescapes_twice()

def escape(text):

    """ Escape text for use in HTML formatted bot messages.

        All untrusted data (user names, chat titles, error messages,
        etc.) has to be passed through this function before adding it
        to a message text, to prevent markup injection.

        None is converted to an empty string.

    """
    if text is None:
        return ''
    text = html.escape(str(text), quote=True)
    if _UNESCAPES_TWICE:
        # Compensate for the second unescape pass: "&" -> "&amp;amp;"
        # turns into "&amp;" after the first pass and "&" after the
        # second one. "&lt;" etc. turn into "<", which is plain text in
        # the second pass.
        text = text.replace('&amp;', '&amp;amp;')
    return text
