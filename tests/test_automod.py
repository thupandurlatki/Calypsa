from calypsa.automod import (
    MessageRateTracker,
    count_emoji,
    domain_matches,
    extract_hosts,
    normalize_rule_value,
)


def test_extract_hosts_normalizes_urls_and_subdomains() -> None:
    assert extract_hosts("Visit https://Sub.Example.com/path and www.test.example") == {
        "sub.example.com", "www.test.example"
    }


def test_domain_matches_exact_and_subdomain_only() -> None:
    assert domain_matches("sub.example.com", "example.com")
    assert domain_matches("example.com", "example.com")
    assert not domain_matches("notexample.com", "example.com")


def test_rule_values_are_normalized_and_validated() -> None:
    assert normalize_rule_value("keyword", "  BAD Word ") == "bad word"
    assert normalize_rule_value("domain", "Exämple.com") == "xn--exmple-cua.com"
    try:
        normalize_rule_value("domain", "https://example.com/path")
    except ValueError:
        pass
    else:
        raise AssertionError("URLs must not be accepted as domain-only rules")


def test_emoji_count_includes_custom_and_unicode_emoji() -> None:
    assert count_emoji("hello 😀 <:wave:123456>") == 2


def test_message_rate_tracker_uses_a_sliding_window() -> None:
    tracker = MessageRateTracker()
    assert not tracker.hit(1, 2, threshold=3, window=5, now=0)
    assert not tracker.hit(1, 2, threshold=3, window=5, now=1)
    assert tracker.hit(1, 2, threshold=3, window=5, now=2)
    assert not tracker.hit(1, 2, threshold=3, window=5, now=10)


def test_extract_hosts_skips_malformed_urls_without_skipping_later_valid_urls() -> None:
    assert extract_hosts(
        "broken https://[::1 and valid https://sub.example.com/path"
    ) == {"sub.example.com"}
