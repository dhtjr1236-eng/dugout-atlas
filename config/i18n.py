from __future__ import annotations

import json
import re
from config.paths import resource_path

LANGUAGES = {'en': 'English', 'ko': '한국어', 'ja': '日本語'}
_language = 'en'
_phrases = {}
_pattern = None
_rows = json.loads(resource_path('config', 'translations.json').read_text(encoding='utf-8'))
# English is the stable key. A rendered string can belong to several rows.
# Unbound legacy labels use the first catalog match, never the last raw stat key.
_exact = {row["en"]: row for row in _rows}
for _row in _rows:
    for _text in _row.values():
        _exact.setdefault(_text, _row)


def set_language(language: str) -> None:
    global _language, _phrases, _pattern
    _language = language if language in LANGUAGES else 'en'
    _phrases = {source: row[_language] for source, row in _exact.items()
                if (len(source) >= 5 or source != source.strip()) and source != row[_language] and (' ' in source or any(ord(c) > 127 for c in source))}
    pattern = '|'.join((r'(?<![A-Za-z])' if s[0].isascii() and s[0].isalpha() else '')
                       + re.escape(s) + (r'(?![A-Za-z])' if s[-1].isascii() and s[-1].isalpha() else '')
                       for s in sorted(_phrases, key=len, reverse=True))
    _pattern = re.compile(pattern)


def tr(text):
    """Translate presentation text only; source data and metric keys stay intact."""
    if not isinstance(text, str) or not text:
        return text
    inning = re.fullmatch(r'(\d+)회([초말])|(?:(Top|Bottom) (\d+))|(\d+)回([表裏])', text)
    if inning:
        number = inning[1] or inning[4] or inning[5]
        top = inning[2] == '초' or inning[3] == 'Top' or inning[6] == '表'
        return {'en': f"{'Top' if top else 'Bottom'} {number}",
                'ko': f"{number}회{'초' if top else '말'}",
                'ja': f"{number}回{'表' if top else '裏'}"}[_language]
    if text in _exact:
        return _exact[text][_language]
    # Rendered status sentences include names/numbers. Replace only catalog phrases,
    # using word boundaries for Latin phrases, never arbitrary metric substrings.
    return _pattern.sub(lambda m: _phrases[m.group()], text) if _pattern else text


set_language('en')


def tr_list(items):
    return [tr(item) for item in items]


def bind_translation(widget, source: str, field: str = "text") -> None:
    """Record an authored label even when the app starts in a different locale."""
    if not hasattr(widget, "_atlas_translations"):
        widget._atlas_translations = {}
    widget._atlas_translations[field] = (source, tr(source))


def _translated(widget, field, text):
    # Remember the last rendered value so real content changes (status messages,
    # repopulated lists, etc.) replace old keys instead of reviving stale text.
    saved = getattr(widget, "_atlas_translations", None)
    if saved is not None and field in saved:
        source, rendered = saved[field]
        if text == rendered:
            result = tr(source)
            saved[field] = source, result
            return result
        del saved[field]
    if not text:
        return text
    row = _exact.get(text)
    if row is not None:
        bind_translation(widget, row["en"], field)
        return row[_language]
    return tr(text)


def translate_widgets(root) -> None:
    """Retranslate existing controls when the language setting changes."""
    from PyQt6.QtCore import QSignalBlocker
    from PyQt6.QtWidgets import (QWidget, QLabel, QAbstractButton, QGroupBox, QLineEdit,
                               QComboBox, QTabWidget, QTableWidget, QListWidget)
    for widget in [root, *root.findChildren(QWidget)]:
        blocker = QSignalBlocker(widget)
        widget.setToolTip(_translated(widget, "toolTip", widget.toolTip()))
        widget.setAccessibleName(_translated(widget, "accessibleName", widget.accessibleName()))
        widget.setAccessibleDescription(_translated(widget, "accessibleDescription", widget.accessibleDescription()))
        # Calling QLabel.setText('') also clears a pixmap-only logo or portrait.
        if isinstance(widget, QAbstractButton) or (isinstance(widget, QLabel) and widget.text()):
            widget.setText(_translated(widget, "text", widget.text()))
        if isinstance(widget, QGroupBox):
            widget.setTitle(_translated(widget, "title", widget.title()))
        if isinstance(widget, QLineEdit):
            widget.setPlaceholderText(_translated(widget, "placeholderText", widget.placeholderText()))
        if isinstance(widget, QComboBox):
            for i in range(widget.count()):
                widget.setItemText(i, _translated(widget, ("itemText", i), widget.itemText(i)))
        if isinstance(widget, QTabWidget):
            for i in range(widget.count()):
                widget.setTabText(i, _translated(widget, ("tabText", i), widget.tabText(i)))
        if isinstance(widget, QListWidget):
            for i in range(widget.count()):
                item = widget.item(i)
                item.setText(_translated(item, "text", item.text()))
                item.setToolTip(_translated(item, "toolTip", item.toolTip()))
        if isinstance(widget, QTableWidget):
            items = [widget.horizontalHeaderItem(i) for i in range(widget.columnCount())]
            items += [widget.item(r, c) for r in range(widget.rowCount()) for c in range(widget.columnCount())]
            for item in items:
                if item:
                    item.setText(_translated(item, "text", item.text()))
                    item.setToolTip(_translated(item, "toolTip", item.toolTip()))
        del blocker
    # Refresh derived presentation text after ordinary widget translation completes.
    for widget in [root, *root.findChildren(QWidget)]:
        refresh = getattr(widget, 'refresh_presentation', None)
        if callable(refresh):
            refresh()

# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
