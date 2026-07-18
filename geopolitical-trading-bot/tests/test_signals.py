from datetime import timedelta

from bot.signals import (
    DEFAULT_CREDIBILITY,
    EventCategory,
    GeopoliticalAnalyzer,
    RawPost,
    SignalStore,
)
from tests.conftest import NOW

ANALYZER = GeopoliticalAnalyzer()


def post(text, source="realDonaldTrump", ts=NOW):
    return RawPost(text=text, source=source, timestamp=ts)


def test_tariff_tweet_is_trade_war():
    signals = ANALYZER.analyze(post(
        "We will be imposing a 100% Tariff on all goods from China, effective IMMEDIATELY!"
    ))
    cats = {s.category for s in signals}
    assert EventCategory.TRADE_WAR in cats


def test_peace_deal_is_deescalation():
    signals = ANALYZER.analyze(post("A historic peace deal was signed today. Ceasefire holds."))
    assert {s.category for s in signals} == {EventCategory.DEESCALATION}


def test_military_language_detected():
    signals = ANALYZER.analyze(post(
        "Missile strikes and troop mobilization reported; military response imminent",
        source="https://feeds.reuters.com/Reuters/worldNews",
    ))
    assert EventCategory.MILITARY_ESCALATION in {s.category for s in signals}


def test_benign_post_produces_no_signals():
    assert ANALYZER.analyze(post("Congratulations to the national soccer team on the win!")) == []


def test_head_of_state_outweighs_news_feed():
    text = "New sanctions announced against the regime"
    head = ANALYZER.analyze(post(text, source="POTUS"))[0]
    feed = ANALYZER.analyze(post(text, source="some-random-feed"))[0]
    assert head.credibility > feed.credibility
    assert feed.credibility == DEFAULT_CREDIBILITY
    assert head.strength(NOW, 12) > feed.strength(NOW, 12)


def test_intensifiers_and_caps_raise_intensity():
    calm = ANALYZER.analyze(post("Tariffs are under consideration."))[0]
    loud = ANALYZER.analyze(post("MASSIVE TARIFFS, EFFECTIVE IMMEDIATELY!!!"))[0]
    assert loud.intensity > calm.intensity


def test_strength_decays_with_age():
    sig = ANALYZER.analyze(post("New tariffs announced", ts=NOW - timedelta(hours=12)))[0]
    fresh = ANALYZER.analyze(post("New tariffs announced", ts=NOW))[0]
    assert sig.strength(NOW, half_life_hours=12) == fresh.strength(NOW, 12) / 2


def test_store_dedupes_and_prunes():
    store = SignalStore(half_life_hours=12, min_strength=0.05, max_age_hours=72)
    fresh = ANALYZER.analyze(post("Sanctions and embargo announced"))
    stale = ANALYZER.analyze(post("Tariffs coming", ts=NOW - timedelta(hours=100)))
    assert store.add(fresh) == len(fresh)
    assert store.add(fresh) == 0  # duplicate
    store.add(stale)
    active = store.active(NOW)
    assert all((NOW - s.timestamp).total_seconds() / 3600 <= 72 for s in active)
