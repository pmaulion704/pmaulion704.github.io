"""Running research log with iOS Notes app sync.

Apple Notes has no public API, but the iOS Notes app natively displays the
``Notes`` IMAP folder of any mail account that has the Notes toggle enabled
(iPhone: Settings > Notes > Accounts, or Settings > Mail > Accounts > your
account > Notes). Messages appended to that folder with Apple's
``X-Uniform-Type-Identifier: com.apple.mail-note`` header render as notes.

So the analyst subagent maintains one running-log note: every cycle it
appends its findings to a local markdown log (always, offline too) and, when
IMAP credentials are configured, replaces the note in the mail account's
Notes folder with the updated log. On the iPhone the note appears under the
mail account's section in the Notes app and refreshes each cycle.

For Gmail use an app password (requires 2FA) in ``NOTES_IMAP_PASSWORD`` —
never the real account password.
"""

from __future__ import annotations

import email.utils
import imaplib
import logging
import re
import time
import uuid
from datetime import datetime
from email.message import EmailMessage
from html import escape
from pathlib import Path

from bot.config import NotesSyncConfig

log = logging.getLogger(__name__)

APPLE_NOTE_UTI = "com.apple.mail-note"
LOG_HEADER = "# Geopolitical Trading Bot — Research Log"


def _markdown_to_note_html(markdown: str) -> str:
    """Tiny converter for the note body (Apple Notes renders basic HTML)."""
    out = []
    for line in markdown.splitlines():
        stripped = escape(line.rstrip())
        if stripped.startswith("# "):
            out.append(f"<h1>{stripped[2:]}</h1>")
        elif stripped.startswith("## "):
            out.append(f"<h2>{stripped[3:]}</h2>")
        elif stripped.startswith("- "):
            out.append(f"<div>&bull; {stripped[2:]}</div>")
        elif stripped:
            out.append(f"<div>{stripped}</div>")
        else:
            out.append("<div><br></div>")
    return "<html><body>" + "\n".join(out) + "</body></html>"


class AppleNotesSync:
    """Maintains the running log locally and mirrors it to the Notes folder."""

    def __init__(
        self,
        config: NotesSyncConfig,
        password: str | None = None,
        imap_factory=None,  # test seam: () -> imaplib.IMAP4-compatible object
    ):
        self.config = config
        self.password = password
        self._imap_factory = imap_factory or (
            lambda: imaplib.IMAP4_SSL(config.imap_host, config.imap_port)
        )

    @property
    def can_push(self) -> bool:
        return bool(self.config.enabled and self.config.imap_user and self.password)

    # -- running log (always available) -------------------------------------

    def add_entry(self, entry_markdown: str) -> str:
        """Prepend an entry to the running log, trim it, persist, and push."""
        path = Path(self.config.log_path)
        existing = path.read_text() if path.exists() else ""
        entries = [e for e in re.split(r"\n(?=## )", existing) if e.startswith("## ")]
        entries.insert(0, entry_markdown.strip() + "\n")
        entries = entries[: self.config.max_entries]

        updated = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
        content = f"{LOG_HEADER}\nUpdated: {updated}\n\n" + "\n".join(entries)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

        if self.can_push:
            try:
                self._push(content)
            except Exception as e:
                log.warning("iOS Notes sync failed (log kept locally): %s", e)
        elif self.config.enabled:
            log.info("iOS Notes sync configured off/incomplete — log kept at %s", path)
        return content

    # -- IMAP push (the iOS Notes integration) --------------------------------

    def _build_note(self, markdown: str) -> EmailMessage:
        msg = EmailMessage()
        msg["Subject"] = self.config.note_title
        msg["From"] = self.config.imap_user
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["X-Uniform-Type-Identifier"] = APPLE_NOTE_UTI
        msg["X-Universally-Unique-Identifier"] = str(uuid.uuid4()).upper()
        msg.set_content(_markdown_to_note_html(markdown), subtype="html")
        return msg

    def _push(self, markdown: str) -> None:
        imap = self._imap_factory()
        try:
            imap.login(self.config.imap_user, self.password)
            status, _ = imap.select(self.config.folder)
            if status != "OK":
                imap.create(self.config.folder)
                imap.select(self.config.folder)
            # Replace the previous version of the running-log note.
            status, data = imap.search(
                None, "SUBJECT", f'"{self.config.note_title}"'
            )
            if status == "OK" and data and data[0]:
                for num in data[0].split():
                    imap.store(num, "+FLAGS", "\\Deleted")
                imap.expunge()
            imap.append(
                self.config.folder,
                "",
                imaplib.Time2Internaldate(time.time()),
                self._build_note(markdown).as_bytes(),
            )
            log.info(
                "research log synced to iOS Notes (%s / %s)",
                self.config.imap_user, self.config.folder,
            )
        finally:
            try:
                imap.logout()
            except Exception:
                pass
