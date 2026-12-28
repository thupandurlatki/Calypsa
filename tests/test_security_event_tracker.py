from __future__ import annotations

import pytest

from calypsa.security_monitor import SecurityEventTracker


def test_event_window_eviction_does_not_clear_active_alert_cooldown() -> None:
    tracker = SecurityEventTracker(max_keys=2)
    alert_key = ("raid", 100)

    assert tracker.hit(alert_key, threshold=1, window=10, now=0) is True
    assert tracker.alert_ready(alert_key, cooldown=60, now=0) is True

    assert tracker.hit(("nuke", 200, 1, "channel_delete"), threshold=2, window=10, now=1) is False
    assert tracker.hit(("nuke", 300, 2, "role_delete"), threshold=2, window=10, now=2) is False

    # The event window was evicted under pressure, but its independent
    # cooldown remains and still suppresses a duplicate alert.
    assert alert_key not in tracker._events
    assert tracker.alert_ready(alert_key, cooldown=60, now=2) is False


def test_event_windows_and_alert_cooldowns_are_bounded_independently() -> None:
    tracker = SecurityEventTracker(max_keys=2)

    assert tracker.alert_ready(("raid", 1), cooldown=60, now=0) is True
    assert tracker.alert_ready(("raid", 2), cooldown=60, now=0) is True

    for guild_id in (10, 20, 30, 40):
        tracker.hit(("raid", guild_id), threshold=2, window=10, now=1)

    assert len(tracker._events) <= 2
    assert len(tracker._alert_expiry) == 2
    assert ("raid", 1) in tracker._alert_expiry
    assert ("raid", 2) in tracker._alert_expiry

    # Active security cooldowns are never evicted to admit a new alert key.
    # At capacity the tracker suppresses new alerts until a slot expires.
    assert tracker.alert_ready(("raid", 3), cooldown=60, now=2) is False
    assert tracker.alert_ready(("raid", 1), cooldown=60, now=2) is False
    assert len(tracker._alert_expiry) == 2
    assert ("raid", 1) in tracker._alert_expiry
    assert ("raid", 2) in tracker._alert_expiry
    assert ("raid", 3) not in tracker._alert_expiry

    # Expired cooldowns are reclaimed before admitting a new alert.
    assert tracker.alert_ready(("raid", 3), cooldown=60, now=60) is True
    assert len(tracker._alert_expiry) == 1
    assert ("raid", 1) not in tracker._alert_expiry
    assert ("raid", 2) not in tracker._alert_expiry
    assert ("raid", 3) in tracker._alert_expiry


def test_alert_cooldown_expires_at_exact_boundary() -> None:
    tracker = SecurityEventTracker(max_keys=2)
    key = ("honeypot", 100, 200)

    assert tracker.alert_ready(key, cooldown=5, now=10) is True
    assert tracker.alert_ready(key, cooldown=5, now=14.999) is False
    assert tracker.alert_ready(key, cooldown=5, now=15) is True


def test_clear_resets_event_windows_and_alert_cooldowns() -> None:
    tracker = SecurityEventTracker(max_keys=2)
    key = ("raid", 100)

    assert tracker.hit(key, threshold=1, window=10, now=1) is True
    assert tracker.alert_ready(key, cooldown=60, now=1) is True

    tracker.clear()

    assert tracker._events == {}
    assert tracker._alert_expiry == {}
    assert tracker.hit(key, threshold=1, window=10, now=2) is True
    assert tracker.alert_ready(key, cooldown=60, now=2) is True


@pytest.mark.parametrize(
    ("threshold", "window"),
    [(0, 10), (101, 10), (1, 0), (1, 121)],
)
def test_hit_rejects_out_of_range_threshold_and_window(threshold: int, window: int) -> None:
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError):
        tracker.hit(("raid", 1), threshold=threshold, window=window, now=0)


def test_tracker_rejects_nonfinite_and_boolean_timestamps() -> None:
    tracker = SecurityEventTracker()
    for invalid in (True, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="finite"):
            tracker.hit(("raid", 1), threshold=1, window=10, now=invalid)  # type: ignore[arg-type]
