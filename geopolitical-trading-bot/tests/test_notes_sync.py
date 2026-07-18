from bot.analyst import NewsAnalyst
from bot.config import AnalystConfig, NotesSyncConfig
from bot.notes_sync import APPLE_NOTE_UTI, AppleNotesSync, _markdown_to_note_html
from bot.signals import EventCategory
from tests.conftest import NOW


class FakeIMAP:
    """Mimics the imaplib surface AppleNotesSync touches."""

    def __init__(self, existing_uids=b"1 2"):
        self.existing_uids = existing_uids
        self.appended: list[bytes] = []
        self.deleted: list[bytes] = []
        self.logged_in = False
        self.created: list[str] = []

    def login(self, user, password):
        self.logged_in = True

    def select(self, folder):
        return ("OK", [b"2"])

    def create(self, folder):
        self.created.append(folder)

    def search(self, charset, *criteria):
        return ("OK", [self.existing_uids])

    def store(self, num, flags, value):
        self.deleted.append(num)

    def expunge(self):
        return ("OK", [None])

    def append(self, folder, flags, date_time, message):
        self.appended.append(message)

    def logout(self):
        pass


def make_sync(tmp_path, password="app-password", enabled=True, imap=None):
    cfg = NotesSyncConfig(
        enabled=enabled,
        imap_user="pmaulion704@gmail.com" if enabled else "",
        log_path=str(tmp_path / "research_log.md"),
        max_entries=3,
    )
    return AppleNotesSync(cfg, password, imap_factory=(lambda: imap) if imap else None), cfg


def test_local_log_grows_and_trims(tmp_path):
    sync, cfg = make_sync(tmp_path, password=None, enabled=False)
    for i in range(5):
        sync.add_entry(f"## entry {i}\ndetails {i}")
    content = (tmp_path / "research_log.md").read_text()
    assert content.startswith("# Geopolitical Trading Bot — Research Log")
    # newest first, trimmed to max_entries=3
    assert "entry 4" in content and "entry 2" in content
    assert "entry 1" not in content and "entry 0" not in content
    assert content.index("entry 4") < content.index("entry 3")


def test_push_builds_apple_note_and_replaces_previous(tmp_path):
    imap = FakeIMAP()
    sync, cfg = make_sync(tmp_path, imap=imap)
    sync.add_entry("## fresh entry\nEvents: trade_war (0.80)")
    assert imap.logged_in
    assert imap.deleted == [b"1", b"2"]  # old note versions removed
    assert len(imap.appended) == 1
    raw = imap.appended[0].decode()
    assert APPLE_NOTE_UTI in raw
    assert cfg.note_title.split(" — ")[0] in raw
    assert "trade_war" in raw


def test_no_push_without_credentials(tmp_path):
    imap = FakeIMAP()
    sync, _ = make_sync(tmp_path, password=None, imap=imap)
    sync.add_entry("## entry\nno creds")
    assert not sync.can_push
    assert imap.appended == []
    assert (tmp_path / "research_log.md").exists()  # local log still kept


def test_imap_failure_never_breaks_the_bot(tmp_path):
    class ExplodingIMAP(FakeIMAP):
        def login(self, user, password):
            raise ConnectionError("imap down")

    sync, _ = make_sync(tmp_path, imap=ExplodingIMAP())
    sync.add_entry("## entry\nstill fine")  # must not raise
    assert (tmp_path / "research_log.md").exists()


def test_markdown_to_html_escapes_and_structures():
    html = _markdown_to_note_html("# Title\n## Sub\n- bullet <b>\nplain")
    assert "<h1>Title</h1>" in html
    assert "<h2>Sub</h2>" in html
    assert "&bull; bullet &lt;b&gt;" in html
    assert "<div>plain</div>" in html


def test_analyst_report_appends_to_running_log(universe, tmp_path):
    analyst = NewsAnalyst(
        AnalystConfig(
            reports_dir=str(tmp_path / "reports"),
            notes_sync=NotesSyncConfig(log_path=str(tmp_path / "reports/research_log.md")),
        ),
        universe,
    )
    analyst.report(NOW, [], {EventCategory.SANCTIONS: 0.6}, {},
                   universe.baseline_weights)
    log_text = (tmp_path / "reports/research_log.md").read_text()
    assert "sanctions (0.60)" in log_text
    assert "Brief:" in log_text
