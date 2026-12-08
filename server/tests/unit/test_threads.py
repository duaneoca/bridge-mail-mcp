from bridge_mail_mcp import threads
from bridge_mail_mcp.mime import Headers


def headers(
    own: str | None = None,
    parent: str | None = None,
    refs: tuple[str, ...] = (),
    date: str | None = "2026-11-01T09:00:00+00:00",
) -> Headers:
    return Headers(date, None, [], [], "", own, parent, list(refs))


def member(folder: str, uid: int, head: Headers) -> threads.Member:
    return threads.Member(folder, uid, 1, head)


def test_search_ids_order_and_cap() -> None:
    start = headers("<c>", "<b>", ("<a>", "<b>"))
    assert threads.search_ids(start) == ["<c>", "<b>", "<a>"]
    many = headers("<own>", None, tuple(f"<{n}>" for n in range(50)))
    found = threads.search_ids(many)
    assert len(found) == threads.MAX_SEARCH_IDS
    assert found[:3] == ["<own>", "<49>", "<48>"]
    assert threads.search_ids(headers()) == []


def test_belongs() -> None:
    assert threads.belongs(headers("<a>"), ["<a>"])
    assert threads.belongs(headers("<x>", "<a>"), ["<a>"])
    assert threads.belongs(headers("<x>", None, ("<a>",)), ["<a>"])
    assert not threads.belongs(headers("<ab>"), ["<a>"])  # substring hits don't count
    assert not threads.belongs(headers(), ["<a>"])


def test_merge_prefers_the_starting_folder() -> None:
    found = [
        member("All Mail", 1, headers("<a>")),
        member("INBOX", 5, headers("<a>")),
        member("Sent", 2, headers("<a>")),
        member("INBOX", 6, headers(None)),
        member("Sent", 6, headers(None)),
        member("INBOX", 6, headers(None)),
    ]
    merged = threads.merge(found, "INBOX")
    assert [(m.folder, m.uid) for m in merged] == [("INBOX", 5), ("INBOX", 6), ("Sent", 6)]


def test_oldest_first_handles_zones_and_missing_dates() -> None:
    late = member("INBOX", 1, headers("<1>", date="2026-11-01T10:00:00+00:00"))
    early = member("INBOX", 2, headers("<2>", date="2026-11-01T11:00:00+02:00"))
    naive = member("INBOX", 3, headers("<3>", date="2026-11-01T09:30:00"))
    undated = member("INBOX", 4, headers("<4>", date=None))
    broken = member("INBOX", 5, headers("<5>", date="yesterday"))
    ordered = threads.oldest_first([undated, late, broken, early, naive])
    assert [m.uid for m in ordered] == [2, 3, 1, 4, 5]


def test_newest() -> None:
    members = [
        member("INBOX", n, headers(f"<{n}>", date=f"2026-11-0{n}T00:00:00+00:00"))
        for n in range(1, 6)
    ]
    kept, left_out = threads.newest(members, 2)
    assert [m.uid for m in kept] == [4, 5]
    assert left_out
    assert threads.newest(members, 10) == (members, False)


def test_a_copied_message_id_cant_replace_a_real_message() -> None:
    real = threads.Member("Sent", 2, 1, headers("<x>"), size=900)
    forged = threads.Member("INBOX", 9, 1, headers("<x>"), size=400)
    same_in_all_mail = threads.Member("All Mail", 4, 1, headers("<x>"), size=900)
    merged = threads.merge([forged, real, same_in_all_mail], "INBOX")
    assert [(m.folder, m.uid) for m in merged] == [("INBOX", 9), ("Sent", 2)]
